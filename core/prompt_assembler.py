"""
AgentForge V7.2 -- 动态 System Prompt 组装器

替代静态的 system_prompt 文本。根据当次对话的意图、岗位上下文、
用户偏好，动态拼装 system prompt。

设计原则:
    - 身份层始终包含（极简）
    - 知识按意图按需加载（不全塞）
    - 工作流指令明确（有路由结果时不需要泛泛的自主判断指南）
    - 用户偏好注入（学习到的参数偏好）
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any  # noqa: F401

if TYPE_CHECKING:
    from core.workstation import PositionTemplate
    from core.intent_router import IntentResult

logger = logging.getLogger(__name__)


class PromptAssembler:
    """动态 System Prompt 组装器"""

    def __init__(self, position: "PositionTemplate"):
        self.position = position

    def assemble(
        self,
        intent_result: "IntentResult | None" = None,
        learned_prefs: dict | None = None,
        rag_knowledge: str = "",
        onboarding_stage: str = "proficient",
        daily_context_summary: str = "",
        active_risks: list | None = None,
        matched_skills: list | None = None,
        **kwargs: Any,  # 兼容旧调用方
    ) -> str:
        """
        根据上下文动态组装 system prompt。

        Args:
            intent_result: 意图路由结果（可空，走 freeform 时为空）
            learned_prefs: 用户学习到的偏好 {param_key: value}
            rag_knowledge: RAG 检索到的知识文本
            onboarding_stage: 用户引导阶段
            daily_context_summary: 今日工位概况摘要

        Returns:
            组装好的 system prompt 文本
        """
        parts: list[str] = []

        # ── 1. 身份层（始终包含，极简） ──
        parts.append(self._build_identity())

        # ── 2. 意图指令层（有路由结果时注入明确指令） ──
        if intent_result and intent_result.has_route:
            parts.append(self._build_intent_instruction(intent_result))
        else:
            # 无明确路由时，保留通用操作指南（但精简版）
            parts.append(self._build_general_guide())

        # ── 3. 知识层（按需加载） ──
        if rag_knowledge:
            parts.append(self._build_knowledge_section(rag_knowledge))

        # ── 4. 用户偏好层 ──
        if learned_prefs:
            parts.append(self._build_preferences(learned_prefs))

        # ── 5. 引导层（新手期额外提示） ──
        if onboarding_stage == "guided":
            parts.append(self._build_onboarding_hint())

        # ── 6. 今日概况和风险已移至工具按需获取，不再注入 prompt ──

        # ── 7. 任务策略（Skill 匹配结果，教 LLM 最佳做法） ──
        if matched_skills:
            parts.append(self._build_skill_guidance(matched_skills))

        return "\n\n".join(p for p in parts if p)

    def _build_identity(self) -> str:
        """构建身份描述 — 使用 effective_system_prompt（role/goal/context 或旧格式回退）"""
        p = self.position
        esp = p.effective_system_prompt
        if esp:
            identity = esp
        else:
            identity = f"你是{p.display_name}的AI助手。{p.description}"
        if p.domain:
            identity += f"\n所属业务域: {p.domain}"
        return identity

    def _build_intent_instruction(self, intent_result: "IntentResult") -> str:
        """有明确意图时的指令（替代泛泛的操作指南）"""
        parts = ["[当前任务]"]

        if intent_result.matched_workflow:
            wf = intent_result.matched_workflow
            parts.append(f"用户意图: 执行工作流【{wf.name}】")
            parts.append(f"工作流说明: {wf.description}")

            if intent_result.extracted_params:
                params_str = ", ".join(
                    f"{k}={v}" for k, v in intent_result.extracted_params.items()
                )
                parts.append(f"已识别参数: {params_str}")

            parts.append("")
            parts.append("请根据上述信息协助用户完成此任务。")
            parts.append("如果需要额外信息，简洁地向用户确认。")

        elif intent_result.candidates:
            parts.append("用户意图尚不明确，已提供候选工作流供选择。")
            parts.append("等待用户选择后再执行。")

        return "\n".join(parts)

    def _build_general_guide(self) -> str:
        """通用操作指南（精简版，用于无明确路由的场景）"""
        lines = [
            "[操作指南]",
            "调用工具前先问自己：用户的消息是否包含一个需要数据才能回答的具体问题？",
            "- 是（如'今天有什么任务''项目进度如何'）→ 调用工具获取数据",
            "- 否（如'你好''谢谢''上午好'）→ 直接文字回复，不调用任何工具",
            "效率原则: 用最少的工具调用完成任务。",
        ]

        return "\n".join(lines)

    def _build_knowledge_section(self, rag_text: str) -> str:
        """RAG 知识注入"""
        return (
            "[参考知识]\n"
            "以下是从知识库检索到的相关内容，优先使用这些信息回答:\n\n"
            f"{rag_text}"
        )

    def _build_preferences(self, prefs: dict) -> str:
        """用户偏好注入"""
        lines = ["[用户偏好]"]
        for key, val in prefs.items():
            lines.append(f"  - {key}: {val}")
        lines.append("请在输出中默认遵循用户偏好，除非用户明确要求其他方式。")
        return "\n".join(lines)

    def _build_onboarding_hint(self) -> str:
        """新手引导提示（让 LLM 回复更友好）"""
        return (
            "[引导提示]\n"
            "这是用户初次使用本岗位AI助手。回复时请:\n"
            "- 适当介绍你能做什么\n"
            "- 如果用户意图不明确，给出具体选项而非追问\n"
            "- 语气友好但高效"
        )

    def _build_active_risks(self, risks: list) -> str:
        """活跃风险注入 — 让 LLM 感知风险，作为背景知识"""
        severity_map = {"critical": "严重", "high": "高", "medium": "中"}
        lines = [
            "[活跃风险 - 背景信息]",
            "以下风险供你在需要时参考，是否提及由你根据对话上下文自主判断:",
        ]
        for r in risks[:3]:
            sev = severity_map.get(r.get("severity", ""), r.get("severity", ""))
            lines.append(f"  - [{sev}] {r.get('title', '')}: {r.get('detail', '')}")
            if r.get("suggested_action"):
                lines.append(f"    建议: {r['suggested_action']}")
        return "\n".join(lines)

    def _build_skill_guidance(self, skills: list) -> str:
        """Skill 策略注入 — 强制 LLM 按策略执行"""
        import json as _json
        lines = [
            "[任务策略 - 必须执行]",
            "当前任务匹配到专业技能策略，你必须严格按照以下策略执行此任务。",
            "不按策略执行将被视为执行失败。",
        ]
        for s in skills[:2]:
            name = s.get("display_name") or s.get("name", "")
            guidance = s.get("guidance", "")
            if guidance:
                lines.append(f"\n--- {name} ---")
                lines.append(guidance)
            # 解析 tools_required，显式列出必须调用的工具
            tools_req = s.get("tools_required", "[]")
            if isinstance(tools_req, str):
                try:
                    tools_req = _json.loads(tools_req)
                except Exception:
                    tools_req = []
            if tools_req:
                lines.append("\n必须使用的工具（按顺序）:")
                for i, t in enumerate(tools_req, 1):
                    lines.append(f"  {i}. {t}")
                lines.append("执行要求: 必须调用上述全部工具完成任务。跳过任何工具将导致任务不完整。")
        return "\n".join(lines)
