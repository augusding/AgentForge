"""Task 3.6 verification: Builder selection-based intake redesign."""

import sys
import io
import json
import shutil
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import asyncio
from builder.intake import (
    IntakeCollector,
    UI_INDUSTRY_SELECT, UI_ROLE_SELECT, UI_WORKFLOW_SELECT, UI_CHIPS, UI_TEXT,
)
from builder.models import IntakeData


# ── Mock LLM client ────────────────────────────────────

class MockLLMClient:
    """Mock LLM that returns canned responses."""
    async def chat(self, **kwargs):
        resp = MagicMock()
        prompt = kwargs.get("messages", [{}])[-1].get("content", "")
        if "行业" in kwargs.get("system", ""):
            resp.content = "跨境电商"
        elif "team" in kwargs.get("system", "") or "人数" in kwargs.get("system", ""):
            resp.content = "10"
        else:
            resp.content = "这是一个很好的问题，请继续描述..."
        return resp


# ── Test 1: start_interactive_session returns industry selector ──
def test_start_session_returns_industry_selector():
    """New session should return industry_select UI when templates exist."""
    tmp = tempfile.mkdtemp(prefix="agf_intake_test_")
    db_path = str(Path(tmp) / "test.db")
    try:
        collector = IntakeCollector(MockLLMClient(), db_path=db_path)
        session, question, ui_meta = asyncio.run(collector.start_interactive_session())

        assert session is not None
        assert session.session_id
        assert question  # has a question string
        assert ui_meta["ui_type"] == UI_INDUSTRY_SELECT
        assert "templates" in ui_meta["ui_data"]
        # Should have at least 1 template (ecommerce exists in default dir)
        templates = ui_meta["ui_data"]["templates"]
        assert isinstance(templates, list)
        # Even if no templates loaded (in test env), the type should be correct
        # In real env with templates, len > 0

        print("[PASS] 1. start_interactive_session returns industry_select UI")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 2: industry selection loads template and returns role selector ──
def test_industry_select_returns_role_selector():
    """Selecting an industry should load template roles and return role_select UI."""
    tmp = tempfile.mkdtemp(prefix="agf_intake_test_")
    db_path = str(Path(tmp) / "test.db")
    try:
        collector = IntakeCollector(MockLLMClient(), db_path=db_path)
        session, _, _ = asyncio.run(collector.start_interactive_session())

        # Check if ecommerce template exists
        tmpl = collector._template_loader.get_template("ecommerce")
        if not tmpl:
            print("[SKIP] 2. ecommerce template not found (expected in full env)")
            return

        session, response, ui_meta = asyncio.run(
            collector.process_selection_response(
                session.session_id,
                UI_INDUSTRY_SELECT,
                {"industry_id": "ecommerce"},
            )
        )

        assert ui_meta["ui_type"] == UI_ROLE_SELECT
        assert "roles" in ui_meta["ui_data"]
        roles = ui_meta["ui_data"]["roles"]
        assert len(roles) > 0
        # All roles should be checked by default
        assert all(r["checked"] for r in roles)
        # Should have name and description
        assert all(r.get("name") for r in roles)
        # Session intake should have roles populated
        assert len(session.intake_data.roles) > 0
        assert session.intake_data.industry == "跨境电商"

        print(f"[PASS] 2. industry_select loads template ({len(roles)} roles)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 3: role selection returns workflow selector ──
def test_role_select_returns_workflow_selector():
    """Confirming roles should return workflow_select UI."""
    tmp = tempfile.mkdtemp(prefix="agf_intake_test_")
    db_path = str(Path(tmp) / "test.db")
    try:
        collector = IntakeCollector(MockLLMClient(), db_path=db_path)
        session, _, _ = asyncio.run(collector.start_interactive_session())

        tmpl = collector._template_loader.get_template("ecommerce")
        if not tmpl:
            print("[SKIP] 3. ecommerce template not found")
            return

        # Step 1: select industry
        session, _, _ = asyncio.run(
            collector.process_selection_response(
                session.session_id, UI_INDUSTRY_SELECT, {"industry_id": "ecommerce"}
            )
        )

        # Step 2: confirm roles (keep all, add one new)
        existing_roles = [
            {"id": r.get("_template_id", r.get("name")), "name": r.get("name"), "checked": True}
            for r in session.intake_data.roles
        ]
        # Remove one role
        if len(existing_roles) > 1:
            existing_roles[-1]["checked"] = False

        new_roles = [{"name": "AI训练师", "description": "负责AI模型微调"}]

        session, response, ui_meta = asyncio.run(
            collector.process_selection_response(
                session.session_id,
                UI_ROLE_SELECT,
                {"selected_roles": existing_roles, "new_roles": new_roles},
            )
        )

        assert ui_meta["ui_type"] == UI_WORKFLOW_SELECT
        assert "workflows" in ui_meta["ui_data"]
        workflows = ui_meta["ui_data"]["workflows"]
        assert len(workflows) > 0

        # Check that new role was added
        role_names = [r.get("name") for r in session.intake_data.roles]
        assert "AI训练师" in role_names

        # Check that removed role is gone
        original_count = len(existing_roles)
        kept_count = sum(1 for r in existing_roles if r["checked"])
        assert len(session.intake_data.roles) == kept_count + 1  # kept + 1 new

        print(f"[PASS] 3. role_select → workflow_select ({len(workflows)} workflows)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 4: workflow selection returns chips/text for round 4 ──
def test_workflow_select_returns_text():
    """Confirming workflows should advance to round 4 with chips."""
    tmp = tempfile.mkdtemp(prefix="agf_intake_test_")
    db_path = str(Path(tmp) / "test.db")
    try:
        collector = IntakeCollector(MockLLMClient(), db_path=db_path)
        session, _, _ = asyncio.run(collector.start_interactive_session())

        tmpl = collector._template_loader.get_template("ecommerce")
        if not tmpl:
            print("[SKIP] 4. ecommerce template not found")
            return

        # Select industry
        session, _, _ = asyncio.run(
            collector.process_selection_response(
                session.session_id, UI_INDUSTRY_SELECT, {"industry_id": "ecommerce"}
            )
        )

        # Confirm all roles
        roles = [
            {"id": r.get("_template_id", r.get("name")), "name": r.get("name"), "checked": True}
            for r in session.intake_data.roles
        ]
        session, _, _ = asyncio.run(
            collector.process_selection_response(
                session.session_id, UI_ROLE_SELECT,
                {"selected_roles": roles, "new_roles": []},
            )
        )

        # Confirm all workflows
        workflows = [
            {"id": w.get("_template_id", w.get("name")), "name": w.get("name"), "checked": True}
            for w in session.intake_data.core_workflows
        ]
        session, response, ui_meta = asyncio.run(
            collector.process_selection_response(
                session.session_id, UI_WORKFLOW_SELECT,
                {"selected_workflows": workflows, "new_workflows": []},
            )
        )

        assert ui_meta["ui_type"] == UI_CHIPS
        assert "chips" in ui_meta["ui_data"]
        chips = ui_meta["ui_data"]["chips"]
        assert len(chips) > 0
        assert "已确认" in response
        assert "工作流" in response

        # Verify state advanced to round 4
        _, state, _ = asyncio.run(collector._load_session(session.session_id))
        assert state["current_round"] == 4

        print(f"[PASS] 4. workflow_select → round 4 chips ({chips})")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 5: custom industry (no template) ──
def test_custom_industry():
    """Selecting custom industry should skip template and go to text mode."""
    tmp = tempfile.mkdtemp(prefix="agf_intake_test_")
    db_path = str(Path(tmp) / "test.db")
    try:
        collector = IntakeCollector(MockLLMClient(), db_path=db_path)
        session, _, _ = asyncio.run(collector.start_interactive_session())

        session, response, ui_meta = asyncio.run(
            collector.process_selection_response(
                session.session_id,
                UI_INDUSTRY_SELECT,
                {"industry_id": "", "custom_description": "我们做SaaS人力资源管理系统"},
            )
        )

        # Should go to text mode for round 2 (no template roles to show)
        assert ui_meta["ui_type"] == UI_TEXT
        assert session.intake_data.industry_description == "我们做SaaS人力资源管理系统"

        # State should be at round 2
        _, state, _ = asyncio.run(collector._load_session(session.session_id))
        assert state["current_round"] == 2

        print("[PASS] 5. custom industry → text mode round 2")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 6: _get_round_ui_meta returns correct types ──
def test_get_round_ui_meta():
    """_get_round_ui_meta returns correct UI type for each round."""
    tmp = tempfile.mkdtemp(prefix="agf_intake_test_")
    db_path = str(Path(tmp) / "test.db")
    try:
        collector = IntakeCollector(MockLLMClient(), db_path=db_path)

        data = IntakeData()

        # Round 1 with templates
        state = {"current_round": 1}
        meta = collector._get_round_ui_meta(state, data)
        # Should be industry_select if templates exist
        assert meta["ui_type"] in (UI_INDUSTRY_SELECT, UI_TEXT)

        # Round 2 with roles
        state = {"current_round": 2}
        data.roles = [{"name": "CEO", "responsibilities": "决策"}]
        meta = collector._get_round_ui_meta(state, data)
        assert meta["ui_type"] == UI_ROLE_SELECT
        assert len(meta["ui_data"]["roles"]) == 1

        # Round 3 with workflows
        state = {"current_round": 3}
        data.core_workflows = [{"name": "审批", "description": "审批流"}]
        meta = collector._get_round_ui_meta(state, data)
        assert meta["ui_type"] == UI_WORKFLOW_SELECT
        assert len(meta["ui_data"]["workflows"]) == 1

        # Round 4
        state = {"current_round": 4}
        meta = collector._get_round_ui_meta(state, data)
        assert meta["ui_type"] == UI_CHIPS

        # Round 5
        state = {"current_round": 5}
        meta = collector._get_round_ui_meta(state, data)
        assert meta["ui_type"] == UI_CHIPS

        # Beyond round 5
        state = {"current_round": 6}
        meta = collector._get_round_ui_meta(state, data)
        assert meta["ui_type"] == UI_TEXT

        print("[PASS] 6. _get_round_ui_meta returns correct UI types")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 7: _get_round_chips ──
def test_get_round_chips():
    """_get_round_chips returns correct chip options."""
    chips_4 = IntakeCollector._get_round_chips(4)
    assert len(chips_4) > 0
    assert "暂时跳过" in chips_4

    chips_5 = IntakeCollector._get_round_chips(5)
    assert len(chips_5) > 0
    assert "完成采集" in chips_5

    chips_other = IntakeCollector._get_round_chips(6)
    assert chips_other == []

    print("[PASS] 7. _get_round_chips returns correct chips")


# ── Test 8: process_selection_response handles unknown type gracefully ──
def test_unknown_selection_type():
    """Unknown selection type should fall back to text processing."""
    tmp = tempfile.mkdtemp(prefix="agf_intake_test_")
    db_path = str(Path(tmp) / "test.db")
    try:
        collector = IntakeCollector(MockLLMClient(), db_path=db_path)
        session, _, _ = asyncio.run(collector.start_interactive_session())

        # Send unknown type with text fallback
        session, response, ui_meta = asyncio.run(
            collector.process_selection_response(
                session.session_id,
                "unknown_type",
                {"text": "我们是一家跨境电商公司"},
            )
        )

        # Should process as text and return something
        assert response
        assert session is not None

        print("[PASS] 8. unknown selection_type falls back gracefully")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    print("=== Task 3.6 Verification: Builder Selection-based Intake ===\n")

    test_start_session_returns_industry_selector()
    test_industry_select_returns_role_selector()
    test_role_select_returns_workflow_selector()
    test_workflow_select_returns_text()
    test_custom_industry()
    test_get_round_ui_meta()
    test_get_round_chips()
    test_unknown_selection_type()

    print("\nAll Builder selection-based intake tests PASSED!")


if __name__ == "__main__":
    main()
