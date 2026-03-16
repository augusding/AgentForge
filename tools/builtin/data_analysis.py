"""内置工具: 数据分析"""

import json

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="data_analysis",
    description="基础数据分析: 计算均值、求和、最大最小值、排序、过滤。",
    parameters={
        "type": "object",
        "properties": {
            "data": {
                "type": "string",
                "description": "JSON 格式的数据数组，如 '[1,2,3]' 或 '[{\"name\":\"A\",\"value\":10}]'",
            },
            "action": {
                "type": "string",
                "enum": ["sum", "avg", "max", "min", "sort", "filter", "stats"],
                "description": "分析操作",
            },
            "field": {"type": "string", "description": "操作字段名（对象数组时）"},
            "condition": {"type": "string", "description": "过滤条件，如 '>10'"},
        },
        "required": ["data", "action"],
    },
    level="builtin",
    risk_level="low",
    category="data",
)


async def handler(params: dict) -> str:
    data_str = params.get("data", "")
    action = params.get("action", "stats")
    field_name = params.get("field", "")

    try:
        data = json.loads(data_str)
    except json.JSONDecodeError as e:
        return f"数据解析错误: {e}"

    if not isinstance(data, list) or not data:
        return "错误: data 必须是非空数组"

    # 提取数值
    values = _extract_values(data, field_name)
    if not values:
        return f"无法从数据中提取数值 (field={field_name})"

    if action == "sum":
        return f"求和: {sum(values)}"
    elif action == "avg":
        return f"均值: {sum(values) / len(values):.2f}"
    elif action == "max":
        return f"最大值: {max(values)}"
    elif action == "min":
        return f"最小值: {min(values)}"
    elif action == "sort":
        sorted_vals = sorted(values)
        return f"排序: {sorted_vals}"
    elif action == "filter":
        condition = params.get("condition", "")
        filtered = _filter_values(values, condition)
        return f"过滤结果 ({condition}): {filtered}"
    elif action == "stats":
        return (
            f"统计: 数量={len(values)}, 求和={sum(values):.2f}, "
            f"均值={sum(values)/len(values):.2f}, "
            f"最大={max(values)}, 最小={min(values)}"
        )

    return f"未知操作: {action}"


def _extract_values(data: list, field: str) -> list[float]:
    """从数组中提取数值。"""
    values = []
    for item in data:
        if isinstance(item, (int, float)):
            values.append(float(item))
        elif isinstance(item, dict) and field:
            val = item.get(field)
            if isinstance(val, (int, float)):
                values.append(float(val))
    return values


def _filter_values(values: list[float], condition: str) -> list[float]:
    """按条件过滤数值。"""
    if not condition:
        return values

    try:
        if condition.startswith(">="):
            threshold = float(condition[2:])
            return [v for v in values if v >= threshold]
        elif condition.startswith("<="):
            threshold = float(condition[2:])
            return [v for v in values if v <= threshold]
        elif condition.startswith(">"):
            threshold = float(condition[1:])
            return [v for v in values if v > threshold]
        elif condition.startswith("<"):
            threshold = float(condition[1:])
            return [v for v in values if v < threshold]
        elif condition.startswith("=="):
            threshold = float(condition[2:])
            return [v for v in values if v == threshold]
    except ValueError:
        pass

    return values
