"""
数据转换节点 — Aggregate / Sort / Dedup / DateTime / SplitInBatches / Limit / SplitOut。
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
)
from core.workflow.registry import NodeType


# ── Aggregate ─────────────────────────────────────────────────────────────────

class AggregateNode(NodeType):
    """聚合节点 — 对多条数据项进行统计/合并操作。"""

    description = NodeTypeDescription(
        name="aggregate",
        display_name="Aggregate",
        description="Aggregate items: group, count, sum, collect or flatten",
        icon="GitBranch",
        group="transform",
        color="#8B5CF6",
        properties=[
            NodeProperty(
                name="operation",
                display_name="Operation",
                type=PropertyType.OPTIONS,
                default="groupBy",
                no_data_expression=True,
                options=[
                    PropertyOption("Group By",     "groupBy",  "Group items by a field value"),
                    PropertyOption("Count",         "count",    "Count items, optionally grouped"),
                    PropertyOption("Sum",           "sum",      "Sum a numeric field"),
                    PropertyOption("Average",       "average",  "Average a numeric field"),
                    PropertyOption("Collect",       "collect",  "Merge all items into one item"),
                    PropertyOption("Flatten",       "flatten",  "Flatten a nested array field"),
                ],
            ),
            NodeProperty(
                name="field",
                display_name="Group / Value Field",
                type=PropertyType.STRING,
                default="",
                placeholder="status",
                description="Field to group by or sum/average",
                display_options=DisplayOptions(show={"operation": ["groupBy", "count", "sum", "average"]}),
            ),
            NodeProperty(
                name="outputField",
                display_name="Output Field Name",
                type=PropertyType.STRING,
                default="result",
                description="Field name to store computed value (sum/average)",
                display_options=DisplayOptions(show={"operation": ["sum", "average"]}),
            ),
            NodeProperty(
                name="arrayField",
                display_name="Array Field",
                type=PropertyType.STRING,
                default="",
                placeholder="items",
                description="Field containing array to flatten",
                display_options=DisplayOptions(show={"operation": ["flatten"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        operation = params.get("operation", "groupBy")
        field = params.get("field", "")
        output_field = params.get("outputField", "result")

        if operation == "groupBy":
            groups: dict[str, list[dict]] = {}
            for item in inputs:
                key = str(item.get(field, "__none__"))
                groups.setdefault(key, []).append(item)
            result = [{"group": k, "items": v, "count": len(v)} for k, v in groups.items()]

        elif operation == "count":
            if field:
                groups = {}
                for item in inputs:
                    key = str(item.get(field, "__none__"))
                    groups[key] = groups.get(key, 0) + 1
                result = [{"group": k, "count": v} for k, v in groups.items()]
            else:
                result = [{"count": len(inputs)}]

        elif operation == "sum":
            total = sum(float(item.get(field, 0) or 0) for item in inputs)
            result = [{output_field: total, "count": len(inputs)}]

        elif operation == "average":
            if inputs:
                total = sum(float(item.get(field, 0) or 0) for item in inputs)
                avg = total / len(inputs)
            else:
                avg = 0
            result = [{output_field: avg, "count": len(inputs)}]

        elif operation == "collect":
            merged: dict[str, Any] = {}
            for item in inputs:
                merged.update(item)
            result = [merged]

        elif operation == "flatten":
            arr_field = params.get("arrayField", "")
            result = []
            for item in inputs:
                arr = item.get(arr_field, [])
                if isinstance(arr, list):
                    result.extend(arr)
                else:
                    result.append(item)

        else:
            result = list(inputs)

        return NodeOutput(items=result)


# ── Sort ──────────────────────────────────────────────────────────────────────

class SortNode(NodeType):
    """排序节点 — 按字段排序数据项。"""

    description = NodeTypeDescription(
        name="sort",
        display_name="Sort",
        description="Sort items by one or more fields",
        icon="Filter",
        group="transform",
        color="#06B6D4",
        properties=[
            NodeProperty(
                name="field",
                display_name="Sort Field",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="createdAt",
                description="Field to sort by",
            ),
            NodeProperty(
                name="order",
                display_name="Order",
                type=PropertyType.OPTIONS,
                default="asc",
                no_data_expression=True,
                options=[
                    PropertyOption("Ascending",  "asc"),
                    PropertyOption("Descending", "desc"),
                ],
            ),
            NodeProperty(
                name="type",
                display_name="Value Type",
                type=PropertyType.OPTIONS,
                default="auto",
                no_data_expression=True,
                options=[
                    PropertyOption("Auto",   "auto",   "Detect number or string automatically"),
                    PropertyOption("Number", "number", "Numeric comparison"),
                    PropertyOption("String", "string", "Alphabetic comparison"),
                    PropertyOption("Date",   "date",   "ISO date string comparison"),
                ],
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        field = params.get("field", "")
        order = params.get("order", "asc")
        val_type = params.get("type", "auto")

        def sort_key(item: dict) -> Any:
            v = item.get(field)
            if val_type == "number":
                try:
                    return float(v or 0)
                except (ValueError, TypeError):
                    return 0
            elif val_type == "date":
                try:
                    return datetime.fromisoformat(str(v or ""))
                except ValueError:
                    return datetime.min
            elif val_type == "string":
                return str(v or "")
            else:  # auto
                try:
                    return (0, float(v))
                except (ValueError, TypeError):
                    return (1, str(v or ""))

        sorted_items = sorted(inputs, key=sort_key, reverse=(order == "desc"))
        return NodeOutput(items=sorted_items)


# ── Dedup ─────────────────────────────────────────────────────────────────────

class DedupNode(NodeType):
    """去重节点 — 按字段值去除重复数据项。"""

    description = NodeTypeDescription(
        name="dedup",
        display_name="Dedup",
        description="Remove duplicate items based on a field value",
        icon="Filter",
        group="transform",
        color="#F59E0B",
        properties=[
            NodeProperty(
                name="field",
                display_name="Deduplicate By Field",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="id",
                description="Keep unique values of this field",
            ),
            NodeProperty(
                name="keep",
                display_name="Keep",
                type=PropertyType.OPTIONS,
                default="first",
                no_data_expression=True,
                options=[
                    PropertyOption("First occurrence", "first"),
                    PropertyOption("Last occurrence",  "last"),
                ],
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        field = params.get("field", "")
        keep = params.get("keep", "first")

        if keep == "last":
            inputs = list(reversed(inputs))

        seen: set = set()
        result = []
        for item in inputs:
            key = item.get(field)
            hashable_key = str(key)
            if hashable_key not in seen:
                seen.add(hashable_key)
                result.append(item)

        if keep == "last":
            result = list(reversed(result))

        return NodeOutput(items=result)


# ── DateTime ──────────────────────────────────────────────────────────────────

_UNIT_MAP = {
    "seconds": "seconds",
    "minutes": "minutes",
    "hours":   "hours",
    "days":    "days",
    "weeks":   "weeks",
}

_DEFAULT_FMT = "%Y-%m-%d %H:%M:%S"


def _parse_dt(value: Any) -> datetime | None:
    """尝试解析各种格式的日期时间值。"""
    if isinstance(value, (int, float)):
        # Unix timestamp
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if isinstance(value, str):
        # 尝试 ISO format
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
        # 常见格式
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
    return None


class DateTimeNode(NodeType):
    """日期时间节点 — 格式化、计算、获取当前时间。"""

    description = NodeTypeDescription(
        name="dateTime",
        display_name="Date & Time",
        description="Format, add/subtract, or compare date/time values",
        icon="Timer",
        group="transform",
        color="#EF4444",
        properties=[
            NodeProperty(
                name="operation",
                display_name="Operation",
                type=PropertyType.OPTIONS,
                default="now",
                no_data_expression=True,
                options=[
                    PropertyOption("Now",      "now",       "Get current date/time"),
                    PropertyOption("Format",   "format",    "Format a date field to string"),
                    PropertyOption("Add",      "add",       "Add duration to a date field"),
                    PropertyOption("Subtract", "subtract",  "Subtract duration from a date field"),
                    PropertyOption("Diff",     "diff",      "Calculate difference between two dates"),
                    PropertyOption("Parse",    "parse",     "Parse string to ISO date"),
                ],
            ),
            NodeProperty(
                name="dateField",
                display_name="Date Field",
                type=PropertyType.STRING,
                default="",
                placeholder="createdAt",
                description="Input field containing the date value",
                display_options=DisplayOptions(show={"operation": ["format", "add", "subtract", "diff", "parse"]}),
            ),
            NodeProperty(
                name="date2Field",
                display_name="Second Date Field",
                type=PropertyType.STRING,
                default="",
                placeholder="updatedAt",
                description="Second date field for diff calculation",
                display_options=DisplayOptions(show={"operation": ["diff"]}),
            ),
            NodeProperty(
                name="outputField",
                display_name="Output Field",
                type=PropertyType.STRING,
                default="datetime",
                description="Field name to write the result",
            ),
            NodeProperty(
                name="format",
                display_name="Output Format",
                type=PropertyType.STRING,
                default="%Y-%m-%d %H:%M:%S",
                placeholder="%Y-%m-%d",
                description="strftime format string",
                display_options=DisplayOptions(show={"operation": ["format", "now"]}),
            ),
            NodeProperty(
                name="amount",
                display_name="Amount",
                type=PropertyType.STRING,
                default="1",
                description="Number of units to add or subtract",
                display_options=DisplayOptions(show={"operation": ["add", "subtract"]}),
            ),
            NodeProperty(
                name="unit",
                display_name="Unit",
                type=PropertyType.OPTIONS,
                default="days",
                no_data_expression=True,
                options=[
                    PropertyOption("Seconds", "seconds"),
                    PropertyOption("Minutes", "minutes"),
                    PropertyOption("Hours",   "hours"),
                    PropertyOption("Days",    "days"),
                    PropertyOption("Weeks",   "weeks"),
                ],
                display_options=DisplayOptions(show={"operation": ["add", "subtract", "diff"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        operation = params.get("operation", "now")
        date_field = params.get("dateField", "")
        output_field = params.get("outputField", "datetime")
        fmt = params.get("format", _DEFAULT_FMT)
        unit = params.get("unit", "days")

        try:
            amount = int(float(params.get("amount", "1") or 1))
        except (ValueError, TypeError):
            amount = 1

        result_items = []

        if operation == "now":
            now_str = datetime.now().strftime(fmt)
            for item in inputs:
                result_items.append({**item, output_field: now_str})
            if not inputs:
                result_items = [{output_field: now_str}]

        else:
            for item in inputs:
                new_item = dict(item)
                dt = _parse_dt(item.get(date_field))

                if operation == "format":
                    new_item[output_field] = dt.strftime(fmt) if dt else ""

                elif operation in ("add", "subtract"):
                    if dt:
                        delta = timedelta(**{unit: amount})
                        result_dt = dt + delta if operation == "add" else dt - delta
                        new_item[output_field] = result_dt.isoformat()
                    else:
                        new_item[output_field] = None

                elif operation == "diff":
                    date2_field = params.get("date2Field", "")
                    dt2 = _parse_dt(item.get(date2_field))
                    if dt and dt2:
                        delta = abs((dt2 - dt).total_seconds())
                        divisors = {"seconds": 1, "minutes": 60, "hours": 3600, "days": 86400, "weeks": 604800}
                        new_item[output_field] = round(delta / divisors.get(unit, 1), 2)
                    else:
                        new_item[output_field] = None

                elif operation == "parse":
                    new_item[output_field] = dt.isoformat() if dt else None

                result_items.append(new_item)

        return NodeOutput(items=result_items)


# ── SplitInBatches ────────────────────────────────────────────────────────────

class SplitInBatchesNode(NodeType):
    """分批节点 — 将输入数据项拆分为固定大小的批次并逐批输出。"""

    description = NodeTypeDescription(
        name="splitInBatches",
        display_name="Split In Batches",
        description="Split items into fixed-size batches; each batch is output as a separate group",
        icon="Repeat",
        group="transform",
        color="#10B981",
        properties=[
            NodeProperty(
                name="batchSize",
                display_name="Batch Size",
                type=PropertyType.NUMBER,
                default=10,
                required=True,
                description="Number of items per batch",
            ),
            NodeProperty(
                name="addBatchMeta",
                display_name="Add Batch Metadata",
                type=PropertyType.BOOLEAN,
                default=True,
                description="Add _batchIndex and _batchTotal fields to each item",
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        batch_size = max(1, int(params.get("batchSize", 10) or 10))
        add_meta = params.get("addBatchMeta", True)

        total_batches = max(1, math.ceil(len(inputs) / batch_size))
        result_items = []

        for batch_idx in range(total_batches):
            chunk = inputs[batch_idx * batch_size : (batch_idx + 1) * batch_size]
            for item in chunk:
                if add_meta:
                    result_items.append({
                        **item,
                        "_batchIndex": batch_idx,
                        "_batchTotal": total_batches,
                        "_batchSize":  batch_size,
                    })
                else:
                    result_items.append(item)

        return NodeOutput(items=result_items)


# ── Limit ────────────────────────────────────────────────────────────────────

class LimitNode(NodeType):
    """限制节点 — 只保留前 N 条或后 N 条数据项。"""

    description = NodeTypeDescription(
        name="limit",
        display_name="Limit",
        description="Keep only the first or last N items",
        icon="ListFilter",
        group="transform",
        color="#F97316",
        subtitle='={{ $parameter.keep + " " + $parameter.maxItems + " items" }}',
        properties=[
            NodeProperty(
                name="maxItems",
                display_name="Max Items",
                type=PropertyType.NUMBER,
                default=10,
                required=True,
                description="Maximum number of items to keep",
                type_options=TypeOptions(min_value=1, max_value=100000),
            ),
            NodeProperty(
                name="keep",
                display_name="Keep",
                type=PropertyType.OPTIONS,
                default="first",
                no_data_expression=True,
                options=[
                    PropertyOption("First N items", "first", "Keep the first N items"),
                    PropertyOption("Last N items",  "last",  "Keep the last N items"),
                ],
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        max_items = max(1, int(params.get("maxItems", 10) or 10))
        keep = params.get("keep", "first")

        if keep == "last":
            result = inputs[-max_items:] if len(inputs) > max_items else list(inputs)
        else:
            result = inputs[:max_items]

        return NodeOutput(items=result if result else [{"_empty": True, "itemCount": 0}])


# ── Split Out ────────────────────────────────────────────────────────────────

def _get_nested(obj: dict, path: str) -> Any:
    """按点号路径取嵌套值，如 'data.items' → obj['data']['items']。"""
    parts = path.split(".")
    cur: Any = obj
    for p in parts:
        if isinstance(cur, dict):
            cur = cur.get(p)
        elif isinstance(cur, list) and p.isdigit():
            idx = int(p)
            cur = cur[idx] if idx < len(cur) else None
        else:
            return None
    return cur


class SplitOutNode(NodeType):
    """拆分节点 — 将数组字段拆分为多个独立数据项。"""

    description = NodeTypeDescription(
        name="splitOut",
        display_name="Split Out",
        description="Turn a list inside item(s) into separate items",
        icon="SplitSquareHorizontal",
        group="transform",
        color="#A855F7",
        subtitle='={{ "Split " + $parameter.fieldToSplit }}',
        properties=[
            NodeProperty(
                name="fieldToSplit",
                display_name="Field To Split",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="data.items",
                description="Dot-separated path to the array field (e.g. data.items)",
            ),
            NodeProperty(
                name="include",
                display_name="Include Other Fields",
                type=PropertyType.OPTIONS,
                default="noOther",
                no_data_expression=True,
                options=[
                    PropertyOption("No Other Fields",       "noOther",      "Output only the split items"),
                    PropertyOption("All Other Fields",      "allOther",     "Include all parent fields in each split item"),
                    PropertyOption("Selected Other Fields", "selectedOther", "Choose which fields to include"),
                ],
            ),
            NodeProperty(
                name="includeFields",
                display_name="Fields To Include",
                type=PropertyType.STRING,
                default="",
                placeholder="id, name, status",
                description="Comma-separated list of field names to include from the parent item",
                display_options=DisplayOptions(show={"include": ["selectedOther"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        field_path = params.get("fieldToSplit", "").strip()
        include = params.get("include", "noOther")
        include_fields_raw = params.get("includeFields", "")

        if not field_path:
            return NodeOutput(items=[{"success": False, "error": "fieldToSplit is required"}])

        # 解析指定保留字段
        selected_fields: list[str] = []
        if include == "selectedOther" and include_fields_raw:
            selected_fields = [f.strip() for f in include_fields_raw.split(",") if f.strip()]

        # 顶层字段名（用于排除）
        top_field = field_path.split(".")[0]

        result: list[dict] = []

        for item in inputs:
            arr = _get_nested(item, field_path)
            if not isinstance(arr, list):
                # 非数组 → 原样保留该项
                result.append(item)
                continue

            # 构建父数据
            if include == "allOther":
                parent = {k: v for k, v in item.items() if k != top_field}
            elif include == "selectedOther":
                parent = {k: v for k, v in item.items() if k in selected_fields}
            else:
                parent = {}

            for elem in arr:
                if isinstance(elem, dict):
                    result.append({**parent, **elem})
                else:
                    result.append({**parent, "value": elem})

        return NodeOutput(items=result if result else [{"_empty": True, "itemCount": 0}])
