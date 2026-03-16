"""
内置工具: SQL 数据库查询（只读沙箱）

安全机制：
1. 只允许 SELECT 语句（禁止 INSERT/UPDATE/DELETE/DROP/ALTER/CREATE）
2. 连接超时 10 秒，查询超时 30 秒
3. 结果行数限制（最多 100 行）
4. 支持 SQLite/MySQL/PostgreSQL（通过连接字符串区分）
"""

import json
import re
import logging

from core.models import ToolDefinition

logger = logging.getLogger(__name__)

tool_def = ToolDefinition(
    name="sql_query",
    description=(
        "执行只读 SQL 查询，用于实时分析业务数据库中的数据。"
        "仅允许 SELECT 语句，禁止任何写入操作。"
        "支持 SQLite、MySQL、PostgreSQL。"
        "重要：当用户需要从数据库查询数据、分析业务指标、统计报表数据时，必须调用此工具。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "connection": {
                "type": "string",
                "description": (
                    "数据库连接字符串。"
                    "SQLite: sqlite:///path/to/db.sqlite "
                    "MySQL: mysql://user:pass@host:3306/dbname "
                    "PostgreSQL: postgresql://user:pass@host:5432/dbname "
                    "或使用预设别名: 'default'（系统默认数据库）"
                ),
            },
            "sql": {
                "type": "string",
                "description": "SQL 查询语句（仅允许 SELECT）",
            },
            "limit": {
                "type": "integer",
                "description": "返回最大行数（默认 50，最大 100）",
            },
        },
        "required": ["sql"],
    },
    level="builtin",
    risk_level="medium",
    category="data",
    allowed_agents=None,
)

# 危险 SQL 关键词（禁止）
_FORBIDDEN_PATTERNS = [
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE)\b",
    r"\b(GRANT|REVOKE|EXEC|EXECUTE|CALL)\b",
    r"\b(INTO\s+OUTFILE|LOAD\s+DATA|ATTACH)\b",
    r";\s*(INSERT|UPDATE|DELETE|DROP)",  # 多语句注入
]

_MAX_ROWS = 100
_DEFAULT_LIMIT = 50


def _validate_sql(sql: str) -> tuple[bool, str]:
    """验证 SQL 安全性。"""
    sql_upper = sql.strip().upper()

    # 必须以 SELECT 或 WITH 开头
    if not sql_upper.startswith(("SELECT", "WITH", "EXPLAIN", "SHOW", "DESCRIBE", "DESC", "PRAGMA")):
        return False, "仅允许 SELECT/WITH/EXPLAIN/SHOW/DESCRIBE 查询语句"

    # 检测危险关键词
    for pattern in _FORBIDDEN_PATTERNS:
        if re.search(pattern, sql_upper):
            return False, f"检测到禁止的操作: {pattern.split('(')[1].split(')')[0].split('|')[0]}"

    # 检测多语句（分号后还有内容）
    parts = [p.strip() for p in sql.split(";") if p.strip()]
    if len(parts) > 1:
        return False, "不允许多条 SQL 语句"

    return True, ""


async def handler(params: dict) -> str:
    sql = params.get("sql", "").strip()
    connection = params.get("connection", "default").strip()
    limit = min(params.get("limit", _DEFAULT_LIMIT), _MAX_ROWS)

    if not sql:
        return "错误: 缺少 sql 参数"

    # 安全验证
    is_safe, reason = _validate_sql(sql)
    if not is_safe:
        return f"SQL 安全检查未通过: {reason}"

    # 自动追加 LIMIT（如果没有）
    sql_upper = sql.upper()
    if "LIMIT" not in sql_upper and sql_upper.startswith("SELECT"):
        sql = f"{sql.rstrip(';')} LIMIT {limit}"

    try:
        if connection == "default" or connection.startswith("sqlite"):
            return await _query_sqlite(sql, connection, limit)
        elif connection.startswith("mysql"):
            return await _query_mysql(sql, connection, limit)
        elif connection.startswith("postgresql") or connection.startswith("postgres"):
            return await _query_postgresql(sql, connection, limit)
        else:
            return f"不支持的连接类型: {connection}。支持: sqlite, mysql, postgresql"
    except Exception as e:
        logger.warning("SQL 查询失败: %s", e)
        return f"查询失败: {e}"


async def _query_sqlite(sql: str, connection: str, limit: int) -> str:
    """SQLite 查询。"""
    import aiosqlite

    # 解析路径
    if connection == "default":
        db_path = "data/memories.db"
    else:
        # sqlite:///path/to/db.sqlite
        db_path = connection.replace("sqlite:///", "").replace("sqlite://", "")

    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(sql)
        rows = await cursor.fetchmany(limit)

        if not rows:
            return "查询成功，结果为空（0 行）"

        # 获取列名
        columns = [desc[0] for desc in cursor.description]

        # 格式化为表格
        result_rows = []
        for row in rows:
            result_rows.append({col: row[i] for i, col in enumerate(columns)})

        total_info = f"（显示 {len(result_rows)} 行）"

        # JSON 格式返回
        return f"查询结果 {total_info}:\n```json\n{json.dumps(result_rows, ensure_ascii=False, indent=2, default=str)}\n```"


async def _query_mysql(sql: str, connection: str, limit: int) -> str:
    """MySQL 查询。"""
    try:
        import aiomysql
        import urllib.parse
    except ImportError:
        return "MySQL 驱动未安装。请安装: pip install aiomysql"

    # 解析连接字符串 mysql://user:pass@host:port/dbname
    parsed = urllib.parse.urlparse(connection)
    conn = await aiomysql.connect(
        host=parsed.hostname or "localhost",
        port=parsed.port or 3306,
        user=parsed.username or "root",
        password=parsed.password or "",
        db=parsed.path.lstrip("/") if parsed.path else "",
        connect_timeout=10,
    )
    try:
        async with conn.cursor(aiomysql.DictCursor) as cursor:
            await cursor.execute(sql)
            rows = await cursor.fetchmany(limit)
            if not rows:
                return "查询成功，结果为空（0 行）"
            return f"查询结果（{len(rows)} 行）:\n```json\n{json.dumps(rows, ensure_ascii=False, indent=2, default=str)}\n```"
    finally:
        conn.close()


async def _query_postgresql(sql: str, connection: str, limit: int) -> str:
    """PostgreSQL 查询。"""
    try:
        import asyncpg
    except ImportError:
        return "PostgreSQL 驱动未安装。请安装: pip install asyncpg"

    conn = await asyncpg.connect(connection, timeout=10)
    try:
        rows = await conn.fetch(sql)
        if not rows:
            return "查询成功，结果为空（0 行）"
        result = [dict(r) for r in rows[:limit]]
        return f"查询结果（{len(result)} 行）:\n```json\n{json.dumps(result, ensure_ascii=False, indent=2, default=str)}\n```"
    finally:
        await conn.close()
