"""Task 2.2 — Planner DAG Integration Test."""

import sys
import io
import asyncio
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from core.planner import AutonomousPlanner
from core.models import (
    ForgeConfig, BlackboardState, WorkflowV2, WorkflowNode,
    StepResult, MissionResult,
)
from core.dag_engine import NodeStatus


# ── Test 1: run_mission_dag with mock workflow ──
async def test_run_mission_dag():
    wf = WorkflowV2(
        name="test-dag-mission",
        nodes=[
            WorkflowNode(id="research", agent="analyst", skill="data_analysis",
                         instruction="Analyze the market", output="research_report"),
            WorkflowNode(id="draft", agent="writer", skill="listing_optimization",
                         instruction="Write listing based on research",
                         depends_on=["research"], output="draft_listing"),
            WorkflowNode(id="review", agent="reviewer", skill="content_writing",
                         instruction="Review the listing draft",
                         depends_on=["draft"], output="review_result"),
        ],
    )

    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    # Monkey-patch _dag_execute_node to avoid needing real agents
    async def mock_dag_execute(node, bb, params):
        return StepResult(
            step_id=node.id,
            agent_id=node.agent,
            content=f"[{node.agent}] Completed: {node.instruction[:30]}",
            tokens_used=100,
        )

    planner._dag_execute_node = mock_dag_execute

    result = await planner.run_mission_dag("Test DAG mission", wf)

    assert result.status == "completed", f"Got {result.status}"
    assert result.tokens_used == 300  # 3 nodes * 100
    assert len(result.results) == 3
    assert "reviewer" in result.content
    print("[PASS] 1. run_mission_dag completes with correct results")


# ── Test 2: run_mission_dag with parallel nodes ──
async def test_dag_parallel():
    wf = WorkflowV2(
        name="test-parallel-dag",
        nodes=[
            WorkflowNode(id="data-pull", agent="analyst",
                         instruction="Pull data", output="raw_data"),
            WorkflowNode(id="optimize", agent="optimizer",
                         instruction="Optimize ads",
                         depends_on=["data-pull"], output="opt_plan"),
            WorkflowNode(id="keywords", agent="specialist",
                         instruction="Expand keywords",
                         depends_on=["data-pull"], output="new_kw"),
            WorkflowNode(id="execute", agent="optimizer",
                         instruction="Execute changes",
                         depends_on=["optimize", "keywords"], output="exec_result"),
        ],
    )

    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    exec_order = []

    async def mock_exec(node, bb, params):
        exec_order.append(node.id)
        await asyncio.sleep(0.01)
        return StepResult(
            step_id=node.id, agent_id=node.agent,
            content=f"Done {node.id}", tokens_used=50,
        )

    planner._dag_execute_node = mock_exec

    result = await planner.run_mission_dag("Test parallel", wf)
    assert result.status == "completed"

    # data-pull before optimize and keywords
    dp = exec_order.index("data-pull")
    opt = exec_order.index("optimize")
    kw = exec_order.index("keywords")
    exe = exec_order.index("execute")
    assert dp < opt and dp < kw
    assert opt < exe and kw < exe
    print("[PASS] 2. DAG parallel execution order correct")


# ── Test 3: run_mission_dag with approval (paused) ──
async def test_dag_approval():
    wf = WorkflowV2(
        name="test-approval",
        nodes=[
            WorkflowNode(id="work", agent="a", instruction="Do work", output="work_out"),
            WorkflowNode(id="approve", type="approval", agent="ceo",
                         instruction="Approve work",
                         depends_on=["work"], output="approval"),
            WorkflowNode(id="final", agent="b", instruction="Finalize",
                         depends_on=["approve"], output="final_out"),
        ],
    )

    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    async def mock_exec(node, bb, params):
        return StepResult(
            step_id=node.id, agent_id=node.agent,
            content=f"Done {node.id}", tokens_used=50,
        )

    planner._dag_execute_node = mock_exec
    result = await planner.run_mission_dag("Test approval", wf)

    assert result.status == "paused", f"Got {result.status}"
    print("[PASS] 3. DAG with approval returns paused status")


# ── Test 4: run_mission_stream_dag ──
async def test_stream_dag():
    wf = WorkflowV2(
        name="test-stream",
        nodes=[
            WorkflowNode(id="a", agent="x", instruction="Do A", output="out_a"),
            WorkflowNode(id="b", agent="y", instruction="Do B",
                         depends_on=["a"], output="out_b"),
        ],
    )

    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    async def mock_exec(node, bb, params):
        return StepResult(
            step_id=node.id, agent_id=node.agent,
            content=f"Result of {node.id}", tokens_used=75,
        )

    planner._dag_execute_node = mock_exec

    events = []
    async for event in planner.run_mission_stream_dag("Test stream", wf):
        events.append(event)

    event_types = [e["event"] for e in events]
    assert "dag_plan" in event_types, f"Missing dag_plan. Got: {event_types}"
    assert "dag_node_start" in event_types
    assert "dag_node_done" in event_types
    assert "done" in event_types

    # Check dag_plan event
    plan_ev = next(e for e in events if e["event"] == "dag_plan")
    assert plan_ev["workflow"] == "test-stream"
    assert plan_ev["total"] == 2

    # Check done event
    done_ev = next(e for e in events if e["event"] == "done")
    assert done_ev["tokens_used"] == 150  # 2 * 75
    assert "dag_summary" in done_ev

    print("[PASS] 4. run_mission_stream_dag yields correct event sequence")


# ── Test 5: run_mission routes to DAG ──
async def test_run_mission_routes_dag():
    """Test that run_mission() delegates to run_mission_dag when plan.source == 'dag'."""
    from core.config_loader import ConfigLoader

    loader = ConfigLoader("D:\\AgentForge")
    bundle = loader.load_profile("ecommerce")
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})

    planner = AutonomousPlanner(forge_config=cfg, profile_bundle=bundle)

    dag_called = False

    original_run_dag = planner.run_mission_dag

    async def mock_run_dag(goal, wf, bb=None, params=None):
        nonlocal dag_called
        dag_called = True
        return MissionResult(
            mission_id="test",
            status="completed",
            content="DAG executed",
            tokens_used=500,
        )

    planner.run_mission_dag = mock_run_dag

    # Chinese instruction that matches V2 workflow
    result = await planner.run_mission(goal="帮我把新品上架")
    assert dag_called, "run_mission should have routed to run_mission_dag"
    assert result.status == "completed"
    assert result.content == "DAG executed"
    print("[PASS] 5. run_mission() routes to DAG for V2 workflow match")


# ── Test 6: Condition branching in DAG via planner ──
async def test_dag_condition():
    wf = WorkflowV2(
        name="test-condition",
        nodes=[
            WorkflowNode(id="classify", agent="cs", instruction="Classify issue",
                         output="classification"),
            WorkflowNode(id="check-type", type="condition",
                         expression="classification.type in ['logistics']",
                         on_true="logistics-action",
                         on_false="standard-action",
                         depends_on=["classify"]),
            WorkflowNode(id="logistics-action", agent="logistics",
                         instruction="Handle logistics",
                         depends_on=["check-type"], output="logistics_result"),
            WorkflowNode(id="standard-action", agent="cs",
                         instruction="Standard response",
                         depends_on=["check-type"], output="standard_result"),
        ],
    )

    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    async def mock_exec(node, bb, params):
        if node.id == "classify":
            import json
            return StepResult(
                step_id=node.id, agent_id="cs",
                content=json.dumps({"type": "logistics", "detail": "delayed"}),
            )
        return StepResult(
            step_id=node.id, agent_id=node.agent,
            content=f"Handled {node.id}",
        )

    planner._dag_execute_node = mock_exec
    result = await planner.run_mission_dag("Test condition", wf)

    assert result.status == "completed"
    # Check trace for node statuses
    dag_summary = result.trace[0]
    nodes_by_id = {n["id"]: n for n in dag_summary["nodes"]}
    assert nodes_by_id["logistics-action"]["status"] == "completed"
    assert nodes_by_id["standard-action"]["status"] == "skipped"
    print("[PASS] 6. DAG condition branching works through planner")


def main():
    print("=== Task 2.2 — Planner DAG Integration ===\n")

    asyncio.run(test_run_mission_dag())
    asyncio.run(test_dag_parallel())
    asyncio.run(test_dag_approval())
    asyncio.run(test_stream_dag())
    asyncio.run(test_run_mission_routes_dag())
    asyncio.run(test_dag_condition())

    print("\nAll Planner DAG integration tests PASSED!")


if __name__ == "__main__":
    main()
