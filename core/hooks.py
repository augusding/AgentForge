"""
AgentForge V23 — Hook 拦截器系统

在 LLM 调用前后设置确定性拦截点，执行不依赖模型判断的硬规则。

三个阶段:
  pre_llm   — LLM 调用前（可修改 tools/messages）
  post_tool — 每次工具执行后（可中断循环）
  post_llm  — LLM 返回后、发送给用户前（可修改/拦截输出）

设计原则:
  1. Hook 不判断用户意图，只基于客观属性做门控
  2. 默认放行，只拦截确定性违规
  3. 零延迟：同步代码，< 1ms
  4. 可配置：每个 Hook 可独立启用/禁用
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# ── 数据结构 ──────────────────────────────────────────────────────

@dataclass
class HookContext:
    """Hook 执行上下文 — 所有 Hook 共享"""

    # 消息属性
    message: str = ""
    message_length: int = 0
    has_attachments: bool = False
    from_quick_action: bool = False
    session_message_count: int = 0
    last_turn_used_tools: bool = False

    # 工具属性（pre_llm 阶段）
    tools: list[dict] | None = None

    # 工具执行属性（post_tool 阶段）
    tool_call_count: int = 0
    tool_name: str = ""
    tool_result: str = ""
    tool_duration_ms: int = 0

    # 输出属性（post_llm 阶段）
    output_content: str = ""
    total_tokens: int = 0
    elapsed_ms: int = 0

    # 扩展上下文
    extra: dict = field(default_factory=dict)


@dataclass
class HookResult:
    """Hook 执行结果"""

    action: str = "pass"                    # "pass" | "modify" | "block"
    modified_tools: list | None = None      # pre_llm: 修改后的工具列表
    modified_output: str = ""               # post_tool/post_llm: 修改后的内容
    block_reason: str = ""                  # block 时的原因
    warning: str = ""                       # 附加警告（记录日志，不阻断）


# ── Hook 基类 ─────────────────────────────────────────────────────

class Hook(ABC):
    """Hook 基类"""

    name: str = "base_hook"
    enabled: bool = True

    @abstractmethod
    def execute(self, ctx: HookContext) -> HookResult:
        """执行拦截逻辑，返回结果。"""
        ...


# ── HookManager ───────────────────────────────────────────────────

class HookManager:
    """
    确定性拦截器管理器。

    用法:
        mgr = HookManager()
        mgr.register("pre_llm", ToolGateHook())
        mgr.register("post_tool", ToolLoopGuardHook())

        result = mgr.execute("pre_llm", HookContext(message="上午好", tools=[...]))
        if result.action == "modify":
            tools = result.modified_tools
    """

    STAGES = ("pre_llm", "post_tool", "post_llm")

    def __init__(self):
        self._hooks: dict[str, list[Hook]] = {s: [] for s in self.STAGES}

    def register(self, stage: str, hook: Hook) -> None:
        """注册 Hook 到指定阶段。"""
        if stage not in self.STAGES:
            raise ValueError(f"Invalid stage '{stage}', must be one of {self.STAGES}")
        self._hooks[stage].append(hook)
        logger.debug("Hook 注册: stage=%s hook=%s", stage, hook.name)

    def execute(self, stage: str, ctx: HookContext) -> HookResult:
        """
        顺序执行指定阶段的所有 Hook。

        规则：
        - "block" 立即返回，后续 Hook 不执行
        - "modify" 累积，最后一个 modify 生效
        - "pass" 继续下一个 Hook
        """
        final_result = HookResult(action="pass")

        for hook in self._hooks.get(stage, []):
            if not hook.enabled:
                continue

            try:
                result = hook.execute(ctx)
            except Exception as e:
                logger.warning("Hook 执行异常: hook=%s error=%s", hook.name, e)
                continue

            # 收集警告
            if result.warning:
                if final_result.warning:
                    final_result.warning += "\n" + result.warning
                else:
                    final_result.warning = result.warning

            # block 立即返回
            if result.action == "block":
                logger.info("Hook 拦截: hook=%s reason=%s", hook.name, result.block_reason)
                return result

            # modify 累积
            if result.action == "modify":
                final_result.action = "modify"
                if result.modified_tools is not None:
                    final_result.modified_tools = result.modified_tools
                if result.modified_output:
                    final_result.modified_output = result.modified_output

        return final_result

    def get_stats(self) -> dict:
        """返回已注册的 Hook 统计。"""
        return {
            stage: [{"name": h.name, "enabled": h.enabled} for h in hooks]
            for stage, hooks in self._hooks.items()
        }


# ═══════════════════════════════════════════════════════════════════
# 内置 Hook 实现
# ═══════════════════════════════════════════════════════════════════


class ToolGateHook(Hook):
    """
    pre_llm: 基于客观属性的工具需求评分，低分时不传工具。

    评分信号（全部客观，无语义判断）：
    - 消息长度 > 8 字 → +1
    - 含疑问标记（? 吗 呢 么）→ +1
    - 含数字 → +1

    强制放行（不计分）：有附件 / 来自快捷键 / 上轮用了工具

    得分 = 0 → 不传工具（LLM 纯文字回复）
    得分 > 0 → 传工具（LLM 自主判断）

    少量误判可接受：LLM 无工具仍能回复，用户下一条消息会更具体。
    """

    name = "tool_gate"

    def execute(self, ctx: HookContext) -> HookResult:
        # ── 强制放行信号 ──
        if ctx.has_attachments:
            return HookResult(action="pass")
        if ctx.from_quick_action:
            return HookResult(action="pass")
        if ctx.last_turn_used_tools:
            return HookResult(action="pass")

        text = ctx.message.strip()
        is_followup = ctx.session_message_count > 1

        # ── 追问 + 超短(≤4字) → 传工具但标记需要确认 ──
        if is_followup and len(text) <= 4:
            ctx.extra["need_clarification"] = True
            logger.debug("ToolGateHook: short followup, need_clarification, message='%s'", text)
            return HookResult(action="pass")

        # ── 追问 + 正常长度 → 正常放行 ──
        if is_followup:
            return HookResult(action="pass")

        # ── 首条消息：客观属性计分 ──
        score = 0

        if len(text) > 8:
            score += 1

        if "?" in text or "\uff1f" in text or text.endswith(("\u5417", "\u5462", "\u4e48")):
            score += 1

        if any(c.isdigit() for c in text):
            score += 1

        # ── 门控决策 ──
        if score == 0:
            logger.debug("ToolGateHook: score=0, no tools, message='%s'", text[:20])
            return HookResult(action="modify", modified_tools=[])

        return HookResult(action="pass")


class ToolLoopGuardHook(Hook):
    """
    post_tool: 限制单次请求的工具调用次数和总耗时。

    防止：
    - LLM 死循环调用工具
    - 单次工具卡死
    - 请求总耗时过长
    """

    name = "tool_loop_guard"

    def __init__(
        self,
        max_tool_calls: int = 8,
        max_total_ms: int = 180_000,
        max_single_tool_ms: int = 60_000,
    ):
        self.max_tool_calls = max_tool_calls
        self.max_total_ms = max_total_ms
        self.max_single_tool_ms = max_single_tool_ms

    def execute(self, ctx: HookContext) -> HookResult:
        # 单次工具超时
        if ctx.tool_duration_ms > self.max_single_tool_ms:
            return HookResult(
                action="block",
                block_reason=(
                    f"工具 {ctx.tool_name} 执行超时 "
                    f"({ctx.tool_duration_ms}ms > {self.max_single_tool_ms}ms)"
                ),
            )

        # 总调用次数
        if ctx.tool_call_count >= self.max_tool_calls:
            return HookResult(
                action="block",
                block_reason=f"已达到单次最大工具调用次数 ({self.max_tool_calls})",
            )

        # 总请求耗时
        if ctx.elapsed_ms > self.max_total_ms:
            return HookResult(
                action="block",
                block_reason=f"请求总耗时超限 ({ctx.elapsed_ms}ms > {self.max_total_ms}ms)",
            )

        return HookResult(action="pass")


class ToolResultSizeHook(Hook):
    """
    post_tool: 截断过大的工具返回结果，防止 token 爆炸。
    """

    name = "tool_result_size"

    def __init__(self, max_result_chars: int = 5000):
        self.max_result_chars = max_result_chars

    def execute(self, ctx: HookContext) -> HookResult:
        if ctx.tool_result and len(ctx.tool_result) > self.max_result_chars:
            truncated = (
                ctx.tool_result[:self.max_result_chars]
                + f"\n\n[结果已截断，原始长度 {len(ctx.tool_result)} 字符]"
            )
            return HookResult(action="modify", modified_output=truncated)

        return HookResult(action="pass")


class AttachmentRouterHook(Hook):
    """
    pre_llm: 有附件时在系统提示中注入文件处理提示。

    不修改工具列表（所有工具已全部暴露），
    而是通过 extra 字段传递附件信息供 prompt 使用。
    """

    name = "attachment_router"

    EXTENSION_TOOL_MAP = {
        ".xlsx": "excel_processor", ".xls": "excel_processor",
        ".csv": "csv_processor",
        ".docx": "word_processor", ".doc": "word_processor",
        ".pdf": "pdf_processor",
        ".pptx": "ppt_processor", ".ppt": "ppt_processor",
        ".png": "image_processor", ".jpg": "image_processor",
        ".jpeg": "image_processor",
    }

    def execute(self, ctx: HookContext) -> HookResult:
        if not ctx.has_attachments:
            return HookResult(action="pass")

        # 从附件信息提取建议工具
        attachments = ctx.extra.get("attachments", [])
        suggested_tools = set()
        for att in attachments:
            filename = att.get("filename", "")
            ext = ("." + filename.rsplit(".", 1)[-1]).lower() if "." in filename else ""
            tool = self.EXTENSION_TOOL_MAP.get(ext)
            if tool:
                suggested_tools.add(tool)

        if suggested_tools:
            ctx.extra["suggested_tools"] = list(suggested_tools)

        return HookResult(action="pass")


class OutputSafetyHook(Hook):
    """
    post_llm: 增强版输出安全检查。

    整合现有 OutputGuard 的 PII/敏感词检测，
    新增输出长度异常检测。
    """

    name = "output_safety"

    def __init__(self, output_guard: Any = None, max_output_chars: int = 8000):
        self._output_guard = output_guard
        self.max_output_chars = max_output_chars

    def execute(self, ctx: HookContext) -> HookResult:
        warnings: list[str] = []
        content = ctx.output_content

        if not content:
            return HookResult(action="pass")

        # 1. 现有 OutputGuard 检查（PII + 敏感词）
        if self._output_guard:
            try:
                check = self._output_guard.check(content)
                if check.has_pii:
                    warnings.append(f"PII 检测: {', '.join(check.pii_types)}")
                if check.has_sensitive_keywords:
                    kw_violations = [v for v in check.violations if v.startswith("敏感关键词")]
                    if kw_violations:
                        warnings.append("；".join(kw_violations))
            except Exception as e:
                logger.debug("OutputGuard 检查异常: %s", e)

        # 2. 输出过长警告
        if len(content) > self.max_output_chars:
            warnings.append(f"输出内容较长 ({len(content)} 字符)，建议检查是否有冗余信息")

        if warnings:
            warning_text = "\n\n---\n\u26a0\ufe0f 安全提醒: " + "；".join(warnings)
            return HookResult(action="modify", modified_output=warning_text, warning="；".join(warnings))

        return HookResult(action="pass")


class CostGuardHook(Hook):
    """
    post_llm: 单次请求 token 消耗监控。
    """

    name = "cost_guard"

    def __init__(self, warn_threshold: int = 15000):
        self.warn_threshold = warn_threshold

    def execute(self, ctx: HookContext) -> HookResult:
        if ctx.total_tokens > self.warn_threshold:
            return HookResult(
                action="pass",
                warning=f"单次请求消耗 {ctx.total_tokens} tokens (阈值 {self.warn_threshold})",
            )
        return HookResult(action="pass")


# ═══════════════════════════════════════════════════════════════════
# 异步 Post-Mission 回调（不阻塞主响应流）
# ═══════════════════════════════════════════════════════════════════

@dataclass
class PostMissionContext:
    """Post-mission 回调上下文"""
    user_id: str = ""
    position_id: str = ""
    conversation: list[dict] = field(default_factory=list)  # 本轮对话消息
    output_content: str = ""       # AI 最终输出
    tools_used: list[str] = field(default_factory=list)


class PostMissionCallback(ABC):
    """异步 post-mission 回调基类"""
    name: str = "base_callback"
    enabled: bool = True

    @abstractmethod
    async def execute(self, ctx: PostMissionContext) -> None:
        ...


class BusinessSignalExtractCallback(PostMissionCallback):
    """
    post_mission: 从对话内容中自动提取业务指标信号。

    轻量实现：正则匹配已知 metric_key + 数值，不调 LLM。
    """

    name = "business_signal_extract"

    def __init__(self):
        import re
        # 匹配中文指标名+数值的模式，如: "eCPM 35.2" "填充率 87%" "收入 12.5万"
        self._number_pattern = re.compile(
            r'(?:(?:是|为|到|达|降到|升到|跌到|涨到|变成)\s*)'
            r'(\d+(?:\.\d+)?)\s*(?:%|万|元|分|个|条|次)?',
        )
        self._metric_names: dict[str, str] = {}  # display_name → metric_key

    def set_metric_names(self, metrics: dict[str, str]) -> None:
        """设置指标名到 key 的映射。如 {"填充率": "fill_rate", "eCPM": "overall_ecpm"}"""
        self._metric_names = metrics

    async def execute(self, ctx: PostMissionContext) -> None:
        if not self._metric_names or not ctx.conversation:
            return

        from core.daily_context import add_business_signal

        # 扫描用户消息（不扫描 AI 回复，避免误提取）
        user_texts = [
            m.get("content", "")
            for m in ctx.conversation
            if m.get("role") == "user"
        ]
        full_text = " ".join(user_texts)

        for name, key in self._metric_names.items():
            if name not in full_text:
                continue

            # 找到指标名后，在其附近提取数值
            idx = full_text.index(name)
            nearby = full_text[idx:idx + len(name) + 30]
            match = self._number_pattern.search(nearby)
            if not match:
                continue

            try:
                value = float(match.group(1))
                await add_business_signal(
                    position_id=ctx.position_id,
                    metric_key=key,
                    value=value,
                    source="chat_extract",
                    context=nearby[:50],
                    user_id=ctx.user_id,
                )
                logger.debug("自动提取信号: %s = %s", key, value)
            except (ValueError, TypeError):
                continue


class PostMissionRunner:
    """管理和执行 post-mission 异步回调（fire-and-forget，不阻塞响应）"""

    def __init__(self):
        self._callbacks: list[PostMissionCallback] = []

    def register(self, callback: PostMissionCallback) -> None:
        self._callbacks.append(callback)
        logger.debug("Post-mission 回调注册: %s", callback.name)

    def fire(self, ctx: PostMissionContext) -> None:
        """触发所有回调（异步，不阻塞）"""
        import asyncio

        for cb in self._callbacks:
            if not cb.enabled:
                continue
            try:
                asyncio.ensure_future(self._safe_execute(cb, ctx))
            except RuntimeError:
                pass  # 无事件循环时跳过

    @staticmethod
    async def _safe_execute(cb: PostMissionCallback, ctx: PostMissionContext) -> None:
        try:
            await cb.execute(ctx)
        except Exception as e:
            logger.debug("Post-mission 回调失败: %s — %s", cb.name, e)


# ═══════════════════════════════════════════════════════════════════
# 工厂函数 — 创建默认 HookManager
# ═══════════════════════════════════════════════════════════════════

def create_default_hook_manager(output_guard: Any = None) -> HookManager:
    """创建带有全部默认 Hook 的 HookManager。"""
    mgr = HookManager()

    # pre_llm
    mgr.register("pre_llm", ToolGateHook())
    mgr.register("pre_llm", AttachmentRouterHook())

    # post_tool
    mgr.register("post_tool", ToolLoopGuardHook())
    mgr.register("post_tool", ToolResultSizeHook())

    # post_llm
    mgr.register("post_llm", OutputSafetyHook(output_guard=output_guard))
    mgr.register("post_llm", CostGuardHook())

    logger.info("HookManager 初始化: %d 个 Hook 已注册", sum(len(v) for v in mgr._hooks.values()))
    return mgr


def create_post_mission_runner() -> PostMissionRunner:
    """创建带有默认回调的 PostMissionRunner。"""
    runner = PostMissionRunner()
    runner.register(BusinessSignalExtractCallback())
    return runner
