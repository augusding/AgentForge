"""
AgentForge V3 — 共享记忆空间

跨 Agent 的三级共享记忆：
- squad: 小队级共享（同小队成员可见）
- project: 项目级共享（同一 Mission 参与者可见）
- org: 组织级共享（全局可见）
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from pathlib import Path

import aiosqlite

from core.models import SharedMemoryEntry

logger = logging.getLogger(__name__)

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS shared_memories (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    content TEXT NOT NULL,
    author TEXT NOT NULL,
    created_at TEXT NOT NULL,
    org_id TEXT DEFAULT '',
    user_id TEXT DEFAULT ''
)
"""

CREATE_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_shared_scope ON shared_memories(scope, scope_id)",
    "CREATE INDEX IF NOT EXISTS idx_shared_author ON shared_memories(author)",
    "CREATE INDEX IF NOT EXISTS idx_shared_created ON shared_memories(created_at DESC)",
]


class SharedMemory:
    """
    共享记忆空间。

    用法:
        shared = SharedMemory("data/memories.db")
        await shared.init()
        await shared.store("squad", "product-team", "新品A003上架成功", author="listing-specialist")
        entries = await shared.get("squad", "product-team", limit=10)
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
            for sql in CREATE_INDEX_SQL:
                await db.execute(sql)
            await db.commit()
        self._initialized = True
        logger.debug("SharedMemory 初始化完成: %s", self.db_path)

    # ── 写入 ──────────────────────────────────────────────

    async def store(
        self,
        scope: str,
        scope_id: str,
        content: str,
        author: str,
    ) -> SharedMemoryEntry:
        """
        写入共享记忆。

        Args:
            scope: "squad" | "project" | "org"
            scope_id: squad_id / project_id / "global"
            content: 内容
            author: 写入者 agent_id

        Returns:
            SharedMemoryEntry
        """
        await self.init()

        entry = SharedMemoryEntry(
            id=uuid.uuid4().hex[:12],
            scope=scope,
            scope_id=scope_id,
            content=content,
            author=author,
            created_at=datetime.now().isoformat(),
        )

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO shared_memories (id, scope, scope_id, content, author, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (entry.id, entry.scope, entry.scope_id, entry.content,
                 entry.author, entry.created_at),
            )
            await db.commit()

        logger.debug(
            "共享记忆: scope=%s/%s author=%s id=%s",
            scope, scope_id, author, entry.id,
        )
        return entry

    # ── 查询 ──────────────────────────────────────────────

    async def get(
        self,
        scope: str,
        scope_id: str,
        limit: int = 20,
    ) -> list[SharedMemoryEntry]:
        """获取指定范围的共享记忆。"""
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """SELECT id, scope, scope_id, content, author, created_at
                   FROM shared_memories
                   WHERE scope = ? AND scope_id = ?
                   ORDER BY created_at DESC
                   LIMIT ?""",
                (scope, scope_id, limit),
            )
            rows = await cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    async def get_for_agent(
        self,
        agent_id: str,
        squad_id: str = "",
        permission_level: int = 1,
        limit: int = 20,
    ) -> list[SharedMemoryEntry]:
        """
        获取 Agent 权限范围内的所有共享记忆。

        权限规则:
        - Level 1: 仅 org 级公开记忆
        - Level 2: org + 所属 squad 记忆
        - Level 3: 所有共享记忆
        """
        await self.init()
        entries: list[SharedMemoryEntry] = []

        async with aiosqlite.connect(self.db_path) as db:
            if permission_level >= 3:
                # 全部
                cursor = await db.execute(
                    """SELECT id, scope, scope_id, content, author, created_at
                       FROM shared_memories
                       ORDER BY created_at DESC LIMIT ?""",
                    (limit,),
                )
            elif permission_level >= 2 and squad_id:
                # org + 所属 squad
                cursor = await db.execute(
                    """SELECT id, scope, scope_id, content, author, created_at
                       FROM shared_memories
                       WHERE scope = 'org' OR (scope = 'squad' AND scope_id = ?)
                       ORDER BY created_at DESC LIMIT ?""",
                    (squad_id, limit),
                )
            else:
                # 仅 org
                cursor = await db.execute(
                    """SELECT id, scope, scope_id, content, author, created_at
                       FROM shared_memories
                       WHERE scope = 'org'
                       ORDER BY created_at DESC LIMIT ?""",
                    (limit,),
                )

            rows = await cursor.fetchall()
            entries = [self._row_to_entry(r) for r in rows]

        return entries

    async def get_by_author(self, author: str, limit: int = 20) -> list[SharedMemoryEntry]:
        """获取某 Agent 写入的所有共享记忆。"""
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """SELECT id, scope, scope_id, content, author, created_at
                   FROM shared_memories WHERE author = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (author, limit),
            )
            rows = await cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    # ── 删除 ──────────────────────────────────────────────

    async def delete(self, memory_id: str) -> bool:
        """删除单条共享记忆。"""
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM shared_memories WHERE id = ?", (memory_id,))
            await db.commit()
            return db.total_changes > 0

    async def clear_scope(self, scope: str, scope_id: str) -> int:
        """清空指定范围的共享记忆。"""
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "DELETE FROM shared_memories WHERE scope = ? AND scope_id = ?",
                (scope, scope_id),
            )
            await db.commit()
            deleted = db.total_changes
            logger.info("清空共享记忆: %s/%s deleted=%d", scope, scope_id, deleted)
            return deleted

    # ── 内部 ──────────────────────────────────────────────

    @staticmethod
    def _row_to_entry(row: tuple) -> SharedMemoryEntry:
        return SharedMemoryEntry(
            id=row[0],
            scope=row[1],
            scope_id=row[2],
            content=row[3],
            author=row[4],
            created_at=row[5],
        )
