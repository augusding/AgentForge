"""内置工具: 文件操作"""

import os
from pathlib import Path

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="file_ops",
    description="读写本地文件。支持 read/write/list/exists 操作。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["read", "write", "list", "exists"],
                "description": "操作类型",
            },
            "path": {"type": "string", "description": "文件或目录路径"},
            "content": {"type": "string", "description": "写入内容（write 时必填）"},
        },
        "required": ["action", "path"],
    },
    level="builtin",
    risk_level="medium",
    category="system",
    allowed_agents=None,
)

# 安全：限制在项目目录内
_ALLOWED_ROOT = Path(os.environ.get("AGENTFORGE_ROOT", ".")).resolve()


def _safe_path(raw: str) -> Path:
    """解析并验证路径在允许范围内。"""
    p = (_ALLOWED_ROOT / raw).resolve()
    if not str(p).startswith(str(_ALLOWED_ROOT)):
        raise PermissionError(f"路径越界: {raw}")
    return p


async def handler(params: dict) -> str:
    action = params.get("action", "")
    raw_path = params.get("path", "")

    if not raw_path:
        return "错误: 缺少 path 参数"

    try:
        path = _safe_path(raw_path)
    except PermissionError as e:
        return str(e)

    try:
        if action == "read":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            text = path.read_text(encoding="utf-8", errors="replace")
            if len(text) > 5000:
                text = text[:5000] + f"\n... (截断，总长 {len(text)} 字符)"
            return text

        elif action == "write":
            content = params.get("content", "")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            return f"已写入 {len(content)} 字符到 {raw_path}"

        elif action == "list":
            if not path.is_dir():
                return f"目录不存在: {raw_path}"
            items = sorted(path.iterdir())[:50]
            lines = []
            for item in items:
                prefix = "[D]" if item.is_dir() else "[F]"
                lines.append(f"  {prefix} {item.name}")
            return f"{raw_path}/ ({len(items)} 项):\n" + "\n".join(lines)

        elif action == "exists":
            return f"exists={path.exists()}, is_file={path.is_file()}, is_dir={path.is_dir()}"

        else:
            return f"未知操作: {action}"

    except Exception as e:
        return f"文件操作失败: {e}"
