"""
AgentForge V6.4 — 上下文窗口管理器

监控对话 messages 的 token 数，分级压缩以防溢出。

V6.4 扩容：阈值提高 + 保留更多轮数，充分利用 200K 窗口。
- <80%:    不处理
- 80-90%:  温和压缩，保留最近 8 轮 + 摘要旧消息
- 90-95%:  激进压缩，保留最近 3 轮 + 全局摘要
- >95%:    抛出 ContextOverflowError
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.llm import ResilientLLMClient

logger = logging.getLogger(__name__)

# 各模型的大致上下文窗口 (tokens)
MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    "claude-haiku-4-5-20251001": 200_000,
    "claude-sonnet-4-5-20250929": 200_000,
    "claude-opus-4-6": 200_000,
    "deepseek-chat": 64_000,
    "qwen-max": 32_000,
}

DEFAULT_CONTEXT_WINDOW = 128_000


class ContextOverflowError(Exception):
    """上下文窗口溢出。"""


class ContextWindowManager:
    """
    上下文窗口管理器。

    监控对话 messages 的累计 token 数，在接近窗口上限时
    自动压缩旧消息，防止溢出。

    用法:
        manager = ContextWindowManager(model_id="claude-sonnet-4-5-20250929")
        messages = manager.manage(messages, system_tokens=500)
        # messages 可能被压缩
    """

    # V6.4: 压缩阈值提高（200K 窗口下，70% = 140K 就开始压缩太早了）
    THRESHOLD_NORMAL = 0.80      # 80% 以下不压缩（160K tokens 可用）
    THRESHOLD_MODERATE = 0.90    # 80-90%: 温和压缩
    THRESHOLD_AGGRESSIVE = 0.95  # 90-95%: 激进压缩

    def __init__(
        self,
        model_id: str = "",
        context_window: int | None = None,
        llm_client: "ResilientLLMClient | None" = None,
    ):
        if context_window:
            self.context_window = context_window
        else:
            self.context_window = MODEL_CONTEXT_WINDOWS.get(model_id, DEFAULT_CONTEXT_WINDOW)

        self.model_id = model_id
        self.llm_client = llm_client

    # ── 主入口 ────────────────────────────────────────────

    async def manage(
        self,
        messages: list[dict],
        system_tokens: int = 0,
    ) -> list[dict]:
        """
        检查并按需压缩 messages。

        Args:
            messages: 对话消息列表
            system_tokens: system prompt 已占用的 token 数

        Returns:
            压缩后的 messages（可能与原列表不同）

        Raises:
            ContextOverflowError: 压缩后仍超 95%
        """
        if not messages:
            return messages

        msg_tokens = self._estimate_messages_tokens(messages)
        total_tokens = system_tokens + msg_tokens
        ratio = total_tokens / self.context_window if self.context_window > 0 else 0

        logger.debug(
            "ContextWindow: total=%d, window=%d, ratio=%.1f%%",
            total_tokens, self.context_window, ratio * 100,
        )

        # 正常范围
        if ratio < self.THRESHOLD_NORMAL:
            return messages

        # 温和压缩：摘要旧消息
        if ratio < self.THRESHOLD_MODERATE:
            logger.info("ContextWindow: 温和压缩 (%.0f%%)", ratio * 100)
            return await self._moderate_compress(messages, system_tokens)

        # 激进压缩
        if ratio < self.THRESHOLD_AGGRESSIVE:
            logger.warning("ContextWindow: 激进压缩 (%.0f%%)", ratio * 100)
            return await self._aggressive_compress(messages, system_tokens)

        # 超限
        logger.error("ContextWindow: 溢出 (%.0f%%)", ratio * 100)
        # 先尝试一次激进压缩
        compressed = await self._aggressive_compress(messages, system_tokens)
        compressed_tokens = system_tokens + self._estimate_messages_tokens(compressed)
        if compressed_tokens / self.context_window >= self.THRESHOLD_AGGRESSIVE:
            raise ContextOverflowError(
                f"上下文溢出: {compressed_tokens}/{self.context_window} "
                f"({compressed_tokens/self.context_window:.0%})，激进压缩后仍超限"
            )
        return compressed

    # ── 温和压缩 ──────────────────────────────────────────

    async def _moderate_compress(
        self,
        messages: list[dict],
        system_tokens: int,
    ) -> list[dict]:
        """
        温和压缩：保留最近 8 轮对话，将更早的消息摘要为一条。
        V6.4: 从 4 轮扩到 8 轮，充分保留近期上下文。
        """
        if len(messages) <= 16:
            return messages

        # V6.4: 最近 8 轮 (16 条消息) 保留
        keep_count = 16
        old_messages = messages[:-keep_count]
        recent_messages = messages[-keep_count:]

        summary = await self._summarize_messages(old_messages)

        # 将摘要作为第一条消息
        result = [
            {"role": "user", "content": f"[之前对话摘要]\n{summary}"},
            {"role": "assistant", "content": "好的，我已了解之前的对话内容。请继续。"},
        ]
        result.extend(recent_messages)

        logger.info(
            "温和压缩: %d 条消息 → %d 条 (摘要了 %d 条旧消息)",
            len(messages), len(result), len(old_messages),
        )
        return result

    # ── 激进压缩 ──────────────────────────────────────────

    async def _aggressive_compress(
        self,
        messages: list[dict],
        system_tokens: int,
    ) -> list[dict]:
        """
        激进压缩：保留最近 3 轮 + 全局摘要。
        V6.4: 从 1 轮扩到 3 轮，避免丢失关键交付上下文。
        """
        if len(messages) <= 6:
            return messages

        # V6.4: 保留最近 3 轮 (6 条)
        old_messages = messages[:-6]
        last_turn = messages[-6:]

        summary = await self._summarize_messages(old_messages)

        result = [
            {"role": "user", "content": f"[全部对话摘要]\n{summary}"},
            {"role": "assistant", "content": "了解。"},
        ]
        result.extend(last_turn)

        logger.warning(
            "激进压缩: %d 条消息 → %d 条",
            len(messages), len(result),
        )
        return result

    # ── 消息摘要 ──────────────────────────────────────────

    async def _summarize_messages(self, messages: list[dict]) -> str:
        """
        用 LLM (Haiku) 将多条消息压缩为一段摘要。
        如果 LLM 不可用，退化为规则摘要。
        """
        if not messages:
            return ""

        # V6.4: 提取更多内容（每条消息最多 500 字符），保障摘要质量
        text_parts = []
        for msg in messages:
            role = msg.get("role", "unknown")
            content = msg.get("content", "")
            if isinstance(content, str):
                text_parts.append(f"{role}: {content[:500]}")

        conversation_text = "\n".join(text_parts)

        # 尝试 LLM 摘要
        if self.llm_client:
            try:
                response = await self.llm_client.chat(
                    model_alias="haiku",
                    system=(
                        "你是一个对话摘要专家。将以下对话压缩为结构化的中文摘要。\n"
                        "必须保留: 1)用户的核心需求 2)已完成的操作和结果 "
                        "3)生成的文件名和路径 4)关键决策和结论 5)待解决的问题"
                    ),
                    messages=[{"role": "user", "content": f"请摘要以下对话:\n{conversation_text}"}],
                    max_tokens=500,
                    temperature=0.2,
                    agent_id="_context_compressor",
                )
                return response.content
            except Exception as e:
                logger.warning("LLM 摘要失败，使用规则摘要: %s", e)

        # 规则退化：提取每条消息的前 50 字符
        return self._rule_based_summary(messages)

    @staticmethod
    def _rule_based_summary(messages: list[dict]) -> str:
        """
        规则摘要：提取关键信息。
        V6.4: 增加提取长度（80→150），保留更多条目（5→8），
        优先保留含文件/结论的消息。
        """
        summaries = []
        for msg in messages:
            content = msg.get("content", "")
            role = msg.get("role", "")
            if isinstance(content, str) and content.strip():
                snippet = content.strip()[:150]
                prefix = "用户: " if role == "user" else "助手: "
                summaries.append(f"{prefix}{snippet}")

        if not summaries:
            return "（无内容）"

        # V6.4: 最多保留 8 条摘要（首尾各 3 + 省略号）
        if len(summaries) > 8:
            summaries = summaries[:3] + ["..."] + summaries[-3:]
        return "\n".join(summaries)

    # ── Token 估算 ────────────────────────────────────────

    @staticmethod
    def _estimate_messages_tokens(messages: list[dict]) -> int:
        """估算 messages 列表的 token 数。"""
        total = 0
        for msg in messages:
            # 每条消息的 overhead (role, formatting) ≈ 4 tokens
            total += 4
            content = msg.get("content", "")
            if isinstance(content, str):
                ascii_chars = sum(1 for c in content if ord(c) < 128)
                cjk_chars = len(content) - ascii_chars
                total += int(ascii_chars / 4 + cjk_chars * 1.5)
            elif isinstance(content, list):
                # 多模态消息
                for block in content:
                    if isinstance(block, dict):
                        text = block.get("text", "")
                        total += len(text) // 3
        return total
