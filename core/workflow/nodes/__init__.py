"""内置工作流节点 — 注册所有节点类型。"""

from core.workflow.registry import NodeRegistry


def register_builtin_nodes(registry: NodeRegistry) -> None:
    """注册所有内置节点。"""
    from core.workflow.nodes.trigger import (
        ManualTriggerNode, WebhookTriggerNode, ScheduleTriggerNode,
    )
    from core.workflow.nodes.ai_node import AiNode
    from core.workflow.nodes.http_node import HttpRequestNode
    from core.workflow.nodes.condition_node import IfNode, SwitchNode, StopAndErrorNode, NoOpNode
    from core.workflow.nodes.data_node import SetNode, FilterNode, MergeNode
    from core.workflow.nodes.code_node import CodeNode
    from core.workflow.nodes.loop_node import LoopNode
    from core.workflow.nodes.notification_node import (
        NotificationNode, ApprovalNode, WaitNode,
    )
    from core.workflow.nodes.transform_node import (
        AggregateNode, SortNode, DedupNode, DateTimeNode, SplitInBatchesNode,
        LimitNode, SplitOutNode,
    )
    from core.workflow.nodes.comm_node import (
        EmailSmtpNode, WecomNode, DingtalkNode, FeishuNode,
    )
    from core.workflow.nodes.database_node import SqlDatabaseNode
    from core.workflow.nodes.llm_node import (
        DeepseekNode, QwenNode, MinimaxNode, DoubaoNode,
    )
    from core.workflow.nodes.document_node import (
        GoogleSheetsNode, NotionNode, FeishuDocNode,
    )
    from core.workflow.nodes.agent_node import AgentNode

    for cls in [
        # Triggers
        ManualTriggerNode,
        WebhookTriggerNode,
        ScheduleTriggerNode,
        # AI (generic)
        AiNode,
        # Transform
        HttpRequestNode,
        IfNode,
        SetNode,
        FilterNode,
        MergeNode,
        CodeNode,
        LoopNode,
        AggregateNode,
        SortNode,
        DedupNode,
        DateTimeNode,
        SplitInBatchesNode,
        LimitNode,
        SplitOutNode,
        SwitchNode,
        StopAndErrorNode,
        NoOpNode,
        # Flow
        NotificationNode,
        ApprovalNode,
        WaitNode,
        # Communication
        EmailSmtpNode,
        WecomNode,
        DingtalkNode,
        FeishuNode,
        # Database
        SqlDatabaseNode,
        # AI / LLM
        DeepseekNode,
        QwenNode,
        MinimaxNode,
        DoubaoNode,
        # Document
        GoogleSheetsNode,
        NotionNode,
        FeishuDocNode,
        # AI Agent
        AgentNode,
    ]:
        registry.register(cls)
