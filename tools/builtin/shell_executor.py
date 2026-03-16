"""内置工具: Shell 命令执行器"""

import asyncio

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="shell_executor",
    description="执行 shell 命令并返回输出。仅允许特定安全命令。",
    parameters={
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "要执行的命令"},
            "timeout": {
                "type": "integer",
                "description": "超时秒数",
                "default": 15,
            },
        },
        "required": ["command"],
    },
    level="builtin",
    risk_level="high",
    category="developer",
    visible=False,
    allowed_agents=None,
)

# 安全白名单: 只允许这些命令前缀
_ALLOWED_PREFIXES = (
    "ls", "dir", "cat", "head", "tail", "wc", "grep",
    "find", "echo", "date", "pwd", "whoami", "curl",
    "python", "pip", "node", "npm",
)

# 明确禁止的危险命令
_BLOCKED_PATTERNS = (
    "rm -rf /", "mkfs", "dd if=", ":(){", "chmod 777",
    "shutdown", "reboot", "format", "del /s",
)


async def handler(params: dict) -> str:
    command = params.get("command", "").strip()
    timeout = min(params.get("timeout", 15), 60)

    if not command:
        return "错误: 缺少 command 参数"

    # 安全检查
    cmd_lower = command.lower().strip()
    for blocked in _BLOCKED_PATTERNS:
        if blocked in cmd_lower:
            return f"安全拒绝: 命令包含危险操作 '{blocked}'"

    cmd_base = cmd_lower.split()[0] if cmd_lower else ""
    if not any(cmd_base.startswith(p) for p in _ALLOWED_PREFIXES):
        return f"安全拒绝: 命令 '{cmd_base}' 不在白名单中。允许: {', '.join(_ALLOWED_PREFIXES)}"

    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=timeout
        )

        result = ""
        if stdout:
            result += stdout.decode("utf-8", errors="replace")
        if stderr:
            result += f"\n[STDERR]\n{stderr.decode('utf-8', errors='replace')}"
        if proc.returncode != 0:
            result += f"\n[退出码: {proc.returncode}]"

        result = result.strip() or "(无输出)"
        if len(result) > 3000:
            result = result[:3000] + f"\n... (截断，总长 {len(result)} 字符)"
        return result

    except asyncio.TimeoutError:
        return f"命令超时 ({timeout}s)"
    except Exception as e:
        return f"执行失败: {e}"
