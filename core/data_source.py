"""
AgentForge — 数据源提供者接口

定义从外部系统获取指标数据的抽象协议。
AgentForge 定义接口，部署方实现具体连接器。

数据源类型：
  - manual:   手动/对话录入（数据通过 record_business_signal 工具写入，无需采集）
  - computed: 系统内部计算（从已有数据推导）
  - api:      外部 API 对接（企业 BI、监控系统等）
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# ── 数据模型 ─────────────────────────────────────────────────────

@dataclass
class MetricValue:
    """从数据源获取的指标值"""
    value: float | None = None
    value_text: str = ""
    timestamp: str = ""          # ISO 格式
    metadata: dict = field(default_factory=dict)


# ── 抽象基类 ─────────────────────────────────────────────────────

class DataSourceProvider(ABC):
    """
    数据源提供者抽象基类。

    子类实现 fetch_metric() 即可对接一种数据源类型。
    """

    source_type: str = ""  # "manual" | "computed" | "api"

    @abstractmethod
    async def fetch_metric(
        self,
        endpoint: str,
        query: str,
        config: dict | None = None,
    ) -> MetricValue | None:
        """
        拉取单个指标的最新值。

        Args:
            endpoint: 数据源标识（如注册的系统 ID "bi-system"）
            query:    数据源内的查询标识（如 "ad_revenue_daily"）
            config:   额外配置参数

        Returns:
            MetricValue 或 None（不可用时）
        """
        ...

    async def fetch_batch(
        self,
        endpoint: str,
        queries: list[str],
        config: dict | None = None,
    ) -> dict[str, MetricValue]:
        """
        批量拉取多个指标。默认实现：逐个调用 fetch_metric。
        子类可重写以优化批量请求。
        """
        results: dict[str, MetricValue] = {}
        for q in queries:
            try:
                val = await self.fetch_metric(endpoint, q, config)
                if val is not None:
                    results[q] = val
            except Exception as e:
                logger.debug("fetch_metric(%s, %s) 失败: %s", endpoint, q, e)
        return results


# ── 注册表 ────────────────────────────────────────────────────────

class DataSourceRegistry:
    """数据源提供者注册表（单例模式）"""

    _instance: DataSourceRegistry | None = None

    def __init__(self):
        self._providers: dict[str, DataSourceProvider] = {}

    @classmethod
    def get_instance(cls) -> DataSourceRegistry:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def register(self, provider: DataSourceProvider) -> None:
        """注册一个数据源提供者"""
        self._providers[provider.source_type] = provider
        logger.info("注册数据源: %s", provider.source_type)

    def get(self, source_type: str) -> DataSourceProvider | None:
        """获取指定类型的数据源提供者"""
        return self._providers.get(source_type)

    def available_types(self) -> list[str]:
        """列出所有已注册的数据源类型"""
        return list(self._providers.keys())


# ── 内置实现 ──────────────────────────────────────────────────────

class ManualDataSource(DataSourceProvider):
    """
    手动/对话录入数据源。

    数据已通过 record_business_signal 工具或对话提取写入 business_signals 表，
    无需主动采集。fetch_metric 始终返回 None。
    """

    source_type = "manual"

    async def fetch_metric(
        self, endpoint: str, query: str, config: dict | None = None,
    ) -> MetricValue | None:
        return None


class ComputedDataSource(DataSourceProvider):
    """
    系统内部计算型数据源。

    从 business_signals 表读取已有数据，或从系统内部状态推导。
    """

    source_type = "computed"

    def __init__(self, memory_store: Any = None):
        self._store = memory_store

    async def fetch_metric(
        self, endpoint: str, query: str, config: dict | None = None,
    ) -> MetricValue | None:
        if not self._store:
            return None

        try:
            # 尝试从 workstation_metrics 表获取
            metrics = await self._store.get_latest_metrics("", "")
            for m in metrics:
                if m.get("key") == query:
                    return MetricValue(
                        value=m.get("value"),
                        timestamp=m.get("updated_at", ""),
                    )
        except Exception:
            pass

        return None


class ApiDataSource(DataSourceProvider):
    """
    外部 API 数据源 — 复用知识库连接器的 HTTP/认证/JSON提取 能力。

    工作流程:
      1. 按 endpoint 名称从 knowledge_connectors 表查找连接配置
      2. 复用 ApiConnector 的认证构建 + HTTP 请求能力
      3. 用 extract_json_path 从响应 JSON 中提取指标数值
      4. 返回 MetricValue（由 MetricCollector 写入 business_signals 表）

    连接配置通过知识库数据源管理页面创建（connector_type="metric_api"），
    包含：base_url, auth_type, api_key 等，与知识库 API 连接器共用字段。

    岗位 YAML 中的 source 配置示例:
      source:
        type: "api"
        endpoint: "bi-system"        # → knowledge_connectors.name
        query: "/metrics/revenue"    # → API 路径（追加到 base_url）
        value_path: "data.value"     # → 从响应提取数值的 JSON 路径
        refresh: "1h"
    """

    source_type = "api"

    def __init__(self, db_path: str = ""):
        self._db_path = db_path
        self._connector_cache: dict[str, dict] = {}  # endpoint_name → config

    async def _load_connector_config(self, endpoint_name: str) -> dict | None:
        """按名称查找连接器配置（带缓存）"""
        if endpoint_name in self._connector_cache:
            return self._connector_cache[endpoint_name]

        if not self._db_path:
            return None

        try:
            import json as _json
            import aiosqlite
            async with aiosqlite.connect(self._db_path) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    """SELECT config FROM knowledge_connectors
                       WHERE name = ? AND connector_type IN ('metric_api', 'api')
                       AND enabled = 1
                       ORDER BY connector_type = 'metric_api' DESC
                       LIMIT 1""",
                    (endpoint_name,),
                ) as cur:
                    row = await cur.fetchone()
                    if not row:
                        return None
                    config = _json.loads(row["config"])
                    self._connector_cache[endpoint_name] = config
                    return config
        except Exception as e:
            logger.debug("加载连接器配置失败 (%s): %s", endpoint_name, e)
            return None

    async def fetch_metric(
        self, endpoint: str, query: str, config: dict | None = None,
    ) -> MetricValue | None:
        """
        从外部 API 拉取单个指标值。

        Args:
            endpoint: 连接器名称（对应 knowledge_connectors.name）
            query:    API 路径或查询标识
            config:   岗位 YAML 中的 source 配置（含 value_path 等）
        """
        connector_config = await self._load_connector_config(endpoint)
        if not connector_config:
            logger.debug("未找到数据源连接器: %s", endpoint)
            return None

        config = config or {}
        value_path = config.get("value_path", "data.value")

        try:
            from knowledge.connectors._http_helpers import APIClient, extract_json_path
            from knowledge.connectors.api_connector import ApiConnector

            # 复用 ApiConnector 的认证构建
            api_connector = ApiConnector()
            auth_headers, auth_params = await api_connector._build_auth(connector_config)

            # 构建请求
            base_url = connector_config.get("base_url", "").rstrip("/")
            custom_headers = api_connector._parse_json_config(
                connector_config.get("custom_headers"),
            )
            all_headers = {**custom_headers, **auth_headers}

            query_params = api_connector._parse_json_config(
                connector_config.get("query_params"),
            )
            all_params = {**query_params, **auth_params}

            # query 作为 API 端点路径
            api_endpoint = query if query.startswith("/") else f"/{query}"

            client = APIClient(base_url=base_url, timeout=30, max_retries=2)
            response = await client.request(
                "GET",
                api_endpoint,
                headers=all_headers,
                params=all_params,
            )

            # 用 JSON 路径提取数值
            raw_value = extract_json_path(response, value_path)
            if raw_value is None:
                logger.debug("指标值路径 '%s' 未找到数据", value_path)
                return None

            # 尝试转为数值
            if isinstance(raw_value, (int, float)):
                value = float(raw_value)
            else:
                try:
                    value = float(str(raw_value))
                except (ValueError, TypeError):
                    return MetricValue(value=None, value_text=str(raw_value)[:200])

            # 提取时间戳（可选）
            timestamp_path = config.get("timestamp_path", "")
            timestamp = ""
            if timestamp_path:
                ts_raw = extract_json_path(response, timestamp_path)
                if ts_raw:
                    timestamp = str(ts_raw)

            return MetricValue(
                value=value,
                timestamp=timestamp,
                metadata={"endpoint": endpoint, "query": query},
            )

        except Exception as e:
            logger.debug("API 指标拉取失败 (%s/%s): %s", endpoint, query, e)
            return None


# ── 初始化默认注册 ────────────────────────────────────────────────

def init_default_registry(
    memory_store: Any = None, db_path: str = "",
) -> DataSourceRegistry:
    """初始化并返回包含内置 Provider 的注册表"""
    registry = DataSourceRegistry.get_instance()
    registry.register(ManualDataSource())
    registry.register(ComputedDataSource(memory_store))
    registry.register(ApiDataSource(db_path=db_path))
    return registry
