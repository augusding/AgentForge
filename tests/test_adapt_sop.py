"""Task 2.4 — Hybrid Orchestration Planner Test."""

import sys
import io
import asyncio
import copy

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from core.planner import AutonomousPlanner
from core.models import (
    ForgeConfig, WorkflowV2, WorkflowNode, WorkflowTrigger,
)
from core.config_loader import ConfigLoader


def make_workflow():
    """Create a test workflow."""
    return WorkflowV2(
        name="test-sop",
        nodes=[
            WorkflowNode(id="research", agent="analyst", skill="data_analysis",
                         instruction="Do market research", output="research_report"),
            WorkflowNode(id="draft", agent="writer", skill="listing_optimization",
                         instruction="Write listing draft",
                         depends_on=["research"], output="draft_listing"),
            WorkflowNode(id="review", agent="reviewer", skill="content_writing",
                         instruction="Review and finalize",
                         depends_on=["draft"], output="final_listing"),
        ],
    )


# ── Test 1: Skip node when user provides output ──
def test_skip_provided_output():
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    wf = make_workflow()
    user_ctx = {"research_report": "User already has market research data..."}

    adapted = planner._adapt_sop_plan(wf, "write listing", user_ctx)

    # research node should be removed
    node_ids = [n.id for n in adapted.nodes]
    assert "research" not in node_ids, f"research should be skipped, got {node_ids}"
    assert "draft" in node_ids
    assert "review" in node_ids

    # draft should no longer depend on research
    draft_node = adapted.get_node("draft")
    assert "research" not in draft_node.depends_on

    # Check adaptations metadata
    assert "adaptations" in adapted.metadata
    assert any("skip:research" in a for a in adapted.metadata["adaptations"])
    print("[PASS] 1. Skip node when user provides output")


# ── Test 2: Agent replacement via skill ──
def test_replace_unavailable_agent():
    loader = ConfigLoader("D:\\AgentForge")
    bundle = loader.load_profile("ecommerce")
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg, profile_bundle=bundle)

    # Create workflow with non-existent agent but valid skill
    wf = WorkflowV2(
        name="test-replace",
        nodes=[
            WorkflowNode(id="task1", agent="nonexistent-agent",
                         skill="data_analysis",
                         instruction="Analyze data", output="analysis"),
        ],
    )

    adapted = planner._adapt_sop_plan(wf, "analyze data")
    task1 = adapted.get_node("task1")
    assert task1.agent != "nonexistent-agent", f"Agent should have been replaced, got {task1.agent}"
    print(f"[PASS] 2. Agent replaced: nonexistent-agent → {task1.agent}")


# ── Test 3: Fallback to CEO when no skill match ──
def test_fallback_to_ceo():
    loader = ConfigLoader("D:\\AgentForge")
    bundle = loader.load_profile("ecommerce")
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg, profile_bundle=bundle)

    wf = WorkflowV2(
        name="test-fallback",
        nodes=[
            WorkflowNode(id="task1", agent="ghost-agent",
                         skill="",  # no skill to resolve
                         instruction="Do something", output="result"),
        ],
    )

    adapted = planner._adapt_sop_plan(wf, "do something")
    task1 = adapted.get_node("task1")
    assert task1.agent == "ceo", f"Expected fallback to ceo, got {task1.agent}"
    print("[PASS] 3. Fallback to CEO when no skill match")


# ── Test 4: No changes when everything is valid ──
def test_no_changes():
    loader = ConfigLoader("D:\\AgentForge")
    bundle = loader.load_profile("ecommerce")
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg, profile_bundle=bundle)

    # Use agents that exist in the profile
    wf = WorkflowV2(
        name="test-ok",
        nodes=[
            WorkflowNode(id="task1", agent="ceo",
                         instruction="Do something", output="result"),
        ],
    )

    adapted = planner._adapt_sop_plan(wf, "do something")
    # No adaptations should have been made
    assert not adapted.metadata.get("adaptations", [])
    print("[PASS] 4. No changes when all agents are valid")


# ── Test 5: Multiple skips and dependency cleanup ──
def test_multi_skip():
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    wf = WorkflowV2(
        name="test-multi-skip",
        nodes=[
            WorkflowNode(id="step1", agent="a", output="out1"),
            WorkflowNode(id="step2", agent="b", depends_on=["step1"], output="out2"),
            WorkflowNode(id="step3", agent="c", depends_on=["step1", "step2"], output="out3"),
            WorkflowNode(id="step4", agent="d", depends_on=["step3"], output="out4"),
        ],
    )

    user_ctx = {"out1": "data1", "out2": "data2"}
    adapted = planner._adapt_sop_plan(wf, "test", user_ctx)

    node_ids = [n.id for n in adapted.nodes]
    assert "step1" not in node_ids
    assert "step2" not in node_ids
    assert "step3" in node_ids
    assert "step4" in node_ids

    # step3 should have no dependencies (both were skipped)
    step3 = adapted.get_node("step3")
    assert step3.depends_on == [], f"Expected empty depends_on, got {step3.depends_on}"
    print("[PASS] 5. Multiple skips with dependency cleanup")


# ── Test 6: _adapt_sop_plan preserves original ──
def test_preserves_original():
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg)

    wf = make_workflow()
    original_count = len(wf.nodes)

    adapted = planner._adapt_sop_plan(wf, "test", {"research_report": "data"})

    # Original should be untouched (deep copy)
    assert len(wf.nodes) == original_count
    assert len(adapted.nodes) < original_count
    print("[PASS] 6. Original workflow preserved (deep copy)")


# ── Test 7: Integration — real workflow with adaptations ──
def test_real_workflow_adapt():
    loader = ConfigLoader("D:\\AgentForge")
    bundle = loader.load_profile("ecommerce")
    cfg = ForgeConfig(name="t", version="1", owner="t", language="zh", llm={})
    planner = AutonomousPlanner(forge_config=cfg, profile_bundle=bundle)

    # Get real new-product-listing workflow
    wf = bundle.get_workflow_v2("new-product-listing")
    assert wf is not None

    # Simulate: user already has market research
    user_ctx = {"market_research_report": "Comprehensive market report..."}
    adapted = planner._adapt_sop_plan(wf, "上架新品", user_ctx)

    node_ids = [n.id for n in adapted.nodes]
    assert "market-research" not in node_ids, "market-research should be skipped"
    # listing-draft should still exist but without market-research dependency
    draft = adapted.get_node("listing-draft")
    if draft:
        assert "market-research" not in draft.depends_on
    print(f"[PASS] 7. Real workflow adapted: {len(wf.nodes)} → {len(adapted.nodes)} nodes")


def main():
    print("=== Task 2.4 — Hybrid Orchestration Planner ===\n")

    test_skip_provided_output()
    test_replace_unavailable_agent()
    test_fallback_to_ceo()
    test_no_changes()
    test_multi_skip()
    test_preserves_original()
    test_real_workflow_adapt()

    print("\nAll Hybrid Orchestration tests PASSED!")


if __name__ == "__main__":
    main()
