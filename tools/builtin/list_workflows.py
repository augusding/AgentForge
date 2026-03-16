"""
内置工具: 列出可用工作流

从 WorkflowStore 读取系统中所有可视化工作流。
"""

from __future__ import annotations

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="list_workflows",
    description=(
        "列出系统中所有可用的工作流（从工作流引擎读取）。"
        "当用户问'有哪些工作流'、'看看流程列表'、想要执行工作流时调用。"
    ),
    parameters={
        "type": "object",
        "properties": {},
    },
    level="builtin",
    risk_level="low",
    category="general",
    visible=True,
    allowed_agents=None,
)


def create_handler():
    """创建 list_workflows handler。从 WorkflowStore 读取工作流列表。"""

    async def handler(params: dict) -> str:
        lines = []

        try:
            from tools.builtin.workstation_tools import get_workstation_context
            ctx = get_workstation_context()
            wf_store = getattr(ctx, 'workflow_store', None) or getattr(ctx, '_workflow_store', None)
            if wf_store:
                workflows = await wf_store.list_workflows()
                if workflows:
                    lines.append(f"系统工作流 ({len(workflows)} 个):\n")
                    for i, wf in enumerate(workflows, 1):
                        name = wf.get("name", "未命名")
                        desc = wf.get("description", "")
                        wf_id = wf.get("id", "")
                        active = wf.get("active", False)
                        status = "已激活" if active else "未激活"
                        line = f"  {i}. {name} [{status}]"
                        if desc:
                            line += f" -- {desc}"
                        line += f"  (ID: {wf_id[:8]})"
                        lines.append(line)
        except Exception as e:
            lines.append(f"(工作流列表查询异常: {e})")

        if not lines:
            return "当前系统中没有工作流。可以在「工作流」页面创建新的工作流。"

        lines.append("")
        lines.append("如需执行，请使用 workflow_trigger 工具，传入工作流名称或 ID。")
        return "\n".join(lines)

    return handler
