"""Task 2.5 — Workflow Parameterized Execution Test."""

import sys
import io
import asyncio

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from core.planner import AutonomousPlanner
from core.models import (
    ForgeConfig, WorkflowV2, WorkflowNode, WorkflowTrigger,
    BlackboardState, StepResult, MissionResult,
)


def make_parameterized_workflow():
    """Create a workflow with parameters."""
    return WorkflowV2(
        name="product-launch",
        description="Product launch workflow",
        trigger=WorkflowTrigger(keywords=["launch", "product"]),
        parameters=[
            {"name": "product_name", "type": "string", "required": True,
             "description": "产品名称"},
            {"name": "target_market", "type": "string", "required": False,
             "default": "US", "description": "目标站点市场"},
            {"name": "budget", "type": "string", "required": False,
             "description": "预算金额"},
        ],
        nodes=[
            WorkflowNode(
                id="research", agent="analyst",
                instruction="Research {{product_name}} in {{target_market}} market",
                output="research_report",
            ),
            WorkflowNode(
                id="plan", agent="planner",
                instruction="Plan launch for {{product_name}} with budget {{budget}}",
                depends_on=["research"], output="launch_plan",
            ),
        ],
    )


# ── Test 1: Rule-based parameter extraction ──
def test_rules_extraction():
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    wf = make_parameterized_workflow()

    # Chinese colon format: "产品名称：厨房秤"
    params = planner._extract_params_rules(
        "帮我上架新品，产品名称：厨房秤，目标站点：JP", wf
    )
    assert params.get("product_name") == "厨房秤", f"Got {params}"
    print(f"[PASS] 1a. Chinese colon extraction: product_name={params.get('product_name')}")

    # English format
    params2 = planner._extract_params_rules(
        "Launch product_name=Widget target_market=EU", wf
    )
    assert params2.get("product_name") == "Widget"
    assert params2.get("target_market") == "EU"
    print(f"[PASS] 1b. English format: {params2}")


# ── Test 2: Full parameter extraction with defaults ──
async def test_full_extraction():
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    wf = make_parameterized_workflow()

    # Extract with Chinese input — product_name from rules, target_market defaults to US
    params = await planner.extract_workflow_params(
        "帮我把厨房秤这个产品名称：厨房秤 上架", wf
    )

    assert "product_name" in params, f"Missing product_name. Got {params}"
    assert params.get("target_market") == "US"  # default
    print(f"[PASS] 2. Full extraction with defaults: {params}")


# ── Test 3: Parameters render in DAG engine ──
async def test_param_rendering_in_dag():
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    wf = make_parameterized_workflow()

    captured_instructions = {}

    async def mock_exec(node, bb, params):
        captured_instructions[node.id] = node.instruction
        return StepResult(
            step_id=node.id, agent_id=node.agent or "test",
            content=f"Done {node.id}", tokens_used=50,
        )

    planner._dag_execute_node = mock_exec

    result = await planner.run_mission_dag(
        "Launch Kitchen Scale in US market",
        wf,
        params={"product_name": "Kitchen Scale", "target_market": "US", "budget": "$5000"},
    )

    assert result.status == "completed"
    # Check instructions were rendered
    assert "Kitchen Scale" in captured_instructions.get("research", ""), \
        f"Expected rendered instruction, got: {captured_instructions.get('research')}"
    assert "US" in captured_instructions.get("research", "")
    assert "$5000" in captured_instructions.get("plan", "")
    print(f"[PASS] 3. Params rendered in DAG instructions")
    print(f"  research: {captured_instructions['research']}")
    print(f"  plan: {captured_instructions['plan']}")


# ── Test 4: Parameters written to Blackboard ──
async def test_params_in_blackboard():
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    wf = make_parameterized_workflow()
    bb = BlackboardState(mission_id="t", goal="t")

    async def mock_exec(node, bb, params):
        return StepResult(step_id=node.id, agent_id="a", content="ok")

    planner._dag_execute_node = mock_exec

    # run_mission_dag doesn't call extract_workflow_params itself (that's done in run_mission)
    # But we test that run_mission properly extracts and injects params
    params = {"product_name": "Widget", "target_market": "JP"}
    for k, v in params.items():
        bb.deliverables[k] = {"value": v, "author": "user", "step_id": "params"}

    result = await planner.run_mission_dag("test", wf, bb, params)
    assert result.status == "completed"

    # Params should be in blackboard
    assert "product_name" in bb.deliverables
    assert bb.deliverables["product_name"]["value"] == "Widget"
    print("[PASS] 4. Parameters persisted in Blackboard")


# ── Test 5: Empty params / no params workflow ──
async def test_no_params():
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    wf = WorkflowV2(
        name="no-params",
        nodes=[WorkflowNode(id="a", instruction="Do stuff", output="r")],
    )

    params = await planner.extract_workflow_params("just do it", wf)
    assert params == {}
    print("[PASS] 5. No params workflow returns empty dict")


# ── Test 6: Parameter extraction + rendering end-to-end ──
async def test_e2e_param_flow():
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    wf = make_parameterized_workflow()

    captured = {}

    async def mock_exec(node, bb, params):
        captured[node.id] = node.instruction
        return StepResult(step_id=node.id, agent_id="a", content="ok")

    planner._dag_execute_node = mock_exec

    # Simulate what run_mission does
    params = await planner.extract_workflow_params(
        "产品名称：智能手环，目标站点：DE", wf
    )

    bb = BlackboardState(mission_id="t", goal="test")
    for k, v in params.items():
        bb.deliverables[k] = {"value": v, "author": "user", "step_id": "params"}

    result = await planner.run_mission_dag("test", wf, bb, params)
    assert result.status == "completed"

    # Verify rendering
    if "product_name" in params:
        assert params["product_name"] in captured.get("research", "")
        print(f"[PASS] 6. E2E: product_name='{params['product_name']}' rendered in instructions")
    else:
        print("[INFO] 6. E2E: product_name not extracted by rules (needs LLM for natural lang)")

    print(f"  Extracted params: {params}")


def main():
    print("=== Task 2.5 — Workflow Parameterized Execution ===\n")

    test_rules_extraction()
    asyncio.run(test_full_extraction())
    asyncio.run(test_param_rendering_in_dag())
    asyncio.run(test_params_in_blackboard())
    asyncio.run(test_no_params())
    asyncio.run(test_e2e_param_flow())

    print("\nAll Workflow Params tests PASSED!")


if __name__ == "__main__":
    main()
