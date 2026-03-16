"""Task 3.4 verification: builder/template_loader.py — TemplateLoader."""

import sys
import io
import shutil
import tempfile
from pathlib import Path

# Ensure project root is in path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import yaml
from builder.template_loader import TemplateLoader, IndustryTemplate


# ── helpers ──

def _make_temp_templates(industries: list[dict]) -> Path:
    """Create temp directory with mock industry templates."""
    tmp = Path(tempfile.mkdtemp(prefix="agentforge_tmpl_test_"))
    for ind in industries:
        ind_dir = tmp / ind["id"]
        ind_dir.mkdir(parents=True)

        # manifest.yaml
        manifest = {
            "industry_id": ind["id"],
            "name": ind["name"],
            "description": ind.get("description", f"Desc for {ind['id']}"),
            "icon": ind.get("icon", "🏢"),
            "tags": ind.get("tags", []),
            "roles": ind.get("roles", []),
            "workflows": ind.get("workflows", []),
            "skills": ind.get("skills", []),
        }
        with open(ind_dir / "manifest.yaml", "w", encoding="utf-8") as f:
            yaml.dump(manifest, f, allow_unicode=True)

        # glossary.yaml (optional)
        if "glossary" in ind:
            with open(ind_dir / "glossary.yaml", "w", encoding="utf-8") as f:
                yaml.dump(ind["glossary"], f, allow_unicode=True)

        # test_cases.yaml (optional)
        if "test_cases" in ind:
            with open(ind_dir / "test_cases.yaml", "w", encoding="utf-8") as f:
                yaml.dump({"test_cases": ind["test_cases"]}, f, allow_unicode=True)

    return tmp


MOCK_INDUSTRIES = [
    {
        "id": "test-ecom",
        "name": "测试电商",
        "description": "测试电商模板",
        "icon": "🛒",
        "tags": ["电商", "测试"],
        "roles": [
            {"id": "boss", "name": "老板", "description": "负责决策", "squad": "leadership", "avatar_emoji": "👔"},
            {"id": "analyst", "name": "分析师", "description": "数据分析", "squad": "data", "avatar_emoji": "📊"},
            {"id": "cs", "name": "客服", "description": "客户服务", "squad": "support", "avatar_emoji": "🎧"},
        ],
        "workflows": [
            {"id": "wf1", "name": "新品上架", "description": "完整上架流程", "steps": 4, "trigger_keywords": ["新品"]},
            {"id": "wf2", "name": "客诉处理", "description": "客诉标准流程", "steps": 3, "trigger_keywords": ["投诉"]},
        ],
        "skills": [
            {"id": "s1", "name": "数据分析", "description": "销售数据分析"},
            {"id": "s2", "name": "客户服务", "description": "客户沟通"},
        ],
        "glossary": {
            "glossary": [
                {"term": "SKU", "definition": "库存单位"},
                {"term": "ACOS", "definition": "广告销售成本比"},
            ]
        },
        "test_cases": [
            {
                "case_id": "tc-001",
                "name": "新品上架测试",
                "workflow": "wf1",
                "input": {"user_message": "上架新品"},
            },
            {
                "case_id": "tc-002",
                "name": "客诉处理测试",
                "workflow": "wf2",
                "input": {"user_message": "处理投诉"},
            },
        ],
    },
    {
        "id": "test-saas",
        "name": "测试SaaS",
        "description": "测试SaaS模板",
        "icon": "☁️",
        "tags": ["SaaS", "B2B"],
        "roles": [
            {"id": "pm", "name": "产品经理", "description": "产品管理"},
        ],
        "workflows": [
            {"id": "onboard", "name": "客户入驻", "description": "新客入驻流程", "steps": 3},
        ],
        "skills": [
            {"id": "product_mgmt", "name": "产品管理", "description": "需求分析与优先级管理"},
        ],
    },
]


# ── Test 1: Load templates from directory ──
def test_load_templates():
    tmp = _make_temp_templates(MOCK_INDUSTRIES)
    try:
        loader = TemplateLoader(tmp)
        templates = loader.list_templates()
        assert len(templates) == 2, f"Expected 2 templates, got {len(templates)}"

        ids = {t["id"] for t in templates}
        assert "test-ecom" in ids
        assert "test-saas" in ids

        print("[PASS] 1. load_templates finds all templates")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 2: List templates returns correct summary ──
def test_list_templates_summary():
    tmp = _make_temp_templates(MOCK_INDUSTRIES)
    try:
        loader = TemplateLoader(tmp)
        templates = loader.list_templates()

        ecom = next(t for t in templates if t["id"] == "test-ecom")
        assert ecom["name"] == "测试电商"
        assert ecom["icon"] == "🛒"
        assert ecom["role_count"] == 3
        assert ecom["workflow_count"] == 2
        assert ecom["skill_count"] == 2
        assert "电商" in ecom["tags"]

        saas = next(t for t in templates if t["id"] == "test-saas")
        assert saas["role_count"] == 1
        assert saas["workflow_count"] == 1
        assert saas["skill_count"] == 1

        print("[PASS] 2. list_templates returns correct summaries")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 3: Get template by ID ──
def test_get_template():
    tmp = _make_temp_templates(MOCK_INDUSTRIES)
    try:
        loader = TemplateLoader(tmp)

        tmpl = loader.get_template("test-ecom")
        assert tmpl is not None
        assert isinstance(tmpl, IndustryTemplate)
        assert tmpl.industry_id == "test-ecom"
        assert tmpl.name == "测试电商"
        assert len(tmpl.roles) == 3
        assert len(tmpl.workflows) == 2
        assert len(tmpl.skills) == 2

        # Nonexistent
        assert loader.get_template("nonexistent") is None

        print("[PASS] 3. get_template returns correct template or None")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 4: Get template detail ──
def test_get_template_detail():
    tmp = _make_temp_templates(MOCK_INDUSTRIES)
    try:
        loader = TemplateLoader(tmp)

        detail = loader.get_template_detail("test-ecom")
        assert detail is not None
        assert detail["id"] == "test-ecom"
        assert len(detail["roles"]) == 3
        assert len(detail["workflows"]) == 2
        assert len(detail["skills"]) == 2
        assert detail["glossary_count"] > 0
        assert detail["test_case_count"] == 2

        assert loader.get_template_detail("nonexistent") is None

        print("[PASS] 4. get_template_detail returns full detail")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 5: Glossary loading ──
def test_glossary_loading():
    tmp = _make_temp_templates(MOCK_INDUSTRIES)
    try:
        loader = TemplateLoader(tmp)

        tmpl = loader.get_template("test-ecom")
        assert tmpl is not None
        assert isinstance(tmpl.glossary, dict)
        assert len(tmpl.glossary) > 0

        # SaaS has no glossary
        saas = loader.get_template("test-saas")
        assert saas is not None
        assert isinstance(saas.glossary, dict)
        assert len(saas.glossary) == 0

        print("[PASS] 5. glossary loaded correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 6: Test cases loading ──
def test_test_cases_loading():
    tmp = _make_temp_templates(MOCK_INDUSTRIES)
    try:
        loader = TemplateLoader(tmp)

        cases = loader.get_test_cases("test-ecom")
        assert len(cases) == 2
        assert cases[0]["case_id"] == "tc-001"
        assert cases[1]["case_id"] == "tc-002"

        # SaaS has no test cases
        assert loader.get_test_cases("test-saas") == []

        # Nonexistent template
        assert loader.get_test_cases("nonexistent") == []

        print("[PASS] 6. test_cases loaded correctly")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 7: Apply to intake (mock IntakeData) ──
def test_apply_to_intake():
    tmp = _make_temp_templates(MOCK_INDUSTRIES)
    try:
        loader = TemplateLoader(tmp)
        tmpl = loader.get_template("test-ecom")

        # Mock IntakeData
        class MockIntakeData:
            def __init__(self):
                self.industry = ""
                self.roles = []
                self.core_workflows = []
                self.glossary = {}

        intake = MockIntakeData()
        result = loader.apply_to_intake(tmpl, intake)

        # Industry should be filled
        assert result.industry == "测试电商"

        # Roles should be populated
        assert len(result.roles) == 3
        assert result.roles[0]["name"] == "老板"
        assert result.roles[1]["name"] == "分析师"
        assert result.roles[2]["name"] == "客服"
        assert result.roles[0]["_template_id"] == "boss"

        # Workflows should be populated
        assert len(result.core_workflows) == 2
        assert result.core_workflows[0]["name"] == "新品上架"

        # Glossary should be populated
        assert len(result.glossary) > 0

        print("[PASS] 7. apply_to_intake fills empty IntakeData")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 8: Apply to intake preserves existing values ──
def test_apply_preserves_existing():
    tmp = _make_temp_templates(MOCK_INDUSTRIES)
    try:
        loader = TemplateLoader(tmp)
        tmpl = loader.get_template("test-ecom")

        class MockIntakeData:
            def __init__(self):
                self.industry = "自定义行业"
                self.roles = [{"name": "我的角色", "responsibilities": "啥都干"}]
                self.core_workflows = [{"name": "我的流程"}]
                self.glossary = {"MY_TERM": "我的术语"}

        intake = MockIntakeData()
        result = loader.apply_to_intake(tmpl, intake)

        # All values should be preserved (template NOT overwritten)
        assert result.industry == "自定义行业"
        assert len(result.roles) == 1
        assert result.roles[0]["name"] == "我的角色"
        assert len(result.core_workflows) == 1
        assert result.core_workflows[0]["name"] == "我的流程"
        assert result.glossary == {"MY_TERM": "我的术语"}

        print("[PASS] 8. apply_to_intake preserves existing values")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 9: Empty directory ──
def test_empty_directory():
    tmp = Path(tempfile.mkdtemp(prefix="agentforge_tmpl_empty_"))
    try:
        loader = TemplateLoader(tmp)
        assert loader.list_templates() == []
        assert loader.get_template("anything") is None

        print("[PASS] 9. empty directory returns empty results")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── Test 10: Nonexistent directory ──
def test_nonexistent_directory():
    loader = TemplateLoader("/nonexistent/path/templates")
    assert loader.list_templates() == []

    print("[PASS] 10. nonexistent directory handled gracefully")


# ── Test 11: Load real templates ──
def test_load_real_templates():
    """Verify the actual industry templates in builder/templates/industries/."""
    real_dir = Path(__file__).resolve().parent.parent / "builder" / "templates" / "industries"
    if not real_dir.is_dir():
        print("[SKIP] 11. real templates directory not found")
        return

    loader = TemplateLoader(real_dir)
    templates = loader.list_templates()

    expected_ids = {"ecommerce", "domestic-ecommerce", "saas", "content-media"}
    actual_ids = {t["id"] for t in templates}

    assert expected_ids.issubset(actual_ids), f"Missing templates: {expected_ids - actual_ids}"

    # Verify each template has required content
    for tid in expected_ids:
        tmpl = loader.get_template(tid)
        assert tmpl is not None, f"Template '{tid}' not found"
        assert len(tmpl.roles) >= 5, f"Template '{tid}' has {len(tmpl.roles)} roles (expected >= 5)"
        assert len(tmpl.workflows) >= 3, f"Template '{tid}' has {len(tmpl.workflows)} workflows (expected >= 3)"
        assert len(tmpl.skills) >= 5, f"Template '{tid}' has {len(tmpl.skills)} skills (expected >= 5)"
        assert tmpl.name, f"Template '{tid}' missing name"
        assert tmpl.description, f"Template '{tid}' missing description"
        assert tmpl.icon, f"Template '{tid}' missing icon"

    # Verify test cases exist for each
    for tid in expected_ids:
        cases = loader.get_test_cases(tid)
        assert len(cases) >= 3, f"Template '{tid}' has {len(cases)} test cases (expected >= 3)"

    print(f"[PASS] 11. all {len(expected_ids)} real templates load correctly")


# ── Test 12: Template detail fields for real templates ──
def test_real_template_details():
    """Verify detail structure of real templates."""
    real_dir = Path(__file__).resolve().parent.parent / "builder" / "templates" / "industries"
    if not real_dir.is_dir():
        print("[SKIP] 12. real templates directory not found")
        return

    loader = TemplateLoader(real_dir)

    detail = loader.get_template_detail("ecommerce")
    assert detail is not None

    # Required fields
    for field in ["id", "name", "description", "icon", "tags", "roles", "workflows", "skills"]:
        assert field in detail, f"Missing field '{field}' in detail"

    # Role structure
    for role in detail["roles"]:
        assert "name" in role, f"Role missing 'name': {role}"
        assert "description" in role, f"Role missing 'description': {role}"

    # Workflow structure
    for wf in detail["workflows"]:
        assert "name" in wf, f"Workflow missing 'name': {wf}"
        assert "description" in wf, f"Workflow missing 'description': {wf}"

    print("[PASS] 12. real template details have correct structure")


def main():
    print("=== Task 3.4 Verification: builder/template_loader.py ===\n")

    test_load_templates()
    test_list_templates_summary()
    test_get_template()
    test_get_template_detail()
    test_glossary_loading()
    test_test_cases_loading()
    test_apply_to_intake()
    test_apply_preserves_existing()
    test_empty_directory()
    test_nonexistent_directory()
    test_load_real_templates()
    test_real_template_details()

    print("\nAll template loader tests PASSED!")


if __name__ == "__main__":
    main()
