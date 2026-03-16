"""
工作流引擎核心类型 — 参照 n8n 节点参数模式设计。

核心概念:
- NodeType: 节点类型定义（静态元数据 + 参数 schema + 执行逻辑）
- NodeProperty: 节点参数定义（displayOptions 条件显隐、typeOptions 渲染提示）
- Workflow: 工作流 JSON 格式（nodes + connections）
- ExecutionState: 执行状态追踪
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Awaitable


# ── 参数类型 ──────────────────────────────────────────────

class PropertyType(str, Enum):
    """节点参数类型 — 对应 n8n NodePropertyTypes 子集。"""
    STRING = "string"
    NUMBER = "number"
    BOOLEAN = "boolean"
    OPTIONS = "options"           # 单选下拉
    MULTI_OPTIONS = "multiOptions"  # 多选
    JSON = "json"                # JSON 编辑器
    COLLECTION = "collection"    # 可展开参数组
    FIXED_COLLECTION = "fixedCollection"  # 重复键值对组
    COLOR = "color"
    DATE_TIME = "dateTime"
    NOTICE = "notice"            # 信息提示（不是输入）
    CODE = "code"                # 代码编辑器
    FILTER = "filter"            # 条件构建器（多条件 AND/OR）


# ── 参数选项 ──────────────────────────────────────────────

@dataclass
class PropertyOption:
    """下拉选项。"""
    name: str
    value: Any
    description: str = ""


@dataclass
class DisplayOptions:
    """
    条件显隐 — 参照 n8n displayOptions 模式。

    show: { paramName: [value1, value2] } — 当 paramName 值在列表中时显示
    hide: { paramName: [value1] } — 当 paramName 值在列表中时隐藏
    """
    show: dict[str, list[Any]] = field(default_factory=dict)
    hide: dict[str, list[Any]] = field(default_factory=dict)

    def should_display(self, current_values: dict[str, Any]) -> bool:
        """根据当前参数值判断是否应显示此参数。"""
        # show 条件：所有条件都需满足
        for param_name, allowed_values in self.show.items():
            current = current_values.get(param_name)
            if current not in allowed_values:
                return False
        # hide 条件：任一满足则隐藏
        for param_name, hidden_values in self.hide.items():
            current = current_values.get(param_name)
            if current in hidden_values:
                return False
        return True


@dataclass
class TypeOptions:
    """
    类型特定选项 — 对应 n8n typeOptions。

    不同 PropertyType 使用不同字段:
    - STRING: rows, editor, password
    - NUMBER: minValue, maxValue, numberPrecision
    - FIXED_COLLECTION: multipleValues, sortable
    - CODE: language
    """
    rows: int = 0                    # 多行文本行数
    editor: str = ""                 # 编辑器类型 (code, json)
    language: str = ""               # 代码语言 (python, javascript)
    password: bool = False           # 密码掩码
    min_value: float | None = None
    max_value: float | None = None
    number_precision: int = 0
    multiple_values: bool = False    # fixedCollection 允许多条
    sortable: bool = False


@dataclass
class NodeProperty:
    """
    节点参数定义 — 对应 n8n INodeProperties。

    每个参数有:
    - 基础: name, display_name, type, default
    - 条件显隐: display_options
    - 渲染提示: type_options
    - 选项列表: options (用于 OPTIONS/MULTI_OPTIONS)
    - 子参数: properties (用于 COLLECTION/FIXED_COLLECTION)
    """
    name: str
    display_name: str
    type: PropertyType
    default: Any = ""
    description: str = ""
    hint: str = ""
    placeholder: str = ""
    required: bool = False
    no_data_expression: bool = False  # 禁用 {{ }} 表达式
    display_options: DisplayOptions | None = None
    type_options: TypeOptions | None = None
    options: list[PropertyOption] = field(default_factory=list)
    properties: list[NodeProperty] = field(default_factory=list)  # 子参数

    def to_dict(self) -> dict:
        """序列化为前端可用的 JSON。"""
        d: dict[str, Any] = {
            "name": self.name,
            "displayName": self.display_name,
            "type": self.type.value,
            "default": self.default,
        }
        if self.description:
            d["description"] = self.description
        if self.hint:
            d["hint"] = self.hint
        if self.placeholder:
            d["placeholder"] = self.placeholder
        if self.required:
            d["required"] = True
        if self.no_data_expression:
            d["noDataExpression"] = True
        if self.display_options:
            d["displayOptions"] = {}
            if self.display_options.show:
                d["displayOptions"]["show"] = self.display_options.show
            if self.display_options.hide:
                d["displayOptions"]["hide"] = self.display_options.hide
        if self.type_options:
            to = {}
            opts = self.type_options
            if opts.rows:
                to["rows"] = opts.rows
            if opts.editor:
                to["editor"] = opts.editor
            if opts.language:
                to["language"] = opts.language
            if opts.password:
                to["password"] = True
            if opts.min_value is not None:
                to["minValue"] = opts.min_value
            if opts.max_value is not None:
                to["maxValue"] = opts.max_value
            if opts.number_precision:
                to["numberPrecision"] = opts.number_precision
            if opts.multiple_values:
                to["multipleValues"] = True
            if opts.sortable:
                to["sortable"] = True
            if to:
                d["typeOptions"] = to
        if self.options:
            d["options"] = [
                {"name": o.name, "value": o.value, "description": o.description}
                for o in self.options
            ]
        if self.properties:
            d["properties"] = [p.to_dict() for p in self.properties]
        return d


# ── 连接类型 ──────────────────────────────────────────────

class ConnectionType(str, Enum):
    MAIN = "main"


# ── 节点类型定义 ──────────────────────────────────────────

@dataclass
class NodeTypeDescription:
    """
    节点类型元数据 — 对应 n8n INodeTypeDescription。

    定义节点的 UI 展示信息和参数 schema。
    """
    name: str                          # 内部标识 (如 "httpRequest")
    display_name: str                  # UI 显示名 (如 "HTTP Request")
    description: str = ""
    icon: str = ""                     # lucide icon name
    group: str = "transform"           # input / output / transform / flow
    subtitle: str = ""                 # 动态副标题 ({{ }} 表达式)
    color: str = ""                    # 节点颜色 (hex)
    inputs: list[ConnectionType] = field(default_factory=lambda: [ConnectionType.MAIN])
    outputs: list[ConnectionType] = field(default_factory=lambda: [ConnectionType.MAIN])
    output_names: list[str] = field(default_factory=list)  # 多输出命名
    properties: list[NodeProperty] = field(default_factory=list)
    version: int = 1

    def to_dict(self) -> dict:
        """序列化为前端可用的 JSON catalog 条目。"""
        return {
            "name": self.name,
            "displayName": self.display_name,
            "description": self.description,
            "icon": self.icon,
            "group": self.group,
            "subtitle": self.subtitle,
            "color": self.color,
            "inputs": [i.value for i in self.inputs],
            "outputs": [o.value for o in self.outputs],
            "outputNames": self.output_names,
            "properties": [p.to_dict() for p in self.properties],
            "version": self.version,
        }


# ── 工作流 JSON 格式 ──────────────────────────────────────

@dataclass
class WorkflowNode:
    """
    工作流中的节点实例。

    对应 n8n workflow JSON 中的 nodes 数组元素。
    """
    id: str
    name: str                       # 用户自定义名称
    type: str                       # 节点类型名 (对应 NodeTypeDescription.name)
    parameters: dict[str, Any] = field(default_factory=dict)
    position: tuple[float, float] = (0, 0)  # 画布坐标 [x, y]
    disabled: bool = False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "parameters": self.parameters,
            "position": list(self.position),
            "disabled": self.disabled,
        }

    @classmethod
    def from_dict(cls, d: dict) -> WorkflowNode:
        pos = d.get("position", [0, 0])
        if isinstance(pos, dict):
            pos = (pos.get("x", 0), pos.get("y", 0))
        elif isinstance(pos, (list, tuple)):
            pos = tuple(pos)
        else:
            pos = (0, 0)
        return cls(
            id=d.get("id", str(uuid.uuid4())),
            name=d.get("name", ""),
            type=d.get("type", ""),
            parameters=d.get("parameters", {}),
            position=pos,
            disabled=d.get("disabled", False),
        )


@dataclass
class Connection:
    """单条连接：从一个节点的某个输出到另一个节点的某个输入。"""
    source_node: str       # 源节点 ID
    source_output: int     # 源输出索引 (通常 0)
    target_node: str       # 目标节点 ID
    target_input: int      # 目标输入索引 (通常 0)

    def to_dict(self) -> dict:
        return {
            "source": self.source_node,
            "sourceOutput": self.source_output,
            "target": self.target_node,
            "targetInput": self.target_input,
        }

    @classmethod
    def from_dict(cls, d: dict) -> Connection:
        return cls(
            source_node=d.get("source") or d.get("source_node", ""),
            source_output=d.get("sourceOutput") if d.get("sourceOutput") is not None else d.get("source_output", 0),
            target_node=d.get("target") or d.get("target_node", ""),
            target_input=d.get("targetInput") if d.get("targetInput") is not None else d.get("target_input", 0),
        )


@dataclass
class Workflow:
    """
    完整工作流定义 — 包含节点实例和连接。

    JSON 格式:
    {
        "id": "uuid",
        "name": "My Workflow",
        "nodes": [...],
        "connections": [...],
        "active": false
    }
    """
    id: str = ""
    name: str = ""
    description: str = ""
    nodes: list[WorkflowNode] = field(default_factory=list)
    connections: list[Connection] = field(default_factory=list)
    active: bool = False
    created_at: str = ""
    updated_at: str = ""

    def __post_init__(self):
        if not self.id:
            self.id = str(uuid.uuid4())

    def get_node(self, node_id: str) -> WorkflowNode | None:
        for n in self.nodes:
            if n.id == node_id:
                return n
        return None

    def get_start_nodes(self) -> list[WorkflowNode]:
        """找出没有入边的起始节点。"""
        targets = {c.target_node for c in self.connections}
        return [n for n in self.nodes if n.id not in targets and not n.disabled]

    def get_downstream(self, node_id: str) -> list[tuple[WorkflowNode, int]]:
        """获取某节点的下游节点及对应的输出索引。"""
        result = []
        for c in self.connections:
            if c.source_node == node_id:
                node = self.get_node(c.target_node)
                if node and not node.disabled:
                    result.append((node, c.source_output))
        return result

    def get_upstream(self, node_id: str) -> list[WorkflowNode]:
        """获取某节点的上游节点。"""
        result = []
        for c in self.connections:
            if c.target_node == node_id:
                node = self.get_node(c.source_node)
                if node:
                    result.append(node)
        return result

    def get_upstream_connections(self, node_id: str) -> list[Connection]:
        """获取指向某节点的所有连接（含 source_output 信息）。"""
        return [c for c in self.connections if c.target_node == node_id]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "nodes": [n.to_dict() for n in self.nodes],
            "connections": [c.to_dict() for c in self.connections],
            "active": self.active,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> Workflow:
        return cls(
            id=d.get("id", ""),
            name=d.get("name", ""),
            description=d.get("description", ""),
            nodes=[WorkflowNode.from_dict(n) for n in d.get("nodes", [])],
            connections=[Connection.from_dict(c) for c in d.get("connections", [])],
            active=d.get("active", False),
            created_at=d.get("createdAt", ""),
            updated_at=d.get("updatedAt", ""),
        )


# ── 执行状态 ──────────────────────────────────────────────

class NodeStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    WAITING = "waiting"


@dataclass
class NodeOutput:
    """节点执行输出 — 一组数据项。"""
    items: list[dict[str, Any]] = field(default_factory=list)
    # 多输出支持: output_index -> items
    # 默认所有 items 走 output 0


# 单节点 input/output 数据最多保留条数（防止大数据集撑爆内存/DB）
_MAX_NODE_DATA_ITEMS = 50


@dataclass
class NodeExecutionState:
    """单个节点的执行状态。"""
    node_id: str
    status: NodeStatus = NodeStatus.PENDING
    output: NodeOutput | None = None
    input_data: list[dict[str, Any]] | None = None   # 执行前捕获的输入数据
    error: str = ""
    start_time: float = 0.0
    end_time: float = 0.0

    def to_dict(self) -> dict:
        d: dict[str, Any] = {
            "nodeId": self.node_id,
            "status": self.status.value,
        }
        if self.output and self.output.items:
            items = self.output.items
            d["outputItems"] = len(items)
            # 实际数据（上限 _MAX_NODE_DATA_ITEMS 条），供调试面板展示
            d["outputData"] = items[:_MAX_NODE_DATA_ITEMS]
        if self.input_data is not None:
            d["inputData"] = self.input_data[:_MAX_NODE_DATA_ITEMS]
        if self.error:
            d["error"] = self.error
        if self.end_time and self.start_time:
            d["duration"] = round(self.end_time - self.start_time, 3)
        return d


@dataclass
class WorkflowExecutionState:
    """整个工作流的执行状态。"""
    execution_id: str
    workflow_id: str
    status: str = "running"  # running | completed | failed | waiting
    node_states: dict[str, NodeExecutionState] = field(default_factory=dict)
    start_time: float = 0.0
    end_time: float = 0.0

    def to_dict(self) -> dict:
        return {
            "executionId": self.execution_id,
            "workflowId": self.workflow_id,
            "status": self.status,
            "nodes": {k: v.to_dict() for k, v in self.node_states.items()},
            "startTime": self.start_time,
            "endTime": self.end_time,
        }


# ── 节点执行接口 ──────────────────────────────────────────

# 节点执行函数签名:
# async def execute(node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput
NodeExecuteFn = Callable[
    ["WorkflowNode", list[dict[str, Any]], "ExecutionContext"],
    Awaitable[NodeOutput],
]


@dataclass
class ExecutionContext:
    """节点执行上下文 — 提供引擎能力给节点使用。"""
    workflow: Workflow
    execution_id: str
    # 引擎注入的能力
    http_request: Any = None        # aiohttp session
    ai_generate: Any = None         # LLM 调用函数
    get_credentials: Any = None     # 凭据获取函数
    variables: dict[str, Any] = field(default_factory=dict)  # 工作流变量
