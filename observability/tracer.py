"""
AgentForge V3 — Mission 追踪器

记录任务执行的完整追踪链，包括每步的 agent/model/tokens/duration/质量决策等。
使用 aiosqlite 异步存储。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

import aiosqlite

logger = logging.getLogger(__name__)

CREATE_TRACES_TABLE = """
CREATE TABLE IF NOT EXISTS mission_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mission_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    step_id TEXT NOT NULL DEFAULT '',
    agent_id TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    duration REAL NOT NULL DEFAULT 0.0,
    quality_score REAL,
    quality_decision TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    metadata TEXT NOT NULL DEFAULT '{}',
    timestamp TEXT NOT NULL
)
"""

CREATE_TRACES_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_trace_mission ON mission_traces(mission_id)",
    "CREATE INDEX IF NOT EXISTS idx_trace_type ON mission_traces(event_type)",
    "CREATE INDEX IF NOT EXISTS idx_trace_timestamp ON mission_traces(timestamp)",
]


class MissionTracer:
    """
    Mission 追踪器。

    用法:
        tracer = MissionTracer("data/memories.db")
        await tracer.init()

        await tracer.start_trace("m_001", "分析销售数据", agent="ceo")
        await tracer.log_step("m_001", "s_001", "analyst", "sonnet", 500, 200, 1.5, 8.0, "pass")
        await tracer.log_replan("m_001", "结果不满意，需要换方向")
        await tracer.end_trace("m_001", "completed")

        trace = await tracer.get_trace("m_001")
    """

    def __init__(self, db_path: str = "data/memories.db"):
        self.db_path = db_path
        self._initialized = False

    async def init(self) -> None:
        """初始化数据库表。"""
        if self._initialized:
            return
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(CREATE_TRACES_TABLE)
            for idx_sql in CREATE_TRACES_INDEXES:
                await db.execute(idx_sql)
            # V14: 多租户隔离 — 加 user_id 列
            try:
                await db.execute("ALTER TABLE mission_traces ADD COLUMN user_id TEXT DEFAULT ''")
            except Exception:
                pass
            await db.execute("CREATE INDEX IF NOT EXISTS idx_trace_user ON mission_traces(user_id)")
            # V18: org_id 隔离
            try:
                await db.execute("ALTER TABLE mission_traces ADD COLUMN org_id TEXT DEFAULT ''")
            except Exception:
                pass
            await db.execute("CREATE INDEX IF NOT EXISTS idx_trace_org ON mission_traces(org_id)")
            await db.commit()
        self._initialized = True
        logger.debug("MissionTracer 数据库初始化完成: %s", self.db_path)

    # ── 追踪事件记录 ──────────────────────────────────────

    async def start_trace(
        self,
        mission_id: str,
        instruction: str,
        agent: str = "",
        mode: str = "solo",
        metadata: dict | None = None,
        org_id: str = "",
    ) -> None:
        """记录任务开始。"""
        await self._insert(
            mission_id=mission_id,
            event_type="start",
            agent_id=agent,
            content=instruction,
            metadata={
                "mode": mode,
                **(metadata or {}),
            },
            org_id=org_id,
        )
        logger.info("Trace 开始: mission=%s agent=%s", mission_id, agent)

    async def log_step(
        self,
        mission_id: str,
        step_id: str,
        agent_id: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        duration: float,
        quality_score: float | None = None,
        quality_decision: str = "",
        content_summary: str = "",
        tool_calls: list[dict] | None = None,
    ) -> None:
        """记录单步执行。"""
        await self._insert(
            mission_id=mission_id,
            event_type="step",
            step_id=step_id,
            agent_id=agent_id,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            duration=duration,
            quality_score=quality_score,
            quality_decision=quality_decision,
            content=content_summary,
            metadata={"tool_calls": tool_calls or []},
        )
        logger.info(
            "Trace 步骤: mission=%s step=%s agent=%s tokens=%d decision=%s",
            mission_id, step_id, agent_id, input_tokens + output_tokens, quality_decision,
        )

    async def log_replan(
        self,
        mission_id: str,
        reason: str,
        new_plan_summary: str = "",
    ) -> None:
        """记录重规划事件。"""
        await self._insert(
            mission_id=mission_id,
            event_type="replan",
            content=reason,
            metadata={"new_plan": new_plan_summary},
        )
        logger.info("Trace 重规划: mission=%s reason=%s", mission_id, reason[:100])

    async def log_tool_call(
        self,
        mission_id: str,
        step_id: str,
        tool_name: str,
        success: bool,
        duration: float = 0.0,
        detail: str = "",
    ) -> None:
        """记录工具调用。"""
        await self._insert(
            mission_id=mission_id,
            event_type="tool_call",
            step_id=step_id,
            content=tool_name,
            duration=duration,
            metadata={"success": success, "detail": detail},
        )

    async def log_error(
        self,
        mission_id: str,
        error: str,
        step_id: str = "",
        agent_id: str = "",
    ) -> None:
        """记录错误事件。"""
        await self._insert(
            mission_id=mission_id,
            event_type="error",
            step_id=step_id,
            agent_id=agent_id,
            content=error,
        )
        logger.error("Trace 错误: mission=%s error=%s", mission_id, error[:200])

    async def end_trace(
        self,
        mission_id: str,
        status: str,
        total_tokens: int = 0,
        total_cost: float = 0.0,
        total_duration: float = 0.0,
        content_summary: str = "",
    ) -> None:
        """记录任务结束。"""
        await self._insert(
            mission_id=mission_id,
            event_type="end",
            total_tokens=total_tokens,
            duration=total_duration,
            content=content_summary,
            metadata={
                "status": status,
                "total_cost": total_cost,
            },
        )
        logger.info(
            "Trace 结束: mission=%s status=%s tokens=%d cost=$%.4f",
            mission_id, status, total_tokens, total_cost,
        )

    # ── 查询 ──────────────────────────────────────────────

    async def get_trace(self, mission_id: str) -> list[dict]:
        """获取某个 Mission 的完整追踪链。"""
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT * FROM mission_traces
                   WHERE mission_id = ?
                   ORDER BY id ASC""",
                (mission_id,),
            )
            rows = await cursor.fetchall()
            result = []
            for row in rows:
                entry = dict(row)
                try:
                    entry["metadata"] = json.loads(entry.get("metadata", "{}"))
                except (json.JSONDecodeError, TypeError):
                    entry["metadata"] = {}
                result.append(entry)
            return result

    async def get_recent_missions(self, limit: int = 20, org_id: str = "") -> list[dict]:
        """获取最近的 Mission 概览（仅 start 和 end 事件）。"""
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if org_id:
                cursor = await db.execute(
                    """SELECT DISTINCT mission_id FROM mission_traces
                       WHERE event_type = 'start' AND org_id = ?
                       ORDER BY id DESC LIMIT ?""",
                    (org_id, limit),
                )
            else:
                cursor = await db.execute(
                    """SELECT DISTINCT mission_id FROM mission_traces
                       WHERE event_type = 'start'
                       ORDER BY id DESC LIMIT ?""",
                    (limit,),
                )
            missions = [row["mission_id"] for row in await cursor.fetchall()]

        result = []
        for mid in missions:
            trace = await self.get_trace(mid)
            if not trace:
                continue

            start_event = next((e for e in trace if e["event_type"] == "start"), None)
            end_event = next((e for e in trace if e["event_type"] == "end"), None)
            steps = [e for e in trace if e["event_type"] == "step"]

            total_tokens = sum(e.get("total_tokens", 0) for e in steps)
            total_duration = sum(e.get("duration", 0) for e in steps)
            total_cost = sum(
                e.get("metadata", {}).get("cost", 0)
                for e in steps if isinstance(e.get("metadata"), dict)
            )

            # 计算质量分数（所有有分数的 step 平均值，转为 0-1）
            q_scores = [e["quality_score"] for e in steps if e.get("quality_score") is not None]
            avg_quality = round(sum(q_scores) / len(q_scores) / 10.0, 2) if q_scores else None

            # 收集所有参与的 agent
            all_agents = list({
                e.get("agent_id") for e in steps if e.get("agent_id")
            })
            if start_event and start_event.get("agent_id"):
                if start_event["agent_id"] not in all_agents:
                    all_agents.insert(0, start_event["agent_id"])

            # end event metadata 中可能有 content_summary
            content_summary = ""
            if end_event:
                meta = end_event.get("metadata", {})
                if isinstance(meta, dict):
                    content_summary = meta.get("content_summary", "")

            result.append({
                "mission_id": mid,
                "instruction": start_event.get("content", "") if start_event else "",
                "agent": start_event.get("agent_id", "") if start_event else "",
                "involved_agents": all_agents,
                "status": end_event["metadata"].get("status", "unknown") if end_event else "running",
                "steps": len(steps),
                "total_tokens": end_event.get("total_tokens", total_tokens) if end_event else total_tokens,
                "total_cost": total_cost,
                "total_duration": end_event.get("duration", total_duration) if end_event else total_duration,
                "quality_score": avg_quality,
                "content_summary": content_summary,
                "started_at": start_event.get("timestamp", "") if start_event else "",
                "ended_at": end_event.get("timestamp", "") if end_event else "",
            })

        return result

    async def get_mission_stats(self, days: int = 7) -> dict:
        """获取近 N 天的 Mission 统计。"""
        await self.init()
        from datetime import timedelta
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()

        async with aiosqlite.connect(self.db_path) as db:
            # 总 Mission 数
            cursor = await db.execute(
                """SELECT COUNT(DISTINCT mission_id) FROM mission_traces
                   WHERE event_type = 'start' AND timestamp >= ?""",
                (cutoff,),
            )
            total_missions = (await cursor.fetchone())[0]

            # 按状态分布
            cursor = await db.execute(
                """SELECT json_extract(metadata, '$.status') as status, COUNT(*)
                   FROM mission_traces
                   WHERE event_type = 'end' AND timestamp >= ?
                   GROUP BY status""",
                (cutoff,),
            )
            status_dist = {row[0] or "unknown": row[1] for row in await cursor.fetchall()}

            # 总步骤数
            cursor = await db.execute(
                """SELECT COUNT(*) FROM mission_traces
                   WHERE event_type = 'step' AND timestamp >= ?""",
                (cutoff,),
            )
            total_steps = (await cursor.fetchone())[0]

            # 重规划次数
            cursor = await db.execute(
                """SELECT COUNT(*) FROM mission_traces
                   WHERE event_type = 'replan' AND timestamp >= ?""",
                (cutoff,),
            )
            replan_count = (await cursor.fetchone())[0]

            # 质量决策分布
            cursor = await db.execute(
                """SELECT quality_decision, COUNT(*)
                   FROM mission_traces
                   WHERE event_type = 'step' AND quality_decision != ''
                   AND timestamp >= ?
                   GROUP BY quality_decision""",
                (cutoff,),
            )
            quality_dist = {row[0]: row[1] for row in await cursor.fetchall()}

            # 按 Agent 的步骤数
            cursor = await db.execute(
                """SELECT agent_id, COUNT(*), SUM(total_tokens)
                   FROM mission_traces
                   WHERE event_type = 'step' AND timestamp >= ?
                   GROUP BY agent_id ORDER BY SUM(total_tokens) DESC""",
                (cutoff,),
            )
            agent_usage = {
                row[0]: {"steps": row[1], "tokens": row[2]}
                for row in await cursor.fetchall()
            }

        return {
            "period_days": days,
            "total_missions": total_missions,
            "status_distribution": status_dist,
            "total_steps": total_steps,
            "replan_count": replan_count,
            "quality_distribution": quality_dist,
            "agent_usage": agent_usage,
        }

    # ── 内部方法 ──────────────────────────────────────────

    async def _insert(
        self,
        mission_id: str,
        event_type: str,
        step_id: str = "",
        agent_id: str = "",
        model: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
        duration: float = 0.0,
        quality_score: float | None = None,
        quality_decision: str = "",
        content: str = "",
        metadata: dict | None = None,
        user_id: str = "",
        org_id: str = "",
    ) -> None:
        """插入一条追踪记录。"""
        await self.init()

        if total_tokens == 0 and (input_tokens or output_tokens):
            total_tokens = input_tokens + output_tokens

        now = datetime.now().isoformat()
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO mission_traces
                   (mission_id, event_type, step_id, agent_id, model,
                    input_tokens, output_tokens, total_tokens, duration,
                    quality_score, quality_decision, content, metadata, timestamp, user_id, org_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (mission_id, event_type, step_id, agent_id, model,
                 input_tokens, output_tokens, total_tokens, duration,
                 quality_score, quality_decision, content, meta_json, now, user_id, org_id),
            )
            await db.commit()
