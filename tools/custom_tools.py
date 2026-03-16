"""
AgentForge V7 — 自定义工具管理器

低门槛创建岗位专属工具：
1. 模板工具 — 从预定义模板快速生成（API 调用、数据查询、文本模板等）
2. Prompt 工具 — 纯自然语言定义，由 LLM 执行（最低门槛）
3. 代码工具 — 用户提供 Python 代码（高级用户）

存储：SQLite（aiosqlite）
作用域：岗位级（position_id） 或 全局（position_id=''）
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ── 工具模板类型 ──────────────────────────────────────────

TOOL_TEMPLATES = {
    "api_call": {
        "name": "API 调用工具",
        "description": "调用外部 HTTP API 获取数据",
        "icon": "globe",
        "fields": [
            {"key": "url", "label": "API 地址", "type": "text", "required": True, "placeholder": "https://api.example.com/data"},
            {"key": "method", "label": "请求方式", "type": "select", "options": ["GET", "POST"], "default": "GET"},
            {"key": "headers", "label": "请求头 (JSON)", "type": "textarea", "required": False, "placeholder": '{"Authorization": "Bearer xxx"}'},
            {"key": "body_template", "label": "请求体模板", "type": "textarea", "required": False, "placeholder": '{"query": "{{input}}"}'},
            {"key": "response_path", "label": "响应提取路径", "type": "text", "required": False, "placeholder": "data.results"},
        ],
    },
    "text_template": {
        "name": "文本模板工具",
        "description": "根据模板和输入参数生成格式化文本（邮件、报告、公告等）",
        "icon": "file-text",
        "fields": [
            {"key": "template", "label": "文本模板", "type": "textarea", "required": True,
             "placeholder": "尊敬的{{name}}：\n\n感谢您在{{date}}提交的{{subject}}。我们已收到并将在3个工作日内处理。\n\n此致\n{{sender}}"},
            {"key": "variables", "label": "变量列表（逗号分隔）", "type": "text", "required": True, "placeholder": "name, date, subject, sender"},
        ],
    },
    "data_lookup": {
        "name": "数据查询工具",
        "description": "从预定义的数据表中查询信息",
        "icon": "database",
        "fields": [
            {"key": "data_source", "label": "数据来源", "type": "select",
             "options": ["knowledge_base", "csv_file", "json_file"], "default": "knowledge_base"},
            {"key": "file_path", "label": "文件路径（CSV/JSON 时填写）", "type": "text", "required": False},
            {"key": "description", "label": "数据描述", "type": "textarea", "required": True,
             "placeholder": "广告主信息表，包含客户名称、联系方式、投放预算、签约日期等字段"},
        ],
    },
    "prompt_tool": {
        "name": "AI Prompt 工具",
        "description": "用自然语言定义工具行为，LLM 按指令执行（最简单）",
        "icon": "sparkles",
        "fields": [
            {"key": "system_prompt", "label": "工具指令", "type": "textarea", "required": True,
             "placeholder": "你是一个专业的广告文案助手。根据用户提供的产品信息和目标受众，生成3条不同风格的广告文案。每条文案不超过50字。"},
            {"key": "output_format", "label": "输出格式要求", "type": "textarea", "required": False,
             "placeholder": "JSON 数组，每个元素包含 style 和 text 字段"},
        ],
    },
    "workflow_shortcut": {
        "name": "工作流快捷工具",
        "description": "一键触发预定义的工作流",
        "icon": "zap",
        "fields": [
            {"key": "workflow_id", "label": "关联工作流", "type": "workflow_select", "required": True},
            {"key": "default_params", "label": "默认参数 (JSON)", "type": "textarea", "required": False, "placeholder": '{"priority": "high"}'},
        ],
    },
}


@dataclass
class CustomTool:
    """自定义工具定义。"""
    id: str                          # 唯一 ID
    name: str                        # 显示名称（如 "广告文案生成"）
    tool_name: str                   # 注册名（如 "ad_copywriter"，系统自动生成）
    description: str                 # 工具描述
    template_type: str               # 模板类型: api_call / text_template / data_lookup / prompt_tool / code
    config: dict = field(default_factory=dict)  # 模板配置
    position_id: str = ""            # 关联岗位（空=全局）
    org_id: str = ""                 # 组织 ID
    created_by: str = ""             # 创建者
    created_at: float = 0.0          # 创建时间
    enabled: bool = True             # 是否启用
    usage_count: int = 0             # 使用次数

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "CustomTool":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class CustomToolManager:
    """
    自定义工具 CRUD 管理器。

    存储在 SQLite 的 custom_tools 表中。
    """

    def __init__(self, db_path: str = "data/memories.db"):
        self._db_path = db_path
        self._initialized = False

    async def init(self) -> None:
        if self._initialized:
            return
        import aiosqlite
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS custom_tools (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    tool_name TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL DEFAULT '',
                    template_type TEXT NOT NULL,
                    config TEXT NOT NULL DEFAULT '{}',
                    position_id TEXT NOT NULL DEFAULT '',
                    org_id TEXT NOT NULL DEFAULT '',
                    created_by TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    usage_count INTEGER NOT NULL DEFAULT 0
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_custom_tools_position
                ON custom_tools(position_id, org_id)
            """)
            await db.commit()
        self._initialized = True

    async def create(self, tool: CustomTool) -> CustomTool:
        """创建自定义工具。"""
        await self.init()
        import aiosqlite

        if not tool.id:
            tool.id = f"ct_{int(time.time()*1000)}"
        if not tool.tool_name:
            tool.tool_name = self._generate_tool_name(tool.name)
        if not tool.created_at:
            tool.created_at = time.time()

        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("""
                INSERT INTO custom_tools
                (id, name, tool_name, description, template_type, config,
                 position_id, org_id, created_by, created_at, enabled, usage_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                tool.id, tool.name, tool.tool_name, tool.description,
                tool.template_type, json.dumps(tool.config, ensure_ascii=False),
                tool.position_id, tool.org_id, tool.created_by,
                tool.created_at, 1 if tool.enabled else 0, tool.usage_count,
            ))
            await db.commit()

        logger.info("自定义工具已创建: %s (%s) → position=%s",
                     tool.name, tool.tool_name, tool.position_id or "global")
        return tool

    async def update(self, tool_id: str, updates: dict) -> bool:
        """更新自定义工具。"""
        await self.init()
        import aiosqlite

        allowed_fields = {"name", "description", "config", "enabled", "position_id"}
        filtered = {k: v for k, v in updates.items() if k in allowed_fields}
        if not filtered:
            return False

        if "config" in filtered and isinstance(filtered["config"], dict):
            filtered["config"] = json.dumps(filtered["config"], ensure_ascii=False)
        if "enabled" in filtered:
            filtered["enabled"] = 1 if filtered["enabled"] else 0

        set_clause = ", ".join(f"{k} = ?" for k in filtered)
        values = list(filtered.values()) + [tool_id]

        async with aiosqlite.connect(self._db_path) as db:
            cursor = await db.execute(
                f"UPDATE custom_tools SET {set_clause} WHERE id = ?", values
            )
            await db.commit()
            return cursor.rowcount > 0

    async def delete(self, tool_id: str) -> bool:
        """删除自定义工具。"""
        await self.init()
        import aiosqlite
        async with aiosqlite.connect(self._db_path) as db:
            cursor = await db.execute("DELETE FROM custom_tools WHERE id = ?", (tool_id,))
            await db.commit()
            return cursor.rowcount > 0

    async def get(self, tool_id: str) -> CustomTool | None:
        """获取单个自定义工具。"""
        await self.init()
        import aiosqlite
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM custom_tools WHERE id = ?", (tool_id,))
            row = await cursor.fetchone()
            if not row:
                return None
            return self._row_to_tool(dict(row))

    async def list_for_position(
        self, position_id: str, org_id: str = "",
    ) -> list[CustomTool]:
        """获取岗位可用的自定义工具（岗位专属 + 全局）。"""
        await self.init()
        import aiosqlite
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("""
                SELECT * FROM custom_tools
                WHERE enabled = 1
                  AND (position_id = ? OR position_id = '')
                  AND (org_id = ? OR org_id = '')
                ORDER BY usage_count DESC, created_at DESC
            """, (position_id, org_id))
            rows = await cursor.fetchall()
            return [self._row_to_tool(dict(r)) for r in rows]

    async def list_all(self, org_id: str = "") -> list[CustomTool]:
        """获取所有自定义工具。"""
        await self.init()
        import aiosqlite
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            if org_id:
                cursor = await db.execute(
                    "SELECT * FROM custom_tools WHERE org_id = ? OR org_id = '' ORDER BY created_at DESC",
                    (org_id,),
                )
            else:
                cursor = await db.execute("SELECT * FROM custom_tools ORDER BY created_at DESC")
            rows = await cursor.fetchall()
            return [self._row_to_tool(dict(r)) for r in rows]

    async def increment_usage(self, tool_name: str) -> None:
        """增加使用计数。"""
        await self.init()
        import aiosqlite
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                "UPDATE custom_tools SET usage_count = usage_count + 1 WHERE tool_name = ?",
                (tool_name,),
            )
            await db.commit()

    def get_templates(self) -> dict:
        """获取所有工具模板定义。"""
        return TOOL_TEMPLATES

    # ── 内部方法 ──────────────────────────────────────────

    @staticmethod
    def _generate_tool_name(display_name: str) -> str:
        """从显示名称生成合法的工具注册名。"""
        import re
        # 移除特殊字符，保留中文/字母/数字
        cleaned = re.sub(r'[^\w\u4e00-\u9fff]', '_', display_name)
        cleaned = re.sub(r'_+', '_', cleaned).strip('_').lower()
        if not cleaned:
            cleaned = f"custom_{int(time.time())}"
        return f"custom_{cleaned}"

    @staticmethod
    def _row_to_tool(row: dict) -> CustomTool:
        config = row.get("config", "{}")
        if isinstance(config, str):
            try:
                config = json.loads(config)
            except Exception:
                config = {}
        return CustomTool(
            id=row["id"],
            name=row["name"],
            tool_name=row["tool_name"],
            description=row.get("description", ""),
            template_type=row["template_type"],
            config=config,
            position_id=row.get("position_id", ""),
            org_id=row.get("org_id", ""),
            created_by=row.get("created_by", ""),
            created_at=row.get("created_at", 0),
            enabled=bool(row.get("enabled", 1)),
            usage_count=row.get("usage_count", 0),
        )
