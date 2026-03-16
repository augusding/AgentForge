"""Task 3.5 verification: Workflow natural language editing enhancements in ConfigAgent."""

import sys
import io
import shutil
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import asyncio
import yaml
from core.config_agent import ConfigAgent, ConfigIntent


def _make_profile(workflows: dict[str, dict]) -> Path:
    """Create a temporary profile with workflow files."""
    tmp = Path(tempfile.mkdtemp(prefix="agentforge_wf_nlp_"))
    wf_dir = tmp / "workflows"
    wf_dir.mkdir(parents=True)
    agents_dir = tmp / "agents"
    agents_dir.mkdir(parents=True)

    for name, wf_data in workflows.items():
        with open(wf_dir / f"{name}.yaml", "w", encoding="utf-8") as f:
            yaml.dump(wf_data, f, allow_unicode=True)

    return tmp


SAMPLE_WORKFLOW = {
    "name": "ad-campaign",
    "version": "2.0",
    "description": "广告诊断与优化流程",
    "nodes": [
        {"id": "data-pull", "agent": "analyst", "instruction": "拉取广告数据", "output": "ad_data", "depends_on": []},
        {"id": "analysis", "agent": "analyst", "instruction": "分析广告效果", "output": "analysis_result", "depends_on": ["data-pull"]},
        {"id": "optimize", "agent": "ad-optimizer", "instruction": "制定优化方案", "output": "optimization_plan", "depends_on": ["analysis"]},
        {"id": "ceo-approval", "type": "approval", "agent": "ceo", "instruction": "审批优化方案", "output": "approval", "depends_on": ["optimize"]},
    ],
}


# ── Test 1: Intent classification for workflow ──
def test_classify_workflow_intent():
    tmp = _make_profile({"ad-campaign": SAMPLE_WORKFLOW})
    try:
        agent = ConfigAgent(tmp)

        # Workflow-related instructions should classify as MODIFY_WORKFLOW
        assert agent._classify_intent('在「analysis」后面加一个「seo-check」步骤') == ConfigIntent.MODIFY_WORKFLOW
        assert agent._classify_intent('删掉「optimize」节点') == ConfigIntent.MODIFY_WORKFLOW
        assert agent._classify_intent('把「analysis」和「optimize」改成并行') == ConfigIntent.MODIFY_WORKFLOW
        assert agent._classify_intent('工作流中添加一个新步骤') == ConfigIntent.MODIFY_WORKFLOW

        print("[PASS] 1. workflow intent classification works")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 2: Add node after existing node ──
def test_add_node():
    tmp = _make_profile({"ad-campaign": SAMPLE_WORKFLOW})
    try:
        agent = ConfigAgent(tmp)
        changes = asyncio.run(agent._analyze_workflow_change(
            '在「analysis」后面加一个「seo-check」步骤'
        ))

        # Should have at least 2 changes: add node + update dependency + dag preview
        actual_changes = [c for c in changes if c.change_type != "preview"]
        assert len(actual_changes) >= 2, f"Expected >= 2 changes, got {len(actual_changes)}"

        # First change: append new node
        add_change = actual_changes[0]
        assert add_change.change_type == "append"
        assert add_change.new_value["id"] == "seo-check"
        assert add_change.new_value["depends_on"] == ["analysis"]

        # Second change: update optimize's dependency
        dep_change = actual_changes[1]
        assert dep_change.change_type == "update"
        assert "seo-check" in dep_change.new_value

        print("[PASS] 2. add node generates correct changes")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 3: Delete node with dependency repair ──
def test_delete_node():
    tmp = _make_profile({"ad-campaign": SAMPLE_WORKFLOW})
    try:
        agent = ConfigAgent(tmp)
        changes = asyncio.run(agent._analyze_workflow_change(
            '删掉「analysis」步骤'
        ))

        actual_changes = [c for c in changes if c.change_type != "preview"]
        assert len(actual_changes) >= 2, f"Expected >= 2 changes, got {len(actual_changes)}"

        # First: delete
        del_change = actual_changes[0]
        assert del_change.change_type == "delete"
        assert del_change.old_value == "analysis"

        # Second: repair optimize's dependency (was analysis → now data-pull)
        repair_change = actual_changes[1]
        assert repair_change.change_type == "update"
        assert "data-pull" in repair_change.new_value
        assert "analysis" not in repair_change.new_value

        print("[PASS] 3. delete node repairs downstream dependencies")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 4: Make nodes parallel (A→B serial to A||B parallel) ──
def test_make_parallel():
    tmp = _make_profile({"ad-campaign": SAMPLE_WORKFLOW})
    try:
        agent = ConfigAgent(tmp)
        changes = asyncio.run(agent._analyze_workflow_change(
            '把「analysis」和「optimize」改成并行'
        ))

        actual_changes = [c for c in changes if c.change_type != "preview"]
        assert len(actual_changes) >= 1, f"Expected >= 1 changes, got {len(actual_changes)}"

        # optimize should no longer depend on analysis
        found_parallel = False
        for c in actual_changes:
            if c.change_type == "update" and "depends_on" in str(c.target_path):
                # optimize's depends_on should be changed
                if "optimize" in str(c.target_path):
                    assert "analysis" not in c.new_value
                    assert "data-pull" in c.new_value
                    found_parallel = True

        assert found_parallel, "Expected dependency change for parallel"
        print("[PASS] 4. make nodes parallel updates dependencies correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 5: Change executor ──
def test_change_executor():
    tmp = _make_profile({"ad-campaign": SAMPLE_WORKFLOW})
    try:
        agent = ConfigAgent(tmp)
        changes = asyncio.run(agent._analyze_workflow_change(
            '把「optimize」的执行者改成 analyst'
        ))

        assert len(changes) >= 1
        change = changes[0]
        assert change.change_type == "update"
        assert change.new_value == "analyst"
        assert "optimize" in str(change.target_path)
        assert change.old_value == "ad-optimizer"

        print("[PASS] 5. change executor works correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 6: DAG preview generation ──
def test_dag_preview():
    tmp = _make_profile({"ad-campaign": SAMPLE_WORKFLOW})
    try:
        agent = ConfigAgent(tmp)
        changes = asyncio.run(agent._analyze_workflow_change(
            '在「analysis」后面加一个「seo-check」步骤'
        ))

        # Find DAG preview
        previews = [c for c in changes if c.change_type == "preview"]
        assert len(previews) == 1, f"Expected 1 preview, got {len(previews)}"

        preview = previews[0]
        before = str(preview.old_value)
        after = str(preview.new_value)

        # Before should contain original nodes
        assert "data-pull" in before
        assert "analysis" in before
        assert "optimize" in before
        assert "ceo-approval" in before

        # After should contain new node
        assert "seo-check" in after
        assert "data-pull" in after

        print("[PASS] 6. DAG preview shows before/after")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 7: DAG text rendering ──
def test_dag_text_rendering():
    nodes = [
        {"id": "A", "agent": "analyst", "depends_on": []},
        {"id": "B", "agent": "writer", "depends_on": ["A"]},
        {"id": "C", "agent": "reviewer", "depends_on": ["A"]},
        {"id": "D", "agent": "ceo", "depends_on": ["B", "C"]},
    ]

    text = ConfigAgent._render_dag_text(nodes)

    # A is root
    assert "A" in text
    # B and C should be on same layer (both depend on A)
    assert "B" in text
    assert "C" in text
    # D depends on both
    assert "D" in text
    # Should have arrows
    assert "↓" in text

    # Empty
    assert ConfigAgent._render_dag_text([]) == "(空工作流)"

    print("[PASS] 7. DAG text rendering produces layered output")


# ── Test 8: simulate_changes ──
def test_simulate_changes():
    from core.config_agent import ConfigChange

    nodes = [
        {"id": "A", "agent": "analyst", "depends_on": []},
        {"id": "B", "agent": "writer", "depends_on": ["A"]},
    ]

    # Test append
    changes = [ConfigChange(
        target_file="workflows/test.yaml",
        target_path=["nodes"],
        change_type="append",
        new_value={"id": "C", "agent": "reviewer", "depends_on": ["B"]},
    )]
    result = ConfigAgent._simulate_changes(nodes, changes, "workflows/test.yaml")
    assert len(result) == 3
    assert result[2]["id"] == "C"

    # Test delete
    changes = [ConfigChange(
        target_file="workflows/test.yaml",
        target_path=["nodes", "B"],
        change_type="delete",
        old_value="B",
    )]
    result = ConfigAgent._simulate_changes(nodes, changes, "workflows/test.yaml")
    assert len(result) == 1
    assert result[0]["id"] == "A"

    # Test update field
    changes = [ConfigChange(
        target_file="workflows/test.yaml",
        target_path=["nodes", "B", "agent"],
        change_type="update",
        new_value="reviewer",
    )]
    result = ConfigAgent._simulate_changes(nodes, changes, "workflows/test.yaml")
    assert len(result) == 2
    assert result[1]["agent"] == "reviewer"

    print("[PASS] 8. simulate_changes correctly applies operations")


# ── Test 9: format_preview with DAG ──
def test_format_preview_with_dag():
    from core.config_agent import ConfigChange, ConfigChangePreview

    changes = [
        ConfigChange(
            target_file="workflows/test.yaml",
            target_path=["nodes"],
            change_type="append",
            new_value={"id": "C"},
            description="添加节点 C",
        ),
        ConfigChange(
            target_file="workflows/test.yaml",
            target_path=["__dag_preview__"],
            change_type="preview",
            old_value="  [A]\n  ↓\n  [B]",
            new_value="  [A]\n  ↓\n  [B]\n  ↓\n  [C]",
            description="工作流结构预览",
        ),
    ]

    preview = ConfigChangePreview(
        instruction="test",
        intent="modify_workflow",
        changes=changes,
        confidence=0.8,
    )

    text = ConfigAgent.format_preview(preview)
    assert "添加节点 C" in text
    assert "变更前" in text
    assert "变更后" in text
    assert "[A]" in text
    assert "[C]" in text

    print("[PASS] 9. format_preview includes DAG visualization")


# ── Test 10: _make_nodes_parallel (already parallel) ──
def test_already_parallel():
    tmp = _make_profile({})
    try:
        agent = ConfigAgent(tmp)
        nodes = [
            {"id": "A", "agent": "analyst", "depends_on": []},
            {"id": "B", "agent": "writer", "depends_on": ["A"]},
            {"id": "C", "agent": "reviewer", "depends_on": ["A"]},
        ]

        changes = agent._make_nodes_parallel(nodes, "B", "C", "workflows/test.yaml")
        # B and C both depend on A, no direct dependency → already parallel info
        info_changes = [c for c in changes if c.change_type == "preview"]
        assert len(info_changes) >= 1
        assert "没有串行依赖" in info_changes[0].description or "没有直接依赖" in str(info_changes[0].new_value)

        print("[PASS] 10. already parallel nodes detected correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 11: _infer_agent_for_node ──
def test_infer_agent():
    tmp = _make_profile({})
    try:
        agent = ConfigAgent(tmp)

        assert agent._infer_agent_for_node("法务审核") == "ceo"
        assert agent._infer_agent_for_node("数据分析") == "analyst"
        assert agent._infer_agent_for_node("文案撰写") == "content"
        assert agent._infer_agent_for_node("seo-check") == "listing-specialist"
        assert agent._infer_agent_for_node("广告投放") == "ad-optimizer"
        assert agent._infer_agent_for_node("物流跟踪") == "logistics"
        assert agent._infer_agent_for_node("unknown-task") == "ceo"  # default

        print("[PASS] 11. agent inference from node ID works")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 12: _identify_target_workflow ──
def test_identify_workflow():
    tmp = _make_profile({"ad-campaign": SAMPLE_WORKFLOW})
    try:
        agent = ConfigAgent(tmp)

        assert agent._identify_target_workflow("广告流程里加个步骤") == "ad-campaign"
        assert agent._identify_target_workflow("投放工作流的节点") == "ad-campaign"
        # Direct file name match
        assert agent._identify_target_workflow("修改ad-campaign的步骤") == "ad-campaign"

        print("[PASS] 12. workflow identification works")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    print("=== Task 3.5 Verification: Workflow NL Editing ===\n")

    test_classify_workflow_intent()
    test_add_node()
    test_delete_node()
    test_make_parallel()
    test_change_executor()
    test_dag_preview()
    test_dag_text_rendering()
    test_simulate_changes()
    test_format_preview_with_dag()
    test_already_parallel()
    test_infer_agent()
    test_identify_workflow()

    print("\nAll workflow NL editing tests PASSED!")


if __name__ == "__main__":
    main()
