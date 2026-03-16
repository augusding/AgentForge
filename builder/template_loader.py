"""
AgentForge V4 — 行业模板加载器

加载、查询、应用行业模板到 Builder 流程中。

功能:
- 扫描 builder/templates/industries/ 目录加载所有行业模板
- 提供模板元数据查询 API（前端列表展示）
- 将选中模板注入 IntakeData 作为初始值
- 支持模板 + 自定义混合模式
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)


@dataclass
class IndustryTemplate:
    """行业模板元数据 + 内容。"""
    industry_id: str
    name: str
    description: str
    icon: str = ""
    tags: list[str] = field(default_factory=list)

    # 模板内容
    roles: list[dict] = field(default_factory=list)
    workflows: list[dict] = field(default_factory=list)
    skills: list[dict] = field(default_factory=list)
    glossary: dict[str, Any] = field(default_factory=dict)
    test_cases: list[dict] = field(default_factory=list)

    # 原始路径
    template_dir: str = ""


class TemplateLoader:
    """
    行业模板加载器。

    用法:
        loader = TemplateLoader()
        templates = loader.list_templates()          # 前端展示
        tmpl = loader.get_template("ecommerce")      # 获取完整模板
        intake = loader.apply_to_intake(tmpl, intake) # 注入到 IntakeData
    """

    def __init__(self, templates_dir: str | Path | None = None):
        self._templates_dir = Path(templates_dir or "builder/templates/industries")
        self._cache: dict[str, IndustryTemplate] = {}
        self._load_all()

    # ── 公共接口 ────────────────────────────────────────────

    def list_templates(self) -> list[dict]:
        """
        返回所有可用模板的摘要列表（用于前端展示）。

        Returns:
            [{"id", "name", "description", "icon", "tags",
              "role_count", "workflow_count", "skill_count"}]
        """
        result = []
        for tmpl in self._cache.values():
            result.append({
                "id": tmpl.industry_id,
                "name": tmpl.name,
                "description": tmpl.description,
                "icon": tmpl.icon,
                "tags": tmpl.tags,
                "role_count": len(tmpl.roles),
                "workflow_count": len(tmpl.workflows),
                "skill_count": len(tmpl.skills),
            })
        return result

    def get_template(self, industry_id: str) -> IndustryTemplate | None:
        """获取完整模板。"""
        return self._cache.get(industry_id)

    def get_template_detail(self, industry_id: str) -> dict | None:
        """获取模板详情（前端详情页）。"""
        tmpl = self._cache.get(industry_id)
        if not tmpl:
            return None

        return {
            "id": tmpl.industry_id,
            "name": tmpl.name,
            "description": tmpl.description,
            "icon": tmpl.icon,
            "tags": tmpl.tags,
            "roles": tmpl.roles,
            "workflows": tmpl.workflows,
            "skills": tmpl.skills,
            "glossary_count": len(tmpl.glossary) if isinstance(tmpl.glossary, dict) else 0,
            "test_case_count": len(tmpl.test_cases),
        }

    def apply_to_intake(self, template: IndustryTemplate, intake_data: Any) -> Any:
        """
        将模板内容注入到 IntakeData 作为初始值。

        已有值优先，模板仅填充空白字段。

        Args:
            template: 行业模板
            intake_data: IntakeData 实例

        Returns:
            修改后的 IntakeData
        """
        # 注入行业
        if not intake_data.industry:
            intake_data.industry = template.name

        # 注入角色
        if not intake_data.roles:
            intake_data.roles = [
                {
                    "name": r.get("name", ""),
                    "responsibilities": r.get("description", ""),
                    "decision_authority": "",
                    "_template_id": r.get("id", ""),
                    "_squad": r.get("squad", ""),
                    "_avatar_emoji": r.get("avatar_emoji", ""),
                    "_skills": r.get("skills", []),
                }
                for r in template.roles
            ]

        # 注入核心工作流
        if not intake_data.core_workflows:
            intake_data.core_workflows = [
                {
                    "name": w.get("name", ""),
                    "description": w.get("description", ""),
                    "steps": w.get("steps", []),
                    "_template_id": w.get("id", ""),
                    "_trigger_keywords": w.get("trigger_keywords", []),
                }
                for w in template.workflows
            ]

        # 注入术语表
        if not intake_data.glossary:
            if isinstance(template.glossary, dict):
                # 从 glossary 提取简化版 key→definition
                glossary = {}
                for key, val in template.glossary.items():
                    if isinstance(val, dict):
                        glossary[key] = val.get("definition", str(val))
                    elif isinstance(val, list):
                        for item in val:
                            if isinstance(item, dict):
                                term = item.get("term", item.get("name", ""))
                                defn = item.get("definition", "")
                                if term:
                                    glossary[term] = defn
                    else:
                        glossary[key] = str(val)
                intake_data.glossary = glossary

        return intake_data

    def get_test_cases(self, industry_id: str) -> list[dict]:
        """获取模板的测试用例（校准阶段使用）。"""
        tmpl = self._cache.get(industry_id)
        if not tmpl:
            return []
        return tmpl.test_cases

    # ── 内部方法 ────────────────────────────────────────────

    def _load_all(self) -> None:
        """扫描并加载所有行业模板。"""
        if not self._templates_dir.is_dir():
            logger.warning("模板目录不存在: %s", self._templates_dir)
            return

        count = 0
        for entry in sorted(self._templates_dir.iterdir()):
            if not entry.is_dir():
                continue

            manifest_path = entry / "manifest.yaml"
            if not manifest_path.is_file():
                continue

            try:
                tmpl = self._load_template(entry)
                if tmpl:
                    self._cache[tmpl.industry_id] = tmpl
                    count += 1
            except Exception as e:
                logger.warning("加载模板跳过 %s: %s", entry.name, e)

        logger.info("加载 %d 个行业模板", count)

    def _load_template(self, template_dir: Path) -> IndustryTemplate | None:
        """加载单个行业模板。"""
        manifest_path = template_dir / "manifest.yaml"

        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = yaml.safe_load(f) or {}

        industry_id = manifest.get("industry_id", template_dir.name)

        # 加载 glossary
        glossary = {}
        glossary_path = template_dir / "glossary.yaml"
        if glossary_path.is_file():
            with open(glossary_path, "r", encoding="utf-8") as f:
                glossary = yaml.safe_load(f) or {}

        # 加载 test_cases
        test_cases = []
        tc_path = template_dir / "test_cases.yaml"
        if tc_path.is_file():
            with open(tc_path, "r", encoding="utf-8") as f:
                tc_data = yaml.safe_load(f) or {}
                test_cases = tc_data.get("test_cases", [])

        return IndustryTemplate(
            industry_id=industry_id,
            name=manifest.get("name", industry_id),
            description=manifest.get("description", ""),
            icon=manifest.get("icon", ""),
            tags=manifest.get("tags", []),
            roles=manifest.get("roles", []),
            workflows=manifest.get("workflows", []),
            skills=manifest.get("skills", []),
            glossary=glossary,
            test_cases=test_cases,
            template_dir=str(template_dir),
        )
