"""
AgentForge — 每日工位上下文存储

管理用户每日的工作重心、日程、跟进事项和工作项。
数据库：data/workstation.db
"""

from __future__ import annotations

import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).parent.parent / "data" / "workstation.db"

# ── DDL ──────────────────────────────────────────────────────────────────────

_DDL = """
CREATE TABLE IF NOT EXISTS daily_priorities (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL DEFAULT '',
    position_id TEXT NOT NULL,
    date        TEXT NOT NULL,          -- YYYY-MM-DD
    text        TEXT NOT NULL,
    priority    TEXT NOT NULL DEFAULT 'mid',   -- high | mid | low
    done        INTEGER NOT NULL DEFAULT 0,
    source      TEXT NOT NULL DEFAULT 'manual', -- manual | ai_suggest | from_meeting
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_schedule (
    id           TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL DEFAULT '',
    position_id  TEXT NOT NULL,
    date         TEXT NOT NULL,
    time         TEXT NOT NULL,         -- HH:MM
    title        TEXT NOT NULL,
    duration_min INTEGER DEFAULT 60,
    type         TEXT DEFAULT 'meeting', -- meeting | deadline | reminder
    done         INTEGER DEFAULT 0,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_followups (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL DEFAULT '',
    position_id TEXT NOT NULL,
    date        TEXT NOT NULL,
    text        TEXT NOT NULL,
    direction   TEXT NOT NULL DEFAULT 'waiting_them', -- waiting_them | waiting_me
    person      TEXT DEFAULT '',
    due_date    TEXT DEFAULT '',
    done        INTEGER DEFAULT 0,
    source      TEXT DEFAULT 'manual',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_items (
    id           TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL DEFAULT '',
    position_id  TEXT NOT NULL,
    title        TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'active', -- active | at_risk | blocked | done
    progress_pct INTEGER DEFAULT 0,
    due_date     TEXT DEFAULT '',
    milestone    TEXT DEFAULT '',
    note         TEXT DEFAULT '',
    tags         TEXT DEFAULT '[]',     -- JSON array
    sort_order   INTEGER DEFAULT 0,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS business_signals (
    id          TEXT PRIMARY KEY,
    position_id TEXT NOT NULL,
    user_id     TEXT NOT NULL DEFAULT '',
    metric_key  TEXT NOT NULL,
    value       REAL,
    value_text  TEXT DEFAULT '',
    direction   TEXT DEFAULT '',
    source      TEXT DEFAULT 'chat',
    context     TEXT DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pri_pos_date  ON daily_priorities(position_id, date);
CREATE INDEX IF NOT EXISTS idx_sch_pos_date  ON daily_schedule(position_id, date);
CREATE INDEX IF NOT EXISTS idx_fup_pos_date  ON daily_followups(position_id, date);
CREATE INDEX IF NOT EXISTS idx_wit_pos       ON work_items(position_id);
CREATE INDEX IF NOT EXISTS idx_bs_pos_metric ON business_signals(position_id, metric_key, created_at DESC);
"""


_db_initialized = False

@asynccontextmanager
async def _get_db():
    global _db_initialized
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(str(DB_PATH)) as db:
        db.row_factory = aiosqlite.Row
        if not _db_initialized:
            await db.executescript(_DDL)
            # 迁移：给旧表加 user_id 列
            for table in ("daily_priorities", "daily_schedule", "daily_followups", "work_items"):
                try:
                    await db.execute(f"ALTER TABLE {table} ADD COLUMN user_id TEXT NOT NULL DEFAULT ''")
                except Exception:
                    pass  # 列已存在
            # 迁移：给 work_items 加 note 列
            try:
                await db.execute("ALTER TABLE work_items ADD COLUMN note TEXT DEFAULT ''")
            except Exception:
                pass
            await db.commit()
            _db_initialized = True
        yield db


def _now() -> str:
    return datetime.utcnow().isoformat()


def _today() -> str:
    return date.today().isoformat()


# ── Priorities ───────────────────────────────────────────────────────────────

async def get_priorities(position_id: str, day: str | None = None) -> list[dict]:
    day = day or _today()
    async with _get_db() as db:
        async with db.execute(
            "SELECT * FROM daily_priorities WHERE position_id=? AND date=? ORDER BY sort_order, created_at",
            (position_id, day),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def add_priority(position_id: str, text: str, priority: str = "mid",
                       source: str = "manual", day: str | None = None,
                       user_id: str = "") -> dict:
    day = day or _today()
    now = _now()
    row = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "position_id": position_id,
        "date": day,
        "text": text,
        "priority": priority,
        "done": 0,
        "source": source,
        "sort_order": 0,
        "created_at": now,
        "updated_at": now,
    }
    async with _get_db() as db:
        await db.execute(
            """INSERT INTO daily_priorities
               (id,user_id,position_id,date,text,priority,done,source,sort_order,created_at,updated_at)
               VALUES (:id,:user_id,:position_id,:date,:text,:priority,:done,:source,:sort_order,:created_at,:updated_at)""",
            row,
        )
        await db.commit()
    return row


async def update_priority(item_id: str, updates: dict) -> bool:
    allowed = {"text", "priority", "done", "sort_order"}
    fields = {k: v for k, v in updates.items() if k in allowed}
    if not fields:
        return False
    fields["updated_at"] = _now()
    set_clause = ", ".join(f"{k}=:{k}" for k in fields)
    fields["id"] = item_id
    async with _get_db() as db:
        await db.execute(f"UPDATE daily_priorities SET {set_clause} WHERE id=:id", fields)
        await db.commit()
    return True


async def delete_priority(item_id: str) -> bool:
    async with _get_db() as db:
        await db.execute("DELETE FROM daily_priorities WHERE id=?", (item_id,))
        await db.commit()
    return True


# ── Schedule ─────────────────────────────────────────────────────────────────

async def get_schedule(position_id: str, day: str | None = None) -> list[dict]:
    day = day or _today()
    async with _get_db() as db:
        async with db.execute(
            "SELECT * FROM daily_schedule WHERE position_id=? AND date=? ORDER BY time",
            (position_id, day),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def add_schedule(position_id: str, time: str, title: str,
                       duration_min: int = 60, type_: str = "meeting",
                       day: str | None = None, user_id: str = "") -> dict:
    day = day or _today()
    now = _now()
    row = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "position_id": position_id,
        "date": day,
        "time": time,
        "title": title,
        "duration_min": duration_min,
        "type": type_,
        "done": 0,
        "created_at": now,
    }
    async with _get_db() as db:
        await db.execute(
            """INSERT INTO daily_schedule
               (id,user_id,position_id,date,time,title,duration_min,type,done,created_at)
               VALUES (:id,:user_id,:position_id,:date,:time,:title,:duration_min,:type,:done,:created_at)""",
            row,
        )
        await db.commit()
    return row


async def delete_schedule(item_id: str) -> bool:
    async with _get_db() as db:
        await db.execute("DELETE FROM daily_schedule WHERE id=?", (item_id,))
        await db.commit()
    return True


# ── Follow-ups ───────────────────────────────────────────────────────────────

async def get_followups(position_id: str, day: str | None = None) -> list[dict]:
    day = day or _today()
    async with _get_db() as db:
        async with db.execute(
            "SELECT * FROM daily_followups WHERE position_id=? AND date=? ORDER BY created_at",
            (position_id, day),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def add_followup(position_id: str, text: str, direction: str = "waiting_them",
                       person: str = "", due_date: str = "",
                       source: str = "manual", day: str | None = None,
                       user_id: str = "") -> dict:
    day = day or _today()
    now = _now()
    row = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "position_id": position_id,
        "date": day,
        "text": text,
        "direction": direction,
        "person": person,
        "due_date": due_date,
        "done": 0,
        "source": source,
        "created_at": now,
        "updated_at": now,
    }
    async with _get_db() as db:
        await db.execute(
            """INSERT INTO daily_followups
               (id,user_id,position_id,date,text,direction,person,due_date,done,source,created_at,updated_at)
               VALUES (:id,:user_id,:position_id,:date,:text,:direction,:person,:due_date,:done,:source,:created_at,:updated_at)""",
            row,
        )
        await db.commit()
    return row


async def update_followup(item_id: str, updates: dict) -> bool:
    allowed = {"text", "direction", "person", "due_date", "done"}
    fields = {k: v for k, v in updates.items() if k in allowed}
    if not fields:
        return False
    fields["updated_at"] = _now()
    set_clause = ", ".join(f"{k}=:{k}" for k in fields)
    fields["id"] = item_id
    async with _get_db() as db:
        await db.execute(f"UPDATE daily_followups SET {set_clause} WHERE id=:id", fields)
        await db.commit()
    return True


async def delete_followup(item_id: str) -> bool:
    async with _get_db() as db:
        await db.execute("DELETE FROM daily_followups WHERE id=?", (item_id,))
        await db.commit()
    return True


# ── Work Items ───────────────────────────────────────────────────────────────

async def get_work_items(position_id: str) -> list[dict]:
    async with _get_db() as db:
        async with db.execute(
            "SELECT * FROM work_items WHERE position_id=? ORDER BY sort_order, created_at",
            (position_id,),
        ) as cur:
            rows = [dict(r) for r in await cur.fetchall()]
    for r in rows:
        try:
            r["tags"] = json.loads(r["tags"])
        except Exception:
            r["tags"] = []
    return rows


async def add_work_item(position_id: str, title: str, status: str = "active",
                        progress_pct: int = 0, due_date: str = "",
                        milestone: str = "", tags: list[str] | None = None,
                        note: str = "", user_id: str = "") -> dict:
    now = _now()
    row = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "position_id": position_id,
        "title": title,
        "status": status,
        "progress_pct": progress_pct,
        "due_date": due_date,
        "milestone": milestone,
        "note": note,
        "tags": json.dumps(tags or []),
        "sort_order": 0,
        "created_at": now,
        "updated_at": now,
    }
    async with _get_db() as db:
        await db.execute(
            """INSERT INTO work_items
               (id,user_id,position_id,title,status,progress_pct,due_date,milestone,note,tags,sort_order,created_at,updated_at)
               VALUES (:id,:user_id,:position_id,:title,:status,:progress_pct,:due_date,:milestone,:note,:tags,:sort_order,:created_at,:updated_at)""",
            row,
        )
        await db.commit()
    row["tags"] = tags or []
    return row


async def update_work_item(item_id: str, updates: dict) -> bool:
    allowed = {"title", "status", "progress_pct", "due_date", "milestone", "sort_order"}
    fields = {k: v for k, v in updates.items() if k in allowed}
    if "tags" in updates:
        fields["tags"] = json.dumps(updates["tags"])
    if not fields:
        return False
    fields["updated_at"] = _now()
    set_clause = ", ".join(f"{k}=:{k}" for k in fields)
    fields["id"] = item_id
    async with _get_db() as db:
        await db.execute(f"UPDATE work_items SET {set_clause} WHERE id=:id", fields)
        await db.commit()
    return True


async def delete_work_item(item_id: str) -> bool:
    async with _get_db() as db:
        await db.execute("DELETE FROM work_items WHERE id=?", (item_id,))
        await db.commit()
    return True


# ── 聚合查询：获取某天完整上下文（单连接顺序查询，避免并发线程冲突）────────────

async def get_full_context(position_id: str, day: str | None = None, user_id: str = "") -> dict[str, Any]:
    day = day or _today()
    # 按 user_id 隔离数据；如果未传 user_id 则回退到 position_id 过滤
    if user_id:
        uid_filter = "user_id=?"
        uid_param = user_id
    else:
        uid_filter = "position_id=?"
        uid_param = position_id

    async with _get_db() as db:
        async with db.execute(
            f"SELECT * FROM daily_priorities WHERE {uid_filter} AND date=? ORDER BY sort_order, created_at",
            (uid_param, day),
        ) as cur:
            priorities = [dict(r) for r in await cur.fetchall()]

        async with db.execute(
            f"SELECT * FROM daily_schedule WHERE {uid_filter} AND date=? ORDER BY time",
            (uid_param, day),
        ) as cur:
            schedule = [dict(r) for r in await cur.fetchall()]

        async with db.execute(
            f"SELECT * FROM daily_followups WHERE {uid_filter} AND date=? ORDER BY created_at",
            (uid_param, day),
        ) as cur:
            followups = [dict(r) for r in await cur.fetchall()]

        async with db.execute(
            f"SELECT * FROM work_items WHERE {uid_filter} ORDER BY sort_order, created_at",
            (uid_param,),
        ) as cur:
            work_items_raw = [dict(r) for r in await cur.fetchall()]

    import json as _json
    for r in work_items_raw:
        try:
            r["tags"] = _json.loads(r["tags"])
        except Exception:
            r["tags"] = []

    return {
        "date": day,
        "priorities": priorities,
        "schedule": schedule,
        "followups": followups,
        "work_items": work_items_raw,
    }


# ── Business Signals ────────────────────────────────────────────────

async def add_business_signal(
    position_id: str,
    metric_key: str,
    value: float | None = None,
    value_text: str = "",
    direction: str = "",
    source: str = "chat",
    context: str = "",
    user_id: str = "",
) -> dict:
    now = _now()
    row = {
        "id": str(uuid.uuid4()),
        "position_id": position_id,
        "user_id": user_id,
        "metric_key": metric_key,
        "value": value,
        "value_text": value_text,
        "direction": direction,
        "source": source,
        "context": context,
        "created_at": now,
    }
    async with _get_db() as db:
        await db.execute(
            """INSERT INTO business_signals
               (id,position_id,user_id,metric_key,value,value_text,direction,source,context,created_at)
               VALUES (:id,:position_id,:user_id,:metric_key,:value,:value_text,:direction,:source,:context,:created_at)""",
            row,
        )
        await db.commit()
    return row


async def get_latest_signals(position_id: str, limit_per_metric: int = 1) -> dict[str, dict]:
    """获取每个指标的最新信号值。返回 {metric_key: {value, direction, created_at, ...}}"""
    async with _get_db() as db:
        async with db.execute(
            """SELECT * FROM business_signals
               WHERE position_id=?
               ORDER BY created_at DESC
               LIMIT 100""",
            (position_id,),
        ) as cur:
            rows = [dict(r) for r in await cur.fetchall()]

    # 每个 metric_key 只保留最新的
    latest: dict[str, dict] = {}
    for r in rows:
        key = r["metric_key"]
        if key not in latest:
            latest[key] = r
    return latest


async def get_signal_history(
    position_id: str, metric_key: str, days: int = 7,
) -> list[dict]:
    """获取某个指标最近 N 天的历史信号。"""
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    async with _get_db() as db:
        async with db.execute(
            """SELECT * FROM business_signals
               WHERE position_id=? AND metric_key=? AND created_at>=?
               ORDER BY created_at""",
            (position_id, metric_key, cutoff),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]
