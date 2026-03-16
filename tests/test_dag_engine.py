"""Task 2.2 verification: expression_eval + dag_engine."""

import sys
import io
import asyncio
import yaml

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from core.dag_engine import DAGEngine, topological_sort, NodeStatus
from core.models import (
    WorkflowV2, WorkflowNode, WorkflowTrigger,
    BlackboardState, StepResult,
)
from core.workflow_schema import parse_workflow


# ── Helper ──
async def mock_execute(node, blackboard, params):
    return StepResult(
        step_id=node.id,
        agent_id=node.agent or "test-agent",
        content=f"Result of {node.id}",
        tokens_used=100,
    )


# ── Test 1: Topological sort ──
def test_topo():
    wf = WorkflowV2(
        name="test-topo",
        nodes=[
            WorkflowNode(id="a"),
            WorkflowNode(id="b", depends_on=["a"]),
            WorkflowNode(id="c", depends_on=["a"]),
            WorkflowNode(id="d", depends_on=["b", "c"]),
        ],
    )
    layers = topological_sort(wf)
    assert layers == [["a"], ["b", "c"], ["d"]], f"Got {layers}"
    print("[PASS] 1. Topological sort: a -> [b,c] -> d")


# ── Test 2: Parallel root ──
def test_parallel_roots():
    wf = WorkflowV2(
        name="test-parallel",
        nodes=[
            WorkflowNode(id="r1"),
            WorkflowNode(id="r2"),
            WorkflowNode(id="merge", depends_on=["r1", "r2"]),
        ],
    )
    layers = topological_sort(wf)
    assert layers == [["r1", "r2"], ["merge"]], f"Got {layers}"
    print("[PASS] 2. Parallel root nodes: [r1,r2] -> merge")


# ── Test 3: Basic DAG execution ──
async def test_basic_exec():
    wf = WorkflowV2(
        name="test-basic",
        nodes=[
            WorkflowNode(id="a", agent="agent1", output="output_a"),
            WorkflowNode(id="b", agent="agent2", depends_on=["a"], output="output_b"),
        ],
    )
    engine = DAGEngine(wf, mock_execute)
    bb = BlackboardState(mission_id="test", goal="test")
    state = await engine.run("test-001", bb)

    assert state.status == "completed", f"Got {state.status}"
    assert state.node_states["a"].status == NodeStatus.COMPLETED
    assert state.node_states["b"].status == NodeStatus.COMPLETED
    assert "output_a" in bb.deliverables
    assert "output_b" in bb.deliverables
    print("[PASS] 3. Basic DAG execution: a -> b")


# ── Test 4: Parallel execution order ──
execution_order = []


async def mock_execute_tracked(node, blackboard, params):
    execution_order.append(node.id)
    await asyncio.sleep(0.01)
    return StepResult(step_id=node.id, agent_id="a", content=f"done {node.id}")


async def test_parallel_exec():
    global execution_order
    execution_order = []
    wf = WorkflowV2(
        name="test-parallel",
        nodes=[
            WorkflowNode(id="p1", output="o1"),
            WorkflowNode(id="p2", output="o2"),
            WorkflowNode(id="merge", depends_on=["p1", "p2"], output="final"),
        ],
    )
    engine = DAGEngine(wf, mock_execute_tracked)
    bb = BlackboardState(mission_id="t", goal="t")
    state = await engine.run("t", bb)

    assert state.status == "completed"
    merge_idx = execution_order.index("merge")
    assert "p1" in execution_order[:merge_idx]
    assert "p2" in execution_order[:merge_idx]
    print("[PASS] 4. Parallel node execution: [p1,p2] -> merge")


# ── Test 5: Condition node with branching ──
async def test_condition():
    wf = WorkflowV2(
        name="test-cond",
        nodes=[
            WorkflowNode(id="check", type="task", output="check_result", agent="a"),
            WorkflowNode(
                id="branch",
                type="condition",
                expression="check_result == 'urgent'",
                on_true="handle_urgent",
                on_false="handle_normal",
                depends_on=["check"],
            ),
            WorkflowNode(id="handle_urgent", depends_on=["branch"], output="urgent_out"),
            WorkflowNode(id="handle_normal", depends_on=["branch"], output="normal_out"),
        ],
    )

    async def mock_cond(node, bb, params):
        if node.id == "check":
            return StepResult(step_id="check", agent_id="a", content="urgent")
        return StepResult(step_id=node.id, agent_id="a", content=f"handled {node.id}")

    engine = DAGEngine(wf, mock_cond)
    bb = BlackboardState(mission_id="t", goal="t")
    state = await engine.run("t", bb)

    assert state.status == "completed"
    assert state.node_states["handle_urgent"].status == NodeStatus.COMPLETED
    assert state.node_states["handle_normal"].status == NodeStatus.SKIPPED
    print("[PASS] 5. Condition branching: urgent activated, normal skipped")


# ── Test 6: Approval node pauses ──
async def test_approval():
    wf = WorkflowV2(
        name="test-approval",
        nodes=[
            WorkflowNode(id="work", output="work_result", agent="a"),
            WorkflowNode(id="approve", type="approval", depends_on=["work"], output="approval"),
        ],
    )
    engine = DAGEngine(wf, mock_execute)
    bb = BlackboardState(mission_id="t", goal="t")
    state = await engine.run("t", bb)

    assert state.status == "paused", f"Got {state.status}"
    assert state.node_states["approve"].status == NodeStatus.WAITING
    print("[PASS] 6. Approval node pauses execution")


# ── Test 7: Approval resume ──
async def test_approval_resume():
    wf = WorkflowV2(
        name="test-resume",
        nodes=[
            WorkflowNode(id="work", output="work_result", agent="a"),
            WorkflowNode(id="approve", type="approval", depends_on=["work"], output="approval_result"),
            WorkflowNode(id="final", depends_on=["approve"], output="final_out", agent="b"),
        ],
    )
    engine = DAGEngine(wf, mock_execute)
    bb = BlackboardState(mission_id="t", goal="t")
    state = await engine.run("t", bb)
    assert state.status == "paused"

    # Resume after approval
    state2 = await engine.resume_after_approval("approve", True, "Looks good", bb)
    assert state2.node_states["approve"].status == NodeStatus.COMPLETED
    assert state2.node_states["final"].status == NodeStatus.COMPLETED
    assert state2.status == "completed"
    assert "approval_result" in bb.deliverables
    print("[PASS] 7. Approval resume completes remaining nodes")


# ── Test 8: Param rendering ──
async def test_params():
    wf = WorkflowV2(
        name="test-params",
        nodes=[
            WorkflowNode(id="a", instruction="Analyze {{product_name}} in {{market}}", output="r"),
        ],
    )

    async def check_inst(node, bb, params):
        assert "Widget X" in node.instruction, f"Got: {node.instruction}"
        assert "US" in node.instruction
        return StepResult(step_id="a", agent_id="a", content="ok")

    engine = DAGEngine(wf, check_inst)
    bb = BlackboardState(mission_id="t", goal="t")
    state = await engine.run("t", bb, {"product_name": "Widget X", "market": "US"})
    assert state.status == "completed"
    print("[PASS] 8. Parameter template rendering")


# ── Test 9: Cascade skip ──
async def test_cascade_skip():
    wf = WorkflowV2(
        name="test-cascade",
        nodes=[
            WorkflowNode(id="start", type="task", output="start_out", agent="a"),
            WorkflowNode(
                id="cond",
                type="condition",
                expression="start_out == 'go_a'",
                on_true="path_a",
                on_false="path_b",
                depends_on=["start"],
            ),
            WorkflowNode(id="path_a", depends_on=["cond"], output="a_out"),
            WorkflowNode(id="path_a_child", depends_on=["path_a"], output="ac_out"),
            WorkflowNode(id="path_b", depends_on=["cond"], output="b_out"),
        ],
    )

    async def go_a(node, bb, params):
        if node.id == "start":
            return StepResult(step_id="start", agent_id="a", content="go_a")
        return StepResult(step_id=node.id, agent_id="a", content="done")

    engine = DAGEngine(wf, go_a)
    bb = BlackboardState(mission_id="t", goal="t")
    state = await engine.run("t", bb)

    assert state.node_states["path_a"].status == NodeStatus.COMPLETED
    assert state.node_states["path_a_child"].status == NodeStatus.COMPLETED
    assert state.node_states["path_b"].status == NodeStatus.SKIPPED
    print("[PASS] 9. Cascade skip: path_b skipped, path_a chain completed")


# ── Test 10: Execution summary ──
async def test_summary():
    wf = WorkflowV2(
        name="test-summary",
        nodes=[
            WorkflowNode(id="a", output="o1", agent="x"),
            WorkflowNode(id="b", depends_on=["a"], output="o2", agent="y"),
        ],
    )
    engine = DAGEngine(wf, mock_execute)
    bb = BlackboardState(mission_id="t", goal="t")
    await engine.run("t", bb)

    summary = engine.get_execution_summary()
    assert summary["status"] == "completed"
    assert summary["completed"] == 2
    assert summary["total"] == 2
    assert len(summary["nodes"]) == 2
    print("[PASS] 10. Execution summary")


# ── Test 11: Real workflow - ad-campaign.yaml ──
def test_real_workflow():
    with open("profiles/ecommerce/workflows/ad-campaign.yaml", "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    wf_ad = parse_workflow(raw)

    layers_ad = topological_sort(wf_ad)
    assert len(layers_ad) >= 2
    assert "data-pull" in layers_ad[0]
    for layer in layers_ad:
        if "optimization-plan" in layer:
            assert "keyword-expansion" in layer, f"Expected parallel, got {layer}"
            break
    print("[PASS] 11. Real workflow topo sort: ad-campaign parallel detection")


# ── Test 12: Real workflow - inventory-check.yaml ──
def test_inventory_workflow():
    with open("profiles/ecommerce/workflows/inventory-check.yaml", "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    wf = parse_workflow(raw)

    layers = topological_sort(wf)
    # First layer should have both inventory-status and sales-forecast (parallel roots)
    assert "inventory-status" in layers[0]
    assert "sales-forecast" in layers[0]
    print("[PASS] 12. Real workflow: inventory-check parallel roots")


# ── Test 13: Full DAG execution with real workflow ──
async def test_full_dag_real():
    with open("profiles/ecommerce/workflows/ad-campaign.yaml", "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    wf = parse_workflow(raw)

    exec_log = []

    async def log_exec(node, bb, params):
        exec_log.append(node.id)
        await asyncio.sleep(0.01)
        return StepResult(
            step_id=node.id,
            agent_id=node.agent or node.skill,
            content=f"Completed {node.id}",
            tokens_used=50,
        )

    engine = DAGEngine(wf, log_exec)
    bb = BlackboardState(mission_id="t", goal="t")
    state = await engine.run("t", bb)

    assert state.status == "completed"
    assert state.completed_count == state.total_count
    # data-pull must execute before optimization-plan and keyword-expansion
    dp_idx = exec_log.index("data-pull")
    op_idx = exec_log.index("optimization-plan")
    ke_idx = exec_log.index("keyword-expansion")
    ee_idx = exec_log.index("execute-optimization")
    assert dp_idx < op_idx
    assert dp_idx < ke_idx
    assert op_idx < ee_idx
    assert ke_idx < ee_idx
    print("[PASS] 13. Full DAG execution with ad-campaign: order correct")


# ── Test 14: SubWorkflow ──
async def test_sub_workflow():
    child_wf = WorkflowV2(
        name="child-wf",
        nodes=[
            WorkflowNode(id="child-a", output="child_out", agent="ca"),
        ],
    )

    parent_wf = WorkflowV2(
        name="parent-wf",
        nodes=[
            WorkflowNode(id="prep", output="prep_out", agent="a"),
            WorkflowNode(
                id="sub",
                type="sub_workflow",
                workflow_ref="child-wf",
                depends_on=["prep"],
                output="sub_out",
            ),
        ],
    )

    def resolver(name):
        if name == "child-wf":
            return child_wf
        return None

    engine = DAGEngine(parent_wf, mock_execute, resolve_workflow_fn=resolver)
    bb = BlackboardState(mission_id="t", goal="t")
    state = await engine.run("t", bb)

    assert state.status == "completed"
    assert state.node_states["sub"].status == NodeStatus.COMPLETED
    assert "child_out" in bb.deliverables
    print("[PASS] 14. SubWorkflow execution")


# ── Run all ──
def main():
    print("=== Task 2.2 Verification: dag_engine.py ===\n")

    test_topo()
    test_parallel_roots()
    asyncio.run(test_basic_exec())
    asyncio.run(test_parallel_exec())
    asyncio.run(test_condition())
    asyncio.run(test_approval())
    asyncio.run(test_approval_resume())
    asyncio.run(test_params())
    asyncio.run(test_cascade_skip())
    asyncio.run(test_summary())
    test_real_workflow()
    test_inventory_workflow()
    asyncio.run(test_full_dag_real())
    asyncio.run(test_sub_workflow())

    print("\nAll dag_engine tests PASSED!")


if __name__ == "__main__":
    main()
