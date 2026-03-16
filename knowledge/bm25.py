"""
AgentForge V7 — BM25 关键词检索器

借鉴 RAGFlow 的混合检索设计：向量检索负责语义相似度，
BM25 负责精确关键词匹配（专业术语、缩写、数字等向量模型不擅长的场景）。

使用 jieba 分词，支持中文。
轻量级纯 Python 实现，无需外部搜索引擎。
"""

from __future__ import annotations

import math
import logging
from collections import Counter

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


class BM25Index:
    """
    BM25 倒排索引。

    用法:
        index = BM25Index()
        index.add_documents(["文档1内容", "文档2内容"], ["id1", "id2"])
        results = index.search("查询关键词", top_k=5)
    """

    def __init__(self, k1: float = 1.5, b: float = 0.75):
        """
        Args:
            k1: 词频饱和参数（1.2-2.0，越大越重视高频词）
            b: 文档长度归一化（0-1，0=不考虑长度，1=完全归一化）
        """
        self.k1 = k1
        self.b = b

        self._docs: list[list[str]] = []    # 分词后的文档
        self._doc_ids: list[str] = []        # 文档 ID
        self._doc_texts: list[str] = []      # 原始文本
        self._doc_lens: list[int] = []       # 文档长度（词数）
        self._avg_dl: float = 0.0            # 平均文档长度
        self._df: Counter = Counter()        # 文档频率 {term: doc_count}
        self._n: int = 0                     # 文档总数

    def add_documents(
        self,
        texts: list[str],
        doc_ids: list[str],
    ) -> None:
        """批量添加文档到索引。"""
        jieba = _get_jieba()

        for text, doc_id in zip(texts, doc_ids):
            tokens = self._tokenize(text)
            self._docs.append(tokens)
            self._doc_ids.append(doc_id)
            self._doc_texts.append(text)
            self._doc_lens.append(len(tokens))

            # 更新 DF（每个 term 在文档中只计一次）
            unique_terms = set(tokens)
            for term in unique_terms:
                self._df[term] += 1

        self._n = len(self._docs)
        self._avg_dl = sum(self._doc_lens) / self._n if self._n > 0 else 0

    def search(self, query: str, top_k: int = 5) -> list[tuple[str, str, float]]:
        """
        BM25 检索。

        Args:
            query: 查询文本
            top_k: 返回前 k 个结果

        Returns:
            [(doc_id, doc_text, bm25_score), ...] 按分数降序
        """
        if self._n == 0:
            return []

        query_tokens = self._tokenize(query)
        if not query_tokens:
            return []

        scores: list[float] = [0.0] * self._n

        for term in query_tokens:
            if term not in self._df:
                continue

            # IDF = log((N - df + 0.5) / (df + 0.5) + 1)
            df = self._df[term]
            idf = math.log((self._n - df + 0.5) / (df + 0.5) + 1.0)

            for i, doc_tokens in enumerate(self._docs):
                tf = doc_tokens.count(term)
                if tf == 0:
                    continue

                # BM25 TF 归一化
                dl = self._doc_lens[i]
                tf_norm = (tf * (self.k1 + 1)) / (
                    tf + self.k1 * (1 - self.b + self.b * dl / self._avg_dl)
                )

                scores[i] += idf * tf_norm

        # 排序取 top_k
        scored = [
            (self._doc_ids[i], self._doc_texts[i], scores[i])
            for i in range(self._n) if scores[i] > 0
        ]
        scored.sort(key=lambda x: x[2], reverse=True)
        return scored[:top_k]

    def clear(self) -> None:
        """清空索引。"""
        self._docs.clear()
        self._doc_ids.clear()
        self._doc_texts.clear()
        self._doc_lens.clear()
        self._df.clear()
        self._n = 0
        self._avg_dl = 0.0

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        """中文分词 + 英文小写化 + 过滤停用词和短词。"""
        jieba = _get_jieba()
        tokens = jieba.lcut(text.lower())
        # 过滤：去停用词、单字符、纯数字（保留带字母的如 "cpm"）
        return [
            t for t in tokens
            if len(t) > 1 and t.strip()
            and not _is_stopword(t)
        ]


# ── 轻量停用词表 ──────────────────────────────────────────

_STOPWORDS = frozenset([
    "的", "了", "在", "是", "我", "有", "和", "就", "不", "人", "都", "一", "一个",
    "上", "也", "很", "到", "说", "要", "去", "你", "会", "着", "没有", "看", "好",
    "自己", "这", "他", "她", "它", "们", "么", "那", "这个", "那个",
    "而", "但", "但是", "因为", "所以", "如果", "虽然", "或者", "以及", "还是",
    "什么", "怎么", "为什么", "哪里", "哪个", "哪些", "多少", "几个",
    "可以", "需要", "能够", "应该", "已经", "正在", "将要", "可能",
    "非常", "比较", "更加", "最", "特别", "真的", "确实",
    "吗", "呢", "吧", "啊", "呀", "嘛", "哦", "哈",
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "shall", "can", "need", "must",
    "to", "of", "in", "for", "on", "with", "at", "by", "from",
    "and", "or", "but", "not", "no", "if", "so", "as", "it", "that", "this",
])


def _is_stopword(token: str) -> bool:
    return token in _STOPWORDS
