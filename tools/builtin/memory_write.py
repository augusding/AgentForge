"""
AgentForge V3.2 — 内置工具: 主动写入记忆

Agent 主动写入记忆的工具。与 MemoryManager 被动提取的区别：
- 被动提取：系统从 Agent 输出中自动识别重要信息
- 主动写入：Agent 在推理过程中自己决定什么值得记住

主动写入的记忆会带有 source="agent_initiative" 标记，
在后续检索中优先级高于被动提取的记忆。
"""

from __future__ import annotations

import logging

from core.models import ToolDefinition

logger = logging.getLogger(__name__)

tool_def = ToolDefinition(
    name="memory_write",
    description=(
        "主动记录一条重要信息到记忆系统。"
        "当你在工作中发现了值得长期记住的洞察、规律、教训或决策依据时，使用此工具记录。"
        "不要记录琐碎信息，只记录对未来工作有参考价值的内容。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "content": {
                "type": "string",
                "description": "要记录的内容。简洁明确，一条记忆一个主题。10-500字。",
            },
            "category": {
                "type": "string",
                "description": "记忆分类",
                "enum": [
                    "insight",      # 业务洞察
                    "lesson",       # 经验教训
                    "decision",     # 重要决策及理由
                    "preference",   # 用户偏好
                    "pattern",      # 发现的规律
                    "warning",      # 警告/避坑
                ],
            },
            "importance": {
                "type": "string",
                "description": "重要程度",
                "enum": ["low", "medium", "high", "critical"],
            },
            "related_to": {
                "type": "string",
                "description": "关联的实体（产品名、客户名、项目名等），可选",
            },
        },
        "required": ["content", "category"],
    },
    level="builtin",
    risk_level="low",
    category="developer",
    visible=False,
)


async def handler(params: dict) -> str:
    """
    Agent 主动写入记忆。

    流程:
    1. 验证 content 非空且长度合理（10-500字）
    2. 查重：语义检索是否已有高度相似的记忆（距离<0.3则跳过）
    3. 写入 MemoryStore（带 source="agent_initiative" 标记）
    4. 同时写入向量索引（ChromaDB）
    5. 返回写入结果
    """
    content = params.get("content", "").strip()
    category = params.get("category", "insight")
    importance = params.get("importance", "medium")
    related_to = params.get("related_to")

    # 运行时注入的 agent 上下文
    agent_id = params.get("_agent_id", "unknown")
    mission_id = params.get("_mission_id", "")

    # 1. 内容验证
    if not content:
        return "记忆写入失败: 内容不能为空"
    if len(content) < 10:
        return "记忆写入失败: 内容过短（至少10字），请提供更具体的描述"
    if len(content) > 500:
        content = content[:500]
        logger.info("memory_write: 内容超500字已截断")

    # 2. 语义查重
    try:
        from memory.retriever import MemoryRetriever
        retriever = MemoryRetriever("data/chroma")
        existing = retriever.search(
            query=content,
            agent_id=agent_id,
            top_k=1,
        )
        if existing and existing[0].get("distance", 999) < 0.3:
            existing_content = existing[0].get("content", "")[:100]
            return (
                f"记忆写入跳过: 已存在相似记忆。"
                f"\n已有记忆: {existing_content}..."
            )
    except Exception as e:
        logger.warning("memory_write 查重失败（继续写入）: %s", e)

    # 3. 计算重要度分值
    importance_score = {
        "low": 0.4, "medium": 0.6, "high": 0.8, "critical": 0.95
    }.get(importance, 0.6)

    # 4. 写入 MemoryStore
    try:
        from memory.store import MemoryStore
        store = MemoryStore("data/memories.db")
        entry = await store.store(
            agent_id=agent_id,
            content=content,
            type="short_term",
            importance=importance_score,
            mission_id=mission_id,
            category=category,
            source="agent_initiative",
            importance_label=importance,
            scope="private",
            related_to=related_to,
        )

        # 5. 同时写入向量索引
        try:
            from memory.retriever import MemoryRetriever
            retriever = MemoryRetriever("data/chroma")
            retriever.store_embedding(entry)
        except Exception as e:
            logger.warning("memory_write 向量索引写入失败: %s", e)

        logger.info(
            "memory_write: agent=%s category=%s importance=%s id=%s",
            agent_id, category, importance, entry.id,
        )
        return (
            f"记忆已记录 (id: {entry.id})\n"
            f"分类: {category} | 重要度: {importance}\n"
            f"内容: {content[:80]}..."
        )

    except Exception as e:
        logger.error("memory_write 写入失败: %s", e)
        return f"记忆写入失败: {e}"
