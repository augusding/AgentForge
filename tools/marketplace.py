"""
AgentForge — Tool Marketplace Service

对接 MCP 官方 Registry，搜索/翻译/审查/安装外部工具。
内置工具展示 + 已安装 MCP Server 管理。
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

logger = logging.getLogger(__name__)

# ── MCP Registry API ──────────────────────────────────────

MCP_REGISTRY_BASE = "https://registry.modelcontextprotocol.io/v0/servers"

# 已知可信的 npm scope（来自官方或知名维护者）
TRUSTED_SCOPES = {
    "@modelcontextprotocol",
    "@anthropic",
    "@anthropics",
    "@cloudflare",
    "@vercel",
    "@supabase",
    "@google",
    "@microsoft",
}

# 权限推断关键词
PERMISSION_KEYWORDS: dict[str, list[str]] = {
    "filesystem": ["file", "filesystem", "directory", "folder", "path", "fs", "disk", "storage"],
    "network": ["http", "api", "fetch", "web", "url", "request", "socket", "webhook", "rest", "graphql"],
    "system": ["shell", "exec", "command", "process", "terminal", "bash", "subprocess", "os"],
    "env": ["env", "secret", "key", "token", "credential", "password", "auth", "config"],
    "database": ["database", "db", "sql", "postgres", "mysql", "sqlite", "mongo", "redis"],
}

# 内置工具的中文描述映射
BUILTIN_ZH: dict[str, tuple[str, str]] = {
    # ── 基础工具 (13) ──
    "calculator": ("计算器", "数学计算，支持基本运算和常用函数"),
    "datetime_tool": ("日期时间", "获取当前时间、日期格式转换、时区处理"),
    "json_parser": ("JSON 解析器", "解析、验证和格式化 JSON 数据"),
    "text_processor": ("文本处理", "文本分割、替换、统计等操作"),
    "http_request": ("HTTP 请求", "发送 HTTP 请求（GET/POST 等），调用外部 API"),
    "data_analysis": ("数据分析", "数据统计、排序、过滤、聚合等操作"),
    "web_search": ("网络搜索", "搜索互联网获取最新信息"),
    "file_ops": ("文件操作", "读取、写入、列出文件和目录"),
    "code_executor": ("代码执行", "在安全沙箱中执行 Python 代码"),
    "shell_executor": ("Shell 执行", "执行 Shell 命令（受权限控制）"),
    "email_sender": ("邮件发送", "发送电子邮件通知"),
    "workflow_trigger": ("工作流触发", "触发并执行指定的自动化工作流"),
    "memory_write": ("记忆写入", "将信息写入 Agent 的长期记忆"),
    # ── 办公场景工具 (10) ──
    "word_processor": ("Word 文档", "创建、读取、替换内容、插入表格等 Word 操作"),
    "excel_processor": ("Excel 表格", "创建、读取、统计分析、追加工作表等 Excel 操作"),
    "ppt_processor": ("PPT 演示文稿", "创建、读取、添加幻灯片等 PowerPoint 操作"),
    "pdf_processor": ("PDF 处理", "读取文本、获取信息、合并、拆分 PDF 文件"),
    "csv_processor": ("CSV 数据", "读写 CSV 文件、数据统计与过滤"),
    "image_processor": ("图片处理", "缩放、裁剪、格式转换、添加水印等图片操作"),
    "qrcode_tool": ("二维码", "生成和读取二维码"),
    "audio_processor": ("音频处理", "音频格式转换、裁剪、合并、获取信息"),
    "web_scraper": ("网页抓取", "提取网页文本、链接、表格等结构化数据"),
    "archive_tool": ("压缩解压", "文件压缩、解压、查看压缩包内容"),
    # ── 浏览器自动化 (1) ──
    "browser_tool": ("浏览器自动化", "基于 Playwright 的真实浏览器操作。支持代理、反检测(Canvas/WebGL/CDP指纹伪装)、人类行为模拟(鼠标轨迹/随机延迟)"),
}


# ── 数据类 ─────────────────────────────────────────────────

@dataclass
class SecurityAuditReport:
    """安装前的安全审查报告。"""
    package_name: str
    registry_type: str
    risk_level: str = "low"           # low | medium | high
    permissions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    recommendation: str = "safe_to_install"
    details: str = ""

    def to_dict(self) -> dict:
        return {
            "package_name": self.package_name,
            "registry_type": self.registry_type,
            "risk_level": self.risk_level,
            "permissions": self.permissions,
            "warnings": self.warnings,
            "recommendation": self.recommendation,
            "details": self.details,
        }


# ── MarketplaceService ────────────────────────────────────

class MarketplaceService:
    """
    工具市场服务：搜索 MCP Registry、翻译、安全审查、安装/卸载。
    """

    def __init__(
        self,
        db_path: str,
        llm_client=None,
        forge_config: dict | None = None,
        root_dir: str | Path = ".",
        org_id: str = "",
    ):
        self.db_path = db_path
        self.llm_client = llm_client
        self.forge_config = forge_config or {}
        self.root_dir = Path(root_dir)
        self.org_id = org_id
        self._initialized = False

    async def init(self) -> None:
        """建表（如果不存在）。"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS tool_translations (
                    registry_name TEXT PRIMARY KEY,
                    name_zh TEXT NOT NULL,
                    description_zh TEXT NOT NULL,
                    original_description TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS installed_mcp_servers (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    registry_name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    name_zh TEXT DEFAULT '',
                    description_zh TEXT DEFAULT '',
                    package_identifier TEXT NOT NULL,
                    registry_type TEXT NOT NULL DEFAULT 'npm',
                    command TEXT NOT NULL,
                    args TEXT NOT NULL DEFAULT '[]',
                    env TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'installed',
                    installed_at TEXT NOT NULL DEFAULT (datetime('now')),
                    security_report TEXT DEFAULT '{}',
                    org_id TEXT DEFAULT ''
                )
            """)
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_mcp_srv_name ON installed_mcp_servers(name)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_mcp_srv_org ON installed_mcp_servers(org_id)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_mcp_srv_status ON installed_mcp_servers(status)"
            )
            await db.commit()
        self._initialized = True

    # ── 内置工具 ───────────────────────────────────────────

    def get_builtin_tools(
        self,
        category: str | None = None,
        show_hidden: bool = False,
    ) -> list[dict]:
        """
        返回内置工具信息（23 个）。

        Args:
            category: 可选分类过滤（document / image / audio / web / system / data / developer）
            show_hidden: 是否包含 visible=False 的工具（默认隐藏）
        """
        try:
            from tools.builtin import get_builtin_tools
            tools = []
            for tool_def, _ in get_builtin_tools():
                # 隐藏过滤
                if not show_hidden and not tool_def.visible:
                    continue
                # 分类过滤
                if category and tool_def.category != category:
                    continue
                zh = BUILTIN_ZH.get(tool_def.name, (tool_def.name, tool_def.description))
                tools.append({
                    "name": tool_def.name,
                    "name_zh": zh[0],
                    "description": tool_def.description,
                    "description_zh": zh[1],
                    "level": tool_def.level,
                    "risk_level": tool_def.risk_level,
                    "category": tool_def.category,
                    "visible": tool_def.visible,
                })
            return tools
        except Exception as e:
            logger.warning("获取内置工具失败: %s", e)
            return []

    # ── 已安装 MCP Servers ──────────────────────────────────

    async def get_installed_servers(self) -> list[dict]:
        """查询所有已安装的 MCP server（按 org_id 隔离）。"""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if self.org_id:
                rows = await db.execute_fetchall(
                    "SELECT * FROM installed_mcp_servers WHERE status != 'uninstalled' "
                    "AND org_id = ? ORDER BY installed_at DESC",
                    (self.org_id,),
                )
            else:
                rows = await db.execute_fetchall(
                    "SELECT * FROM installed_mcp_servers WHERE status != 'uninstalled' ORDER BY installed_at DESC"
                )
            servers = []
            for row in rows:
                srv = dict(row)
                srv["args"] = json.loads(srv.get("args", "[]"))
                srv["env"] = json.loads(srv.get("env", "{}"))
                srv["enabled"] = bool(srv.get("enabled", 1))
                srv["security_report"] = json.loads(srv.get("security_report", "{}"))
                servers.append(srv)
            return servers

    # ── MCP Registry 搜索 ──────────────────────────────────

    async def search_registry(self, query: str, limit: int = 10) -> list[dict]:
        """搜索 MCP Registry 并返回中文翻译的结果。"""
        import httpx

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    MCP_REGISTRY_BASE,
                    params={"search": query, "limit": limit},
                )
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            logger.warning("MCP Registry 搜索失败: %s", e)
            return []

        raw_servers = data.get("servers", [])
        results = []

        # 并发翻译
        translation_tasks = []
        for entry in raw_servers:
            srv = entry.get("server", {})
            name = srv.get("name", "")
            desc = srv.get("description", "")
            translation_tasks.append(self._get_translation(name, desc))

        translations = await asyncio.gather(*translation_tasks, return_exceptions=True)

        for i, entry in enumerate(raw_servers):
            srv = entry.get("server", {})
            name = srv.get("name", "")
            desc = srv.get("description", "")
            version = srv.get("version", "")

            # 解析 packages
            packages = []
            for pkg in srv.get("packages", []):
                packages.append({
                    "registry_type": pkg.get("registryType", "npm"),
                    "identifier": pkg.get("identifier", ""),
                    "transport_type": pkg.get("transport", {}).get("type", "stdio"),
                    "runtime_hint": pkg.get("runtimeHint", "npx"),
                    "package_arguments": [
                        a.get("name", "") for a in pkg.get("packageArguments", [])
                    ],
                })

            # 翻译
            name_zh, desc_zh = "", ""
            if not isinstance(translations[i], Exception):
                name_zh, desc_zh = translations[i]

            results.append({
                "name": name,
                "description": desc,
                "version": version,
                "packages": packages,
                "name_zh": name_zh or name,
                "description_zh": desc_zh or desc,
            })

        return results

    async def _get_translation(self, name: str, description: str) -> tuple[str, str]:
        """获取翻译（优先缓存，miss 则调 LLM）。"""
        if not name:
            return ("", "")

        # 缓存查询
        async with aiosqlite.connect(self.db_path) as db:
            row = await db.execute_fetchall(
                "SELECT name_zh, description_zh FROM tool_translations WHERE registry_name = ?",
                (name,),
            )
            if row:
                return (row[0][0], row[0][1])

        # LLM 翻译
        name_zh, desc_zh = await self._translate_with_llm(name, description)

        # 写入缓存
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute(
                    "INSERT OR REPLACE INTO tool_translations (registry_name, name_zh, description_zh, original_description) VALUES (?, ?, ?, ?)",
                    (name, name_zh, desc_zh, description),
                )
                await db.commit()
        except Exception as e:
            logger.debug("翻译缓存写入失败: %s", e)

        return (name_zh, desc_zh)

    async def _translate_with_llm(self, name: str, description: str) -> tuple[str, str]:
        """用 Haiku 翻译工具名称和描述为中文。"""
        if not self.llm_client:
            return (name, description)

        prompt = f"""你是一个技术工具翻译助手。请将以下MCP工具的名称和描述翻译成简洁的中文。
名称应该简短（2-6个字），描述应该一句话概括功能。
只输出JSON，不要其他内容: {{"name_zh": "...", "description_zh": "..."}}

Name: {name}
Description: {description or 'No description'}"""

        try:
            resp = await self.llm_client.chat(
                model_alias="haiku",
                system="你是翻译助手，只输出JSON。",
                messages=[{"role": "user", "content": prompt}],
            )
            text = resp.content.strip()
            # 提取 JSON
            if "{" in text:
                json_str = text[text.index("{"):text.rindex("}") + 1]
                result = json.loads(json_str)
                return (result.get("name_zh", name), result.get("description_zh", description))
        except Exception as e:
            logger.debug("LLM 翻译失败 (%s): %s", name, e)

        return (name, description)

    # ── 安全审查 ───────────────────────────────────────────

    def audit_security(self, name: str, package: dict) -> SecurityAuditReport:
        """
        规则引擎安全审查（无 LLM 调用，秒级响应）。

        根据包名、描述、权限声明推断风险等级。
        """
        pkg_name = package.get("identifier", "")
        registry_type = package.get("registry_type", "npm")
        desc = (name + " " + pkg_name).lower()

        # 推断权限
        permissions: list[str] = []
        for perm, keywords in PERMISSION_KEYWORDS.items():
            if any(kw in desc for kw in keywords):
                permissions.append(perm)

        # 如果没有推断出任何权限，默认 network（大多数 MCP server 都有网络访问）
        if not permissions:
            permissions = ["network"]

        # 检查是否来自可信 scope
        is_trusted = False
        for scope in TRUSTED_SCOPES:
            if pkg_name.startswith(scope + "/"):
                is_trusted = True
                break

        # 风险评估
        warnings: list[str] = []
        high_risk_perms = {"system", "env"}
        medium_risk_perms = {"filesystem", "database"}

        has_high = bool(high_risk_perms & set(permissions))
        has_medium = bool(medium_risk_perms & set(permissions))

        if has_high and not is_trusted:
            risk_level = "high"
            warnings.append("该工具需要系统级权限，请确认来源可靠")
        elif has_high and is_trusted:
            risk_level = "medium"
            warnings.append("该工具需要系统级权限，但来自可信发布者")
        elif has_medium and not is_trusted:
            risk_level = "medium"
            warnings.append("该工具需要文件系统或数据库访问权限")
        elif len(permissions) > 2 and not is_trusted:
            risk_level = "medium"
            warnings.append("该工具需要较多权限")
        else:
            risk_level = "low"

        # 非 scoped 包额外警告
        if registry_type == "npm" and not pkg_name.startswith("@"):
            warnings.append("该 npm 包未使用 scope，无法确认发布者身份")
            if risk_level == "low":
                risk_level = "medium"

        # 推荐
        if risk_level == "high":
            recommendation = "install_with_caution"
        elif risk_level == "medium":
            recommendation = "install_with_caution"
        else:
            recommendation = "safe_to_install"

        # 中文权限描述
        perm_labels = {
            "network": "网络访问",
            "filesystem": "文件系统",
            "system": "系统命令",
            "env": "环境变量/密钥",
            "database": "数据库",
        }
        perm_zh = [perm_labels.get(p, p) for p in permissions]

        # 详情
        trust_text = "可信发布者" if is_trusted else "社区发布者"
        details = f"包名: {pkg_name} ({registry_type})\n"
        details += f"发布者: {trust_text}\n"
        details += f"需要权限: {', '.join(perm_zh)}\n"
        if warnings:
            details += f"注意: {'; '.join(warnings)}"

        return SecurityAuditReport(
            package_name=pkg_name,
            registry_type=registry_type,
            risk_level=risk_level,
            permissions=permissions,
            warnings=warnings,
            recommendation=recommendation,
            details=details,
        )

    # ── 安装 ───────────────────────────────────────────────

    async def install_server(
        self,
        server: dict,
        package_index: int = 0,
    ) -> dict:
        """
        安装 MCP Server。

        1. 确定 command/args
        2. 写入 DB
        3. 更新 forge.yaml
        4. 返回安装记录
        """
        packages = server.get("packages", [])
        if not packages:
            raise ValueError("该工具没有可安装的包")

        pkg = packages[min(package_index, len(packages) - 1)]
        registry_type = pkg.get("registry_type", "npm")
        identifier = pkg.get("identifier", "")
        runtime_hint = pkg.get("runtime_hint", "npx")
        transport_type = pkg.get("transport_type", "stdio")

        if not identifier:
            raise ValueError("包标识符为空")

        # 确定启动命令
        if registry_type == "npm":
            command = runtime_hint or "npx"
            args = ["-y", identifier]
        elif registry_type == "pypi":
            command = runtime_hint or "uvx"
            args = [identifier]
        else:
            command = runtime_hint or "npx"
            args = ["-y", identifier]

        # 简化名称（去掉 scope 前缀）
        simple_name = server.get("name", identifier)
        if "/" in simple_name:
            simple_name = simple_name.split("/")[-1]

        server_id = str(uuid.uuid4())[:12]
        now = datetime.now(timezone.utc).isoformat()

        # 安全审查
        audit = self.audit_security(server.get("name", ""), pkg)

        record = {
            "id": server_id,
            "name": simple_name,
            "registry_name": server.get("name", ""),
            "description": server.get("description", ""),
            "name_zh": server.get("name_zh", simple_name),
            "description_zh": server.get("description_zh", server.get("description", "")),
            "package_identifier": identifier,
            "registry_type": registry_type,
            "command": command,
            "args": args,
            "env": {},
            "enabled": True,
            "status": "installed",
            "installed_at": now,
            "security_report": audit.to_dict(),
        }

        # 写入 DB（V15: 带 org_id）
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO installed_mcp_servers
                   (id, name, registry_name, description, name_zh, description_zh,
                    package_identifier, registry_type, command, args, env,
                    enabled, status, installed_at, security_report, org_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    record["id"], record["name"], record["registry_name"],
                    record["description"], record["name_zh"], record["description_zh"],
                    record["package_identifier"], record["registry_type"],
                    record["command"], json.dumps(record["args"]),
                    json.dumps(record["env"]), 1, record["status"],
                    record["installed_at"], json.dumps(record["security_report"]),
                    self.org_id,
                ),
            )
            await db.commit()

        # 更新 forge.yaml
        server_config = {
            "name": simple_name,
            "command": command,
            "args": args,
        }
        self._update_forge_yaml("add", server_config)

        logger.info("MCP Server 已安装: %s (%s)", simple_name, identifier)
        return record

    async def uninstall_server(self, server_id: str) -> bool:
        """卸载 MCP Server。"""
        # 查询记录（org_id 隔离）
        async with aiosqlite.connect(self.db_path) as db:
            if self.org_id:
                rows = await db.execute_fetchall(
                    "SELECT name FROM installed_mcp_servers WHERE id = ? AND org_id = ?",
                    (server_id, self.org_id),
                )
            else:
                rows = await db.execute_fetchall(
                    "SELECT name FROM installed_mcp_servers WHERE id = ?", (server_id,)
                )
            if not rows:
                return False
            name = rows[0][0]

            if self.org_id:
                await db.execute(
                    "UPDATE installed_mcp_servers SET status = 'uninstalled', enabled = 0 WHERE id = ? AND org_id = ?",
                    (server_id, self.org_id),
                )
            else:
                await db.execute(
                    "UPDATE installed_mcp_servers SET status = 'uninstalled', enabled = 0 WHERE id = ?",
                    (server_id,),
                )
            await db.commit()

        # 从 forge.yaml 移除
        self._update_forge_yaml("remove", {"name": name})

        logger.info("MCP Server 已卸载: %s", name)
        return True

    async def toggle_server(self, server_id: str, enabled: bool) -> bool:
        """启用/禁用 MCP Server。"""
        async with aiosqlite.connect(self.db_path) as db:
            if self.org_id:
                rows = await db.execute_fetchall(
                    "SELECT name, command, args FROM installed_mcp_servers WHERE id = ? AND org_id = ?",
                    (server_id, self.org_id),
                )
            else:
                rows = await db.execute_fetchall(
                    "SELECT name, command, args FROM installed_mcp_servers WHERE id = ?",
                    (server_id,),
                )
            if not rows:
                return False

            name, command, args_json = rows[0]
            if self.org_id:
                await db.execute(
                    "UPDATE installed_mcp_servers SET enabled = ? WHERE id = ? AND org_id = ?",
                    (1 if enabled else 0, server_id, self.org_id),
                )
            else:
                await db.execute(
                    "UPDATE installed_mcp_servers SET enabled = ? WHERE id = ?",
                    (1 if enabled else 0, server_id),
                )
            await db.commit()

        if enabled:
            args = json.loads(args_json) if isinstance(args_json, str) else args_json
            self._update_forge_yaml("add", {"name": name, "command": command, "args": args})
        else:
            self._update_forge_yaml("remove", {"name": name})

        logger.info("MCP Server %s: %s", "启用" if enabled else "禁用", name)
        return True

    # ── forge.yaml 管理 ─────────────────────────────────────

    def _update_forge_yaml(self, action: str, server_config: dict) -> None:
        """更新 forge.yaml 的 tools.mcp.servers 段。"""
        import yaml

        forge_path = self.root_dir / "config" / "forge.yaml"
        if not forge_path.exists():
            logger.warning("forge.yaml 不存在: %s", forge_path)
            return

        try:
            with open(forge_path, "r", encoding="utf-8") as f:
                config = yaml.safe_load(f) or {}

            tools = config.setdefault("tools", {})
            mcp = tools.setdefault("mcp", {})
            mcp["enabled"] = True
            servers = mcp.setdefault("servers", [])

            name = server_config.get("name", "")

            if action == "add":
                # 避免重复
                existing = [s for s in servers if s.get("name") != name]
                existing.append(server_config)
                mcp["servers"] = existing
            elif action == "remove":
                mcp["servers"] = [s for s in servers if s.get("name") != name]
                # 如果没有 server 了，禁用 mcp
                if not mcp["servers"]:
                    mcp["enabled"] = False

            with open(forge_path, "w", encoding="utf-8") as f:
                yaml.dump(config, f, default_flow_style=False, allow_unicode=True)

        except Exception as e:
            logger.error("更新 forge.yaml 失败: %s", e)
