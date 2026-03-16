"""
通知 & 等待节点 — 发送通知 / 等待人工审批。
"""

import time
from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
    ConnectionType,
)
from core.workflow.registry import NodeType


class NotificationNode(NodeType):
    """发送通知（日志、webhook回调等）。"""
    description = NodeTypeDescription(
        name="notification",
        display_name="Notification",
        description="Send a notification message",
        icon="Bell",
        group="communication",
        color="#E040FB",
        properties=[
            NodeProperty(
                name="channel",
                display_name="Channel",
                type=PropertyType.OPTIONS,
                default="log",
                no_data_expression=True,
                options=[
                    PropertyOption("Log", "log", "Write to workflow log"),
                    PropertyOption("Webhook", "webhook", "Send to webhook URL"),
                ],
            ),
            NodeProperty(
                name="message",
                display_name="Message",
                type=PropertyType.STRING,
                default="",
                required=True,
                type_options=TypeOptions(rows=3),
            ),
            NodeProperty(
                name="webhookUrl",
                display_name="Webhook URL",
                type=PropertyType.STRING,
                default="",
                placeholder="https://hooks.example.com/notify",
                display_options=DisplayOptions(show={"channel": ["webhook"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        channel = params.get("channel", "log")
        message = params.get("message", "")

        import logging
        logger = logging.getLogger("workflow.notification")

        if channel == "log":
            logger.info("[Notification] %s", message)
        elif channel == "webhook":
            url = params.get("webhookUrl", "")
            if url and context.http_request:
                import aiohttp
                try:
                    async with aiohttp.ClientSession() as session:
                        await session.post(url, json={"message": message, "timestamp": time.time()})
                except Exception as e:
                    logger.warning("Webhook notification failed: %s", e)

        return NodeOutput(items=[{**item, "_notified": True} for item in inputs] or [{"_notified": True}])


class ApprovalNode(NodeType):
    """人工审批节点 — 暂停工作流等待审批，支持反馈文本。"""
    description = NodeTypeDescription(
        name="approval",
        display_name="Approval",
        description="Pause workflow and wait for human approval",
        icon="UserCheck",
        group="flow",
        color="#FF9800",
        outputs=[ConnectionType.MAIN, ConnectionType.MAIN],
        output_names=["approved", "rejected"],
        properties=[
            NodeProperty(
                name="title",
                display_name="Title",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="Review required: ...",
            ),
            NodeProperty(
                name="description",
                display_name="Description",
                type=PropertyType.STRING,
                default="",
                type_options=TypeOptions(rows=3),
                description="Details about what needs to be reviewed",
            ),
            NodeProperty(
                name="assignee",
                display_name="Assignee",
                type=PropertyType.STRING,
                default="",
                placeholder="user@example.com",
                description="Who should approve this (optional)",
            ),
            NodeProperty(
                name="requireFeedback",
                display_name="Require Feedback",
                type=PropertyType.BOOLEAN,
                default=False,
                description="Require the approver to provide feedback text (useful for AI quality review loops)",
            ),
            NodeProperty(
                name="feedbackPrompt",
                display_name="Feedback Prompt",
                type=PropertyType.STRING,
                default="",
                placeholder="Please explain your decision or provide improvement suggestions",
                description="Hint text shown to the approver for feedback input",
                display_options=DisplayOptions(show={"requireFeedback": [True]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        """
        审批节点暂停工作流 — 引擎检测 WAITING 状态。

        输出结构:
          - _approval: True (标记为审批节点)
          - _title: 审批标题
          - _assignee: 审批人
          - _requireFeedback: 是否需要反馈
          - _feedbackPrompt: 反馈提示语

        实际审批通过外部 API 恢复时，API 应注入:
          - _approved: True/False
          - _feedback: "审批人的反馈文本"
          - _outputIndex: 0 (approved) 或 1 (rejected)
        """
        params = node.parameters
        approval_meta = {
            "_approval": True,
            "_title": params.get("title", ""),
            "_description": params.get("description", ""),
            "_assignee": params.get("assignee", ""),
            "_requireFeedback": params.get("requireFeedback", False),
            "_feedbackPrompt": params.get("feedbackPrompt", ""),
        }

        return NodeOutput(items=[{
            **approval_meta,
            **item,
        } for item in inputs] or [approval_meta])


class WaitNode(NodeType):
    """延时等待节点。"""
    description = NodeTypeDescription(
        name="wait",
        display_name="Wait",
        description="Pause execution for a specified duration",
        icon="Clock",
        group="flow",
        color="#909399",
        properties=[
            NodeProperty(
                name="seconds",
                display_name="Wait (seconds)",
                type=PropertyType.NUMBER,
                default=1,
                type_options=TypeOptions(min_value=0.1, max_value=3600),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        import asyncio
        seconds = node.parameters.get("seconds", 1)
        await asyncio.sleep(min(seconds, 3600))
        return NodeOutput(items=inputs)
