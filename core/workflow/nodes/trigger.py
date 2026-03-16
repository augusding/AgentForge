"""
触发器节点 — 工作流的入口。

- ManualTrigger: 手动触发（用户点击执行）
- WebhookTrigger: Webhook 触发（HTTP 回调）
- ScheduleTrigger: 定时触发
"""

from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
    ConnectionType,
)
from core.workflow.registry import NodeType


class ManualTriggerNode(NodeType):
    description = NodeTypeDescription(
        name="manualTrigger",
        display_name="Manual Trigger",
        description="Manually trigger the workflow",
        icon="Play",
        group="trigger",
        color="#909399",
        inputs=[],  # 触发器无输入
        outputs=[ConnectionType.MAIN],
        properties=[
            NodeProperty(
                name="notice",
                display_name="",
                type=PropertyType.NOTICE,
                default="This node will be triggered when you click 'Execute Workflow'.",
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        # 手动触发 — 直接传递输入数据
        return NodeOutput(items=inputs if inputs else [{}])


class WebhookTriggerNode(NodeType):
    description = NodeTypeDescription(
        name="webhookTrigger",
        display_name="Webhook Trigger",
        description="Start workflow on webhook call",
        icon="Webhook",
        group="trigger",
        color="#909399",
        inputs=[],
        outputs=[ConnectionType.MAIN],
        properties=[
            NodeProperty(
                name="path",
                display_name="Path",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="/my-webhook",
                description="The webhook path to listen on",
            ),
            NodeProperty(
                name="method",
                display_name="HTTP Method",
                type=PropertyType.OPTIONS,
                default="POST",
                options=[
                    PropertyOption("POST", "POST"),
                    PropertyOption("GET", "GET"),
                ],
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        return NodeOutput(items=inputs if inputs else [{}])


class ScheduleTriggerNode(NodeType):
    description = NodeTypeDescription(
        name="scheduleTrigger",
        display_name="Schedule Trigger",
        description="Run workflow on a schedule",
        icon="Clock",
        group="trigger",
        color="#909399",
        inputs=[],
        outputs=[ConnectionType.MAIN],
        properties=[
            NodeProperty(
                name="rule",
                display_name="Schedule Rule",
                type=PropertyType.OPTIONS,
                default="interval",
                no_data_expression=True,
                options=[
                    PropertyOption("Interval", "interval", "Run every N minutes"),
                    PropertyOption("Cron", "cron", "Cron expression"),
                ],
            ),
            NodeProperty(
                name="intervalMinutes",
                display_name="Interval (minutes)",
                type=PropertyType.NUMBER,
                default=60,
                type_options=TypeOptions(min_value=1, max_value=10080),
                display_options=DisplayOptions(show={"rule": ["interval"]}),
            ),
            NodeProperty(
                name="cronExpression",
                display_name="Cron Expression",
                type=PropertyType.STRING,
                default="0 9 * * *",
                placeholder="0 9 * * *",
                description="Standard cron expression (minute hour day month weekday)",
                display_options=DisplayOptions(show={"rule": ["cron"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        return NodeOutput(items=inputs if inputs else [{}])
