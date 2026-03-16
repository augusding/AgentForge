"""
AgentForge V4 — Skill 加载器

负责从 skills/ 目录加载技能定义，提供查询和匹配接口。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from core.models import SkillDefinition

logger = logging.getLogger(__name__)


class SkillLoader:
    """
    加载和管理 Skill 定义。

    用法:
        loader = SkillLoader(skills_dir)
        loader.load_all()
        skill = loader.get("market_research")
        skills = loader.get_for_tools(["web_search", "data_analysis"])
    """

    def __init__(self, skills_dir: str | Path | None = None):
        self.skills_dir = Path(skills_dir) if skills_dir else None
        self._skills: dict[str, SkillDefinition] = {}

    # ── 加载 ─────────────────────────────────────────────

    def load_all(self) -> int:
        """
        从 skills/ 目录加载所有技能定义。
        返回成功加载的数量。
        """
        if not self.skills_dir or not self.skills_dir.exists():
            logger.warning("Skills 目录不存在: %s", self.skills_dir)
            return 0

        # 优先读 _registry.yaml，按注册表顺序加载
        registry_path = self.skills_dir / "_registry.yaml"
        if registry_path.exists():
            return self._load_from_registry(registry_path)

        # 回退：扫描所有 YAML 文件
        return self._load_from_directory()

    def _load_from_registry(self, registry_path: Path) -> int:
        """按注册表文件加载技能。"""
        with open(registry_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        if not data or "skills" not in data:
            return 0

        count = 0
        for entry in data["skills"]:
            skill_file = entry.get("file", "")
            if not skill_file:
                continue
            path = self.skills_dir / skill_file
            if self._load_single(path):
                count += 1

        logger.info("从注册表加载了 %d 个 Skill 定义", count)
        return count

    def _load_from_directory(self) -> int:
        """扫描目录加载所有技能文件。"""
        count = 0
        for yaml_file in sorted(self.skills_dir.glob("*.yaml")):
            if yaml_file.name.startswith("_"):
                continue
            if self._load_single(yaml_file):
                count += 1

        logger.info("从目录扫描加载了 %d 个 Skill 定义", count)
        return count

    def _load_single(self, path: Path) -> bool:
        """加载单个 Skill YAML 文件。"""
        if not path.exists():
            logger.warning("Skill 文件不存在: %s", path)
            return False

        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f)

            if not raw or not isinstance(raw, dict):
                return False

            skill = SkillDefinition(
                skill_id=raw.get("skill_id", path.stem),
                name=raw.get("name", path.stem),
                description=raw.get("description", ""),
                version=raw.get("version", "1.0"),
                required_tools=raw.get("required_tools", []),
                optional_tools=raw.get("optional_tools", []),
                knowledge=raw.get("knowledge", {}),
                quality_criteria=raw.get("quality_criteria", {}),
                complexity_levels=raw.get("complexity_levels", {}),
            )

            self._skills[skill.skill_id] = skill
            return True

        except Exception as e:
            logger.error("加载 Skill 文件失败 %s: %s", path, e)
            return False

    # ── 查询 ─────────────────────────────────────────────

    def get(self, skill_id: str) -> SkillDefinition | None:
        """按 skill_id 获取技能定义。"""
        return self._skills.get(skill_id)

    def get_all(self) -> list[SkillDefinition]:
        """获取所有已加载的技能定义。"""
        return list(self._skills.values())

    def get_ids(self) -> list[str]:
        """获取所有 skill_id。"""
        return list(self._skills.keys())

    def has(self, skill_id: str) -> bool:
        """检查技能是否已加载。"""
        return skill_id in self._skills

    def count(self) -> int:
        """返回已加载的技能数量。"""
        return len(self._skills)

    # ── 匹配 ─────────────────────────────────────────────

    def get_for_tools(self, tool_names: list[str]) -> list[SkillDefinition]:
        """查找需要指定工具的技能。"""
        results = []
        tool_set = set(tool_names)
        for skill in self._skills.values():
            if set(skill.required_tools) & tool_set:
                results.append(skill)
        return results

    def get_knowledge_for_context(
        self,
        skill_id: str,
        industry: str = "",
        include_learned: bool = True,
    ) -> str:
        """
        获取用于注入 system prompt 的技能知识文本。

        Args:
            skill_id: 技能 ID
            industry: 行业标识（用于选择 domain_hints）
            include_learned: 是否包含 learned_patterns

        Returns:
            格式化的知识文本，可直接注入 prompt
        """
        skill = self.get(skill_id)
        if not skill:
            return ""

        knowledge = skill.knowledge
        parts: list[str] = []

        # 方法论
        methodology = knowledge.get("methodology", "")
        if methodology:
            parts.append(f"## 技能方法论: {skill.name}\n{methodology.strip()}")

        # 交付模板
        output_template = knowledge.get("output_template", "")
        if output_template:
            parts.append(f"## 交付模板\n{output_template.strip()}")

        # 行业特定知识
        domain_hints = knowledge.get("domain_hints", {})
        if industry and industry in domain_hints:
            parts.append(f"## 行业知识 ({industry})\n{domain_hints[industry].strip()}")

        # 学习到的经验模式（由 Phase 4 的 distiller 产生）
        if include_learned:
            learned = knowledge.get("learned_patterns", [])
            if learned:
                lines = [f"## 团队实战经验（从执行中积累）"]
                for pattern in learned:
                    if isinstance(pattern, dict):
                        conf = pattern.get("confidence", 0)
                        text = pattern.get("pattern", "")
                        if conf >= 0.7:
                            lines.append(f"- [高置信] {text}")
                        else:
                            lines.append(f"- [参考] {text}")
                    else:
                        lines.append(f"- {pattern}")
                parts.append("\n".join(lines))

        return "\n\n".join(parts)

    def get_quality_criteria(self, skill_id: str) -> dict:
        """获取技能的质量验收标准。"""
        skill = self.get(skill_id)
        if not skill:
            return {}
        return skill.quality_criteria

    def get_complexity_min_level(self, skill_id: str, complexity: str) -> int:
        """
        根据复杂度要求返回最低技能等级。

        Args:
            skill_id: 技能 ID
            complexity: "basic" | "intermediate" | "advanced"

        Returns:
            最低技能等级 (1-5)
        """
        level_map = {
            "basic": 1,
            "intermediate": 3,
            "advanced": 4,
        }
        return level_map.get(complexity, 1)

    # ── 汇总 ─────────────────────────────────────────────

    def summary(self) -> dict:
        """返回技能库概要。"""
        return {
            "total": self.count(),
            "skills": [
                {
                    "id": s.skill_id,
                    "name": s.name,
                    "tools": s.required_tools,
                }
                for s in self._skills.values()
            ],
        }
