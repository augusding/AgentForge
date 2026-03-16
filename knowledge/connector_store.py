"""
Knowledge Connector Store — 连接器配置与同步状态的持久化存储。

使用 SQLite（与 MemoryStore 共享 memories.db），包含三张表：
- knowledge_connectors    — 连接器配置
- knowledge_sync_state    — 同步状态
- knowledge_sync_logs     — 同步日志
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

import aiosqlite

from knowledge.connectors.base import ConnectorConfig, SyncLog, SyncState

logger = logging.getLogger(__name__)


class ConnectorStore:
    """连接器配置与同步状态的持久化层。"""

    def __init__(self, db_path: str = "data/memories.db"):
        self._db_path = db_path
        self._initialized = False

    async def _ensure_tables(self) -> None:
        """确保表结构存在。"""
        if self._initialized:
            return

        async with aiosqlite.connect(self._db_path) as db:
            # 连接器配置表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS knowledge_connectors (
                    id TEXT PRIMARY KEY,
                    org_id TEXT DEFAULT '',
                    connector_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    config TEXT DEFAULT '{}',
                    field_mapping TEXT DEFAULT '{}',
                    sync_strategy TEXT DEFAULT 'manual',
                    cron_expression TEXT DEFAULT '',
                    enabled INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_kc_org
                ON knowledge_connectors(org_id)
            """)

            # 同步状态表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS knowledge_sync_state (
                    connector_id TEXT PRIMARY KEY,
                    last_sync_at TEXT DEFAULT '',
                    last_sync_status TEXT DEFAULT 'idle',
                    last_sync_cursor TEXT DEFAULT '',
                    docs_total INTEGER DEFAULT 0,
                    docs_added INTEGER DEFAULT 0,
                    docs_updated INTEGER DEFAULT 0,
                    docs_deleted INTEGER DEFAULT 0,
                    error_message TEXT DEFAULT '',
                    FOREIGN KEY (connector_id) REFERENCES knowledge_connectors(id)
                        ON DELETE CASCADE
                )
            """)

            # 同步日志表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS knowledge_sync_logs (
                    id TEXT PRIMARY KEY,
                    connector_id TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT DEFAULT '',
                    status TEXT DEFAULT 'syncing',
                    docs_added INTEGER DEFAULT 0,
                    docs_updated INTEGER DEFAULT 0,
                    docs_deleted INTEGER DEFAULT 0,
                    errors TEXT DEFAULT '[]',
                    duration_seconds REAL DEFAULT 0.0,
                    FOREIGN KEY (connector_id) REFERENCES knowledge_connectors(id)
                        ON DELETE CASCADE
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_ksl_connector
                ON knowledge_sync_logs(connector_id, started_at DESC)
            """)

            await db.commit()
            self._initialized = True
            logger.info("ConnectorStore 表初始化完成")

    # ── 连接器 CRUD ────────────────────────────────

    async def create_connector(self, cfg: ConnectorConfig) -> ConnectorConfig:
        """创建新连接器。"""
        await self._ensure_tables()
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """INSERT INTO knowledge_connectors
                   (id, org_id, connector_type, name, config, field_mapping,
                    sync_strategy, cron_expression, enabled, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    cfg.id, cfg.org_id, cfg.connector_type, cfg.name,
                    json.dumps(cfg.config, ensure_ascii=False),
                    json.dumps(cfg.field_mapping, ensure_ascii=False),
                    cfg.sync_strategy, cfg.cron_expression,
                    1 if cfg.enabled else 0,
                    cfg.created_at, cfg.updated_at,
                ),
            )
            # 初始化同步状态
            await db.execute(
                """INSERT INTO knowledge_sync_state (connector_id)
                   VALUES (?)""",
                (cfg.id,),
            )
            await db.commit()
        logger.info("创建连接器: %s (%s)", cfg.name, cfg.id)
        return cfg

    async def update_connector(self, cfg: ConnectorConfig) -> None:
        """更新连接器配置。"""
        await self._ensure_tables()
        cfg.updated_at = datetime.utcnow().isoformat()
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """UPDATE knowledge_connectors
                   SET name=?, config=?, field_mapping=?, sync_strategy=?,
                       cron_expression=?, enabled=?, updated_at=?
                   WHERE id=? AND org_id=?""",
                (
                    cfg.name,
                    json.dumps(cfg.config, ensure_ascii=False),
                    json.dumps(cfg.field_mapping, ensure_ascii=False),
                    cfg.sync_strategy, cfg.cron_expression,
                    1 if cfg.enabled else 0,
                    cfg.updated_at, cfg.id, cfg.org_id,
                ),
            )
            await db.commit()

    async def delete_connector(self, connector_id: str, org_id: str = "") -> bool:
        """删除连接器及其关联数据。"""
        await self._ensure_tables()
        async with aiosqlite.connect(self._db_path) as db:
            cursor = await db.execute(
                "DELETE FROM knowledge_connectors WHERE id=? AND org_id=?",
                (connector_id, org_id),
            )
            # 级联删除会自动清理 sync_state 和 sync_logs
            await db.commit()
            deleted = cursor.rowcount > 0
        if deleted:
            logger.info("删除连接器: %s", connector_id)
        return deleted

    async def get_connector(self, connector_id: str, org_id: str = "") -> ConnectorConfig | None:
        """获取单个连接器配置。"""
        await self._ensure_tables()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM knowledge_connectors WHERE id=? AND org_id=?",
                (connector_id, org_id),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            return self._row_to_config(row)

    async def list_connectors(self, org_id: str = "") -> list[ConnectorConfig]:
        """列出组织下所有连接器。"""
        await self._ensure_tables()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM knowledge_connectors WHERE org_id=? ORDER BY created_at DESC",
                (org_id,),
            )
            rows = await cursor.fetchall()
            return [self._row_to_config(r) for r in rows]

    # ── 同步状态 ──────────────────────────────────

    async def get_sync_state(self, connector_id: str) -> SyncState | None:
        """获取同步状态。"""
        await self._ensure_tables()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM knowledge_sync_state WHERE connector_id=?",
                (connector_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            return SyncState(
                connector_id=row["connector_id"],
                last_sync_at=row["last_sync_at"] or "",
                last_sync_status=row["last_sync_status"] or "idle",
                last_sync_cursor=row["last_sync_cursor"] or "",
                docs_total=row["docs_total"] or 0,
                docs_added=row["docs_added"] or 0,
                docs_updated=row["docs_updated"] or 0,
                docs_deleted=row["docs_deleted"] or 0,
                error_message=row["error_message"] or "",
            )

    async def update_sync_state(self, state: SyncState) -> None:
        """更新同步状态。"""
        await self._ensure_tables()
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """UPDATE knowledge_sync_state
                   SET last_sync_at=?, last_sync_status=?, last_sync_cursor=?,
                       docs_total=?, docs_added=?, docs_updated=?, docs_deleted=?,
                       error_message=?
                   WHERE connector_id=?""",
                (
                    state.last_sync_at, state.last_sync_status,
                    state.last_sync_cursor, state.docs_total,
                    state.docs_added, state.docs_updated, state.docs_deleted,
                    state.error_message, state.connector_id,
                ),
            )
            await db.commit()

    # ── 同步日志 ──────────────────────────────────

    async def add_sync_log(self, log: SyncLog) -> None:
        """添加同步日志。"""
        await self._ensure_tables()
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """INSERT INTO knowledge_sync_logs
                   (id, connector_id, started_at, finished_at, status,
                    docs_added, docs_updated, docs_deleted, errors, duration_seconds)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    log.id, log.connector_id, log.started_at, log.finished_at,
                    log.status, log.docs_added, log.docs_updated, log.docs_deleted,
                    json.dumps(log.errors, ensure_ascii=False), log.duration_seconds,
                ),
            )
            await db.commit()

    async def get_sync_logs(
        self,
        connector_id: str,
        limit: int = 20,
    ) -> list[SyncLog]:
        """获取同步日志列表。"""
        await self._ensure_tables()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT * FROM knowledge_sync_logs
                   WHERE connector_id=?
                   ORDER BY started_at DESC LIMIT ?""",
                (connector_id, limit),
            )
            rows = await cursor.fetchall()
            return [
                SyncLog(
                    id=r["id"],
                    connector_id=r["connector_id"],
                    started_at=r["started_at"] or "",
                    finished_at=r["finished_at"] or "",
                    status=r["status"] or "syncing",
                    docs_added=r["docs_added"] or 0,
                    docs_updated=r["docs_updated"] or 0,
                    docs_deleted=r["docs_deleted"] or 0,
                    errors=json.loads(r["errors"] or "[]"),
                    duration_seconds=r["duration_seconds"] or 0.0,
                )
                for r in rows
            ]

    # ── 辅助 ──────────────────────────────────────

    @staticmethod
    def _row_to_config(row) -> ConnectorConfig:
        """将数据库行转为 ConnectorConfig。"""
        return ConnectorConfig(
            id=row["id"],
            org_id=row["org_id"] or "",
            connector_type=row["connector_type"],
            name=row["name"],
            config=json.loads(row["config"] or "{}"),
            field_mapping=json.loads(row["field_mapping"] or "{}"),
            sync_strategy=row["sync_strategy"] or "manual",
            cron_expression=row["cron_expression"] or "",
            enabled=bool(row["enabled"]),
            created_at=row["created_at"] or "",
            updated_at=row["updated_at"] or "",
        )
