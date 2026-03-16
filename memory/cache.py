"""
AgentForge V3 — 结果缓存

基于 instruction 哈希做 key，带 TTL 过期机制。
缓存命中时直接返回，实现零 Token 消耗。
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class CacheEntry:
    """缓存条目。"""
    key: str
    value: Any
    created_at: float           # time.time()
    ttl: float                  # 秒
    hit_count: int = 0
    agent_id: str = ""
    tokens_saved: int = 0       # 该缓存每次命中节省的 token 数

    @property
    def is_expired(self) -> bool:
        return time.time() - self.created_at > self.ttl


class ResultCache:
    """
    指令结果缓存。

    基于 (agent_id, instruction) 的哈希做 key，TTL 过期。
    缓存命中时直接返回历史结果，节省 Token。

    用法:
        cache = ResultCache(ttl_hours=24)
        # 查缓存
        hit = cache.get(agent_id="ceo", instruction="今日销售额是多少")
        if hit:
            return hit  # 零 Token 消耗

        # 正常 LLM 调用...
        result = await llm.chat(...)

        # 存缓存
        cache.put(agent_id="ceo", instruction="...", value=result, tokens_used=500)
    """

    def __init__(self, ttl_hours: float = 24, max_size: int = 500):
        self.ttl_seconds = ttl_hours * 3600
        self.max_size = max_size
        self._store: dict[str, CacheEntry] = {}

        # 统计
        self.total_hits = 0
        self.total_misses = 0
        self.total_tokens_saved = 0

    # ── 缓存键 ───────────────────────────────────────────

    @staticmethod
    def _make_key(agent_id: str, instruction: str) -> str:
        """生成缓存键: agent_id + instruction 的 SHA256 前16位。"""
        raw = f"{agent_id}:{instruction.strip()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    # ── 读取 ──────────────────────────────────────────────

    def get(self, agent_id: str, instruction: str) -> Any | None:
        """
        查询缓存。

        Returns:
            缓存的值（命中），或 None（未命中/已过期）
        """
        key = self._make_key(agent_id, instruction)
        entry = self._store.get(key)

        if entry is None:
            self.total_misses += 1
            return None

        if entry.is_expired:
            del self._store[key]
            self.total_misses += 1
            logger.debug("Cache expired: key=%s agent=%s", key, agent_id)
            return None

        # 命中
        entry.hit_count += 1
        self.total_hits += 1
        self.total_tokens_saved += entry.tokens_saved

        logger.info(
            "Cache hit: agent=%s, tokens_saved=%d, hits=%d",
            agent_id, entry.tokens_saved, entry.hit_count,
        )
        return entry.value

    # ── 写入 ──────────────────────────────────────────────

    def put(
        self,
        agent_id: str,
        instruction: str,
        value: Any,
        tokens_used: int = 0,
        ttl_hours: float | None = None,
    ) -> None:
        """
        写入缓存。

        Args:
            agent_id: Agent ID
            instruction: 原始指令
            value: 要缓存的值
            tokens_used: 本次调用消耗的 token 数（用于统计节省量）
            ttl_hours: 自定义 TTL（覆盖全局默认）
        """
        # 容量控制
        if len(self._store) >= self.max_size:
            self._evict()

        key = self._make_key(agent_id, instruction)
        ttl = (ttl_hours * 3600) if ttl_hours else self.ttl_seconds

        self._store[key] = CacheEntry(
            key=key,
            value=value,
            created_at=time.time(),
            ttl=ttl,
            agent_id=agent_id,
            tokens_saved=tokens_used,
        )

        logger.debug("Cache put: key=%s agent=%s ttl=%.0fh", key, agent_id, ttl / 3600)

    # ── 管理 ──────────────────────────────────────────────

    def invalidate(self, agent_id: str, instruction: str) -> bool:
        """手动失效一条缓存。"""
        key = self._make_key(agent_id, instruction)
        if key in self._store:
            del self._store[key]
            return True
        return False

    def clear(self) -> int:
        """清空全部缓存，返回清除条目数。"""
        count = len(self._store)
        self._store.clear()
        logger.info("Cache cleared: %d entries", count)
        return count

    def cleanup_expired(self) -> int:
        """清理所有过期条目，返回清除数。"""
        expired_keys = [k for k, v in self._store.items() if v.is_expired]
        for k in expired_keys:
            del self._store[k]
        if expired_keys:
            logger.debug("Cache cleanup: %d expired entries removed", len(expired_keys))
        return len(expired_keys)

    def stats(self) -> dict:
        """返回缓存统计。"""
        self.cleanup_expired()
        return {
            "size": len(self._store),
            "max_size": self.max_size,
            "total_hits": self.total_hits,
            "total_misses": self.total_misses,
            "hit_rate": (
                self.total_hits / (self.total_hits + self.total_misses)
                if (self.total_hits + self.total_misses) > 0
                else 0.0
            ),
            "total_tokens_saved": self.total_tokens_saved,
        }

    # ── 淘汰 ──────────────────────────────────────────────

    def _evict(self) -> None:
        """
        淘汰策略：先清过期，再按 LRU (created_at 最早) 淘汰。
        """
        removed = self.cleanup_expired()
        if len(self._store) < self.max_size:
            return

        # 按创建时间排序，删除最旧的 10%
        evict_count = max(1, self.max_size // 10)
        sorted_keys = sorted(self._store, key=lambda k: self._store[k].created_at)
        for key in sorted_keys[:evict_count]:
            del self._store[key]

        logger.debug("Cache evict: removed %d entries", evict_count)
