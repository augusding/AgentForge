"""
节点注册表 — 管理所有可用节点类型。

用法:
    registry = NodeRegistry()
    registry.register(HttpRequestNode)  # 传入节点类
    catalog = registry.get_catalog()    # 返回所有节点类型元数据 (给前端)
    executor = registry.get_executor("httpRequest")  # 获取执行函数
"""

from __future__ import annotations

import logging
from typing import Any

from core.workflow.types import NodeTypeDescription, NodeExecuteFn

logger = logging.getLogger(__name__)


class NodeType:
    """
    节点类型基类 — 每个内置节点继承此类。

    子类需实现:
    - description: NodeTypeDescription (静态元数据)
    - execute: 异步执行函数
    """
    description: NodeTypeDescription

    async def execute(self, node, inputs, context):
        """执行节点逻辑，返回 NodeOutput。"""
        raise NotImplementedError


class NodeRegistry:
    """节点类型注册表。"""

    def __init__(self):
        self._types: dict[str, NodeType] = {}

    def register(self, node_cls: type[NodeType]) -> None:
        """注册节点类型。"""
        instance = node_cls()
        name = instance.description.name
        self._types[name] = instance
        logger.debug("Registered node type: %s", name)

    def register_instance(self, node_type: NodeType) -> None:
        """注册已实例化的节点类型。"""
        name = node_type.description.name
        self._types[name] = node_type

    def get(self, type_name: str) -> NodeType | None:
        """获取节点类型实例。"""
        return self._types.get(type_name)

    def get_catalog(self) -> list[dict[str, Any]]:
        """返回所有节点类型元数据（给前端节点面板用）。"""
        return [nt.description.to_dict() for nt in self._types.values()]

    @property
    def type_names(self) -> list[str]:
        return list(self._types.keys())

    def __len__(self) -> int:
        return len(self._types)
