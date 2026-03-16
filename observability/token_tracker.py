"""
AgentForge V3 — Token 消耗追踪器

记录每次 LLM 调用的 token 消耗，支持按 agent/model/日期 聚合统计。
使用 aiosqlite 异步存储。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, date, timedelta
from pathlib import Path

import aiosqlite

logger = logging.getLogger(__name__)

# 粗略成本估算 (USD per 1M tokens) — input / output
MODEL_COSTS: dict[str, tuple[float, float]] = {
    # Anthropic
    "claude-haiku-4-5-20251001": (1.0, 5.0),
    "claude-sonnet-4-5-20250929": (3.0, 15.0),
    "claude-opus-4-6": (15.0, 75.0),
    # DeepSeek
    "deepseek-chat": (0.27, 1.10),
    # Qwen
    "qwen-max": (1.60, 6.40),
}

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS token_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    agent_id TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL,
    provider TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    cost REAL NOT NULL DEFAULT 0.0,
    mission_id TEXT NOT NULL DEFAULT '',
    duration REAL NOT NULL DEFAULT 0.0
)
"""

CREATE_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_token_timestamp ON token_usage(timestamp)",
    "CREATE INDEX IF NOT EXISTS idx_token_agent ON token_usage(agent_id)",
    "CREATE INDEX IF NOT EXISTS idx_token_model ON token_usage(model)",
]


class TokenTracker:
    """
    Token 消耗追踪器。

    用法:
        tracker = TokenTracker("data/memories.db")
        await tracker.init()
        await tracker.record("ceo", "claude-sonnet-4-5-20250929", "anthropic", 500, 200)
        daily = await tracker.get_daily_total()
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
            await db.execute(CREATE_TABLE_SQL)
            for idx_sql in CREATE_INDEX_SQL:
                await db.execute(idx_sql)
            # V14: 多租户隔离 — 加 org_id + user_id 列
            for col_name in ("org_id", "user_id"):
                try:
                    await db.execute(f"ALTER TABLE token_usage ADD COLUMN {col_name} TEXT DEFAULT ''")
                except Exception:
                    pass
            await db.execute("CREATE INDEX IF NOT EXISTS idx_token_org ON token_usage(org_id)")
            await db.execute("CREATE INDEX IF NOT EXISTS idx_token_user ON token_usage(user_id)")
            await db.commit()
        self._initialized = True
        logger.debug("TokenTracker 数据库初始化完成: %s", self.db_path)

    # ── 记录 ──────────────────────────────────────────────

    async def record(
        self,
        agent_id: str,
        model: str,
        provider: str,
        input_tokens: int,
        output_tokens: int,
        mission_id: str = "",
        duration: float = 0.0,
        org_id: str = "",
        user_id: str = "",
    ) -> None:
        """记录一次 LLM 调用的 token 消耗。"""
        await self.init()

        total = input_tokens + output_tokens
        cost = self._estimate_cost(model, input_tokens, output_tokens)
        now = datetime.now().isoformat()

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO token_usage
                   (timestamp, agent_id, model, provider, input_tokens, output_tokens,
                    total_tokens, cost, mission_id, duration, org_id, user_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (now, agent_id, model, provider, input_tokens, output_tokens,
                 total, cost, mission_id, duration, org_id, user_id),
            )
            await db.commit()

        logger.info(
            "Token记录: agent=%s model=%s in=%d out=%d cost=$%.4f org=%s",
            agent_id, model, input_tokens, output_tokens, cost, org_id,
        )

    # ── 查询 ──────────────────────────────────────────────

    # ── org_id 过滤辅助 ──────────────────────────────────

    @staticmethod
    def _org_filter(org_id: str) -> tuple[str, tuple]:
        """生成 org_id 过滤条件和参数。"""
        if org_id:
            return " AND org_id = ?", (org_id,)
        return "", ()

    async def get_daily_total(self, target_date: date | None = None, org_id: str = "") -> int:
        """获取某日总 token 消耗（默认今天）。"""
        await self.init()
        day = (target_date or date.today()).isoformat()
        org_clause, org_params = self._org_filter(org_id)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                f"SELECT COALESCE(SUM(total_tokens), 0) FROM token_usage WHERE timestamp LIKE ?{org_clause}",
                (f"{day}%", *org_params),
            )
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def get_daily_cost(self, target_date: date | None = None, org_id: str = "") -> float:
        """获取某日总成本（USD）。"""
        await self.init()
        day = (target_date or date.today()).isoformat()
        org_clause, org_params = self._org_filter(org_id)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                f"SELECT COALESCE(SUM(cost), 0) FROM token_usage WHERE timestamp LIKE ?{org_clause}",
                (f"{day}%", *org_params),
            )
            row = await cursor.fetchone()
            return row[0] if row else 0.0

    async def get_daily_by_agent(self, target_date: date | None = None, org_id: str = "") -> dict[str, int]:
        """按 agent 聚合某日 token 消耗。"""
        await self.init()
        day = (target_date or date.today()).isoformat()
        org_clause, org_params = self._org_filter(org_id)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                f"""SELECT agent_id, SUM(total_tokens)
                   FROM token_usage WHERE timestamp LIKE ?{org_clause}
                   GROUP BY agent_id ORDER BY SUM(total_tokens) DESC""",
                (f"{day}%", *org_params),
            )
            rows = await cursor.fetchall()
            return {row[0]: row[1] for row in rows}

    async def get_daily_by_model(self, target_date: date | None = None, org_id: str = "") -> dict[str, int]:
        """按 model 聚合某日 token 消耗。"""
        await self.init()
        day = (target_date or date.today()).isoformat()
        org_clause, org_params = self._org_filter(org_id)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                f"""SELECT model, SUM(total_tokens)
                   FROM token_usage WHERE timestamp LIKE ?{org_clause}
                   GROUP BY model ORDER BY SUM(total_tokens) DESC""",
                (f"{day}%", *org_params),
            )
            rows = await cursor.fetchall()
            return {row[0]: row[1] for row in rows}

    async def get_daily_call_count(self, target_date: date | None = None, org_id: str = "") -> int:
        """获取某日 LLM 调用次数。"""
        await self.init()
        day = (target_date or date.today()).isoformat()
        org_clause, org_params = self._org_filter(org_id)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                f"SELECT COUNT(*) FROM token_usage WHERE timestamp LIKE ?{org_clause}",
                (f"{day}%", *org_params),
            )
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def get_recent_records(self, limit: int = 20) -> list[dict]:
        """获取最近的调用记录。"""
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT timestamp, agent_id, model, provider,
                          input_tokens, output_tokens, total_tokens, cost, mission_id, duration
                   FROM token_usage ORDER BY id DESC LIMIT ?""",
                (limit,),
            )
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]

    # ── 周/月聚合 ──────────────────────────────────────────

    async def get_weekly_total(self, end_date: date | None = None) -> dict:
        """
        获取近 7 天的 token 消耗聚合。

        Returns:
            {"total_tokens": N, "total_cost": N, "total_calls": N, "daily": [{date, tokens, cost, calls}, ...]}
        """
        await self.init()
        end = end_date or date.today()
        daily = []
        total_tokens = 0
        total_cost = 0.0
        total_calls = 0

        for i in range(7):
            day = end - timedelta(days=6 - i)
            day_str = day.isoformat()
            async with aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    """SELECT COALESCE(SUM(total_tokens), 0),
                              COALESCE(SUM(cost), 0),
                              COUNT(*)
                       FROM token_usage WHERE timestamp LIKE ?""",
                    (f"{day_str}%",),
                )
                row = await cursor.fetchone()
                tokens, cost, calls = row[0], row[1], row[2]

            daily.append({"date": day_str, "tokens": tokens, "cost": round(cost, 4), "calls": calls})
            total_tokens += tokens
            total_cost += cost
            total_calls += calls

        return {
            "total_tokens": total_tokens,
            "total_cost": round(total_cost, 4),
            "total_calls": total_calls,
            "daily": daily,
        }

    async def get_monthly_total(self, year: int | None = None, month: int | None = None) -> dict:
        """
        获取某月的 token 消耗聚合。

        Returns:
            {"year": N, "month": N, "total_tokens": N, "total_cost": N, "total_calls": N,
             "by_agent": {...}, "by_model": {...}}
        """
        await self.init()
        now = date.today()
        y = year or now.year
        m = month or now.month
        prefix = f"{y}-{m:02d}"

        async with aiosqlite.connect(self.db_path) as db:
            # 总计
            cursor = await db.execute(
                """SELECT COALESCE(SUM(total_tokens), 0),
                          COALESCE(SUM(cost), 0),
                          COUNT(*)
                   FROM token_usage WHERE timestamp LIKE ?""",
                (f"{prefix}%",),
            )
            row = await cursor.fetchone()
            total_tokens, total_cost, total_calls = row[0], row[1], row[2]

            # 按 agent
            cursor = await db.execute(
                """SELECT agent_id, SUM(total_tokens), SUM(cost)
                   FROM token_usage WHERE timestamp LIKE ?
                   GROUP BY agent_id ORDER BY SUM(total_tokens) DESC""",
                (f"{prefix}%",),
            )
            by_agent = {r[0]: {"tokens": r[1], "cost": round(r[2], 4)} for r in await cursor.fetchall()}

            # 按 model
            cursor = await db.execute(
                """SELECT model, SUM(total_tokens), SUM(cost)
                   FROM token_usage WHERE timestamp LIKE ?
                   GROUP BY model ORDER BY SUM(total_tokens) DESC""",
                (f"{prefix}%",),
            )
            by_model = {r[0]: {"tokens": r[1], "cost": round(r[2], 4)} for r in await cursor.fetchall()}

        return {
            "year": y,
            "month": m,
            "total_tokens": total_tokens,
            "total_cost": round(total_cost, 4),
            "total_calls": total_calls,
            "by_agent": by_agent,
            "by_model": by_model,
        }

    async def get_agent_detail(
        self,
        agent_id: str,
        target_date: date | None = None,
    ) -> dict:
        """
        获取某 Agent 某日的详细统计。

        Returns:
            {"agent_id": ..., "tokens": ..., "cost": ..., "calls": ..., "by_model": {...}}
        """
        await self.init()
        day = (target_date or date.today()).isoformat()

        async with aiosqlite.connect(self.db_path) as db:
            # 总计
            cursor = await db.execute(
                """SELECT COALESCE(SUM(total_tokens), 0),
                          COALESCE(SUM(cost), 0),
                          COUNT(*)
                   FROM token_usage
                   WHERE agent_id = ? AND timestamp LIKE ?""",
                (agent_id, f"{day}%"),
            )
            row = await cursor.fetchone()

            # 按模型
            cursor = await db.execute(
                """SELECT model, SUM(total_tokens), SUM(cost), COUNT(*)
                   FROM token_usage
                   WHERE agent_id = ? AND timestamp LIKE ?
                   GROUP BY model ORDER BY SUM(total_tokens) DESC""",
                (agent_id, f"{day}%"),
            )
            by_model = {
                r[0]: {"tokens": r[1], "cost": round(r[2], 4), "calls": r[3]}
                for r in await cursor.fetchall()
            }

        return {
            "agent_id": agent_id,
            "date": day,
            "tokens": row[0],
            "cost": round(row[1], 4),
            "calls": row[2],
            "by_model": by_model,
        }

    async def get_savings_estimate(self, target_date: date | None = None) -> dict:
        """
        估算三级上下文带来的 Token 节省。

        假设全量加载每次 ~3000 tokens system prompt，
        三级策略实际平均 ~1000 tokens。
        """
        await self.init()
        day = (target_date or date.today()).isoformat()

        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """SELECT COUNT(*), COALESCE(SUM(input_tokens), 0)
                   FROM token_usage WHERE timestamp LIKE ?""",
                (f"{day}%",),
            )
            row = await cursor.fetchone()
            call_count, total_input = row[0], row[1]

        if not call_count:
            return {"call_count": 0, "saved_tokens": 0, "ratio": 0.0}

        estimated_full = call_count * 3000
        estimated_actual_context = int(total_input * 0.6)
        saved = max(0, estimated_full - estimated_actual_context)
        ratio = saved / estimated_full if estimated_full else 0.0

        return {
            "call_count": call_count,
            "estimated_full_load": estimated_full,
            "actual_context_tokens": estimated_actual_context,
            "saved_tokens": saved,
            "ratio": round(ratio, 3),
        }

    # ── 内部 ──────────────────────────────────────────────

    @staticmethod
    def _estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
        """估算调用成本 (USD)。"""
        rates = MODEL_COSTS.get(model)
        if not rates:
            return 0.0
        input_rate, output_rate = rates
        return (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000
