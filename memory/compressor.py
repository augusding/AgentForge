"""
AgentForge V3 — 记忆压缩器

当 Agent 的短期记忆超过阈值时，自动用 LLM (Haiku) 摘要压缩。
压缩后将多条旧记忆合并为一条长期记忆。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from core.models import MemoryEntry

if TYPE_CHECKING:
    from core.llm import ResilientLLMClient
    from memory.store import MemoryStore
    from memory.retriever import MemoryRetriever

logger = logging.getLogger(__name__)


class MemoryCompressor:
    """
    记忆压缩器。

    用法:
        compressor = MemoryCompressor(memory_store, retriever, llm_client, threshold=50)
        compressed = await compressor.auto_compress("ceo")
    """

    def __init__(
        self,
        store: "MemoryStore",
        retriever: "MemoryRetriever | None" = None,
        llm_client: "ResilientLLMClient | None" = None,
        threshold: int = 50,
    ):
        self.store = store
        self.retriever = retriever
        self.llm_client = llm_client
        self.threshold = threshold

    # ── 自动压缩 ──────────────────────────────────────────

    async def auto_compress(self, agent_id: str) -> bool:
        """
        检查并自动压缩 Agent 的短期记忆。

        如果短期记忆数超过阈值，将最旧的一半摘要压缩为
        一条长期记忆，并删除原始条目。

        Returns:
            是否执行了压缩
        """
        count = await self.store.count(agent_id, type="short_term")
        if count < self.threshold:
            logger.debug("记忆未达阈值: agent=%s count=%d threshold=%d", agent_id, count, self.threshold)
            return False

        logger.info("触发记忆压缩: agent=%s count=%d threshold=%d", agent_id, count, self.threshold)

        # 获取全部短期记忆
        all_memories = await self.store.get_short_term(agent_id, limit=count)

        # 保留最近一半，压缩较旧一半
        keep_count = count // 2
        to_compress = all_memories[keep_count:]  # 旧的 (get_short_term 是倒序的)

        if not to_compress:
            return False

        # 压缩
        summary = await self.compress(to_compress)

        # 存为长期记忆
        avg_importance = sum(m.importance for m in to_compress) / len(to_compress)
        new_importance = min(avg_importance + 0.1, 1.0)  # 压缩记忆适当提升重要度

        entry = await self.store.store(
            agent_id=agent_id,
            content=summary,
            type="long_term",
            importance=new_importance,
            mission_id="",
        )

        # 在向量库中也存储摘要
        if self.retriever:
            self.retriever.store_embedding(entry)

        # 删除已压缩的原始记忆
        for m in to_compress:
            await self.store.delete(m.id)
            if self.retriever:
                self.retriever.delete_embedding(agent_id, m.id)

        logger.info(
            "记忆压缩完成: agent=%s compressed=%d entries -> 1 summary (%d chars)",
            agent_id, len(to_compress), len(summary),
        )
        return True

    # ── 压缩核心 ──────────────────────────────────────────

    async def compress(self, memories: list[MemoryEntry]) -> str:
        """
        将多条记忆压缩为一段摘要。

        优先使用 LLM (Haiku)，失败时退化为规则摘要。

        Args:
            memories: 待压缩的记忆列表

        Returns:
            压缩后的摘要文本
        """
        if not memories:
            return ""

        # 构建待摘要文本
        text_parts = []
        for m in memories:
            importance_label = "高" if m.importance >= 0.7 else ("中" if m.importance >= 0.4 else "低")
            text_parts.append(f"[{importance_label}] {m.content}")

        full_text = "\n".join(text_parts)

        # 尝试 LLM 压缩
        if self.llm_client:
            try:
                response = await self.llm_client.chat(
                    model_alias="haiku",
                    system=(
                        "你是一个记忆摘要专家。将以下多条记忆条目压缩为一段精炼的中文摘要。"
                        "保留关键事实、数据、决策和结论。删除重复和低价值信息。"
                        "摘要应在200字以内。"
                    ),
                    messages=[{"role": "user", "content": f"请摘要以下记忆:\n{full_text}"}],
                    max_tokens=400,
                    temperature=0.2,
                    agent_id="_memory_compressor",
                )
                logger.info("LLM 记忆压缩: %d条 -> %d字", len(memories), len(response.content))
                return response.content
            except Exception as e:
                logger.warning("LLM 压缩失败，使用规则压缩: %s", e)

        # 规则退化
        return self._rule_based_compress(memories)

    @staticmethod
    def _rule_based_compress(memories: list[MemoryEntry]) -> str:
        """
        规则摘要：按重要度排序，保留高重要度记忆的前80字。
        """
        sorted_mems = sorted(memories, key=lambda m: m.importance, reverse=True)

        parts = []
        total_chars = 0
        max_chars = 500

        for m in sorted_mems:
            snippet = m.content.strip()[:80]
            if total_chars + len(snippet) > max_chars:
                break
            parts.append(snippet)
            total_chars += len(snippet)

        return f"[摘要 {len(memories)}条记忆] " + " | ".join(parts)
