"""
Minimal SkillLoader stub — V7 不再使用独立 Skill 系统，
保留此文件避免 ConfigLoader 导入失败。
"""

from pathlib import Path


class SkillLoader:
    """V7 stub: Skill 系统已废弃，保留空壳兼容 ConfigLoader。"""

    def __init__(self, skills_dir: Path | str | None = None):
        self._skills: dict = {}

    def get(self, skill_id: str):
        return self._skills.get(skill_id)

    def get_ids(self) -> list[str]:
        return list(self._skills.keys())

    def count(self) -> int:
        return len(self._skills)
