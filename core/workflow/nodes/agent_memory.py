"""
AI Agent 对话记忆管理 — SQLite 存储，按 sessionKey 隔离。

支持:
  - window memory: 保留最近 N 轮对话
  - 自动清理超出窗口的旧消息
  - 线程安全 (aiosqlite)
"""

from __future__ import annotations

import json as _json
import time
from typing import Any

import aiosqlite

# 默认数据库路径（与 workflow store 同目录）
DEFAULT_DB_PATH = "data/agent_memory.db"

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS agent_conversations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_key TEXT    NOT NULL,
    role        TEXT    NOT NULL,
    content     TEXT    NOT NULL,
    tool_calls  TEXT,
    created_at  REAL    NOT NULL,
    UNIQUE(session_key, id)
);
CREATE INDEX IF NOT EXISTS idx_conv_session ON agent_conversations(session_key, created_at);
"""


class AgentMemory:
    """
    Agent 对话记忆管理器。

    用法:
        memory = AgentMemory()
        await memory.init()

        # 加载历史
        history = await memory.load("user_123", window_size=10)

        # 保存新消息
        await memory.save("user_123", [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi there"},
        ])
    """

    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        self._initialized = False

    async def init(self) -> None:
        """初始化数据库表。"""
        if self._initialized:
            return
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(_CREATE_TABLE)
            await db.commit()
        self._initialized = True

    async def load(
        self,
        session_key: str,
        window_size: int = 10,
    ) -> list[dict[str, Any]]:
        """
        加载最近 N 轮对话历史。

        Args:
            session_key: 会话隔离键
            window_size: 保留最近 N 条消息（不含 system）

        Returns:
            [{"role": "user", "content": "..."}, {"role": "assistant", "content": "..."}, ...]
        """
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT role, content, tool_calls
                FROM agent_conversations
                WHERE session_key = ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (session_key, window_size),
            )
            rows = await cursor.fetchall()

        # 反转为时间正序
        messages = []
        for row in reversed(rows):
            msg: dict[str, Any] = {"role": row["role"], "content": row["content"]}
            if row["tool_calls"]:
                try:
                    msg["tool_calls"] = _json.loads(row["tool_calls"])
                except _json.JSONDecodeError:
                    pass
            messages.append(msg)

        return messages

    async def save(
        self,
        session_key: str,
        messages: list[dict[str, Any]],
    ) -> None:
        """
        保存一组消息到对话历史。

        Args:
            session_key: 会话隔离键
            messages: 要保存的消息列表
        """
        await self.init()
        now = time.time()
        async with aiosqlite.connect(self.db_path) as db:
            for i, msg in enumerate(messages):
                role = msg.get("role", "user")
                content = msg.get("content", "")
                tool_calls = msg.get("tool_calls")
                tc_json = _json.dumps(tool_calls, ensure_ascii=False) if tool_calls else None

                await db.execute(
                    """
                    INSERT INTO agent_conversations (session_key, role, content, tool_calls, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (session_key, role, content, tc_json, now + i * 0.001),
                )
            await db.commit()

    async def clear(self, session_key: str) -> int:
        """清除指定会话的所有历史。返回删除条数。"""
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "DELETE FROM agent_conversations WHERE session_key = ?",
                (session_key,),
            )
            await db.commit()
            return cursor.rowcount

    async def trim(self, session_key: str, keep: int = 50) -> int:
        """裁剪历史，只保留最近 keep 条消息。返回删除条数。"""
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """
                DELETE FROM agent_conversations
                WHERE session_key = ? AND id NOT IN (
                    SELECT id FROM agent_conversations
                    WHERE session_key = ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                )
                """,
                (session_key, session_key, keep),
            )
            await db.commit()
            return cursor.rowcount
