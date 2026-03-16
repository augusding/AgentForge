"""
飞书文档连接器 — 通过飞书开放平台 API 同步 Wiki 知识库

支持:
- 飞书 Wiki 知识空间文档同步
- tenant_access_token 认证（App ID + App Secret）
- 空间列表 → 节点遍历（递归） → 文档内容获取
- 增量同步（基于文档 edit_time）

API 参考:
- 获取 tenant_access_token: POST /auth/v3/tenant_access_token/internal
- 知识空间列表: GET /wiki/v2/spaces
- 空间节点列表: GET /wiki/v2/spaces/{space_id}/nodes
- 文档原始内容: GET /docx/v1/documents/{document_id}/raw_content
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
    make_cache_key,
    token_manager,
)

logger = logging.getLogger(__name__)


class FeishuConnector(BaseConnector):
    """
    飞书文档连接器。

    通过飞书开放平台 API 同步知识空间（Wiki）中的文档，
    支持递归遍历节点树和增量同步。
    """

    connector_type = "feishu"
    display_name = "飞书文档"
    icon = "📘"
    description = "同步飞书知识库 Wiki 空间中的文档"

    DEFAULT_API_BASE = "https://open.feishu.cn/open-apis"

    @classmethod
    def get_config_fields(cls) -> list[ConfigFieldDef]:
        return [
            # ── 应用凭证 ──
            ConfigFieldDef(
                key="app_id",
                field_type="string",
                title="App ID",
                placeholder="飞书应用的 App ID",
                required=True,
                group="应用凭证",
                help_text="在飞书开放平台 → 应用管理 → 凭证与基础信息中获取",
            ),
            ConfigFieldDef(
                key="app_secret",
                field_type="password",
                title="App Secret",
                placeholder="飞书应用的 App Secret",
                required=True,
                group="应用凭证",
            ),
            ConfigFieldDef(
                key="api_base_url",
                field_type="string",
                title="API 基础 URL",
                default="https://open.feishu.cn/open-apis",
                group="应用凭证",
                help_text="通常无需修改；飞书国际版使用 https://open.larksuite.com/open-apis",
            ),

            # ── 数据范围 ──
            ConfigFieldDef(
                key="space_ids",
                field_type="array",
                title="指定空间 ID",
                placeholder="留空同步所有可访问的知识空间",
                group="数据范围",
                help_text="可选，指定要同步的知识空间 ID（逗号分隔）",
            ),
            ConfigFieldDef(
                key="include_sub_nodes",
                field_type="boolean",
                title="递归子节点",
                default=True,
                group="数据范围",
                help_text="是否递归遍历空间下的所有子节点",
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
        ]

    # ── 认证 ──────────────────────────────────────

    async def _get_tenant_token(self, config: dict) -> str:
        """
        获取飞书 tenant_access_token。

        使用 POST /auth/v3/tenant_access_token/internal 接口，
        Token 有效期 2 小时（7200 秒）。
        """
        app_id = config.get("app_id", "")
        app_secret = config.get("app_secret", "")
        base_url = config.get("api_base_url", self.DEFAULT_API_BASE)

        cache_key = make_cache_key("feishu", app_id)
        cached = token_manager.get_token(cache_key)
        if cached:
            return cached

        client = APIClient(base_url=base_url, timeout=15)
        data = await client.post(
            "/auth/v3/tenant_access_token/internal",
            json_body={"app_id": app_id, "app_secret": app_secret},
        )

        code = data.get("code", -1)
        if code != 0:
            msg = data.get("msg", "未知错误")
            raise RuntimeError(f"获取飞书 token 失败: [{code}] {msg}")

        token = data["tenant_access_token"]
        expire = data.get("expire", 7200)
        token_manager.set_token(cache_key, token, expire)
        return token

    def _make_client(self, config: dict) -> APIClient:
        """创建 API 客户端。"""
        base_url = config.get("api_base_url", self.DEFAULT_API_BASE)
        return APIClient(base_url=base_url, timeout=30)

    def _auth_header(self, token: str) -> dict:
        """构建认证 header。"""
        return {"Authorization": f"Bearer {token}"}

    # ── 接口实现 ──────────────────────────────────

    async def test_connection(self, config: dict) -> TestResult:
        """测试飞书连接 — 验证能否获取 tenant_access_token 并列出空间。"""
        app_id = config.get("app_id", "")
        app_secret = config.get("app_secret", "")

        if not app_id or not app_secret:
            return TestResult(
                success=False,
                message="请填写 App ID 和 App Secret",
            )

        try:
            token = await self._get_tenant_token(config)
            client = self._make_client(config)
            headers = self._auth_header(token)

            # 尝试列出空间以验证权限
            resp = await client.get(
                "/wiki/v2/spaces",
                headers=headers,
                params={"page_size": "1"},
            )
            code = resp.get("code", -1)
            if code != 0:
                msg = resp.get("msg", "权限不足")
                return TestResult(
                    success=False,
                    message=f"Token 有效但 Wiki 访问失败: [{code}] {msg}",
                    details={"hint": "请确保应用已开通 wiki:wiki:readonly 权限"},
                )

            items = resp.get("data", {}).get("items", [])
            has_more = resp.get("data", {}).get("has_more", False)
            total_hint = f"{len(items)}+" if has_more else str(len(items))

            return TestResult(
                success=True,
                message=f"连接成功，发现 {total_hint} 个知识空间",
                details={"spaces_found": len(items)},
            )
        except Exception as e:
            return TestResult(success=False, message=f"连接失败: {e}")

    async def fetch_schema(self, config: dict) -> SourceSchema:
        """获取飞书知识空间结构 — 列出所有空间及节点数量。"""
        try:
            token = await self._get_tenant_token(config)
            client = self._make_client(config)
            headers = self._auth_header(token)

            spaces = []
            page_token = ""

            for _ in range(20):  # 最多 20 页
                params: dict[str, str] = {"page_size": "50"}
                if page_token:
                    params["page_token"] = page_token

                resp = await client.get("/wiki/v2/spaces", headers=headers, params=params)
                code = resp.get("code", -1)
                if code != 0:
                    break

                data = resp.get("data", {})
                items = data.get("items", [])
                for sp in items:
                    spaces.append({
                        "space_id": sp.get("space_id", ""),
                        "name": sp.get("name", "未命名"),
                        "description": sp.get("description", ""),
                    })

                if not data.get("has_more"):
                    break
                page_token = data.get("page_token", "")
                if not page_token:
                    break

            return SourceSchema(
                raw={
                    "spaces": spaces,
                    "total_spaces": len(spaces),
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
        拉取飞书文档数据。

        流程:
        1. 列出所有知识空间（或过滤指定空间）
        2. 遍历每个空间的节点树
        3. 对每个文档节点获取内容
        4. 增量: 比较 edit_time 跳过未修改文档
        """
        max_docs = int(config.get("max_docs", 5000))
        space_id_filter = config.get("space_ids", [])
        include_sub = config.get("include_sub_nodes", True)

        # 解析游标
        cursor_data: dict = {}
        if last_cursor:
            try:
                cursor_data = json.loads(last_cursor)
            except (json.JSONDecodeError, TypeError):
                cursor_data = {}
        last_sync_time = cursor_data.get("last_sync_time", "")
        known_ids: set = set(cursor_data.get("known_doc_ids", []))

        documents: list[Document] = []
        errors: list[str] = []
        new_known_ids: list[str] = list(known_ids)

        try:
            token = await self._get_tenant_token(config)
            client = self._make_client(config)
            headers = self._auth_header(token)

            # 1. 获取空间列表
            spaces = await self._list_spaces(client, headers, space_id_filter)

            # 2. 遍历空间
            for space in spaces:
                space_id = space.get("space_id", "")
                space_name = space.get("name", space_id)
                if not space_id:
                    continue

                if len(documents) >= max_docs:
                    break

                try:
                    nodes = await self._list_nodes(
                        client, headers, space_id,
                        parent_node_token="",
                        recursive=include_sub,
                        max_nodes=max_docs - len(documents),
                    )

                    for node in nodes:
                        if len(documents) >= max_docs:
                            break

                        obj_type = node.get("obj_type", "")
                        if obj_type not in ("doc", "docx", "wiki"):
                            continue

                        node_token = node.get("node_token", "")
                        obj_token = node.get("obj_token", "")
                        title = node.get("title", "未命名文档")
                        edit_time = node.get("obj_edit_time", "")

                        # 增量检查
                        if last_sync_time and edit_time:
                            try:
                                edit_ts = float(edit_time) if edit_time.replace(".", "").isdigit() else 0
                                last_ts = datetime.fromisoformat(last_sync_time).timestamp() if last_sync_time else 0
                                if edit_ts > 0 and last_ts > 0 and edit_ts <= last_ts:
                                    continue
                            except (ValueError, TypeError):
                                pass

                        # 获取文档内容
                        content = await self._get_doc_content(client, headers, obj_token, obj_type)

                        doc_id = f"feishu_{space_id}_{node_token}"
                        documents.append(Document(
                            source_id=doc_id,
                            title=title,
                            content=content or f"[飞书文档] {title}",
                            source_type="api_item",
                            metadata={
                                "space_id": space_id,
                                "space_name": space_name,
                                "node_token": node_token,
                                "obj_token": obj_token,
                                "obj_type": obj_type,
                                "connector": "feishu",
                            },
                            updated_at=datetime.utcnow().isoformat(),
                        ))
                        new_known_ids.append(doc_id)

                except Exception as e:
                    errors.append(f"空间 '{space_name}' 同步失败: {e}")

        except Exception as e:
            errors.append(f"飞书连接失败: {e}")

        # 检测已删除的文档
        current_ids = {d.source_id for d in documents}
        deleted_ids = [did for did in known_ids if did not in current_ids]

        # 新游标
        new_cursor_data = {
            "last_sync_time": datetime.utcnow().isoformat(),
            "known_doc_ids": list(set(new_known_ids)),
        }

        return FetchResult(
            documents=documents,
            deleted_ids=deleted_ids,
            new_cursor=json.dumps(new_cursor_data),
            has_more=False,
            errors=errors,
        )

    # ── 内部方法 ──────────────────────────────────

    async def _list_spaces(
        self,
        client: APIClient,
        headers: dict,
        filter_ids: list[str] | None = None,
    ) -> list[dict]:
        """列出知识空间（支持分页）。"""
        spaces = []
        page_token = ""

        for _ in range(20):
            params: dict[str, str] = {"page_size": "50"}
            if page_token:
                params["page_token"] = page_token

            resp = await client.get("/wiki/v2/spaces", headers=headers, params=params)
            code = resp.get("code", -1)
            if code != 0:
                logger.warning("飞书空间列表失败: code=%d, msg=%s", code, resp.get("msg"))
                break

            data = resp.get("data", {})
            items = data.get("items", [])
            spaces.extend(items)

            if not data.get("has_more"):
                break
            page_token = data.get("page_token", "")
            if not page_token:
                break

        if filter_ids:
            filter_set = set(filter_ids) if isinstance(filter_ids, list) else {filter_ids}
            spaces = [s for s in spaces if s.get("space_id") in filter_set]

        return spaces

    async def _list_nodes(
        self,
        client: APIClient,
        headers: dict,
        space_id: str,
        parent_node_token: str = "",
        recursive: bool = True,
        max_nodes: int = 5000,
    ) -> list[dict]:
        """列出空间下的节点（支持递归和分页）。"""
        all_nodes = []
        page_token = ""

        for _ in range(50):
            params: dict[str, str] = {"page_size": "50"}
            if page_token:
                params["page_token"] = page_token
            if parent_node_token:
                params["parent_node_token"] = parent_node_token

            resp = await client.get(
                f"/wiki/v2/spaces/{space_id}/nodes",
                headers=headers,
                params=params,
            )
            code = resp.get("code", -1)
            if code != 0:
                logger.warning("飞书节点列表失败: space=%s, code=%d", space_id, code)
                break

            data = resp.get("data", {})
            items = data.get("items", [])

            for node in items:
                all_nodes.append(node)
                if len(all_nodes) >= max_nodes:
                    return all_nodes

                if recursive and node.get("has_child"):
                    child_token = node.get("node_token", "")
                    if child_token:
                        try:
                            children = await self._list_nodes(
                                client, headers, space_id,
                                parent_node_token=child_token,
                                recursive=True,
                                max_nodes=max_nodes - len(all_nodes),
                            )
                            all_nodes.extend(children)
                        except Exception as e:
                            logger.warning("递归子节点失败: %s", e)

                        if len(all_nodes) >= max_nodes:
                            return all_nodes

            if not data.get("has_more"):
                break
            page_token = data.get("page_token", "")
            if not page_token:
                break

        return all_nodes

    async def _get_doc_content(
        self,
        client: APIClient,
        headers: dict,
        obj_token: str,
        obj_type: str,
    ) -> str:
        """获取文档内容。"""
        if not obj_token:
            return ""

        try:
            if obj_type in ("docx", "wiki"):
                resp = await client.get(
                    f"/docx/v1/documents/{obj_token}/raw_content",
                    headers=headers,
                )
            elif obj_type == "doc":
                resp = await client.get(
                    f"/doc/v2/{obj_token}/raw_content",
                    headers=headers,
                )
            else:
                return f"[不支持的文档类型: {obj_type}]"

            code = resp.get("code", -1)
            if code != 0:
                return f"[获取内容失败: {resp.get('msg', '未知错误')}]"

            content = resp.get("data", {}).get("content", "")
            return content

        except Exception as e:
            logger.warning("获取文档内容失败 %s: %s", obj_token, e)
            return f"[获取内容出错: {e}]"


# ── 注册 ──
registry.register(FeishuConnector())
