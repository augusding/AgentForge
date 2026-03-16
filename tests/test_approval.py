"""Task 3.3 verification: core/approval.py — ApprovalManager."""

import sys
import io
import json
import shutil
import tempfile
from pathlib import Path

# Ensure project root is in path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from core.approval import ApprovalManager
from core.models import ApprovalRequest, ApprovalResponse, BlackboardState, WorkflowNode


def _make_temp_dir() -> Path:
    """Create a temporary data directory for testing."""
    return Path(tempfile.mkdtemp(prefix="agentforge_approval_test_"))


# ── Test 1: Create request ──
def test_create_request():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)
        req = mgr.create_request(
            mission_id="m001",
            node_id="approval-1",
            workflow_name="test-wf",
            agent_id="ceo",
            agent_name="老板",
            summary="需要审批合同",
            full_analysis="分析详情...",
            deliverables={"report": "已完成报告"},
        )

        assert req.id.startswith("appr_")
        assert req.mission_id == "m001"
        assert req.node_id == "approval-1"
        assert req.status == "pending"
        assert req.summary == "需要审批合同"
        assert req.deliverables == {"report": "已完成报告"}
        assert req.created_at != ""
        assert req.expires_at != ""

        # Check file was persisted
        json_path = tmp / "approvals" / f"{req.id}.json"
        assert json_path.is_file()

        # Verify JSON content
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        assert data["mission_id"] == "m001"
        assert data["status"] == "pending"

        print("[PASS] 1. create_request creates persistent approval")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 2: List requests ──
def test_list_requests():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)

        # Create 3 requests
        r1 = mgr.create_request(mission_id="m1", node_id="n1", workflow_name="wf1")
        r2 = mgr.create_request(mission_id="m1", node_id="n2", workflow_name="wf1")
        r3 = mgr.create_request(mission_id="m2", node_id="n1", workflow_name="wf2")

        # List all
        all_requests = mgr.list_requests()
        assert len(all_requests) == 3

        # Filter by status
        pending = mgr.list_requests(status="pending")
        assert len(pending) == 3

        approved = mgr.list_requests(status="approved")
        assert len(approved) == 0

        # Filter by mission
        m1_requests = mgr.list_requests(mission_id="m1")
        assert len(m1_requests) == 2

        print("[PASS] 2. list_requests with filters works correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 3: Resolve request (approve) ──
def test_resolve_approve():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)
        req = mgr.create_request(
            mission_id="m1", node_id="n1", workflow_name="wf1",
        )

        resp = mgr.resolve(req.id, "approve", comment="看起来不错")

        assert resp is not None
        assert resp.decision == "approve"
        assert resp.comment == "看起来不错"

        # Check status updated
        updated = mgr.get_request(req.id)
        assert updated.status == "approved"
        assert updated.comment == "看起来不错"
        assert updated.resolved_at != ""

        # Check persisted
        json_path = tmp / "approvals" / f"{req.id}.json"
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        assert data["status"] == "approved"

        print("[PASS] 3. resolve approve works correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 4: Resolve request (reject) ──
def test_resolve_reject():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)
        req = mgr.create_request(
            mission_id="m1", node_id="n1", workflow_name="wf1",
        )

        resp = mgr.resolve(req.id, "reject", comment="数据有误，请重新分析")
        assert resp is not None
        assert resp.decision == "reject"

        updated = mgr.get_request(req.id)
        assert updated.status == "rejected"

        print("[PASS] 4. resolve reject works correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 5: Resolve request (modify) ──
def test_resolve_modify():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)
        req = mgr.create_request(
            mission_id="m1", node_id="n1", workflow_name="wf1",
        )

        resp = mgr.resolve(req.id, "modify", comment="调整金额为200")
        assert resp is not None
        assert resp.decision == "modify"

        updated = mgr.get_request(req.id)
        assert updated.status == "modified"

        print("[PASS] 5. resolve modify works correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 6: Double resolve returns None ──
def test_double_resolve():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)
        req = mgr.create_request(
            mission_id="m1", node_id="n1", workflow_name="wf1",
        )

        # First resolve
        resp1 = mgr.resolve(req.id, "approve")
        assert resp1 is not None

        # Second resolve should return None
        resp2 = mgr.resolve(req.id, "reject")
        assert resp2 is None

        # Status should still be approved
        updated = mgr.get_request(req.id)
        assert updated.status == "approved"

        print("[PASS] 6. double resolve returns None")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 7: Resolve nonexistent returns None ──
def test_resolve_nonexistent():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)
        resp = mgr.resolve("appr_nonexist", "approve")
        assert resp is None
        print("[PASS] 7. resolve nonexistent returns None")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 8: Pending count ──
def test_pending_count():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)

        assert mgr.pending_count() == 0

        r1 = mgr.create_request(mission_id="m1", node_id="n1", workflow_name="wf1")
        r2 = mgr.create_request(mission_id="m1", node_id="n2", workflow_name="wf1")
        assert mgr.pending_count() == 2

        mgr.resolve(r1.id, "approve")
        assert mgr.pending_count() == 1

        mgr.resolve(r2.id, "reject")
        assert mgr.pending_count() == 0

        print("[PASS] 8. pending_count tracks correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 9: Persistence across restarts ──
def test_persistence():
    tmp = _make_temp_dir()
    try:
        # Create manager and add requests
        mgr1 = ApprovalManager(tmp)
        r1 = mgr1.create_request(
            mission_id="m1", node_id="n1", workflow_name="wf1",
            summary="持久化测试", agent_name="测试Agent",
        )
        mgr1.resolve(r1.id, "approve", comment="OK")

        r2 = mgr1.create_request(
            mission_id="m2", node_id="n2", workflow_name="wf2",
            summary="另一个请求",
        )

        # Create new manager (simulating restart)
        mgr2 = ApprovalManager(tmp)

        # Should load all requests from disk
        all_requests = mgr2.list_requests()
        assert len(all_requests) == 2, f"Expected 2, got {len(all_requests)}"

        # Check resolved request
        loaded_r1 = mgr2.get_request(r1.id)
        assert loaded_r1.status == "approved"
        assert loaded_r1.comment == "OK"
        assert loaded_r1.summary == "持久化测试"

        # Check pending request
        loaded_r2 = mgr2.get_request(r2.id)
        assert loaded_r2.status == "pending"
        assert loaded_r2.summary == "另一个请求"

        print("[PASS] 9. persistence across restarts works")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 10: Summarize deliverables ──
def test_summarize_deliverables():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)

        # Create workflow nodes
        nodes = [
            WorkflowNode(id="data", agent="analyst", instruction="拉取数据", output="raw_data"),
            WorkflowNode(id="analyze", agent="analyst", instruction="分析数据",
                        depends_on=["data"], output="analysis"),
            WorkflowNode(id="approval", type="approval", instruction="审批分析结果",
                        depends_on=["data", "analyze"], output="approval_result"),
        ]

        # Create blackboard with deliverables
        bb = BlackboardState(mission_id="m1", goal="test", status="executing")
        bb.deliverables["raw_data"] = {"value": "CSV数据内容...", "author": "analyst", "step_id": "data"}
        bb.deliverables["analysis"] = {"value": "分析报告：趋势向好", "author": "analyst", "step_id": "analyze"}

        summary, analysis, deliverables = ApprovalManager.summarize_deliverables(
            bb, "approval", nodes,
        )

        assert "审批" in summary
        assert len(deliverables) == 2
        assert "raw_data" in deliverables
        assert "analysis" in deliverables
        assert "CSV数据内容" in deliverables["raw_data"]
        assert "分析报告" in deliverables["analysis"]
        assert "analyst" in analysis

        print("[PASS] 10. summarize_deliverables extracts upstream deliverables")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 11: to_frontend_dict ──
def test_frontend_dict():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)
        req = mgr.create_request(
            mission_id="m1",
            node_id="approval-1",
            workflow_name="wf1",
            agent_id="ceo",
            agent_name="老板",
            summary="审批报告",
            deliverables={"report": "内容"},
        )

        frontend_data = mgr.to_frontend_dict(req)

        assert frontend_data["id"] == req.id
        assert frontend_data["mission_id"] == "m1"
        assert frontend_data["step_id"] == "approval-1"
        assert frontend_data["agent_id"] == "ceo"
        assert frontend_data["agent_name"] == "老板"
        assert frontend_data["summary"] == "审批报告"
        assert frontend_data["status"] == "pending"
        assert len(frontend_data["options"]) == 3
        assert frontend_data["deliverables"] == {"report": "内容"}

        # Check options
        option_values = [o["value"] for o in frontend_data["options"]]
        assert "approve" in option_values
        assert "reject" in option_values
        assert "modify" in option_values

        print("[PASS] 11. to_frontend_dict generates correct format")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 12: Engine registration ──
def test_engine_registration():
    tmp = _make_temp_dir()
    try:
        mgr = ApprovalManager(tmp)

        # Mock engine
        class MockEngine:
            pass

        engine = MockEngine()

        mgr.register_engine("m1", engine)
        assert mgr.get_engine("m1") is engine
        assert mgr.get_engine("m2") is None

        mgr.unregister_engine("m1")
        assert mgr.get_engine("m1") is None

        print("[PASS] 12. engine registration/unregistration works")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    print("=== Task 3.3 Verification: core/approval.py ===\n")

    test_create_request()
    test_list_requests()
    test_resolve_approve()
    test_resolve_reject()
    test_resolve_modify()
    test_double_resolve()
    test_resolve_nonexistent()
    test_pending_count()
    test_persistence()
    test_summarize_deliverables()
    test_frontend_dict()
    test_engine_registration()

    print("\nAll approval tests PASSED!")


if __name__ == "__main__":
    main()
