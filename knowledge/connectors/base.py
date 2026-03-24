"""
Knowledge Connector 框架 — 基类、数据模型、注册中心

BaseConnector: 所有连接器的抽象基类
ConnectorRegistry: 连接器类型注册中心（单例）
数据模型: ConnectorConfig, SyncState, SyncLog, FetchResult, Document 等
"""

from __future__ import annotations

import logging
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


# ── 枚举 ─────────────────────────────────────────────

class ConnectorType(str, Enum):
    FOLDER = "folder"
    DATABASE = "database"
    API = "api"
    METRIC_API = "metric_api"   # 指标 API（采集业务指标数值）
    PRESET = "preset"
    SCRIPT = "script"
    # Phase 2: 预置平台连接器
    FEISHU = "feishu"
    CONFLUENCE = "confluence"
    DINGTALK = "dingtalk"
    TENCENT_DOCS = "tencent_docs"


class SyncStrategy(str, Enum):
    MANUAL = "manual"
    CRON = "cron"
    WATCH = "watch"       # 仅文件夹支持
    WEBHOOK = "webhook"   # Phase 2


class SyncStatus(str, Enum):
    IDLE = "idle"
    SYNCING = "syncing"
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


class IndexStatus(str, Enum):
    PENDING = "pending"
    INDEXING = "indexing"
    INDEXED = "indexed"
    FAILED = "failed"


# ── 数据模型 ──────────────────────────────────────────

@dataclass
class Document:
    """统一文档格式 — 所有连接器的输出都转换为此格式。"""
    source_id: str              # 源中的唯一标识（文件路径/行ID/API ID）
    title: str                  # 文档标题
    content: str                # 文档正文（纯文本）
    source_type: str            # "file" / "db_row" / "api_item"
    metadata: dict = field(default_factory=dict)   # 额外元数据
    updated_at: str = ""        # 源中的最后更新时间（ISO）

    def __post_init__(self):
        if not self.updated_at:
            self.updated_at = datetime.utcnow().isoformat()


@dataclass
class TestResult:
    """连接测试结果。"""
    success: bool
    message: str = ""
    details: dict = field(default_factory=dict)   # 额外信息（版本号、表数量等）


@dataclass
class SchemaField:
    """数据源字段描述。"""
    name: str
    field_type: str        # "string" / "number" / "datetime" / "text" / "blob"
    description: str = ""
    sample_value: str = ""


@dataclass
class SourceSchema:
    """数据源结构描述 — 用于前端展示字段选择。"""
    tables: list[dict] = field(default_factory=list)
    # 每个 table: {"name": "xxx", "fields": [SchemaField], "row_count": 123}
    folders: list[dict] = field(default_factory=list)
    # 每个 folder: {"path": "xxx", "file_count": 45, "file_types": ["pdf", "docx"]}
    raw: dict = field(default_factory=dict)
    # 其他源特有的结构信息


@dataclass
class FetchResult:
    """数据拉取结果。"""
    documents: list[Document] = field(default_factory=list)
    deleted_ids: list[str] = field(default_factory=list)   # 已删除的源ID列表
    new_cursor: str = ""        # 更新后的增量游标（JSON 字符串）
    has_more: bool = False      # 是否还有更多数据
    total_fetched: int = 0
    errors: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.total_fetched = len(self.documents)


@dataclass
class ConnectorConfig:
    """连接器配置 — 存储到 SQLite。"""
    id: str = ""
    org_id: str = ""
    connector_type: str = ""       # ConnectorType 值
    name: str = ""                 # 用户自定义名称
    config: dict = field(default_factory=dict)   # 具体连接配置
    field_mapping: dict = field(default_factory=dict)  # 字段映射
    sync_strategy: str = "manual"  # SyncStrategy 值
    cron_expression: str = ""      # 定时表达式
    enabled: bool = True
    created_at: str = ""
    updated_at: str = ""

    def __post_init__(self):
        if not self.id:
            self.id = uuid.uuid4().hex[:12]
        now = datetime.utcnow().isoformat()
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "org_id": self.org_id,
            "connector_type": self.connector_type,
            "name": self.name,
            "config": self.config,
            "field_mapping": self.field_mapping,
            "sync_strategy": self.sync_strategy,
            "cron_expression": self.cron_expression,
            "enabled": self.enabled,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class SyncState:
    """同步状态 — 跟踪每个连接器的同步进度。"""
    connector_id: str = ""
    last_sync_at: str = ""
    last_sync_status: str = "idle"  # SyncStatus 值
    last_sync_cursor: str = ""      # 增量游标（JSON 字符串）
    docs_total: int = 0
    docs_added: int = 0
    docs_updated: int = 0
    docs_deleted: int = 0
    error_message: str = ""

    def to_dict(self) -> dict:
        return {
            "connector_id": self.connector_id,
            "last_sync_at": self.last_sync_at,
            "last_sync_status": self.last_sync_status,
            "last_sync_cursor": self.last_sync_cursor,
            "docs_total": self.docs_total,
            "docs_added": self.docs_added,
            "docs_updated": self.docs_updated,
            "docs_deleted": self.docs_deleted,
            "error_message": self.error_message,
        }


@dataclass
class SyncLog:
    """同步日志 — 每次同步的详细记录。"""
    id: str = ""
    connector_id: str = ""
    started_at: str = ""
    finished_at: str = ""
    status: str = "syncing"         # SyncStatus 值
    docs_added: int = 0
    docs_updated: int = 0
    docs_deleted: int = 0
    errors: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0

    def __post_init__(self):
        if not self.id:
            self.id = uuid.uuid4().hex[:12]
        if not self.started_at:
            self.started_at = datetime.utcnow().isoformat()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "connector_id": self.connector_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "status": self.status,
            "docs_added": self.docs_added,
            "docs_updated": self.docs_updated,
            "docs_deleted": self.docs_deleted,
            "errors": self.errors,
            "duration_seconds": self.duration_seconds,
        }


# ── 连接器配置 Schema 描述（驱动前端自动渲染表单）────

@dataclass
class ConfigFieldDef:
    """配置字段定义 — 前端根据此定义渲染表单控件。"""
    key: str
    field_type: str     # "string" / "number" / "password" / "boolean" /
                        # "select" / "code" / "path" / "array"
    title: str          # 中文标签
    placeholder: str = ""
    required: bool = False
    default: Any = None
    options: list[dict] = field(default_factory=list)
    # select 类型: [{"value": "mysql", "label": "MySQL"}]
    group: str = ""     # 分组标签（"连接信息" / "数据范围" / "高级"）
    help_text: str = ""
    language: str = ""  # code 类型的语言（"sql" / "python"）


# ── 抽象基类 ──────────────────────────────────────────

class BaseConnector(ABC):
    """
    知识连接器抽象基类。

    子类必须实现:
    - connector_type: str         — 连接器类型标识
    - display_name: str           — 前端显示名称
    - icon: str                   — emoji 图标
    - config_fields: list         — 配置字段定义（驱动前端表单）
    - test_connection()           — 测试连接
    - fetch_schema()              — 获取源数据结构
    - fetch_data()                — 拉取数据
    """

    # ── 子类必须覆盖 ──

    connector_type: str = ""
    display_name: str = ""
    icon: str = "🔌"
    description: str = ""

    @classmethod
    @abstractmethod
    def get_config_fields(cls) -> list[ConfigFieldDef]:
        """返回配置字段定义列表，前端据此渲染配置表单。"""
        ...

    @abstractmethod
    async def test_connection(self, config: dict) -> TestResult:
        """
        测试连接是否可用。
        前端配置时用户点击「测试连接」按钮触发。
        """
        ...

    @abstractmethod
    async def fetch_schema(self, config: dict) -> SourceSchema:
        """
        获取数据源结构信息。
        数据库返回表+字段列表，文件夹返回目录树，API返回端点列表。
        前端展示供用户选择要同步的范围。
        """
        ...

    @abstractmethod
    async def fetch_data(
        self,
        config: dict,
        field_mapping: dict,
        last_cursor: str = "",
    ) -> FetchResult:
        """
        拉取数据（支持增量）。

        Args:
            config: 连接配置
            field_mapping: 字段映射（哪些字段作为标题/内容/时间戳）
            last_cursor: 上次同步的游标（JSON），空表示全量
        Returns:
            FetchResult 包含文档列表和新游标
        """
        ...

    # ── 通用方法 ──

    def get_type_info(self) -> dict:
        """返回连接器类型信息（前端连接器选择面板用）。"""
        return {
            "type": self.connector_type,
            "display_name": self.display_name,
            "icon": self.icon,
            "description": self.description,
            "config_fields": [
                {
                    "key": f.key,
                    "type": f.field_type,
                    "title": f.title,
                    "placeholder": f.placeholder,
                    "required": f.required,
                    "default": f.default,
                    "options": f.options,
                    "group": f.group,
                    "help_text": f.help_text,
                    "language": f.language,
                }
                for f in self.get_config_fields()
            ],
        }


# ── 连接器注册中心 ────────────────────────────────────

class ConnectorRegistry:
    """
    连接器类型注册中心（单例）。

    所有连接器子类在导入时自动注册。
    前端通过 GET /api/v1/knowledge/connector-types 获取所有可用类型。
    """

    _instance: ConnectorRegistry | None = None
    _connectors: dict[str, BaseConnector] = {}

    def __new__(cls) -> ConnectorRegistry:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._connectors = {}
        return cls._instance

    def register(self, connector: BaseConnector) -> None:
        """注册一个连接器实例。"""
        ctype = connector.connector_type
        if ctype in self._connectors:
            logger.warning("连接器类型 %s 已注册，覆盖", ctype)
        self._connectors[ctype] = connector
        logger.info("注册知识连接器: %s (%s)", connector.display_name, ctype)

    def get(self, connector_type: str) -> BaseConnector | None:
        """获取连接器实例。"""
        return self._connectors.get(connector_type)

    def list_types(self) -> list[dict]:
        """列出所有已注册的连接器类型信息。"""
        return [c.get_type_info() for c in self._connectors.values()]

    def get_all(self) -> dict[str, BaseConnector]:
        """返回所有已注册的连接器。"""
        return dict(self._connectors)


# ── 全局注册中心实例 ──

registry = ConnectorRegistry()
