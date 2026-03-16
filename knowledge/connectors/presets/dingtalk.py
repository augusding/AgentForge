"""
钉钉文档连接器 — 通过钉钉开放平台 API 同步文档知识

支持:
- 钉钉知识库（文档空间）文档同步
- tenant_access_token 认证（AppKey + AppSecret）
- 增量同步（基于文档修改时间）

API 参考:
- 获取 access_token: GET https://oapi.dingtalk.com/gettoken
- 新版 API 使用 x-acs-dingtalk-access-token header
- 文档空间: POST https://api.dingtalk.com/v1.0/doc/spaces/query
- 文档列表: POST https://api.dingtalk.com/v1.0/doc/spaces/{spaceId}/docs/listFolder
"""

from __future__ import annotations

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
    TokenManager,
    make_cache_key,
    token_manager,
)

logger = logging.getLogger(__name__)


class DingTalkConnector(BaseConnector):
    """
    钉钉文档连接器。

    通过钉钉开放平台 API 同步知识库文档，
    支持文档空间浏览和增量同步。

    状态: 基础支持 — 认证和框架完整，内容 API 持续完善中。
    """

    connector_type = "dingtalk"
    display_name = "钉钉文档"
    icon = "💬"
    description = "同步钉钉知识库文档（基础支持）"

    # ── 旧版 API（获取 token）──
    LEGACY_BASE_URL = "https://oapi.dingtalk.com"
    # ── 新版 API（文档操作）──
    NEW_BASE_URL = "https://api.dingtalk.com"

    @classmethod
    def get_config_fields(cls) -> list[ConfigFieldDef]:
        return [
            # ── 应用凭证 ──
            ConfigFieldDef(
                key="app_key",
                field_type="string",
                title="AppKey",
                placeholder="钉钉应用的 AppKey",
                required=True,
                group="应用凭证",
                help_text="在钉钉开放平台 → 应用开发 → 应用凭证中获取",
            ),
            ConfigFieldDef(
                key="app_secret",
                field_type="password",
                title="AppSecret",
                placeholder="钉钉应用的 AppSecret",
                required=True,
                group="应用凭证",
            ),
            ConfigFieldDef(
                key="agent_id",
                field_type="string",
                title="AgentId（可选）",
                placeholder="钉钉应用的 AgentId",
                group="应用凭证",
                help_text="部分 API 需要，在应用信息页面获取",
            ),

            # ── 数据范围 ──
            ConfigFieldDef(
                key="space_ids",
                field_type="array",
                title="指定知识库 ID",
                placeholder="留空同步所有可访问的知识库",
                group="数据范围",
                help_text="可选，指定要同步的知识库 spaceId（逗号分隔）",
            ),
            ConfigFieldDef(
                key="doc_types",
                field_type="array",
                title="文档类型",
                placeholder="alidoc, markdown, file",
                default=["alidoc", "markdown"],
                group="数据范围",
                help_text="要同步的文档类型，默认同步 alidoc 和 markdown",
            ),

            # ── 高级 ──
            ConfigFieldDef(
                key="max_docs",
                field_type="number",
                title="最大文档数",
                default=5000,
                group="高级",
                help_text="单次同步的最大文档数量上限",
            ),
            ConfigFieldDef(
                key="api_base_url",
                field_type="string",
                title="API 基础 URL（旧版）",
                default="https://oapi.dingtalk.com",
                group="高级",
                help_text="通常无需修改",
            ),
        ]

    # ── 认证 ──────────────────────────────────────

    async def _get_access_token(self, config: dict) -> str:
        """
        获取钉钉 access_token。

        使用旧版接口: GET /gettoken?appkey=xxx&appsecret=xxx
        Token 有效期 7200 秒。
        """
        app_key = config.get("app_key", "")
        app_secret = config.get("app_secret", "")

        cache_key = make_cache_key("dingtalk", app_key)
        cached = token_manager.get_token(cache_key)
        if cached:
            return cached

        base_url = config.get("api_base_url", self.LEGACY_BASE_URL)
        client = APIClient(base_url=base_url, timeout=15)

        data = await client.get(
            "/gettoken",
            params={"appkey": app_key, "appsecret": app_secret},
        )

        errcode = data.get("errcode", -1)
        if errcode != 0:
            errmsg = data.get("errmsg", "未知错误")
            raise RuntimeError(f"获取钉钉 token 失败: [{errcode}] {errmsg}")

        access_token = data["access_token"]
        expires_in = data.get("expires_in", 7200)
        token_manager.set_token(cache_key, access_token, expires_in)
        return access_token

    def _new_api_client(self) -> APIClient:
        """创建新版 API 客户端。"""
        return APIClient(base_url=self.NEW_BASE_URL, timeout=30)

    def _new_api_headers(self, access_token: str) -> dict:
        """新版 API 请求头。"""
        return {
            "x-acs-dingtalk-access-token": access_token,
            "Content-Type": "application/json",
        }

    # ── 接口实现 ──────────────────────────────────

    async def test_connection(self, config: dict) -> TestResult:
        """测试钉钉连接 — 验证能否获取 access_token。"""
        app_key = config.get("app_key", "")
        app_secret = config.get("app_secret", "")

        if not app_key or not app_secret:
            return TestResult(
                success=False,
                message="请填写 AppKey 和 AppSecret",
            )

        try:
            token = await self._get_access_token(config)
            return TestResult(
                success=True,
                message=f"连接成功，access_token 已获取",
                details={"token_preview": token[:8] + "..."},
            )
        except Exception as e:
            return TestResult(
                success=False,
                message=f"认证失败: {e}",
            )

    async def fetch_schema(self, config: dict) -> SourceSchema:
        """
        获取钉钉知识库结构。

        列出所有可访问的文档空间及基础信息。
        """
        try:
            token = await self._get_access_token(config)
            client = self._new_api_client()
            headers = self._new_api_headers(token)

            spaces = []
            try:
                # 尝试获取用户空间列表
                resp = await client.post(
                    "/v1.0/doc/spaces/query",
                    headers=headers,
                    json_body={"maxResults": 50},
                )
                items = resp.get("items", [])
                for sp in items:
                    spaces.append({
                        "name": sp.get("name", sp.get("spaceId", "未命名")),
                        "space_id": sp.get("spaceId", ""),
                        "doc_count": sp.get("docCount", 0),
                    })
            except Exception as e:
                logger.warning("获取钉钉空间列表失败: %s", e)

            return SourceSchema(
                raw={
                    "spaces": spaces,
                    "note": "基础支持 — 可同步文档空间中的文档",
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
        拉取钉钉文档数据。

        当前实现: 基础框架 — 遍历空间列表，获取文档元数据。
        内容获取 API 需要根据文档类型使用不同端点，持续完善中。
        """
        max_docs = int(config.get("max_docs", 5000))
        space_id_filter = config.get("space_ids", [])

        # 解析上次游标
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
            token = await self._get_access_token(config)
            client = self._new_api_client()
            headers = self._new_api_headers(token)

            # 1. 获取空间列表
            spaces = []
            try:
                resp = await client.post(
                    "/v1.0/doc/spaces/query",
                    headers=headers,
                    json_body={"maxResults": 50},
                )
                spaces = resp.get("items", [])
            except Exception as e:
                errors.append(f"获取空间列表失败: {e}")
                return FetchResult(
                    documents=documents,
                    errors=errors,
                    new_cursor=last_cursor,
                )

            # 过滤指定空间
            if space_id_filter:
                filter_set = set(space_id_filter) if isinstance(space_id_filter, list) else {space_id_filter}
                spaces = [s for s in spaces if s.get("spaceId") in filter_set]

            # 2. 遍历每个空间获取文档
            for space in spaces:
                space_id = space.get("spaceId", "")
                space_name = space.get("name", space_id)
                if not space_id:
                    continue

                if len(documents) >= max_docs:
                    break

                try:
                    # 获取空间根目录文档列表
                    next_token = None
                    while True:
                        body: dict[str, Any] = {"maxResults": 50}
                        if next_token:
                            body["nextToken"] = next_token

                        resp = await client.post(
                            f"/v1.0/doc/spaces/{space_id}/docs/listFolder",
                            headers=headers,
                            json_body=body,
                        )

                        items = resp.get("items", [])
                        for item in items:
                            if len(documents) >= max_docs:
                                break

                            doc_id = item.get("nodeId", item.get("docId", ""))
                            doc_name = item.get("name", "未命名文档")
                            doc_type = item.get("docType", "unknown")
                            updated = item.get("updatedTime", item.get("modifiedTime", ""))

                            # 增量检查
                            if last_sync_time and updated and updated <= last_sync_time:
                                continue

                            # 构建文档（内容暂用元数据摘要）
                            content_text = (
                                f"[钉钉文档] {doc_name}\n"
                                f"空间: {space_name}\n"
                                f"类型: {doc_type}\n"
                                f"更新时间: {updated}\n"
                                f"\n（文档内容获取功能持续完善中）"
                            )

                            documents.append(Document(
                                source_id=f"dingtalk_{space_id}_{doc_id}",
                                title=doc_name,
                                content=content_text,
                                source_type="api_item",
                                metadata={
                                    "space_id": space_id,
                                    "space_name": space_name,
                                    "doc_id": doc_id,
                                    "doc_type": doc_type,
                                    "connector": "dingtalk",
                                },
                                updated_at=updated or datetime.utcnow().isoformat(),
                            ))

                        # 分页
                        next_token = resp.get("nextToken")
                        if not next_token or len(documents) >= max_docs:
                            break

                except Exception as e:
                    errors.append(f"空间 {space_name} 文档获取失败: {e}")

        except Exception as e:
            errors.append(f"钉钉连接失败: {e}")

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


# ── 注册 ──
registry.register(DingTalkConnector())
