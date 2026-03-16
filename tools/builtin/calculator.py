"""内置工具: 数学计算器"""

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="calculator",
    description="数学表达式计算。支持加减乘除、幂运算、取余等基本运算。",
    parameters={
        "type": "object",
        "properties": {
            "expression": {
                "type": "string",
                "description": "数学表达式，如 '2 + 3 * 4' 或 '(100 - 20) / 4'",
            },
        },
        "required": ["expression"],
    },
    level="builtin",
    risk_level="low",
    category="data",
)


async def handler(params: dict) -> str:
    """安全执行数学表达式。"""
    expr = params.get("expression", "")
    if not expr:
        return "错误: 缺少 expression 参数"

    # 仅允许数字和基本运算符
    allowed = set("0123456789+-*/.%() eE")
    if not all(c in allowed for c in expr.replace(" ", "")):
        return f"错误: 表达式含非法字符: {expr}"

    try:
        result = eval(expr, {"__builtins__": {}}, {})
        return str(result)
    except Exception as e:
        return f"计算错误: {e}"
