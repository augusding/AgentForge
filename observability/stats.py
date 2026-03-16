"""
AgentForge V3 — 统计报告生成器

基于 TokenTracker 和 MissionTracer 的数据生成各类统计报告。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

logger = logging.getLogger(__name__)


class StatsReporter:
    """
    统计报告生成器。

    用法:
        reporter = StatsReporter(token_tracker, mission_tracer)
        report = await reporter.daily_report()
        ranking = await reporter.agent_ranking()
    """

    def __init__(self, token_tracker=None, mission_tracer=None, org_id: str = ""):
        """
        Args:
            token_tracker: TokenTracker 实例
            mission_tracer: MissionTracer 实例
            org_id: 组织 ID（多租户隔离）
        """
        self.tracker = token_tracker
        self.tracer = mission_tracer
        self.org_id = org_id

    # ── 日报 ──────────────────────────────────────────────

    async def daily_report(self, target_date: date | None = None) -> dict:
        """
        生成日报。

        Returns:
            {
                "date": "2025-01-01",
                "tokens": {"total": ..., "by_agent": {...}, "by_model": {...}},
                "cost": ...,
                "calls": ...,
                "missions": {"total": ..., "completed": ..., "failed": ...},
                "savings": {"estimated_full_load": ..., "actual": ..., "ratio": ...},
            }
        """
        day = target_date or date.today()
        report: dict = {"date": day.isoformat()}

        # Token 统计
        if self.tracker:
            total_tokens = await self.tracker.get_daily_total(day, org_id=self.org_id)
            total_cost = await self.tracker.get_daily_cost(day, org_id=self.org_id)
            call_count = await self.tracker.get_daily_call_count(day, org_id=self.org_id)
            by_agent = await self.tracker.get_daily_by_agent(day, org_id=self.org_id)
            by_model = await self.tracker.get_daily_by_model(day, org_id=self.org_id)

            report["tokens"] = {
                "total": total_tokens,
                "by_agent": by_agent,
                "by_model": by_model,
            }
            report["cost"] = round(total_cost, 4)
            report["calls"] = call_count

            # 节省估算
            report["savings"] = self._estimate_savings(total_tokens, call_count)
        else:
            report["tokens"] = {"total": 0, "by_agent": {}, "by_model": {}}
            report["cost"] = 0.0
            report["calls"] = 0
            report["savings"] = {}

        # Mission 统计
        if self.tracer:
            stats = await self.tracer.get_mission_stats(days=1)
            report["missions"] = {
                "total": stats.get("total_missions", 0),
                "status": stats.get("status_distribution", {}),
                "steps": stats.get("total_steps", 0),
                "replans": stats.get("replan_count", 0),
            }
        else:
            report["missions"] = {"total": 0, "status": {}, "steps": 0, "replans": 0}

        return report

    async def weekly_report(self) -> dict:
        """
        生成周报（最近 7 天聚合）。

        Returns:
            {
                "period": "2025-01-01 ~ 2025-01-07",
                "daily_breakdown": [...],
                "totals": {"tokens": ..., "cost": ..., "calls": ..., "missions": ...},
                "trends": {...},
            }
        """
        today = date.today()
        daily_data = []

        total_tokens = 0
        total_cost = 0.0
        total_calls = 0

        for i in range(7):
            day = today - timedelta(days=6 - i)
            day_report = await self.daily_report(day)
            daily_data.append(day_report)
            total_tokens += day_report["tokens"]["total"]
            total_cost += day_report["cost"]
            total_calls += day_report["calls"]

        # 趋势：后半周 vs 前半周
        first_half = sum(d["tokens"]["total"] for d in daily_data[:3])
        second_half = sum(d["tokens"]["total"] for d in daily_data[4:])
        trend = "up" if second_half > first_half * 1.1 else (
            "down" if second_half < first_half * 0.9 else "stable"
        )

        start_date = (today - timedelta(days=6)).isoformat()
        end_date = today.isoformat()

        # Mission 统计（7 天）
        mission_stats = {}
        if self.tracer:
            mission_stats = await self.tracer.get_mission_stats(days=7)

        return {
            "period": f"{start_date} ~ {end_date}",
            "daily_breakdown": daily_data,
            "totals": {
                "tokens": total_tokens,
                "cost": round(total_cost, 4),
                "calls": total_calls,
                "missions": mission_stats.get("total_missions", 0),
            },
            "trends": {
                "token_trend": trend,
                "avg_daily_tokens": total_tokens // 7 if total_tokens else 0,
                "avg_daily_cost": round(total_cost / 7, 4),
            },
            "mission_stats": mission_stats,
        }

    # ── Agent 排行 ────────────────────────────────────────

    async def agent_ranking(
        self,
        target_date: date | None = None,
        period: str = "day",
    ) -> list[dict]:
        """
        Agent 消耗排行。

        Args:
            target_date: 目标日期
            period: "day" | "week"

        Returns:
            [{"agent_id": ..., "tokens": ..., "cost": ..., "calls": ..., "rank": ...}, ...]
        """
        if not self.tracker:
            return []

        if period == "week":
            return await self._agent_ranking_week()

        day = target_date or date.today()
        by_agent = await self.tracker.get_daily_by_agent(day, org_id=self.org_id)

        # 获取每个 agent 的调用次数和成本
        ranking = []
        for rank, (agent_id, tokens) in enumerate(
            sorted(by_agent.items(), key=lambda x: x[1], reverse=True), 1
        ):
            agent_detail = await self._get_agent_daily_detail(agent_id, day)
            ranking.append({
                "rank": rank,
                "agent_id": agent_id,
                "tokens": tokens,
                "cost": agent_detail.get("cost", 0.0),
                "calls": agent_detail.get("calls", 0),
                "avg_tokens_per_call": tokens // agent_detail["calls"]
                    if agent_detail.get("calls") else 0,
            })

        return ranking

    async def _agent_ranking_week(self) -> list[dict]:
        """近 7 天 Agent 排行。"""
        if not self.tracker:
            return []

        today = date.today()
        agent_totals: dict[str, dict] = {}

        for i in range(7):
            day = today - timedelta(days=i)
            by_agent = await self.tracker.get_daily_by_agent(day, org_id=self.org_id)
            for agent_id, tokens in by_agent.items():
                if agent_id not in agent_totals:
                    agent_totals[agent_id] = {"tokens": 0, "days_active": 0}
                agent_totals[agent_id]["tokens"] += tokens
                agent_totals[agent_id]["days_active"] += 1

        ranking = []
        for rank, (agent_id, data) in enumerate(
            sorted(agent_totals.items(), key=lambda x: x[1]["tokens"], reverse=True), 1
        ):
            ranking.append({
                "rank": rank,
                "agent_id": agent_id,
                "tokens": data["tokens"],
                "days_active": data["days_active"],
                "avg_daily_tokens": data["tokens"] // data["days_active"]
                    if data["days_active"] else 0,
            })

        return ranking

    async def _get_agent_daily_detail(self, agent_id: str, day: date) -> dict:
        """获取某 Agent 某日的详细统计。"""
        import aiosqlite

        await self.tracker.init()
        day_str = day.isoformat()

        org_clause = " AND org_id = ?" if self.org_id else ""
        org_params = (self.org_id,) if self.org_id else ()

        async with aiosqlite.connect(self.tracker.db_path) as db:
            cursor = await db.execute(
                f"""SELECT COUNT(*), COALESCE(SUM(cost), 0)
                   FROM token_usage
                   WHERE agent_id = ? AND timestamp LIKE ?{org_clause}""",
                (agent_id, f"{day_str}%", *org_params),
            )
            row = await cursor.fetchone()
            return {"calls": row[0], "cost": round(row[1], 4)}

    # ── 质量统计 ──────────────────────────────────────────

    async def quality_stats(self, days: int = 7) -> dict:
        """
        质量门控统计。

        Returns:
            {
                "period_days": 7,
                "quality_distribution": {"pass": N, "retry": N, ...},
                "pass_rate": 0.85,
                "replan_count": N,
                "avg_quality_score": 7.5,
            }
        """
        if not self.tracer:
            return {"period_days": days}

        stats = await self.tracer.get_mission_stats(days=days)
        quality_dist = stats.get("quality_distribution", {})

        total_decisions = sum(quality_dist.values()) if quality_dist else 0
        pass_count = quality_dist.get("pass", 0)
        pass_rate = pass_count / total_decisions if total_decisions else 0.0

        # 计算平均质量分
        import aiosqlite
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()

        avg_score = None
        await self.tracer.init()
        # org_id 过滤：通过 agent_id IN bundle 方式（mission_traces 无 org_id 列）
        org_agent_clause = ""
        org_agent_params: tuple = ()
        if self.org_id and hasattr(self, '_bundle_agent_ids') and self._bundle_agent_ids:
            placeholders = ",".join("?" for _ in self._bundle_agent_ids)
            org_agent_clause = f" AND agent_id IN ({placeholders})"
            org_agent_params = tuple(self._bundle_agent_ids)

        async with aiosqlite.connect(self.tracer.db_path) as db:
            cursor = await db.execute(
                f"""SELECT AVG(quality_score)
                   FROM mission_traces
                   WHERE event_type = 'step'
                   AND quality_score IS NOT NULL
                   AND timestamp >= ?{org_agent_clause}""",
                (cutoff, *org_agent_params),
            )
            row = await cursor.fetchone()
            if row and row[0] is not None:
                avg_score = round(row[0], 2)

        return {
            "period_days": days,
            "quality_distribution": quality_dist,
            "total_decisions": total_decisions,
            "pass_rate": round(pass_rate, 3),
            "replan_count": stats.get("replan_count", 0),
            "avg_quality_score": avg_score,
        }

    # ── 工具统计 ──────────────────────────────────────────

    async def tool_stats(self, days: int = 7) -> dict:
        """
        工具调用统计。

        Returns:
            {
                "period_days": 7,
                "total_calls": N,
                "by_tool": {"tool_name": {"calls": N, "success": N, "fail": N}},
                "success_rate": 0.95,
            }
        """
        if not self.tracer:
            return {"period_days": days}

        import aiosqlite
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()

        await self.tracer.init()
        async with aiosqlite.connect(self.tracer.db_path) as db:
            cursor = await db.execute(
                """SELECT content, metadata
                   FROM mission_traces
                   WHERE event_type = 'tool_call' AND timestamp >= ?""",
                (cutoff,),
            )
            rows = await cursor.fetchall()

        import json
        by_tool: dict[str, dict] = {}
        total_calls = 0
        total_success = 0

        for tool_name, meta_str in rows:
            total_calls += 1
            try:
                meta = json.loads(meta_str)
            except (json.JSONDecodeError, TypeError):
                meta = {}

            success = meta.get("success", True)
            if success:
                total_success += 1

            if tool_name not in by_tool:
                by_tool[tool_name] = {"calls": 0, "success": 0, "fail": 0}
            by_tool[tool_name]["calls"] += 1
            if success:
                by_tool[tool_name]["success"] += 1
            else:
                by_tool[tool_name]["fail"] += 1

        return {
            "period_days": days,
            "total_calls": total_calls,
            "by_tool": by_tool,
            "success_rate": round(total_success / total_calls, 3) if total_calls else 0.0,
        }

    # ── 技能统计 ──────────────────────────────────────────

    async def skill_stats(self, db_path: str | None = None) -> dict:
        """
        技能执行统计概览。

        Returns:
            {
                "total_records": N,
                "agents": N,
                "skills": N,
                "by_agent": [{"agent_id", "skill_count", "total_executions", "avg_score"}],
                "recent_milestones": [...],
            }
        """
        import aiosqlite

        path = db_path
        if not path and self.tracer:
            path = self.tracer.db_path
        if not path:
            return {"total_records": 0, "agents": 0, "skills": 0}

        try:
            async with aiosqlite.connect(path) as db:
                # 检查表是否存在
                cursor = await db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='skill_records'"
                )
                if not await cursor.fetchone():
                    return {"total_records": 0, "agents": 0, "skills": 0}

                # 概览
                cursor = await db.execute(
                    "SELECT COUNT(*), COUNT(DISTINCT agent_id), COUNT(DISTINCT skill_id) FROM skill_records"
                )
                row = await cursor.fetchone()
                total, agents, skills = row or (0, 0, 0)

                # 按 Agent 聚合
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
                by_agent = [dict(r) for r in await cursor.fetchall()]

                # 最近里程碑（level 变化）
                cursor = await db.execute("""
                    SELECT agent_id, skill_id, level_at_time, created_at
                    FROM skill_records
                    ORDER BY created_at DESC
                    LIMIT 20
                """)
                recent = [dict(r) for r in await cursor.fetchall()]

            return {
                "total_records": total,
                "agents": agents,
                "skills": skills,
                "by_agent": by_agent,
                "recent_records": recent,
            }
        except Exception as e:
            logger.warning("skill_stats 查询失败: %s", e)
            return {"total_records": 0, "agents": 0, "skills": 0, "error": str(e)}

    # ── 格式化输出 (Rich) ─────────────────────────────────

    def format_daily_report(self, report: dict) -> str:
        """将日报格式化为 Rich 可用的文本。"""
        lines = [
            f"**AgentForge 日报 — {report['date']}**\n",
            f"Token 总消耗: {report['tokens']['total']:,}",
            f"总成本: ${report['cost']:.4f}",
            f"LLM 调用次数: {report['calls']}",
        ]

        # 按 Agent
        by_agent = report["tokens"].get("by_agent", {})
        if by_agent:
            lines.append("\n**按 Agent:**")
            for agent, tokens in sorted(by_agent.items(), key=lambda x: x[1], reverse=True):
                lines.append(f"  {agent}: {tokens:,}")

        # 按 Model
        by_model = report["tokens"].get("by_model", {})
        if by_model:
            lines.append("\n**按模型:**")
            for model, tokens in sorted(by_model.items(), key=lambda x: x[1], reverse=True):
                lines.append(f"  {model}: {tokens:,}")

        # Mission
        missions = report.get("missions", {})
        if missions.get("total"):
            lines.append(f"\n**任务统计:**")
            lines.append(f"  总任务: {missions['total']}")
            for status, count in missions.get("status", {}).items():
                lines.append(f"  {status}: {count}")

        # 节省
        savings = report.get("savings", {})
        if savings.get("ratio"):
            lines.append(f"\n**Token 节省率: {savings['ratio']:.1%}**")

        return "\n".join(lines)

    def format_agent_ranking(self, ranking: list[dict]) -> str:
        """将 Agent 排行格式化。"""
        if not ranking:
            return "无 Agent 数据"

        lines = ["**Agent Token 消耗排行**\n"]
        for item in ranking:
            lines.append(
                f"  #{item['rank']} {item['agent_id']}: "
                f"{item['tokens']:,} tokens"
                + (f" (${item.get('cost', 0):.4f})" if item.get("cost") else "")
            )
        return "\n".join(lines)

    # ── 内部辅助 ──────────────────────────────────────────

    @staticmethod
    def _estimate_savings(actual_tokens: int, call_count: int) -> dict:
        """
        估算三级上下文的 Token 节省。

        假设全量加载（无三级策略）每次调用平均需要 3000 tokens 的 system prompt，
        而三级策略下平均约 1000 tokens。
        """
        if not call_count or not actual_tokens:
            return {}

        estimated_full_load = call_count * 3000
        actual_context = actual_tokens  # 实际总消耗包含 input+output
        # 粗略：context 部分约占 input 的 60%
        estimated_context = int(actual_context * 0.6)

        if estimated_full_load == 0:
            return {}

        saved = max(0, estimated_full_load - estimated_context)
        ratio = saved / estimated_full_load if estimated_full_load else 0

        return {
            "estimated_full_load": estimated_full_load,
            "actual_context_tokens": estimated_context,
            "saved_tokens": saved,
            "ratio": round(ratio, 3),
        }
