"""
内置工具: Python 代码执行器

V6.4: 使用 Sandbox 子进程隔离执行，替代危险的 in-process exec()。
所有 Agent 生成的代码在独立子进程中运行，主进程不受影响。
"""

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="code_executor",
    description="在沙箱中执行 Python 代码片段，返回 stdout 输出。",
    parameters={
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "要执行的 Python 代码"},
            "timeout": {
                "type": "integer",
                "description": "超时秒数",
                "default": 10,
            },
        },
        "required": ["code"],
    },
    level="builtin",
    risk_level="high",
    category="developer",
    visible=False,
    allowed_agents=None,  # 由 OperationRiskGrader 控制
)


async def handler(params: dict) -> str:
    code = params.get("code", "").strip()
    timeout = min(params.get("timeout", 10), 30)  # 最大 30 秒

    if not code:
        return "错误: 缺少 code 参数"

    from tools.sandbox import Sandbox

    sandbox = Sandbox(timeout=timeout, max_output_chars=3000)

    # 1) 静态安全检查
    safe, reason = sandbox.validate_code(code, max_lines=200)
    if not safe:
        return f"代码安全检查未通过: {reason}"

    # 2) 子进程隔离执行
    result = await sandbox.execute(code)

    if result.timed_out:
        return f"执行超时 ({timeout}s)"

    if not result.success:
        return f"执行错误:\n{result.error}"

    output = result.output
    if result.error:
        output += f"\n[STDERR]\n{result.error}"

    return output.strip() or "(无输出)"
