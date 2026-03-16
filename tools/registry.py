"""
AgentForge V3 — 工具注册表

管理所有可用工具的注册、查询和权限过滤。
"""

from __future__ import annotations

import logging
from typing import Callable

from core.models import ToolDefinition

logger = logging.getLogger(__name__)


class ToolRegistry:
    """
    工具注册表。

    用法:
        registry = ToolRegistry()
        registry.register(ToolDefinition(name="web_search", ...))
        tool = registry.exact_match("web_search")
        tools = registry.get_for_agent("analyst")
    """

    def __init__(self):
        self._tools: dict[str, ToolDefinition] = {}
        # name → async handler function 的映射
        self._handlers: dict[str, Callable] = {}

    # ── 注册 ────────────────────────────────────────────────

    def register(
        self,
        tool_def: ToolDefinition,
        handler: Callable | None = None,
    ) -> None:
        """
        注册工具。

        Args:
            tool_def: 工具定义
            handler: 可选的处理函数（async callable）
        """
        self._tools[tool_def.name] = tool_def
        if handler:
            self._handlers[tool_def.name] = handler
        logger.debug("工具注册: name=%s level=%s", tool_def.name, tool_def.level)

    def unregister(self, name: str) -> bool:
        """注销工具。"""
        removed = self._tools.pop(name, None)
        self._handlers.pop(name, None)
        return removed is not None

    # ── 查询 ────────────────────────────────────────────────

    def exact_match(self, name: str) -> ToolDefinition | None:
        """精确匹配工具名称。"""
        return self._tools.get(name)

    def semantic_search(self, description: str, top_k: int = 3) -> list[ToolDefinition]:
        """
        语义模糊匹配。

        基于关键词匹配 description 和 name（轻量实现，无需向量库）。
        """
        if not description:
            return []

        keywords = set(description.lower().split())
        scored: list[tuple[float, ToolDefinition]] = []

        for tool in self._tools.values():
            # 计算关键词重叠度
            tool_words = set(
                tool.name.lower().replace("_", " ").split()
                + tool.description.lower().split()
            )
            overlap = len(keywords & tool_words)
            if overlap > 0:
                score = overlap / max(len(keywords), 1)
                scored.append((score, tool))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [t for _, t in scored[:top_k]]

    def all(self) -> list[ToolDefinition]:
        """返回所有注册的工具。"""
        return list(self._tools.values())

    def get_for_agent(
        self, agent_id: str, exclude_mcp: bool = False,
    ) -> list[ToolDefinition]:
        """
        获取 Agent 可用的工具列表。

        过滤规则:
        - allowed_agents 为 None → 所有 Agent 可用
        - allowed_agents 包含 agent_id → 可用
        - exclude_mcp=True 时排除 level=="mcp" 的工具（由 ToolInjector 单独管理）
        """
        result = []
        for tool in self._tools.values():
            if exclude_mcp and tool.level == "mcp":
                continue
            if tool.allowed_agents is None or agent_id in tool.allowed_agents:
                result.append(tool)
        return result

    def get_by_level(self, level: str) -> list[ToolDefinition]:
        """按级别获取工具。"""
        return [t for t in self._tools.values() if t.level == level]

    def get_visible(self, category: str | None = None) -> list[ToolDefinition]:
        """获取前端可见的工具（visible=True），可选按分类过滤。"""
        result = []
        for tool in self._tools.values():
            if not tool.visible:
                continue
            if category and tool.category != category:
                continue
            result.append(tool)
        return result

    def get_categories(self) -> dict[str, int]:
        """获取所有工具分类及其计数（仅 visible=True）。"""
        cats: dict[str, int] = {}
        for tool in self._tools.values():
            if not tool.visible:
                continue
            cats[tool.category] = cats.get(tool.category, 0) + 1
        return cats

    def get_handler(self, name: str) -> Callable | None:
        """获取工具的处理函数。"""
        return self._handlers.get(name)

    def count(self) -> int:
        """工具总数。"""
        return len(self._tools)

    # ── 批量注册 ────────────────────────────────────────────

    def register_builtins(self) -> int:
        """
        注册所有内置工具。

        Returns:
            注册数量
        """
        from tools.builtin import get_builtin_tools
        tools = get_builtin_tools()
        for tool_def, handler in tools:
            self.register(tool_def, handler)
        logger.info("内置工具注册完成: %d 个", len(tools))
        return len(tools)

    # ── 转为 LLM tool 格式 ─────────────────────────────────

    @staticmethod
    def to_anthropic_tools(tools: list[ToolDefinition]) -> list[dict]:
        """将工具列表转为 Anthropic tool_use 格式。"""
        result = []
        for t in tools:
            result.append({
                "name": t.name,
                "description": t.description,
                "input_schema": t.parameters or {"type": "object", "properties": {}},
            })
        return result
