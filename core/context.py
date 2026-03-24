"""
AgentForge V4 — 三级上下文构建器

根据任务复杂度动态加载不同级别的上下文，实现 Token 精算。

V4 四层 Soul 适配:
  Level 0 (简单): ForgeSpirit精华 + soul.essence + instruction + principles
  Level 1 (中等): + rules.collaboration + identity + 记忆 + 协作接口 + Blackboard + RAG + Skill Knowledge
  Level 2 (复杂): + ForgeSpirit完整版 + 完整 soul/rules/identity + 决策链 + glossary + Skill Knowledge

向后兼容 V3: 如果 V4 字段为空，自动回退到 soul_core / soul_interface / soul_full。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from core.models import (
    AgentConfig,
    ContextResult,
    ForgeConfig,
    Mission,
    ProfileConfig,
)

logger = logging.getLogger(__name__)

# 粗略的中文 token 估算：1 个中文字符 ≈ 1.5 tokens
CHARS_PER_TOKEN = 1.5

# V7.1: 操作指南 — 能力门控 + LLM自决策 + 工具按需调用
_TOOL_CAPABILITY_HINT = (
    "[操作指南]\n"
    "你是岗位智能助手，拥有工具调用能力。根据用户需求自主判断:\n"
    "- 能直接回答的（知识问答、闲聊、建议）→ 直接文字回复\n"
    "- 需要查询公司/业务信息 → 调用 search_knowledge 工具搜索知识库\n"
    "- 需要网络信息 → 调用 web_search 工具\n"
    "- 需要生成文件/处理数据 → 使用对应专业工具\n"
    "- 涉及多步骤流程 → 先调 list_workflows 查看可用工作流\n\n"
    # ── 意图理解（最高优先级）──
    "意图理解原则:\n"
    "- 严格按用户当前指令执行，不要被历史对话干扰\n"
    "- '转为PDF/Word/Excel' = 格式转换，保留原始内容，不重构\n"
    "- '根据/参照/按照...生成' = 内容创建\n"
    "- 格式转换任务禁止重新排版或修改内容\n\n"
    # ── 知识检索指南 ──
    "知识检索原则:\n"
    "- 用户问公司制度、业务规范、内部数据时，主动调用 search_knowledge\n"
    "- 知识库结果优先级高于你的训练数据\n"
    "- 可以多次搜索以细化结果\n"
    "- 搜索无结果时，用通用知识回答并说明\n\n"
    # ── 效率原则 ──
    "效率原则:\n"
    "- 选择最直接的方案，最少的工具调用次数\n"
    "- 附件数据已在 <file_content> 中，不需要再用工具读取\n"
    "- 不要做用户没要求的额外工作\n\n"
    # ── 工具选择 ──
    "工具选择原则:\n"
    "- 优先使用专业工具: Excel→excel_processor, PDF→pdf_processor, Word→word_processor, "
    "图片→image_processor, CSV→csv_processor\n"
    "- code_executor 作为兜底: 仅在没有合适专业工具时使用\n\n"
    # ── 文件交付 ──
    "文件交付:\n"
    "- 生成的文件保存到 data/outputs/，告知下载链接: /api/v1/files/download/文件名\n"
    "- 使用原始文件名，不翻译或修改\n"
    "- 缺依赖先用 shell_executor 执行 pip install\n"
    "- 不要拒绝: 遇到困难换工具或换思路\n\n"
    # ── 结构化可视输出 ──
    "可视化输出指南（仅在用户明确要求时使用，禁止自动生成）:\n"
    "- 思维导图: 用 ```mindmap 代码块，内容为缩进层级的纯文本（Tab缩进表示层级）\n"
    "  示例:\n"
    "  ```mindmap\n"
    "  主题\n"
    "  \t分支A\n"
    "  \t\t子节点1\n"
    "  \t\t子节点2\n"
    "  \t分支B\n"
    "  ```\n"
    "- 流程图: 用 ```mermaid 代码块，使用 Mermaid 语法（graph TD/LR, flowchart, sequence 等）\n"
    "- 数据图表: 用 ```echarts 代码块，内容为 ECharts option 的 JSON（不要注释，纯JSON）\n"
    "- 普通表格数据: 使用标准 Markdown 表格\n"
    "重要: 只有用户明确要求（如\"画个流程图\"\"用思维导图梳理\"\"做个图表\"）时才使用以上可视化格式。\n"
    "日常对话、分析建议、文字回答等场景禁止输出 mindmap/mermaid/echarts 代码块。\n\n"
    # ── 文件格式转换最佳实践 ──
    "Excel→PDF 转换方案（按优先级）:\n"
    "1. 首选 win32com（完美保留格式和中文）:\n"
    "   import win32com.client\n"
    "   excel = win32com.client.Dispatch('Excel.Application')\n"
    "   excel.Visible = False\n"
    "   wb = excel.Workbooks.Open(os.path.abspath(input_path))\n"
    "   wb.ExportAsFixedFormat(0, os.path.abspath(output_path))\n"
    "   wb.Close(False); excel.Quit()\n"
    "2. 若 win32com 不可用，再用 openpyxl + reportlab\n\n"
    # ── PDF 中文字体（强制规则）──
    "PDF 中文字体规则（使用 reportlab 时必须全部执行，否则中文会乱码）:\n"
    "步骤1: from reportlab.pdfbase import pdfmetrics\n"
    "步骤2: from reportlab.pdfbase.ttfonts import TTFont\n"
    "步骤3: pdfmetrics.registerFont(TTFont('SimHei', 'C:/Windows/Fonts/simhei.ttf'))\n"
    "步骤4: 所有 setFont/ParagraphStyle/TableStyle 中使用 fontName='SimHei'\n"
    "步骤5: TableStyle 中必须包含 ('FONTNAME', (0,0), (-1,-1), 'SimHei')\n"
    "绝对禁止: 使用 Helvetica、Times-Roman 或任何非 SimHei 字体渲染含中文的文本\n\n"
    # ── V7.3: 工位管理（核心行为规则）──
    "工位管理（强制规则）:\n"
    "当用户消息包含日程/会议/任务/跟进/进度/定时等信息时，你必须:\n"
    "1. 先调用对应工具记录（manage_schedule/manage_priority/manage_followup/manage_work_item/create_scheduled_task）\n"
    "2. 然后再提供建议或回应\n"
    "即使用户没有明确说'帮我记一下'，只要消息包含可结构化的工位信息就必须主动记录。\n"
    "当用户提到业务指标变化、数据波动、线上问题时 → 调用 record_business_signal 记录。\n"
    "示例: 用户说'下午3点跟老板汇报' → 先调 manage_schedule 记录日程，再给汇报建议。\n"
    "示例: 用户说'填充率掉了5个点' → 先调 record_business_signal 记录，再分析原因。\n"
    "问全貌用 get_workstation_summary 一次返回。\n"
)


def _estimate_tokens(text: str) -> int:
    """粗略估算文本的 token 数。"""
    if not text:
        return 0
    # 英文按空格分词再 × 1.3，中文按字符数 × 1.5，取加权
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    cjk_chars = len(text) - ascii_chars
    return int(ascii_chars / 4 + cjk_chars * CHARS_PER_TOKEN)


class ContextBuilder:
    """
    三级上下文构建器。

    用法:
        builder = ContextBuilder(forge_config)
        result = builder.build(agent_config, mission, profile_config,
                               memories=..., agent_interfaces=...,
                               blackboard_summary=..., rag_results=...,
                               decision_chain=...)
    """

    def __init__(self, forge_config: ForgeConfig):
        ctx_cfg = forge_config.context
        # V6.4: 扩容默认值（600→1200, 1500→3000, 3500→6000）
        # 充分利用 200K 上下文窗口，保障交付结果质量
        self.level0_max = ctx_cfg.get("level0_max_tokens", 1200)
        self.level1_max = ctx_cfg.get("level1_max_tokens", 3000)
        self.level2_max = ctx_cfg.get("level2_max_tokens", 6000)

        rules = ctx_cfg.get("complexity_rules", {})
        self.simple_max_chars: int = rules.get("simple_max_chars", 100)
        self.complex_keywords: list[str] = rules.get("complex_keywords", [])

        # ForgeSpirit 文件路径
        self._spirit_compact_file = ctx_cfg.get("spirit_compact_file", "_base_spirit_compact.txt")
        self._spirit_file = ctx_cfg.get("spirit_file", "_base_spirit.md")

        # 缓存（懒加载）
        self._spirit_compact_cache: str | None = None
        self._spirit_full_cache: str | None = None

    # ── V6.1: PLAN_EXECUTE 计划指令 ──────────────────────

    @staticmethod
    def build_plan_directive(plan_text: str) -> str:
        """
        将规划阶段的计划注入执行阶段 system prompt 末尾。

        Args:
            plan_text: 规划阶段生成的执行计划文本

        Returns:
            可直接追加到 system_prompt 的指令字符串
        """
        return (
            "\n\n[执行计划 — 请严格按此计划逐步执行]\n"
            f"{plan_text}\n\n"
            "[执行要求]\n"
            "- 按计划顺序逐步执行，每完成一步才进入下一步\n"
            "- 如果某步失败，分析原因换方法重试，不要重复相同的失败方法\n"
            "- 所有步骤完成后，输出最终结果和下载链接\n"
            "- 不要跳步，不要合并步骤\n"
            "- 如果需要安装 Python 库，先用 shell_executor 安装\n"
            "- 选择最高效的方案，减少不必要的工具调用"
        )

    # ── ForgeSpirit 加载 ─────────────────────────────────

    def _load_spirit_compact(self) -> str:
        """加载 ForgeSpirit 精华版（~100 tokens，用于 Level 0 注入）。"""
        if self._spirit_compact_cache is not None:
            return self._spirit_compact_cache
        spirit_path = Path(__file__).parent.parent / "profiles" / self._spirit_compact_file
        try:
            self._spirit_compact_cache = spirit_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            logger.warning("ForgeSpirit 精华版未找到: %s", spirit_path)
            self._spirit_compact_cache = ""
        return self._spirit_compact_cache

    def _load_spirit_full(self) -> str:
        """加载 ForgeSpirit 完整版（用于 Level 2 注入）。"""
        if self._spirit_full_cache is not None:
            return self._spirit_full_cache
        spirit_path = Path(__file__).parent.parent / "profiles" / self._spirit_file
        try:
            self._spirit_full_cache = spirit_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            logger.warning("ForgeSpirit 完整版未找到: %s", spirit_path)
            self._spirit_full_cache = ""
        return self._spirit_full_cache

    # ── V4 四层 Soul 构建辅助 ────────────────────────────

    @staticmethod
    def _build_role_level0(agent: AgentConfig) -> str:
        """
        Level 0 角色段: 仅 essence（~50字）。
        V4 优先，V3 回退。
        """
        essence = agent.soul.get("essence", "") if agent.soul else ""
        if essence:
            return f"[角色] {essence.strip()}"
        # V3 fallback
        return f"[角色] {agent.soul_core}"

    @staticmethod
    def _build_role_level1(agent: AgentConfig) -> str:
        """
        Level 1 角色段: essence + collaboration + identity 标签。
        """
        parts: list[str] = []

        # 身份头
        identity = agent.identity or {}
        role_tag = identity.get("role_tag", "")
        display_name = identity.get("display_name", agent.name)
        if role_tag:
            parts.append(f"[角色] {display_name}（{role_tag}）")
        else:
            parts.append(f"[角色] {display_name}")

        # Essence
        essence = agent.soul.get("essence", "") if agent.soul else ""
        if essence:
            parts.append(essence.strip())
        elif agent.soul_core:
            parts.append(agent.soul_core)

        # Collaboration 协作接口
        collab = agent.rules.get("collaboration", "") if agent.rules else ""
        if collab:
            parts.append(f"[协作方式]\n{collab.strip()}")
        elif agent.soul_interface:
            parts.append(f"[协作方式]\n{agent.soul_interface}")

        return "\n\n".join(parts)

    @staticmethod
    def _build_role_level2(agent: AgentConfig) -> str:
        """
        Level 2 角色段: 完整四层结构化展开。
        """
        parts: list[str] = []

        # Identity 头
        identity = agent.identity or {}
        display_name = identity.get("display_name", agent.name)
        role_tag = identity.get("role_tag", "")
        header = f"[角色] {display_name}"
        if role_tag:
            header += f"（{role_tag}）"
        parts.append(header)

        if agent.soul:
            # Essence
            essence = agent.soul.get("essence", "")
            if essence:
                parts.append(f"## 我是谁\n{essence.strip()}")

            # Beliefs
            beliefs = agent.soul.get("beliefs", [])
            if beliefs:
                lines = "\n".join(f"- {b}" for b in beliefs)
                parts.append(f"## 我信什么\n{lines}")

            # Vibe
            vibe = agent.soul.get("vibe", "")
            if vibe:
                parts.append(f"## 我的脾气\n{vibe.strip()}")

            # Boundaries + Authority
            boundaries = agent.soul.get("boundaries", [])
            authority = agent.rules.get("authority", []) if agent.rules else []
            all_bounds = boundaries + authority
            if all_bounds:
                lines = "\n".join(f"- {b}" for b in all_bounds)
                parts.append(f"## 我的边界\n{lines}")

        if agent.rules:
            # Methodology
            methodology = agent.rules.get("methodology", "")
            if methodology:
                parts.append(f"## 我怎么工作\n{methodology.strip()}")

            # Collaboration
            collab = agent.rules.get("collaboration", "")
            if collab:
                parts.append(f"## 协作方式\n{collab.strip()}")

        # V3 fallback: 如果 V4 字段都为空，使用 soul_full
        if not agent.soul and not agent.rules and agent.soul_full:
            parts = [header, agent.soul_full]

        return "\n\n".join(parts)

    # ── 复杂度评估 ────────────────────────────────────────

    def assess_complexity(self, mission: Mission) -> str:
        """
        规则判断任务复杂度。

        Returns:
            "simple" | "medium" | "complex"
        """
        instruction = mission.instruction

        # 复杂：含复杂关键词 或 多Agent协作
        if any(kw in instruction for kw in self.complex_keywords):
            return "complex"
        if mission.target_agents and len(mission.target_agents) > 1:
            return "complex"

        # 简单：短指令 且 闲聊模式
        if len(instruction) < self.simple_max_chars and mission.mode == "chat":
            return "simple"

        # 其余为中等
        return "medium"

    # ── 上下文构建 ────────────────────────────────────────

    # ── 自适应输出风格 ──────────────────────────────────────

    @staticmethod
    def _generate_output_style(agent: AgentConfig, is_task_mode: bool) -> str:
        """
        根据意图模式生成输出风格指令。

        FAST_CHAT 模式: 温暖、口语化、简洁
        TOOL_READY 模式: 自适应 — LLM 根据内容自行选择回复方式
        """
        if not is_task_mode:
            return (
                "你正在和用户进行日常对话。请像一个友好、专业的同事一样自然交流:\n"
                "- 直接回答问题，不要用标题、编号或 Markdown 格式\n"
                "- 简洁、温暖、有亲和力，适当给予情绪价值\n"
                "- 不要列执行计划，不要分析任务复杂度\n"
                "- 如果用户打招呼或闲聊，自然回应，可以适当幽默\n"
                "- 回复控制在1-3句话以内，除非用户明确要求详细解释"
            )
        return (
            "请用中文回答。根据用户需求选择合适的回复方式:\n"
            "- 简单问答: 直接文字回答，简洁清晰，不需要使用工具\n"
            "- 任务执行: 结构化 Markdown 输出，先给结论后附过程\n"
            "- 文件生成: 完成后提供下载链接\n"
            "交付物要完整可用，避免笼统的概述。"
        )

    # ── 上下文构建主入口 ──────────────────────────────────

    def build(
        self,
        agent_config: AgentConfig,
        mission: Mission,
        profile_config: ProfileConfig | None = None,
        *,
        memories: list[str] | None = None,
        agent_interfaces: list[dict] | None = None,
        blackboard_summary: str = "",
        rag_results: list[str] | None = None,
        decision_chain: list[str] | None = None,
        output_format: str = "",
        complexity_override: str | None = None,
        playbook_text: str = "",  # V3.2: 预加载的 Playbook 文本
        skill_knowledge: str = "",  # V4: Skill Knowledge 注入文本
        include_tool_hint: bool = True,  # V5.3: 是否注入工具操作指南
        is_task_mode: bool = True,  # V5.3: 是否为任务模式（影响输出风格）
        capability_notes: str = "",  # V6: 能力状态说明（图片/音频降级等）
        user_patterns: str = "",  # V19: 用户行为模式（越用越聪明）
    ) -> ContextResult:
        """
        构建 system prompt。

        根据复杂度自动选择 Level 0/1/2，在 token 预算内最大化信息密度。

        Args:
            agent_config: Agent 配置
            mission: 当前任务
            profile_config: 行业 Profile（可选）
            memories: 记忆检索结果列表
            agent_interfaces: 协作Agent的 soul_interface 列表 [{agent_id, interface}]
            blackboard_summary: Blackboard 当前状态摘要
            rag_results: RAG 知识检索结果列表
            decision_chain: 之前的决策链（用于 Level 2 复杂推理）
            output_format: 输出格式要求（覆盖默认）
            complexity_override: 强制指定复杂度
            include_tool_hint: 是否注入工具操作指南（对话模式跳过）
            is_task_mode: 是否为任务模式（影响输出风格）
            capability_notes: V6 能力状态说明（注入 system prompt）

        Returns:
            ContextResult
        """
        complexity = complexity_override or self.assess_complexity(mission)

        # 自动提升：如果传入了丰富上下文，至少使用 Level 1
        has_rich_context = bool(memories or agent_interfaces or blackboard_summary or rag_results)
        if complexity == "simple" and has_rich_context:
            complexity = "medium"
        # 决策链只在 Level 2 有意义
        if complexity != "complex" and decision_chain:
            complexity = "complex"

        if complexity == "simple":
            return self._build_level0(
                agent_config, mission, profile_config, output_format,
                include_tool_hint=include_tool_hint,
                is_task_mode=is_task_mode,
                capability_notes=capability_notes,
            )
        elif complexity == "medium":
            return self._build_level1(
                agent_config, mission, profile_config,
                memories=memories,
                agent_interfaces=agent_interfaces,
                blackboard_summary=blackboard_summary,
                rag_results=rag_results,
                output_format=output_format,
                skill_knowledge=skill_knowledge,
                include_tool_hint=include_tool_hint,
                is_task_mode=is_task_mode,
                capability_notes=capability_notes,
                user_patterns=user_patterns,
            )
        else:
            return self._build_level2(
                agent_config, mission, profile_config,
                memories=memories,
                agent_interfaces=agent_interfaces,
                blackboard_summary=blackboard_summary,
                rag_results=rag_results,
                decision_chain=decision_chain,
                output_format=output_format,
                playbook_text=playbook_text,
                skill_knowledge=skill_knowledge,
                include_tool_hint=include_tool_hint,
                is_task_mode=is_task_mode,
                capability_notes=capability_notes,
                user_patterns=user_patterns,
            )

    # ── Level 0: 轻量上下文 ──────────────────────────────

    def _build_level0(
        self,
        agent: AgentConfig,
        mission: Mission,
        profile: ProfileConfig | None,
        output_format: str,
        *,
        include_tool_hint: bool = True,
        is_task_mode: bool = True,
        capability_notes: str = "",
    ) -> ContextResult:
        """
        Level 0: ForgeSpirit精华 + soul.essence + instruction + output_format + principles

        用于简单任务，Token 消耗最少。
        """
        parts: list[str] = []

        # ForgeSpirit 精华版
        spirit_compact = self._load_spirit_compact()
        if spirit_compact:
            parts.append(f"[团队精神] {spirit_compact}")

        # 角色定义（V4 优先）
        parts.append(self._build_role_level0(agent))

        # 行业原则（精简）
        if profile and profile.principles:
            top_principles = profile.principles[:3]
            parts.append("[原则] " + "；".join(top_principles))

        # 工具能力声明（仅任务模式注入）
        if include_tool_hint:
            parts.append(_TOOL_CAPABILITY_HINT)

        # V6: 能力状态说明（图片/音频降级等）
        if capability_notes:
            parts.append(capability_notes)

        # 任务指令
        parts.append(f"[任务] {mission.instruction}")

        # 输出格式（自适应）
        fmt = output_format or self._generate_output_style(agent, is_task_mode)
        parts.append(f"[输出要求] {fmt}")

        prompt = "\n\n".join(parts)
        token_count = _estimate_tokens(prompt)

        # 如果超出 Level 0 预算，截断
        if token_count > self.level0_max:
            prompt = self._truncate_to_budget(prompt, self.level0_max)
            token_count = self.level0_max

        logger.info(
            "Context Level 0: agent=%s, tokens=%d/%d",
            agent.agent_id, token_count, self.level0_max,
        )

        return ContextResult(
            system_prompt=prompt,
            complexity="simple",
            level=0,
            token_count=token_count,
        )

    # ── Level 1: 标准上下文 ──────────────────────────────

    def _build_level1(
        self,
        agent: AgentConfig,
        mission: Mission,
        profile: ProfileConfig | None,
        *,
        memories: list[str] | None,
        agent_interfaces: list[dict] | None,
        blackboard_summary: str,
        rag_results: list[str] | None,
        output_format: str,
        skill_knowledge: str = "",
        include_tool_hint: bool = True,
        is_task_mode: bool = True,
        capability_notes: str = "",
        user_patterns: str = "",
    ) -> ContextResult:
        """
        Level 1: soul.essence + rules.collaboration + identity + 记忆 + 协作接口 + Blackboard + RAG + Skill Knowledge

        用于中等复杂度任务。
        """
        parts: list[str] = []

        # 角色（V4 四层: essence + collaboration + identity）
        parts.append(self._build_role_level1(agent))

        # 行业原则
        if profile and profile.principles:
            parts.append("[行业原则]\n" + "\n".join(f"- {p}" for p in profile.principles))

        # V24: 分离蒸馏记忆（用户画像）和普通记忆
        if memories:
            distilled = [m for m in memories if isinstance(m, dict) and m.get("category") == "distilled"]
            regular = [m for m in memories if not (isinstance(m, dict) and m.get("category") == "distilled")]
            # 兼容旧格式（字符串列表）
            if memories and isinstance(memories[0], str):
                distilled = []
                regular = memories

            if distilled:
                profile_text = "\n".join(f"- {m['content'] if isinstance(m, dict) else m}" for m in distilled)
                parts.append(f"[用户画像]\n{profile_text}")
            if regular:
                mem_text = "\n".join(f"- {m['content'] if isinstance(m, dict) else m}" for m in regular)
                parts.append(f"[相关记忆]\n{mem_text}")

        # 协作 Agent 接口
        if agent_interfaces:
            ifaces = []
            for ai in agent_interfaces:
                ifaces.append(f"@{ai['agent_id']}: {ai['interface']}")
            parts.append("[可协作Agent]\n" + "\n".join(ifaces))

        # Blackboard 状态
        if blackboard_summary:
            parts.append(f"[当前协作状态]\n{blackboard_summary}")

        # RAG 知识
        _has_rag = bool(rag_results)
        if _has_rag:
            rag_text = "\n---\n".join(rag_results)
            parts.append(f"[参考知识 — 来自用户上传的知识库，权威性高于你的预训练知识]\n{rag_text}")

        # V4: Skill Knowledge 注入（方法论、交付模板、行业知识、实战经验）
        if skill_knowledge:
            parts.append(f"[技能知识]\n{skill_knowledge}")

        # V19: 用户行为偏好注入
        if user_patterns:
            parts.append(user_patterns)

        # 工具能力声明（仅任务模式注入）
        if include_tool_hint:
            parts.append(_TOOL_CAPABILITY_HINT)

        # V6: 能力状态说明（图片/音频降级等）
        if capability_notes:
            parts.append(capability_notes)

        # 任务指令
        _grounding_hint = mission.context.get("grounding_hint", "")
        if _has_rag:
            parts.append(
                f"[任务] {mission.instruction}\n\n"
                "【知识库使用规则】\n"
                "1. 如果[参考知识]中包含与问题相关的信息，优先基于这些内容回答。\n"
                "2. 如果参考知识与问题无关（用户在闲聊、请求帮助、创作内容等），"
                "忽略参考知识，用你的能力正常回应。\n"
                "3. 不要将预训练知识伪装成知识库内容。\n"
                "4. 对于事实性数据问题，如果知识库和你的知识都无法确认，坦诚告知并建议上传文档。"
            )
        elif _grounding_hint:
            parts.append(
                f"[任务] {mission.instruction}\n\n"
                f"[数据提示] {_grounding_hint}"
            )
        else:
            parts.append(f"[任务] {mission.instruction}")

        # 约束
        if mission.constraints:
            constraint_parts = []
            for k, v in mission.constraints.items():
                constraint_parts.append(f"{k}: {v}")
            parts.append("[约束] " + "，".join(constraint_parts))

        # 输出格式（自适应）
        fmt = output_format or self._generate_output_style(agent, is_task_mode)
        parts.append(f"[输出要求] {fmt}")

        prompt = "\n\n".join(parts)
        token_count = _estimate_tokens(prompt)

        # 预算控制：如果超出 Level 1 上限，逐步裁剪低优先级部分
        if token_count > self.level1_max:
            prompt = self._trim_level1(parts, self.level1_max)
            token_count = _estimate_tokens(prompt)

        logger.info(
            "Context Level 1: agent=%s, tokens=%d/%d",
            agent.agent_id, token_count, self.level1_max,
        )

        return ContextResult(
            system_prompt=prompt,
            complexity="medium",
            level=1,
            token_count=token_count,
        )

    # ── Level 2: 完整上下文 ──────────────────────────────

    def _build_level2(
        self,
        agent: AgentConfig,
        mission: Mission,
        profile: ProfileConfig | None,
        *,
        memories: list[str] | None,
        agent_interfaces: list[dict] | None,
        blackboard_summary: str,
        rag_results: list[str] | None,
        decision_chain: list[str] | None,
        output_format: str,
        playbook_text: str = "",  # V3.2
        skill_knowledge: str = "",  # V4
        include_tool_hint: bool = True,
        is_task_mode: bool = True,
        capability_notes: str = "",
        user_patterns: str = "",
    ) -> ContextResult:
        """
        Level 2: ForgeSpirit完整版 + 完整 soul/rules/identity + 决策链 + glossary + Skill Knowledge

        用于复杂战略级任务，Token 消耗最高但信息最完整。
        """
        parts: list[str] = []

        # ForgeSpirit 完整版
        spirit_full = self._load_spirit_full()
        if spirit_full:
            parts.append(f"[团队精神]\n{spirit_full}")

        # 角色（V4 四层完整展开）
        parts.append(self._build_role_level2(agent))

        # V3.2: Personal Playbook（实战经验）
        if playbook_text:
            parts.append(f"[实战经验]{playbook_text}")

        # 行业术语表
        if profile and profile.glossary:
            glossary_lines = [f"- {k}: {v}" for k, v in profile.glossary.items()]
            parts.append("[行业术语]\n" + "\n".join(glossary_lines))

        # 行业原则
        if profile and profile.principles:
            parts.append("[行业原则]\n" + "\n".join(f"- {p}" for p in profile.principles))

        # 决策链（历史推理过程）
        if decision_chain:
            chain_text = "\n".join(f"{i+1}. {d}" for i, d in enumerate(decision_chain))
            parts.append(f"[决策链]\n{chain_text}")

        # V24: 分离蒸馏记忆和普通记忆
        if memories:
            distilled = [m for m in memories if isinstance(m, dict) and m.get("category") == "distilled"]
            regular = [m for m in memories if not (isinstance(m, dict) and m.get("category") == "distilled")]
            if memories and isinstance(memories[0], str):
                distilled = []
                regular = memories

            if distilled:
                profile_text = "\n".join(f"- {m['content'] if isinstance(m, dict) else m}" for m in distilled)
                parts.append(f"[用户画像]\n{profile_text}")
            if regular:
                mem_text = "\n".join(f"- {m['content'] if isinstance(m, dict) else m}" for m in regular)
                parts.append(f"[相关记忆]\n{mem_text}")

        # 协作 Agent 接口
        if agent_interfaces:
            ifaces = []
            for ai in agent_interfaces:
                ifaces.append(f"@{ai['agent_id']}: {ai['interface']}")
            parts.append("[可协作Agent]\n" + "\n".join(ifaces))

        # Blackboard
        if blackboard_summary:
            parts.append(f"[当前协作状态]\n{blackboard_summary}")

        # RAG 知识
        _has_rag2 = bool(rag_results)
        if _has_rag2:
            rag_text = "\n---\n".join(rag_results)
            parts.append(f"[参考知识 — 来自用户上传的知识库，权威性高于你的预训练知识]\n{rag_text}")

        # V4: Skill Knowledge 注入（方法论、交付模板、行业知识、实战经验）
        if skill_knowledge:
            parts.append(f"[技能知识]\n{skill_knowledge}")

        # V19: 用户行为偏好注入
        if user_patterns:
            parts.append(user_patterns)

        # 工具能力声明（仅任务模式注入）
        if include_tool_hint:
            parts.append(_TOOL_CAPABILITY_HINT)

        # V6: 能力状态说明（图片/音频降级等）
        if capability_notes:
            parts.append(capability_notes)

        # 任务（带 RAG 约束）
        if _has_rag2:
            parts.append(
                f"[任务] {mission.instruction}\n\n"
                "【知识库优先规则】\n"
                "1. 你必须优先使用[参考知识]中的内容来回答，这些是用户上传的私有知识库数据。\n"
                "2. 如果参考知识中包含与问题相关的信息，直接基于这些内容回答，不要用你的预训练知识替代或覆盖。\n"
                "3. 如果参考知识与问题完全无关，明确告知用户\"知识库中暂无相关信息\"，再用通用知识补充并标注来源。\n"
                "4. 严禁将你的预训练通用知识伪装成知识库内容。"
            )
        else:
            parts.append(f"[任务] {mission.instruction}")

        # 约束
        if mission.constraints:
            constraint_parts = []
            for k, v in mission.constraints.items():
                constraint_parts.append(f"{k}: {v}")
            parts.append("[约束] " + "，".join(constraint_parts))

        # 输出格式（自适应；Level 2 任务模式保持更丰富的格式指导）
        if output_format:
            fmt = output_format
        elif not is_task_mode:
            fmt = self._generate_output_style(agent, is_task_mode)
        else:
            fmt = (
                "请用中文回答。结构化输出时使用 Markdown 格式。"
                "如果任务涉及数据，请给出具体数字和依据。"
                "复杂决策请列出可选方案并给出推荐理由。"
            )
        parts.append(f"[输出要求] {fmt}")

        prompt = "\n\n".join(parts)
        token_count = _estimate_tokens(prompt)

        # Level 2 预算控制
        if token_count > self.level2_max:
            prompt = self._trim_level2(parts, self.level2_max)
            token_count = _estimate_tokens(prompt)

        logger.info(
            "Context Level 2: agent=%s, tokens=%d/%d",
            agent.agent_id, token_count, self.level2_max,
        )

        return ContextResult(
            system_prompt=prompt,
            complexity="complex",
            level=2,
            token_count=token_count,
        )

    # ── Token 预算裁剪 ───────────────────────────────────

    @staticmethod
    def _truncate_to_budget(text: str, max_tokens: int) -> str:
        """粗暴截断到 token 预算。"""
        # 按比例截取字符数
        max_chars = int(max_tokens / CHARS_PER_TOKEN * 1.2)  # 留余量
        if len(text) <= max_chars:
            return text
        return text[:max_chars] + "\n...(已截断)"

    @staticmethod
    def _trim_level1(parts: list[str], max_tokens: int) -> str:
        """
        Level 1 裁剪策略：
        优先保留 角色 + 任务 + 输出要求，
        逐步裁剪 RAG → Blackboard → 协作接口 → 记忆 → 原则。
        """
        # 按优先级排列：低优先级在前，先被裁剪
        priority_tags = ["[参考知识]", "[技能知识]", "[当前协作状态]", "[可协作Agent]", "[相关记忆]", "[行业原则]", "[用户画像]"]

        result_parts = list(parts)
        for tag in priority_tags:
            prompt = "\n\n".join(result_parts)
            if _estimate_tokens(prompt) <= max_tokens:
                return prompt
            # 移除包含此 tag 的部分
            result_parts = [p for p in result_parts if not p.startswith(tag)]

        # 还是超了，截断
        prompt = "\n\n".join(result_parts)
        max_chars = int(max_tokens / CHARS_PER_TOKEN * 1.2)
        return prompt[:max_chars]

    @staticmethod
    def _trim_level2(parts: list[str], max_tokens: int) -> str:
        """
        Level 2 裁剪策略：
        优先保留 角色(full) + 任务 + 决策链 + 输出要求。
        """
        priority_tags = [
            "[参考知识]", "[技能知识]", "[当前协作状态]", "[可协作Agent]",
            "[相关记忆]", "[行业术语]", "[行业原则]", "[用户画像]",
        ]

        result_parts = list(parts)
        for tag in priority_tags:
            prompt = "\n\n".join(result_parts)
            if _estimate_tokens(prompt) <= max_tokens:
                return prompt
            result_parts = [p for p in result_parts if not p.startswith(tag)]

        prompt = "\n\n".join(result_parts)
        max_chars = int(max_tokens / CHARS_PER_TOKEN * 1.2)
        return prompt[:max_chars]
