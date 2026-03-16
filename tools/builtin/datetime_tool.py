"""内置工具: 日期时间"""

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="datetime",
    description="获取当前日期时间，或计算日期差。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["now", "diff", "format"],
                "description": "操作类型: now(当前时间), diff(日期差), format(格式化)",
            },
            "date1": {"type": "string", "description": "日期1 (YYYY-MM-DD)"},
            "date2": {"type": "string", "description": "日期2 (YYYY-MM-DD)"},
            "format": {"type": "string", "description": "输出格式"},
        },
        "required": ["action"],
    },
    level="builtin",
    risk_level="low",
    category="data",
)


async def handler(params: dict) -> str:
    from datetime import datetime, timedelta

    action = params.get("action", "now")

    if action == "now":
        fmt = params.get("format", "%Y-%m-%d %H:%M:%S")
        return datetime.now().strftime(fmt)

    elif action == "diff":
        d1 = params.get("date1", "")
        d2 = params.get("date2", "")
        if not d1 or not d2:
            return "错误: diff 需要 date1 和 date2"
        try:
            dt1 = datetime.strptime(d1, "%Y-%m-%d")
            dt2 = datetime.strptime(d2, "%Y-%m-%d")
            diff = abs((dt2 - dt1).days)
            return f"{diff} 天"
        except ValueError as e:
            return f"日期格式错误: {e}"

    elif action == "format":
        d1 = params.get("date1", "")
        fmt = params.get("format", "%Y年%m月%d日")
        try:
            dt = datetime.strptime(d1, "%Y-%m-%d")
            return dt.strftime(fmt)
        except ValueError as e:
            return f"日期格式错误: {e}"

    return f"未知操作: {action}"
