"""
AgentForge V4 — Skill Proficiency Tracker

追踪每个 Agent 在每个 Skill 上的执行表现，
基于滑动窗口评估自动升降级，并记录里程碑事件。

触发: 每次 Plan-Act-Reflect 循环的步骤完成后自动调用
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING

import aiosqlite

if TYPE_CHECKING:
    from core.models import AgentConfig
    from core.skill_loader import SkillLoader

logger = logging.getLogger(__name__)

# ── 建表 SQL ────────────────────────────────────────────

CREATE_SKILL_RECORDS_SQL = """
CREATE TABLE IF NOT EXISTS skill_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    quality_score REAL NOT NULL,
    duration REAL NOT NULL DEFAULT 0.0,
    token_cost INTEGER NOT NULL DEFAULT 0,
    mission_id TEXT NOT NULL DEFAULT '',
    step_id TEXT NOT NULL DEFAULT '',
    level_at_time INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
)
"""

CREATE_SKILL_RECORDS_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_sr_agent_skill ON skill_records(agent_id, skill_id)",
    "CREATE INDEX IF NOT EXISTS idx_sr_created ON skill_records(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_sr_mission ON skill_records(mission_id)",
]


class SkillTracker:
    """
    技能熟练度追踪器。

    核心逻辑:
        - 每步执行完毕记录 (agent_id, skill_id, quality_score, duration, token_cost)
        - 滑动窗口评估（最近 WINDOW_SIZE 次）:
            平均分 >= LEVEL_UP_THRESHOLD  且 level < MAX_LEVEL → 升级
            平均分 <  LEVEL_DOWN_THRESHOLD 且 level > MIN_LEVEL → 降级
        - 升降级事件返回给调用方，由调用方记录到 memory

    用法:
        tracker = SkillTracker("data/memories.db")
        await tracker.init()
        change = await tracker.record_execution(
            "analyst", "data_analysis", quality_score=8.5,
            duration=12.3, token_cost=1500, mission_id="m_001",
        )
        if change:
            print(f"Level change: {change}")
    """

    LEVEL_UP_THRESHOLD = 8.0
    LEVEL_DOWN_THRESHOLD = 4.0
    WINDOW_SIZE = 10
    MAX_LEVEL = 5
    MIN_LEVEL = 1

    def __init__(self, db_path: str = "data/memories.db"):
        self.db_path = db_path
        self._initialized = False

    async def init(self) -> None:
        """建表（若不存在）。"""
        if self._initialized:
            return
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(CREATE_SKILL_RECORDS_SQL)
            for sql in CREATE_SKILL_RECORDS_INDEX_SQL:
                await db.execute(sql)
            await db.commit()
        self._initialized = True
        logger.debug("SkillTracker 初始化完成: %s", self.db_path)

    # ── 记录执行 ──────────────────────────────────────────

    async def record_execution(
        self,
        agent_id: str,
        skill_id: str,
        quality_score: float,
        duration: float = 0.0,
        token_cost: int = 0,
        mission_id: str = "",
        step_id: str = "",
        current_level: int = 1,
    ) -> dict | None:
        """
        记录一次技能执行并检查升降级。

        Args:
            agent_id: Agent ID
            skill_id: 技能 ID
            quality_score: 质量评分（0-10）
            duration: 执行耗时（秒）
            token_cost: Token 消耗
            mission_id: 任务 ID
            step_id: 步骤 ID
            current_level: 当前技能等级（由调用方传入）

        Returns:
            升降级 dict 或 None:
            {"agent_id", "skill_id", "old_level", "new_level", "direction", "avg_score"}
        """
        now = datetime.now().isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO skill_records
                   (agent_id, skill_id, quality_score, duration,
                    token_cost, mission_id, step_id, level_at_time, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (agent_id, skill_id, quality_score, duration,
                 token_cost, mission_id, step_id, current_level, now),
            )
            await db.commit()

        # 检查升降级
        return await self._check_level_change(agent_id, skill_id, current_level)

    # ── 升降级评估 ────────────────────────────────────────

    async def _check_level_change(
        self,
        agent_id: str,
        skill_id: str,
        current_level: int,
    ) -> dict | None:
        """
        基于最近 WINDOW_SIZE 次记录评估升降级。

        Returns:
            {"agent_id", "skill_id", "old_level", "new_level", "direction", "avg_score"}
            或 None（无变化 / 记录不足）
        """
        scores = await self._get_recent_scores(agent_id, skill_id, self.WINDOW_SIZE)
        if len(scores) < self.WINDOW_SIZE:
            return None  # 记录不足，不做评估

        avg = sum(scores) / len(scores)

        # 升级
        if avg >= self.LEVEL_UP_THRESHOLD and current_level < self.MAX_LEVEL:
            new_level = current_level + 1
            logger.info(
                "技能升级: agent=%s skill=%s %d→%d (avg=%.1f)",
                agent_id, skill_id, current_level, new_level, avg,
            )
            return {
                "agent_id": agent_id,
                "skill_id": skill_id,
                "old_level": current_level,
                "new_level": new_level,
                "direction": "up",
                "avg_score": round(avg, 2),
            }

        # 降级
        if avg < self.LEVEL_DOWN_THRESHOLD and current_level > self.MIN_LEVEL:
            new_level = current_level - 1
            logger.info(
                "技能降级: agent=%s skill=%s %d→%d (avg=%.1f)",
                agent_id, skill_id, current_level, new_level, avg,
            )
            return {
                "agent_id": agent_id,
                "skill_id": skill_id,
                "old_level": current_level,
                "new_level": new_level,
                "direction": "down",
                "avg_score": round(avg, 2),
            }

        return None

    async def _get_recent_scores(
        self,
        agent_id: str,
        skill_id: str,
        limit: int = 10,
    ) -> list[float]:
        """获取最近 N 次质量评分。"""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """SELECT quality_score FROM skill_records
                   WHERE agent_id = ? AND skill_id = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (agent_id, skill_id, limit),
            )
            rows = await cursor.fetchall()
        return [r[0] for r in rows]

    # ── 统计查询 ──────────────────────────────────────────

    async def get_skill_stats(
        self,
        agent_id: str,
        skill_id: str | None = None,
    ) -> list[dict]:
        """
        获取 Agent 的技能执行统计。

        Returns:
            [{"skill_id", "executions", "avg_score", "avg_duration",
              "total_tokens", "latest_level", "trend"}]
        """
        query = """
            SELECT skill_id,
                   COUNT(*) as executions,
                   ROUND(AVG(quality_score), 2) as avg_score,
                   ROUND(AVG(duration), 2) as avg_duration,
                   SUM(token_cost) as total_tokens,
                   MAX(level_at_time) as latest_level
            FROM skill_records
            WHERE agent_id = ?
        """
        params: list = [agent_id]
        if skill_id:
            query += " AND skill_id = ?"
            params.append(skill_id)
        query += " GROUP BY skill_id ORDER BY executions DESC"

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(query, params)
            rows = await cursor.fetchall()

        results = []
        for row in rows:
            # 计算趋势: 最近 5 次 vs 之前 5 次
            recent = await self._get_recent_scores(agent_id, row["skill_id"], 5)
            older = await self._get_recent_scores(agent_id, row["skill_id"], 10)
            older = older[5:]  # 取 6-10 名
            if recent and older:
                trend = "up" if sum(recent) / len(recent) > sum(older) / len(older) + 0.5 else \
                         "down" if sum(recent) / len(recent) < sum(older) / len(older) - 0.5 else "stable"
            else:
                trend = "stable"

            results.append({
                "skill_id": dict(row)["skill_id"],
                "executions": dict(row)["executions"],
                "avg_score": dict(row)["avg_score"],
                "avg_duration": dict(row)["avg_duration"],
                "total_tokens": dict(row)["total_tokens"],
                "latest_level": dict(row)["latest_level"],
                "trend": trend,
            })
        return results

    async def get_skill_history(
        self,
        agent_id: str,
        skill_id: str,
        limit: int = 50,
    ) -> list[dict]:
        """获取技能执行历史（用于趋势图）。"""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT quality_score, duration, token_cost,
                          mission_id, level_at_time, created_at
                   FROM skill_records
                   WHERE agent_id = ? AND skill_id = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (agent_id, skill_id, limit),
            )
            rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def get_all_agent_skills(self) -> list[dict]:
        """
        获取所有 Agent 的技能概览（用于看板）。

        Returns:
            [{"agent_id", "skill_count", "total_executions", "avg_score"}]
        """
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("""
                SELECT agent_id,
                       COUNT(DISTINCT skill_id) as skill_count,
                       COUNT(*) as total_executions,
                       ROUND(AVG(quality_score), 2) as avg_score
                FROM skill_records
                GROUP BY agent_id
                ORDER BY total_executions DESC
            """)
            rows = await cursor.fetchall()
        return [dict(r) for r in rows]


# ── 技能推断工具函数 ─────────────────────────────────────

def infer_skill_id(
    agent_config: "AgentConfig",
    instruction: str,
    skill_loader: "SkillLoader | None" = None,
) -> str | None:
    """
    从 Agent 配置和步骤指令中推断最可能的 skill_id。

    策略:
        1. Agent 只有 1 个技能 → 直接返回
        2. 多个技能时按指令关键词匹配 skill description / methodology
        3. 无匹配时返回 Agent 最高级技能
        4. Agent 无技能列表 → 返回 None
    """
    if not agent_config.skills:
        return None

    # 只有一个技能
    if len(agent_config.skills) == 1:
        return agent_config.skills[0].get("skill")

    # 多个技能 — 关键词匹配
    instruction_lower = instruction.lower()
    best_match = None
    best_score = 0

    for skill_entry in agent_config.skills:
        sid = skill_entry.get("skill", "")
        level = skill_entry.get("level", 1)
        score = 0

        # skill_id 本身作为关键词
        keywords = sid.replace("_", " ").split()
        for kw in keywords:
            if kw in instruction_lower:
                score += 2

        # 如果有 skill_loader，用 description 做更精细匹配
        if skill_loader and skill_loader.has(sid):
            skill_def = skill_loader.get(sid)
            if skill_def:
                desc = (skill_def.description or "").lower()
                # 取描述中的关键词
                for word in desc.split():
                    if len(word) >= 2 and word in instruction_lower:
                        score += 1

        # 同分时优先高级技能
        if score > best_score or (score == best_score and best_match and level > best_match[1]):
            best_match = (sid, level)
            best_score = score

    if best_match and best_score > 0:
        return best_match[0]

    # 无匹配 → 返回最高级技能
    sorted_skills = sorted(
        agent_config.skills,
        key=lambda s: s.get("level", 1),
        reverse=True,
    )
    return sorted_skills[0].get("skill") if sorted_skills else None
