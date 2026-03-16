"""
内置工具: 知识库检索

V7 能力门控架构: RAG 从预检索改为按需工具调用。
LLM 自行决定何时需要查询知识库，而非每条消息都预检索。

该工具的 handler 需要绑定 KnowledgeBase 实例，
通过 create_handler() 工厂函数在 engine 初始化时创建。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.models import ToolDefinition

if TYPE_CHECKING:
    from knowledge.rag import KnowledgeBase

tool_def = ToolDefinition(
    name="search_knowledge",
    description=(
        "搜索岗位知识库，获取公司内部文档、制度规范、业务数据、历史记录等信息。"
        "当用户询问公司/团队/业务相关的具体问题时应使用此工具。"
        "支持多次调用以细化搜索。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "搜索关键词或问题，尽量具体明确",
            },
            "top_k": {
                "type": "integer",
                "description": "返回结果数量，默认5",
                "default": 5,
            },
        },
        "required": ["query"],
    },
    level="builtin",
    risk_level="low",
    category="general",
    visible=True,
    allowed_agents=None,
)


def create_handler(
    knowledge_base: "KnowledgeBase",
    allowed_sources: list[str] | None = None,
):
    """
    创建绑定了 KnowledgeBase 实例的 handler。

    Args:
        knowledge_base: RAG 知识库实例
        allowed_sources: 岗位知识作用域过滤的文件路径列表
    """
    async def handler(params: dict) -> str:
        query = params.get("query", "").strip()
        top_k = params.get("top_k", 5)

        if not query:
            return "错误: 请提供搜索关键词"

        try:
            results, citations = await knowledge_base.query_with_citations(
                query, top_k=top_k, allowed_sources=allowed_sources,
            )

            if not results:
                return "未找到相关知识。请尝试换个关键词搜索，或直接用通用知识回答。"

            # 格式化输出：每条结果带来源引用
            parts = []
            for i, (text, cite) in enumerate(zip(results, citations), 1):
                source = cite.get("source", "未知来源") if cite else "未知来源"
                parts.append(f"[{i}] {text}\n   -- 来源: {source}")

            return f"找到 {len(results)} 条相关结果:\n\n" + "\n\n".join(parts)

        except Exception as e:
            return f"知识库检索失败: {e}"

    return handler
