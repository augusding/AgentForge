"""
工作流存储 — SQLite CRUD。

表结构:
- workflows: id, name, description, data(JSON), active, created_at, updated_at
- workflow_executions: id, workflow_id, status, data(JSON), created_at
- workflow_triggers: id, workflow_id, type, name, enabled, config(JSON), ...
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import aiosqlite

from core.workflow.types import Workflow

logger = logging.getLogger(__name__)

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS workflows (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    data TEXT NOT NULL,
    active INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    org_id TEXT DEFAULT '',
    user_id TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS workflow_executions (
    id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    data TEXT DEFAULT '{}',
    trigger_data TEXT DEFAULT '{}',
    started_at TEXT NOT NULL,
    ended_at TEXT DEFAULT '',
    user_id TEXT DEFAULT '',
    org_id TEXT DEFAULT '',
    FOREIGN KEY (workflow_id) REFERENCES workflows(id)
);

CREATE TABLE IF NOT EXISTS node_pinned_data (
    workflow_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '[]',
    pinned_at TEXT NOT NULL,
    PRIMARY KEY (workflow_id, node_id)
);

CREATE TABLE IF NOT EXISTS workflow_triggers (
    id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'schedule',
    name TEXT NOT NULL DEFAULT '',
    enabled INTEGER DEFAULT 1,
    rule TEXT DEFAULT 'cron',
    cron_expression TEXT DEFAULT '',
    interval_minutes INTEGER DEFAULT 60,
    run_at REAL DEFAULT 0,
    webhook_path TEXT DEFAULT '',
    webhook_method TEXT DEFAULT 'POST',
    webhook_secret TEXT DEFAULT '',
    last_run REAL DEFAULT 0,
    next_run REAL DEFAULT 0,
    run_count INTEGER DEFAULT 0,
    last_status TEXT DEFAULT '',
    created_by TEXT DEFAULT 'editor',
    created_at REAL DEFAULT 0,
    trigger_params TEXT DEFAULT '{}'
);
"""


class WorkflowStore:
    """工作流 SQLite 存储。"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._db: aiosqlite.Connection | None = None

    async def init(self) -> None:
        self._db = await aiosqlite.connect(self.db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(CREATE_SQL)
        await self._db.commit()
        # 迁移: 为已有表添加 org_id/user_id 列（幂等）
        await self._migrate_add_isolation_columns()
        logger.info("WorkflowStore initialized: %s", self.db_path)

    async def _migrate_add_isolation_columns(self) -> None:
        """向已有的 workflows/workflow_executions 表添加 org_id, user_id 列。"""
        assert self._db
        for table, cols in [
            ("workflows", ["org_id", "user_id"]),
            ("workflow_executions", ["org_id", "user_id"]),
        ]:
            existing = await self._db.execute_fetchall(f"PRAGMA table_info({table})")
            existing_names = {r["name"] for r in existing}
            for col in cols:
                if col not in existing_names:
                    await self._db.execute(
                        f"ALTER TABLE {table} ADD COLUMN {col} TEXT DEFAULT ''"
                    )
                    logger.info("Migration: added %s.%s column", table, col)
        await self._db.commit()

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    # ── Workflow CRUD ────────────────────────────────────

    async def list_workflows(self, org_id: str = "", user_id: str = "") -> list[dict[str, Any]]:
        assert self._db
        sql = "SELECT id, name, description, active, created_at, updated_at, org_id, user_id FROM workflows"
        conditions: list[str] = []
        params: list[str] = []
        if org_id:
            conditions.append("(org_id = ? OR org_id = '')")
            params.append(org_id)
        if user_id:
            conditions.append("(user_id = ? OR user_id = '')")
            params.append(user_id)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY updated_at DESC"
        rows = await self._db.execute_fetchall(sql, tuple(params))
        result = []
        # 单独查 data 字段提取节点数（data 是 JSON，只取 nodes 长度）
        data_rows = await self._db.execute_fetchall(
            "SELECT id, data FROM workflows",
        )
        node_counts: dict[str, int] = {}
        for dr in data_rows:
            try:
                d = json.loads(dr["data"])
                node_counts[dr["id"]] = len(d.get("nodes", []))
            except Exception:
                node_counts[dr["id"]] = 0

        for row in rows:
            result.append({
                "id": row["id"],
                "name": row["name"],
                "description": row["description"],
                "active": bool(row["active"]),
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
                "orgId": row["org_id"] if "org_id" in row.keys() else "",
                "userId": row["user_id"] if "user_id" in row.keys() else "",
                "nodeCount": node_counts.get(row["id"], 0),
            })
        return result

    async def get_workflow(self, workflow_id: str) -> Workflow | None:
        assert self._db
        row = await self._db.execute_fetchall(
            "SELECT * FROM workflows WHERE id = ?", (workflow_id,)
        )
        if not row:
            return None
        r = row[0]
        data = json.loads(r["data"])
        wf = Workflow.from_dict(data)
        wf.id = r["id"]
        wf.name = r["name"]
        wf.description = r["description"]
        wf.active = bool(r["active"])
        wf.created_at = r["created_at"]
        wf.updated_at = r["updated_at"]
        return wf

    async def save_workflow(
        self, workflow: Workflow, org_id: str = "", user_id: str = "",
    ) -> Workflow:
        assert self._db
        now = _now()
        if not workflow.created_at:
            workflow.created_at = now
        workflow.updated_at = now

        data_json = json.dumps(workflow.to_dict(), ensure_ascii=False)

        # Upsert（保留已有的 org_id/user_id，新建时写入）
        await self._db.execute(
            """INSERT INTO workflows (id, name, description, data, active, created_at, updated_at, org_id, user_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 name=excluded.name,
                 description=excluded.description,
                 data=excluded.data,
                 active=excluded.active,
                 updated_at=excluded.updated_at""",
            (workflow.id, workflow.name, workflow.description,
             data_json, int(workflow.active), workflow.created_at, workflow.updated_at,
             org_id, user_id),
        )
        await self._db.commit()
        return workflow

    async def delete_workflow(self, workflow_id: str) -> bool:
        assert self._db
        cursor = await self._db.execute(
            "DELETE FROM workflows WHERE id = ?", (workflow_id,)
        )
        await self._db.commit()
        return cursor.rowcount > 0

    # ── Execution records ────────────────────────────────

    async def save_execution(
        self,
        execution_id: str,
        workflow_id: str,
        status: str,
        data: dict | None = None,
        trigger_data: dict | None = None,
        user_id: str = "",
        org_id: str = "",
    ) -> None:
        assert self._db
        now = _now()
        await self._db.execute(
            """INSERT INTO workflow_executions (id, workflow_id, status, data, trigger_data, started_at, ended_at, user_id, org_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 status=excluded.status,
                 data=excluded.data,
                 ended_at=excluded.ended_at""",
            (execution_id, workflow_id, status,
             json.dumps(data or {}, ensure_ascii=False),
             json.dumps(trigger_data or {}, ensure_ascii=False),
             now, now if status in ("completed", "failed") else "",
             user_id, org_id),
        )
        await self._db.commit()

    async def get_execution(self, execution_id: str) -> dict | None:
        assert self._db
        rows = await self._db.execute_fetchall(
            "SELECT * FROM workflow_executions WHERE id = ?", (execution_id,)
        )
        if not rows:
            return None
        return dict(rows[0])

    async def list_executions(self, workflow_id: str = "", limit: int = 20) -> list[dict]:
        assert self._db
        if workflow_id:
            rows = await self._db.execute_fetchall(
                "SELECT * FROM workflow_executions WHERE workflow_id = ? ORDER BY started_at DESC LIMIT ?",
                (workflow_id, limit),
            )
        else:
            rows = await self._db.execute_fetchall(
                "SELECT * FROM workflow_executions ORDER BY started_at DESC LIMIT ?",
                (limit,),
            )
        return [dict(r) for r in rows]


    # ── Pin Data ─────────────────────────────────────────

    async def pin_node_data(self, workflow_id: str, node_id: str, data: list) -> None:
        """固定节点输出数据（Pin Data）。"""
        assert self._db
        await self._db.execute(
            """INSERT INTO node_pinned_data (workflow_id, node_id, data, pinned_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(workflow_id, node_id) DO UPDATE SET data=excluded.data, pinned_at=excluded.pinned_at""",
            (workflow_id, node_id, json.dumps(data, ensure_ascii=False), _now()),
        )
        await self._db.commit()

    async def unpin_node_data(self, workflow_id: str, node_id: str) -> bool:
        assert self._db
        cursor = await self._db.execute(
            "DELETE FROM node_pinned_data WHERE workflow_id=? AND node_id=?",
            (workflow_id, node_id),
        )
        await self._db.commit()
        return cursor.rowcount > 0

    async def get_pinned_data(self, workflow_id: str, node_id: str) -> list | None:
        assert self._db
        rows = await self._db.execute_fetchall(
            "SELECT data FROM node_pinned_data WHERE workflow_id=? AND node_id=?",
            (workflow_id, node_id),
        )
        if not rows:
            return None
        return json.loads(rows[0]["data"])

    async def list_pinned_nodes(self, workflow_id: str) -> dict[str, list]:
        """返回某工作流所有已 Pin 节点的数据 {node_id: items}。"""
        assert self._db
        rows = await self._db.execute_fetchall(
            "SELECT node_id, data FROM node_pinned_data WHERE workflow_id=?",
            (workflow_id,),
        )
        return {r["node_id"]: json.loads(r["data"]) for r in rows}


    # ── Trigger CRUD ────────────────────────────────────

    async def save_trigger(self, trigger) -> None:
        """Upsert 触发器记录。接受 WorkflowTrigger 或 dict。"""
        assert self._db
        if hasattr(trigger, "to_dict"):
            d = trigger.to_dict()
        else:
            d = trigger

        await self._db.execute(
            """INSERT INTO workflow_triggers
               (id, workflow_id, type, name, enabled, rule, cron_expression,
                interval_minutes, run_at, webhook_path, webhook_method, webhook_secret,
                last_run, next_run, run_count, last_status, created_by, created_at, trigger_params)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET
                 workflow_id=excluded.workflow_id, type=excluded.type, name=excluded.name,
                 enabled=excluded.enabled, rule=excluded.rule,
                 cron_expression=excluded.cron_expression,
                 interval_minutes=excluded.interval_minutes, run_at=excluded.run_at,
                 webhook_path=excluded.webhook_path, webhook_method=excluded.webhook_method,
                 webhook_secret=excluded.webhook_secret,
                 last_run=excluded.last_run, next_run=excluded.next_run,
                 run_count=excluded.run_count, last_status=excluded.last_status,
                 trigger_params=excluded.trigger_params""",
            (
                d["id"], d["workflow_id"], d["type"], d["name"],
                int(d.get("enabled", True)), d.get("rule", "cron"),
                d.get("cron_expression", ""), int(d.get("interval_minutes", 60)),
                d.get("run_at", 0), d.get("webhook_path", ""),
                d.get("webhook_method", "POST"), d.get("webhook_secret", ""),
                d.get("last_run", 0), d.get("next_run", 0),
                int(d.get("run_count", 0)), d.get("last_status", ""),
                d.get("created_by", "editor"), d.get("created_at", 0),
                json.dumps(d.get("trigger_params", {}), ensure_ascii=False),
            ),
        )
        await self._db.commit()

    async def get_trigger(self, trigger_id: str) -> dict | None:
        assert self._db
        rows = await self._db.execute_fetchall(
            "SELECT * FROM workflow_triggers WHERE id = ?", (trigger_id,)
        )
        if not rows:
            return None
        return self._trigger_row_to_dict(rows[0])

    async def delete_trigger(self, trigger_id: str) -> bool:
        assert self._db
        cursor = await self._db.execute(
            "DELETE FROM workflow_triggers WHERE id = ?", (trigger_id,)
        )
        await self._db.commit()
        return cursor.rowcount > 0

    async def list_triggers(self, workflow_id: str = "",
                            enabled_only: bool = False) -> list[dict]:
        assert self._db
        sql = "SELECT * FROM workflow_triggers"
        conditions = []
        params: list[Any] = []

        if workflow_id:
            conditions.append("workflow_id = ?")
            params.append(workflow_id)
        if enabled_only:
            conditions.append("enabled = 1")

        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY created_at DESC"

        rows = await self._db.execute_fetchall(sql, tuple(params))
        return [self._trigger_row_to_dict(r) for r in rows]

    async def search_triggers(self, name_query: str) -> list[dict]:
        """按名称模糊搜索触发器。"""
        assert self._db
        rows = await self._db.execute_fetchall(
            "SELECT * FROM workflow_triggers WHERE name LIKE ? ORDER BY created_at DESC",
            (f"%{name_query}%",),
        )
        return [self._trigger_row_to_dict(r) for r in rows]

    def _trigger_row_to_dict(self, row) -> dict:
        """将 DB row 转换为 dict, 解析 JSON 字段。"""
        d = dict(row)
        d["enabled"] = bool(d.get("enabled", 0))
        tp = d.get("trigger_params", "{}")
        if isinstance(tp, str):
            try:
                d["trigger_params"] = json.loads(tp)
            except (json.JSONDecodeError, TypeError):
                d["trigger_params"] = {}
        return d


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
