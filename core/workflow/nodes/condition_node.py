"""
条件节点 — If 分支逻辑。

支持三种模式:
  1. rules (默认) — 可视化多条件构建器，支持 AND/OR 组合
  2. expression    — 手写表达式 {{ ... }}
  3. fieldCompare  — 单字段比较（向后兼容）

If 节点有两个输出: true (output 0) 和 false (output 1)。
引擎根据输出索引选择下游路径。
"""

from __future__ import annotations

import json as _json
import re
from typing import Any

from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
    ConnectionType,
)
from core.workflow.registry import NodeType


# ── 操作符定义 ────────────────────────────────────────────

OPERATORS = [
    PropertyOption("等于", "equals"),
    PropertyOption("不等于", "notEquals"),
    PropertyOption("大于", "gt"),
    PropertyOption("大于等于", "gte"),
    PropertyOption("小于", "lt"),
    PropertyOption("小于等于", "lte"),
    PropertyOption("包含", "contains"),
    PropertyOption("不包含", "notContains"),
    PropertyOption("开头是", "startsWith"),
    PropertyOption("结尾是", "endsWith"),
    PropertyOption("为空", "isEmpty"),
    PropertyOption("不为空", "isNotEmpty"),
    PropertyOption("存在", "exists"),
    PropertyOption("不存在", "notExists"),
    PropertyOption("正则匹配", "regex"),
]


class IfNode(NodeType):
    description = NodeTypeDescription(
        name="if",
        display_name="If",
        description="Route items based on conditions",
        icon="GitBranch",
        group="flow",
        color="#F59E0B",
        outputs=[ConnectionType.MAIN, ConnectionType.MAIN],
        output_names=["true", "false"],
        properties=[
            NodeProperty(
                name="mode",
                display_name="Mode",
                type=PropertyType.OPTIONS,
                default="rules",
                no_data_expression=True,
                options=[
                    PropertyOption("条件规则", "rules", "可视化多条件构建，支持 AND/OR"),
                    PropertyOption("表达式", "expression", "手写条件表达式"),
                    PropertyOption("字段比较", "fieldCompare", "单字段值比较"),
                ],
            ),

            # ── Rules 模式 ────────────────────────────
            NodeProperty(
                name="conditions",
                display_name="条件",
                type=PropertyType.FILTER,
                default=_json.dumps({
                    "combineMode": "AND",
                    "rules": [
                        {"field": "", "operator": "equals", "value": ""},
                    ],
                }),
                description="添加多个条件，使用 AND/OR 组合判断",
                display_options=DisplayOptions(show={"mode": ["rules"]}),
            ),

            # ── Expression 模式 ───────────────────────
            NodeProperty(
                name="expression",
                display_name="Condition",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder='{{ $input.item.status == "active" }}',
                description="Expression that evaluates to true/false",
                display_options=DisplayOptions(show={"mode": ["expression"]}),
            ),

            # ── Field Compare 模式（向后兼容）─────────
            NodeProperty(
                name="field",
                display_name="Field",
                type=PropertyType.STRING,
                default="",
                placeholder="status",
                description="Field name to compare",
                display_options=DisplayOptions(show={"mode": ["fieldCompare"]}),
            ),
            NodeProperty(
                name="operator",
                display_name="Operator",
                type=PropertyType.OPTIONS,
                default="equals",
                options=OPERATORS,
                display_options=DisplayOptions(show={"mode": ["fieldCompare"]}),
            ),
            NodeProperty(
                name="compareValue",
                display_name="Value",
                type=PropertyType.STRING,
                default="",
                description="Value to compare against",
                display_options=DisplayOptions(show={"mode": ["fieldCompare"]}),
            ),

            # ── 通用选项 ─────────────────────────────
            NodeProperty(
                name="convertTypes",
                display_name="自动类型转换",
                type=PropertyType.BOOLEAN,
                default=True,
                description="比较时自动转换数据类型（如字符串 '3' 与数字 3 视为相等）",
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        mode = params.get("mode", "rules")
        convert_types = bool(params.get("convertTypes", True))

        true_items: list[dict] = []
        false_items: list[dict] = []

        for item in inputs:
            if mode == "rules":
                result = self._eval_rules(params.get("conditions", "{}"), item, convert_types)
            elif mode == "expression":
                result = self._eval_condition(params.get("expression", ""), item)
            else:
                result = self._field_compare(
                    item,
                    params.get("field", ""),
                    params.get("operator", "equals"),
                    params.get("compareValue", ""),
                    convert_types,
                )

            if result:
                true_items.append(item)
            else:
                false_items.append(item)

        output_items = []
        for item in true_items:
            output_items.append({**item, "_outputIndex": 0})
        for item in false_items:
            output_items.append({**item, "_outputIndex": 1})

        return NodeOutput(items=output_items)

    # ── Rules 模式求值 ────────────────────────────────

    def _eval_rules(self, conditions_raw: str | dict, item: dict, convert_types: bool) -> bool:
        """评估多条件规则组合。"""
        if isinstance(conditions_raw, str):
            try:
                conditions = _json.loads(conditions_raw)
            except _json.JSONDecodeError:
                return False
        else:
            conditions = conditions_raw

        combine_mode = conditions.get("combineMode", "AND")
        rules = conditions.get("rules", [])

        if not rules:
            return True

        results = []
        for rule in rules:
            field = rule.get("field", "")
            operator = rule.get("operator", "equals")
            value = rule.get("value", "")
            results.append(self._field_compare(item, field, operator, value, convert_types))

        if combine_mode == "OR":
            return any(results)
        return all(results)  # AND (default)

    # ── 表达式求值 ────────────────────────────────────

    def _eval_condition(self, expression: str, item: dict) -> bool:
        if not expression:
            return False
        try:
            namespace = {"item": item, **item}
            return bool(eval(expression, {"__builtins__": {}}, namespace))
        except Exception:
            return False

    # ── 字段比较 ──────────────────────────────────────

    def _field_compare(self, item: dict, field: str, operator: str, value: str, convert_types: bool = True) -> bool:
        field_value = item.get(field)

        # 存在性检查
        if operator == "exists":
            return field in item
        if operator == "notExists":
            return field not in item
        if operator == "isEmpty":
            return field_value is None or field_value == "" or field_value == []
        if operator == "isNotEmpty":
            return field_value is not None and field_value != "" and field_value != []

        # 字符串操作
        if operator == "contains":
            return str(value) in str(field_value) if field_value is not None else False
        if operator == "notContains":
            return str(value) not in str(field_value) if field_value is not None else True
        if operator == "startsWith":
            return str(field_value).startswith(str(value)) if field_value is not None else False
        if operator == "endsWith":
            return str(field_value).endswith(str(value)) if field_value is not None else False
        if operator == "regex":
            try:
                return bool(re.search(str(value), str(field_value))) if field_value is not None else False
            except re.error:
                return False

        # 相等/大小比较
        if convert_types:
            fv, cv = self._coerce(field_value, value)
        else:
            fv, cv = field_value, value

        if operator == "equals":
            return fv == cv
        if operator == "notEquals":
            return fv != cv

        # 数值比较
        try:
            fn, cn = float(fv), float(cv)  # type: ignore
        except (ValueError, TypeError):
            return False

        if operator == "gt":
            return fn > cn
        if operator == "gte":
            return fn >= cn
        if operator == "lt":
            return fn < cn
        if operator == "lte":
            return fn <= cn

        return False

    @staticmethod
    def _coerce(a: Any, b: Any) -> tuple[Any, Any]:
        """尝试将两个值转为相同类型以便比较。"""
        if a is None:
            return a, b

        # 都尝试转数字
        try:
            return float(a), float(b)
        except (ValueError, TypeError):
            pass

        # 布尔值
        if isinstance(a, bool) or str(b).lower() in ("true", "false"):
            def to_bool(v: Any) -> bool:
                if isinstance(v, bool):
                    return v
                return str(v).lower() in ("true", "1", "yes")
            return to_bool(a), to_bool(b)

        # 字符串
        return str(a), str(b)


# ── Switch（多路分支）──────────────────────────────────────


class SwitchNode(NodeType):
    """
    多路分支节点 — 按条件将数据路由到 N 个输出 + 1 个 fallback。

    两种模式:
      1. rules   — 每个输出定义一组条件规则（复用 IfNode 的条件引擎）
      2. value   — 按某字段值精确匹配路由（如 status → output0/1/2/3）

    输出数量 = 用户定义的路由数 + 1 (fallback)。
    """

    description = NodeTypeDescription(
        name="switch",
        display_name="Switch",
        description="Route items to different outputs based on rules or field values",
        icon="Route",
        group="flow",
        color="#7C3AED",
        # 默认 4 个输出（3 路由 + 1 fallback），前端可动态调整
        outputs=[ConnectionType.MAIN] * 4,
        output_names=["Output 0", "Output 1", "Output 2", "Fallback"],
        properties=[
            NodeProperty(
                name="mode",
                display_name="Mode",
                type=PropertyType.OPTIONS,
                default="rules",
                no_data_expression=True,
                options=[
                    PropertyOption("Rules",       "rules", "Each output has its own condition rules"),
                    PropertyOption("Field Value", "value", "Route by matching a field's value"),
                ],
            ),

            # ── Rules 模式 ──────────────────────────────
            NodeProperty(
                name="rules0",
                display_name="Output 0 Conditions",
                type=PropertyType.FILTER,
                default=_json.dumps({
                    "combineMode": "AND",
                    "rules": [{"field": "", "operator": "equals", "value": ""}],
                }),
                description="Items matching these conditions go to Output 0",
                display_options=DisplayOptions(show={"mode": ["rules"]}),
            ),
            NodeProperty(
                name="rules1",
                display_name="Output 1 Conditions",
                type=PropertyType.FILTER,
                default=_json.dumps({
                    "combineMode": "AND",
                    "rules": [{"field": "", "operator": "equals", "value": ""}],
                }),
                description="Items matching these conditions go to Output 1",
                display_options=DisplayOptions(show={"mode": ["rules"]}),
            ),
            NodeProperty(
                name="rules2",
                display_name="Output 2 Conditions",
                type=PropertyType.FILTER,
                default=_json.dumps({
                    "combineMode": "AND",
                    "rules": [{"field": "", "operator": "equals", "value": ""}],
                }),
                description="Items matching these conditions go to Output 2",
                display_options=DisplayOptions(show={"mode": ["rules"]}),
            ),

            # ── Value 模式 ──────────────────────────────
            NodeProperty(
                name="routeField",
                display_name="Route Field",
                type=PropertyType.STRING,
                default="",
                placeholder="status",
                description="Field whose value determines routing",
                display_options=DisplayOptions(show={"mode": ["value"]}),
            ),
            NodeProperty(
                name="routeValues",
                display_name="Route Values",
                type=PropertyType.STRING,
                default="",
                placeholder="pending, approved, rejected",
                description="Comma-separated values mapping to Output 0, 1, 2... Items with other values go to Fallback",
                display_options=DisplayOptions(show={"mode": ["value"]}),
            ),

            # ── 通用 ────────────────────────────────────
            NodeProperty(
                name="convertTypes",
                display_name="Auto Type Conversion",
                type=PropertyType.BOOLEAN,
                default=True,
            ),
        ],
    )

    # 复用 IfNode 的条件引擎
    _if_node = IfNode()

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        mode = params.get("mode", "rules")
        convert_types = bool(params.get("convertTypes", True))

        output_items: list[dict] = []

        if mode == "rules":
            # 最多支持 10 路规则
            rule_keys = sorted(k for k in params if k.startswith("rules") and k[5:].isdigit())

            for item in inputs:
                matched = False
                for rk in rule_keys:
                    idx = int(rk[5:])
                    conditions = params.get(rk, "{}")
                    if self._if_node._eval_rules(conditions, item, convert_types):
                        output_items.append({**item, "_outputIndex": idx})
                        matched = True
                        break  # 首个匹配的输出获胜
                if not matched:
                    # Fallback = 最后一个输出索引
                    fallback_idx = (int(rule_keys[-1][5:]) + 1) if rule_keys else 0
                    output_items.append({**item, "_outputIndex": fallback_idx})

        else:  # value 模式
            route_field = params.get("routeField", "")
            raw_values = params.get("routeValues", "")
            value_map: dict[str, int] = {}
            for i, v in enumerate(s.strip() for s in raw_values.split(",") if s.strip()):
                value_map[v] = i

            fallback_idx = len(value_map)

            for item in inputs:
                field_val = str(item.get(route_field, "")).strip()
                idx = value_map.get(field_val, fallback_idx)
                output_items.append({**item, "_outputIndex": idx})

        return NodeOutput(items=output_items)


# ── Stop and Error（终止/抛错）──────────────────────────────


class StopAndErrorNode(NodeType):
    """终止节点 — 主动停止工作流或抛出错误。"""

    description = NodeTypeDescription(
        name="stopAndError",
        display_name="Stop and Error",
        description="Stop workflow execution or throw an error",
        icon="OctagonX",
        group="flow",
        color="#EF4444",
        properties=[
            NodeProperty(
                name="action",
                display_name="Action",
                type=PropertyType.OPTIONS,
                default="stop",
                no_data_expression=True,
                options=[
                    PropertyOption("Stop",  "stop",  "Stop workflow successfully with a message"),
                    PropertyOption("Error", "error", "Throw an error and fail the workflow"),
                ],
            ),
            NodeProperty(
                name="message",
                display_name="Message",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="Workflow stopped: validation failed",
                description="Message to include in the stop/error output",
                type_options=TypeOptions(rows=3),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        action = params.get("action", "stop")
        message = params.get("message", "Workflow stopped")

        if action == "error":
            raise RuntimeError(f"[StopAndError] {message}")

        # stop — 正常终止，输出消息
        return NodeOutput(items=[{
            "_stopped": True,
            "message": message,
        }])


# ── NoOp（空操作 / 透传）────────────────────────────────────


class NoOpNode(NodeType):
    """空操作节点 — 原样传递数据，不做任何处理。"""

    description = NodeTypeDescription(
        name="noOp",
        display_name="No Operation",
        description="Pass through data without any changes",
        icon="Minus",
        group="flow",
        color="#94A3B8",
        properties=[],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        return NodeOutput(items=list(inputs) if inputs else [{}])
