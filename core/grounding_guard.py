"""
AgentForge V7.4 -- Grounding Guard（事实锚定守卫）

简化版：仅做 RAG 检索注入，不做意图分类。

设计原则:
    "该让 LLM 判断的，让 LLM 判断" —— 用户消息是事实性还是闲聊，
    由 LLM 根据 RAG 检索结果自行判断如何回应。

    GroundingGuard 的职责简化为:
      1. 尝试 RAG 检索
      2. 有结果 → 注入到 context 供 LLM 参考
      3. 无结果 → 注入 grounding_hint 提示 LLM "知识库无数据"
      4. 不做分类、不做拦截、不做 disclaimer 判断
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.workstation import PositionTemplate

logger = logging.getLogger(__name__)


@dataclass
class GroundingResult:
    """Grounding Guard 检查结果"""
    has_rag_results: bool = False      # RAG 是否检索到内容
    rag_results: str = ""              # RAG 检索到的内容
    rag_confidence: float = 0.0        # RAG 检索置信度


class GroundingGuard:
    """
    事实锚定守卫 — 纯 RAG 检索，不做意图分类。

    使用方式:
        guard = GroundingGuard(position, knowledge_base)
        result = await guard.check(message)
        if result.rag_results:
            mission.context["rag_results"] = result.rag_results
    """

    def __init__(
        self,
        position: "PositionTemplate",
        knowledge_base: Any = None,
        rag_confidence_threshold: float = 0.3,
    ):
        self.position = position
        self.knowledge_base = knowledge_base
        self.rag_confidence_threshold = rag_confidence_threshold

    async def check(
        self,
        message: str,
        org_id: str = "",
        **kwargs: Any,  # 兼容旧调用方 (intent_result 等)
    ) -> GroundingResult:
        """
        尝试 RAG 检索，返回结果。不做分类判断。

        Args:
            message: 用户消息
            org_id: 组织ID

        Returns:
            GroundingResult: 包含 RAG 检索结果
        """
        result = GroundingResult()

        if not self.knowledge_base or not message or not message.strip():
            return result

        try:
            rag_result = await self.knowledge_base.aquery(
                query=message,
                top_k=3,
            )
            if rag_result and rag_result.get("results"):
                items = rag_result["results"]
                # 计算综合置信度
                scores = [item.get("score", 0) for item in items if item.get("score")]
                if scores:
                    result.rag_confidence = sum(scores) / len(scores)
                # 拼接检索文本
                texts = [item.get("text", "") for item in items if item.get("text")]
                if texts and result.rag_confidence >= self.rag_confidence_threshold:
                    result.rag_results = "\n\n".join(texts[:3])
                    result.has_rag_results = True
        except Exception as e:
            logger.debug("Grounding Guard RAG 检索失败: %s", e)

        return result
