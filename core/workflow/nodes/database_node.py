"""
批次 3 数据库节点 — 通用 SQL 数据库节点（MySQL / PostgreSQL / SQLite）。
"""

from __future__ import annotations

import json as _json
from typing import Any

from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
)
from core.workflow.registry import NodeType


class SqlDatabaseNode(NodeType):
    """通用 SQL 数据库节点 — 支持 MySQL / PostgreSQL / SQLite。"""

    description = NodeTypeDescription(
        name="sqlDatabase",
        display_name="SQL Database",
        description="Execute SQL queries on MySQL, PostgreSQL, or SQLite databases",
        icon="Database",
        group="database",
        color="#6366F1",
        subtitle='{{ $parameter.operation + " on " + $parameter.dbType }}',
        properties=[
            NodeProperty(
                name="dbType",
                display_name="Database Type",
                type=PropertyType.OPTIONS,
                default="sqlite",
                no_data_expression=True,
                options=[
                    PropertyOption("SQLite",     "sqlite",     "Local SQLite database file"),
                    PropertyOption("MySQL",      "mysql",      "MySQL / MariaDB server"),
                    PropertyOption("PostgreSQL", "postgresql", "PostgreSQL server"),
                ],
            ),
            # ── SQLite 连接 ──
            NodeProperty(
                name="sqlitePath",
                display_name="SQLite File Path",
                type=PropertyType.STRING,
                default="",
                placeholder="data/my_database.db",
                display_options=DisplayOptions(show={"dbType": ["sqlite"]}),
            ),
            # ── 远程数据库连接 ──
            NodeProperty(
                name="host",
                display_name="Host",
                type=PropertyType.STRING,
                default="localhost",
                display_options=DisplayOptions(show={"dbType": ["mysql", "postgresql"]}),
            ),
            NodeProperty(
                name="port",
                display_name="Port",
                type=PropertyType.NUMBER,
                default=3306,
                display_options=DisplayOptions(show={"dbType": ["mysql", "postgresql"]}),
            ),
            NodeProperty(
                name="database",
                display_name="Database Name",
                type=PropertyType.STRING,
                default="",
                display_options=DisplayOptions(show={"dbType": ["mysql", "postgresql"]}),
            ),
            NodeProperty(
                name="dbUser",
                display_name="Username",
                type=PropertyType.STRING,
                default="",
                display_options=DisplayOptions(show={"dbType": ["mysql", "postgresql"]}),
            ),
            NodeProperty(
                name="dbPassword",
                display_name="Password",
                type=PropertyType.STRING,
                default="",
                display_options=DisplayOptions(show={"dbType": ["mysql", "postgresql"]}),
            ),
            # ── 操作 ──
            NodeProperty(
                name="operation",
                display_name="Operation",
                type=PropertyType.OPTIONS,
                default="query",
                no_data_expression=True,
                options=[
                    PropertyOption("Query (SELECT)",  "query",   "Run a SELECT query and return rows"),
                    PropertyOption("Execute (DML)",   "execute", "Run INSERT/UPDATE/DELETE and return affected rows"),
                ],
            ),
            NodeProperty(
                name="sql",
                display_name="SQL",
                type=PropertyType.STRING,
                default="",
                required=True,
                type_options=TypeOptions(rows=6),
                placeholder="SELECT * FROM users WHERE status = ?",
                description="SQL statement — use ? for parameter placeholders",
            ),
            NodeProperty(
                name="parameters",
                display_name="Parameters",
                type=PropertyType.JSON,
                default="[]",
                description="JSON array of parameter values for ? placeholders",
            ),
            NodeProperty(
                name="maxRows",
                display_name="Max Rows",
                type=PropertyType.NUMBER,
                default=100,
                description="Maximum number of rows to return (query only)",
                type_options=TypeOptions(min_value=1, max_value=10000),
                display_options=DisplayOptions(show={"operation": ["query"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        p = node.parameters
        db_type = p.get("dbType", "sqlite")
        operation = p.get("operation", "query")
        sql = p.get("sql", "").strip()
        max_rows = int(p.get("maxRows", 100) or 100)

        # 解析参数
        params_raw = p.get("parameters", "[]")
        try:
            sql_params = _json.loads(params_raw) if isinstance(params_raw, str) else params_raw
        except _json.JSONDecodeError:
            sql_params = []
        if not isinstance(sql_params, list):
            sql_params = [sql_params]

        if not sql:
            return NodeOutput(items=[{"success": False, "error": "SQL statement is required"}])

        try:
            if db_type == "sqlite":
                return await self._exec_sqlite(p, operation, sql, sql_params, max_rows)
            elif db_type == "mysql":
                return await self._exec_mysql(p, operation, sql, sql_params, max_rows)
            elif db_type == "postgresql":
                return await self._exec_postgresql(p, operation, sql, sql_params, max_rows)
            else:
                return NodeOutput(items=[{"success": False, "error": f"Unsupported database type: {db_type}"}])
        except Exception as e:
            return NodeOutput(items=[{"success": False, "error": str(e)}])

    # ── SQLite ────────────────────────────────────────────────────────────

    async def _exec_sqlite(self, p: dict, op: str, sql: str, params: list, max_rows: int) -> NodeOutput:
        import aiosqlite

        db_path = p.get("sqlitePath", "")
        if not db_path:
            return NodeOutput(items=[{"success": False, "error": "SQLite file path is required"}])

        async with aiosqlite.connect(db_path) as db:
            db.row_factory = aiosqlite.Row
            if op == "query":
                cursor = await db.execute(sql, params)
                raw_rows = await cursor.fetchmany(max_rows)
                rows = [dict(r) for r in raw_rows]
                return NodeOutput(items=rows if rows else [{"_empty": True, "rowCount": 0}])
            else:
                cursor = await db.execute(sql, params)
                await db.commit()
                return NodeOutput(items=[{
                    "success": True,
                    "affectedRows": cursor.rowcount,
                    "lastRowId": cursor.lastrowid,
                }])

    # ── MySQL ─────────────────────────────────────────────────────────────

    async def _exec_mysql(self, p: dict, op: str, sql: str, params: list, max_rows: int) -> NodeOutput:
        try:
            import aiomysql
        except ImportError:
            return NodeOutput(items=[{"success": False, "error": "aiomysql not installed. Run: pip install aiomysql"}])

        conn = await aiomysql.connect(
            host=p.get("host", "localhost"),
            port=int(p.get("port", 3306) or 3306),
            user=p.get("dbUser", ""),
            password=p.get("dbPassword", ""),
            db=p.get("database", ""),
            charset="utf8mb4",
            connect_timeout=10,
        )
        try:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute(sql, params or None)
                if op == "query":
                    rows = await cur.fetchmany(max_rows)
                    return NodeOutput(items=list(rows) if rows else [{"_empty": True, "rowCount": 0}])
                else:
                    await conn.commit()
                    return NodeOutput(items=[{
                        "success": True,
                        "affectedRows": cur.rowcount,
                        "lastRowId": cur.lastrowid,
                    }])
        finally:
            conn.close()

    # ── PostgreSQL ────────────────────────────────────────────────────────

    async def _exec_postgresql(self, p: dict, op: str, sql: str, params: list, max_rows: int) -> NodeOutput:
        try:
            import asyncpg
        except ImportError:
            return NodeOutput(items=[{"success": False, "error": "asyncpg not installed. Run: pip install asyncpg"}])

        # asyncpg 使用 $1, $2 占位符，需要将 ? 转换
        pg_sql = sql
        idx = 0
        result_sql = []
        for ch in pg_sql:
            if ch == "?":
                idx += 1
                result_sql.append(f"${idx}")
            else:
                result_sql.append(ch)
        pg_sql = "".join(result_sql)

        conn = await asyncpg.connect(
            host=p.get("host", "localhost"),
            port=int(p.get("port", 5432) or 5432),
            user=p.get("dbUser", ""),
            password=p.get("dbPassword", ""),
            database=p.get("database", ""),
            timeout=10,
        )
        try:
            if op == "query":
                rows = await conn.fetch(pg_sql, *params)
                items = [dict(r) for r in rows[:max_rows]]
                return NodeOutput(items=items if items else [{"_empty": True, "rowCount": 0}])
            else:
                result = await conn.execute(pg_sql, *params)
                # result is a string like "UPDATE 3"
                affected = 0
                parts = result.split()
                if len(parts) >= 2 and parts[-1].isdigit():
                    affected = int(parts[-1])
                return NodeOutput(items=[{"success": True, "affectedRows": affected}])
        finally:
            await conn.close()
