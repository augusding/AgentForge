"""
指标 API 连接器 — 从外部 REST API 采集业务指标数值

复用 ApiConnector 的认证/HTTP 能力，但输出为指标数值而非知识文档。
配置字段精简为指标采集所需的最小集。

连接器类型: metric_api
用途: 在知识库数据源页面创建，岗位 YAML 中通过 source.endpoint 引用
"""

from __future__ import annotations

import json
import logging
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
)

logger = logging.getLogger(__name__)


class MetricApiConnector(BaseConnector):
    """
    指标 API 连接器 — 对接企业 BI/监控系统，采集业务指标。

    与知识库 API 连接器的区别:
    - 输出是数值（写入 business_signals），不是文档
    - 配置更简洁：无分页、无内容映射
    - 重点字段: base_url + 认证 + 指标值路径

    工作流:
    1. 用户在数据源页面创建 metric_api 连接器（填 URL + 认证）
    2. 岗位 YAML 中 source.endpoint 引用此连接器的 name
    3. MetricCollector 定时调用 → ApiDataSource → 本连接器的配置
    """

    connector_type = "metric_api"
    display_name = "指标 API"
    icon = "📊"
    description = "对接企业 BI、监控系统等 REST API，定时采集业务指标数值"

    @classmethod
    def get_config_fields(cls) -> list[ConfigFieldDef]:
        return [
            # ── 连接信息 ──
            ConfigFieldDef(
                key="base_url",
                field_type="string",
                title="API 基础 URL",
                placeholder="https://bi.company.com/api",
                required=True,
                group="连接信息",
                help_text="指标 API 的基础地址，岗位 YAML 中的 query 路径会追加到此 URL",
            ),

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
                placeholder="X-API-Key",
                group="认证信息",
                help_text="Header 名称或 Query 参数名",
            ),
            ConfigFieldDef(
                key="api_key_value",
                field_type="password",
                title="API Key 值",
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
                title="用户名",
                group="认证信息",
            ),
            ConfigFieldDef(
                key="basic_password",
                field_type="password",
                title="密码",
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
                title="Token Endpoint",
                placeholder="https://auth.example.com/oauth/token",
                group="认证信息",
            ),
            ConfigFieldDef(
                key="oauth2_client_id",
                field_type="string",
                title="Client ID",
                group="认证信息",
            ),
            ConfigFieldDef(
                key="oauth2_client_secret",
                field_type="password",
                title="Client Secret",
                group="认证信息",
            ),

            # ── 请求配置 ──
            ConfigFieldDef(
                key="custom_headers",
                field_type="code",
                title="自定义 Headers",
                placeholder='{"X-Custom": "value"}',
                group="请求配置",
                language="json",
                help_text="JSON 格式的额外请求头",
            ),
            ConfigFieldDef(
                key="query_params",
                field_type="code",
                title="默认查询参数",
                placeholder='{"format": "json"}',
                group="请求配置",
                language="json",
                help_text="每次请求都携带的默认查询参数",
            ),

            # ── 测试配置 ──
            ConfigFieldDef(
                key="test_endpoint",
                field_type="string",
                title="测试端点",
                placeholder="/metrics/health 或 /api/status",
                group="测试配置",
                help_text="用于「测试连接」的 API 路径（需返回 JSON）",
            ),
            ConfigFieldDef(
                key="test_value_path",
                field_type="string",
                title="测试值路径",
                placeholder="data.value",
                default="data.value",
                group="测试配置",
                help_text="测试端点响应中数值字段的 JSON 路径，用于验证能否提取到数值",
            ),
        ]

    # ── 认证构建（复用 ApiConnector 的逻辑）──

    async def _build_auth(self, config: dict) -> tuple[dict, dict]:
        """复用 ApiConnector 的认证构建"""
        from knowledge.connectors.api_connector import ApiConnector
        connector = ApiConnector()
        return await connector._build_auth(config)

    def _parse_json_config(self, value: Any) -> dict:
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

    # ── 接口实现 ──

    async def test_connection(self, config: dict) -> TestResult:
        """测试指标 API 连接"""
        base_url = config.get("base_url", "").strip()
        if not base_url:
            return TestResult(success=False, message="请填写 API 基础 URL")

        test_endpoint = config.get("test_endpoint", "").strip()
        if not test_endpoint:
            # 没有测试端点，仅验证认证
            test_endpoint = "/"

        try:
            auth_headers, auth_params = await self._build_auth(config)
            custom_headers = self._parse_json_config(config.get("custom_headers"))
            query_params = self._parse_json_config(config.get("query_params"))

            all_headers = {**custom_headers, **auth_headers}
            all_params = {**query_params, **auth_params}

            client = APIClient(base_url=base_url, timeout=15, max_retries=1)
            response = await client.request(
                "GET", test_endpoint,
                headers=all_headers, params=all_params,
            )

            # 尝试提取测试值
            test_value_path = config.get("test_value_path", "data.value")
            test_value = extract_json_path(response, test_value_path)

            if test_value is not None:
                return TestResult(
                    success=True,
                    message=f"连接成功，测试值: {test_value}",
                    details={"test_value": test_value},
                )

            return TestResult(
                success=True,
                message=f"连接成功（路径 '{test_value_path}' 未找到数值，请确认指标路径配置）",
                details={"response_keys": list(response.keys()) if isinstance(response, dict) else []},
            )

        except Exception as e:
            return TestResult(success=False, message=f"连接失败: {e}")

    async def fetch_schema(self, config: dict) -> SourceSchema:
        """获取 API 结构信息（展示响应字段供参考）"""
        base_url = config.get("base_url", "").strip()
        test_endpoint = config.get("test_endpoint", "/").strip()

        try:
            auth_headers, auth_params = await self._build_auth(config)
            custom_headers = self._parse_json_config(config.get("custom_headers"))
            query_params = self._parse_json_config(config.get("query_params"))

            client = APIClient(base_url=base_url, timeout=15, max_retries=1)
            response = await client.request(
                "GET", test_endpoint,
                headers={**custom_headers, **auth_headers},
                params={**query_params, **auth_params},
            )

            fields = []
            if isinstance(response, dict):
                for key, val in self._flatten_json(response, max_depth=3):
                    field_type = "number" if isinstance(val, (int, float)) else "string"
                    fields.append(SchemaField(
                        name=key,
                        field_type=field_type,
                        sample_value=str(val)[:100] if val is not None else "",
                    ))

            return SourceSchema(
                tables=[{
                    "name": "API Response",
                    "fields": [{"name": f.name, "type": f.field_type, "sample": f.sample_value} for f in fields],
                    "row_count": -1,
                }],
                raw={"sample": response if isinstance(response, dict) else str(response)[:500]},
            )
        except Exception as e:
            return SourceSchema(raw={"error": str(e)})

    async def fetch_data(
        self, config: dict, field_mapping: dict, last_cursor: str = "",
    ) -> FetchResult:
        """
        指标连接器不通过 fetch_data 拉取文档。
        指标采集由 MetricCollector → ApiDataSource 链路处理。
        此方法返回空结果。
        """
        return FetchResult(documents=[], new_cursor=last_cursor)

    @staticmethod
    def _flatten_json(
        data: dict, prefix: str = "", max_depth: int = 3, _depth: int = 0,
    ) -> list[tuple[str, Any]]:
        """扁平化 JSON 为 path → value 列表"""
        results: list[tuple[str, Any]] = []
        if _depth >= max_depth:
            return results
        for key, val in data.items():
            path = f"{prefix}.{key}" if prefix else key
            if isinstance(val, dict):
                results.extend(
                    MetricApiConnector._flatten_json(val, path, max_depth, _depth + 1)
                )
            elif isinstance(val, list):
                results.append((path, f"[array, {len(val)} items]"))
            else:
                results.append((path, val))
        return results


# ── 注册 ──
registry.register(MetricApiConnector())
