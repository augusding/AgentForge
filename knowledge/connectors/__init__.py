"""
AgentForge Knowledge Connectors — 知识连接器框架

提供统一的数据源接入能力，支持：
- 本地文件夹（含 watchdog 监控）
- 数据库（MySQL / PostgreSQL / SQLite / SQL Server）
- 通用 REST API（Phase 2）
- 预置平台模板：飞书 / 腾讯文档 / 钉钉 / Confluence（Phase 2）
"""

from knowledge.connectors.base import (
    BaseConnector,
    ConnectorRegistry,
    ConnectorConfig,
    SyncState,
    SyncLog,
    FetchResult,
    TestResult,
    SourceSchema,
    SchemaField,
    Document,
)

__all__ = [
    "BaseConnector",
    "ConnectorRegistry",
    "ConnectorConfig",
    "SyncState",
    "SyncLog",
    "FetchResult",
    "TestResult",
    "SourceSchema",
    "SchemaField",
    "Document",
]
