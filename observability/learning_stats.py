"""
AgentForge V4 — 学习数据统计提供者

为前端学习看板提供各种聚合数据：
- 全局概览
- Agent 成长曲线
- 技能雷达
- Playbook 排行
- Soul 演化时间线
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

import aiosqlite

logger = logging.getLogger(__name__)


class LearningStatsProvider:
    """
    学习数据统计提供者。

    用法:
        provider = LearningStatsProvider("data/memories.db", org_id="abc123")
        overview = await provider.get_overview()
    """

    def __init__(self, db_path: str = "data/memories.db", org_id: str = ""):
        self.db_path = db_path
        self.org_id = org_id

    # ── org_id 过滤辅助 ──────────────────────────────────

    def _org_where(self, prefix: str = "WHERE") -> str:
        """生成 org_id 过滤条件片段。"""
        if self.org_id:
            return f"{prefix} org_id = ?"
        return ""

    def _org_and(self) -> str:
        """生成 AND org_id = ? 片段。"""
        if self.org_id:
            return "AND org_id = ?"
        return ""

    def _org_params(self) -> tuple:
        """生成 org_id 参数元组。"""
        if self.org_id:
            return (self.org_id,)
        return ()

    # ── 全局概览 ──────────────────────────────────────────

    async def get_overview(self) -> dict:
        """
        全局学习看板数据。

        Returns:
            {
                "skill_tracking": {total_records, agents, skills, ...},
                "playbook": {total_rules, active_rules, avg_confidence, ...},
                "soul_suggestions": {pending, accepted, ignored, ...},
                "skill_suggestions": {pending, accepted, ...},
            }
        """
        result = {}

        try:
            async with aiosqlite.connect(self.db_path) as db:
                # Skill Tracking 概览
                result["skill_tracking"] = await self._query_skill_overview(db)

                # Playbook 概览
                result["playbook"] = await self._query_playbook_overview(db)

                # Soul Suggestions 概览
                result["soul_suggestions"] = await self._query_soul_overview(db)

                # Skill Suggestions 概览
                result["skill_suggestions"] = await self._query_skill_suggestions_overview(db)

        except Exception as e:
            logger.warning("learning overview 查询失败: %s", e)
            result["error"] = str(e)

        return result

    # ── Agent 成长 ────────────────────────────────────────

    async def get_agent_growth(self, agent_id: str) -> dict:
        """
        单个 Agent 的成长数据。

        Returns:
            {
                "agent_id": "...",
                "skills": [{skill_id, executions, avg_score, level, trend}],
                "quality_history": [{date, avg_score, count}],
                "playbook_rules": [{rule, confidence, applied_count}],
                "soul_suggestions": [{type, target_field, suggested_value, status}],
            }
        """
        result = {"agent_id": agent_id}

        try:
            async with aiosqlite.connect(self.db_path) as db:
                # 技能统计
                result["skills"] = await self._query_agent_skills(db, agent_id)

                # 质量趋势（按天聚合）
                result["quality_history"] = await self._query_quality_history(db, agent_id)

                # Playbook 规则
                result["playbook_rules"] = await self._query_agent_playbook(db, agent_id)

                # Soul 建议
                result["soul_suggestions"] = await self._query_agent_soul_suggestions(db, agent_id)

        except Exception as e:
            logger.warning("agent growth 查询失败: %s", e)
            result["error"] = str(e)

        return result

    # ── 技能熟练度 ────────────────────────────────────────

    async def get_skill_proficiency(self) -> list[dict]:
        """所有 Agent 的技能熟练度矩阵。"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                if not await self._table_exists(db, "skill_records"):
                    return []

                cursor = await db.execute(f"""
                    SELECT agent_id, skill_id,
                           COUNT(*) as executions,
                           ROUND(AVG(quality_score), 2) as avg_score,
                           MAX(level_at_time) as level
                    FROM skill_records
                    {self._org_where()}
                    GROUP BY agent_id, skill_id
                    ORDER BY agent_id, avg_score DESC
                """, self._org_params())
                return [
                    {"agent_id": r[0], "skill_id": r[1], "executions": r[2],
                     "avg_score": r[3], "level": r[4]}
                    for r in await cursor.fetchall()
                ]
        except Exception as e:
            logger.warning("skill proficiency 查询失败: %s", e)
            return []

    # ── Playbook 排行 ────────────────────────────────────

    async def get_playbook_ranking(self, limit: int = 20) -> list[dict]:
        """按置信度排行的 Playbook 规则。"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                if not await self._table_exists(db, "playbook"):
                    return []

                org_and = self._org_and()
                cursor = await db.execute(f"""
                    SELECT agent_id, rule, confidence, applied_count, success_count
                    FROM playbook
                    WHERE status = 'active' {org_and}
                    ORDER BY confidence DESC, applied_count DESC
                    LIMIT ?
                """, (*self._org_params(), limit))
                return [
                    {"agent_id": r[0], "rule": r[1], "confidence": r[2],
                     "applied_count": r[3], "success_count": r[4]}
                    for r in await cursor.fetchall()
                ]
        except Exception as e:
            logger.warning("playbook ranking 查询失败: %s", e)
            return []

    # ── Soul 时间线 ──────────────────────────────────────

    async def get_soul_timeline(self, days: int = 90) -> list[dict]:
        """Soul 演化事件时间线。"""
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()
        try:
            async with aiosqlite.connect(self.db_path) as db:
                if not await self._table_exists(db, "soul_suggestions"):
                    return []

                org_and = self._org_and()
                cursor = await db.execute(f"""
                    SELECT agent_id, suggestion_type, target_field,
                           suggested_value, status, confidence,
                           created_at, resolved_at
                    FROM soul_suggestions
                    WHERE created_at >= ? {org_and}
                    ORDER BY created_at DESC
                """, (cutoff, *self._org_params()))
                return [
                    {"agent_id": r[0], "type": r[1], "target_field": r[2],
                     "suggested_value": r[3], "status": r[4],
                     "confidence": r[5], "created_at": r[6], "resolved_at": r[7]}
                    for r in await cursor.fetchall()
                ]
        except Exception as e:
            logger.warning("soul timeline 查询失败: %s", e)
            return []

    # ── 内部查询 ──────────────────────────────────────────

    @staticmethod
    async def _table_exists(db: aiosqlite.Connection, table: str) -> bool:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        )
        return await cursor.fetchone() is not None

    async def _query_skill_overview(self, db: aiosqlite.Connection) -> dict:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='skill_records'"
        )
        if not await cursor.fetchone():
            return {"total_records": 0, "agents": 0, "skills": 0}

        cursor = await db.execute(
            f"SELECT COUNT(*), COUNT(DISTINCT agent_id), COUNT(DISTINCT skill_id) "
            f"FROM skill_records {self._org_where()}",
            self._org_params(),
        )
        row = await cursor.fetchone()
        return {
            "total_records": row[0] if row else 0,
            "agents": row[1] if row else 0,
            "skills": row[2] if row else 0,
        }

    async def _query_playbook_overview(self, db: aiosqlite.Connection) -> dict:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='playbook'"
        )
        if not await cursor.fetchone():
            return {"total_rules": 0, "active_rules": 0}

        org_and = self._org_and()
        cursor = await db.execute(f"""
            SELECT COUNT(*),
                   SUM(CASE WHEN status='active' THEN 1 ELSE 0 END),
                   ROUND(AVG(CASE WHEN status='active' THEN confidence END), 2)
            FROM playbook
            WHERE 1=1 {org_and}
        """, self._org_params())
        row = await cursor.fetchone()
        return {
            "total_rules": row[0] if row else 0,
            "active_rules": row[1] if row else 0,
            "avg_confidence": row[2] if row else 0,
        }

    async def _query_soul_overview(self, db: aiosqlite.Connection) -> dict:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='soul_suggestions'"
        )
        if not await cursor.fetchone():
            return {"pending": 0, "accepted": 0, "ignored": 0}

        org_and = self._org_and()
        cursor = await db.execute(f"""
            SELECT status, COUNT(*) FROM soul_suggestions
            WHERE 1=1 {org_and}
            GROUP BY status
        """, self._org_params())
        counts = {r[0]: r[1] for r in await cursor.fetchall()}
        return {
            "pending": counts.get("pending", 0),
            "accepted": counts.get("accepted", 0),
            "modified": counts.get("modified", 0),
            "ignored": counts.get("ignored", 0),
        }

    async def _query_skill_suggestions_overview(self, db: aiosqlite.Connection) -> dict:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='skill_suggestions'"
        )
        if not await cursor.fetchone():
            return {"pending": 0, "accepted": 0}

        org_and = self._org_and()
        cursor = await db.execute(f"""
            SELECT status, COUNT(*) FROM skill_suggestions
            WHERE 1=1 {org_and}
            GROUP BY status
        """, self._org_params())
        counts = {r[0]: r[1] for r in await cursor.fetchall()}
        return {
            "pending": counts.get("pending", 0),
            "accepted": counts.get("accepted", 0),
            "ignored": counts.get("ignored", 0),
        }

    async def _query_agent_skills(self, db: aiosqlite.Connection, agent_id: str) -> list[dict]:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='skill_records'"
        )
        if not await cursor.fetchone():
            return []

        org_and = self._org_and()
        cursor = await db.execute(f"""
            SELECT skill_id,
                   COUNT(*) as executions,
                   ROUND(AVG(quality_score), 2) as avg_score,
                   MAX(level_at_time) as level
            FROM skill_records
            WHERE agent_id = ? {org_and}
            GROUP BY skill_id
            ORDER BY executions DESC
        """, (agent_id, *self._org_params()))
        return [
            {"skill_id": r[0], "executions": r[1], "avg_score": r[2], "level": r[3]}
            for r in await cursor.fetchall()
        ]

    async def _query_quality_history(self, db: aiosqlite.Connection, agent_id: str) -> list[dict]:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='skill_records'"
        )
        if not await cursor.fetchone():
            return []

        org_and = self._org_and()
        cursor = await db.execute(f"""
            SELECT DATE(created_at) as date,
                   ROUND(AVG(quality_score), 2) as avg_score,
                   COUNT(*) as count
            FROM skill_records
            WHERE agent_id = ? {org_and}
            GROUP BY DATE(created_at)
            ORDER BY date DESC
            LIMIT 90
        """, (agent_id, *self._org_params()))
        return [
            {"date": r[0], "avg_score": r[1], "count": r[2]}
            for r in await cursor.fetchall()
        ]

    async def _query_agent_playbook(self, db: aiosqlite.Connection, agent_id: str) -> list[dict]:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='playbook'"
        )
        if not await cursor.fetchone():
            return []

        org_and = self._org_and()
        cursor = await db.execute(f"""
            SELECT rule, confidence, applied_count, success_count
            FROM playbook
            WHERE agent_id = ? AND status = 'active' {org_and}
            ORDER BY confidence DESC LIMIT 10
        """, (agent_id, *self._org_params()))
        return [
            {"rule": r[0], "confidence": r[1], "applied_count": r[2], "success_count": r[3]}
            for r in await cursor.fetchall()
        ]

    async def _query_agent_soul_suggestions(self, db: aiosqlite.Connection, agent_id: str) -> list[dict]:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='soul_suggestions'"
        )
        if not await cursor.fetchone():
            return []

        org_and = self._org_and()
        cursor = await db.execute(f"""
            SELECT suggestion_type, target_field, suggested_value,
                   reasoning, confidence, status, created_at
            FROM soul_suggestions
            WHERE agent_id = ? {org_and}
            ORDER BY created_at DESC LIMIT 20
        """, (agent_id, *self._org_params()))
        return [
            {"type": r[0], "target_field": r[1], "suggested_value": r[2],
             "reasoning": r[3], "confidence": r[4], "status": r[5], "created_at": r[6]}
            for r in await cursor.fetchall()
        ]
