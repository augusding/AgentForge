"""
通用 REST API 连接器 — 接入任意 REST API 作为知识源

支持:
- 5 种认证方式: none / api_key / basic / bearer / oauth2_client
- 4 种分页模式: none / offset / cursor / page_number
- 灵活的 JSON 路径映射（id / title / content / updated）
- 增量同步（基于时间参数）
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
    SchemaField,
    TestResult,
    registry,
)
from knowledge.connectors._http_helpers import (
    APIClient,
    extract_json_path,
    make_cache_key,
    token_manager,
)

logger = logging.getLogger(__name__)


class ApiConnector(BaseConnector):
    """
    通用 REST API 连接器。

    让用户接入任意 REST API 作为知识源，通过配置字段映射
    将 API 响应中的数据提取为统一的 Document 格式。
    """

    connector_type = "api"
    display_name = "REST API"
    icon = "🌐"
    description = "接入任意 REST API，灵活映射字段为知识文档"

    @classmethod
    def get_config_fields(cls) -> list[ConfigFieldDef]:
        return [
            # ── 认证信息 ──
            ConfigFieldDef(
                key="auth_type",
                field_type="select",
                title="认证方式",
                default="none",
                options=[
                    {"value": "none", "label": "无认证"},
                    {"value": "api_key", "label": "API Key"},
                    {"value": "basic", "label": "Basic Auth"},
                    {"value": "bearer", "label": "Bearer Token"},
                    {"value": "oauth2_client", "label": "OAuth2 Client Credentials"},
                ],
                required=True,
                group="认证信息",
            ),
            ConfigFieldDef(
                key="api_key_name",
                field_type="string",
                title="API Key 参数名",
                placeholder="例如: X-API-Key, api_key",
                group="认证信息",
                help_text="API Key 的 Header 名称或 Query 参数名",
            ),
            ConfigFieldDef(
                key="api_key_value",
                field_type="password",
                title="API Key 值",
                placeholder="你的 API Key",
                group="认证信息",
            ),
            ConfigFieldDef(
                key="api_key_location",
                field_type="select",
                title="API Key 位置",
                default="header",
                options=[
                    {"value": "header", "label": "Header"},
                    {"value": "query", "label": "Query 参数"},
                ],
                group="认证信息",
            ),
            ConfigFieldDef(
                key="basic_username",
                field_type="string",
                title="用户名（Basic Auth）",
                group="认证信息",
            ),
            ConfigFieldDef(
                key="basic_password",
                field_type="password",
                title="密码（Basic Auth）",
                group="认证信息",
            ),
            ConfigFieldDef(
                key="bearer_token",
                field_type="password",
                title="Bearer Token",
                group="认证信息",
            ),
            ConfigFieldDef(
                key="oauth2_token_url",
                field_type="string",
                title="Token Endpoint（OAuth2）",
                placeholder="https://auth.example.com/oauth/token",
                group="认证信息",
            ),
            ConfigFieldDef(
                key="oauth2_client_id",
                field_type="string",
                title="Client ID（OAuth2）",
                group="认证信息",
            ),
            ConfigFieldDef(
                key="oauth2_client_secret",
                field_type="password",
                title="Client Secret（OAuth2）",
                group="认证信息",
            ),
            ConfigFieldDef(
                key="oauth2_scope",
                field_type="string",
                title="Scope（OAuth2，可选）",
                placeholder="read api.data",
                group="认证信息",
            ),

            # ── 请求配置 ──
            ConfigFieldDef(
                key="base_url",
                field_type="string",
                title="API 基础 URL",
                placeholder="https://api.example.com",
                required=True,
                group="请求配置",
            ),
            ConfigFieldDef(
                key="endpoint",
                field_type="string",
                title="数据端点",
                placeholder="/v1/documents",
                required=True,
                group="请求配置",
                help_text="相对于基础 URL 的路径",
            ),
            ConfigFieldDef(
                key="http_method",
                field_type="select",
                title="HTTP 方法",
                default="GET",
                options=[
                    {"value": "GET", "label": "GET"},
                    {"value": "POST", "label": "POST"},
                ],
                group="请求配置",
            ),
            ConfigFieldDef(
                key="custom_headers",
                field_type="code",
                title="自定义 Headers（JSON）",
                placeholder='{"X-Custom-Header": "value"}',
                group="请求配置",
                language="json",
                help_text="JSON 格式的额外请求头",
            ),
            ConfigFieldDef(
                key="query_params",
                field_type="code",
                title="查询参数（JSON）",
                placeholder='{"type": "article", "status": "published"}',
                group="请求配置",
                language="json",
                help_text="JSON 格式的 URL 查询参数",
            ),
            ConfigFieldDef(
                key="request_body",
                field_type="code",
                title="请求体（JSON，仅 POST）",
                placeholder='{"filter": {"status": "active"}}',
                group="请求配置",
                language="json",
                help_text="POST 请求时的 JSON 请求体",
            ),

            # ── 数据映射 ──
            ConfigFieldDef(
                key="items_path",
                field_type="string",
                title="数据列表路径",
                placeholder="data.items",
                default="data",
                required=True,
                group="数据映射",
                help_text="响应 JSON 中数据数组的路径（点号分隔），例如 data.items, results, $（根为数组）",
            ),
            ConfigFieldDef(
                key="id_path",
                field_type="string",
                title="ID 字段路径",
                placeholder="id",
                default="id",
                group="数据映射",
                help_text="每条数据中唯一标识字段的路径",
            ),
            ConfigFieldDef(
                key="title_path",
                field_type="string",
                title="标题字段路径",
                placeholder="title",
                default="title",
                group="数据映射",
            ),
            ConfigFieldDef(
                key="content_path",
                field_type="string",
                title="内容字段路径",
                placeholder="content",
                default="content",
                group="数据映射",
                help_text="文档正文的字段路径",
            ),
            ConfigFieldDef(
                key="updated_path",
                field_type="string",
                title="更新时间字段路径",
                placeholder="updated_at",
                default="updated_at",
                group="数据映射",
                help_text="用于增量同步的时间字段",
            ),

            # ── 分页配置 ──
            ConfigFieldDef(
                key="pagination_type",
                field_type="select",
                title="分页方式",
                default="none",
                options=[
                    {"value": "none", "label": "无分页"},
                    {"value": "offset", "label": "Offset/Limit"},
                    {"value": "cursor", "label": "游标 (Cursor)"},
                    {"value": "page_number", "label": "页码 (Page Number)"},
                ],
                group="分页配置",
            ),
            ConfigFieldDef(
                key="offset_param",
                field_type="string",
                title="Offset 参数名",
                default="offset",
                group="分页配置",
            ),
            ConfigFieldDef(
                key="limit_param",
                field_type="string",
                title="Limit 参数名",
                default="limit",
                group="分页配置",
            ),
            ConfigFieldDef(
                key="limit_value",
                field_type="number",
                title="每页数量",
                default=50,
                group="分页配置",
            ),
            ConfigFieldDef(
                key="cursor_param",
                field_type="string",
                title="游标参数名",
                default="cursor",
                group="分页配置",
                help_text="发送游标值的参数名",
            ),
            ConfigFieldDef(
                key="cursor_path",
                field_type="string",
                title="游标响应路径",
                default="data.next_cursor",
                group="分页配置",
                help_text="响应中下一页游标值的 JSON 路径",
            ),
            ConfigFieldDef(
                key="page_param",
                field_type="string",
                title="页码参数名",
                default="page",
                group="分页配置",
            ),
            ConfigFieldDef(
                key="page_size_param",
                field_type="string",
                title="页大小参数名",
                default="page_size",
                group="分页配置",
            ),
            ConfigFieldDef(
                key="total_path",
                field_type="string",
                title="总数路径",
                placeholder="data.total",
                group="分页配置",
                help_text="响应中数据总数的 JSON 路径（用于判断是否还有更多页）",
            ),

            # ── 增量同步 ──
            ConfigFieldDef(
                key="since_param",
                field_type="string",
                title="增量时间参数名",
                placeholder="updated_since, modified_after",
                group="增量同步",
                help_text="传递上次同步时间的参数名，留空则每次全量拉取",
            ),
            ConfigFieldDef(
                key="since_format",
                field_type="select",
                title="时间格式",
                default="iso",
                options=[
                    {"value": "iso", "label": "ISO 8601"},
                    {"value": "unix_seconds", "label": "Unix 秒"},
                    {"value": "unix_ms", "label": "Unix 毫秒"},
                ],
                group="增量同步",
            ),
            ConfigFieldDef(
                key="max_pages",
                field_type="number",
                title="最大拉取页数",
                default=100,
                group="增量同步",
                help_text="单次同步的最大请求页数（防止无限拉取）",
            ),
        ]

    # ── 认证构建 ──────────────────────────────────

    async def _build_auth(
        self, config: dict
    ) -> tuple[dict[str, str], dict[str, str]]:
        """
        根据 auth_type 构建认证 headers 和 params。

        Returns:
            (extra_headers, extra_params)
        """
        auth_type = config.get("auth_type", "none")
        headers: dict[str, str] = {}
        params: dict[str, str] = {}

        if auth_type == "api_key":
            key_name = config.get("api_key_name", "X-API-Key")
            key_value = config.get("api_key_value", "")
            location = config.get("api_key_location", "header")
            if location == "query":
                params[key_name] = key_value
            else:
                headers[key_name] = key_value

        elif auth_type == "basic":
            username = config.get("basic_username", "")
            password = config.get("basic_password", "")
            encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
            headers["Authorization"] = f"Basic {encoded}"

        elif auth_type == "bearer":
            token = config.get("bearer_token", "")
            headers["Authorization"] = f"Bearer {token}"

        elif auth_type == "oauth2_client":
            token = await self._get_oauth2_token(config)
            headers["Authorization"] = f"Bearer {token}"

        return headers, params

    async def _get_oauth2_token(self, config: dict) -> str:
        """OAuth2 Client Credentials 流程获取 token。"""
        client_id = config.get("oauth2_client_id", "")
        client_secret = config.get("oauth2_client_secret", "")
        token_url = config.get("oauth2_token_url", "")
        scope = config.get("oauth2_scope", "")

        if not token_url or not client_id:
            raise RuntimeError("OAuth2 配置不完整: 需要 Token URL 和 Client ID")

        cache_key = make_cache_key("oauth2", client_id, token_url)
        cached = token_manager.get_token(cache_key)
        if cached:
            return cached

        import httpx
        async with httpx.AsyncClient(timeout=15) as http:
            data = {
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            }
            if scope:
                data["scope"] = scope

            resp = await http.post(
                token_url,
                data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"OAuth2 Token 获取失败: HTTP {resp.status_code} - {resp.text[:200]}"
                )
            result = resp.json()

        access_token = result.get("access_token", "")
        if not access_token:
            raise RuntimeError(f"OAuth2 响应中无 access_token: {result}")

        expires_in = result.get("expires_in", 3600)
        token_manager.set_token(cache_key, access_token, expires_in)
        return access_token

    # ── 请求辅助 ──────────────────────────────────

    def _parse_json_config(self, value: Any) -> dict:
        """解析 JSON 字符串配置为 dict。"""
        if not value:
            return {}
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                return parsed if isinstance(parsed, dict) else {}
            except (json.JSONDecodeError, TypeError):
                return {}
        return {}

    async def _do_request(
        self,
        config: dict,
        extra_params: dict | None = None,
    ) -> dict:
        """执行 API 请求并返回完整响应。"""
        base_url = config.get("base_url", "").rstrip("/")
        endpoint = config.get("endpoint", "")
        method = config.get("http_method", "GET").upper()

        auth_headers, auth_params = await self._build_auth(config)

        # 合并自定义 headers
        custom_headers = self._parse_json_config(config.get("custom_headers"))
        all_headers = {**custom_headers, **auth_headers}

        # 合并查询参数
        query_params = self._parse_json_config(config.get("query_params"))
        all_params = {**query_params, **auth_params, **(extra_params or {})}

        # 请求体
        body = None
        if method == "POST":
            body = self._parse_json_config(config.get("request_body"))

        client = APIClient(base_url=base_url, timeout=30, max_retries=2)
        return await client.request(
            method,
            endpoint,
            headers=all_headers,
            params=all_params,
            json_body=body,
        )

    # ── 接口实现 ──────────────────────────────────

    async def test_connection(self, config: dict) -> TestResult:
        """
        测试 API 连接。

        发送一次请求并验证:
        1. HTTP 请求成功
        2. items_path 能解析为数组
        """
        base_url = config.get("base_url", "").strip()
        endpoint = config.get("endpoint", "").strip()

        if not base_url:
            return TestResult(success=False, message="请填写 API 基础 URL")
        if not endpoint:
            return TestResult(success=False, message="请填写数据端点")

        try:
            # 添加限制参数以减少数据量
            limit_param = config.get("limit_param", "limit")
            test_params = {limit_param: "1"}

            response = await self._do_request(config, extra_params=test_params)
            items_path = config.get("items_path", "data")
            items = extract_json_path(response, items_path)

            if items is None:
                return TestResult(
                    success=False,
                    message=f"响应中未找到数据路径 '{items_path}'，请检查映射配置",
                    details={"response_keys": list(response.keys()) if isinstance(response, dict) else []},
                )

            if not isinstance(items, list):
                return TestResult(
                    success=False,
                    message=f"数据路径 '{items_path}' 返回的不是数组（类型: {type(items).__name__}）",
                )

            return TestResult(
                success=True,
                message=f"连接成功，数据路径返回 {len(items)} 条记录",
                details={"item_count": len(items)},
            )
        except Exception as e:
            return TestResult(success=False, message=f"请求失败: {e}")

    async def fetch_schema(self, config: dict) -> SourceSchema:
        """
        获取 API 数据结构。

        请求一条数据，提取字段列表作为 schema 供用户参考。
        """
        try:
            limit_param = config.get("limit_param", "limit")
            response = await self._do_request(config, extra_params={limit_param: "1"})

            items_path = config.get("items_path", "data")
            items = extract_json_path(response, items_path)

            if not isinstance(items, list) or len(items) == 0:
                return SourceSchema(raw={"message": "无法获取示例数据", "response_keys": list(response.keys()) if isinstance(response, dict) else []})

            sample = items[0]
            fields = []
            if isinstance(sample, dict):
                for key, val in sample.items():
                    field_type = "string"
                    if isinstance(val, (int, float)):
                        field_type = "number"
                    elif isinstance(val, bool):
                        field_type = "boolean"
                    elif isinstance(val, list):
                        field_type = "array"
                    elif isinstance(val, dict):
                        field_type = "object"

                    sample_str = str(val)[:100] if val is not None else ""
                    fields.append(SchemaField(
                        name=key,
                        field_type=field_type,
                        sample_value=sample_str,
                    ))

            return SourceSchema(
                tables=[{
                    "name": "API Response",
                    "fields": [{"name": f.name, "type": f.field_type, "sample": f.sample_value} for f in fields],
                    "row_count": -1,
                }],
                raw={"sample_item": sample if isinstance(sample, dict) else str(sample)[:500]},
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
        拉取 API 数据（支持分页和增量）。

        流程:
        1. 构建认证参数
        2. 添加分页和增量参数
        3. 请求 API
        4. 通过 items_path 提取数据数组
        5. 通过字段映射转换为 Document 列表
        6. 处理分页并继续请求
        """
        documents: list[Document] = []
        errors: list[str] = []

        # 解析映射配置
        items_path = config.get("items_path", "data")
        id_path = config.get("id_path", "id")
        title_path = config.get("title_path", "title")
        content_path = config.get("content_path", "content")
        updated_path = config.get("updated_path", "updated_at")

        # 分页配置
        pagination_type = config.get("pagination_type", "none")
        max_pages = int(config.get("max_pages", 100))
        limit_value = int(config.get("limit_value", 50))

        # 解析游标
        cursor_data: dict = {}
        if last_cursor:
            try:
                cursor_data = json.loads(last_cursor)
            except (json.JSONDecodeError, TypeError):
                cursor_data = {}
        last_sync_time = cursor_data.get("last_sync_time", "")

        page = 0
        offset = 0
        page_cursor = ""
        total_count = None

        for page_num in range(max_pages):
            extra_params: dict[str, str] = {}

            # ── 增量参数 ──
            since_param = config.get("since_param", "")
            if since_param and last_sync_time:
                since_format = config.get("since_format", "iso")
                if since_format == "unix_seconds":
                    try:
                        dt = datetime.fromisoformat(last_sync_time)
                        extra_params[since_param] = str(int(dt.timestamp()))
                    except (ValueError, TypeError):
                        extra_params[since_param] = last_sync_time
                elif since_format == "unix_ms":
                    try:
                        dt = datetime.fromisoformat(last_sync_time)
                        extra_params[since_param] = str(int(dt.timestamp() * 1000))
                    except (ValueError, TypeError):
                        extra_params[since_param] = last_sync_time
                else:
                    extra_params[since_param] = last_sync_time

            # ── 分页参数 ──
            if pagination_type == "offset":
                offset_param = config.get("offset_param", "offset")
                limit_param = config.get("limit_param", "limit")
                extra_params[offset_param] = str(offset)
                extra_params[limit_param] = str(limit_value)

            elif pagination_type == "cursor":
                cursor_param = config.get("cursor_param", "cursor")
                limit_param = config.get("limit_param", "limit")
                extra_params[limit_param] = str(limit_value)
                if page_cursor:
                    extra_params[cursor_param] = page_cursor

            elif pagination_type == "page_number":
                page_param = config.get("page_param", "page")
                page_size_param = config.get("page_size_param", "page_size")
                extra_params[page_param] = str(page_num + 1)
                extra_params[page_size_param] = str(limit_value)

            # ── 发送请求 ──
            try:
                response = await self._do_request(config, extra_params=extra_params)
            except Exception as e:
                errors.append(f"第 {page_num + 1} 页请求失败: {e}")
                break

            # ── 提取数据 ──
            items = extract_json_path(response, items_path)
            if not isinstance(items, list):
                if page_num == 0:
                    errors.append(f"数据路径 '{items_path}' 未返回数组")
                break

            if len(items) == 0:
                break

            # ── 映射为 Document ──
            for item in items:
                try:
                    if not isinstance(item, dict):
                        continue

                    doc_id = extract_json_path(item, id_path)
                    doc_title = extract_json_path(item, title_path)
                    doc_content = extract_json_path(item, content_path)
                    doc_updated = extract_json_path(item, updated_path)

                    # 确保类型
                    source_id = str(doc_id) if doc_id is not None else ""
                    title = str(doc_title) if doc_title is not None else "Untitled"
                    content = str(doc_content) if doc_content is not None else ""
                    updated_at = str(doc_updated) if doc_updated is not None else ""

                    if not source_id:
                        continue

                    documents.append(Document(
                        source_id=f"api_{source_id}",
                        title=title,
                        content=content,
                        source_type="api_item",
                        metadata={
                            "connector": "api",
                            "original_id": source_id,
                            "api_base_url": config.get("base_url", ""),
                        },
                        updated_at=updated_at,
                    ))
                except Exception as e:
                    errors.append(f"项目映射错误: {e}")

            # ── 判断是否继续分页 ──
            has_more = False

            if pagination_type == "offset":
                offset += len(items)
                # 检查总数
                total_path = config.get("total_path", "")
                if total_path:
                    t = extract_json_path(response, total_path)
                    if isinstance(t, (int, float)):
                        total_count = int(t)
                has_more = len(items) >= limit_value
                if total_count is not None and offset >= total_count:
                    has_more = False

            elif pagination_type == "cursor":
                cursor_response_path = config.get("cursor_path", "data.next_cursor")
                next_cursor = extract_json_path(response, cursor_response_path)
                if next_cursor and str(next_cursor).strip():
                    page_cursor = str(next_cursor)
                    has_more = True
                else:
                    has_more = False

            elif pagination_type == "page_number":
                total_path = config.get("total_path", "")
                if total_path:
                    t = extract_json_path(response, total_path)
                    if isinstance(t, (int, float)):
                        total_count = int(t)
                fetched_so_far = (page_num + 1) * limit_value
                has_more = len(items) >= limit_value
                if total_count is not None and fetched_so_far >= total_count:
                    has_more = False

            else:
                # no pagination
                has_more = False

            if not has_more:
                break

        # ── 构建新游标 ──
        new_cursor_data = {
            "last_sync_time": datetime.utcnow().isoformat(),
            "total_fetched": len(documents),
        }

        return FetchResult(
            documents=documents,
            new_cursor=json.dumps(new_cursor_data),
            has_more=False,  # 单次 fetch_data 调用完成所有分页
            errors=errors,
        )


# ── 注册 ──
registry.register(ApiConnector())
