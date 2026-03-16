"""
内置工具: 工作流触发器 (V7.3 重写)

直接调用 WorkflowEngine.execute() 执行可视化工作流。
通过 WorkstationToolContext 获取 workflow_engine 和 workflow_store 引用。
"""

from __future__ import annotations

import json as _json
import logging
from typing import Any

from core.models import ToolDefinition

logger = logging.getLogger(__name__)

tool_def = ToolDefinition(
    name="workflow_trigger",
    description=(
        "执行指定的工作流。可通过工作流名称或 ID 触发。"
        "先用 list_workflows 查看可用工作流列表，再用此工具执行。"
        "示例: '执行项目风险评估工作流', '跑一下竞品分析'"
    ),
    parameters={
        "type": "object",
        "properties": {
            "workflow_id": {
                "type": "string",
                "description": "工作流 ID（优先使用）",
            },
            "workflow_name": {
                "type": "string",
                "description": "工作流名称（模糊匹配）",
            },
            "trigger_data": {
                "type": "object",
                "description": "传递给工作流的输入数据",
            },
        },
    },
    level="builtin",
    risk_level="medium",
    category="general",
    visible=True,
    allowed_agents=None,
)


async def handler(params: dict) -> str:
    """执行工作流 — 从 WorkstationToolContext 获取引擎引用。"""
    from tools.builtin.workstation_tools import get_workstation_context

    ctx = get_workstation_context()
    wf_engine = getattr(ctx, 'workflow_engine', None) or getattr(ctx, '_workflow_engine', None)
    wf_store = getattr(ctx, 'workflow_store', None) or getattr(ctx, '_workflow_store', None)

    if not wf_engine or not wf_store:
        return "工作流引擎未初始化，无法执行工作流。"

    workflow_id = params.get("workflow_id", "").strip()
    workflow_name = params.get("workflow_name", "").strip()
    trigger_data = params.get("trigger_data", {})

    if not workflow_id and not workflow_name:
        return "请提供工作流 ID 或名称。使用 list_workflows 查看可用工作流。"

    # 按 ID 查找
    workflow = None
    if workflow_id:
        try:
            workflow = await wf_store.get_workflow(workflow_id)
        except Exception as e:
            logger.warning("工作流查找失败 (id=%s): %s", workflow_id, e)

    # 按名称模糊匹配
    if not workflow and workflow_name:
        try:
            all_wf = await wf_store.list_workflows()
            # 精确匹配
            for wf in all_wf:
                if wf["name"] == workflow_name:
                    workflow = await wf_store.get_workflow(wf["id"])
                    break
            # 模糊匹配
            if not workflow:
                matches = [
                    wf for wf in all_wf
                    if workflow_name.lower() in wf["name"].lower()
                    or wf["name"].lower() in workflow_name.lower()
                ]
                if len(matches) == 1:
                    workflow = await wf_store.get_workflow(matches[0]["id"])
                elif len(matches) > 1:
                    lines = [f"找到多个匹配的工作流，请指定:"]
                    for m in matches[:5]:
                        lines.append(f"  - {m['name']} (ID: {m['id'][:8]})")
                    return "\n".join(lines)
        except Exception as e:
            logger.warning("工作流列表查询失败: %s", e)
            return f"查询工作流列表失败: {e}"

    if not workflow:
        return f"未找到工作流: {workflow_name or workflow_id}。请使用 list_workflows 查看可用工作流。"

    # 执行
    try:
        trigger_items = [trigger_data] if trigger_data else None
        state = await wf_engine.execute(
            workflow=workflow,
            trigger_data=trigger_items,
        )

        status = state.status
        node_count = len(state.node_states) if state.node_states else 0
        exec_id = state.execution_id

        if status == "completed":
            # 提取输出
            outputs = []
            for nid, ns in (state.node_states or {}).items():
                if ns.output and ns.output.items:
                    for item in ns.output.items[:3]:
                        outputs.append(str(item)[:200])
            output_text = "\n".join(outputs[:3]) if outputs else "无输出数据"
            return (
                f"工作流 '{workflow.name}' 执行完成\n"
                f"- 执行 ID: {exec_id[:12]}\n"
                f"- 节点数: {node_count}\n"
                f"- 结果:\n{output_text}"
            )
        elif status == "waiting":
            return (
                f"工作流 '{workflow.name}' 需要审批\n"
                f"- 执行 ID: {exec_id[:12]}\n"
                f"- 状态: 等待人工审批，请在工位面板处理"
            )
        else:
            return (
                f"工作流 '{workflow.name}' 执行状态: {status}\n"
                f"- 执行 ID: {exec_id[:12]}"
            )

    except Exception as e:
        logger.error("工作流执行失败: %s", e)
        return f"工作流执行失败: {e}"
