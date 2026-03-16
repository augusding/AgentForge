"""
AgentForge V4 — DAG 工作流执行引擎

基于 WorkflowV2 DAG 的拓扑排序调度器:
- 自动检测并行节点（无依赖关系的节点同时执行）
- 条件分支求值（condition 节点 → 选择路径）
- 循环保护（max_iterations 超限自动终止）
- 子流程调用（sub_workflow 节点嵌套执行）
- 参数化模板渲染（{{var}} → 实际值）
- Blackboard 数据传递

执行模型:
1. 拓扑排序 → 确定节点依赖层级
2. 逐层执行：同一层的独立节点并行（asyncio.gather）
3. 条件节点：求值 expression → 激活 on_true 或 on_false 路径
4. 审批节点：暂停执行，返回等待状态
5. 循环节点：条件满足时重复执行，max_iterations 保护
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Callable, Awaitable

from core.expression_eval import evaluate as eval_expression, ExpressionError
from core.models import (
    BlackboardState,
    Mission,
    StepResult,
    WorkflowNode,
    WorkflowV2,
)

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)


# ── DAG 状态注册表（全局，供 API 查询运行中 / 已完成的 DAG 状态）────
_dag_state_registry: dict[str, "DAGExecutionState"] = {}
_MAX_REGISTRY_SIZE = 200  # 保留最近 N 条


def register_dag_state(mission_id: str, state: "DAGExecutionState") -> None:
    """将 DAG 状态注册到全局表（由 DAGEngine.run 自动调用）。"""
    _dag_state_registry[mission_id] = state
    # 淘汰旧条目
    if len(_dag_state_registry) > _MAX_REGISTRY_SIZE:
        keys = list(_dag_state_registry.keys())
        for k in keys[: len(keys) - _MAX_REGISTRY_SIZE]:
            _dag_state_registry.pop(k, None)


def get_dag_state(mission_id: str) -> "DAGExecutionState | None":
    """按 mission_id 查询 DAG 执行状态。"""
    return _dag_state_registry.get(mission_id)


# ── 数据结构 ────────────────────────────────────────────


class NodeStatus(Enum):
    """节点执行状态。"""
    PENDING = "pending"
    READY = "ready"         # 依赖已满足，可执行
    RUNNING = "running"
    COMPLETED = "completed"
    SKIPPED = "skipped"     # 条件分支未选中
    FAILED = "failed"
    WAITING = "waiting"     # 等待人类审批


@dataclass
class NodeExecution:
    """节点执行记录。"""
    node_id: str
    status: NodeStatus = NodeStatus.PENDING
    result: StepResult | None = None
    start_time: float = 0.0
    end_time: float = 0.0
    retries: int = 0
    error: str = ""
    iteration: int = 0     # 循环计数


@dataclass
class DAGExecutionState:
    """DAG 执行状态。"""
    workflow_name: str
    mission_id: str
    status: str = "running"   # "running" | "paused" | "completed" | "failed"
    node_states: dict[str, NodeExecution] = field(default_factory=dict)
    active_nodes: set[str] = field(default_factory=set)
    skipped_nodes: set[str] = field(default_factory=set)
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def completed_count(self) -> int:
        return sum(1 for n in self.node_states.values()
                   if n.status in (NodeStatus.COMPLETED, NodeStatus.SKIPPED))

    @property
    def total_count(self) -> int:
        return len(self.node_states)

    @property
    def is_done(self) -> bool:
        return all(
            n.status in (NodeStatus.COMPLETED, NodeStatus.SKIPPED, NodeStatus.FAILED)
            for n in self.node_states.values()
        )


# ── 节点执行回调类型 ──────────────────────────────────────

# execute_fn(node, blackboard, params) → StepResult
ExecuteNodeFn = Callable[[WorkflowNode, BlackboardState, dict], Awaitable[StepResult]]


# ── DAG 引擎 ──────────────────────────────────────────────


class DAGEngine:
    """
    DAG 工作流执行引擎。

    用法:
        engine = DAGEngine(workflow_v2, execute_fn)
        result = await engine.run(mission_id, blackboard, params)

    execute_fn 由外层 Planner 注入，负责单节点的实际 Agent 执行。
    """

    def __init__(
        self,
        workflow: WorkflowV2,
        execute_fn: ExecuteNodeFn,
        resolve_workflow_fn: Callable[[str], WorkflowV2 | None] | None = None,
        event_callback: Callable[[str, str, dict], Awaitable[None]] | None = None,
    ):
        self.workflow = workflow
        self.execute_fn = execute_fn
        self.resolve_workflow_fn = resolve_workflow_fn  # 子流程解析
        self.event_callback = event_callback  # (mission_id, event_type, payload)
        self._state: DAGExecutionState | None = None

    async def _emit_event(self, event_type: str, payload: dict) -> None:
        """Emit a DAG execution event via the callback (if set)."""
        if self.event_callback and self._state:
            try:
                await self.event_callback(self._state.mission_id, event_type, payload)
            except Exception:
                logger.debug("Event callback failed for %s", event_type, exc_info=True)

    # ── 主入口 ─────────────────────────────────────────

    async def run(
        self,
        mission_id: str,
        blackboard: BlackboardState,
        params: dict[str, Any] | None = None,
    ) -> DAGExecutionState:
        """
        执行整个 DAG 工作流。

        Args:
            mission_id: 任务 ID
            blackboard: 共享黑板
            params: 工作流参数

        Returns:
            DAGExecutionState — 最终状态
        """
        params = params or {}
        state = DAGExecutionState(
            workflow_name=self.workflow.name,
            mission_id=mission_id,
            params=params,
            node_states={n.id: NodeExecution(node_id=n.id) for n in self.workflow.nodes},
        )
        self._state = state
        register_dag_state(mission_id, state)

        logger.info(
            "DAG 引擎启动: workflow=%s, nodes=%d, params=%s",
            self.workflow.name, len(self.workflow.nodes), list(params.keys()),
        )

        # 渲染参数化模板
        if params:
            self._render_params(params)

        return await self._schedule_loop(state, blackboard, params)

    async def _schedule_loop(
        self,
        state: DAGExecutionState,
        blackboard: BlackboardState,
        params: dict[str, Any],
    ) -> DAGExecutionState:
        """核心调度循环 — run() 和 resume_after_approval() 共用。"""
        max_cycles = len(self.workflow.nodes) * 3  # 安全上限（含重试和循环）
        cycle = 0

        while not state.is_done and cycle < max_cycles:
            cycle += 1

            # 1. 找出所有可执行节点
            ready_nodes = self._get_ready_nodes(state)
            if not ready_nodes:
                # 检查是否有等待审批的节点
                waiting = [
                    nid for nid, ne in state.node_states.items()
                    if ne.status == NodeStatus.WAITING
                ]
                if waiting:
                    state.status = "paused"
                    logger.info("DAG 暂停等待审批: %s", waiting)
                    break

                # 无可执行且无等待 → 可能是失败或已完成
                if not state.is_done:
                    # 检查是否有未完成的非跳过节点
                    stuck = [
                        nid for nid, ne in state.node_states.items()
                        if ne.status == NodeStatus.PENDING
                    ]
                    if stuck:
                        logger.warning("DAG 卡住: 节点 %s 无法执行（依赖未满足）", stuck)
                        state.status = "failed"
                    break
                break

            # 2. 并行执行所有 ready 节点
            tasks = []
            for node_id in ready_nodes:
                node = self.workflow.get_node(node_id)
                if not node:
                    continue
                state.node_states[node_id].status = NodeStatus.RUNNING
                state.active_nodes.add(node_id)
                await self._emit_event("node_start", {"node_id": node_id, "status": "running"})
                tasks.append(self._execute_node(node, state, blackboard, params))

            # 等待所有并行任务完成
            if tasks:
                await asyncio.gather(*tasks)

        # 最终状态
        if state.is_done and state.status == "running":
            state.status = "completed"

        logger.info(
            "DAG 执行完成: workflow=%s, status=%s, completed=%d/%d",
            self.workflow.name, state.status,
            state.completed_count, state.total_count,
        )

        return state

    # ── 审批恢复 ──────────────────────────────────────

    async def resume_after_approval(
        self,
        node_id: str,
        approved: bool,
        feedback: str,
        blackboard: BlackboardState,
    ) -> DAGExecutionState:
        """
        审批节点完成后恢复 DAG 执行。

        Args:
            node_id: 审批节点 ID
            approved: 是否批准
            feedback: 审批反馈
            blackboard: 黑板
        """
        if not self._state:
            raise RuntimeError("DAG 未启动或已结束")

        state = self._state
        ne = state.node_states.get(node_id)
        if not ne or ne.status != NodeStatus.WAITING:
            raise ValueError(f"节点 {node_id} 不在等待审批状态")

        # 写入审批结果
        node = self.workflow.get_node(node_id)
        approval_result = {
            "approved": approved,
            "feedback": feedback,
        }

        if node and node.output:
            blackboard.deliverables[node.output] = {
                "value": approval_result,
                "author": "human",
                "step_id": node_id,
            }

        ne.status = NodeStatus.COMPLETED
        ne.end_time = time.time()
        ne.result = StepResult(
            step_id=node_id,
            agent_id="human",
            content=f"{'批准' if approved else '驳回'}: {feedback}",
        )

        state.active_nodes.discard(node_id)
        state.status = "running"

        # 继续执行（复用调度循环，不创建新 state）
        return await self._schedule_loop(state, blackboard, state.params)

    # ── 节点就绪检测 ──────────────────────────────────

    def _get_ready_nodes(self, state: DAGExecutionState) -> list[str]:
        """找出所有依赖已满足、可以执行的节点。"""
        ready = []
        for node in self.workflow.nodes:
            ne = state.node_states[node.id]
            if ne.status != NodeStatus.PENDING:
                continue

            # 检查是否被 skip
            if node.id in state.skipped_nodes:
                ne.status = NodeStatus.SKIPPED
                continue

            # 检查所有依赖是否完成
            deps_met = True
            for dep_id in node.depends_on:
                dep_ne = state.node_states.get(dep_id)
                if not dep_ne:
                    deps_met = False
                    break
                if dep_ne.status not in (NodeStatus.COMPLETED, NodeStatus.SKIPPED):
                    deps_met = False
                    break

            if deps_met:
                ready.append(node.id)

        return ready

    # ── 单节点执行 ────────────────────────────────────

    async def _execute_node(
        self,
        node: WorkflowNode,
        state: DAGExecutionState,
        blackboard: BlackboardState,
        params: dict,
    ) -> None:
        """执行单个节点（分发到不同类型处理器）。"""
        ne = state.node_states[node.id]
        ne.start_time = time.time()

        try:
            if node.type == "task":
                await self._execute_task(node, ne, state, blackboard, params)
            elif node.type == "condition":
                self._execute_condition(node, ne, state, blackboard)
            elif node.type == "approval":
                self._execute_approval(node, ne, state)
            elif node.type == "human_input":
                self._execute_human_input(node, ne, state)
            elif node.type == "loop":
                await self._execute_loop(node, ne, state, blackboard, params)
            elif node.type == "sub_workflow":
                await self._execute_sub_workflow(node, ne, state, blackboard, params)
            else:
                logger.warning("未知节点类型: %s (node=%s)", node.type, node.id)
                ne.status = NodeStatus.FAILED
                ne.error = f"未知节点类型: {node.type}"
        except Exception as e:
            logger.error("节点执行异常: %s — %s", node.id, e, exc_info=True)
            ne.status = NodeStatus.FAILED
            ne.error = str(e)
        finally:
            ne.end_time = time.time()
            state.active_nodes.discard(node.id)
            # Emit node status event
            event_payload: dict[str, Any] = {
                "node_id": node.id,
                "status": ne.status.value,
                "duration": ne.end_time - ne.start_time,
            }
            if ne.result and ne.result.quality_score is not None:
                event_payload["quality_score"] = ne.result.quality_score
            if ne.error:
                event_payload["error"] = ne.error
            await self._emit_event(f"node_{ne.status.value}", event_payload)

    # ── Task 执行 ────────────────────────────────────

    async def _execute_task(
        self,
        node: WorkflowNode,
        ne: NodeExecution,
        state: DAGExecutionState,
        blackboard: BlackboardState,
        params: dict,
    ) -> None:
        """执行 task 节点。"""
        # 检查 V1 条件（metadata 中的 v1_condition）
        v1_cond = node.metadata.get("v1_condition", "")
        if v1_cond:
            try:
                if not eval_expression(v1_cond, blackboard.deliverables):
                    logger.info("Task 节点 %s 条件不满足，跳过: %s", node.id, v1_cond)
                    ne.status = NodeStatus.SKIPPED
                    return
            except ExpressionError as e:
                logger.warning("条件求值失败，继续执行: %s — %s", node.id, e)

        # 调用外部执行函数
        result = await self.execute_fn(node, blackboard, params)
        ne.result = result

        # Agent 卡住检测: quality_decision == "stuck" 时暂停等待人工输入
        if result and result.quality_decision == "stuck":
            ne.status = NodeStatus.WAITING
            logger.info("Task 节点 %s 卡住 — 等待用户输入", node.id)
            return

        ne.status = NodeStatus.COMPLETED

        # 写入 Blackboard
        if node.output and result:
            blackboard.deliverables[node.output] = {
                "value": result.content,
                "author": node.agent or node.skill,
                "step_id": node.id,
            }

        logger.info(
            "Task 完成: %s (agent=%s, tokens=%d)",
            node.id, result.agent_id if result else "?",
            result.tokens_used if result else 0,
        )

    # ── Condition 执行 ────────────────────────────────

    def _execute_condition(
        self,
        node: WorkflowNode,
        ne: NodeExecution,
        state: DAGExecutionState,
        blackboard: BlackboardState,
    ) -> None:
        """执行 condition 节点 — 求值 expression 并选择路径。"""
        try:
            result = eval_expression(node.expression, blackboard.deliverables)
        except ExpressionError as e:
            logger.error("条件节点求值失败: %s — %s", node.id, e)
            ne.status = NodeStatus.FAILED
            ne.error = str(e)
            return

        ne.status = NodeStatus.COMPLETED
        ne.result = StepResult(
            step_id=node.id,
            agent_id="system",
            content=f"条件 [{node.expression}] → {'True' if result else 'False'}",
        )

        # 选择路径：跳过未选中的分支
        targets_true = WorkflowV2._normalize_targets(node.on_true)
        targets_false = WorkflowV2._normalize_targets(node.on_false)

        if result:
            # on_true 激活，on_false 路径跳过
            for skip_id in targets_false:
                state.skipped_nodes.add(skip_id)
                self._cascade_skip(skip_id, state)
            logger.info("条件节点 %s: True → 激活 %s, 跳过 %s", node.id, targets_true, targets_false)
        else:
            # on_false 激活，on_true 路径跳过
            for skip_id in targets_true:
                state.skipped_nodes.add(skip_id)
                self._cascade_skip(skip_id, state)
            logger.info("条件节点 %s: False → 激活 %s, 跳过 %s", node.id, targets_false, targets_true)

    def _cascade_skip(self, node_id: str, state: DAGExecutionState) -> None:
        """级联跳过：如果一个节点被跳过，其独占下游也应跳过。"""
        node = self.workflow.get_node(node_id)
        if not node:
            return

        dependents = self.workflow.get_dependents(node_id)
        for dep in dependents:
            # 只有当所有上游都被跳过时才级联
            all_deps_skipped = all(
                d in state.skipped_nodes
                or state.node_states.get(d, NodeExecution(node_id=d)).status == NodeStatus.SKIPPED
                for d in dep.depends_on
            )
            if all_deps_skipped:
                state.skipped_nodes.add(dep.id)
                self._cascade_skip(dep.id, state)

    # ── Approval 执行 ────────────────────────────────

    def _execute_approval(
        self,
        node: WorkflowNode,
        ne: NodeExecution,
        state: DAGExecutionState,
    ) -> None:
        """执行 approval 节点 — 暂停等待人类审批。"""
        ne.status = NodeStatus.WAITING
        logger.info("审批节点暂停: %s — 等待人类审批", node.id)

    # ── HumanInput 执行 ──────────────────────────────

    def _execute_human_input(
        self,
        node: WorkflowNode,
        ne: NodeExecution,
        state: DAGExecutionState,
    ) -> None:
        """执行 human_input 节点 — 暂停等待用户提供结构化数据。"""
        ne.status = NodeStatus.WAITING
        logger.info("人工输入节点暂停: %s — 等待用户提供数据 (schema=%d fields)",
                     node.id, len(node.input_schema))

    # ── 人工输入恢复 ────────────────────────────────

    async def resume_after_input(
        self,
        node_id: str,
        user_data: dict,
        blackboard: BlackboardState,
    ) -> DAGExecutionState:
        """
        用户提交表单数据后恢复 DAG 执行。

        Args:
            node_id: 人工输入节点 ID
            user_data: 用户提交的表单数据 {field_name: value}
            blackboard: 黑板
        """
        if not self._state:
            raise RuntimeError("DAG 未启动或已结束")

        state = self._state
        ne = state.node_states.get(node_id)
        if not ne or ne.status != NodeStatus.WAITING:
            raise ValueError(f"节点 {node_id} 不在等待输入状态")

        node = self.workflow.get_node(node_id)

        # ── task 节点（卡住恢复）: 注入用户输入后重新执行 ──
        if node and node.type == "task":
            user_text = "\n".join(
                f"{k}: {v}" for k, v in user_data.items()
            ) if isinstance(user_data, dict) else str(user_data)

            # 追加用户补充信息到节点指令
            node.instruction = (node.instruction or "") + f"\n\n[用户补充信息]\n{user_text}"

            # 重置节点状态，准备重新执行
            ne.status = NodeStatus.PENDING
            ne.start_time = 0.0
            ne.end_time = 0.0
            ne.result = None
            ne.error = ""
            state.active_nodes.discard(node_id)
            state.status = "running"

            logger.info("Stuck 节点 %s 恢复: 用户输入已注入，重新执行", node_id)
            return await self._schedule_loop(state, blackboard, state.params)

        # ── human_input 节点: 原有流程 ──
        if node and node.output:
            blackboard.deliverables[node.output] = {
                "value": user_data,
                "author": "human",
                "step_id": node_id,
            }

        ne.status = NodeStatus.COMPLETED
        ne.end_time = time.time()
        ne.result = StepResult(
            step_id=node_id,
            agent_id="human",
            content=json.dumps(user_data, ensure_ascii=False),
        )

        state.active_nodes.discard(node_id)
        state.status = "running"

        # 继续调度
        return await self._schedule_loop(state, blackboard, state.params)

    # ── Loop 执行 ────────────────────────────────────

    async def _execute_loop(
        self,
        node: WorkflowNode,
        ne: NodeExecution,
        state: DAGExecutionState,
        blackboard: BlackboardState,
        params: dict,
    ) -> None:
        """
        循环控制器：
        1. 执行 loop_body 中的所有节点
        2. 评估 expression — True 则重置 body 节点并再次执行
        3. max_iterations 保护
        """
        iteration = 0
        max_iter = node.max_iterations or 5

        while iteration < max_iter:
            iteration += 1
            ne.iteration = iteration
            logger.info("Loop %s 开始第 %d/%d 次迭代", node.id, iteration, max_iter)

            # 重置 body 节点为 PENDING（第 2+ 次迭代）
            if iteration > 1:
                for body_id in node.loop_body:
                    body_ne = state.node_states.get(body_id)
                    if body_ne:
                        body_ne.status = NodeStatus.PENDING
                        body_ne.result = None
                        body_ne.error = ""
                        body_ne.start_time = 0.0
                        body_ne.end_time = 0.0
                        state.skipped_nodes.discard(body_id)

            # 执行 body 节点
            await self._execute_loop_body(node.loop_body, state, blackboard, params)

            # 检查 body 是否全部完成
            all_done = all(
                state.node_states[bid].status in (NodeStatus.COMPLETED, NodeStatus.SKIPPED)
                for bid in node.loop_body
                if bid in state.node_states
            )
            if not all_done:
                failed = [bid for bid in node.loop_body
                          if bid in state.node_states
                          and state.node_states[bid].status == NodeStatus.FAILED]
                ne.status = NodeStatus.FAILED
                ne.error = f"Loop body 未全部完成 (failed: {failed})"
                return

            # 评估继续条件
            if node.expression:
                try:
                    should_continue = eval_expression(node.expression, blackboard.deliverables)
                except ExpressionError as e:
                    logger.warning("Loop %s 条件求值失败，退出: %s", node.id, e)
                    should_continue = False

                if not should_continue:
                    logger.info("Loop %s 条件不满足，退出（迭代 %d 次）", node.id, iteration)
                    break
            else:
                # 无条件则只执行一次
                break

        ne.status = NodeStatus.COMPLETED
        ne.result = StepResult(
            step_id=node.id,
            agent_id="system",
            content=f"循环完成，共迭代 {iteration} 次",
        )
        logger.info("Loop %s 完成: %d 次迭代", node.id, iteration)

    async def _execute_loop_body(
        self,
        body_ids: list[str],
        state: DAGExecutionState,
        blackboard: BlackboardState,
        params: dict,
    ) -> None:
        """执行循环体内的节点（只调度 body_ids 中的节点）。"""
        max_cycles = len(body_ids) * 3
        cycle = 0
        body_set = set(body_ids)

        while cycle < max_cycles:
            cycle += 1
            # 只从 body 节点中找 ready 的
            ready = [
                nid for nid in self._get_ready_nodes(state)
                if nid in body_set
            ]
            if not ready:
                break

            tasks = []
            for nid in ready:
                node = self.workflow.get_node(nid)
                if not node:
                    continue
                state.node_states[nid].status = NodeStatus.RUNNING
                state.active_nodes.add(nid)
                await self._emit_event("node_start", {"node_id": nid, "status": "running"})
                tasks.append(self._execute_node(node, state, blackboard, params))

            if tasks:
                await asyncio.gather(*tasks)

    # ── SubWorkflow 执行 ──────────────────────────────

    async def _execute_sub_workflow(
        self,
        node: WorkflowNode,
        ne: NodeExecution,
        state: DAGExecutionState,
        blackboard: BlackboardState,
        params: dict,
    ) -> None:
        """执行 sub_workflow 节点 — 嵌套调用另一个工作流。"""
        if not self.resolve_workflow_fn:
            ne.status = NodeStatus.FAILED
            ne.error = "未配置子流程解析器"
            return

        sub_wf = self.resolve_workflow_fn(node.workflow_ref)
        if not sub_wf:
            ne.status = NodeStatus.FAILED
            ne.error = f"子流程 '{node.workflow_ref}' 未找到"
            return

        # 参数透传
        sub_params = dict(params)
        for src_key, dst_key in node.params_map.items():
            if src_key in blackboard.deliverables:
                entry = blackboard.deliverables[src_key]
                sub_params[dst_key] = entry.get("value", entry) if isinstance(entry, dict) else entry

        # 创建子引擎执行
        sub_engine = DAGEngine(
            sub_wf,
            self.execute_fn,
            self.resolve_workflow_fn,
        )
        sub_state = await sub_engine.run(state.mission_id, blackboard, sub_params)

        if sub_state.status == "completed":
            ne.status = NodeStatus.COMPLETED
            ne.result = StepResult(
                step_id=node.id,
                agent_id="system",
                content=f"子流程 '{node.workflow_ref}' 执行完成",
            )
        else:
            ne.status = NodeStatus.FAILED
            ne.error = f"子流程 '{node.workflow_ref}' 状态: {sub_state.status}"

    # ── 参数化渲染 ────────────────────────────────────

    _PARAM_PATTERN = re.compile(r"\{\{(\w+)\}\}")

    def _render_params(self, params: dict) -> None:
        """将所有节点 instruction 中的 {{var}} 替换为实际值。"""
        for node in self.workflow.nodes:
            if node.instruction:
                node.instruction = self._PARAM_PATTERN.sub(
                    lambda m: str(params.get(m.group(1), m.group(0))),
                    node.instruction,
                )

    # ── 查询 ──────────────────────────────────────────

    @property
    def state(self) -> DAGExecutionState | None:
        return self._state

    def get_execution_summary(self) -> dict:
        """获取执行摘要。"""
        if not self._state:
            return {"status": "not_started"}

        state = self._state
        node_summaries = []
        for node in self.workflow.nodes:
            ne = state.node_states.get(node.id, NodeExecution(node_id=node.id))
            summary = {
                "id": node.id,
                "type": node.type,
                "status": ne.status.value,
                "duration": round(ne.end_time - ne.start_time, 2) if ne.end_time else 0,
            }
            if ne.error:
                summary["error"] = ne.error
            if ne.result:
                summary["agent"] = ne.result.agent_id
                summary["tokens"] = ne.result.tokens_used
            node_summaries.append(summary)

        return {
            "workflow": state.workflow_name,
            "status": state.status,
            "completed": state.completed_count,
            "total": state.total_count,
            "nodes": node_summaries,
        }


# ── 拓扑排序工具 ──────────────────────────────────────────


def topological_sort(workflow: WorkflowV2) -> list[list[str]]:
    """
    对 DAG 进行拓扑排序，返回分层结果。

    每一层的节点之间无依赖关系，可以并行执行。

    Returns:
        list[list[str]] — 每层的节点 ID 列表
        例如: [["a", "b"], ["c"], ["d", "e"]]
        表示 a,b 可并行 → c → d,e 可并行
    """
    # 计算入度
    in_degree: dict[str, int] = {n.id: 0 for n in workflow.nodes}
    adj: dict[str, list[str]] = {n.id: [] for n in workflow.nodes}

    for n in workflow.nodes:
        for dep in n.depends_on:
            if dep in adj:
                adj[dep].append(n.id)
                in_degree[n.id] += 1

    # BFS 分层
    layers: list[list[str]] = []
    queue = [nid for nid, deg in in_degree.items() if deg == 0]

    while queue:
        layers.append(list(queue))
        next_queue = []
        for nid in queue:
            for child in adj[nid]:
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    next_queue.append(child)
        queue = next_queue

    # 检测未被处理的节点（环路）
    processed = {nid for layer in layers for nid in layer}
    unprocessed = set(in_degree.keys()) - processed
    if unprocessed:
        logger.warning("拓扑排序发现环路或孤立节点: %s", unprocessed)

    return layers
