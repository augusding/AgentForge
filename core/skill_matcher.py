"""
V22 — Skill 匹配器

根据用户消息匹配最佳 Skill，返回策略文本供 PromptAssembler 注入。
匹配流程：加载岗位可用 Skill → 关键词匹配 → 按分数排序 → 返回 top N。
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


class SkillMatcher:
    """Skill 匹配器。"""

    def __init__(self, memory_store: Any):
        self._store = memory_store

    async def match(
        self,
        message: str,
        position_id: str,
        org_id: str = "",
        top_k: int = 2,
    ) -> list[dict]:
        """
        匹配用户消息到可用 Skill。

        Returns:
            按匹配分数降序排列的 Skill 列表（最多 top_k 个），
            每个包含完整字段 + score。
        """
        if not message or not message.strip():
            return []

        # 1. 加载该岗位所有可用 Skill
        try:
            skills = await self._store.get_skills_for_position(position_id, org_id)
        except Exception as e:
            logger.debug("Skill 加载失败: %s", e)
            return []

        if not skills:
            return []

        msg_lower = message.lower()
        scored: list[tuple[dict, float]] = []

        for skill in skills:
            # 只匹配 active 状态
            if skill.get("status") != "active":
                continue

            score = 0.0
            triggers = skill.get("trigger_patterns", "[]")
            if isinstance(triggers, str):
                try:
                    triggers = json.loads(triggers)
                except (json.JSONDecodeError, TypeError):
                    triggers = []

            for trigger in triggers:
                trigger_lower = trigger.lower().strip()
                if not trigger_lower:
                    continue
                if trigger_lower in msg_lower:
                    score += 1.0  # 完整匹配
                elif any(word in msg_lower for word in trigger_lower.split()):
                    score += 0.3  # 部分词匹配

            if score > 0:
                skill_copy = dict(skill)
                skill_copy["score"] = score
                scored.append((skill_copy, score))

        # 按分数降序排序
        scored.sort(key=lambda x: x[1], reverse=True)

        results = [s[0] for s in scored[:top_k]]

        if results:
            names = ", ".join(s.get("display_name", s.get("name", "")) for s in results)
            logger.info("Skill 匹配: message='%s' → %s", message[:30], names)

        return results
