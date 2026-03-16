"""
AgentForge V4 — Cross-Agent Collaboration Analyzer

Analyzes collaboration patterns from mission_traces:
- Frequency matrix (which agents work together)
- Quality analysis (which pairings produce higher quality)
- Bottleneck identification (which agent is slowest)
- Optimization suggestions
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)


class CollaborationAnalyzer:
    """Analyze cross-agent collaboration patterns from mission_traces."""

    def __init__(self, db_path: str | Path, agent_ids: list[str] | None = None):
        self.db_path = str(db_path)
        self.agent_ids = agent_ids  # None = 不过滤; [] = 空结果; [...] = 按 agent 过滤

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _table_exists(self, conn: sqlite3.Connection) -> bool:
        """Check if mission_traces table exists."""
        row = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='mission_traces'"
        ).fetchone()
        return row[0] > 0

    def _agent_filter(self, alias: str = "") -> tuple[str, list]:
        """生成 agent_ids IN (...) 过滤条件。"""
        if self.agent_ids is None:
            return "", []
        prefix = f"{alias}." if alias else ""
        if not self.agent_ids:
            return f" AND 1=0", []  # 空列表 → 无数据
        placeholders = ",".join("?" for _ in self.agent_ids)
        return f" AND {prefix}agent_id IN ({placeholders})", list(self.agent_ids)

    async def get_collaboration_matrix(self, days: int = 30) -> dict:
        """
        Agent collaboration frequency matrix.

        Returns {agents: [...], matrix: [[count, ...], ...]}
        where matrix[i][j] = number of missions where agent i and j both participated.
        """
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()

        conn = self._connect()
        try:
            if not self._table_exists(conn):
                return {"agents": [], "matrix": []}

            # Find all agent pairs that appear in the same mission
            af1, ap1 = self._agent_filter("a1")
            af2, ap2 = self._agent_filter("a2")
            rows = conn.execute(f"""
                SELECT
                    a1.agent_id AS agent_a,
                    a2.agent_id AS agent_b,
                    COUNT(DISTINCT a1.mission_id) AS mission_count
                FROM mission_traces a1
                JOIN mission_traces a2
                    ON a1.mission_id = a2.mission_id
                    AND a1.agent_id < a2.agent_id
                WHERE a1.agent_id != ''
                    AND a2.agent_id != ''
                    AND a1.timestamp >= ?
                    AND a2.timestamp >= ?
                    {af1}{af2}
                GROUP BY a1.agent_id, a2.agent_id
                ORDER BY mission_count DESC
            """, (cutoff, cutoff, *ap1, *ap2)).fetchall()

            # Build unique agent list
            agents_set: set[str] = set()
            for r in rows:
                agents_set.add(r["agent_a"])
                agents_set.add(r["agent_b"])
            agents = sorted(agents_set)

            # Build matrix
            idx = {a: i for i, a in enumerate(agents)}
            n = len(agents)
            matrix = [[0] * n for _ in range(n)]
            for r in rows:
                i, j = idx[r["agent_a"]], idx[r["agent_b"]]
                matrix[i][j] = r["mission_count"]
                matrix[j][i] = r["mission_count"]

            return {"agents": agents, "matrix": matrix}
        finally:
            conn.close()

    async def get_collaboration_quality(self, days: int = 30) -> list[dict]:
        """
        Average quality score per agent pair.

        Returns [{agent_a, agent_b, avg_quality, mission_count}, ...]
        """
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()

        conn = self._connect()
        try:
            if not self._table_exists(conn):
                return []

            af1, ap1 = self._agent_filter("a1")
            af2, ap2 = self._agent_filter("a2")
            rows = conn.execute(f"""
                SELECT
                    a1.agent_id AS agent_a,
                    a2.agent_id AS agent_b,
                    AVG(a1.quality_score) AS avg_quality_a,
                    AVG(a2.quality_score) AS avg_quality_b,
                    COUNT(DISTINCT a1.mission_id) AS mission_count
                FROM mission_traces a1
                JOIN mission_traces a2
                    ON a1.mission_id = a2.mission_id
                    AND a1.agent_id < a2.agent_id
                WHERE a1.agent_id != ''
                    AND a2.agent_id != ''
                    AND a1.quality_score IS NOT NULL
                    AND a2.quality_score IS NOT NULL
                    AND a1.timestamp >= ?
                    AND a2.timestamp >= ?
                    {af1}{af2}
                GROUP BY a1.agent_id, a2.agent_id
                HAVING mission_count >= 2
                ORDER BY (AVG(a1.quality_score) + AVG(a2.quality_score)) / 2 DESC
            """, (cutoff, cutoff, *ap1, *ap2)).fetchall()

            return [
                {
                    "agent_a": r["agent_a"],
                    "agent_b": r["agent_b"],
                    "avg_quality": round(
                        ((r["avg_quality_a"] or 0) + (r["avg_quality_b"] or 0)) / 2, 2
                    ),
                    "mission_count": r["mission_count"],
                }
                for r in rows
            ]
        finally:
            conn.close()

    async def get_bottleneck_agents(self, days: int = 30) -> list[dict]:
        """
        Agents ranked by average duration (slowest first).

        Returns [{agent_id, avg_duration, total_tasks, avg_quality}, ...]
        """
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()

        conn = self._connect()
        try:
            if not self._table_exists(conn):
                return []

            af, ap = self._agent_filter()
            rows = conn.execute(f"""
                SELECT
                    agent_id,
                    AVG(duration) AS avg_duration,
                    COUNT(*) AS total_tasks,
                    AVG(quality_score) AS avg_quality,
                    SUM(total_tokens) AS total_tokens
                FROM mission_traces
                WHERE agent_id != ''
                    AND duration > 0
                    AND timestamp >= ?
                    {af}
                GROUP BY agent_id
                HAVING total_tasks >= 3
                ORDER BY avg_duration DESC
            """, (cutoff, *ap)).fetchall()

            return [
                {
                    "agent_id": r["agent_id"],
                    "avg_duration": round(r["avg_duration"], 2),
                    "total_tasks": r["total_tasks"],
                    "avg_quality": round(r["avg_quality"], 2) if r["avg_quality"] else None,
                    "total_tokens": r["total_tokens"] or 0,
                }
                for r in rows
            ]
        finally:
            conn.close()

    async def get_optimization_suggestions(self, days: int = 30) -> list[dict]:
        """
        Compare different agent pairings and suggest optimizations.

        Returns [{suggestion, agent_a, agent_b, metric, value}, ...]
        """
        suggestions: list[dict] = []

        quality_pairs = await self.get_collaboration_quality(days)
        bottlenecks = await self.get_bottleneck_agents(days)

        # Suggest best pairings
        if quality_pairs:
            best = quality_pairs[0]
            suggestions.append({
                "suggestion": f"{best['agent_a']} + {best['agent_b']} is the highest quality pairing "
                              f"(avg quality: {best['avg_quality']}, {best['mission_count']} missions)",
                "agent_a": best["agent_a"],
                "agent_b": best["agent_b"],
                "metric": "quality",
                "value": best["avg_quality"],
            })

        # Warn about bottlenecks
        if bottlenecks:
            slowest = bottlenecks[0]
            suggestions.append({
                "suggestion": f"{slowest['agent_id']} is the slowest agent "
                              f"(avg {slowest['avg_duration']:.1f}s per task, {slowest['total_tasks']} tasks)",
                "agent_a": slowest["agent_id"],
                "agent_b": "",
                "metric": "duration",
                "value": slowest["avg_duration"],
            })

        # Compare pairs: find if swapping agents improves quality
        if len(quality_pairs) >= 2:
            worst = quality_pairs[-1]
            if worst["avg_quality"] < 6.0:
                suggestions.append({
                    "suggestion": f"{worst['agent_a']} + {worst['agent_b']} has low quality "
                                  f"({worst['avg_quality']}) — consider reviewing this combination",
                    "agent_a": worst["agent_a"],
                    "agent_b": worst["agent_b"],
                    "metric": "quality_low",
                    "value": worst["avg_quality"],
                })

        return suggestions
