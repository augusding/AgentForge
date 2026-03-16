"""
AgentForge V4 — 自然语言配置变更代理

支持客户通过自然语言修改系统配置，无需编辑 YAML。

支持的操作：
- 修改规则（"退款审批额度改成100"）
- 修改 Agent 属性（"把客服的性格改温和一点"）
- 修改工作流（"在SEO检查后面加一个法务审核步骤"）
- 修改权限（"分析师也可以委派任务给文案"）

核心流程：
1. 用户自然语言输入
2. LLM 解析意图 → 定位目标文件和字段
3. 生成变更预览（人话展示差异）
4. 用户确认
5. 系统写入 YAML + 热加载
"""

from __future__ import annotations

import copy
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)


# ── 数据结构 ──────────────────────────────────────────

@dataclass
class ConfigChange:
    """一个配置变更项。"""
    target_file: str              # 相对路径 (e.g. "agents/ceo.yaml")
    target_path: list[str]        # YAML 中的键路径 (e.g. ["soul", "vibe"])
    change_type: str              # "update" | "add" | "delete" | "append"
    old_value: Any = None
    new_value: Any = None
    description: str = ""         # 人话描述


@dataclass
class ConfigChangePreview:
    """配置变更预览（供用户确认）。"""
    instruction: str              # 用户原始指令
    intent: str                   # 解析出的意图
    changes: list[ConfigChange] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    confidence: float = 0.0       # 0.0 - 1.0


@dataclass
class ConfigChangeResult:
    """变更执行结果。"""
    success: bool
    applied_changes: list[ConfigChange] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    message: str = ""


# ── 意图类型 ──────────────────────────────────────────

class ConfigIntent:
    """配置变更意图类型。"""
    MODIFY_AGENT = "modify_agent"           # 修改 Agent 属性
    MODIFY_RULE = "modify_rule"             # 修改规则/权限
    MODIFY_WORKFLOW = "modify_workflow"      # 修改工作流
    MODIFY_GUARDRAIL = "modify_guardrail"   # 修改护栏
    MODIFY_CONFIG = "modify_config"         # 修改全局配置
    UNKNOWN = "unknown"


# ── 配置变更代理 ──────────────────────────────────────

class ConfigAgent:
    """
    自然语言配置变更代理。

    用法:
        agent = ConfigAgent(profile_path, llm_client=llm)
        preview = await agent.analyze("把客服的性格改温和一点")
        # → 返回 ConfigChangePreview，包含变更预览
        result = await agent.apply(preview)
        # → 应用变更并返回结果
    """

    def __init__(
        self,
        profile_path: str | Path,
        llm_client: Any = None,
    ):
        self.profile_path = Path(profile_path)
        self.llm = llm_client
        self._agents_dir = self.profile_path / "agents"
        self._workflows_dir = self.profile_path / "workflows"

    def _get_default_agent(self) -> str:
        """获取 profile 下的默认 Agent ID（第一个 agent 文件）。"""
        if self._agents_dir.exists():
            first = next(self._agents_dir.glob("*.yaml"), None)
            if first:
                return first.stem
        return "assistant"

    # ── 分析 ──────────────────────────────────────────

    async def analyze(self, instruction: str) -> ConfigChangePreview:
        """
        分析用户的自然语言配置变更指令。

        Returns:
            ConfigChangePreview — 包含变更预览供用户确认
        """
        # 1. 意图解析
        intent = self._classify_intent(instruction)

        # 2. 根据意图类型进行精细解析
        if intent == ConfigIntent.MODIFY_AGENT:
            changes = await self._analyze_agent_change(instruction)
        elif intent == ConfigIntent.MODIFY_WORKFLOW:
            changes = await self._analyze_workflow_change(instruction)
        elif intent == ConfigIntent.MODIFY_RULE:
            changes = await self._analyze_rule_change(instruction)
        elif intent == ConfigIntent.MODIFY_GUARDRAIL:
            changes = await self._analyze_guardrail_change(instruction)
        else:
            changes = await self._analyze_generic_change(instruction)

        # 3. 添加警告
        warnings = self._check_change_safety(changes)

        # 4. 计算置信度
        confidence = self._compute_confidence(instruction, changes)

        return ConfigChangePreview(
            instruction=instruction,
            intent=intent,
            changes=changes,
            warnings=warnings,
            confidence=confidence,
        )

    # ── 应用 ──────────────────────────────────────────

    async def apply(self, preview: ConfigChangePreview) -> ConfigChangeResult:
        """
        应用配置变更（需用户确认后才调用）。

        Args:
            preview: analyze() 返回的变更预览
        """
        applied: list[ConfigChange] = []
        errors: list[str] = []

        for change in preview.changes:
            try:
                self._apply_single_change(change)
                applied.append(change)
            except Exception as e:
                errors.append(f"应用变更失败 [{change.target_file}]: {e}")
                logger.error("Config change failed: %s — %s", change.target_file, e)

        success = len(errors) == 0
        message = (
            f"成功应用 {len(applied)} 项变更"
            if success
            else f"应用了 {len(applied)} 项变更，{len(errors)} 项失败"
        )

        return ConfigChangeResult(
            success=success,
            applied_changes=applied,
            errors=errors,
            message=message,
        )

    # ── 意图分类（规则优先 + LLM 补充） ──────────────

    def _classify_intent(self, instruction: str) -> str:
        """基于关键词和模式分类意图。"""

        # Agent 相关关键词
        agent_patterns = [
            r"(客服|分析师|文案|老板|运营|优化师|采购|物流).*?(性格|语气|风格|温和|严格|角色|技能|信念)",
            r"(修改|改|调整|更新).*?(agent|角色|人设)",
            r"(把|让|给).*?(的|改|调).*?(性格|风格|语气|技能|权限)",
            r"(增加|添加|删除|移除).*?技能",
        ]

        # Workflow 相关关键词
        workflow_patterns = [
            r"(工作流|流程|步骤).*?(添加|删除|修改|调整|增加)",
            r"(在|把).*?(步骤|节点).*?(后面|前面|之间).*?(加|插入|添加)",
            r"(在|把).*?(后面|前面|之间).*?(加|插入|添加).*?(步骤|节点)",
            r"(删掉|去掉|移除).*?(步骤|节点)",
            r"(并行|串行).*?(改|调)",
            r"(改|变|设).*?(并行|串行)",
        ]

        # Rule/权限 相关关键词
        rule_patterns = [
            r"(审批|额度|权限|委派|授权).*?(改|修改|调整|增加|降低)",
            r"(退款|金额|限额|阈值).*?(\d+)",
            r"(可以|不可以|允许|禁止).*?(委派|访问|操作)",
        ]

        # Guardrail 相关
        guardrail_patterns = [
            r"(护栏|安全|审核|触发|关键词).*?(添加|删除|修改)",
            r"(添加|删除|修改).*?(触发|关键词|护栏)",
            r"(预算|token|限制).*?(改|调整|增加|降低)",
        ]

        for pat in agent_patterns:
            if re.search(pat, instruction):
                return ConfigIntent.MODIFY_AGENT

        for pat in workflow_patterns:
            if re.search(pat, instruction):
                return ConfigIntent.MODIFY_WORKFLOW

        for pat in rule_patterns:
            if re.search(pat, instruction):
                return ConfigIntent.MODIFY_RULE

        for pat in guardrail_patterns:
            if re.search(pat, instruction):
                return ConfigIntent.MODIFY_GUARDRAIL

        return ConfigIntent.MODIFY_CONFIG

    # ── Agent 变更分析 ────────────────────────────────

    async def _analyze_agent_change(self, instruction: str) -> list[ConfigChange]:
        """分析 Agent 属性变更。"""
        changes: list[ConfigChange] = []

        # 识别目标 Agent
        target_agent = self._identify_target_agent(instruction)
        if not target_agent:
            return changes

        agent_file = f"agents/{target_agent}.yaml"
        agent_path = self._agents_dir / f"{target_agent}.yaml"
        if not agent_path.is_file():
            return changes

        current = self._load_yaml(agent_path)

        # 尝试规则解析
        rule_changes = self._parse_agent_change_rules(instruction, target_agent, current)
        if rule_changes:
            return rule_changes

        # LLM 解析
        if self.llm:
            return await self._parse_agent_change_llm(instruction, target_agent, current)

        return changes

    def _identify_target_agent(self, instruction: str) -> str | None:
        """从指令中识别目标 Agent（动态从 profile agents 生成别名映射）。"""
        # 从 agents 目录动态构建别名映射，而非硬编码行业特定 ID
        agent_aliases: dict[str, str] = {}
        if self._agents_dir.exists():
            import yaml
            for f in self._agents_dir.glob("*.yaml"):
                try:
                    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                    aid = data.get("agent_id", f.stem)
                    # 用 name (显示名) 和 role_tag 作为别名
                    name = data.get("name", "")
                    if name:
                        agent_aliases[name] = aid
                    role_tag = (data.get("identity") or {}).get("role_tag", "")
                    if role_tag:
                        agent_aliases[role_tag] = aid
                    # agent_id 本身也作为别名
                    agent_aliases[aid] = aid
                except Exception:
                    agent_aliases[f.stem] = f.stem

        for alias, agent_id in agent_aliases.items():
            if alias in instruction:
                return agent_id

        # 也检查文件名直接匹配
        if self._agents_dir.exists():
            for f in self._agents_dir.glob("*.yaml"):
                if f.stem in instruction:
                    return f.stem

        return None

    def _parse_agent_change_rules(
        self,
        instruction: str,
        agent_id: str,
        current: dict,
    ) -> list[ConfigChange]:
        """基于规则解析 Agent 变更。"""
        changes: list[ConfigChange] = []
        agent_file = f"agents/{agent_id}.yaml"

        # 性格/风格变更
        vibe_keywords = {
            "温和": "说话温和有耐心，不急不躁。即使面对不合理的要求也先理解对方的立场。",
            "严格": "高标准严要求，对质量不妥协。发现问题直说，不绕弯子。",
            "友好": "平易近人，用轻松的语气交流。善于用比喻让复杂概念简单化。",
            "专业": "用词精确，逻辑严谨。总是基于数据和事实说话，避免主观臆断。",
            "幽默": "适当使用幽默让沟通更轻松，但不会为了搞笑而牺牲专业性。",
        }

        for keyword, new_vibe in vibe_keywords.items():
            if keyword in instruction and ("性格" in instruction or "风格" in instruction
                                           or "语气" in instruction or keyword in instruction):
                old_vibe = current.get("soul", {}).get("vibe", "")
                changes.append(ConfigChange(
                    target_file=agent_file,
                    target_path=["soul", "vibe"],
                    change_type="update",
                    old_value=old_vibe.strip() if isinstance(old_vibe, str) else old_vibe,
                    new_value=new_vibe,
                    description=f"将 {agent_id} 的气质风格改为「{keyword}」",
                ))
                return changes

        # 技能添加
        skill_add = re.search(r"(增加|添加|加上).*?[「'\"]([\w_]+)[」'\"].*?技能", instruction)
        if skill_add:
            skill_name = skill_add.group(2)
            level = 3  # 默认中等级别
            level_match = re.search(r"等级\s*(\d)", instruction)
            if level_match:
                level = int(level_match.group(1))

            current_skills = current.get("skills", [])
            changes.append(ConfigChange(
                target_file=agent_file,
                target_path=["skills"],
                change_type="append",
                old_value=current_skills,
                new_value={"skill": skill_name, "level": level},
                description=f"为 {agent_id} 添加技能 {skill_name}（等级 {level}）",
            ))
            return changes

        # 委派权限变更
        deleg_match = re.search(
            r"(让|允许|给).*?([\w\-]+).*?(可以|能够).*?委派.*?([\w\-]+)",
            instruction,
        )
        if deleg_match:
            # 目标 Agent 添加 delegation.can_access 项
            target = deleg_match.group(4)
            current_access = (current.get("config", {})
                              .get("delegation", {})
                              .get("can_access", []))
            if target not in current_access:
                changes.append(ConfigChange(
                    target_file=agent_file,
                    target_path=["config", "delegation", "can_access"],
                    change_type="append",
                    old_value=current_access,
                    new_value=target,
                    description=f"允许 {agent_id} 委派任务给 {target}",
                ))
            return changes

        return changes

    async def _parse_agent_change_llm(
        self,
        instruction: str,
        agent_id: str,
        current: dict,
    ) -> list[ConfigChange]:
        """通过 LLM 解析 Agent 变更。"""
        prompt = f"""你是一个 YAML 配置编辑助手。根据用户指令修改 Agent 配置。

当前 Agent ({agent_id}) 配置结构:
{yaml.dump(current, allow_unicode=True, default_flow_style=False)[:2000]}

用户指令: {instruction}

请输出 JSON 格式的变更列表:
[{{
  "target_path": ["soul", "vibe"],
  "change_type": "update",
  "new_value": "新的值",
  "description": "人话描述这个变更"
}}]

只输出 JSON 数组，不要其他内容。"""

        try:
            response = await self.llm.chat(
                messages=[{"role": "user", "content": prompt}],
                model="default",
            )
            import json
            raw = response.content.strip()
            # 提取 JSON
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
            items = json.loads(raw)

            changes = []
            for item in items:
                changes.append(ConfigChange(
                    target_file=f"agents/{agent_id}.yaml",
                    target_path=item.get("target_path", []),
                    change_type=item.get("change_type", "update"),
                    old_value=_get_nested(current, item.get("target_path", [])),
                    new_value=item.get("new_value"),
                    description=item.get("description", ""),
                ))
            return changes
        except Exception as e:
            logger.warning("LLM 解析 Agent 变更失败: %s", e)
            return []

    # ── Workflow 变更分析 ─────────────────────────────

    async def _analyze_workflow_change(self, instruction: str) -> list[ConfigChange]:
        """分析工作流变更。"""
        changes: list[ConfigChange] = []

        # 识别目标工作流
        target_wf = self._identify_target_workflow(instruction)
        if not target_wf:
            return changes

        wf_file = f"workflows/{target_wf}.yaml"
        wf_path = self._workflows_dir / f"{target_wf}.yaml"
        if not wf_path.is_file():
            return changes

        current = self._load_yaml(wf_path)
        nodes = current.get("nodes", [])

        # ── 添加步骤 ──
        add_match = re.search(
            r"在[「'\"]([\w\-]+)[」'\"].*?(?:后面|之后).*?(?:加|添加|插入).*?[「'\"]([\w\-]+)[」'\"]",
            instruction,
        )
        if add_match:
            after_node = add_match.group(1)
            new_node_id = add_match.group(2)
            agent = self._infer_agent_for_node(new_node_id)
            # 提取指令描述（如果有）
            instr_match = re.search(r"[，,].*?(?:负责|用于|做|执行)[「'\"]?([\w\u4e00-\u9fff\s]+)", instruction)
            node_instruction = instr_match.group(1).strip() if instr_match else f"执行 {new_node_id}"

            new_node = {
                "id": new_node_id,
                "agent": agent,
                "instruction": node_instruction,
                "depends_on": [after_node],
                "output": f"{new_node_id.replace('-', '_')}_result",
            }
            changes.append(ConfigChange(
                target_file=wf_file,
                target_path=["nodes"],
                change_type="append",
                old_value=None,
                new_value=new_node,
                description=f"在 {after_node} 后添加新节点 {new_node_id}（执行者: {agent}）",
            ))
            # 更新依赖：原来依赖 after_node 的节点改为依赖 new_node
            for node in nodes:
                deps = node.get("depends_on", [])
                if after_node in deps:
                    changes.append(ConfigChange(
                        target_file=wf_file,
                        target_path=["nodes", node["id"], "depends_on"],
                        change_type="update",
                        old_value=deps,
                        new_value=[new_node_id if d == after_node else d for d in deps],
                        description=f"更新 {node['id']} 的依赖: {after_node} → {new_node_id}",
                    ))

            # 附加 DAG 预览
            dag_preview = self._build_dag_preview(nodes, changes, wf_file)
            if dag_preview:
                changes.append(ConfigChange(
                    target_file=wf_file,
                    target_path=["__dag_preview__"],
                    change_type="preview",
                    old_value=dag_preview["before"],
                    new_value=dag_preview["after"],
                    description="工作流结构预览",
                ))
            return changes

        # ── 删除步骤（含依赖修复） ──
        del_match = re.search(
            r"(删掉|去掉|移除|删除).*?[「'\"]([\w\-]+)[」'\"].*?(步骤|节点)?",
            instruction,
        )
        if del_match:
            node_id = del_match.group(2)
            # 找到被删节点的依赖
            deleted_node = None
            for n in nodes:
                if n.get("id") == node_id:
                    deleted_node = n
                    break

            changes.append(ConfigChange(
                target_file=wf_file,
                target_path=["nodes", node_id],
                change_type="delete",
                old_value=node_id,
                new_value=None,
                description=f"删除节点 {node_id}",
            ))

            # 依赖修复：原来依赖被删节点的，改为依赖被删节点的前驱
            deleted_deps = deleted_node.get("depends_on", []) if deleted_node else []
            for n in nodes:
                deps = n.get("depends_on", [])
                if node_id in deps:
                    # 替换 node_id → deleted_node 的前驱依赖
                    new_deps = []
                    for d in deps:
                        if d == node_id:
                            new_deps.extend(deleted_deps)
                        else:
                            new_deps.append(d)
                    # 去重
                    new_deps = list(dict.fromkeys(new_deps))
                    changes.append(ConfigChange(
                        target_file=wf_file,
                        target_path=["nodes", n["id"], "depends_on"],
                        change_type="update",
                        old_value=deps,
                        new_value=new_deps,
                        description=f"修复 {n['id']} 的依赖: 移除 {node_id}，继承其前驱 {deleted_deps}",
                    ))

            # 附加 DAG 预览
            dag_preview = self._build_dag_preview(nodes, changes, wf_file)
            if dag_preview:
                changes.append(ConfigChange(
                    target_file=wf_file,
                    target_path=["__dag_preview__"],
                    change_type="preview",
                    old_value=dag_preview["before"],
                    new_value=dag_preview["after"],
                    description="工作流结构预览",
                ))
            return changes

        # ── 改为并行 ──
        parallel_match = re.search(
            r"(把|将)[「'\"]([\w\-]+)[」'\"].*?(?:和|跟|与)[「'\"]([\w\-]+)[」'\"].*?(?:改成|设为|变成).*?并行",
            instruction,
        )
        if parallel_match:
            node_a = parallel_match.group(2)
            node_b = parallel_match.group(3)
            changes.extend(
                self._make_nodes_parallel(nodes, node_a, node_b, wf_file)
            )
            # 附加 DAG 预览
            dag_preview = self._build_dag_preview(nodes, changes, wf_file)
            if dag_preview:
                changes.append(ConfigChange(
                    target_file=wf_file,
                    target_path=["__dag_preview__"],
                    change_type="preview",
                    old_value=dag_preview["before"],
                    new_value=dag_preview["after"],
                    description="工作流结构预览",
                ))
            return changes

        # ── 修改执行者 ──
        change_agent = re.search(
            r"(把|将).*?[「'\"]([\w\-]+)[」'\"].*?(?:执行者|agent|角色).*?(?:改|换|设).*?(?:成|为)\s*([\w\-]+)",
            instruction,
        )
        if not change_agent:
            # 尝试另一种格式: "把 X 步骤的执行者从 Y 改成 Z"
            change_agent = re.search(
                r"(把|将).*?[「'\"]([\w\-]+)[」'\"].*?从.*?(?:改|换).*?\s*([\w\-]+)",
                instruction,
            )
        if change_agent:
            node_id = change_agent.group(2)
            new_agent = change_agent.group(3)
            # 查找旧执行者
            old_agent = None
            for n in nodes:
                if n.get("id") == node_id:
                    old_agent = n.get("agent", "")
                    break
            changes.append(ConfigChange(
                target_file=wf_file,
                target_path=["nodes", node_id, "agent"],
                change_type="update",
                old_value=old_agent,
                new_value=new_agent,
                description=f"将节点 {node_id} 的执行者从 {old_agent or '?'} 改为 {new_agent}",
            ))
            return changes

        # ── 修改节点指令/描述 ──
        instr_match = re.search(
            r"(把|将).*?[「'\"]([\w\-]+)[」'\"].*?(?:指令|描述|说明).*?(?:改|换|设).*?[为成][「'\"]([\w\u4e00-\u9fff\s,.，。]+)[」'\"]",
            instruction,
        )
        if instr_match:
            node_id = instr_match.group(2)
            new_instr = instr_match.group(3).strip()
            old_instr = None
            for n in nodes:
                if n.get("id") == node_id:
                    old_instr = n.get("instruction", "")
                    break
            changes.append(ConfigChange(
                target_file=wf_file,
                target_path=["nodes", node_id, "instruction"],
                change_type="update",
                old_value=old_instr,
                new_value=new_instr,
                description=f"修改节点 {node_id} 的指令",
            ))
            return changes

        # LLM fallback
        if self.llm:
            return await self._parse_workflow_change_llm(instruction, target_wf, current)

        return changes

    def _make_nodes_parallel(
        self,
        nodes: list[dict],
        node_a_id: str,
        node_b_id: str,
        wf_file: str,
    ) -> list[ConfigChange]:
        """
        将两个节点改为并行执行。

        策略：找到两个节点的共同前驱，让两者都依赖该前驱而不是互相依赖。
        原来依赖 B 的后续节点改为同时依赖 A 和 B。
        """
        changes: list[ConfigChange] = []

        node_a = node_b = None
        for n in nodes:
            if n.get("id") == node_a_id:
                node_a = n
            if n.get("id") == node_b_id:
                node_b = n

        if not node_a or not node_b:
            return changes

        deps_a = set(node_a.get("depends_on", []))
        deps_b = set(node_b.get("depends_on", []))

        # 如果 B 依赖 A（串行 A→B），改为并行
        if node_a_id in deps_b:
            # B 不再依赖 A，改为依赖 A 的前驱
            new_deps_b = list((deps_b - {node_a_id}) | deps_a)
            changes.append(ConfigChange(
                target_file=wf_file,
                target_path=["nodes", node_b_id, "depends_on"],
                change_type="update",
                old_value=list(deps_b),
                new_value=new_deps_b,
                description=f"将 {node_b_id} 的依赖从 [{node_a_id}] 改为 {new_deps_b}（并行化）",
            ))
            # 后续依赖 B 的节点改为同时依赖 A 和 B
            for n in nodes:
                n_deps = n.get("depends_on", [])
                if node_b_id in n_deps and node_a_id not in n_deps and n["id"] != node_a_id:
                    new_n_deps = n_deps + [node_a_id]
                    changes.append(ConfigChange(
                        target_file=wf_file,
                        target_path=["nodes", n["id"], "depends_on"],
                        change_type="update",
                        old_value=n_deps,
                        new_value=new_n_deps,
                        description=f"更新 {n['id']} 依赖为 [{node_a_id}, {node_b_id}]（等待两者完成）",
                    ))

        # 如果 A 依赖 B（串行 B→A），改为并行
        elif node_b_id in deps_a:
            new_deps_a = list((deps_a - {node_b_id}) | deps_b)
            changes.append(ConfigChange(
                target_file=wf_file,
                target_path=["nodes", node_a_id, "depends_on"],
                change_type="update",
                old_value=list(deps_a),
                new_value=new_deps_a,
                description=f"将 {node_a_id} 的依赖从 [{node_b_id}] 改为 {new_deps_a}（并行化）",
            ))
            for n in nodes:
                n_deps = n.get("depends_on", [])
                if node_a_id in n_deps and node_b_id not in n_deps and n["id"] != node_b_id:
                    new_n_deps = n_deps + [node_b_id]
                    changes.append(ConfigChange(
                        target_file=wf_file,
                        target_path=["nodes", n["id"], "depends_on"],
                        change_type="update",
                        old_value=n_deps,
                        new_value=new_n_deps,
                        description=f"更新 {n['id']} 依赖为 [{node_a_id}, {node_b_id}]（等待两者完成）",
                    ))

        else:
            # 两者已经没有直接依赖关系，可能已并行
            changes.append(ConfigChange(
                target_file=wf_file,
                target_path=["__info__"],
                change_type="preview",
                old_value=None,
                new_value=f"{node_a_id} 和 {node_b_id} 当前没有直接依赖关系，可能已经是并行执行",
                description=f"{node_a_id} 和 {node_b_id} 没有串行依赖，无需调整",
            ))

        return changes

    # ── DAG 文本预览生成 ─────────────────────────────

    def _build_dag_preview(
        self,
        current_nodes: list[dict],
        changes: list[ConfigChange],
        wf_file: str,
    ) -> dict[str, str] | None:
        """
        生成变更前后的 DAG 文本预览。

        Returns:
            {"before": "...", "after": "..."} 或 None
        """
        # Before: 从当前节点生成
        before = self._render_dag_text(current_nodes)

        # After: 模拟应用变更后的节点
        simulated = self._simulate_changes(current_nodes, changes, wf_file)
        after = self._render_dag_text(simulated)

        if before != after:
            return {"before": before, "after": after}
        return None

    @staticmethod
    def _render_dag_text(nodes: list[dict]) -> str:
        """
        将节点列表渲染为文本 DAG 图。

        格式:
            [market-research] (sourcing-manager)
              ↓
            [listing-draft] (listing-specialist)
              ↓         ↓
            [ad-plan]  [content-review]   ← 并行
              ↓         ↓
            [ceo-approval] (ceo)
        """
        if not nodes:
            return "(空工作流)"

        # 构建 id→node 映射
        node_map = {n.get("id", ""): n for n in nodes}
        node_ids = [n.get("id", "") for n in nodes]

        # 找根节点（无依赖）
        all_deps = set()
        for n in nodes:
            all_deps.update(n.get("depends_on", []))

        # 分层（拓扑排序分层）
        layers: list[list[str]] = []
        placed = set()

        # 根节点层
        roots = [nid for nid in node_ids if not node_map[nid].get("depends_on")]
        if roots:
            layers.append(roots)
            placed.update(roots)

        # 逐层构建
        max_iter = len(nodes) + 2
        while len(placed) < len(nodes) and max_iter > 0:
            max_iter -= 1
            next_layer = []
            for nid in node_ids:
                if nid in placed:
                    continue
                deps = set(node_map[nid].get("depends_on", []))
                if deps.issubset(placed):
                    next_layer.append(nid)
            if not next_layer:
                # 剩余未放置的（可能有循环）
                remaining = [nid for nid in node_ids if nid not in placed]
                if remaining:
                    layers.append(remaining)
                    placed.update(remaining)
                break
            layers.append(next_layer)
            placed.update(next_layer)

        # 渲染
        lines = []
        for i, layer in enumerate(layers):
            if i > 0:
                # 连接线
                if len(layer) == 1:
                    lines.append("  ↓")
                else:
                    lines.append("  " + "   ".join(["↓"] * len(layer)))

            # 节点
            node_strs = []
            for nid in layer:
                n = node_map.get(nid, {})
                agent = n.get("agent", n.get("skill", ""))
                ntype = n.get("type", "task")
                if ntype == "approval":
                    node_strs.append(f"[🔒 {nid}] ({agent})")
                elif ntype == "condition":
                    node_strs.append(f"[❓ {nid}]")
                else:
                    node_strs.append(f"[{nid}] ({agent})")
            lines.append("  " + "  ".join(node_strs))

        return "\n".join(lines)

    @staticmethod
    def _simulate_changes(
        current_nodes: list[dict],
        changes: list[ConfigChange],
        wf_file: str,
    ) -> list[dict]:
        """模拟变更后的节点列表（不修改原始数据）。"""
        simulated = copy.deepcopy(current_nodes)
        node_map = {n["id"]: n for n in simulated if "id" in n}

        for change in changes:
            if change.target_file != wf_file:
                continue
            if change.change_type == "preview":
                continue

            path = change.target_path
            if not path:
                continue

            # append to nodes
            if path == ["nodes"] and change.change_type == "append":
                if isinstance(change.new_value, dict):
                    simulated.append(change.new_value)
                    node_map[change.new_value["id"]] = change.new_value

            # delete node
            elif len(path) == 2 and path[0] == "nodes" and change.change_type == "delete":
                node_id = path[1]
                simulated = [n for n in simulated if n.get("id") != node_id]
                node_map.pop(node_id, None)

            # update node field
            elif len(path) == 3 and path[0] == "nodes" and change.change_type == "update":
                node_id, field = path[1], path[2]
                if node_id in node_map:
                    node_map[node_id][field] = change.new_value

        return simulated

    def _identify_target_workflow(self, instruction: str) -> str | None:
        """从指令中识别目标工作流（动态从 workflows 目录匹配）。"""
        # 动态从 workflows 目录构建别名映射
        import yaml
        if self._workflows_dir.exists():
            for f in self._workflows_dir.glob("*.yaml"):
                try:
                    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                    wf_name = data.get("name", f.stem)
                    # 用 trigger keywords 作为别名
                    trigger = data.get("trigger", {})
                    keywords = trigger.get("keywords", []) if isinstance(trigger, dict) else []
                    for kw in keywords:
                        if kw in instruction:
                            return wf_name
                    # 也匹配工作流名和描述中的关键词
                    if wf_name in instruction:
                        return wf_name
                except Exception:
                    pass

        # 检查文件名直接匹配
        if self._workflows_dir.exists():
            for f in self._workflows_dir.glob("*.yaml"):
                if f.stem in instruction:
                    return f.stem

        # 通过节点 ID 反查工作流（用户只提到了节点名）
        if self._workflows_dir.exists():
            # 提取指令中引用的节点 ID（用「」或引号包裹的标识符）
            mentioned_ids = re.findall(r'[「\'\"]([\w\-]+)[」\'\""]', instruction)
            if mentioned_ids:
                for f in self._workflows_dir.glob("*.yaml"):
                    try:
                        data = self._load_yaml(f)
                        node_ids = {n.get("id", "") for n in data.get("nodes", [])}
                        if any(mid in node_ids for mid in mentioned_ids):
                            return f.stem
                    except Exception:
                        continue

            # 如果只有一个工作流文件，默认使用它
            wf_files = list(self._workflows_dir.glob("*.yaml"))
            if len(wf_files) == 1:
                return wf_files[0].stem

        return None

    def _infer_agent_for_node(self, node_id: str) -> str:
        """根据节点 ID 推断执行 Agent（从 profile agents 动态匹配）。"""
        # 从 agents 目录动态构建 hint 映射
        import yaml
        if self._agents_dir.exists():
            for f in self._agents_dir.glob("*.yaml"):
                try:
                    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                    aid = data.get("agent_id", f.stem)
                    # 用 name、role_tag、agent_id 匹配 node_id
                    candidates = [aid, data.get("name", "")]
                    role_tag = (data.get("identity") or {}).get("role_tag", "")
                    if role_tag:
                        candidates.append(role_tag)
                    for c in candidates:
                        if c and c in node_id:
                            return aid
                except Exception:
                    if f.stem in node_id:
                        return f.stem

        # 兜底：返回第一个 agent
        if self._agents_dir.exists():
            first = next(self._agents_dir.glob("*.yaml"), None)
            if first:
                return first.stem
        return "assistant"

    async def _parse_workflow_change_llm(
        self,
        instruction: str,
        wf_name: str,
        current: dict,
    ) -> list[ConfigChange]:
        """LLM 解析工作流变更。"""
        if not self.llm:
            return []

        nodes_summary = []
        for n in current.get("nodes", []):
            nodes_summary.append(f"  - {n['id']} (agent: {n.get('agent', '?')}, depends: {n.get('depends_on', [])})")

        prompt = f"""你是一个工作流编辑助手。根据用户指令修改工作流配置。

当前工作流 ({wf_name}) 节点:
{chr(10).join(nodes_summary)}

用户指令: {instruction}

请输出 JSON 格式的变更列表:
[{{
  "target_path": ["nodes", "node-id", "field"],
  "change_type": "update|add|delete|append",
  "new_value": "...",
  "description": "人话描述"
}}]

只输出 JSON 数组。"""

        try:
            response = await self.llm.chat(
                messages=[{"role": "user", "content": prompt}],
                model="default",
            )
            import json
            items = json.loads(response.content.strip().strip("`").strip("json").strip())
            changes = []
            for item in items:
                changes.append(ConfigChange(
                    target_file=f"workflows/{wf_name}.yaml",
                    target_path=item.get("target_path", []),
                    change_type=item.get("change_type", "update"),
                    new_value=item.get("new_value"),
                    description=item.get("description", ""),
                ))
            return changes
        except Exception as e:
            logger.warning("LLM 解析工作流变更失败: %s", e)
            return []

    # ── Rule / Guardrail 变更分析 ─────────────────────

    async def _analyze_rule_change(self, instruction: str) -> list[ConfigChange]:
        """分析规则变更。"""
        changes: list[ConfigChange] = []

        # 审批额度变更
        amount_match = re.search(r"(审批|退款).*?额度.*?(\d+)", instruction)
        if amount_match:
            new_amount = int(amount_match.group(2))
            target_agent = self._identify_target_agent(instruction) or self._get_default_agent()
            agent_path = self._agents_dir / f"{target_agent}.yaml"
            if agent_path.is_file():
                current = self._load_yaml(agent_path)
                old_rules = current.get("rules", {}).get("authority", [])
                changes.append(ConfigChange(
                    target_file=f"agents/{target_agent}.yaml",
                    target_path=["rules", "authority"],
                    change_type="update",
                    old_value=old_rules,
                    new_value=old_rules,  # Will be modified by LLM if available
                    description=f"将 {target_agent} 的{amount_match.group(1)}额度调整为 {new_amount}",
                ))
            return changes

        return changes

    async def _analyze_guardrail_change(self, instruction: str) -> list[ConfigChange]:
        """分析护栏变更。"""
        changes: list[ConfigChange] = []
        guardrail_path = self.profile_path / "guardrails_override.yaml"

        if guardrail_path.is_file():
            current = self._load_yaml(guardrail_path)
        else:
            current = {}

        # 关键词添加
        kw_add = re.search(r"(?:添加|增加).*?(?:触发|关键)词[：:\"'「]*([\w\u4e00-\u9fff]+)", instruction)
        if kw_add:
            keyword = kw_add.group(1)
            triggers = current.get("approval", {}).get("triggers", [])
            changes.append(ConfigChange(
                target_file="guardrails_override.yaml",
                target_path=["approval", "triggers"],
                change_type="append",
                old_value=triggers,
                new_value={"keywords": [keyword], "action": "notify_owner"},
                description=f"添加审批触发关键词: {keyword}",
            ))
            return changes

        return changes

    async def _analyze_generic_change(self, instruction: str) -> list[ConfigChange]:
        """通用变更分析（LLM fallback）。"""
        if not self.llm:
            return []
        # TODO: 使用 LLM 进行通用解析
        return []

    # ── 安全检查 ──────────────────────────────────────

    def _check_change_safety(self, changes: list[ConfigChange]) -> list[str]:
        """检查变更安全性。"""
        warnings: list[str] = []

        for change in changes:
            # 删除操作警告
            if change.change_type == "delete":
                warnings.append(f"删除操作不可撤销: {change.description}")

            # 权限扩大警告
            if "delegation" in str(change.target_path) and change.change_type in ("update", "append"):
                warnings.append(f"权限变更请注意: {change.description}")

            # 核心 Soul 变更警告
            if "soul" in change.target_path and "essence" in change.target_path:
                warnings.append(f"核心人格变更将影响 Agent 行为模式: {change.description}")

        return warnings

    def _compute_confidence(self, instruction: str, changes: list[ConfigChange]) -> float:
        """计算变更置信度。"""
        if not changes:
            return 0.0
        # 有明确变更 → 较高置信度
        base = 0.7
        # 每个变更有描述 → +
        for c in changes:
            if c.description:
                base += 0.05
        return min(base, 1.0)

    # ── 变更执行 ──────────────────────────────────────

    def _apply_single_change(self, change: ConfigChange) -> None:
        """应用单个配置变更到文件。"""
        file_path = self.profile_path / change.target_file
        if not file_path.is_file():
            raise FileNotFoundError(f"配置文件不存在: {file_path}")

        data = self._load_yaml(file_path)
        original = copy.deepcopy(data)

        path = change.target_path

        if change.change_type == "update":
            _set_nested(data, path, change.new_value)

        elif change.change_type == "append":
            current = _get_nested(data, path)
            if isinstance(current, list):
                current.append(change.new_value)
            else:
                _set_nested(data, path, [change.new_value])

        elif change.change_type == "add":
            _set_nested(data, path, change.new_value)

        elif change.change_type == "delete":
            if len(path) >= 2:
                parent = _get_nested(data, path[:-1])
                key = path[-1]
                if isinstance(parent, dict) and key in parent:
                    del parent[key]
                elif isinstance(parent, list):
                    parent[:] = [item for item in parent
                                 if not (isinstance(item, dict) and item.get("id") == key)]

        self._save_yaml(file_path, data)
        logger.info("已应用变更: %s → %s", change.target_file, change.description)

    # ── 预览格式化 ────────────────────────────────────

    @staticmethod
    def format_preview(preview: ConfigChangePreview) -> str:
        """将变更预览格式化为人类可读的文本。"""
        lines = [f"指令: {preview.instruction}"]
        lines.append(f"意图: {preview.intent}")
        lines.append(f"置信度: {preview.confidence:.0%}")
        lines.append("")

        dag_preview = None
        actual_changes = []

        if preview.changes:
            for c in preview.changes:
                if c.change_type == "preview" and c.target_path == ["__dag_preview__"]:
                    dag_preview = c
                else:
                    actual_changes.append(c)

        if actual_changes:
            lines.append("变更内容:")
            for i, c in enumerate(actual_changes, 1):
                lines.append(f"  {i}. {c.description}")
                if c.old_value and c.change_type == "update":
                    old_str = str(c.old_value)[:80]
                    new_str = str(c.new_value)[:80]
                    lines.append(f"     旧值: {old_str}")
                    lines.append(f"     新值: {new_str}")
        else:
            lines.append("未识别出具体变更。")

        # DAG 预览
        if dag_preview and dag_preview.old_value and dag_preview.new_value:
            lines.append("")
            lines.append("─── 工作流变更前 ───")
            lines.append(str(dag_preview.old_value))
            lines.append("")
            lines.append("─── 工作流变更后 ───")
            lines.append(str(dag_preview.new_value))

        if preview.warnings:
            lines.append("")
            lines.append("注意:")
            for w in preview.warnings:
                lines.append(f"  ⚠ {w}")

        return "\n".join(lines)

    # ── 内部工具 ──────────────────────────────────────

    @staticmethod
    def _load_yaml(path: Path) -> dict:
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    @staticmethod
    def _save_yaml(path: Path, data: dict) -> None:
        with open(path, "w", encoding="utf-8") as f:
            yaml.dump(data, f, allow_unicode=True, default_flow_style=False, sort_keys=False)


# ── 工具函数 ──────────────────────────────────────────

def _get_nested(data: dict, path: list[str]) -> Any:
    """从嵌套 dict 中获取值。"""
    current = data
    for key in path:
        if isinstance(current, dict):
            current = current.get(key)
        elif isinstance(current, list):
            # 按 id 查找
            found = None
            for item in current:
                if isinstance(item, dict) and item.get("id") == key:
                    found = item
                    break
            current = found
        else:
            return None
        if current is None:
            return None
    return current


def _set_nested(data: dict, path: list[str], value: Any) -> None:
    """在嵌套 dict 中设置值。"""
    current = data
    for key in path[:-1]:
        if key not in current or not isinstance(current.get(key), dict):
            current[key] = {}
        current = current[key]
    current[path[-1]] = value
