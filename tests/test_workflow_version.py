"""Task 2.6 verification: workflow_version.py."""

import sys
import io
import shutil
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from core.workflow_version import WorkflowVersionManager, VersionInfo, ChangelogEntry
from core.models import WorkflowV2, WorkflowNode, WorkflowTrigger
from core.workflow_schema import parse_workflow, workflow_to_dict

import yaml


def _make_temp_profile() -> Path:
    """Create a temporary profile directory for testing."""
    tmp = Path(tempfile.mkdtemp(prefix="agentforge_test_"))
    (tmp / "workflows").mkdir(parents=True)
    (tmp / "workflow_versions").mkdir(parents=True)
    return tmp


def _write_workflow_yaml(path: Path, name: str, version: str, desc: str = ""):
    """Write a minimal workflow YAML for testing."""
    data = {
        "name": name,
        "version": version,
        "description": desc,
        "nodes": [
            {"id": "step1", "agent": "a", "instruction": "Do stuff", "output": "out1"},
        ],
    }
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True, default_flow_style=False)


# ── Test 1: list_versions with no workflows ──
def test_list_empty():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)
        versions = mgr.list_versions("nonexistent")
        assert versions == [], f"Expected empty, got {versions}"
        print("[PASS] 1. list_versions returns empty for nonexistent workflow")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 2: list_versions with active version only ──
def test_list_active_only():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)
        _write_workflow_yaml(tmp / "workflows" / "my-wf.yaml", "my-wf", "2.0", "Active version")

        versions = mgr.list_versions("my-wf")
        assert len(versions) == 1
        assert versions[0].version == "2.0"
        assert versions[0].is_active is True
        assert versions[0].description == "Active version"
        print("[PASS] 2. list_versions returns active version")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 3: list_versions with active + archived ──
def test_list_with_archived():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)
        # Active version
        _write_workflow_yaml(tmp / "workflows" / "my-wf.yaml", "my-wf", "3.0")
        # Archived versions
        ver_dir = tmp / "workflow_versions" / "my-wf"
        ver_dir.mkdir(parents=True, exist_ok=True)
        _write_workflow_yaml(ver_dir / "1.0.yaml", "my-wf", "1.0")
        _write_workflow_yaml(ver_dir / "2.0.yaml", "my-wf", "2.0")

        versions = mgr.list_versions("my-wf")
        assert len(versions) == 3, f"Expected 3 versions, got {len(versions)}"
        # First should be active
        assert versions[0].is_active is True
        assert versions[0].version == "3.0"
        # Archived sorted reverse
        assert not versions[1].is_active
        assert not versions[2].is_active
        archived_versions = {v.version for v in versions[1:]}
        assert "1.0" in archived_versions and "2.0" in archived_versions
        print("[PASS] 3. list_versions returns active + archived versions")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 4: get_version ──
def test_get_version():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)
        # Active version 3.0
        _write_workflow_yaml(tmp / "workflows" / "my-wf.yaml", "my-wf", "3.0")
        # Archived version 1.0
        ver_dir = tmp / "workflow_versions" / "my-wf"
        ver_dir.mkdir(parents=True, exist_ok=True)
        _write_workflow_yaml(ver_dir / "1.0.yaml", "my-wf", "1.0")

        # Get active (no version specified)
        wf = mgr.get_version("my-wf")
        assert wf is not None
        assert wf.version == "3.0"

        # Get specific version
        wf_old = mgr.get_version("my-wf", "1.0")
        assert wf_old is not None
        assert wf_old.version == "1.0"

        # Get active version by number
        wf_active = mgr.get_version("my-wf", "3.0")
        assert wf_active is not None
        assert wf_active.version == "3.0"

        # Get nonexistent version
        wf_none = mgr.get_version("my-wf", "99.0")
        assert wf_none is None

        print("[PASS] 4. get_version retrieves correct versions")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 5: save_new_version (first version) ──
def test_save_first():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)
        wf = WorkflowV2(
            name="new-wf",
            version="1.0",
            description="First version",
            nodes=[
                WorkflowNode(id="s1", agent="a", instruction="Do X", output="o1"),
            ],
        )

        ver = mgr.save_new_version(wf, description="Initial creation")
        assert ver == "1.0"

        # Check file was written
        active_path = tmp / "workflows" / "new-wf.yaml"
        assert active_path.is_file()

        # Verify content
        loaded = mgr.get_version("new-wf")
        assert loaded is not None
        assert loaded.name == "new-wf"
        assert loaded.version == "1.0"

        # Check changelog
        changelog = mgr.get_changelog("new-wf")
        assert len(changelog) == 1
        assert changelog[0].version == "1.0"
        assert changelog[0].action == "update"
        assert changelog[0].description == "Initial creation"

        print("[PASS] 5. save_new_version creates first version correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 6: save_new_version (upgrade archives old) ──
def test_save_upgrade():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)

        # Save v1
        wf1 = WorkflowV2(
            name="my-wf", version="1.0",
            nodes=[WorkflowNode(id="s1", agent="a", instruction="V1", output="o1")],
        )
        mgr.save_new_version(wf1, description="V1 initial")

        # Save v2 (should archive v1)
        wf2 = WorkflowV2(
            name="my-wf", version="2.0",
            nodes=[
                WorkflowNode(id="s1", agent="a", instruction="V2 step1", output="o1"),
                WorkflowNode(id="s2", agent="b", instruction="V2 step2",
                             depends_on=["s1"], output="o2"),
            ],
        )
        mgr.save_new_version(wf2, description="V2 upgrade", changes=["Added step2", "Updated step1"])

        # Active should be v2
        active = mgr.get_version("my-wf")
        assert active.version == "2.0"

        # v1 should be archived
        archived = mgr.get_version("my-wf", "1.0")
        assert archived is not None
        assert archived.version == "1.0"

        # Check archived file exists
        archive_path = tmp / "workflow_versions" / "my-wf" / "1.0.yaml"
        assert archive_path.is_file()

        # Changelog should have 2 entries (newest first)
        changelog = mgr.get_changelog("my-wf")
        assert len(changelog) == 2
        assert changelog[0].version == "2.0"
        assert changelog[0].changes == ["Added step2", "Updated step1"]
        assert changelog[1].version == "1.0"

        print("[PASS] 6. save_new_version archives old version on upgrade")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 7: rollback ──
def test_rollback():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)

        # Create v1 and v2
        wf1 = WorkflowV2(
            name="my-wf", version="1.0",
            nodes=[WorkflowNode(id="s1", agent="a", instruction="V1 only", output="o1")],
        )
        mgr.save_new_version(wf1, description="V1")

        wf2 = WorkflowV2(
            name="my-wf", version="2.0",
            nodes=[WorkflowNode(id="s1", agent="a", instruction="V2 updated", output="o1")],
        )
        mgr.save_new_version(wf2, description="V2")

        # Active should be v2
        assert mgr.get_version("my-wf").version == "2.0"

        # Rollback to v1
        ok = mgr.rollback("my-wf", "1.0")
        assert ok is True

        # Active should now be v1
        active = mgr.get_version("my-wf")
        assert active.version == "1.0"
        assert active.nodes[0].instruction == "V1 only"

        # Changelog should show rollback
        changelog = mgr.get_changelog("my-wf")
        assert changelog[0].action == "rollback"
        assert changelog[0].version == "1.0"

        print("[PASS] 7. rollback restores archived version")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 8: rollback to nonexistent version ──
def test_rollback_nonexistent():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)
        _write_workflow_yaml(tmp / "workflows" / "my-wf.yaml", "my-wf", "1.0")

        ok = mgr.rollback("my-wf", "99.0")
        assert ok is False
        print("[PASS] 8. rollback returns False for nonexistent version")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 9: archive_version ──
def test_archive():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)
        _write_workflow_yaml(tmp / "workflows" / "my-wf.yaml", "my-wf", "2.5")

        ok = mgr.archive_version("my-wf")
        assert ok is True

        # Check archived file
        archive_path = tmp / "workflow_versions" / "my-wf" / "2.5.yaml"
        assert archive_path.is_file()

        # Changelog should record archive
        changelog = mgr.get_changelog("my-wf")
        assert len(changelog) == 1
        assert changelog[0].action == "archive"
        assert changelog[0].version == "2.5"

        print("[PASS] 9. archive_version copies active to versions dir")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 10: get_changelog empty ──
def test_changelog_empty():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)
        changelog = mgr.get_changelog("nonexistent")
        assert changelog == []
        print("[PASS] 10. get_changelog returns empty for no changelog")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 11: Full lifecycle ──
def test_full_lifecycle():
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)

        # 1. Create v1.0
        wf1 = WorkflowV2(
            name="campaign", version="1.0", description="Initial campaign",
            nodes=[WorkflowNode(id="data", agent="analyst", instruction="Pull data", output="raw")],
        )
        mgr.save_new_version(wf1, description="Initial")

        # 2. Upgrade to v2.0
        wf2 = WorkflowV2(
            name="campaign", version="2.0", description="Enhanced campaign",
            nodes=[
                WorkflowNode(id="data", agent="analyst", instruction="Pull data v2", output="raw"),
                WorkflowNode(id="optimize", agent="optimizer", instruction="Optimize",
                             depends_on=["data"], output="plan"),
            ],
        )
        mgr.save_new_version(wf2, description="Added optimizer", changes=["New optimize node"])

        # 3. Upgrade to v3.0
        wf3 = WorkflowV2(
            name="campaign", version="3.0", description="Full campaign",
            nodes=[
                WorkflowNode(id="data", agent="analyst", instruction="Pull data v3", output="raw"),
                WorkflowNode(id="optimize", agent="optimizer", instruction="Optimize v2",
                             depends_on=["data"], output="plan"),
                WorkflowNode(id="execute", agent="executor", instruction="Execute",
                             depends_on=["optimize"], output="result"),
            ],
        )
        mgr.save_new_version(wf3, description="Added executor")

        # 4. Check state
        versions = mgr.list_versions("campaign")
        assert len(versions) == 3  # active v3.0 + archived v1.0, v2.0
        assert versions[0].version == "3.0"
        assert versions[0].is_active

        # 5. Rollback to v1.0
        mgr.rollback("campaign", "1.0")
        active = mgr.get_version("campaign")
        assert active.version == "1.0"
        assert len(active.nodes) == 1

        # 6. Upgrade to v4.0 from v1.0
        wf4 = WorkflowV2(
            name="campaign", version="4.0", description="Fresh start",
            nodes=[WorkflowNode(id="all-in-one", agent="ai", instruction="Do everything", output="final")],
        )
        mgr.save_new_version(wf4, description="V4 fresh start")

        # 7. Verify full changelog
        changelog = mgr.get_changelog("campaign")
        assert len(changelog) == 5  # v1 create, v2 upgrade, v3 upgrade, v1 rollback, v4 upgrade
        assert changelog[0].version == "4.0"
        assert changelog[0].action == "update"

        # 8. All versions accessible
        for v in ["1.0", "2.0", "3.0"]:
            wf = mgr.get_version("campaign", v)
            assert wf is not None, f"Version {v} should be accessible"

        print("[PASS] 11. Full lifecycle: create -> upgrade -> rollback -> upgrade")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 12: Integration with real workflow ──
def test_real_workflow_versioning():
    """Test versioning with a real workflow from the profiles directory."""
    tmp = _make_temp_profile()
    try:
        mgr = WorkflowVersionManager(tmp)

        # Load real workflow
        real_path = Path("profiles/ecommerce/workflows/ad-campaign.yaml")
        if not real_path.is_file():
            print("[SKIP] 12. Real workflow not found, skipping")
            return

        with open(real_path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)

        wf = parse_workflow(raw)

        # Save as v1.0
        mgr.save_new_version(wf, description="Imported from ecommerce profile")

        # Verify
        loaded = mgr.get_version(wf.name)
        assert loaded is not None
        assert loaded.name == wf.name
        assert len(loaded.nodes) == len(wf.nodes)

        # Modify and save as v2.0
        wf.version = "2.0"
        wf.description = "Updated version"
        mgr.save_new_version(wf, description="Updated", changes=["Version bump"])

        # Check both versions exist
        versions = mgr.list_versions(wf.name)
        assert len(versions) >= 2

        print("[PASS] 12. Real workflow versioning works correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    print("=== Task 2.6 Verification: workflow_version.py ===\n")

    test_list_empty()
    test_list_active_only()
    test_list_with_archived()
    test_get_version()
    test_save_first()
    test_save_upgrade()
    test_rollback()
    test_rollback_nonexistent()
    test_archive()
    test_changelog_empty()
    test_full_lifecycle()
    test_real_workflow_versioning()

    print("\nAll workflow_version tests PASSED!")


if __name__ == "__main__":
    main()
