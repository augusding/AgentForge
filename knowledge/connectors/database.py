"""
数据库连接器 — 从关系型数据库中提取知识。

支持：MySQL / PostgreSQL / SQLite / SQL Server
低代码方式：用户选表+选字段 或 写自定义 SQL

字段映射：
  title_column   → 文档标题
  content_columns → 拼接为文档正文（多字段用换行连接）
  id_column       → 源唯一标识（增量检测用）
  updated_column  → 更新时间字段（增量同步用）
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any

from knowledge.connectors.base import (
    BaseConnector,
    ConfigFieldDef,
    Document,
    FetchResult,
    SchemaField,
    SourceSchema,
    TestResult,
    registry,
)

logger = logging.getLogger(__name__)

# 数据库驱动映射（按需导入）
DB_DRIVERS = {
    "mysql": {"module": "aiomysql", "sync_module": "pymysql"},
    "postgresql": {"module": "asyncpg", "sync_module": "psycopg2"},
    "sqlite": {"module": "aiosqlite", "sync_module": "sqlite3"},
    "sqlserver": {"module": "aioodbc", "sync_module": "pyodbc"},
}


class DatabaseConnector(BaseConnector):
    """关系型数据库连接器。"""

    connector_type = "database"
    display_name = "数据库"
    icon = "🗄️"
    description = "连接 MySQL/PostgreSQL/SQLite/SQL Server，通过选表或自定义 SQL 提取数据作为知识"

    @classmethod
    def get_config_fields(cls) -> list[ConfigFieldDef]:
        return [
            ConfigFieldDef(
                key="db_type",
                field_type="select",
                title="数据库类型",
                required=True,
                options=[
                    {"value": "mysql", "label": "MySQL"},
                    {"value": "postgresql", "label": "PostgreSQL"},
                    {"value": "sqlite", "label": "SQLite"},
                    {"value": "sqlserver", "label": "SQL Server"},
                ],
                group="连接信息",
            ),
            ConfigFieldDef(
                key="host",
                field_type="string",
                title="主机地址",
                placeholder="localhost 或 192.168.1.100",
                required=True,
                group="连接信息",
                help_text="SQLite 填写数据库文件路径",
            ),
            ConfigFieldDef(
                key="port",
                field_type="number",
                title="端口",
                default=3306,
                group="连接信息",
                help_text="MySQL: 3306, PostgreSQL: 5432, SQL Server: 1433",
            ),
            ConfigFieldDef(
                key="database",
                field_type="string",
                title="数据库名",
                placeholder="my_database",
                required=True,
                group="连接信息",
            ),
            ConfigFieldDef(
                key="username",
                field_type="string",
                title="用户名",
                group="连接信息",
            ),
            ConfigFieldDef(
                key="password",
                field_type="password",
                title="密码",
                group="连接信息",
            ),
            ConfigFieldDef(
                key="query_mode",
                field_type="select",
                title="数据提取方式",
                required=True,
                default="table",
                options=[
                    {"value": "table", "label": "选择表（低代码）"},
                    {"value": "sql", "label": "自定义 SQL"},
                ],
                group="数据范围",
                help_text="选择表模式会自动生成 SELECT 查询",
            ),
            ConfigFieldDef(
                key="table_name",
                field_type="string",
                title="数据表名",
                placeholder="articles",
                group="数据范围",
                help_text="选择表模式下填写。获取表列表请先「测试连接」",
            ),
            ConfigFieldDef(
                key="custom_sql",
                field_type="code",
                title="自定义 SQL",
                language="sql",
                placeholder="SELECT id, title, content, updated_at FROM articles WHERE status = 'published'",
                group="数据范围",
                help_text="自定义查询语句，禁止使用 DROP/DELETE/UPDATE 等写操作",
            ),
            ConfigFieldDef(
                key="page_size",
                field_type="number",
                title="每次拉取行数",
                default=500,
                group="高级设置",
                help_text="分页拉取数据，防止内存溢出",
            ),
        ]

    async def test_connection(self, config: dict) -> TestResult:
        """测试数据库连接。"""
        db_type = config.get("db_type", "")
        if not db_type:
            return TestResult(success=False, message="未选择数据库类型")

        try:
            conn = await self._get_connection(config)
            tables = await self._list_tables(conn, config)
            await self._close_connection(conn, config)

            return TestResult(
                success=True,
                message=f"连接成功: {config.get('database', '')} ({len(tables)} 张表)",
                details={"tables": tables, "db_type": db_type},
            )
        except ImportError as e:
            driver = DB_DRIVERS.get(db_type, {}).get("sync_module", "")
            return TestResult(
                success=False,
                message=f"缺少数据库驱动: pip install {driver}",
            )
        except Exception as e:
            return TestResult(success=False, message=f"连接失败: {e}")

    async def fetch_schema(self, config: dict) -> SourceSchema:
        """获取数据库表结构信息。"""
        try:
            conn = await self._get_connection(config)
            tables_info = await self._get_tables_with_fields(conn, config)
            await self._close_connection(conn, config)
            return SourceSchema(tables=tables_info)
        except Exception as e:
            logger.warning("获取 Schema 失败: %s", e)
            return SourceSchema()

    async def fetch_data(
        self,
        config: dict,
        field_mapping: dict,
        last_cursor: str = "",
    ) -> FetchResult:
        """
        从数据库拉取数据。

        field_mapping 格式：
        {
            "id_column": "id",
            "title_column": "title",
            "content_columns": ["content", "summary"],
            "updated_column": "updated_at"
        }

        cursor 格式：
        {"last_updated": "2024-01-01T00:00:00", "last_id": 12345}
        """
        try:
            conn = await self._get_connection(config)
            result = await self._execute_fetch(conn, config, field_mapping, last_cursor)
            await self._close_connection(conn, config)
            return result
        except Exception as e:
            logger.error("数据拉取失败: %s", e)
            return FetchResult(errors=[str(e)])

    # ── 数据库连接管理 ──────────────────────────────

    async def _get_connection(self, config: dict) -> Any:
        """获取数据库连接（统一接口，内部按类型分发）。"""
        db_type = config.get("db_type", "")

        if db_type == "sqlite":
            return await self._connect_sqlite(config)
        elif db_type == "mysql":
            return await self._connect_mysql(config)
        elif db_type == "postgresql":
            return await self._connect_postgresql(config)
        elif db_type == "sqlserver":
            return await self._connect_sqlserver(config)
        else:
            raise ValueError(f"不支持的数据库类型: {db_type}")

    async def _connect_sqlite(self, config: dict) -> Any:
        import aiosqlite
        db_path = config.get("host", "") or config.get("database", "")
        conn = await aiosqlite.connect(db_path)
        conn.row_factory = aiosqlite.Row
        return conn

    async def _connect_mysql(self, config: dict) -> Any:
        try:
            import aiomysql
            conn = await aiomysql.connect(
                host=config.get("host", "localhost"),
                port=int(config.get("port", 3306)),
                db=config.get("database", ""),
                user=config.get("username", ""),
                password=config.get("password", ""),
                charset="utf8mb4",
                cursorclass=aiomysql.DictCursor,
            )
            return conn
        except ImportError:
            # 回退到同步驱动
            import pymysql
            conn = pymysql.connect(
                host=config.get("host", "localhost"),
                port=int(config.get("port", 3306)),
                database=config.get("database", ""),
                user=config.get("username", ""),
                password=config.get("password", ""),
                charset="utf8mb4",
                cursorclass=pymysql.cursors.DictCursor,
            )
            return conn

    async def _connect_postgresql(self, config: dict) -> Any:
        try:
            import asyncpg
            conn = await asyncpg.connect(
                host=config.get("host", "localhost"),
                port=int(config.get("port", 5432)),
                database=config.get("database", ""),
                user=config.get("username", ""),
                password=config.get("password", ""),
            )
            return conn
        except ImportError:
            import psycopg2
            import psycopg2.extras
            conn = psycopg2.connect(
                host=config.get("host", "localhost"),
                port=int(config.get("port", 5432)),
                dbname=config.get("database", ""),
                user=config.get("username", ""),
                password=config.get("password", ""),
            )
            return conn

    async def _connect_sqlserver(self, config: dict) -> Any:
        import pyodbc
        conn_str = (
            f"DRIVER={{ODBC Driver 17 for SQL Server}};"
            f"SERVER={config.get('host', 'localhost')},{config.get('port', 1433)};"
            f"DATABASE={config.get('database', '')};"
            f"UID={config.get('username', '')};"
            f"PWD={config.get('password', '')}"
        )
        conn = await asyncio.to_thread(pyodbc.connect, conn_str)
        return conn

    async def _close_connection(self, conn: Any, config: dict) -> None:
        """关闭连接。"""
        try:
            if hasattr(conn, "close"):
                result = conn.close()
                if asyncio.iscoroutine(result):
                    await result
        except Exception as e:
            logger.debug("关闭连接时出错: %s", e)

    # ── 表信息查询 ────────────────────────────────

    async def _list_tables(self, conn: Any, config: dict) -> list[str]:
        """列出所有用户表名。"""
        db_type = config.get("db_type", "")
        rows = await self._execute_query(conn, config, self._table_list_sql(db_type, config))
        return [self._get_first_value(row) for row in rows if self._get_first_value(row)]

    async def _get_tables_with_fields(self, conn: Any, config: dict) -> list[dict]:
        """获取表结构（表名+字段列表+行数）。"""
        db_type = config.get("db_type", "")
        tables = await self._list_tables(conn, config)

        result = []
        for table in tables[:50]:  # 最多 50 张表
            try:
                fields = await self._get_table_fields(conn, config, table)
                # 获取行数（近似值）
                count_rows = await self._execute_query(
                    conn, config, f"SELECT COUNT(*) as cnt FROM {self._quote_ident(table, db_type)}"
                )
                row_count = self._get_first_value(count_rows[0]) if count_rows else 0

                result.append({
                    "name": table,
                    "fields": [
                        {"name": f["name"], "type": f["type"], "sample": f.get("sample", "")}
                        for f in fields
                    ],
                    "row_count": row_count,
                })
            except Exception as e:
                logger.debug("获取表 %s 结构失败: %s", table, e)

        return result

    async def _get_table_fields(self, conn: Any, config: dict, table: str) -> list[dict]:
        """获取表字段信息。"""
        db_type = config.get("db_type", "")

        if db_type == "sqlite":
            rows = await self._execute_query(conn, config, f"PRAGMA table_info({table})")
            return [{"name": r["name"] if isinstance(r, dict) else r[1],
                      "type": r["type"] if isinstance(r, dict) else r[2]} for r in rows]
        elif db_type == "mysql":
            rows = await self._execute_query(
                conn, config,
                f"SHOW COLUMNS FROM {self._quote_ident(table, db_type)}"
            )
            return [{"name": r.get("Field", ""), "type": r.get("Type", "")} for r in rows]
        elif db_type == "postgresql":
            rows = await self._execute_query(
                conn, config,
                f"SELECT column_name, data_type FROM information_schema.columns "
                f"WHERE table_name = '{table}' ORDER BY ordinal_position"
            )
            return [{"name": self._get_row_value(r, 0), "type": self._get_row_value(r, 1)} for r in rows]
        elif db_type == "sqlserver":
            rows = await self._execute_query(
                conn, config,
                f"SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                f"WHERE TABLE_NAME = '{table}' ORDER BY ORDINAL_POSITION"
            )
            return [{"name": self._get_row_value(r, 0), "type": self._get_row_value(r, 1)} for r in rows]

        return []

    # ── 数据拉取 ──────────────────────────────────

    async def _execute_fetch(
        self,
        conn: Any,
        config: dict,
        field_mapping: dict,
        last_cursor: str,
    ) -> FetchResult:
        """执行数据拉取。"""
        db_type = config.get("db_type", "")
        query_mode = config.get("query_mode", "table")
        page_size = int(config.get("page_size", 500))

        # 解析游标
        cursor_data = {}
        if last_cursor:
            try:
                cursor_data = json.loads(last_cursor)
            except json.JSONDecodeError:
                pass

        # 构建查询 SQL
        if query_mode == "sql":
            base_sql = config.get("custom_sql", "").strip()
            if not base_sql:
                return FetchResult(errors=["未提供自定义 SQL"])
            # 安全检查：禁止写操作
            sql_upper = base_sql.upper()
            for kw in ("DROP", "DELETE", "UPDATE", "INSERT", "ALTER", "TRUNCATE", "CREATE"):
                if kw in sql_upper.split():
                    return FetchResult(errors=[f"安全限制: SQL 中不允许使用 {kw}"])
        else:
            table = config.get("table_name", "")
            if not table:
                return FetchResult(errors=["未指定数据表"])
            base_sql = f"SELECT * FROM {self._quote_ident(table, db_type)}"

        # 增量过滤
        updated_col = field_mapping.get("updated_column", "")
        last_updated = cursor_data.get("last_updated", "")

        if updated_col and last_updated:
            # 附加增量条件
            if "WHERE" in base_sql.upper():
                base_sql += f" AND {self._quote_ident(updated_col, db_type)} > '{last_updated}'"
            else:
                base_sql += f" WHERE {self._quote_ident(updated_col, db_type)} > '{last_updated}'"

        # 添加排序和分页
        if updated_col:
            base_sql += f" ORDER BY {self._quote_ident(updated_col, db_type)} ASC"
        base_sql += f" LIMIT {page_size}"

        # 执行查询
        rows = await self._execute_query(conn, config, base_sql)

        # 转换为 Document
        id_col = field_mapping.get("id_column", "")
        title_col = field_mapping.get("title_column", "")
        content_cols = field_mapping.get("content_columns", [])

        documents: list[Document] = []
        new_last_updated = last_updated

        for row in rows:
            row_dict = self._row_to_dict(row)

            # 提取 ID
            source_id = str(row_dict.get(id_col, "")) if id_col else str(hash(str(row_dict)))

            # 提取标题
            title = str(row_dict.get(title_col, "")) if title_col else source_id

            # 提取内容（拼接多个字段）
            if content_cols:
                content_parts = []
                for col in content_cols:
                    val = row_dict.get(col, "")
                    if val:
                        content_parts.append(f"{col}: {val}" if len(content_cols) > 1 else str(val))
                content = "\n\n".join(content_parts)
            else:
                # 无字段映射时，拼接所有字段
                content = "\n".join(f"{k}: {v}" for k, v in row_dict.items() if v)

            if not content.strip():
                continue

            # 更新时间
            updated_val = str(row_dict.get(updated_col, "")) if updated_col else ""
            if updated_val and updated_val > new_last_updated:
                new_last_updated = updated_val

            documents.append(Document(
                source_id=source_id,
                title=title,
                content=content,
                source_type="db_row",
                metadata={
                    "db_type": db_type,
                    "table": config.get("table_name", "custom_sql"),
                    "row_data": {k: str(v)[:200] for k, v in row_dict.items()},
                },
                updated_at=updated_val,
            ))

        # 构建新游标
        new_cursor = json.dumps({
            "last_updated": new_last_updated,
        }, ensure_ascii=False)

        has_more = len(rows) >= page_size

        return FetchResult(
            documents=documents,
            new_cursor=new_cursor,
            has_more=has_more,
            errors=[],
        )

    # ── SQL 工具方法 ──────────────────────────────

    async def _execute_query(self, conn: Any, config: dict, sql: str) -> list:
        """统一执行 SQL 查询。"""
        db_type = config.get("db_type", "")

        try:
            if db_type == "sqlite":
                # aiosqlite
                cursor = await conn.execute(sql)
                rows = await cursor.fetchall()
                # 转换为 dict
                if rows and hasattr(cursor, "description") and cursor.description:
                    cols = [d[0] for d in cursor.description]
                    return [dict(zip(cols, row)) for row in rows]
                return rows

            elif db_type == "mysql":
                if hasattr(conn, "cursor") and asyncio.iscoroutinefunction(getattr(conn, "cursor", None)):
                    # aiomysql
                    async with conn.cursor() as cur:
                        await cur.execute(sql)
                        return await cur.fetchall()
                else:
                    # pymysql (同步)
                    def _run():
                        with conn.cursor() as cur:
                            cur.execute(sql)
                            return cur.fetchall()
                    return await asyncio.to_thread(_run)

            elif db_type == "postgresql":
                if hasattr(conn, "fetch"):
                    # asyncpg
                    rows = await conn.fetch(sql)
                    return [dict(r) for r in rows]
                else:
                    # psycopg2 (同步)
                    def _run():
                        with conn.cursor() as cur:
                            cur.execute(sql)
                            cols = [d[0] for d in cur.description]
                            return [dict(zip(cols, row)) for row in cur.fetchall()]
                    return await asyncio.to_thread(_run)

            elif db_type == "sqlserver":
                # pyodbc (同步)
                def _run():
                    cursor = conn.cursor()
                    cursor.execute(sql)
                    cols = [d[0] for d in cursor.description]
                    rows = cursor.fetchall()
                    return [dict(zip(cols, row)) for row in rows]
                return await asyncio.to_thread(_run)

        except Exception as e:
            logger.error("SQL 执行失败: %s — %s", sql[:200], e)
            raise

        return []

    @staticmethod
    def _table_list_sql(db_type: str, config: dict) -> str:
        """获取表列表的 SQL。"""
        if db_type == "sqlite":
            return "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        elif db_type == "mysql":
            return "SHOW TABLES"
        elif db_type == "postgresql":
            return ("SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public' ORDER BY tablename")
        elif db_type == "sqlserver":
            return "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE = 'BASE TABLE'"
        return ""

    @staticmethod
    def _quote_ident(name: str, db_type: str) -> str:
        """引用标识符（防 SQL 注入）。"""
        # 基本清理：移除危险字符
        clean = name.replace("`", "").replace('"', "").replace("'", "").replace(";", "")
        if db_type in ("mysql",):
            return f"`{clean}`"
        elif db_type in ("postgresql", "sqlserver"):
            return f'"{clean}"'
        return clean

    @staticmethod
    def _get_first_value(row: Any) -> Any:
        """从行中获取第一个值。"""
        if isinstance(row, dict):
            return next(iter(row.values()), None)
        if isinstance(row, (list, tuple)):
            return row[0] if row else None
        if hasattr(row, "__getitem__"):
            return row[0]
        return row

    @staticmethod
    def _get_row_value(row: Any, index: int) -> str:
        """从行中按索引获取值。"""
        if isinstance(row, dict):
            keys = list(row.keys())
            return str(row[keys[index]]) if index < len(keys) else ""
        if isinstance(row, (list, tuple)):
            return str(row[index]) if index < len(row) else ""
        if hasattr(row, "__getitem__"):
            return str(row[index])
        return ""

    @staticmethod
    def _row_to_dict(row: Any) -> dict:
        """将行数据统一转为 dict。"""
        if isinstance(row, dict):
            return row
        if hasattr(row, "keys"):
            return dict(row)
        if hasattr(row, "_asdict"):
            return row._asdict()
        return {"_value": str(row)}


# ── 自动注册 ──

registry.register(DatabaseConnector())
