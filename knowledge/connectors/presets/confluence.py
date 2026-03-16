"""
Confluence 连接器 — 同步 Confluence Cloud / Server 的页面内容

支持:
- Confluence Cloud (v2 API) + Server/Data Center (v1 API)
- Basic Auth 认证（Cloud: email + API Token; Server: username + password）
- 空间列表 → 页面遍历 → 内容获取
- XHTML Storage Format → 纯文本转换（via strip_html）
- 增量同步（基于 lastModified 时间）

API 参考:
- Cloud v2: GET /api/v2/spaces, GET /api/v2/spaces/{id}/pages
- Server v1: GET /rest/api/space, GET /rest/api/content?spaceKey=X
"""

from __future__ import annotations

import base64
import json
import logging
from datetime import datetime
from typing import Any

from knowledge.connectors.base import (
    BaseConnector,
    ConfigFieldDef,
    Document,
    FetchResult,
    SourceSchema,
    TestResult,
    registry,
)
from knowledge.connectors._http_helpers import (
    APIClient,
    strip_html,
)

logger = logging.getLogger(__name__)


class ConfluenceConnector(BaseConnector):
    """
    Confluence 连接器。

    支持 Cloud 和 Server/Data Center 两种部署模式，
    自动使用对应的 API 版本和认证方式。
    """

    connector_type = "confluence"
    display_name = "Confluence"
    icon = "📄"
    description = "同步 Confluence 知识库页面（支持 Cloud 和 Server）"

    @classmethod
    def get_config_fields(cls) -> list[ConfigFieldDef]:
        return [
            # ── 连接信息 ──
            ConfigFieldDef(
                key="base_url",
                field_type="string",
                title="Confluence URL",
                placeholder="https://your-domain.atlassian.net/wiki",
                required=True,
                group="连接信息",
                help_text="Cloud: https://xxx.atlassian.net/wiki; Server: https://confluence.company.com",
            ),
            ConfigFieldDef(
                key="deployment_type",
                field_type="select",
                title="部署类型",
                default="cloud",
                options=[
                    {"value": "cloud", "label": "Confluence Cloud"},
                    {"value": "server", "label": "Confluence Server / Data Center"},
                ],
                required=True,
                group="连接信息",
            ),
            # Cloud 认证
            ConfigFieldDef(
                key="email",
                field_type="string",
                title="邮箱（Cloud）",
                placeholder="your-email@company.com",
                group="连接信息",
                help_text="Confluence Cloud 登录邮箱",
            ),
            ConfigFieldDef(
                key="api_token",
                field_type="password",
                title="API Token（Cloud）",
                placeholder="Atlassian API Token",
                group="连接信息",
                help_text="在 https://id.atlassian.com/manage-profile/security/api-tokens 创建",
            ),
            # Server 认证
            ConfigFieldDef(
                key="username",
                field_type="string",
                title="用户名（Server）",
                group="连接信息",
                help_text="Confluence Server 登录用户名",
            ),
            ConfigFieldDef(
                key="password",
                field_type="password",
                title="密码（Server）",
                group="连接信息",
            ),

            # ── 数据范围 ──
            ConfigFieldDef(
                key="space_keys",
                field_type="array",
                title="空间 Key",
                placeholder="DEV, PRODUCT, HR",
                group="数据范围",
                help_text="指定要同步的空间 Key（逗号分隔），留空同步所有空间",
            ),
            ConfigFieldDef(
                key="include_attachments",
                field_type="boolean",
                title="包含附件信息",
                default=False,
                group="数据范围",
                help_text="是否在文档元数据中包含附件列表",
            ),
            ConfigFieldDef(
                key="content_status",
                field_type="select",
                title="页面状态",
                default="current",
                options=[
                    {"value": "current", "label": "已发布"},
                    {"value": "any", "label": "所有状态"},
                ],
                group="数据范围",
            ),

            # ── 高级 ──
            ConfigFieldDef(
                key="page_size",
                field_type="number",
                title="每页数量",
                default=50,
                group="高级",
                help_text="API 分页大小（10-250）",
            ),
            ConfigFieldDef(
                key="max_pages",
                field_type="number",
                title="最大页面数",
                default=5000,
                group="高级",
                help_text="单次同步的最大页面数量上限",
            ),
        ]

    # ── 认证 ──────────────────────────────────────

    def _build_auth_header(self, config: dict) -> dict[str, str]:
        """构建 Basic Auth header。"""
        deployment = config.get("deployment_type", "cloud")

        if deployment == "cloud":
            email = config.get("email", "")
            api_token = config.get("api_token", "")
            credentials = f"{email}:{api_token}"
        else:
            username = config.get("username", "")
            password = config.get("password", "")
            credentials = f"{username}:{password}"

        encoded = base64.b64encode(credentials.encode()).decode()
        return {
            "Authorization": f"Basic {encoded}",
            "Accept": "application/json",
        }

    def _make_client(self, config: dict) -> APIClient:
        """创建 API 客户端。"""
        base_url = config.get("base_url", "").rstrip("/")
        return APIClient(base_url=base_url, timeout=30, max_retries=2)

    def _is_cloud(self, config: dict) -> bool:
        return config.get("deployment_type", "cloud") == "cloud"

    # ── 接口实现 ──────────────────────────────────

    async def test_connection(self, config: dict) -> TestResult:
        """
        测试 Confluence 连接。

        验证认证并列出空间以确认权限。
        """
        base_url = config.get("base_url", "").strip()
        if not base_url:
            return TestResult(success=False, message="请填写 Confluence URL")

        is_cloud = self._is_cloud(config)
        if is_cloud:
            if not config.get("email") or not config.get("api_token"):
                return TestResult(success=False, message="Cloud 模式需要填写邮箱和 API Token")
        else:
            if not config.get("username") or not config.get("password"):
                return TestResult(success=False, message="Server 模式需要填写用户名和密码")

        try:
            client = self._make_client(config)
            headers = self._build_auth_header(config)

            if is_cloud:
                resp = await client.get(
                    "/api/v2/spaces",
                    headers=headers,
                    params={"limit": "5"},
                )
                spaces = resp.get("results", [])
                space_names = [s.get("name", "") for s in spaces[:3]]
            else:
                resp = await client.get(
                    "/rest/api/space",
                    headers=headers,
                    params={"limit": "5"},
                )
                spaces = resp.get("results", [])
                space_names = [s.get("name", "") for s in spaces[:3]]

            return TestResult(
                success=True,
                message=f"连接成功，发现 {len(spaces)} 个空间: {', '.join(space_names)}",
                details={
                    "deployment": "Cloud" if is_cloud else "Server",
                    "spaces_found": len(spaces),
                },
            )
        except Exception as e:
            return TestResult(success=False, message=f"连接失败: {e}")

    async def fetch_schema(self, config: dict) -> SourceSchema:
        """获取 Confluence 空间结构。"""
        try:
            client = self._make_client(config)
            headers = self._build_auth_header(config)
            is_cloud = self._is_cloud(config)

            spaces_info = []
            if is_cloud:
                spaces = await self._list_spaces_cloud(client, headers)
            else:
                spaces = await self._list_spaces_server(client, headers)

            for sp in spaces:
                spaces_info.append({
                    "key": sp.get("key", ""),
                    "name": sp.get("name", ""),
                    "type": sp.get("type", ""),
                })

            return SourceSchema(
                raw={
                    "deployment": "Cloud" if is_cloud else "Server",
                    "spaces": spaces_info,
                    "total_spaces": len(spaces_info),
                },
            )
        except Exception as e:
            return SourceSchema(raw={"error": str(e)})

    async def fetch_data(
        self,
        config: dict,
        field_mapping: dict,
        last_cursor: str = "",
    ) -> FetchResult:
        """
        拉取 Confluence 页面数据。

        Cloud: v2 API, cursor 分页
        Server: v1 API, start/limit 分页
        """
        max_pages_limit = int(config.get("max_pages", 5000))
        page_size = min(int(config.get("page_size", 50)), 250)
        space_key_filter = config.get("space_keys", [])
        is_cloud = self._is_cloud(config)

        # 解析游标
        cursor_data: dict = {}
        if last_cursor:
            try:
                cursor_data = json.loads(last_cursor)
            except (json.JSONDecodeError, TypeError):
                cursor_data = {}
        last_sync_time = cursor_data.get("last_sync_time", "")

        documents: list[Document] = []
        errors: list[str] = []

        try:
            client = self._make_client(config)
            headers = self._build_auth_header(config)

            # 1. 获取空间列表
            if is_cloud:
                spaces = await self._list_spaces_cloud(client, headers)
            else:
                spaces = await self._list_spaces_server(client, headers)

            # 过滤指定空间
            if space_key_filter:
                filter_set = set(k.strip().upper() for k in space_key_filter) if isinstance(space_key_filter, list) else {space_key_filter.strip().upper()}
                spaces = [s for s in spaces if s.get("key", "").upper() in filter_set]

            # 2. 遍历空间获取页面
            for space in spaces:
                space_key = space.get("key", "")
                space_name = space.get("name", space_key)
                space_id = space.get("id", "")

                if len(documents) >= max_pages_limit:
                    break

                try:
                    if is_cloud:
                        pages = await self._list_pages_cloud(
                            client, headers, space_id,
                            page_size=page_size,
                            max_pages=max_pages_limit - len(documents),
                        )
                    else:
                        pages = await self._list_pages_server(
                            client, headers, space_key,
                            page_size=page_size,
                            max_pages=max_pages_limit - len(documents),
                        )

                    for page in pages:
                        if len(documents) >= max_pages_limit:
                            break

                        page_id = str(page.get("id", ""))
                        title = page.get("title", "Untitled")

                        # 提取内容
                        content_html = ""
                        if is_cloud:
                            body = page.get("body", {})
                            content_html = body.get("storage", {}).get("value", "") if isinstance(body, dict) else ""
                        else:
                            body = page.get("body", {})
                            content_html = body.get("storage", {}).get("value", "") if isinstance(body, dict) else ""

                        content_text = strip_html(content_html) if content_html else ""

                        # 提取更新时间
                        if is_cloud:
                            updated = page.get("version", {}).get("createdAt", "")
                        else:
                            version = page.get("version", {})
                            updated = version.get("when", "") if isinstance(version, dict) else ""

                        # 增量检查
                        if last_sync_time and updated:
                            try:
                                if updated <= last_sync_time:
                                    continue
                            except (TypeError, ValueError):
                                pass

                        doc_id = f"confluence_{space_key}_{page_id}"
                        documents.append(Document(
                            source_id=doc_id,
                            title=title,
                            content=content_text or f"[Confluence 页面] {title}",
                            source_type="api_item",
                            metadata={
                                "space_key": space_key,
                                "space_name": space_name,
                                "page_id": page_id,
                                "connector": "confluence",
                                "deployment": "cloud" if is_cloud else "server",
                            },
                            updated_at=updated or datetime.utcnow().isoformat(),
                        ))

                except Exception as e:
                    errors.append(f"空间 '{space_name}' 同步失败: {e}")

        except Exception as e:
            errors.append(f"Confluence 连接失败: {e}")

        # 构建新游标
        new_cursor_data = {
            "last_sync_time": datetime.utcnow().isoformat(),
            "doc_count": len(documents),
        }

        return FetchResult(
            documents=documents,
            new_cursor=json.dumps(new_cursor_data),
            has_more=False,
            errors=errors,
        )

    # ── Cloud v2 API ─────────────────────────────

    async def _list_spaces_cloud(
        self, client: APIClient, headers: dict
    ) -> list[dict]:
        """Cloud: 列出空间（v2 API, cursor 分页）。"""
        spaces = []
        cursor = ""

        for _ in range(20):
            params: dict[str, str] = {"limit": "50"}
            if cursor:
                params["cursor"] = cursor

            resp = await client.get("/api/v2/spaces", headers=headers, params=params)
            items = resp.get("results", [])
            spaces.extend(items)

            next_link = resp.get("_links", {}).get("next", "")
            if not next_link:
                break
            # 从 next link 提取 cursor
            import re
            cursor_match = re.search(r"cursor=([^&]+)", next_link)
            if cursor_match:
                cursor = cursor_match.group(1)
            else:
                break

        return spaces

    async def _list_spaces_server(
        self, client: APIClient, headers: dict
    ) -> list[dict]:
        """Server: 列出空间（v1 API, start/limit 分页）。"""
        spaces = []
        start = 0

        for _ in range(20):
            resp = await client.get(
                "/rest/api/space",
                headers=headers,
                params={"start": str(start), "limit": "50"},
            )
            items = resp.get("results", [])
            spaces.extend(items)

            total = resp.get("size", 0)
            start += len(items)
            if start >= total or len(items) == 0:
                break

        return spaces

    async def _list_pages_cloud(
        self,
        client: APIClient,
        headers: dict,
        space_id: str,
        page_size: int = 50,
        max_pages: int = 5000,
    ) -> list[dict]:
        """Cloud: 列出空间下的页面并获取内容（v2 API）。"""
        pages = []
        cursor = ""

        for _ in range(100):  # 最多 100 页
            params: dict[str, str] = {
                "limit": str(min(page_size, 250)),
                "body-format": "storage",
            }
            if cursor:
                params["cursor"] = cursor

            resp = await client.get(
                f"/api/v2/spaces/{space_id}/pages",
                headers=headers,
                params=params,
            )
            items = resp.get("results", [])
            pages.extend(items)

            if len(pages) >= max_pages:
                break

            next_link = resp.get("_links", {}).get("next", "")
            if not next_link:
                break
            import re
            cursor_match = re.search(r"cursor=([^&]+)", next_link)
            if cursor_match:
                cursor = cursor_match.group(1)
            else:
                break

        return pages[:max_pages]

    async def _list_pages_server(
        self,
        client: APIClient,
        headers: dict,
        space_key: str,
        page_size: int = 50,
        max_pages: int = 5000,
    ) -> list[dict]:
        """Server: 列出空间下的页面并获取内容（v1 API）。"""
        pages = []
        start = 0

        for _ in range(100):
            resp = await client.get(
                "/rest/api/content",
                headers=headers,
                params={
                    "spaceKey": space_key,
                    "type": "page",
                    "expand": "body.storage,version",
                    "start": str(start),
                    "limit": str(min(page_size, 250)),
                },
            )
            items = resp.get("results", [])
            pages.extend(items)

            if len(pages) >= max_pages:
                break

            total = resp.get("totalSize", resp.get("size", 0))
            start += len(items)
            if start >= total or len(items) == 0:
                break

        return pages[:max_pages]


# ── 注册 ──
registry.register(ConfluenceConnector())
