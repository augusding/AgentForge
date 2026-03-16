"""内置工具: JSON 解析器"""

import json

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="json_parser",
    description="解析 JSON 字符串，提取指定字段，或格式化输出。",
    parameters={
        "type": "object",
        "properties": {
            "data": {"type": "string", "description": "JSON 字符串"},
            "path": {"type": "string", "description": "提取路径，如 'key1.key2.0'"},
            "action": {
                "type": "string",
                "enum": ["parse", "extract", "format"],
                "description": "操作: parse(解析), extract(提取), format(美化)",
            },
        },
        "required": ["data"],
    },
    level="builtin",
    risk_level="low",
    category="developer",
    visible=False,
)


async def handler(params: dict) -> str:
    data_str = params.get("data", "")
    action = params.get("action", "parse")
    path = params.get("path", "")

    try:
        data = json.loads(data_str)
    except json.JSONDecodeError as e:
        return f"JSON 解析错误: {e}"

    if action == "format":
        return json.dumps(data, ensure_ascii=False, indent=2)

    if action == "extract" and path:
        try:
            current = data
            for key in path.split("."):
                if isinstance(current, list):
                    current = current[int(key)]
                elif isinstance(current, dict):
                    current = current[key]
                else:
                    return f"路径 '{path}' 无法在此处继续访问"
            return json.dumps(current, ensure_ascii=False) if not isinstance(current, str) else current
        except (KeyError, IndexError, ValueError) as e:
            return f"路径提取错误: {e}"

    # parse: 返回概要
    if isinstance(data, dict):
        return f"JSON 对象, {len(data)} 个键: {list(data.keys())[:10]}"
    elif isinstance(data, list):
        return f"JSON 数组, {len(data)} 个元素"
    return str(data)
