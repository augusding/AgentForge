"""
数据操作节点 — Set、Merge、Split、Filter。
"""

import json as _json
from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
)
from core.workflow.registry import NodeType
from core.workflow.nodes.condition_node import IfNode


class SetNode(NodeType):
    """设置/修改数据字段。"""
    description = NodeTypeDescription(
        name="set",
        display_name="Set",
        description="Set or modify data fields",
        icon="Pencil",
        group="transform",
        color="#67C23A",
        properties=[
            NodeProperty(
                name="mode",
                display_name="Mode",
                type=PropertyType.OPTIONS,
                default="manual",
                no_data_expression=True,
                options=[
                    PropertyOption("Manual", "manual", "Set fields manually"),
                    PropertyOption("JSON", "json", "Set from JSON"),
                ],
            ),
            NodeProperty(
                name="fields",
                display_name="Fields to Set",
                type=PropertyType.JSON,
                default='{\n  "key": "value"\n}',
                description="JSON object of fields to set or override",
                display_options=DisplayOptions(show={"mode": ["manual"]}),
            ),
            NodeProperty(
                name="jsonData",
                display_name="JSON Data",
                type=PropertyType.JSON,
                default="{}",
                type_options=TypeOptions(rows=8),
                description="Complete JSON to replace item data",
                display_options=DisplayOptions(show={"mode": ["json"]}),
            ),
            NodeProperty(
                name="keepExisting",
                display_name="Keep Existing Fields",
                type=PropertyType.BOOLEAN,
                default=True,
                description="Keep fields from input that are not overwritten",
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        mode = params.get("mode", "manual")
        keep = params.get("keepExisting", True)

        result_items = []
        for item in inputs:
            if mode == "manual":
                fields_raw = params.get("fields", "{}")
                fields = _json.loads(fields_raw) if isinstance(fields_raw, str) else fields_raw
                if keep:
                    new_item = {**item, **fields}
                else:
                    new_item = dict(fields)
            else:
                json_raw = params.get("jsonData", "{}")
                json_data = _json.loads(json_raw) if isinstance(json_raw, str) else json_raw
                if keep:
                    new_item = {**item, **json_data}
                else:
                    new_item = dict(json_data)

            # 移除内部字段
            new_item.pop("_outputIndex", None)
            result_items.append(new_item)

        return NodeOutput(items=result_items)


class FilterNode(NodeType):
    """过滤数据项 — 支持可视化多条件 AND/OR 过滤。"""

    # 复用 IfNode 的条件评估逻辑
    _if_node = IfNode()

    description = NodeTypeDescription(
        name="filter",
        display_name="Filter",
        description="Filter items based on conditions",
        icon="Filter",
        group="transform",
        color="#E6A23C",
        properties=[
            NodeProperty(
                name="mode",
                display_name="Mode",
                type=PropertyType.OPTIONS,
                default="rules",
                no_data_expression=True,
                options=[
                    PropertyOption("条件规则", "rules", "可视化多条件过滤"),
                    PropertyOption("字段比较", "fieldCompare", "单字段值比较"),
                ],
            ),

            # ── Rules 模式 ────────────────────────────
            NodeProperty(
                name="conditions",
                display_name="过滤条件",
                type=PropertyType.FILTER,
                default=_json.dumps({
                    "combineMode": "AND",
                    "rules": [
                        {"field": "", "operator": "equals", "value": ""},
                    ],
                }),
                description="满足条件的数据将被保留",
                display_options=DisplayOptions(show={"mode": ["rules"]}),
            ),

            # ── Field Compare 模式（向后兼容）─────────
            NodeProperty(
                name="field",
                display_name="Field",
                type=PropertyType.STRING,
                default="",
                placeholder="status",
                display_options=DisplayOptions(show={"mode": ["fieldCompare"]}),
            ),
            NodeProperty(
                name="operator",
                display_name="Operator",
                type=PropertyType.OPTIONS,
                default="equals",
                options=[
                    PropertyOption("等于", "equals"),
                    PropertyOption("不等于", "notEquals"),
                    PropertyOption("包含", "contains"),
                    PropertyOption("大于", "gt"),
                    PropertyOption("小于", "lt"),
                    PropertyOption("为空", "isEmpty"),
                    PropertyOption("不为空", "isNotEmpty"),
                ],
                display_options=DisplayOptions(show={"mode": ["fieldCompare"]}),
            ),
            NodeProperty(
                name="value",
                display_name="Value",
                type=PropertyType.STRING,
                default="",
                display_options=DisplayOptions(show={"mode": ["fieldCompare"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        mode = params.get("mode", "rules")

        result = []
        for item in inputs:
            if mode == "rules":
                match = self._if_node._eval_rules(params.get("conditions", "{}"), item, True)
            else:
                match = self._if_node._field_compare(
                    item,
                    params.get("field", ""),
                    params.get("operator", "equals"),
                    params.get("value", ""),
                    True,
                )
            if match:
                result.append(item)

        return NodeOutput(items=result)


class MergeNode(NodeType):
    """合并多个输入流。"""
    description = NodeTypeDescription(
        name="merge",
        display_name="Merge",
        description="Merge multiple inputs into one stream",
        icon="Merge",
        group="flow",
        color="#409EFF",
        properties=[
            NodeProperty(
                name="mode",
                display_name="Mode",
                type=PropertyType.OPTIONS,
                default="append",
                no_data_expression=True,
                options=[
                    PropertyOption("Append", "append", "Append all items together"),
                    PropertyOption("Keep First", "keepFirst", "Keep only items from first input"),
                ],
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        mode = node.parameters.get("mode", "append")
        if mode == "append":
            return NodeOutput(items=list(inputs))
        else:
            return NodeOutput(items=[inputs[0]] if inputs else [])
