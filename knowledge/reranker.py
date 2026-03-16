"""
AgentForge V7 — 轻量级 Reranker

借鉴 RAGFlow 的两层重排设计：
1. 内置混合重排（token overlap + 向量分数加权）— 零成本
2. 可选 LLM Rerank（用 LLM 判断相关性）— 高精度但消耗 token

默认使用方案1（零成本），可通过配置切换到方案2。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# jieba 延迟加载
_jieba = None


def _get_jieba():
    global _jieba
    if _jieba is None:
        import jieba
        jieba.setLogLevel(logging.WARNING)
        _jieba = jieba
    return _jieba


@dataclass
class RankedChunk:
    """重排后的检索结果。"""
    text: str
    score: float             # 综合得分 (0-1)
    vector_score: float      # 向量相似度得分
    keyword_score: float     # 关键词匹配得分
    source: str = ""         # 检索来源: "vector" / "keyword" / "both"


class HybridReranker:
    """
    混合重排器。

    功能：
    1. 融合向量检索和 BM25 关键词检索的结果
    2. 基于 token overlap 计算关键词匹配度
    3. 相似度阈值过滤噪声
    4. 可选 LLM rerank 精排

    用法:
        reranker = HybridReranker()
        results = reranker.rerank(
            query="退货政策",
            vector_results=[("chunk1", 0.85), ("chunk2", 0.72)],
            keyword_results=[("chunk1", 3.2), ("chunk3", 2.1)],
        )
    """

    def __init__(
        self,
        vector_weight: float = 0.7,
        keyword_weight: float = 0.3,
        similarity_threshold: float = 0.50,
        max_results: int = 5,
    ):
        """
        Args:
            vector_weight: 向量检索权重（0-1）
            keyword_weight: 关键词检索权重（0-1），与 vector_weight 之和应为 1
            similarity_threshold: 最低相似度阈值，低于此值的结果被过滤
            max_results: 最大返回结果数
        """
        total = vector_weight + keyword_weight
        self.vector_weight = vector_weight / total
        self.keyword_weight = keyword_weight / total
        self.similarity_threshold = similarity_threshold
        self.max_results = max_results

    def rerank(
        self,
        query: str,
        vector_results: list[tuple[str, float]] | None = None,
        keyword_results: list[tuple[str, str, float]] | None = None,
        boost_weights: dict[str, float] | None = None,  # V19: 知识热度提权
    ) -> list[RankedChunk]:
        """
        混合重排。

        Args:
            query: 原始查询
            vector_results: 向量检索结果 [(text, cosine_similarity), ...]
            keyword_results: BM25 检索结果 [(doc_id, text, bm25_score), ...]

        Returns:
            重排后的 RankedChunk 列表（按综合得分降序）
        """
        # 收集所有候选文本（去重）
        candidates: dict[str, RankedChunk] = {}  # text -> RankedChunk

        # 处理向量结果
        if vector_results:
            for text, sim_score in vector_results:
                text_key = text.strip()
                if not text_key:
                    continue
                if text_key in candidates:
                    candidates[text_key].vector_score = max(
                        candidates[text_key].vector_score, sim_score
                    )
                    candidates[text_key].source = "both"
                else:
                    candidates[text_key] = RankedChunk(
                        text=text_key,
                        score=0.0,
                        vector_score=sim_score,
                        keyword_score=0.0,
                        source="vector",
                    )

        # 处理关键词结果（BM25 分数归一化到 0-1）
        if keyword_results:
            max_bm25 = max((s for _, _, s in keyword_results), default=1.0) or 1.0
            for doc_id, text, bm25_score in keyword_results:
                text_key = text.strip()
                if not text_key:
                    continue
                normalized = bm25_score / max_bm25
                if text_key in candidates:
                    candidates[text_key].keyword_score = max(
                        candidates[text_key].keyword_score, normalized
                    )
                    candidates[text_key].source = "both"
                else:
                    candidates[text_key] = RankedChunk(
                        text=text_key,
                        score=0.0,
                        vector_score=0.0,
                        keyword_score=normalized,
                        source="keyword",
                    )

        if not candidates:
            return []

        # 计算 token overlap 增强（对所有候选项）
        query_tokens = set(self._tokenize(query))

        for chunk in candidates.values():
            # Token overlap 作为关键词得分的补充（如果没有 BM25 结果）
            if chunk.keyword_score == 0 and query_tokens:
                chunk_tokens = set(self._tokenize(chunk.text))
                overlap = len(query_tokens & chunk_tokens)
                if overlap > 0:
                    chunk.keyword_score = min(overlap / len(query_tokens), 1.0) * 0.5

            # 加权融合
            chunk.score = (
                self.vector_weight * chunk.vector_score
                + self.keyword_weight * chunk.keyword_score
            )

            # V19: 知识热度提权
            if boost_weights:
                # Check if any boost key is a substring of the chunk text
                for boost_key, weight in boost_weights.items():
                    if boost_key in chunk.text:
                        chunk.score *= weight
                        break

        # 过滤低分噪声
        filtered = [
            c for c in candidates.values()
            if c.score >= self.similarity_threshold
        ]

        # 按综合得分降序
        filtered.sort(key=lambda c: c.score, reverse=True)

        # 多样性去重：如果两个 chunk 内容高度重叠，只保留分数高的
        deduplicated = self._deduplicate(filtered)

        return deduplicated[:self.max_results]

    def _deduplicate(self, chunks: list[RankedChunk], overlap_threshold: float = 0.8) -> list[RankedChunk]:
        """
        内容去重：如果两个 chunk 的 token 重叠度超过阈值，只保留分数高的。
        """
        if len(chunks) <= 1:
            return chunks

        result: list[RankedChunk] = []
        seen_token_sets: list[set[str]] = []

        for chunk in chunks:
            tokens = set(self._tokenize(chunk.text))
            if not tokens:
                result.append(chunk)
                continue

            is_duplicate = False
            for seen in seen_token_sets:
                if not seen:
                    continue
                overlap = len(tokens & seen) / min(len(tokens), len(seen))
                if overlap >= overlap_threshold:
                    is_duplicate = True
                    break

            if not is_duplicate:
                result.append(chunk)
                seen_token_sets.append(tokens)

        return result

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        """中文分词。"""
        try:
            jieba = _get_jieba()
            return [t for t in jieba.lcut(text.lower()) if len(t) > 1 and t.strip()]
        except Exception:
            # 降级：简单按空格和标点切分
            return [t for t in re.split(r'[\s,，。！？；;:.!?]+', text.lower()) if len(t) > 1]
