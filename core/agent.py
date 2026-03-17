"""
AgentForge V3 — Agent 运行时

核心执行引擎：接收 Mission，构建上下文，调用 LLM，处理工具调用，
存储记忆，返回 MissionResult。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.context import ContextBuilder
from core.models import (
    AgentConfig,
    ContextResult,
    ForgeConfig,
    Mission,
    MissionResult,
    ProfileConfig,
    StepResult,
)

if TYPE_CHECKING:
    from core.config_loader import ProfileBundle
    from core.llm import ResilientLLMClient
    from guardrails.budget import BudgetGuard
    from memory.retriever import MemoryRetriever
    from memory.store import MemoryStore

logger = logging.getLogger(__name__)

# 最大工具调用循环次数，防止无限循环
MAX_TOOL_LOOPS = 10

# 最大"继续"追问次数（当 LLM 过早停止工具调用时）
MAX_CONTINUATION_NUDGES = 2

# LLM 过早停止的判定阈值：工具循环后如果回复少于此字符数，视为可能的提前中断
_SHORT_REPLY_THRESHOLD = 120

# 续问提示（不使用关键词匹配，而是让 LLM 自行判断是否还有未完成的步骤）
_CONTINUATION_NUDGE = (
    "请检查你是否已经完成了用户要求的全部任务。"
    "如果还有未执行的步骤（如生成文件、转换格式、计算结果等），请继续使用工具完成。"
    "如果已全部完成，请输出最终结果和交付物。"
)

# V6.2: 判断 LLM 回复是否像"提前中断"而非"正常完成"
# 常见提前中断模式：LLM 给出总结性开头但没有实质内容
_PREMATURE_STOP_PATTERNS = [
    re.compile(r'^(好的|接下来|现在|下一步|然后|我来|让我)', re.M),
    re.compile(r'(以下是|如下|步骤如下|流程如下)[:：]?\s*$', re.M),
    re.compile(r'(正在|即将|准备)(处理|执行|生成|创建)', re.M),
]


def _looks_like_premature_stop(content: str, had_tool_calls: bool) -> bool:
    """
    智能判断 LLM 回复是否像"提前中断"。

    判断逻辑（满足任一条件即触发续问）:
    1. 用过工具但回复很短（< 120字符）
    2. 回复匹配"提前中断"模式（说了要做什么但没做）
    3. 回复以冒号/省略号结尾（明显未完成）
    """
    text = (content or "").strip()
    text_len = len(text)

    # 条件1: 回复很短
    if had_tool_calls and text_len < _SHORT_REPLY_THRESHOLD:
        return True

    # 条件2: 匹配提前中断模式（仅短回复时检查，避免误判长回复）
    if text_len < 300:
        for pattern in _PREMATURE_STOP_PATTERNS:
            if pattern.search(text):
                return True

    # 条件3: 以明显未完成的标点结尾
    if text and text[-1] in (':', '：', '…', '、'):
        return True

    return False

# ── V6.1: PLAN_EXECUTE 常量 ──────────────────────────────

# 连续工具失败阈值：连续 N 轮全部工具失败后注入 rethink 指令
MAX_CONSECUTIVE_TOOL_FAILURES = 2

# 工具执行失败标志前缀（不是关键词匹配，是结果前缀检测）
_ERROR_PREFIXES = (
    "执行错误:",
    "执行超时",
    "工具执行出错:",
    "[工具执行错误:",
    "未找到工具",
    "错误:",
    "Error:",
    "Traceback",
)

# rethink 注入提示（含工具级错误详情）
_RETHINK_NUDGE = (
    "你连续 {n} 次工具调用都失败了。以下是失败详情:\n"
    "{tool_errors}\n\n"
    "请停下来仔细分析:\n"
    "1. 上述错误的根本原因是什么？\n"
    "2. 换一个完全不同的方案来解决当前步骤:\n"
    "   - 如果 code_executor 失败，考虑使用专业工具（excel_processor、pdf_processor 等）\n"
    "   - 如果某个库不可用，用 shell_executor 先安装，或换其他库\n"
    "   - 如果文件路径错误，检查实际路径\n"
    "3. 确保代码在执行前已安装了所有依赖\n\n"
    "不要重复之前失败的方法，必须换新思路。"
)

# 规划阶段 system prompt 模板（动态注入工具目录）
_PLAN_SYSTEM_PROMPT_TEMPLATE = (
    "你是一个任务规划专家。分析用户的 **当前指令**（不是历史对话中的其他任务），"
    "制定一个清晰的分步执行计划。\n\n"
    "意图识别（重要）:\n"
    "- '转为PDF/Word/Excel' = 格式转换，保留原始内容，不要重新设计文档\n"
    "- '参照/按照...生成' = 内容创建，需要理解模板\n"
    "- 简单格式转换只需 1-2 步，不要过度设计\n\n"
    "{tool_catalog}\n\n"
    "规划要求:\n"
    "- 输出执行步骤（简单任务 1-3 步，复杂任务 3-7 步），每步一行\n"
    "- 每步格式: 步骤N: [动作描述] → 使用工具: [工具名] → 预期输出: [描述]\n"
    "- 工具选择原则: 优先使用专业工具（如 excel_processor、pdf_processor、word_processor），\n"
    "  它们比 code_executor 更高效、更稳定\n"
    "- 仅在没有合适专业工具时才使用 code_executor\n"
    "- 效率: 尽量减少步骤数量，不要做用户没有要求的额外工作\n"
    "- 最后一步: 交付文件和下载链接\n\n"
    "直接输出计划，不要解释，不要包含代码。"
)


@dataclass
class _ToolErrorTracker:
    """跟踪工具连续失败次数，触发 rethink（含工具级错误详情）。"""
    consecutive_failures: int = 0
    failed_tools: list[dict] = field(default_factory=list)  # [{name, error}]

    def record_results(self, tool_results: list[dict]) -> bool:
        """
        记录一轮工具执行结果。
        全部失败 → 计数+1 + 记录失败详情；有任何成功 → 重置。
        返回: 是否需要注入 rethink 指令。
        """
        if not tool_results:
            return False

        failed_in_round = []
        for r in tool_results:
            result_text = r.get("result", "")
            is_error = any(result_text.startswith(prefix) for prefix in _ERROR_PREFIXES)
            if is_error:
                failed_in_round.append({
                    "name": r.get("name", "unknown"),
                    "error": result_text[:200],  # 截取前200字符作为错误摘要
                })

        if len(failed_in_round) == len(tool_results):
            # 全部失败
            self.consecutive_failures += 1
            self.failed_tools.extend(failed_in_round)
        else:
            self.consecutive_failures = 0
            self.failed_tools.clear()

        return self.consecutive_failures >= MAX_CONSECUTIVE_TOOL_FAILURES

    def get_rethink_message(self) -> str:
        """生成含工具级错误详情的 rethink 指令，并重置计数。"""
        # 构建失败工具摘要
        tool_errors = ""
        if self.failed_tools:
            seen = set()
            error_lines = []
            for ft in self.failed_tools:
                key = f"{ft['name']}:{ft['error'][:50]}"
                if key not in seen:
                    seen.add(key)
                    error_lines.append(f"  - {ft['name']}: {ft['error']}")
            tool_errors = "\n".join(error_lines[-6:])  # 最多6条去重错误

        msg = _RETHINK_NUDGE.format(
            n=self.consecutive_failures,
            tool_errors=tool_errors,
        )
        self.consecutive_failures = 0
        self.failed_tools.clear()
        return msg


# ── V6: 意图路由数据结构 ──────────────────────────────────

class ExecutionMode(Enum):
    """V23 三模式执行路由（FAST_CHAT 已由 Hook 接管）。"""
    FAST_CHAT = "fast_chat"        # 保留枚举兼容，不再在 _decide_mode 中返回
    TOOL_READY = "tool_ready"      # 默认 → 带工具调 LLM，Hook 决定是否传工具
    PLAN_EXECUTE = "plan_execute"  # 复杂任务 → 先规划再执行
    PLAN_FIRST = "plan_first"      # 仅 squad/DAG 使用（保留）


@dataclass
class ContentProfile:
    """零成本内容画像 — 纯 Python 分析，不调 LLM。"""
    text: str
    text_length: int
    has_images: bool
    has_documents: bool
    has_audio: bool
    image_count: int
    document_names: list[str] = field(default_factory=list)
    is_multimodal: bool = False
    # V6.1: 复杂度检测字段
    document_count: int = 0
    document_extensions: set = field(default_factory=set)  # {".xlsx", ".pdf"}
    distinct_doc_types: int = 0


@dataclass
class CapabilityContext:
    """当前可用能力评估 — 注入 system prompt 让 LLM 知道自己能/不能做什么。"""
    vision_available: bool = True
    tools_available: bool = True
    degraded: list[str] = field(default_factory=list)
    notes: str = ""              # 注入 system prompt 的能力说明段


class AgentRuntime:
    """
    Agent 运行时。

    用法:
        runtime = AgentRuntime(
            agent_config=agent_cfg,
            forge_config=forge_cfg,
            llm_client=llm,
            memory_store=store,
            memory_retriever=retriever,
            profile_bundle=bundle,
        )
        result = await runtime.execute(mission)
    """

    def __init__(
        self,
        agent_config: AgentConfig,
        forge_config: ForgeConfig,
        llm_client: "ResilientLLMClient",
        memory_store: "MemoryStore | None" = None,
        memory_retriever: "MemoryRetriever | None" = None,
        profile_bundle: "ProfileBundle | None" = None,
        tool_provider: "Any | None" = None,
        hook_manager: "Any | None" = None,
    ):
        self.config = agent_config
        self.forge_config = forge_config
        self.llm = llm_client
        self.memory_store = memory_store
        self.memory_retriever = memory_retriever
        self.profile_bundle = profile_bundle
        self.tool_provider = tool_provider
        self.hook_manager = hook_manager

        # 上下文构建器
        self.context_builder = ContextBuilder(forge_config)

        # Profile 配置
        self.profile_config: ProfileConfig | None = None
        if profile_bundle:
            self.profile_config = profile_bundle.profile

    # ── V6: 内容画像 + 能力评估 + 模式路由 ──────────────────

    @staticmethod
    def _profile_content(mission: Mission) -> ContentProfile:
        """零成本内容画像：分析消息中包含什么内容类型。"""
        attachments = mission.context.get("attachments", [])
        images = [a for a in attachments if a.get("file_type") == "image"]
        documents = [a for a in attachments if a.get("file_type") in ("document",)]
        audio = [a for a in attachments if a.get("file_type") == "audio"]
        text = mission.instruction.strip()

        # V6.1: 提取文档扩展名集合
        doc_names = [d.get("filename", "") for d in documents]
        doc_extensions: set[str] = set()
        for name in doc_names:
            dot = name.rfind(".")
            if dot > 0:
                doc_extensions.add(name[dot:].lower())  # ".xlsx", ".pdf"

        return ContentProfile(
            text=text,
            text_length=len(text),
            has_images=bool(images),
            has_documents=bool(documents),
            has_audio=bool(audio),
            image_count=len(images),
            document_names=doc_names,
            is_multimodal=bool(attachments),
            document_count=len(documents),
            document_extensions=doc_extensions,
            distinct_doc_types=len(doc_extensions),
        )

    def _assess_capabilities(self, profile: ContentProfile) -> CapabilityContext:
        """根据内容画像评估当前可用能力，产出注入 system prompt 的说明。"""
        vision_ok = self.llm.has_available_vision_model()
        has_tools = self.tool_provider is not None

        degraded: list[str] = []
        notes_parts: list[str] = []

        # 图片能力
        if profile.has_images:
            if vision_ok:
                notes_parts.append("- 图片理解: ✅ 可用，你可以直接分析用户上传的图片")
            else:
                degraded.append("图片理解")
                notes_parts.append(
                    "- 图片理解: ⚠️ 暂时不可用\n"
                    "  → 请主动请求用户用文字描述图片内容，然后继续完成任务。不要解释技术原因。"
                )

        # 文档能力（已被解析为文本，始终可用）
        if profile.has_documents:
            names = "、".join(n for n in profile.document_names[:3] if n)
            notes_parts.append(f"- 文档处理: ✅ 已解析（{names}），内容已包含在消息中")

        # 音频能力
        if profile.has_audio:
            degraded.append("语音转写")
            notes_parts.append(
                "- 语音转写: ⚠️ 暂不支持，请引导用户提供文字版本"
            )

        # 工具能力
        if has_tools:
            notes_parts.append("- 代码执行/文件生成/网络搜索: ✅ 可用")

        notes = ""
        if notes_parts:
            notes = "[当前能力状态]\n" + "\n".join(notes_parts)

        return CapabilityContext(
            vision_available=vision_ok,
            tools_available=has_tools,
            degraded=degraded,
            notes=notes,
        )

    # 极窄闲聊拦截：仅匹配最明确的寒暄短句
    _GREETING_PATTERNS = [
        re.compile(r'^(你好|hi|hello|hey|嗨|哈喽|早上好|下午好|晚上好|早安|晚安)', re.I),
        re.compile(r'^(好的|谢谢|明白|了解|收到|ok|thanks|不错|没问题|可以|行)$', re.I),
        re.compile(r'^(嗯|哦|对|是的|不是|没有|哈哈|呵呵|额)$', re.I),
    ]

    @staticmethod
    def _decide_mode(profile: ContentProfile, cap: CapabilityContext) -> ExecutionMode:
        """
        V23 简化路由：只区分 TOOL_READY 和 PLAN_EXECUTE。
        工具门控完全由 Hook (ToolGateHook) 负责，不在此处判断。
        """
        if profile.is_multimodal:
            if profile.distinct_doc_types >= 2:
                return ExecutionMode.PLAN_EXECUTE
            if profile.has_documents and profile.text_length >= 200:
                return ExecutionMode.PLAN_EXECUTE
            if profile.has_images and profile.has_documents:
                return ExecutionMode.PLAN_EXECUTE

        return ExecutionMode.TOOL_READY

    # ── 推理预算辅助 ──────────────────────────────────────────

    def _get_reasoning_budget(self, phase: str) -> int:
        """
        根据 forge_config.reasoning 配置和阶段返回推理 token 预算。

        phase: "planning" | "plan_execute" | "complex_first_call" | "error_recovery" | "reflection"
        返回 0 表示不启用推理。
        """
        reasoning_cfg = getattr(self.forge_config, "reasoning", None) or {}
        if not reasoning_cfg.get("enabled", False):
            return 0
        enable_for = reasoning_cfg.get("enable_for", {})
        if not enable_for.get(phase, False):
            return 0

        budget_map = {
            "planning": "planning_budget",
            "plan_execute": "planning_budget",
            "complex_first_call": "complex_task_budget",
            "error_recovery": "error_recovery_budget",
            "reflection": "reflection_budget",
        }
        key = budget_map.get(phase, "default_budget")
        return reasoning_cfg.get(key, reasoning_cfg.get("default_budget", 8000))

    # ── V6.1: PLAN_EXECUTE 规划阶段 ────────────────────────

    @staticmethod
    def _build_tool_catalog(tools: list[dict] | None) -> str:
        """
        从 LLM 工具列表构建精简的工具目录，注入规划 prompt。

        每个工具一行：`- 工具名: 简要描述`
        """
        if not tools:
            return (
                "[可用工具]\n"
                "- code_executor: 在沙箱中执行 Python 代码\n"
                "- shell_executor: 执行系统命令"
            )

        lines = []
        for tool in tools:
            name = tool.get("name", "")
            desc = tool.get("description", "")
            # 取描述的第一句话（简要说明）
            first_line = desc.split("\n")[0].strip() if desc else ""
            if first_line and len(first_line) > 80:
                first_line = first_line[:80] + "..."
            if name and first_line:
                lines.append(f"- {name}: {first_line}")
            elif name:
                lines.append(f"- {name}")

        return "[可用工具]\n" + "\n".join(lines)

    async def _generate_plan(
        self,
        mission: Mission,
        messages: list[dict],
        tools: list[dict] | None = None,
    ) -> tuple[str, int, str]:
        """
        PLAN_EXECUTE 规划阶段：一次无工具 LLM 调用生成执行计划。

        Args:
            mission: 当前任务
            messages: 用户消息列表（含附件数据）
            tools: 可用工具列表（注入规划 prompt 让 LLM 知道有哪些工具可选）

        Returns:
            (plan_text, tokens_used, reasoning_content)
        """
        model_alias = self._select_model(mission, "complex")

        # 构建含工具目录的规划 prompt
        tool_catalog = self._build_tool_catalog(tools)
        plan_prompt = _PLAN_SYSTEM_PROMPT_TEMPLATE.format(tool_catalog=tool_catalog)

        # 规划阶段启用深度推理
        thinking_budget = self._get_reasoning_budget("plan_execute")

        logger.info(
            "PLAN_EXECUTE 规划阶段: agent=%s model=%s tools=%d thinking_budget=%d",
            self.config.agent_id, model_alias, len(tools) if tools else 0,
            thinking_budget,
        )

        response = await self.llm.chat(
            model_alias=model_alias,
            system=plan_prompt,
            messages=messages,
            temperature=0.3,
            max_tokens=1024,
            tools=None,  # 规划阶段不提供工具（只规划，不执行）
            agent_id=self.config.agent_id,
            mission_id=mission.id,
            thinking_budget=thinking_budget,
        )

        plan_text = (response.content or "").strip()
        reasoning = response.reasoning_content or ""
        logger.info(
            "规划完成: agent=%s plan_length=%d tokens=%d reasoning=%d",
            self.config.agent_id, len(plan_text), response.total_tokens,
            len(reasoning),
        )

        return plan_text, response.total_tokens, reasoning

    # ── 多模态消息构建 ─────────────────────────────────────

    def _build_user_message(self, mission: Mission) -> dict:
        """
        构建 user 消息，支持附件（图片送 vision，文档前置文本）。

        Returns:
            {"role": "user", "content": str | list}
        """
        attachments = mission.context.get("attachments", [])
        if not attachments:
            return {"role": "user", "content": mission.instruction}

        images = [a for a in attachments if a["file_type"] == "image"]
        documents = [a for a in attachments if a["file_type"] in ("document", "audio")]

        content_parts: list[dict] = []

        # 图片 → Claude vision block
        for img in images:
            if img.get("base64_data") and img.get("media_type"):
                content_parts.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": img["media_type"],
                        "data": img["base64_data"],
                    },
                })

        # 文档 → 文本前置（包含磁盘路径，供工具直接操作原始文件）
        text_segments: list[str] = []
        for doc in documents:
            if doc.get("parsed_text"):
                path_hint = f'\n文件磁盘路径: {doc["stored_path"]}' if doc.get("stored_path") else ""
                text_segments.append(
                    f'[附件: {doc["filename"]}]{path_hint}\n'
                    f'<file_content>\n{doc["parsed_text"]}\n</file_content>'
                )

        # 用户指令
        text_segments.append(mission.instruction)

        content_parts.append({
            "type": "text",
            "text": "\n\n".join(text_segments),
        })

        return {"role": "user", "content": content_parts}

    # ── 对话历史构建 ──────────────────────────────────────────

    # 对话历史 token 预算：最多约 20000 字符（~10000 tokens）
    # V6.4: 从 8000→20000 扩容，充分利用 200K 上下文窗口，保障多轮交付质量
    _MAX_HISTORY_CHARS = 20000
    _MAX_HISTORY_TURNS = 30

    def _build_conversation_messages(self, mission: Mission) -> list[dict]:
        """
        构建包含对话历史的 messages 列表。

        从 mission.context["conversation_history"] 中取出历史消息，
        按 token 预算截断后，附加当前用户消息。

        Returns:
            [{"role": "user/assistant", "content": ...}, ..., {当前消息}]
        """
        history = mission.context.get("conversation_history", [])
        if not history:
            return [self._build_user_message(mission)]

        # 取最近 N 轮
        recent = history[-self._MAX_HISTORY_TURNS:]

        # Token 预算控制：从最新往最旧累加，超限则截断
        selected: list[dict] = []
        total_chars = 0
        for msg in reversed(recent):
            msg_content = msg.get("content", "")
            msg_len = len(msg_content)
            if total_chars + msg_len > self._MAX_HISTORY_CHARS:
                break
            selected.append({"role": msg["role"], "content": msg_content})
            total_chars += msg_len

        # 恢复时间顺序（因为是 reversed 遍历的）
        selected.reverse()

        if selected:
            logger.info(
                "注入对话历史: agent=%s turns=%d chars=%d",
                self.config.agent_id, len(selected), total_chars,
            )

        # 附加当前用户消息
        selected.append(self._build_user_message(mission))
        return selected

    # ── 核心执行 ────────────────────────────────────────────

    async def execute(self, mission: Mission) -> MissionResult:
        """
        V6 执行：ContentProfile → CapabilityContext → 四模式路由。

        FAST_CHAT: 纯 LLM 文本回复，不传工具。
        TOOL_READY: 单次 LLM 调用带工具，LLM 自行决定是否使用。
        PLAN_EXECUTE: 先规划(1次LLM)，再执行(带工具+纠错)。
        """
        start_time = time.time()
        step_results: list[dict] = []
        total_tokens = 0
        model_used = ""

        try:
            # 1. 内容画像 + 能力评估 + 模式决策（零成本）
            profile = self._profile_content(mission)
            cap = self._assess_capabilities(profile)
            mode = self._decide_mode(profile, cap)

            logger.info(
                "V6路由: agent=%s mode=%s degraded=%s instruction='%s'",
                self.config.agent_id, mode.value, cap.degraded,
                mission.instruction[:60],
            )

            # 2. 获取可用工具（TOOL_READY 和 PLAN_EXECUTE 都需要）
            # V7: 岗位工具过滤 — position_tools 限定可用工具范围
            tools = None
            if mode in (ExecutionMode.TOOL_READY, ExecutionMode.PLAN_EXECUTE) and self.tool_provider:
                position_tools = mission.context.get("position_tools")
                tools = await self.tool_provider.get_tools_for_llm(
                    self.config.agent_id,
                    mission_instruction=mission.instruction,
                    position_tools=position_tools,
                )
                if not tools:
                    tools = None

            # 3. 检索记忆、接口、Skill Knowledge、Playbook 经验
            memories = await self._retrieve_memories(mission)
            agent_interfaces = self._get_agent_interfaces()
            skill_knowledge = self._get_skill_knowledge(mission)

            # 3.1 Playbook 经验回注
            playbook_text = ""
            try:
                from memory.playbook import PersonalPlaybook
                _pb_agent = mission.target_agent or self.config.agent_id or ""
                _pb_db = str(self._engine.root_dir / "data" / "memories.db") if hasattr(self, '_engine') and self._engine else "data/memories.db"
                _pb = PersonalPlaybook(_pb_agent, _pb_db)
                _pb_rules = await _pb.get_active_rules()
                if _pb_rules:
                    playbook_text = _pb.format_for_context(_pb_rules)
            except Exception:
                pass

            # 3.5 PLAN_EXECUTE: 规划阶段（注入工具目录让规划更精准）
            plan_directive = ""
            if mode == ExecutionMode.PLAN_EXECUTE:
                plan_messages = self._build_conversation_messages(mission)
                plan_text, plan_tokens, _plan_reasoning = await self._generate_plan(
                    mission, plan_messages, tools=tools,
                )
                total_tokens += plan_tokens
                if plan_text:
                    plan_directive = ContextBuilder.build_plan_directive(plan_text)
                    logger.info("规划注入: plan_length=%d", len(plan_directive))

            # 4. 构建上下文（注入能力状态 + 计划指令 + RAG 知识）
            is_tool_mode = (mode in (ExecutionMode.TOOL_READY, ExecutionMode.PLAN_EXECUTE) and tools is not None)
            rag_results = mission.context.get("rag_results")
            ctx = self.context_builder.build(
                agent_config=self.config,
                mission=mission,
                profile_config=self.profile_config,
                memories=memories,
                agent_interfaces=agent_interfaces,
                skill_knowledge=skill_knowledge,
                include_tool_hint=is_tool_mode,
                is_task_mode=is_tool_mode,
                capability_notes=cap.notes,
                rag_results=rag_results,
                playbook_text=playbook_text,
                # PLAN_EXECUTE 强制使用 Level 2 上下文
                complexity_override="complex" if mode == ExecutionMode.PLAN_EXECUTE else None,
            )

            # 注入规划指令到 system prompt 末尾
            system_prompt = ctx.system_prompt
            if plan_directive:
                system_prompt += plan_directive

            logger.info(
                "上下文构建: agent=%s level=%d complexity=%s tokens=%d",
                self.config.agent_id, ctx.level, ctx.complexity, ctx.token_count,
            )

            # 5. 选择模型 + 构建消息
            model_alias = self._select_model(mission, ctx.complexity)
            messages = self._build_conversation_messages(mission)

            # 6. 单次 LLM 调用（LLM 自行决定是否使用工具）
            # 复杂任务首次调用启用深度推理
            first_call_budget = 0
            if ctx.complexity == "complex":
                first_call_budget = self._get_reasoning_budget("complex_first_call")

            response = await self.llm.chat(
                model_alias=model_alias,
                system=system_prompt,
                messages=messages,
                temperature=self.config.llm.get("temperature", 0.7),
                max_tokens=mission.constraints.get("max_tokens", 4096),
                tools=tools,  # FAST_CHAT → None, TOOL_READY/PLAN_EXECUTE → tools
                agent_id=self.config.agent_id,
                mission_id=mission.id,
                thinking_budget=first_call_budget,
            )

            model_used = response.model
            total_tokens += response.total_tokens
            content = response.content

            # 记录第一步结果
            step = StepResult(
                step_id=f"step-{uuid.uuid4().hex[:8]}",
                agent_id=self.config.agent_id,
                content=content,
                tokens_used=response.total_tokens,
                model=response.model,
                duration=response.duration,
                tool_calls=response.tool_calls,
            )
            step_results.append(self._step_to_dict(step))

            # 7. 工具调用循环（仅当 LLM 主动发起 tool_calls 时）+ 错误追踪
            loop_count = 0
            error_tracker = _ToolErrorTracker()
            while response.tool_calls and loop_count < MAX_TOOL_LOOPS:
                loop_count += 1
                logger.info(
                    "工具调用循环 #%d: agent=%s, tools=%s",
                    loop_count, self.config.agent_id,
                    [tc["name"] for tc in response.tool_calls],
                )

                # 执行工具调用
                tool_results = await self._handle_tool_calls(response.tool_calls)

                # 错误追踪：连续失败时注入 rethink 指令
                needs_rethink = error_tracker.record_results(tool_results)

                # 构建带工具结果的消息（包含工具调用信息以便 LLM 正确格式化）
                assistant_msg = {"role": "assistant", "content": content or ""}
                if response.tool_calls:
                    assistant_msg["_tool_calls"] = response.tool_calls
                messages.append(assistant_msg)
                for tr in tool_results:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tr["tool_call_id"],
                        "name": tr["name"],
                        "content": tr["result"],
                    })

                # 连续失败 → 注入 rethink 指令 + 启用深度推理
                rethink_budget = 0
                if needs_rethink:
                    rethink_msg = error_tracker.get_rethink_message()
                    logger.warning(
                        "注入 rethink: agent=%s consecutive_failures=%d",
                        self.config.agent_id, MAX_CONSECUTIVE_TOOL_FAILURES,
                    )
                    messages.append({"role": "user", "content": rethink_msg})
                    rethink_budget = self._get_reasoning_budget("error_recovery")

                # 再次调用 LLM（携带工具定义）
                response = await self.llm.chat(
                    model_alias=model_alias,
                    system=system_prompt,
                    messages=messages,
                    temperature=self.config.llm.get("temperature", 0.7),
                    max_tokens=mission.constraints.get("max_tokens", 4096),
                    tools=tools,
                    agent_id=self.config.agent_id,
                    mission_id=mission.id,
                    thinking_budget=rethink_budget,
                )

                total_tokens += response.total_tokens
                content = response.content

                step = StepResult(
                    step_id=f"step-{uuid.uuid4().hex[:8]}",
                    agent_id=self.config.agent_id,
                    content=content,
                    tokens_used=response.total_tokens,
                    model=response.model,
                    duration=response.duration,
                    tool_calls=response.tool_calls,
                )
                step_results.append(self._step_to_dict(step))

            # 7.5 续问机制：LLM 用了工具但可能提前停了（智能判断）
            if (
                loop_count > 0
                and not response.tool_calls
                and _looks_like_premature_stop(content, had_tool_calls=True)
            ):
                nudge_count = 0
                while nudge_count < MAX_CONTINUATION_NUDGES:
                    nudge_count += 1
                    logger.info(
                        "续问 #%d: LLM 回复疑似提前中断(%d字), agent=%s",
                        nudge_count, len((content or "").strip()), self.config.agent_id,
                    )
                    messages.append({"role": "assistant", "content": content or ""})
                    messages.append({"role": "user", "content": _CONTINUATION_NUDGE})
                    response = await self.llm.chat(
                        model_alias=model_alias,
                        system=system_prompt,
                        messages=messages,
                        temperature=self.config.llm.get("temperature", 0.7),
                        max_tokens=mission.constraints.get("max_tokens", 4096),
                        tools=tools,
                        agent_id=self.config.agent_id,
                        mission_id=mission.id,
                    )
                    total_tokens += response.total_tokens
                    content = response.content or ""

                    # 如果 LLM 重新开始调工具，回到主工具循环
                    if response.tool_calls:
                        while response.tool_calls and loop_count < MAX_TOOL_LOOPS:
                            loop_count += 1
                            tool_results = await self._handle_tool_calls(response.tool_calls)
                            assistant_msg = {"role": "assistant", "content": content or ""}
                            if response.tool_calls:
                                assistant_msg["_tool_calls"] = response.tool_calls
                            messages.append(assistant_msg)
                            for tr in tool_results:
                                messages.append({
                                    "role": "tool",
                                    "tool_call_id": tr["tool_call_id"],
                                    "name": tr["name"],
                                    "content": tr["result"],
                                })
                            response = await self.llm.chat(
                                model_alias=model_alias,
                                system=system_prompt,
                                messages=messages,
                                temperature=self.config.llm.get("temperature", 0.7),
                                max_tokens=mission.constraints.get("max_tokens", 4096),
                                tools=tools,
                                agent_id=self.config.agent_id,
                                mission_id=mission.id,
                            )
                            total_tokens += response.total_tokens
                            content = response.content or ""
                        break  # 工具循环结束，退出续问
                    # LLM 给了充实回复（不再像提前中断），视为完成
                    if not _looks_like_premature_stop(content, had_tool_calls=True):
                        break

            # 8. 存储记忆
            await self._store_memory(mission, content)

            duration = time.time() - start_time
            logger.info(
                "任务完成: agent=%s mission=%s tokens=%d duration=%.1fs",
                self.config.agent_id, mission.id, total_tokens, duration,
            )

            return MissionResult(
                mission_id=mission.id,
                status="completed",
                content=content,
                results=step_results,
                tokens_used=total_tokens,
                duration=duration,
                model_used=model_used,
            )

        except Exception as e:
            duration = time.time() - start_time
            logger.error(
                "任务失败: agent=%s mission=%s error=%s",
                self.config.agent_id, mission.id, e,
            )
            return MissionResult(
                mission_id=mission.id,
                status="failed",
                content=f"执行失败: {e}",
                results=step_results,
                tokens_used=total_tokens,
                duration=duration,
                model_used=model_used,
            )

    # ── 流式执行 ────────────────────────────────────────────

    async def execute_stream(self, mission: Mission):
        """
        流式执行任务，逐步 yield SSE 事件。

        事件类型:
            {"event": "thinking", ...}   — 开始思考
            {"event": "tool_start", ...} — 开始执行工具
            {"event": "tool_result", ...} — 工具执行结果
            {"event": "solo_plan", ...}  — 执行计划（PLAN_EXECUTE）
            {"event": "delta", "content": "..."} — 文本增量
            {"event": "done", ...}       — 完成
            {"event": "error", ...}      — 错误

        V6: ContentProfile → CapabilityContext → 四模式路由。
        TOOL_READY 时使用混合模式（chat 处理工具循环，最终结果按 chunk yield）。
        PLAN_EXECUTE 时先规划再执行，带错误恢复。
        FAST_CHAT 时保持纯流式输出。
        """
        # V7.5: 暂存 mission context 供 _handle_tool_calls 中记录参数偏好
        self._current_mission_context = {
            "user_id": mission.context.get("user_id", ""),
            "position_id": mission.context.get("position_id", ""),
            "org_id": mission.context.get("org_id", ""),
        }
        start_time = time.time()
        total_tokens = 0
        model_used = ""

        try:
            # 1. 内容画像 + 能力评估 + 模式决策（零成本）
            profile = self._profile_content(mission)
            cap = self._assess_capabilities(profile)
            mode = self._decide_mode(profile, cap)

            logger.info(
                "V6路由(stream): agent=%s mode=%s degraded=%s instruction='%s'",
                self.config.agent_id, mode.value, cap.degraded,
                mission.instruction[:60],
            )

            # 2. 获取可用工具（TOOL_READY 和 PLAN_EXECUTE 都需要）
            tools = None
            if mode in (ExecutionMode.TOOL_READY, ExecutionMode.PLAN_EXECUTE) and self.tool_provider:
                position_tools = mission.context.get("position_tools")
                tools = await self.tool_provider.get_tools_for_llm(
                    self.config.agent_id,
                    mission_instruction=mission.instruction,
                    position_tools=position_tools,
                )
                if not tools:
                    tools = None

            # V23: pre_llm Hook — 在 LLM 调用前拦截（可修改工具列表）
            if self.hook_manager and tools is not None:
                from core.hooks import HookContext as _PreHC
                _pre_ctx = _PreHC(
                    message=mission.instruction or "",
                    message_length=len(mission.instruction or ""),
                    has_attachments=bool(mission.context.get("attachments")),
                    from_quick_action=bool(mission.context.get("from_quick_action")),
                    session_message_count=len(mission.context.get("conversation_history", [])),
                    last_turn_used_tools=bool(mission.context.get("last_turn_used_tools")),
                    tools=tools,
                    extra={"attachments": mission.context.get("attachments", [])},
                )
                _pre_result = self.hook_manager.execute("pre_llm", _pre_ctx)
                if _pre_result.action == "modify" and _pre_result.modified_tools is not None:
                    tools = _pre_result.modified_tools
                elif _pre_result.action == "block":
                    yield {"event": "delta", "content": _pre_result.block_reason}
                    yield {"event": "done", "content": _pre_result.block_reason}
                    return
                # 超短追问 → 注入确认指令到 mission context
                if _pre_ctx.extra.get("need_clarification"):
                    mission.context["_clarification_hint"] = (
                        "用户消息较简短，如果意图不明确，用一句话追问具体需求即可，不要主动展开执行。"
                    )

            # 3. 检索记忆、接口、Skill Knowledge、Playbook 经验
            memories = await self._retrieve_memories(mission)
            agent_interfaces = self._get_agent_interfaces()
            skill_knowledge = self._get_skill_knowledge(mission)

            # 3.1 Playbook 经验回注
            playbook_text = ""
            try:
                from memory.playbook import PersonalPlaybook
                _pb_agent = mission.target_agent or self.config.agent_id or ""
                _pb_db = str(self._engine.root_dir / "data" / "memories.db") if hasattr(self, '_engine') and self._engine else "data/memories.db"
                _pb = PersonalPlaybook(_pb_agent, _pb_db)
                _pb_rules = await _pb.get_active_rules()
                if _pb_rules:
                    playbook_text = _pb.format_for_context(_pb_rules)
            except Exception:
                pass

            # 3.5 PLAN_EXECUTE: 规划阶段（注入工具目录让规划更精准）
            plan_directive = ""
            if mode == ExecutionMode.PLAN_EXECUTE:
                plan_messages = self._build_conversation_messages(mission)
                plan_text, plan_tokens, plan_reasoning = await self._generate_plan(
                    mission, plan_messages, tools=tools,
                )
                total_tokens += plan_tokens
                # 推送推理过程（规划阶段的深度思考）
                if plan_reasoning:
                    yield {"event": "reasoning", "content": plan_reasoning, "phase": "planning"}
                if plan_text:
                    plan_directive = ContextBuilder.build_plan_directive(plan_text)
                    logger.info("规划注入(stream): plan_length=%d", len(plan_directive))
                    # 推送规划结果到前端（复用 PlanCollapse 组件）
                    yield {"event": "solo_plan", "content": plan_text}

            # 4. 构建上下文（注入能力状态 + 计划指令 + RAG 知识）
            is_tool_mode = (mode in (ExecutionMode.TOOL_READY, ExecutionMode.PLAN_EXECUTE) and tools is not None)
            rag_results = mission.context.get("rag_results")
            ctx = self.context_builder.build(
                agent_config=self.config,
                mission=mission,
                profile_config=self.profile_config,
                memories=memories,
                agent_interfaces=agent_interfaces,
                skill_knowledge=skill_knowledge,
                include_tool_hint=is_tool_mode,
                is_task_mode=is_tool_mode,
                capability_notes=cap.notes,
                rag_results=rag_results,
                playbook_text=playbook_text,
                # PLAN_EXECUTE 强制使用 Level 2 上下文
                complexity_override="complex" if mode == ExecutionMode.PLAN_EXECUTE else None,
            )

            # 注入规划指令到 system prompt 末尾
            system_prompt = ctx.system_prompt
            if plan_directive:
                system_prompt += plan_directive

            # V23: 超短追问确认指令注入
            _clarification = mission.context.get("_clarification_hint")
            if _clarification:
                system_prompt += f"\n\n[重要提示]\n{_clarification}"

            # 5. 选择模型
            model_alias = self._select_model(mission, ctx.complexity)
            provider, model_id = self.llm.resolve_model(model_alias)
            model_used = model_id

            # 网络搜索标记
            web_search_enabled = bool(mission.context.get("web_search", False))

            # 复杂任务首次调用启用深度推理
            first_call_budget = 0
            if ctx.complexity == "complex":
                first_call_budget = self._get_reasoning_budget("complex_first_call")

            # 发送 thinking 事件
            yield {
                "event": "thinking",
                "agent_id": self.config.agent_id,
                "agent_name": self.config.name,
                "model": model_id,
                "chat_mode": (mode == ExecutionMode.FAST_CHAT),
            }

            messages = self._build_conversation_messages(mission)
            collected_text = ""

            if is_tool_mode:
                # ── TOOL_READY / PLAN_EXECUTE: LLM 调用带工具 ──
                response = await self.llm.chat(
                    model_alias=model_alias,
                    system=system_prompt,
                    messages=messages,
                    temperature=self.config.llm.get("temperature", 0.7),
                    max_tokens=mission.constraints.get("max_tokens", 4096),
                    tools=tools,
                    agent_id=self.config.agent_id,
                    mission_id=mission.id,
                    thinking_budget=first_call_budget,
                    web_search=web_search_enabled,
                )
                total_tokens += response.total_tokens
                content = response.content or ""
                model_used = response.model

                # 推送推理过程（执行阶段的深度思考）
                if response.reasoning_content:
                    yield {"event": "reasoning", "content": response.reasoning_content, "phase": "executing"}

                # 首次回复：有工具调用→solo_thinking，否则→delta
                chunk_size = 40
                if content.strip():
                    if response.tool_calls:
                        yield {"event": "solo_thinking", "content": content}
                    else:
                        for i in range(0, len(content), chunk_size):
                            yield {"event": "delta", "content": content[i:i + chunk_size]}
                    collected_text += content

                loop_count = 0
                error_tracker = _ToolErrorTracker()
                _emitted_files: set[str] = set()  # 去重已推送的文件卡片
                while response.tool_calls and loop_count < MAX_TOOL_LOOPS:
                    loop_count += 1

                    # 通知前端工具调用开始
                    for tc in response.tool_calls:
                        yield {
                            "event": "tool_start",
                            "tool": tc["name"],
                            "input": tc.get("input", {}),
                        }

                    # 执行工具（带计时）
                    import time as _t
                    _tool_start = _t.time()
                    tool_results = await self._handle_tool_calls(response.tool_calls)
                    _tool_elapsed_ms = int((_t.time() - _tool_start) * 1000)

                    # V23: post_tool Hook — 工具执行后拦截
                    _hook_blocked = False
                    if self.hook_manager:
                        from core.hooks import HookContext as _PostHC
                        for tr in tool_results:
                            _pt_ctx = _PostHC(
                                message=mission.instruction or "",
                                tool_name=tr["name"],
                                tool_result=tr["result"],
                                tool_duration_ms=_tool_elapsed_ms,
                                tool_call_count=loop_count,
                                elapsed_ms=int((_t.time() - start_time) * 1000) if 'start_time' in dir() else 0,
                            )
                            _pt_result = self.hook_manager.execute("post_tool", _pt_ctx)
                            # 截断过大结果
                            if _pt_result.action == "modify" and _pt_result.modified_output:
                                tr["result"] = _pt_result.modified_output
                            # 拦截（工具循环超限/超时）
                            if _pt_result.action == "block":
                                tr["result"] += f"\n[Hook 拦截: {_pt_result.block_reason}]"
                                _hook_blocked = True
                                break

                    # 错误追踪：连续失败时注入 rethink 指令
                    needs_rethink = error_tracker.record_results(tool_results)

                    # 通知前端工具结果 + 文件检测（去重）
                    # 匹配两种模式：1) data/outputs/xxx 或 data\outputs\xxx  2) 纯文件名 xxx.ext
                    _file_pattern = re.compile(r'data[/\\]outputs[/\\]([\w\-./\\]+\.\w+)')
                    _filename_pattern = re.compile(r'(?:^|[\s:：])([A-Za-z0-9_\u4e00-\u9fff][\w\u4e00-\u9fff\-. ]*\.(?:pdf|xlsx|xls|docx|doc|csv|pptx|png|jpg|txt))', re.MULTILINE)
                    _outputs_dir = Path("data/outputs")
                    for tr in tool_results:
                        yield {
                            "event": "tool_result",
                            "tool": tr["name"],
                            "result": tr["result"][:500],
                        }
                        _result_text = tr["result"]
                        _found_files: list[str] = []

                        # 模式1: 完整路径 data/outputs/xxx
                        for match in _file_pattern.findall(_result_text):
                            fname = match.replace("\\", "/").split("/")[-1]
                            _found_files.append(fname)

                        # 模式2: 纯文件名，检查是否存在于 data/outputs/
                        for match in _filename_pattern.findall(_result_text):
                            fname = match.strip()
                            if fname not in _found_files and (_outputs_dir / fname).is_file():
                                _found_files.append(fname)

                        # 生成文件卡片
                        for fname in _found_files:
                            if fname in _emitted_files:
                                continue
                            fpath = _outputs_dir / fname
                            if fpath.is_file():
                                _emitted_files.add(fname)
                                yield {
                                    "event": "file_card",
                                    "filename": fname,
                                    "url": f"/api/v1/files/download/{fname}",
                                    "preview_url": f"/api/v1/files/preview/{fname}",
                                    "size": fpath.stat().st_size,
                                    "type": fpath.suffix.lstrip('.'),
                                }

                    # V23: Hook 拦截时中断工具循环，但先让 LLM 生成最终回复
                    if _hook_blocked:
                        # 把已有的工具结果发给 LLM，不带 tools 参数，让它生成总结
                        assistant_msg = {"role": "assistant", "content": content or ""}
                        if response.tool_calls:
                            assistant_msg["_tool_calls"] = response.tool_calls
                        messages.append(assistant_msg)
                        for tr in tool_results:
                            messages.append({
                                "role": "tool",
                                "tool_call_id": tr["tool_call_id"],
                                "name": tr["name"],
                                "content": tr["result"],
                            })
                        messages.append({"role": "user", "content": "请根据以上工具执行结果，直接给出最终回复。"})
                        try:
                            final_resp = await self.llm.chat(
                                model_alias=model_alias,
                                system=system_prompt,
                                messages=messages,
                                temperature=self.config.llm.get("temperature", 0.7),
                                max_tokens=mission.constraints.get("max_tokens", 4096),
                                agent_id=self.config.agent_id,
                                mission_id=mission.id,
                            )
                            total_tokens += final_resp.total_tokens
                            if final_resp.content and final_resp.content.strip():
                                content = final_resp.content
                                for i in range(0, len(content), chunk_size):
                                    yield {"event": "delta", "content": content[i:i + chunk_size]}
                                collected_text += "\n\n" + content
                        except Exception as _e:
                            logger.warning("Hook 拦截后最终回复失败: %s", _e)
                        break

                    # 构建消息继续对话（包含工具调用信息以便 LLM 正确格式化）
                    assistant_msg = {"role": "assistant", "content": content or ""}
                    if response.tool_calls:
                        assistant_msg["_tool_calls"] = response.tool_calls
                    messages.append(assistant_msg)
                    for tr in tool_results:
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tr["tool_call_id"],
                            "name": tr["name"],
                            "content": tr["result"],
                        })

                    # 连续失败 → 注入 rethink 指令 + 启用深度推理
                    rethink_budget = 0
                    if needs_rethink:
                        rethink_msg = error_tracker.get_rethink_message()
                        logger.warning(
                            "注入 rethink(stream): agent=%s consecutive_failures=%d",
                            self.config.agent_id, MAX_CONSECUTIVE_TOOL_FAILURES,
                        )
                        messages.append({"role": "user", "content": rethink_msg})
                        rethink_budget = self._get_reasoning_budget("error_recovery")

                    # 再次调用 LLM
                    logger.info(
                        "工具循环 #%d: 发送 %d 条消息给 LLM, agent=%s",
                        loop_count, len(messages), self.config.agent_id,
                    )
                    response = await self.llm.chat(
                        model_alias=model_alias,
                        system=system_prompt,
                        messages=messages,
                        temperature=self.config.llm.get("temperature", 0.7),
                        max_tokens=mission.constraints.get("max_tokens", 4096),
                        tools=tools,
                        agent_id=self.config.agent_id,
                        mission_id=mission.id,
                        thinking_budget=rethink_budget,
                    )
                    total_tokens += response.total_tokens
                    content = response.content or ""
                    logger.info(
                        "工具循环 #%d: LLM 返回 %d tokens, tool_calls=%d",
                        loop_count, response.total_tokens, len(response.tool_calls),
                    )

                    # 推送推理过程（错误恢复的深度思考）
                    if response.reasoning_content:
                        yield {"event": "reasoning", "content": response.reasoning_content, "phase": "executing"}

                    # 推送本轮回复：有后续工具调用→solo_thinking，否则→delta（最终回答）
                    if content.strip():
                        if response.tool_calls:
                            yield {"event": "solo_thinking", "content": content}
                        else:
                            for i in range(0, len(content), chunk_size):
                                yield {"event": "delta", "content": content[i:i + chunk_size]}
                        collected_text += "\n\n" + content

                # ── 续问机制：LLM 用了工具但可能提前停了（智能判断） ──
                if (
                    loop_count > 0
                    and not response.tool_calls
                    and _looks_like_premature_stop(content, had_tool_calls=True)
                ):
                    nudge_count = 0
                    while nudge_count < MAX_CONTINUATION_NUDGES:
                        nudge_count += 1
                        logger.info(
                            "续问(stream) #%d: LLM 回复疑似提前中断(%d字), agent=%s",
                            nudge_count, len((content or "").strip()),
                            self.config.agent_id,
                        )
                        messages.append({"role": "assistant", "content": content or ""})
                        messages.append({"role": "user", "content": _CONTINUATION_NUDGE})

                        response = await self.llm.chat(
                            model_alias=model_alias,
                            system=system_prompt,
                            messages=messages,
                            temperature=self.config.llm.get("temperature", 0.7),
                            max_tokens=mission.constraints.get("max_tokens", 4096),
                            tools=tools,
                            agent_id=self.config.agent_id,
                            mission_id=mission.id,
                        )
                        total_tokens += response.total_tokens
                        content = response.content or ""

                        # 如果 LLM 重新开始调工具，回到工具循环
                        if response.tool_calls:
                            while response.tool_calls and loop_count < MAX_TOOL_LOOPS:
                                loop_count += 1
                                for tc in response.tool_calls:
                                    yield {
                                        "event": "tool_start",
                                        "tool": tc["name"],
                                        "input": tc.get("input", {}),
                                    }
                                tool_results = await self._handle_tool_calls(
                                    response.tool_calls
                                )
                                _fp = re.compile(r'data/outputs/([\w\-./]+\.\w+)')
                                for tr in tool_results:
                                    yield {
                                        "event": "tool_result",
                                        "tool": tr["name"],
                                        "result": tr["result"][:500],
                                    }
                                    for match in _fp.findall(tr["result"]):
                                        fpath = Path("data/outputs") / match
                                        if fpath.is_file():
                                            yield {
                                                "event": "file_card",
                                                "filename": fpath.name,
                                                "url": f"/api/v1/files/download/{match}",
                                                "preview_url": f"/api/v1/files/preview/{match}",
                                                "size": fpath.stat().st_size,
                                                "type": fpath.suffix.lstrip('.'),
                                            }
                                assistant_msg = {"role": "assistant", "content": content or ""}
                                if response.tool_calls:
                                    assistant_msg["_tool_calls"] = response.tool_calls
                                messages.append(assistant_msg)
                                for tr in tool_results:
                                    messages.append({
                                        "role": "tool",
                                        "tool_call_id": tr["tool_call_id"],
                                        "name": tr["name"],
                                        "content": tr["result"],
                                    })
                                response = await self.llm.chat(
                                    model_alias=model_alias,
                                    system=system_prompt,
                                    messages=messages,
                                    temperature=self.config.llm.get("temperature", 0.7),
                                    max_tokens=mission.constraints.get("max_tokens", 4096),
                                    tools=tools,
                                    agent_id=self.config.agent_id,
                                    mission_id=mission.id,
                                )
                                total_tokens += response.total_tokens
                                content = response.content or ""
                            break  # 工具循环结束，退出续问

                        # LLM 给了充实回复（无更多工具），视为完成
                        if len(content.strip()) >= _SHORT_REPLY_THRESHOLD:
                            break

                    # 推送续问后的最终回复
                    if content.strip():
                        for i in range(0, len(content), chunk_size):
                            yield {"event": "delta", "content": content[i:i + chunk_size]}
                        collected_text += "\n\n" + content

            else:
                # ── FAST_CHAT / 无工具：纯流式 ──
                async for chunk in self.llm.stream(
                    model_alias=model_alias,
                    system=system_prompt,
                    messages=messages,
                    temperature=self.config.llm.get("temperature", 0.7),
                    max_tokens=mission.constraints.get("max_tokens", 4096),
                    agent_id=self.config.agent_id,
                    mission_id=mission.id,
                    web_search=web_search_enabled,
                ):
                    # stream() 可能 yield dict（推理事件）或 str（文本增量）
                    if isinstance(chunk, dict) and chunk.get("type") == "reasoning":
                        yield {"event": "reasoning", "content": chunk["content"], "phase": "executing"}
                    else:
                        collected_text += chunk
                        yield {"event": "delta", "content": chunk}

            # 6. 存储记忆
            await self._store_memory(mission, collected_text)

            duration = time.time() - start_time

            logger.info(
                "流式任务完成: agent=%s mission=%s duration=%.1fs",
                self.config.agent_id, mission.id, duration,
            )

            yield {
                "event": "done",
                "mission_id": mission.id,
                "agent_id": self.config.agent_id,
                "agent_name": self.config.name,
                "model": model_used,
                "tokens_used": total_tokens,
                "duration_ms": int(duration * 1000),
                "content": collected_text,
                "citations": mission.context.get("rag_citations", []),
            }

        except Exception as e:
            logger.error(
                "流式任务失败: agent=%s mission=%s error=%s",
                self.config.agent_id, mission.id, e,
            )
            yield {"event": "error", "content": str(e)}

    # ── 模型选择 ────────────────────────────────────────────

    def _select_model(self, mission: Mission, complexity: str) -> str:
        """
        根据任务复杂度和 Agent 配置选择模型。

        优先级:
        1. Mission.force_model（用户强制指定）
        2. Agent 配置中的 complex_model（复杂任务）
        3. Agent 配置中的 default_model（默认）
        4. LLM 路由（按复杂度）
        """
        # 用户强制指定
        if mission.force_model:
            return mission.force_model

        # Agent 配置
        if complexity == "complex":
            complex_model = self.config.llm.get("complex_model")
            if complex_model:
                return complex_model

        default_model = self.config.llm.get("default_model")
        if default_model:
            return default_model

        # 全局路由
        complexity_map = {"simple": "simple", "medium": "standard", "complex": "complex"}
        route_complexity = complexity_map.get(complexity, "standard")
        return self.llm.route_model(route_complexity)

    # ── 记忆检索 ────────────────────────────────────────────

    async def _retrieve_memories(self, mission: Mission) -> list[str]:
        """检索与当前任务相关的记忆。"""
        memories: list[str] = []

        if not self.memory_store and not self.memory_retriever:
            return memories

        agent_id = self.config.agent_id
        top_k = self.config.memory.get("retrieval_top_k", 3)

        # 语义检索
        if self.memory_retriever:
            try:
                results = self.memory_retriever.search(
                    query=mission.instruction,
                    agent_id=agent_id,
                    top_k=top_k,
                )
                for r in results:
                    memories.append(r["content"])
            except Exception as e:
                logger.warning("语义记忆检索失败: %s", e)

        # V14: 从 mission context 获取 org_id
        org_id = mission.context.get("org_id", "")

        # 最近的短期记忆
        if self.memory_store and not memories:
            try:
                recent = await self.memory_store.get_short_term(agent_id, limit=top_k, org_id=org_id)
                for m in recent:
                    memories.append(m.content)
            except Exception as e:
                logger.warning("短期记忆读取失败: %s", e)

        # 长期记忆（高重要度）
        if self.memory_store:
            try:
                long_term = await self.memory_store.get_long_term(agent_id, limit=2, org_id=org_id)
                for m in long_term:
                    if m.content not in memories:
                        memories.append(m.content)
            except Exception as e:
                logger.warning("长期记忆读取失败: %s", e)

        return memories

    # ── 协作接口 ────────────────────────────────────────────

    def _get_agent_interfaces(self) -> list[dict]:
        """获取当前 Agent 可协作的 Agent 接口信息。"""
        if not self.profile_bundle:
            return []

        accessible = self.config.capabilities.get("can_access_agents", [])
        if not accessible:
            return []

        interfaces = []
        for aid in accessible:
            agent_cfg = self.profile_bundle.get_agent(aid)
            if agent_cfg:
                interfaces.append({
                    "agent_id": aid,
                    "interface": agent_cfg.soul_interface,
                })
        return interfaces

    def _get_skill_knowledge(self, mission: Mission) -> str:
        """
        V4: 根据 Agent 拥有的技能，获取 Skill Knowledge 注入文本。

        将 Agent 的技能知识（方法论、交付模板、行业知识、实战经验）
        组合为一段可注入 system prompt 的文本。

        仅注入与当前 Agent 相关的、等级最高的技能知识。
        """
        if not self.profile_bundle or not self.config.skills:
            return ""

        skill_loader = self.profile_bundle.skill_loader
        if not skill_loader or skill_loader.count() == 0:
            return ""

        industry = ""
        if self.profile_bundle.profile:
            industry = self.profile_bundle.profile.industry

        parts: list[str] = []
        for skill_entry in self.config.skills:
            skill_id = skill_entry.get("skill", "")
            level = skill_entry.get("level", 1)
            if not skill_id:
                continue

            # 只注入高等级技能的知识（level >= 3），低等级技能不需要完整方法论
            if level < 3:
                continue

            knowledge_text = skill_loader.get_knowledge_for_context(
                skill_id=skill_id,
                industry=industry,
                include_learned=(level >= 4),  # 只有高手才用实战经验
            )
            if knowledge_text:
                parts.append(knowledge_text)

        return "\n\n".join(parts)

    # ── 工具调用处理 ────────────────────────────────────────

    async def _handle_tool_calls(self, tool_calls: list[dict]) -> list[dict]:
        """
        通过 ToolProvider 执行 LLM 返回的工具调用。

        如果 ToolProvider 不可用，返回降级提示。
        """
        if not self.tool_provider:
            return [
                {
                    "name": tc["name"],
                    "tool_call_id": tc.get("id", ""),
                    "result": f"[工具 {tc['name']} 暂未实现，请直接根据已有知识回答]",
                }
                for tc in tool_calls
            ]

        import json as _json

        results = []
        for tc in tool_calls:
            name = tc["name"]
            params = tc.get("input", {})
            tool_call_id = tc.get("id", "")

            # OpenAI 兼容接口返回 JSON 字符串，Anthropic 返回字典
            if isinstance(params, str):
                try:
                    params = _json.loads(params)
                except (ValueError, TypeError):
                    params = {"raw_input": params}

            logger.info("执行工具: name=%s params=%s", name, params)
            try:
                # Level 1: 精确匹配（内置工具秒回）
                tool_def = self.tool_provider.registry.exact_match(name)
                # Fallback: 四级 resolve 链（语义搜索→MCP→组合→动态创造）
                if not tool_def:
                    try:
                        tool_def = await asyncio.wait_for(
                            self.tool_provider.resolve(name, agent_id=self.config.agent_id),
                            timeout=15.0,
                        )
                    except asyncio.TimeoutError:
                        logger.warning("工具解析超时: name=%s", name)
                        tool_def = None
                if tool_def:
                    result_str = await self.tool_provider.execute(
                        tool_def, params,
                        agent_id=self.config.agent_id,
                    )
                else:
                    result_str = f"未找到工具 '{name}'"
            except Exception as e:
                logger.warning("工具执行失败: %s error=%s", name, e)
                result_str = f"工具执行出错: {e}"

            results.append({
                "name": name,
                "tool_call_id": tool_call_id,
                "result": result_str,
                "params": params,
            })

            # V7.5: 记录工具参数偏好（越用越聪明）
            if tool_def and isinstance(params, dict):
                try:
                    _ls = getattr(self, '_engine', None)
                    _ls = getattr(_ls, '_learned_store', None) if _ls else None
                    if _ls and hasattr(_ls, 'record_param_preference'):
                        _skip_keys = {"data", "content", "text", "raw_input", "query", "instruction", "prompt", "message"}
                        _mission_ctx = getattr(self, '_current_mission_context', {})
                        _uid = _mission_ctx.get("user_id", "")
                        _pid = _mission_ctx.get("position_id", "")
                        if _uid and _pid:
                            for pk, pv in params.items():
                                if pk not in _skip_keys and isinstance(pv, (str, int, float, bool)) and str(pv).strip():
                                    await _ls.record_param_preference(
                                        user_id=_uid, position_id=_pid,
                                        param_key=f"{name}.{pk}", param_value=str(pv),
                                    )
                except Exception:
                    pass

        return results

    # ── 记忆存储 ────────────────────────────────────────────

    async def _store_memory(self, mission: Mission, content: str) -> None:
        """将任务结果存入记忆。"""
        if not self.memory_store:
            return

        agent_id = self.config.agent_id
        org_id = mission.context.get("org_id", "")

        # 存储任务摘要为短期记忆
        summary = f"任务: {mission.instruction[:80]} -> 结果: {content[:120]}"
        try:
            entry = await self.memory_store.store(
                agent_id=agent_id,
                content=summary,
                type="short_term",
                importance=0.6,
                mission_id=mission.id,
                org_id=org_id,
            )

            # 同步到向量库
            if self.memory_retriever:
                self.memory_retriever.store_embedding(entry)

            logger.debug("记忆已存储: agent=%s memory_id=%s", agent_id, entry.id)
        except Exception as e:
            logger.warning("记忆存储失败: %s", e)

    # ── 辅助 ────────────────────────────────────────────────

    @staticmethod
    def _step_to_dict(step: StepResult) -> dict:
        """将 StepResult 转为字典。"""
        return {
            "step_id": step.step_id,
            "agent_id": step.agent_id,
            "content": step.content,
            "tokens_used": step.tokens_used,
            "model": step.model,
            "quality_score": step.quality_score,
            "quality_decision": step.quality_decision,
            "duration": step.duration,
            "tool_calls": step.tool_calls,
        }
