"""
AgentForge V7 — 中文 Embedding 适配器

借鉴 RAGFlow 的可插拔 Embedding 设计，为 ChromaDB 提供中文向量化能力。
默认使用 BAAI/bge-base-zh-v1.5（768维，中文 SOTA 级别）。
支持降级到 ChromaDB 默认 Embedding（all-MiniLM-L6-v2）。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# 模型优先级列表：从高到低尝试加载
_MODEL_CANDIDATES = [
    "BAAI/bge-base-zh-v1.5",       # 768维，中文 SOTA，~400MB
    "shibing624/text2vec-base-chinese",  # 768维，中文经典，~400MB
    "BAAI/bge-small-zh-v1.5",      # 512维，轻量中文，~90MB
]

_cached_embedding_fn: Any = None
_cached_model_name: str = ""


def get_chinese_embedding_function() -> tuple[Any, str]:
    """
    获取中文 Embedding 函数（ChromaDB 兼容）。

    Returns:
        (embedding_function, model_name)
        如果中文模型不可用，返回 (None, "default") 表示使用 ChromaDB 默认。
    """
    global _cached_embedding_fn, _cached_model_name
    if _cached_embedding_fn is not None:
        return _cached_embedding_fn, _cached_model_name

    try:
        from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
    except ImportError:
        logger.warning("chromadb SentenceTransformerEmbeddingFunction 不可用")
        return None, "default"

    for model_name in _MODEL_CANDIDATES:
        try:
            ef = SentenceTransformerEmbeddingFunction(
                model_name=model_name,
                device="cpu",
                normalize_embeddings=True,
            )
            # 验证模型可用（触发下载/加载）
            test_result = ef(["测试文本"])
            if test_result and len(test_result) > 0 and len(test_result[0]) > 0:
                _cached_embedding_fn = ef
                _cached_model_name = model_name
                logger.info("中文 Embedding 模型加载成功: %s (dim=%d)",
                            model_name, len(test_result[0]))
                return ef, model_name
        except Exception as e:
            logger.debug("Embedding 模型 %s 加载失败: %s", model_name, e)
            continue

    logger.warning("所有中文 Embedding 模型均不可用，降级到 ChromaDB 默认")
    return None, "default"


def get_embedding_dimension() -> int:
    """获取当前 Embedding 模型的维度。"""
    ef, name = get_chinese_embedding_function()
    if ef is None:
        return 384  # ChromaDB 默认 all-MiniLM-L6-v2
    try:
        result = ef(["维度测试"])
        return len(result[0])
    except Exception:
        return 768  # bge-base-zh 默认
