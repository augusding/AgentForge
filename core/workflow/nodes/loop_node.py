"""
循环节点 — For Each / Batch 处理。

工作原理:
  在拓扑排序引擎中，Loop 节点将输入数据标记后传递给下游节点。
  下游节点接收完整的 item 列表并逐条处理（大部分节点实现已支持）。

  - forEach 模式: 每个 item 独立传递，附带 _loopIndex / _loopTotal 元数据
  - batch 模式: 按 batchSize 分组，每组作为一个 item 传递（_batch 字段包含原始数据）

  maxIterations 参数限制处理的最大条目数，防止无限循环或数据爆炸。
"""

from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
    ConnectionType,
)
from core.workflow.registry import NodeType


class LoopNode(NodeType):
    """循环处理: 逐条处理输入项或按批分组。"""
    description = NodeTypeDescription(
        name="loop",
        display_name="Loop",
        description="Process items one by one or in batches",
        icon="Repeat",
        group="flow",
        color="#00BCD4",
        outputs=[ConnectionType.MAIN, ConnectionType.MAIN],
        output_names=["loop body", "done"],
        properties=[
            NodeProperty(
                name="mode",
                display_name="Mode",
                type=PropertyType.OPTIONS,
                default="forEach",
                no_data_expression=True,
                options=[
                    PropertyOption("For Each", "forEach", "Process each item individually"),
                    PropertyOption("Batch", "batch", "Split items into batches"),
                ],
            ),
            NodeProperty(
                name="batchSize",
                display_name="Batch Size",
                type=PropertyType.NUMBER,
                default=10,
                type_options=TypeOptions(min_value=1, max_value=1000),
                display_options=DisplayOptions(show={"mode": ["batch"]}),
            ),
            NodeProperty(
                name="maxIterations",
                display_name="Max Iterations",
                type=PropertyType.NUMBER,
                default=1000,
                type_options=TypeOptions(min_value=1, max_value=100000),
                description="Maximum number of items/batches to process (safety limit)",
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        mode = node.parameters.get("mode", "forEach")
        max_iter = int(node.parameters.get("maxIterations", 1000))

        if mode == "forEach":
            # 逐条处理: 截断到 maxIterations，标记索引
            items = inputs[:max_iter]
            loop_items = []
            for i, item in enumerate(items):
                loop_items.append({
                    **item,
                    "_outputIndex": 0,  # 路由到 "loop body" 输出
                    "_loopIndex": i,
                    "_loopTotal": len(items),
                })

            # "done" 输出: 传递完整的原始数据（不含循环元数据）
            done_items = [{
                "_outputIndex": 1,
                "_loopCompleted": True,
                "_processedCount": len(items),
                "_totalInput": len(inputs),
            }]

            return NodeOutput(items=loop_items + done_items)

        else:
            # 批量模式: 按 batchSize 分组
            batch_size = int(node.parameters.get("batchSize", 10))
            batches = []
            for i in range(0, min(len(inputs), max_iter * batch_size), batch_size):
                batch = inputs[i:i + batch_size]
                if len(batches) >= max_iter:
                    break
                batches.append({
                    "_outputIndex": 0,
                    "_batch": batch,
                    "_batchIndex": len(batches),
                    "_batchSize": len(batch),
                    "_batchTotal": (min(len(inputs), max_iter * batch_size) + batch_size - 1) // batch_size,
                })

            done_items = [{
                "_outputIndex": 1,
                "_loopCompleted": True,
                "_processedBatches": len(batches),
                "_totalInput": len(inputs),
            }]

            return NodeOutput(items=batches + done_items)
