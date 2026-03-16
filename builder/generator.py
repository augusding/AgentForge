"""
AgentForge V4 — ProfileGenerator: Profile 配置生成器

将 IntakeData 转化为完整的 GeneratedProfile 配置集合：
- profile.yaml（行业DNA）
- agents/*.yaml（每个岗位→Agent配置，V4 四层架构：Soul/Rules/Identity/Config）
- squads.yaml（小队分组）
- workflows/*.yaml（核心流程→工作流）
- heartbeats.yaml（定时任务）
- guardrails_override.yaml（护栏覆盖）
- 知识库文档

所有 LLM 调用使用 Sonnet (temperature=0.3)，Agent ID 翻译使用 Haiku。
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from builder.models import IntakeData

from builder.models import GeneratedProfile

logger = logging.getLogger(__name__)


class ProfileGenerator:
    """Profile 配置生成器。"""

    def __init__(self, llm_client, templates_dir: str = "builder/templates"):
        self._llm = llm_client
        self._templates_dir = templates_dir
        self._templates: dict[str, dict] = {}
        self._soul_examples: list[dict] = []
        self._load_templates()

    # ── 模板加载 ─────────────────────────────────────────

    def _load_templates(self) -> None:
        """加载所有 prompt 模板和 soul 示例。"""
        tdir = Path(self._templates_dir)
        for name in ("agent_generation", "workflow_generation", "profile_generation",
                      "industry_intelligence"):
            path = tdir / f"{name}.yaml"
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    self._templates[name] = yaml.safe_load(f) or {}

        # soul examples
        examples_path = tdir / "soul_examples.yaml"
        if examples_path.exists():
            with open(examples_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
                self._soul_examples = data.get("examples", [])

    # ── 主入口 ───────────────────────────────────────────

    def load_industry_template(self, template_id: str) -> dict | None:
        """
        加载行业模板用于差异化生成。

        Returns:
            模板详情 dict 或 None
        """
        try:
            from builder.template_loader import TemplateLoader
            loader = TemplateLoader(Path(self._templates_dir) / "industries")
            return loader.get_template_detail(template_id)
        except Exception as e:
            logger.warning("加载行业模板失败: %s — %s", template_id, e)
            return None

    async def generate(self, intake: "IntakeData", template_id: str | None = None,
                       on_progress=None) -> GeneratedProfile:
        """
        生成完整 Profile 配置集合。

        Args:
            intake: IntakeData
            template_id: 可选行业模板 ID，提供时使用模板作为基础进行差异化生成
            on_progress: 可选进度回调 (step: str, progress: int, detail: str)
        """
        def _progress(step: str, pct: int, detail: str = ""):
            if on_progress:
                on_progress(step, pct, detail)
        # 如果指定了模板，先用模板填充 IntakeData 空白字段
        if template_id:
            try:
                from builder.template_loader import TemplateLoader
                loader = TemplateLoader(Path(self._templates_dir) / "industries")
                tmpl = loader.get_template(template_id)
                if tmpl:
                    loader.apply_to_intake(tmpl, intake)
                    logger.info("已应用行业模板: %s", template_id)
            except Exception as e:
                logger.warning("应用模板失败: %s — %s", template_id, e)

        logger.info("开始生成 Profile：行业=%s，岗位=%d，流程=%d",
                     intake.industry, len(intake.roles), len(intake.core_workflows))

        # ★ 阶段 1: 行业情报生成 — 动态生成行业知识包
        _progress("分析行业情报", 10)
        intel = await self._generate_industry_intelligence(intake)
        intel_json = json.dumps(intel, ensure_ascii=False, indent=2) if intel else ""
        logger.info("行业情报生成完成: %d 字段", len(intel) if intel else 0)
        _progress("行业情报完成", 15, f"生成 {len(intel)} 个行业知识字段")

        # 确保至少有一个 CEO 角色
        roles = list(intake.roles)
        has_leader = any(
            r.get("name", "").lower() in ("ceo", "总经理", "总管", "老板", "负责人")
            or "总" in r.get("name", "")
            for r in roles
        )
        if not has_leader:
            roles.insert(0, {
                "name": "总管",
                "responsibilities": "团队管理与最终决策",
                "decision_authority": "最终审批权",
            })

        # 1. 为每个岗位翻译 agent_id — 并行
        import asyncio
        async def _translate_id(role: dict) -> tuple[str, str]:
            name = role.get("name", "")
            aid = await self._to_agent_id(name)
            return name, aid

        id_results = await asyncio.gather(*[_translate_id(r) for r in roles], return_exceptions=True)
        agent_ids: dict[str, str] = {}
        for i, result in enumerate(id_results):
            name = roles[i].get("name", "")
            if isinstance(result, Exception):
                logger.warning("Agent ID 翻译失败: %s — %s", name, result)
                fallback = name.lower().replace(" ", "-")
                agent_ids[name] = f"agent-{abs(hash(fallback)) % 1000}"
            else:
                agent_ids[result[0]] = result[1]

        # ★ 阶段 2: 并行生成 Agents + Workflows（互不依赖）
        _progress("生成 AI Agent 和工作流", 25)
        agents_task = asyncio.create_task(
            self._generate_agents(intake, roles, agent_ids, intel)
        )
        workflows_task = asyncio.create_task(
            self._generate_workflows(intake, roles, agent_ids, intel)
        )
        guardrails_task = asyncio.create_task(
            self._generate_guardrails(intake)
        )

        phase2_results = await asyncio.gather(
            agents_task, workflows_task, guardrails_task, return_exceptions=True
        )
        agents = phase2_results[0] if not isinstance(phase2_results[0], Exception) else {}
        workflows = phase2_results[1] if not isinstance(phase2_results[1], Exception) else {}
        guardrails_yaml = phase2_results[2] if not isinstance(phase2_results[2], Exception) else ""
        for i, r in enumerate(phase2_results):
            if isinstance(r, Exception):
                labels = ["Agents", "Workflows", "Guardrails"]
                logger.error("阶段2 %s 生成失败: %s", labels[i], r)
        _progress("Agent 和工作流生成完成", 55,
                  f"生成 {len(agents)} 个 Agent, {len(workflows)} 条工作流")

        # ★ 阶段 3: 依赖 agents/workflows 结果的步骤 — 并行
        _progress("生成团队配置", 60)
        squads_task = asyncio.create_task(
            self._generate_squads(intake, roles, agent_ids, agents, intel)
        )
        heartbeats_task = asyncio.create_task(
            self._generate_heartbeats(intake, roles, agent_ids, workflows)
        )
        profile_task = asyncio.create_task(
            self._generate_profile(intake, workflows, intel)
        )
        knowledge_task = asyncio.create_task(
            self._generate_knowledge(intake, intel)
        )

        phase3_results = await asyncio.gather(
            squads_task, heartbeats_task, profile_task, knowledge_task, return_exceptions=True
        )
        squads_yaml = phase3_results[0] if not isinstance(phase3_results[0], Exception) else ""
        heartbeats_yaml = phase3_results[1] if not isinstance(phase3_results[1], Exception) else ""
        profile_yaml = phase3_results[2] if not isinstance(phase3_results[2], Exception) else ""
        knowledge_docs = phase3_results[3] if not isinstance(phase3_results[3], Exception) else []
        for i, r in enumerate(phase3_results):
            if isinstance(r, Exception):
                labels = ["Squads", "Heartbeats", "Profile", "Knowledge"]
                logger.error("阶段3 %s 生成失败: %s", labels[i], r)
        _progress("最终整合", 85)

        return GeneratedProfile(
            profile_yaml=profile_yaml,
            squads_yaml=squads_yaml,
            agents=agents,
            workflows=workflows,
            heartbeats_yaml=heartbeats_yaml,
            guardrails_yaml=guardrails_yaml,
            knowledge_docs=knowledge_docs,
            industry_intelligence=intel_json,
        )

    # ── 阶段1: 行业情报生成 ──────────────────────────────

    async def _generate_industry_intelligence(self, intake: "IntakeData") -> dict:
        """
        阶段 1: 基于行业名称和用户描述，LLM 动态生成行业知识包。
        任何行业都能生成，不依赖预建模板。
        """
        tmpl = self._templates.get("industry_intelligence", {})
        system = tmpl.get("system_prompt", "你是行业咨询顾问。只输出 JSON。")
        user_tmpl = tmpl.get("user_prompt_template", "")

        if not user_tmpl:
            logger.warning("industry_intelligence 模板未找到，跳过阶段1")
            return {}

        # 汇总用户已提供的信息作为参考
        user_glossary = ", ".join(
            f"{k}({v})" for k, v in list(intake.glossary.items())[:15]
        ) if intake.glossary else "(用户未提供术语)"

        user_roles = ", ".join(
            r.get("name", "") for r in intake.roles
        ) if intake.roles else "(用户未描述岗位)"

        user_workflows = ", ".join(
            wf.get("name", "") for wf in intake.core_workflows
        ) if intake.core_workflows else "(用户未描述流程)"

        prompt = user_tmpl.format(
            industry=intake.industry or "(未提供)",
            industry_description=intake.industry_description or "(未提供)",
            user_glossary=user_glossary,
            user_roles=user_roles,
            user_workflows=user_workflows,
        )

        try:
            response = await self._llm.chat(
                model_alias="sonnet",
                system=system,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.4,
                max_tokens=4000,
                agent_id="profile-builder",
            )
            # 提取 JSON
            text = response.content.strip()
            # 去掉可能的 ```json 包裹
            if text.startswith("```"):
                text = re.sub(r"^```(?:json)?\s*", "", text)
                text = re.sub(r"\s*```$", "", text)
            intel = json.loads(text)
            logger.info("行业情报: sub_industry=%s, glossary=%d项, team=%d岗",
                        intel.get("sub_industry", "?"),
                        len(intel.get("glossary", {})),
                        len(intel.get("typical_team", [])))
            return intel
        except (json.JSONDecodeError, Exception) as e:
            logger.warning("行业情报生成失败（降级为空知识包）: %s", e)
            return {}

    def _format_intel_context(self, intel: dict) -> str:
        """将行业知识包格式化为可嵌入 Prompt 的文本段落。"""
        if not intel:
            return ""

        parts = []
        parts.append("## 行业情报（由系统自动生成，请基于此知识生成更专业的配置）\n")

        if intel.get("sub_industry"):
            parts.append(f"细分行业：{intel['sub_industry']}")

        if intel.get("glossary"):
            terms = ", ".join(f"{k}({v})" for k, v in list(intel["glossary"].items())[:12])
            parts.append(f"行业术语：{terms}")

        if intel.get("methodologies"):
            methods = "; ".join(
                f"{m['name']}({m.get('description', '')[:60]})"
                for m in intel["methodologies"][:5]
            )
            parts.append(f"行业方法论：{methods}")

        if intel.get("kpis"):
            kpi_str = "; ".join(
                f"{k['name']}({k.get('formula', '')}, 基准: {k.get('benchmark', '')})"
                for k in intel["kpis"][:5]
            )
            parts.append(f"核心KPI：{kpi_str}")

        if intel.get("compliance"):
            comp = "; ".join(intel["compliance"][:5])
            parts.append(f"合规红线：{comp}")

        if intel.get("principles"):
            princ = "; ".join(intel["principles"][:5])
            parts.append(f"行业原则：{princ}")

        if intel.get("typical_team"):
            team_str = "; ".join(
                f"{t['role']}(专业知识: {t.get('industry_knowledge', '')[:50]})"
                for t in intel["typical_team"][:6]
            )
            parts.append(f"典型岗位知识：{team_str}")

        return "\n".join(parts)

    def _format_intel_for_squad(self, intel: dict) -> str:
        """将行业知识包中的团队编组信息格式化。"""
        if not intel or not intel.get("typical_squads"):
            return ""
        parts = ["## 行业参考团队编组\n"]
        for sq in intel["typical_squads"]:
            members = ", ".join(sq.get("member_roles", []))
            parts.append(
                f"- {sq['name']}: 负责人={sq.get('lead_role', '?')}, "
                f"成员=[{members}], 目标={sq.get('focus', '')}"
            )
        if intel.get("kpis"):
            parts.append("\n行业KPI参考:")
            for k in intel["kpis"][:5]:
                parts.append(f"- {k['name']}: {k.get('formula', '')} (基准: {k.get('benchmark', '')})")
        return "\n".join(parts)

    def _format_intel_for_workflow(self, intel: dict) -> str:
        """将行业知识包中的流程和合规信息格式化。"""
        if not intel:
            return ""
        parts = []
        if intel.get("typical_workflows"):
            parts.append("## 行业参考流程\n")
            for wf in intel["typical_workflows"]:
                parts.append(f"- {wf['name']}: {wf.get('steps_summary', '')}")
                if wf.get("gate_points"):
                    parts.append(f"  审核节点: {wf['gate_points']}")
        if intel.get("compliance"):
            parts.append("\n## 合规要求（关键步骤需插入审核）")
            for c in intel["compliance"][:4]:
                parts.append(f"- {c}")
        if intel.get("methodologies"):
            parts.append("\n## 行业方法论（step instruction 应引用）")
            for m in intel["methodologies"][:4]:
                parts.append(f"- {m['name']}: {m.get('description', '')[:80]}")
        return "\n".join(parts)

    # ── profile.yaml ─────────────────────────────────────

    async def _generate_profile(self, intake: "IntakeData", workflows: dict[str, str],
                                intel: dict | None = None) -> str:
        """生成 profile.yaml。"""
        tmpl = self._templates.get("profile_generation", {})
        system = tmpl.get("system_prompt", "你是 Profile 配置专家。只输出 YAML。")
        user_tmpl = tmpl.get("user_prompt_template", "")

        glossary_str = "\n".join(
            f"  {k}: {v}" for k, v in intake.glossary.items()
        ) if intake.glossary else "  (无)"

        workflow_names = ", ".join(workflows.keys()) if workflows else "(无)"

        approval_str = "\n".join(
            f"  - {r.get('scenario', '未知')}: {r.get('approver', '未指定')}"
            for r in intake.approval_rules
        ) if intake.approval_rules else "  (无)"

        prompt = user_tmpl.format(
            company_name=intake.company_name or "(未提供)",
            industry=intake.industry or "(未提供)",
            industry_description=intake.industry_description or "(未提供)",
            glossary=glossary_str,
            workflow_names=workflow_names,
            approval_rules=approval_str,
            compliance_requirements=", ".join(intake.compliance_requirements) or "(无)",
            communication_style=intake.communication_style or "(未设置)",
            priority_focus=intake.priority_focus or "(未设置)",
        )

        # 注入行业情报（术语、KPI、原则等，让 profile.yaml 更专业）
        if intel:
            intel_parts = []
            if intel.get("glossary"):
                extra_terms = "\n".join(
                    f"  {k}: {v}" for k, v in list(intel["glossary"].items())[:12]
                )
                intel_parts.append(f"## 行业情报补充术语\n{extra_terms}")
            if intel.get("kpis"):
                kpi_lines = "\n".join(
                    f"  - {k['name']}: {k.get('formula', '')} (基准: {k.get('benchmark', '')})"
                    for k in intel["kpis"][:6]
                )
                intel_parts.append(f"## 行业情报KPI参考\n{kpi_lines}")
            if intel.get("principles"):
                princ_lines = "\n".join(f"  - {p}" for p in intel["principles"][:8])
                intel_parts.append(f"## 行业情报核心原则\n{princ_lines}")
            if intel.get("compliance"):
                comp_lines = "\n".join(f"  - {c}" for c in intel["compliance"][:5])
                intel_parts.append(f"## 行业情报合规要求\n{comp_lines}")
            if intel_parts:
                prompt = prompt + "\n\n" + "\n\n".join(intel_parts)

        response = await self._llm.chat(
            model_alias="sonnet",
            system=system,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=4096,
            agent_id="profile-builder",
        )

        return self._extract_yaml(response.content)

    # ── Agents ───────────────────────────────────────────

    async def _generate_agents(
        self,
        intake: "IntakeData",
        roles: list[dict],
        agent_ids: dict[str, str],
        intel: dict | None = None,
    ) -> dict[str, str]:
        """为每个岗位并行生成 Agent 配置。"""
        import asyncio

        async def _gen_one(role: dict) -> tuple[str, str, str]:
            name = role.get("name", "")
            aid = agent_ids.get(name, name.lower())
            prompt = self._build_agent_prompt(role, intake, aid, intel)

            response = await self._llm.chat(
                model_alias="sonnet",
                system=self._templates.get("agent_generation", {}).get(
                    "system_prompt",
                    "你是 AgentForge Profile Builder。只输出合法 YAML。",
                ),
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=2000,
                agent_id="profile-builder",
            )

            agent_yaml = self._extract_yaml(response.content)
            agent_yaml = self._ensure_agent_id(agent_yaml, aid)
            logger.info("生成 Agent: %s (%s)", name, aid)
            return aid, name, agent_yaml

        results = await asyncio.gather(*[_gen_one(r) for r in roles], return_exceptions=True)
        agents = {}
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                name = roles[i].get("name", f"role_{i}")
                logger.error("Agent 生成失败 [%s]: %s", name, result)
            else:
                agents[result[0]] = result[2]
        return agents

    def _build_agent_prompt(self, role: dict, intake: "IntakeData", agent_id: str,
                            intel: dict | None = None) -> str:
        """构建单个 Agent 生成 prompt。"""
        tmpl = self._templates.get("agent_generation", {})
        user_tmpl = tmpl.get("user_prompt_template", "")

        # 选择最相关的 soul 示例（V4 四层架构，向下兼容 V3）
        example = self._find_best_example(intake.industry, role.get("name", ""))
        example_yaml = ""
        if example:
            soul = example.get("soul", {})
            if soul:
                # ── V4 四层格式 ──
                rules = example.get("rules", {})
                identity = example.get("identity", {})

                beliefs_str = ""
                for b in soul.get("beliefs", []):
                    beliefs_str += f'    - "{b}"\n'

                example_yaml = f"""参考示例（{example['role']}）：
agent_id: "{example['agent_id']}"
soul:
  essence: |
{self._indent(soul.get('essence', ''), 4)}
  beliefs:
{beliefs_str.rstrip()}
  vibe: |
{self._indent(soul.get('vibe', ''), 4)}
rules:
  methodology: |
{self._indent(rules.get('methodology', ''), 4)}
  collaboration: |
{self._indent(rules.get('collaboration', ''), 4)}
identity:
  display_name: "{identity.get('display_name', '')}"
  avatar_emoji: "{identity.get('avatar_emoji', '')}"
  role_tag: "{identity.get('role_tag', '')}" """
            else:
                # ── V3 兼容格式（旧版 soul_examples）──
                example_yaml = f"""参考示例（{example['role']}）：
agent_id: "{example['agent_id']}"
soul_core: "{example.get('soul_core', '')}"
soul_interface: |
{self._indent(example.get('soul_interface', ''), 2)}
soul_full: |
{self._indent(example.get('soul_full', ''), 2)}"""

        glossary_str = ", ".join(
            f"{k}({v})" for k, v in list(intake.glossary.items())[:10]
        ) if intake.glossary else "(无)"

        collab = role.get("collaborates_with", [])
        collab_str = ", ".join(collab) if isinstance(collab, list) else str(collab)

        # 行业情报上下文（来自阶段1）
        intel_context = self._format_intel_context(intel) if intel else ""

        return user_tmpl.format(
            industry=intake.industry or "(未提供)",
            industry_description=intake.industry_description or "(未提供)",
            glossary=glossary_str,
            role_name=role.get("name", ""),
            responsibilities=role.get("responsibilities", "(未提供)"),
            daily_tasks=role.get("daily_tasks", "(未提供)"),
            skills_required=role.get("skills_required", "(未提供)"),
            experience_tips=role.get("experience_tips", "(未提供)"),
            tools_used=role.get("tools_used", "(未提供)"),
            collaborates_with=collab_str or "(未提供)",
            reports_to=role.get("reports_to", "(未提供)"),
            decision_authority=role.get("decision_authority", "(未提供)"),
            example_agent_yaml=example_yaml,
            industry_intelligence=intel_context,
        )

    def _find_best_example(self, industry: str, role_name: str) -> dict | None:
        """从 soul_examples 中找到最匹配的示例。"""
        if not self._soul_examples:
            return None

        # 优先匹配行业 + 角色相似度
        industry_lower = (industry or "").lower()
        role_lower = (role_name or "").lower()

        best = None
        best_score = -1
        for ex in self._soul_examples:
            score = 0
            if ex.get("industry", "").lower() == industry_lower:
                score += 2
            # 角色名称部分匹配
            ex_role = ex.get("role", "").lower()
            if role_lower in ex_role or ex_role in role_lower:
                score += 3
            # 关键词匹配
            for kw in ("总管", "CEO", "经理", "分析", "运营", "设计", "咨询", "开发"):
                if kw in role_name and kw.lower() in ex_role:
                    score += 1
            if score > best_score:
                best_score = score
                best = ex

        return best

    # ── Squads ───────────────────────────────────────────

    async def _generate_squads(
        self,
        intake: "IntakeData",
        roles: list[dict],
        agent_ids: dict[str, str],
        agents: dict[str, str],
        intel: dict | None = None,
    ) -> str:
        """根据部门和协作关系生成 squads.yaml。"""
        all_agent_ids = list(agents.keys())

        # 构建协作关系描述
        role_desc = []
        for role in roles:
            name = role.get("name", "")
            aid = agent_ids.get(name, "")
            collab = role.get("collaborates_with", [])
            collab_str = ", ".join(collab) if isinstance(collab, list) else str(collab)
            reports = role.get("reports_to", "")
            role_desc.append(
                f"- {name}({aid}): 职责={role.get('responsibilities', '')}, "
                f"协作={collab_str}, 汇报={reports}"
            )
        roles_info = "\n".join(role_desc)

        # 行业情报注入
        intel_squad_ctx = self._format_intel_for_squad(intel) if intel else ""

        prompt = f"""请根据以下岗位信息，为 AgentForge 生成 squads.yaml 配置。

## 行业
{intake.industry or '(未提供)'}

{intel_squad_ctx}

## 所有 Agent ID
{', '.join(all_agent_ids)}

## 岗位信息
{roles_info}

## 输出要求
生成 squads.yaml，包含：
- squads 列表，每个 squad 有：squad_id, name, lead, members, kpi
- squad_id 使用英文小写+短横线
- 一个 Agent 可以属于多个 squad
- 必须有一个 leadership squad
- 每个 squad 要有明确的 KPI

参考格式：
squads:
  - squad_id: "leadership"
    name: "决策层"
    lead: "ceo"
    members: ["ceo", "analyst"]
    kpi: "整体业务目标"

只输出 YAML，不要有其他内容。"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="你是 AgentForge 配置专家。只输出合法 YAML。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=2000,
            agent_id="profile-builder",
        )

        return self._extract_yaml(response.content)

    # ── Workflows ────────────────────────────────────────

    async def _generate_workflows(
        self,
        intake: "IntakeData",
        roles: list[dict],
        agent_ids: dict[str, str],
        intel: dict | None = None,
    ) -> dict[str, str]:
        """将核心流程并行转化为 Workflow 配置。"""
        import asyncio
        if not intake.core_workflows:
            return {}

        # 构建可用 Agent 列表
        agents_desc = "\n".join(
            f"- {agent_ids.get(r.get('name', ''), '?')}: {r.get('name', '')} — {r.get('responsibilities', '')}"
            for r in roles
        )

        tmpl = self._templates.get("workflow_generation", {})
        system = tmpl.get("system_prompt", "你是 Workflow 设计专家。只输出 YAML。")
        user_tmpl = tmpl.get("user_prompt_template", "")

        # 行业情报（合规/方法论/流程参考）
        intel_wf_ctx = self._format_intel_for_workflow(intel) if intel else ""

        async def _gen_one_wf(wf: dict) -> tuple[str, str]:
            wf_name = wf.get("name", "")
            steps = wf.get("steps", [])
            steps_desc = ""
            if steps:
                for s in steps:
                    order = s.get("order", "?")
                    resp = s.get("responsible", "")
                    action = s.get("action", "")
                    output = s.get("output", "")
                    steps_desc += f"  {order}. {resp}: {action}"
                    if output:
                        steps_desc += f" -> {output}"
                    steps_desc += "\n"
            else:
                steps_desc = f"  ({wf.get('description', '')})"

            prompt = user_tmpl.format(
                industry=intake.industry or "(未提供)",
                available_agents=agents_desc,
                workflow_name=wf_name,
                trigger=wf.get("trigger", wf_name),
                description=wf.get("description", ""),
                steps_description=steps_desc,
                exceptions=wf.get("exceptions", "(未提供)"),
                success_criteria=wf.get("success_criteria", "(未提供)"),
            )

            if intel_wf_ctx:
                prompt = prompt + "\n\n" + intel_wf_ctx

            response = await self._llm.chat(
                model_alias="sonnet",
                system=system,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=3000,
                agent_id="profile-builder",
            )

            wf_yaml = self._extract_yaml(response.content)
            wf_id = self._extract_workflow_name(wf_yaml, wf_name)
            logger.info("生成 Workflow: %s -> %s", wf_name, wf_id)
            return wf_id, wf_yaml

        results = await asyncio.gather(*[_gen_one_wf(wf) for wf in intake.core_workflows], return_exceptions=True)
        workflows = {}
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                wf_name = intake.core_workflows[i].get("name", f"workflow_{i}")
                logger.error("Workflow 生成失败 [%s]: %s", wf_name, result)
            else:
                workflows[result[0]] = result[1]
        return workflows

    # ── Heartbeats ───────────────────────────────────────

    async def _generate_heartbeats(
        self,
        intake: "IntakeData",
        roles: list[dict],
        agent_ids: dict[str, str],
        workflows: dict[str, str],
    ) -> str:
        """识别定时任务需求，生成 heartbeats.yaml。"""
        agents_desc = "\n".join(
            f"- {agent_ids.get(r.get('name', ''), '?')}: {r.get('name', '')} — {r.get('responsibilities', '')}"
            for r in roles
        )

        wf_names = ", ".join(workflows.keys()) if workflows else "(无)"

        prompt = f"""请根据以下业务信息，生成 AgentForge heartbeats.yaml 配置。

## 行业
{intake.industry or '(未提供)'}
{intake.industry_description or ''}

## 可用 Agent
{agents_desc}

## 已有工作流
{wf_names}

## 输出要求
生成 heartbeats.yaml，定义定时自动执行的任务：
- 每个 heartbeat 包含：name, schedule(cron), trigger_type("cron"), agent, instruction, notify, enabled
- schedule 使用标准 cron 表达式
- 典型的定时任务：日报/周报生成、数据监控、异常检测、定期检查
- 至少生成 3 个 heartbeat
- notify 可选 ["log"] 或 ["feishu", "log"]

参考格式：
heartbeats:
  - name: "daily-report"
    schedule: "0 9 * * *"
    trigger_type: "cron"
    agent: "analyst"
    instruction: "生成每日业务报告..."
    notify: ["log"]
    enabled: true

只输出 YAML，不要有其他内容。"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="你是 AgentForge 配置专家。只输出合法 YAML。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=2000,
            agent_id="profile-builder",
        )

        return self._extract_yaml(response.content)

    # ── Guardrails ───────────────────────────────────────

    async def _generate_guardrails(self, intake: "IntakeData") -> str:
        """根据规则和敏感信息生成 guardrails_override.yaml。"""
        sensitive_str = ", ".join(intake.sensitive_info) if intake.sensitive_info else "(无)"
        approval_str = "\n".join(
            f"  - {r.get('scenario', '')}: {r.get('approver', '')}"
            for r in intake.approval_rules
        ) if intake.approval_rules else "  (无)"
        compliance_str = ", ".join(intake.compliance_requirements) if intake.compliance_requirements else "(无)"

        prompt = f"""请根据以下业务规则信息，生成 AgentForge guardrails_override.yaml 配置。

## 行业
{intake.industry or '(未提供)'}

## 敏感信息
{sensitive_str}

## 审批规则
{approval_str}

## 合规要求
{compliance_str}

## 输出要求
生成 guardrails_override.yaml，包含：
- sensitive_keywords: 与行业相关的敏感关键词列表
- forbidden_actions: 明确禁止的行为
- approval_required: 需要审批的场景，每个有 keywords 和 reason
- pii_patterns: 需要保护的个人/商业隐私信息类型

参考格式：
guardrails_override:
  sensitive_keywords:
    - "关键词1"
  forbidden_actions:
    - "禁止行为1"
  approval_required:
    - keywords: ["关键词"]
      reason: "原因"
  pii_patterns:
    - "隐私类型1"

只输出 YAML，不要有其他内容。"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="你是 AgentForge 安全配置专家。只输出合法 YAML。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=1500,
            agent_id="profile-builder",
        )

        return self._extract_yaml(response.content)

    # ── Knowledge Docs ───────────────────────────────────

    async def _generate_knowledge(self, intake: "IntakeData",
                                  intel: dict | None = None) -> list[dict]:
        """生成知识库文档（术语表、经验 tips、行业情报）。"""
        docs: list[dict] = []

        # 0. 行业情报文档（阶段1生成的知识包）
        if intel:
            intel_md = "# 行业情报\n\n"
            if intel.get("sub_industry"):
                intel_md += f"**细分行业**: {intel['sub_industry']}\n\n"
            if intel.get("glossary"):
                intel_md += "## 行业术语\n\n"
                for term, desc in intel["glossary"].items():
                    intel_md += f"- **{term}**: {desc}\n"
                intel_md += "\n"
            if intel.get("methodologies"):
                intel_md += "## 行业方法论\n\n"
                for m in intel["methodologies"]:
                    intel_md += f"### {m['name']}\n{m.get('description', '')}\n"
                    if m.get("used_by"):
                        intel_md += f"主要使用者: {m['used_by']}\n"
                    intel_md += "\n"
            if intel.get("kpis"):
                intel_md += "## 核心KPI\n\n"
                for k in intel["kpis"]:
                    intel_md += f"- **{k['name']}**: {k.get('formula', '')} (基准: {k.get('benchmark', '')})\n"
                intel_md += "\n"
            if intel.get("compliance"):
                intel_md += "## 合规要求\n\n"
                for c in intel["compliance"]:
                    intel_md += f"- {c}\n"
                intel_md += "\n"
            if intel.get("principles"):
                intel_md += "## 行业原则\n\n"
                for p in intel["principles"]:
                    intel_md += f"- {p}\n"
                intel_md += "\n"
            docs.append({"name": "industry_intelligence.md", "content": intel_md})

        # 1. 术语表文档
        if intake.glossary:
            glossary_md = "# 行业术语表\n\n"
            for term, desc in intake.glossary.items():
                glossary_md += f"## {term}\n{desc}\n\n"
            docs.append({"name": "glossary.md", "content": glossary_md})

        # 2. 业务经验文档（从角色经验中提取）
        tips_parts = []
        for role in intake.roles:
            tips = role.get("experience_tips", "")
            if tips:
                tips_parts.append(f"## {role.get('name', '未知岗位')}\n{tips}")
        if tips_parts:
            tips_md = "# 业务经验与窍门\n\n" + "\n\n".join(tips_parts)
            docs.append({"name": "experience_tips.md", "content": tips_md})

        # 3. 业务规则文档
        rules_parts = []
        if intake.approval_rules:
            rules_parts.append("## 审批规则")
            for r in intake.approval_rules:
                rules_parts.append(f"- **{r.get('scenario', '')}**: {r.get('approver', '')} 审批")
        if intake.sensitive_info:
            rules_parts.append("\n## 敏感信息")
            for s in intake.sensitive_info:
                rules_parts.append(f"- {s}")
        if intake.compliance_requirements:
            rules_parts.append("\n## 合规要求")
            for c in intake.compliance_requirements:
                rules_parts.append(f"- {c}")
        if rules_parts:
            rules_md = "# 业务规则\n\n" + "\n".join(rules_parts)
            docs.append({"name": "business_rules.md", "content": rules_md})

        return docs

    # ── YAML 提取与修复 ──────────────────────────────────

    def _extract_yaml(self, llm_output: str) -> str:
        """从 LLM 输出中提取 YAML，处理格式问题。"""
        text = llm_output.strip()

        # 去掉 markdown yaml 代码块
        if "```yaml" in text or "```yml" in text:
            match = re.search(r"```(?:yaml|yml)\s*\n(.*?)```", text, re.DOTALL)
            if match:
                text = match.group(1).strip()
        elif text.startswith("```"):
            lines = text.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            text = "\n".join(lines).strip()

        # 验证 YAML 语法
        try:
            yaml.safe_load(text)
        except yaml.YAMLError as e:
            logger.warning("YAML 语法问题，尝试修复: %s", e)
            text = self._fix_yaml(text)

        return text

    @staticmethod
    def _fix_yaml(text: str) -> str:
        """尝试修复常见的 YAML 问题。"""
        lines = text.split("\n")
        fixed = []
        for line in lines:
            # 修复缺少引号的特殊字符
            stripped = line.lstrip()
            if stripped.startswith("- ") and ": " in stripped:
                # list item with colon — probably fine
                pass
            # 移除明显的非 YAML 行（LLM 可能输出解释文字）
            if stripped and not stripped.startswith("#") and not stripped.startswith("-"):
                # 检查是否像 YAML key-value
                if ":" not in stripped and not line.startswith(" "):
                    continue  # 跳过非 YAML 行
            fixed.append(line)

        result = "\n".join(fixed)
        # 再次验证
        try:
            yaml.safe_load(result)
        except yaml.YAMLError:
            pass  # 返回尽力修复的结果
        return result

    @staticmethod
    def _ensure_agent_id(agent_yaml: str, expected_id: str) -> str:
        """确保 agent YAML 中的 agent_id 与预期一致。"""
        try:
            data = yaml.safe_load(agent_yaml)
            if isinstance(data, dict) and data.get("agent_id") != expected_id:
                data["agent_id"] = expected_id
                return yaml.dump(data, allow_unicode=True, default_flow_style=False, sort_keys=False)
        except yaml.YAMLError:
            pass
        return agent_yaml

    @staticmethod
    def _extract_workflow_name(wf_yaml: str, fallback_name: str) -> str:
        """从 workflow YAML 中提取 name 字段。"""
        try:
            data = yaml.safe_load(wf_yaml)
            if isinstance(data, dict) and data.get("name"):
                return data["name"]
        except yaml.YAMLError:
            pass
        # 用中文名转换
        name = fallback_name.lower().replace(" ", "-")
        # 如果是中文，直接用拼音式简化
        if any("\u4e00" <= c <= "\u9fff" for c in name):
            return f"workflow-{abs(hash(name)) % 10000}"
        return name

    # ── Agent ID 翻译 ────────────────────────────────────

    async def _to_agent_id(self, role_name: str) -> str:
        """将中文岗位名翻译为英文 agent_id。"""
        # 常见的快速映射
        quick_map = {
            "CEO": "ceo", "总经理": "ceo", "总管": "ceo", "老板": "ceo", "负责人": "ceo",
            "选品经理": "sourcing-manager", "选品": "sourcing-manager",
            "客服": "cs", "客服专家": "cs", "客服经理": "cs-manager",
            "数据分析师": "analyst", "分析师": "analyst",
            "文案运营": "content", "内容运营": "content", "文案": "content",
            "广告优化师": "ad-optimizer", "广告": "ad-optimizer",
            "产品经理": "pm", "项目经理": "pm",
            "开发工程师": "developer", "工程师": "developer", "程序员": "developer",
            "设计师": "designer", "UI设计": "designer",
            "运营": "operations", "运营经理": "operations-manager",
            "市场": "marketing", "市场经理": "marketing-manager",
            "销售": "sales", "销售经理": "sales-manager",
            "财务": "finance", "财务经理": "finance-manager",
            "人事": "hr", "HR": "hr",
            "法务": "legal",
            "物流": "logistics", "仓管": "logistics",
        }

        if role_name in quick_map:
            return quick_map[role_name]

        # 用 LLM 翻译
        tmpl = self._templates.get("agent_generation", {})
        id_prompt = tmpl.get("agent_id_prompt", "")
        if id_prompt:
            prompt = id_prompt.format(role_name=role_name)
        else:
            prompt = f"将中文岗位名翻译为英文agent_id（小写+短横线）：{role_name}\n只输出agent_id。"

        try:
            response = await self._llm.chat(
                model_alias="haiku",
                system="只输出一个英文agent_id，全小写，用短横线连接。不要有其他内容。",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=30,
                agent_id="profile-builder",
            )
            result = response.content.strip().strip('"').strip("'").lower()
            # 确保格式正确
            result = re.sub(r"[^a-z0-9-]", "-", result)
            result = re.sub(r"-+", "-", result).strip("-")
            return result or f"agent-{abs(hash(role_name)) % 1000}"
        except Exception as e:
            logger.warning("Agent ID 翻译失败: %s", e)
            return f"agent-{abs(hash(role_name)) % 1000}"

    # ── 工具方法 ─────────────────────────────────────────

    @staticmethod
    def _indent(text: str, spaces: int) -> str:
        """给文本每行添加缩进。"""
        prefix = " " * spaces
        return "\n".join(prefix + line for line in text.strip().split("\n"))
