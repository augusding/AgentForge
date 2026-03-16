"""内置工具: 文本处理器"""

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="text_processor",
    description="文本处理: 字数统计、摘要截取、关键词提取、文本替换。",
    parameters={
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "输入文本"},
            "action": {
                "type": "string",
                "enum": ["count", "truncate", "keywords", "replace"],
                "description": "操作类型",
            },
            "max_length": {"type": "integer", "description": "截取最大长度"},
            "find": {"type": "string", "description": "查找文本"},
            "replace_with": {"type": "string", "description": "替换文本"},
        },
        "required": ["text", "action"],
    },
    level="builtin",
    risk_level="low",
    category="developer",
    visible=False,
)


async def handler(params: dict) -> str:
    text = params.get("text", "")
    action = params.get("action", "count")

    if action == "count":
        chars = len(text)
        words = len(text.split())
        lines = text.count("\n") + 1
        return f"字符: {chars}, 词数: {words}, 行数: {lines}"

    elif action == "truncate":
        max_len = params.get("max_length", 100)
        if len(text) <= max_len:
            return text
        return text[:max_len] + "..."

    elif action == "keywords":
        # 简单中文分词：按标点分割后取高频词
        import re
        segments = re.split(r'[，。！？、；：\s,.!?;:\n]+', text)
        segments = [s.strip() for s in segments if len(s.strip()) >= 2]
        # 取前 10 个不重复的段
        seen = set()
        keywords = []
        for seg in segments:
            if seg not in seen and len(seg) <= 10:
                seen.add(seg)
                keywords.append(seg)
                if len(keywords) >= 10:
                    break
        return "关键词: " + ", ".join(keywords)

    elif action == "replace":
        find = params.get("find", "")
        replace_with = params.get("replace_with", "")
        if not find:
            return "错误: 缺少 find 参数"
        result = text.replace(find, replace_with)
        count = text.count(find)
        return f"替换 {count} 处\n{result}"

    return f"未知操作: {action}"
