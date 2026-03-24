"""
AgentForge V3 — 语义记忆检索

基于 ChromaDB 的向量检索，为 Agent 提供语义相关记忆。
"""

from __future__ import annotations

import logging
from pathlib import Path

import chromadb
from chromadb.config import Settings

from core.models import MemoryEntry

logger = logging.getLogger(__name__)

# ChromaDB 集合名前缀
COLLECTION_PREFIX = "agent_memory_"


class MemoryRetriever:
    """
    语义记忆检索器。

    为每个 Agent 维护一个 ChromaDB 集合，支持存储 embedding 和语义搜索。
    使用 ChromaDB 内置的默认 embedding 函数（all-MiniLM-L6-v2）。

    用法:
        retriever = MemoryRetriever("data/chroma")
        retriever.store_embedding(memory_entry)
        results = retriever.search("今日销售趋势", agent_id="analyst", top_k=3)
    """

    def __init__(self, persist_dir: str = "data/chroma"):
        self.persist_dir = persist_dir
        Path(persist_dir).mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(
            path=persist_dir,
            settings=Settings(anonymized_telemetry=False),
        )
        self._collections: dict[str, chromadb.Collection] = {}
        logger.debug("MemoryRetriever 初始化: %s", persist_dir)

    # ── 集合管理 ──────────────────────────────────────────

    def _get_collection(self, agent_id: str) -> chromadb.Collection:
        """获取或创建 Agent 的 ChromaDB 集合。"""
        if agent_id not in self._collections:
            name = f"{COLLECTION_PREFIX}{agent_id}"
            self._collections[agent_id] = self._client.get_or_create_collection(
                name=name,
                metadata={"agent_id": agent_id},
            )
        return self._collections[agent_id]

    # ── 存储 ──────────────────────────────────────────────

    def store_embedding(self, entry: MemoryEntry) -> str:
        """
        将记忆条目存入向量库。

        Args:
            entry: MemoryEntry 对象

        Returns:
            embedding_id (与 entry.id 相同)
        """
        collection = self._get_collection(entry.agent_id)
        collection.upsert(
            ids=[entry.id],
            documents=[entry.content],
            metadatas=[{
                "type": entry.type,
                "importance": entry.importance,
                "mission_id": entry.mission_id or "",
                "created_at": entry.created_at,
                # V3.2: 存储来源和分类信息，用于检索排序加权
                "source": getattr(entry, "source", "auto_extract"),
                "category": getattr(entry, "category", "insight"),
                "importance_label": getattr(entry, "importance_label", "medium"),
            }],
        )
        logger.debug(
            "Embedding stored: agent=%s id=%s source=%s len=%d",
            entry.agent_id, entry.id,
            getattr(entry, "source", "auto_extract"),
            len(entry.content),
        )
        return entry.id

    def store_batch(self, entries: list[MemoryEntry]) -> int:
        """批量存储记忆。"""
        if not entries:
            return 0

        # 按 agent_id 分组
        by_agent: dict[str, list[MemoryEntry]] = {}
        for e in entries:
            by_agent.setdefault(e.agent_id, []).append(e)

        count = 0
        for agent_id, agent_entries in by_agent.items():
            collection = self._get_collection(agent_id)
            collection.upsert(
                ids=[e.id for e in agent_entries],
                documents=[e.content for e in agent_entries],
                metadatas=[{
                    "type": e.type,
                    "importance": e.importance,
                    "mission_id": e.mission_id or "",
                    "created_at": e.created_at,
                } for e in agent_entries],
            )
            count += len(agent_entries)

        logger.debug("Batch stored: %d entries across %d agents", count, len(by_agent))
        return count

    # ── 检索 ──────────────────────────────────────────────

    def search(
        self,
        query: str,
        agent_id: str,
        top_k: int = 3,
        type_filter: str | None = None,
        min_importance: float = 0.0,
    ) -> list[dict]:
        """
        语义搜索相关记忆。

        Args:
            query: 查询文本
            agent_id: Agent ID
            top_k: 返回数量
            type_filter: 过滤记忆类型 ("short_term" | "long_term")
            min_importance: 最小重要度阈值

        Returns:
            list[dict]: 每项包含 id, content, distance, metadata
        """
        collection = self._get_collection(agent_id)

        # 检查集合是否有数据
        if collection.count() == 0:
            return []

        # 构建 where 条件
        where_conditions = []
        if type_filter:
            where_conditions.append({"type": {"$eq": type_filter}})
        if min_importance > 0:
            where_conditions.append({"importance": {"$gte": min_importance}})

        where = None
        if len(where_conditions) == 1:
            where = where_conditions[0]
        elif len(where_conditions) > 1:
            where = {"$and": where_conditions}

        # 确保 top_k 不超过集合大小
        actual_k = min(top_k, collection.count())
        if actual_k == 0:
            return []

        try:
            results = collection.query(
                query_texts=[query],
                n_results=actual_k,
                where=where,
            )
        except Exception as e:
            logger.warning("语义检索失败: %s", e)
            return []

        # 组装结果
        output = []
        if results and results["ids"] and results["ids"][0]:
            ids = results["ids"][0]
            docs = results["documents"][0] if results["documents"] else [""] * len(ids)
            distances = results["distances"][0] if results["distances"] else [0.0] * len(ids)
            metadatas = results["metadatas"][0] if results["metadatas"] else [{}] * len(ids)

            from datetime import datetime

            for i in range(len(ids)):
                meta = metadatas[i]
                raw_distance = distances[i]

                # V3.2: 来源权重 — 主动写入的记忆在排序中获得加权
                source = meta.get("source", "auto_extract")
                source_weight = 0.7 if source == "agent_initiative" else 1.0
                # V24: 蒸馏记忆额外加权
                if source == "conversation_distillation":
                    source_weight = 0.6

                # V3.2: 重要度权重
                imp_label = meta.get("importance_label", "medium")
                importance_weight = {
                    "low": 1.0, "medium": 0.9, "high": 0.8, "critical": 0.7
                }.get(imp_label, 0.9)

                # V24: 时效衰减 — 每天增加 0.5% 距离惩罚，30 天 ≈ 15% 惩罚
                time_decay = 1.0
                created_at = meta.get("created_at", "")
                if created_at:
                    try:
                        days_old = (datetime.now() - datetime.fromisoformat(created_at)).days
                        time_decay = 1.0 + max(days_old, 0) * 0.005
                    except (ValueError, TypeError):
                        pass

                weighted_distance = raw_distance * source_weight * importance_weight * time_decay

                output.append({
                    "id": ids[i],
                    "content": docs[i],
                    "distance": raw_distance,
                    "weighted_distance": weighted_distance,
                    "metadata": meta,
                })

            # V3.2: 按加权距离重排序
            output.sort(key=lambda x: x["weighted_distance"])

            # V24: MMR 去重 — 移除与已选结果高度相似的候选
            if len(output) > 1:
                output = self._mmr_filter(output, top_k)

        logger.debug(
            "语义检索: agent=%s query='%s' results=%d",
            agent_id, query[:30], len(output),
        )
        return output

    @staticmethod
    def _mmr_filter(candidates: list[dict], top_k: int, lambda_: float = 0.7) -> list[dict]:
        """
        V24: MMR（最大边际相关性）去重。

        迭代选择：优先选相关度高 + 与已选结果不重复的候选。
        使用字符级 Jaccard 相似度（轻量，不需要额外 embedding）。
        """
        if len(candidates) <= top_k:
            return candidates

        def _char_sim(a: str, b: str) -> float:
            sa, sb = set(a), set(b)
            if not sa or not sb:
                return 0.0
            return len(sa & sb) / len(sa | sb)

        selected: list[dict] = [candidates[0]]
        remaining = candidates[1:]

        while len(selected) < top_k and remaining:
            best_idx = 0
            best_score = -1.0
            for i, cand in enumerate(remaining):
                # 相关度分（距离越小越好，转为越大越好）
                relevance = 1.0 / (1.0 + cand["weighted_distance"])
                # 与已选结果的最大相似度
                max_sim = max(_char_sim(cand["content"], s["content"]) for s in selected)
                # MMR 分数
                mmr = lambda_ * relevance - (1 - lambda_) * max_sim
                if mmr > best_score:
                    best_score = mmr
                    best_idx = i

            selected.append(remaining.pop(best_idx))

        return selected

    # ── 删除 ──────────────────────────────────────────────

    def delete_embedding(self, agent_id: str, memory_id: str) -> None:
        """删除单条 embedding。"""
        collection = self._get_collection(agent_id)
        try:
            collection.delete(ids=[memory_id])
        except Exception:
            pass

    def delete_agent_embeddings(self, agent_id: str) -> None:
        """清空 Agent 的全部 embedding。"""
        name = f"{COLLECTION_PREFIX}{agent_id}"
        try:
            self._client.delete_collection(name)
            self._collections.pop(agent_id, None)
            logger.info("已清空 Agent embedding: %s", agent_id)
        except Exception:
            pass

    # ── 统计 ──────────────────────────────────────────────

    def count(self, agent_id: str) -> int:
        """获取 Agent 的 embedding 数量。"""
        collection = self._get_collection(agent_id)
        return collection.count()
