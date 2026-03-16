"""
工作流执行引擎 — 拓扑排序调度 + 节点并行执行。

执行流程:
1. 拓扑排序确定节点执行层级
2. 逐层执行，同层节点并行 (asyncio.gather)
3. 条件节点根据输出索引选择下游路径
4. 循环节点重复执行子图
5. 每个节点输出数据传递给下游节点输入
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from core.workflow.types import (
    Workflow,
    WorkflowNode,
    NodeOutput,
    NodeStatus,
    NodeExecutionState,
    WorkflowExecutionState,
    ExecutionContext,
)


class WorkflowHaltError(Exception):
    """StopAndError 节点触发的全局工作流终止。"""
    pass
from core.workflow.expression import ExpressionContext, resolve_parameters
from core.workflow.registry import NodeRegistry

logger = logging.getLogger(__name__)

# 全局执行状态注册表
_execution_registry: dict[str, WorkflowExecutionState] = {}
_MAX_REGISTRY = 200


def get_execution_state(execution_id: str) -> WorkflowExecutionState | None:
    return _execution_registry.get(execution_id)


class WorkflowEngine:
    """
    工作流执行引擎。

    用法:
        engine = WorkflowEngine(registry)
        state = await engine.execute(workflow, trigger_data)
    """

    def __init__(
        self,
        registry: NodeRegistry,
        ai_generate: Any = None,
        http_session: Any = None,
        on_node_change: Any = None,  # V19: callback(execution_id, node_id, node_name, node_type, status, output, error)
    ):
        self.registry = registry
        self.ai_generate = ai_generate
        self.http_session = http_session
        self._on_node_change = on_node_change

    async def execute(
        self,
        workflow: Workflow,
        trigger_data: list[dict[str, Any]] | None = None,
        variables: dict[str, Any] | None = None,
        pinned_data: dict[str, list[dict[str, Any]]] | None = None,
    ) -> WorkflowExecutionState:
        """
        执行工作流。

        Args:
            workflow: 工作流定义
            trigger_data: 触发数据（作为起始节点的输入）
            variables: 工作流变量
            pinned_data: Pin Data，key 为 node_id，有 Pin 的节点跳过执行直接注入数据

        Returns:
            WorkflowExecutionState
        """
        execution_id = str(uuid.uuid4())
        state = WorkflowExecutionState(
            execution_id=execution_id,
            workflow_id=workflow.id,
            start_time=time.time(),
            node_states={
                n.id: NodeExecutionState(node_id=n.id)
                for n in workflow.nodes if not n.disabled
            },
        )
        _register(execution_id, state)

        context = ExecutionContext(
            workflow=workflow,
            execution_id=execution_id,
            http_request=self.http_session,
            ai_generate=self.ai_generate,
            variables=variables or {},
        )

        # 节点输出缓存: node_id -> list[dict]
        node_outputs: dict[str, list[dict[str, Any]]] = {}
        # 将 node_outputs 引用挂到 context，供 AI 节点 autoContext 使用
        context._node_outputs = node_outputs  # type: ignore[attr-defined]

        # 预注入 Pin Data：有 Pin 的节点直接标记为 COMPLETED 并写入输出
        pinned = pinned_data or {}
        for node_id, pinned_items in pinned.items():
            node = workflow.get_node(node_id)
            if node and node_id in state.node_states:
                ns = state.node_states[node_id]
                ns.status = NodeStatus.COMPLETED
                ns.output = NodeOutput(items=pinned_items)
                ns.input_data = []
                ns.start_time = ns.end_time = time.time()
                node_outputs[node_id] = pinned_items
                if node.name:
                    node_outputs[node.name] = pinned_items
                logger.info("Node %s uses pinned data (%d items)", node_id, len(pinned_items))

        # 起始节点输入 = trigger_data
        initial_data = trigger_data or [{}]

        logger.info(
            "Workflow execution start: id=%s, workflow=%s, nodes=%d",
            execution_id, workflow.name, len(workflow.nodes),
        )

        try:
            await self._run_graph(
                workflow, state, context, node_outputs, initial_data
            )
        except Exception as e:
            logger.error("Workflow execution failed: %s", e, exc_info=True)
            state.status = "failed"

        state.end_time = time.time()
        if state.status == "running":
            # 检查是否所有节点完成
            all_done = all(
                ns.status in (NodeStatus.COMPLETED, NodeStatus.SKIPPED)
                for ns in state.node_states.values()
            )
            any_failed = any(
                ns.status == NodeStatus.FAILED
                for ns in state.node_states.values()
            )
            any_waiting = any(
                ns.status == NodeStatus.WAITING
                for ns in state.node_states.values()
            )
            if any_waiting:
                state.status = "waiting"
            elif any_failed:
                state.status = "failed"
            elif all_done:
                state.status = "completed"

        logger.info(
            "Workflow execution end: id=%s, status=%s, duration=%.2fs",
            execution_id, state.status, state.end_time - state.start_time,
        )

        return state

    async def _run_graph(
        self,
        workflow: Workflow,
        state: WorkflowExecutionState,
        context: ExecutionContext,
        node_outputs: dict[str, list[dict[str, Any]]],
        initial_data: list[dict[str, Any]],
    ) -> None:
        """基于拓扑排序的图调度。"""
        layers = self._topological_sort(workflow)

        for layer in layers:
            tasks = []
            for node_id in layer:
                node = workflow.get_node(node_id)
                if not node or node.disabled:
                    continue

                ns = state.node_states.get(node_id)
                if not ns or ns.status != NodeStatus.PENDING:
                    continue

                # 检查上游是否有数据路由到当前节点
                # 如果所有上游连接都没有匹配的输出数据，跳过该节点
                conns = workflow.get_upstream_connections(node_id)
                if conns:
                    has_data = False
                    for conn in conns:
                        items = node_outputs.get(conn.source_node, [])
                        for item in items:
                            oi = item.get("_outputIndex")
                            if oi is None or oi == conn.source_output:
                                has_data = True
                                break
                        if has_data:
                            break
                    if not has_data:
                        ns.status = NodeStatus.SKIPPED
                        continue

                # 收集输入数据
                input_items = self._collect_inputs(
                    node, workflow, node_outputs, initial_data
                )

                tasks.append(
                    self._execute_node(
                        node, input_items, state, context, node_outputs
                    )
                )

            if tasks:
                try:
                    await asyncio.gather(*tasks)
                except WorkflowHaltError as e:
                    # StopAndError 终止: 标记所有剩余 PENDING 节点为 SKIPPED
                    logger.warning("Workflow halted: %s", e)
                    for ns in state.node_states.values():
                        if ns.status == NodeStatus.PENDING:
                            ns.status = NodeStatus.SKIPPED
                    state.status = "failed"
                    return

    async def _execute_node(
        self,
        node: WorkflowNode,
        input_items: list[dict[str, Any]],
        state: WorkflowExecutionState,
        context: ExecutionContext,
        node_outputs: dict[str, list[dict[str, Any]]],
    ) -> None:
        """执行单个节点。"""
        ns = state.node_states[node.id]
        ns.status = NodeStatus.RUNNING
        if self._on_node_change:
            try:
                asyncio.ensure_future(self._on_node_change(
                    state.execution_id, node.id, node.name, node.type, "RUNNING",
                ))
            except Exception:
                pass
        ns.start_time = time.time()
        # 执行前捕获输入数据（调试用）
        ns.input_data = input_items

        node_type = self.registry.get(node.type)
        if not node_type:
            ns.status = NodeStatus.FAILED
            ns.error = f"Unknown node type: {node.type}"
            ns.end_time = time.time()
            logger.error("Unknown node type: %s (node=%s)", node.type, node.id)
            return

        try:
            # 解析参数中的表达式
            # node_outputs 同时以 ID 和节点名称双键索引，支持 $node["名称"] 写法
            expr_ctx = ExpressionContext(
                input_items=input_items,
                current_item=input_items[0] if input_items else {},
                node_outputs=node_outputs,
                parameters=node.parameters,
                variables=context.variables,
            )
            resolved_params = resolve_parameters(node.parameters, expr_ctx)

            # 创建一个带解析参数的临时节点
            resolved_node = WorkflowNode(
                id=node.id,
                name=node.name,
                type=node.type,
                parameters=resolved_params,
                position=node.position,
            )

            # 执行节点
            output = await node_type.execute(resolved_node, input_items, context)

            items = output.items if output else []

            # 审批节点检测: 输出含 _approval 标记 → 设为 WAITING
            # 不写入 node_outputs，阻止下游节点执行，直到审批完成
            if items and any(item.get("_approval") for item in items):
                ns.status = NodeStatus.WAITING
                ns.output = output
                if self._on_node_change:
                    try:
                        asyncio.ensure_future(self._on_node_change(
                            state.execution_id, node.id, node.name, node.type, "WAITING",
                        ))
                    except Exception:
                        pass
                logger.info(
                    "Node waiting for approval: %s (%s)",
                    node.name, node.type,
                )
            else:
                ns.status = NodeStatus.COMPLETED
                ns.output = output
                if self._on_node_change:
                    try:
                        asyncio.ensure_future(self._on_node_change(
                            state.execution_id, node.id, node.name, node.type, "COMPLETED",
                            output={"items_count": len(items)},
                        ))
                    except Exception:
                        pass
                # 以 ID 和名称双键存储，支持表达式 $node["节点名称"] 引用
                node_outputs[node.id] = items
                node_outputs[node.name] = items
                logger.info(
                    "Node completed: %s (%s), items=%d",
                    node.name, node.type,
                    len(items),
                )

        except Exception as e:
            ns.status = NodeStatus.FAILED
            ns.error = str(e)
            if self._on_node_change:
                try:
                    asyncio.ensure_future(self._on_node_change(
                        state.execution_id, node.id, node.name, node.type, "FAILED",
                        error=str(e),
                    ))
                except Exception:
                    pass
            ns.end_time = time.time()
            logger.error("Node failed: %s — %s", node.id, e, exc_info=True)

            # StopAndError 节点的错误需要终止整个工作流
            if node.type == "stopAndError":
                raise WorkflowHaltError(str(e))
            return

        finally:
            ns.end_time = time.time()

    async def execute_single_node(
        self,
        node_type_name: str,
        parameters: dict[str, Any],
        input_data: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """
        单节点测试执行 — 用于调试面板的 "Test Node" 功能。

        Args:
            node_type_name: 节点类型名称 (如 "ai", "httpRequest")
            parameters: 节点参数
            input_data: 模拟输入数据

        Returns:
            {"status": "completed"|"failed", "outputData": [...], "error": "..."}
        """
        node_type = self.registry.get(node_type_name)
        if not node_type:
            return {"status": "failed", "error": f"Unknown node type: {node_type_name}"}

        input_items = input_data or [{}]
        test_node = WorkflowNode(
            id="test_node",
            name="Test Node",
            type=node_type_name,
            parameters=parameters,
        )

        # 简单表达式上下文（无跨节点引用）
        expr_ctx = ExpressionContext(
            input_items=input_items,
            current_item=input_items[0] if input_items else {},
            parameters=parameters,
        )
        resolved_params = resolve_parameters(parameters, expr_ctx)
        test_node.parameters = resolved_params

        # 最小化执行上下文
        from core.workflow.types import Workflow
        context = ExecutionContext(
            workflow=Workflow(id="test", name="test"),
            execution_id="test",
            http_request=self.http_session,
            ai_generate=self.ai_generate,
        )

        try:
            start = time.time()
            output = await node_type.execute(test_node, input_items, context)
            duration = round(time.time() - start, 3)
            items = output.items if output else []
            return {
                "status": "completed",
                "outputData": items[:50],
                "outputItems": len(items),
                "duration": duration,
            }
        except Exception as e:
            return {"status": "failed", "error": str(e)}

    async def resume_approval(
        self,
        execution_id: str,
        node_id: str,
        approved: bool,
        feedback: str = "",
        workflow: Workflow | None = None,
    ) -> WorkflowExecutionState | None:
        """
        审批完成后恢复工作流执行。

        Args:
            execution_id: 执行 ID
            node_id: 审批节点 ID
            approved: 是否批准
            feedback: 审批反馈文本
            workflow: 工作流定义（用于恢复执行）

        Returns:
            更新后的 WorkflowExecutionState，或 None（执行不存在）
        """
        state = get_execution_state(execution_id)
        if not state:
            return None

        ns = state.node_states.get(node_id)
        if not ns or ns.status != NodeStatus.WAITING:
            return state

        # 更新审批节点的输出: 注入审批结果 + 路由标记
        output_index = 0 if approved else 1
        if ns.output and ns.output.items:
            new_items = []
            for item in ns.output.items:
                new_items.append({
                    **{k: v for k, v in item.items() if not k.startswith("_")},
                    "_approved": approved,
                    "_feedback": feedback,
                    "_outputIndex": output_index,
                })
            ns.output = NodeOutput(items=new_items)
        else:
            ns.output = NodeOutput(items=[{
                "_approved": approved,
                "_feedback": feedback,
                "_outputIndex": output_index,
            }])

        # 更新节点输出缓存
        node_outputs = getattr(state, "_node_outputs_ref", None)
        if node_outputs is not None:
            node_outputs[node_id] = ns.output.items

        ns.status = NodeStatus.COMPLETED
        ns.end_time = time.time()

        logger.info(
            "Approval resolved: node=%s, approved=%s, feedback=%s",
            node_id, approved, feedback[:50] if feedback else "(none)",
        )

        # 如果有 workflow 定义，继续执行剩余节点
        if workflow:
            context = ExecutionContext(
                workflow=workflow,
                execution_id=execution_id,
                http_request=self.http_session,
                ai_generate=self.ai_generate,
                variables=getattr(state, "_variables", {}),
            )

            # 恢复 node_outputs: 从所有 COMPLETED 节点的输出重建
            node_outputs = {}
            for nid, n_state in state.node_states.items():
                if n_state.status == NodeStatus.COMPLETED and n_state.output:
                    node_outputs[nid] = n_state.output.items
                    # 同时以节点名称索引
                    wf_node = workflow.get_node(nid)
                    if wf_node and wf_node.name:
                        node_outputs[wf_node.name] = n_state.output.items

            # 重置下游 SKIPPED/PENDING 节点为 PENDING，使其可被重新调度
            for n_state in state.node_states.values():
                if n_state.status in (NodeStatus.SKIPPED, NodeStatus.PENDING):
                    n_state.status = NodeStatus.PENDING

            context._node_outputs = node_outputs  # type: ignore[attr-defined]
            state.status = "running"

            try:
                await self._run_graph(
                    workflow, state, context, node_outputs, [{}]
                )
            except Exception as e:
                logger.error("Resume after approval failed: %s", e, exc_info=True)
                state.status = "failed"

            state.end_time = time.time()
            if state.status == "running":
                all_done = all(
                    ns.status in (NodeStatus.COMPLETED, NodeStatus.SKIPPED)
                    for ns in state.node_states.values()
                )
                any_waiting = any(
                    ns.status == NodeStatus.WAITING
                    for ns in state.node_states.values()
                )
                if any_waiting:
                    state.status = "waiting"
                elif all_done:
                    state.status = "completed"

        return state

    def _collect_inputs(
        self,
        node: WorkflowNode,
        workflow: Workflow,
        node_outputs: dict[str, list[dict[str, Any]]],
        initial_data: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """
        收集节点的输入数据（来自上游节点输出）。

        多输出路由: 上游节点（如 If/Switch）输出的 item 可能带有 _outputIndex 标记，
        只有 _outputIndex 与 Connection.source_output 匹配的 item 才会传递给当前节点。
        非多输出节点（无 _outputIndex）的数据始终传递。
        """
        conns = workflow.get_upstream_connections(node.id)
        if not conns:
            return initial_data

        all_items: list[dict[str, Any]] = []
        for conn in conns:
            items = node_outputs.get(conn.source_node, [])
            for item in items:
                output_idx = item.get("_outputIndex")
                # 跳过已终止的 item（StopAndError stop 模式）
                if item.get("_stopped"):
                    continue
                # 无 _outputIndex 标记 → 非多输出节点，全部通过
                # 有 _outputIndex 标记 → 仅匹配 source_output 的通过
                if output_idx is None or output_idx == conn.source_output:
                    # 清除内部路由标记，传递干净数据给下游
                    clean = {k: v for k, v in item.items()
                             if k not in ("_outputIndex", "_stopped")}
                    all_items.append(clean)

        return all_items if all_items else [{}]

    def _topological_sort(self, workflow: Workflow) -> list[list[str]]:
        """拓扑排序，返回分层结果。"""
        # 构建邻接表和入度
        nodes = {n.id for n in workflow.nodes if not n.disabled}
        in_degree: dict[str, int] = {nid: 0 for nid in nodes}
        adj: dict[str, list[str]] = {nid: [] for nid in nodes}

        for conn in workflow.connections:
            if conn.source_node in nodes and conn.target_node in nodes:
                adj[conn.source_node].append(conn.target_node)
                in_degree[conn.target_node] += 1

        # BFS 分层
        layers: list[list[str]] = []
        queue = [nid for nid, deg in in_degree.items() if deg == 0]

        while queue:
            layers.append(list(queue))
            next_queue = []
            for nid in queue:
                for child in adj.get(nid, []):
                    in_degree[child] -= 1
                    if in_degree[child] == 0:
                        next_queue.append(child)
            queue = next_queue

        return layers


def _register(execution_id: str, state: WorkflowExecutionState) -> None:
    _execution_registry[execution_id] = state
    if len(_execution_registry) > _MAX_REGISTRY:
        keys = list(_execution_registry.keys())
        for k in keys[:len(keys) - _MAX_REGISTRY]:
            _execution_registry.pop(k, None)
