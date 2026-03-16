"""
AgentForge V4 — ProfileValidator: 配置合法性校验

校验规则（V4 四层架构 + V3 兼容）：
1. YAML 语法校验
2. 必填字段检查 — 支持 V4（soul/rules/identity）和 V3（soul_core/soul_interface/soul_full）
3. Soul 质量检查（V4: essence 非空; V3: soul_core ≤80字）
4. 方法论/灵魂完整度检查（V4: rules.methodology; V3: soul_full ≥400字+章节）
5. Agent 引用一致性（workflow 中引用的 agent_id 必须存在于 agents 中）
6. Squad 配置一致性（agent 的 squad 字段必须在 squads.yaml 中定义）
7. Workflow 步骤连贯性（input_from 引用的 output 键必须存在）
8. 工具引用检查（Agent 声明的工具会与已知工具列表核对）
9. 权限合理性检查

返回: list[dict]，每个 {level: "error"|"warning", field: str, message: str}
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from builder.models import GeneratedProfile

logger = logging.getLogger(__name__)


class ProfileValidator:
    """Profile 配置合法性校验器（V4 + V3 兼容）。"""

    # 系统已知工具（所有 builtin + 常见别名）
    KNOWN_TOOLS = frozenset({
        # builtin 注册名
        "web_search", "data_analysis", "http_request",
        "file_ops", "code_executor", "calculator",
        "datetime", "email_sender", "json_parser",
        "text_processor", "memory_write", "workflow_trigger",
        "word_processor", "excel_processor", "ppt_processor",
        "pdf_processor", "csv_processor", "image_processor",
        "qrcode_tool", "audio_processor", "web_scraper",
        "archive_tool", "browser_tool", "shell_executor",
        # 常见别名 / LLM 可能输出的名称
        "file_read", "file_write", "code_execute",
        "calendar", "email_send",
        "memory_search", "knowledge_base_query",
        "memory_read", "knowledge_search",
        "search", "browse", "email",
    })

    def validate(self, profile: "GeneratedProfile") -> list[dict]:
        """
        执行全部校验规则。

        返回: 问题列表, 每个 {level: "error"|"warning", field: str, message: str}
        """
        issues: list[dict] = []

        # 1. 解析所有 YAML
        parsed = self._parse_all(profile, issues)

        # 2. 校验 profile.yaml
        self._validate_profile_yaml(parsed.get("profile"), issues)

        # 3. 校验每个 Agent（自动检测 V4/V3 架构）
        agent_ids: set[str] = set()
        agent_squads: dict[str, str] = {}
        for aid, agent_yaml in profile.agents.items():
            agent_data = parsed.get(f"agent:{aid}")
            if agent_data:
                agent_ids.add(aid)
                self._validate_agent(aid, agent_data, issues)
                if agent_data.get("squad"):
                    agent_squads[aid] = agent_data["squad"]

        # 4. 校验 squads.yaml
        squad_ids = self._validate_squads(parsed.get("squads"), agent_ids, issues)

        # 5. 校验 Agent 的 squad 引用
        for aid, squad in agent_squads.items():
            if squad_ids and squad not in squad_ids:
                issues.append({
                    "level": "warning",
                    "field": f"agents/{aid}/squad",
                    "message": f"Agent {aid} 的 squad '{squad}' 在 squads.yaml 中未定义",
                })

        # 6. 校验 Workflows
        for wf_name, wf_yaml in profile.workflows.items():
            wf_data = parsed.get(f"workflow:{wf_name}")
            if wf_data:
                self._validate_workflow(wf_name, wf_data, agent_ids, issues)

        # 7. 校验 heartbeats
        self._validate_heartbeats(parsed.get("heartbeats"), agent_ids, issues)

        # 8. 校验 guardrails
        self._validate_guardrails(parsed.get("guardrails"), issues)

        # 日志统计
        errors = sum(1 for i in issues if i["level"] == "error")
        warnings = sum(1 for i in issues if i["level"] == "warning")
        logger.info("校验完成: %d errors, %d warnings", errors, warnings)

        return issues

    # ── YAML 解析 ────────────────────────────────────────

    def _parse_all(self, profile: "GeneratedProfile", issues: list[dict]) -> dict:
        """解析所有 YAML 并收集语法错误。"""
        parsed: dict = {}

        # profile.yaml
        parsed["profile"] = self._safe_parse(
            profile.profile_yaml, "profile.yaml", issues
        )

        # agents
        for aid, agent_yaml in profile.agents.items():
            parsed[f"agent:{aid}"] = self._safe_parse(
                agent_yaml, f"agents/{aid}.yaml", issues
            )

        # squads.yaml
        parsed["squads"] = self._safe_parse(
            profile.squads_yaml, "squads.yaml", issues
        )

        # workflows
        for wf_name, wf_yaml in profile.workflows.items():
            parsed[f"workflow:{wf_name}"] = self._safe_parse(
                wf_yaml, f"workflows/{wf_name}.yaml", issues
            )

        # heartbeats
        if profile.heartbeats_yaml:
            parsed["heartbeats"] = self._safe_parse(
                profile.heartbeats_yaml, "heartbeats.yaml", issues
            )

        # guardrails
        if profile.guardrails_yaml:
            parsed["guardrails"] = self._safe_parse(
                profile.guardrails_yaml, "guardrails_override.yaml", issues
            )

        return parsed

    @staticmethod
    def _safe_parse(yaml_str: str, filename: str, issues: list[dict]) -> dict | None:
        """安全解析 YAML，失败时记录 error。"""
        if not yaml_str or not yaml_str.strip():
            issues.append({
                "level": "error",
                "field": filename,
                "message": f"{filename} 内容为空",
            })
            return None
        try:
            data = yaml.safe_load(yaml_str)
            if not isinstance(data, dict):
                issues.append({
                    "level": "warning",
                    "field": filename,
                    "message": f"{filename} 顶层不是字典格式",
                })
                return None
            return data
        except yaml.YAMLError as e:
            issues.append({
                "level": "error",
                "field": filename,
                "message": f"{filename} YAML 语法错误: {e}",
            })
            return None

    # ── 架构检测 ──────────────────────────────────────────

    @staticmethod
    def _is_v4(data: dict) -> bool:
        """判断 Agent 配置是否为 V4 四层架构。"""
        return isinstance(data.get("soul"), dict) or isinstance(data.get("rules"), dict)

    # ── profile.yaml 校验 ────────────────────────────────

    @staticmethod
    def _validate_profile_yaml(data: dict | None, issues: list[dict]) -> None:
        """校验 profile.yaml 必要字段。"""
        if not data:
            return

        required = ("industry", "description")
        for field in required:
            if not data.get(field):
                issues.append({
                    "level": "error",
                    "field": f"profile.yaml/{field}",
                    "message": f"profile.yaml 缺少必填字段: {field}",
                })

        recommended = ("glossary", "principles", "sop_triggers", "llm_preference")
        for field in recommended:
            if not data.get(field):
                issues.append({
                    "level": "warning",
                    "field": f"profile.yaml/{field}",
                    "message": f"profile.yaml 缺少推荐字段: {field}",
                })

    # ── Agent 校验 ───────────────────────────────────────

    def _validate_agent(self, aid: str, data: dict, issues: list[dict]) -> None:
        """校验单个 Agent 配置（自动适配 V4/V3 架构）。"""
        prefix = f"agents/{aid}"

        # 通用必填
        for field in ("agent_id", "name"):
            value = data.get(field)
            if not value or (isinstance(value, str) and not value.strip()):
                issues.append({
                    "level": "error",
                    "field": f"{prefix}/{field}",
                    "message": f"Agent {aid} 缺少必填字段: {field}",
                })

        if self._is_v4(data):
            self._validate_agent_v4(aid, data, issues)
        else:
            self._validate_agent_v3(aid, data, issues)

        # agent_id 格式一致性
        actual_id = data.get("agent_id", "")
        if actual_id and actual_id != aid:
            issues.append({
                "level": "warning",
                "field": f"{prefix}/agent_id",
                "message": f"Agent YAML 中的 agent_id '{actual_id}' 与文件名 '{aid}' 不一致",
            })

        # 工具引用检查
        capabilities = data.get("capabilities", {})
        if isinstance(capabilities, dict):
            tools = capabilities.get("tools", [])
            if isinstance(tools, list):
                for tool in tools:
                    if tool not in self.KNOWN_TOOLS:
                        issues.append({
                            "level": "warning",
                            "field": f"{prefix}/capabilities/tools",
                            "message": f"Agent {aid} 使用了未知工具: {tool}（可通过 MCP 或自定义工具安装）",
                        })

            # 权限合理性
            perm = capabilities.get("permission_level", 1)
            can_delegate = capabilities.get("can_delegate", False)
            # V4 也可能在 config.delegation.enabled 中设置
            config = data.get("config", {})
            if isinstance(config, dict):
                delegation = config.get("delegation", {})
                if isinstance(delegation, dict) and delegation.get("enabled"):
                    can_delegate = True
            if perm >= 3 and not can_delegate:
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}/capabilities",
                    "message": f"Agent {aid} 权限等级 {perm} 但未开启委派，建议检查",
                })

        # LLM 配置
        llm = data.get("llm", {})
        # V4 可能在 config.llm 里
        if not llm:
            config = data.get("config", {})
            if isinstance(config, dict):
                llm = config.get("llm", {})
        if isinstance(llm, dict):
            temp = llm.get("temperature")
            if temp is not None and (temp < 0 or temp > 1):
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}/llm/temperature",
                    "message": f"Agent {aid} 的 temperature {temp} 不在 [0, 1] 范围内",
                })

    def _validate_agent_v4(self, aid: str, data: dict, issues: list[dict]) -> None:
        """V4 四层架构校验：soul / rules / identity / config。"""
        prefix = f"agents/{aid}"

        # ── Soul 层 ──
        soul = data.get("soul", {})
        if not isinstance(soul, dict) or not soul:
            issues.append({
                "level": "error",
                "field": f"{prefix}/soul",
                "message": f"Agent {aid} 缺少 soul 配置（V4 四层架构）",
            })
        else:
            essence = soul.get("essence", "")
            if not essence or (isinstance(essence, str) and not essence.strip()):
                issues.append({
                    "level": "error",
                    "field": f"{prefix}/soul/essence",
                    "message": f"Agent {aid} 缺少 soul.essence（角色核心定位）",
                })

            beliefs = soul.get("beliefs", [])
            if not beliefs or (isinstance(beliefs, list) and len(beliefs) < 2):
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}/soul/beliefs",
                    "message": f"Agent {aid} 的 soul.beliefs 建议至少 3 条核心信条",
                })

            vibe = soul.get("vibe", "")
            if not vibe or (isinstance(vibe, str) and not vibe.strip()):
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}/soul/vibe",
                    "message": f"Agent {aid} 缺少 soul.vibe（工作风格描述）",
                })

        # ── Rules 层 ──
        rules = data.get("rules", {})
        if not isinstance(rules, dict) or not rules:
            issues.append({
                "level": "warning",
                "field": f"{prefix}/rules",
                "message": f"Agent {aid} 缺少 rules 配置（方法论和协作规则）",
            })
        else:
            methodology = rules.get("methodology", "")
            if not methodology or (isinstance(methodology, str) and len(methodology.strip()) < 50):
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}/rules/methodology",
                    "message": f"Agent {aid} 的 rules.methodology 内容过少，建议详细描述工作方法",
                })

            collaboration = rules.get("collaboration", "")
            if not collaboration or (isinstance(collaboration, str) and not collaboration.strip()):
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}/rules/collaboration",
                    "message": f"Agent {aid} 缺少 rules.collaboration（协作接口说明）",
                })

        # ── Identity 层 ──
        identity = data.get("identity", {})
        if isinstance(identity, dict):
            if not identity.get("display_name"):
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}/identity/display_name",
                    "message": f"Agent {aid} 缺少 identity.display_name",
                })
        else:
            issues.append({
                "level": "warning",
                "field": f"{prefix}/identity",
                "message": f"Agent {aid} 缺少 identity 配置（显示名称和标识）",
            })

    def _validate_agent_v3(self, aid: str, data: dict, issues: list[dict]) -> None:
        """V3 旧版架构校验：soul_core / soul_interface / soul_full。"""
        prefix = f"agents/{aid}"

        # 必填字段
        for field in ("soul_core", "soul_interface", "soul_full"):
            value = data.get(field)
            if not value or (isinstance(value, str) and not value.strip()):
                issues.append({
                    "level": "error",
                    "field": f"{prefix}/{field}",
                    "message": f"Agent {aid} 缺少必填字段: {field}",
                })

        # soul_core 长度
        soul_core = data.get("soul_core", "")
        if soul_core and len(soul_core.strip()) > 80:
            issues.append({
                "level": "error",
                "field": f"{prefix}/soul_core",
                "message": f"Agent {aid} 的 soul_core 超过 80 字（当前 {len(soul_core.strip())} 字）",
            })

        # soul_full 长度下限
        soul_full = data.get("soul_full", "")
        if soul_full and len(soul_full.strip()) < 400:
            issues.append({
                "level": "error",
                "field": f"{prefix}/soul_full",
                "message": f"Agent {aid} 的 soul_full 不足 400 字（当前 {len(soul_full.strip())} 字）",
            })

        # soul_full 必须包含四个章节标题
        if soul_full:
            required_sections = (
                "## 我是谁", "## 我信什么", "## 我怎么工作", "## 我的边界",
            )
            missing_sections = [sec for sec in required_sections if sec not in soul_full]
            if missing_sections:
                issues.append({
                    "level": "error",
                    "field": f"{prefix}/soul_full",
                    "message": f"Agent {aid} 的 soul_full 缺少章节: {', '.join(missing_sections)}",
                })

    # ── Squads 校验 ──────────────────────────────────────

    @staticmethod
    def _validate_squads(
        data: dict | None, agent_ids: set[str], issues: list[dict]
    ) -> set[str]:
        """校验 squads.yaml 配置。返回所有 squad_id。"""
        squad_ids: set[str] = set()

        if not data:
            issues.append({
                "level": "warning",
                "field": "squads.yaml",
                "message": "squads.yaml 为空或解析失败",
            })
            return squad_ids

        squads = data.get("squads", [])
        if not isinstance(squads, list):
            issues.append({
                "level": "error",
                "field": "squads.yaml/squads",
                "message": "squads 字段不是列表",
            })
            return squad_ids

        has_leadership = False
        all_members: set[str] = set()

        for i, sq in enumerate(squads):
            if not isinstance(sq, dict):
                continue

            sid = sq.get("squad_id", "")
            if not sid:
                issues.append({
                    "level": "error",
                    "field": f"squads.yaml/squads[{i}]",
                    "message": f"Squad #{i} 缺少 squad_id",
                })
                continue

            squad_ids.add(sid)
            if sid == "leadership":
                has_leadership = True

            # lead 必须在 members 中
            lead = sq.get("lead", "")
            members = sq.get("members", [])
            if isinstance(members, list):
                all_members.update(members)
                if lead and lead not in members:
                    issues.append({
                        "level": "warning",
                        "field": f"squads.yaml/{sid}/lead",
                        "message": f"Squad {sid} 的 lead '{lead}' 不在 members 中",
                    })
                # members 是否都是有效 agent_id
                for m in members:
                    if agent_ids and m not in agent_ids:
                        issues.append({
                            "level": "warning",
                            "field": f"squads.yaml/{sid}/members",
                            "message": f"Squad {sid} 包含未定义的 agent: {m}",
                        })

        if not has_leadership:
            issues.append({
                "level": "warning",
                "field": "squads.yaml",
                "message": "未定义 leadership squad",
            })

        # 检查是否所有 agent 都被分配到了 squad
        if agent_ids:
            unassigned = agent_ids - all_members
            if unassigned:
                issues.append({
                    "level": "warning",
                    "field": "squads.yaml",
                    "message": f"以下 Agent 未分配到任何 Squad: {', '.join(unassigned)}",
                })

        return squad_ids

    # ── Workflow 校验 ────────────────────────────────────

    @staticmethod
    def _validate_workflow(
        wf_name: str, data: dict, agent_ids: set[str], issues: list[dict]
    ) -> None:
        """校验单个 Workflow。"""
        prefix = f"workflows/{wf_name}"

        if not data.get("name"):
            issues.append({
                "level": "error",
                "field": f"{prefix}/name",
                "message": f"Workflow {wf_name} 缺少 name 字段",
            })

        if not data.get("trigger"):
            issues.append({
                "level": "warning",
                "field": f"{prefix}/trigger",
                "message": f"Workflow {wf_name} 缺少 trigger 字段",
            })

        steps = data.get("steps", [])
        if not isinstance(steps, list) or not steps:
            issues.append({
                "level": "error",
                "field": f"{prefix}/steps",
                "message": f"Workflow {wf_name} 没有定义步骤",
            })
            return

        # 收集所有 output 键（检查 input_from 引用）
        available_outputs: set[str] = set()
        step_ids: set[str] = set()

        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                continue

            step_id = step.get("id", f"step-{i}")

            # step id 唯一性
            if step_id in step_ids:
                issues.append({
                    "level": "error",
                    "field": f"{prefix}/steps[{i}]/id",
                    "message": f"Workflow {wf_name} 步骤 ID 重复: {step_id}",
                })
            step_ids.add(step_id)

            # Agent 引用检查
            agent = step.get("agent", "")
            if agent and agent_ids and agent not in agent_ids:
                issues.append({
                    "level": "warning",
                    "field": f"{prefix}/steps[{i}]/agent",
                    "message": f"Workflow {wf_name} 步骤 {step_id} 引用未定义的 Agent: {agent}",
                })

            # instruction 必须存在
            if not step.get("instruction"):
                issues.append({
                    "level": "error",
                    "field": f"{prefix}/steps[{i}]/instruction",
                    "message": f"Workflow {wf_name} 步骤 {step_id} 缺少 instruction",
                })

            # input_from 引用检查
            input_from = step.get("input_from", [])
            if isinstance(input_from, list):
                for ref in input_from:
                    if ref not in available_outputs:
                        issues.append({
                            "level": "warning",
                            "field": f"{prefix}/steps[{i}]/input_from",
                            "message": f"Workflow {wf_name} 步骤 {step_id} 引用了不存在的 output: {ref}",
                        })

            # 记录 output
            output = step.get("output", "")
            if output:
                available_outputs.add(output)

    # ── Heartbeats 校验 ──────────────────────────────────

    @staticmethod
    def _validate_heartbeats(
        data: dict | None, agent_ids: set[str], issues: list[dict]
    ) -> None:
        """校验 heartbeats.yaml。"""
        if not data:
            return

        heartbeats = data.get("heartbeats", [])
        if not isinstance(heartbeats, list):
            issues.append({
                "level": "error",
                "field": "heartbeats.yaml/heartbeats",
                "message": "heartbeats 字段不是列表",
            })
            return

        for i, hb in enumerate(heartbeats):
            if not isinstance(hb, dict):
                continue

            name = hb.get("name", f"heartbeat-{i}")

            if not hb.get("schedule"):
                issues.append({
                    "level": "error",
                    "field": f"heartbeats.yaml/{name}/schedule",
                    "message": f"Heartbeat {name} 缺少 schedule (cron 表达式)",
                })

            agent = hb.get("agent", "")
            if agent and agent_ids and agent not in agent_ids:
                issues.append({
                    "level": "warning",
                    "field": f"heartbeats.yaml/{name}/agent",
                    "message": f"Heartbeat {name} 引用未定义的 Agent: {agent}",
                })

            if not hb.get("instruction"):
                issues.append({
                    "level": "error",
                    "field": f"heartbeats.yaml/{name}/instruction",
                    "message": f"Heartbeat {name} 缺少 instruction",
                })

    # ── Guardrails 校验 ──────────────────────────────────

    @staticmethod
    def _validate_guardrails(data: dict | None, issues: list[dict]) -> None:
        """校验 guardrails_override.yaml。"""
        if not data:
            return

        gr = data.get("guardrails_override", data)  # 可能直接是顶层

        if not gr.get("sensitive_keywords"):
            issues.append({
                "level": "warning",
                "field": "guardrails_override.yaml/sensitive_keywords",
                "message": "未定义敏感关键词",
            })

        if not gr.get("forbidden_actions"):
            issues.append({
                "level": "warning",
                "field": "guardrails_override.yaml/forbidden_actions",
                "message": "未定义禁止行为",
            })
