"""
AgentForge V3 — REST API 通道

提供 HTTP API 供外部系统调用，基于 aiohttp 实现。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

import aiosqlite
import jwt

from channels.base import BaseChannel
from core.file_parser import FileParserRegistry, create_default_registry
from core.models import Attachment, UnifiedMessage

logger = logging.getLogger(__name__)

# ── 文件预览 HTML 样式常量 ────────────────────────────────

_BASE_CSS = """
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans SC', sans-serif;
       background: #f8fafb; color: #1a202c; line-height: 1.6; }
.preview-container { max-width: 1100px; margin: 0 auto; padding: 24px; }
h1 { font-size: 1.5em; margin: 16px 0 8px; color: #1e3a5f; }
h2 { font-size: 1.25em; margin: 14px 0 6px; color: #2d4a6f; }
h3 { font-size: 1.1em; margin: 12px 0 4px; }
h4 { font-size: 1em; margin: 10px 0 4px; }
p { margin: 6px 0; }
"""

_TABLE_CSS = """
.table-wrap { overflow-x: auto; margin: 12px 0; }
.csv-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.csv-table th { background: #1e3a5f; color: #fff; text-align: left;
                padding: 8px 12px; font-weight: 600; white-space: nowrap; }
.csv-table td { padding: 6px 12px; border-bottom: 1px solid #e2e8f0; }
.csv-table tr:nth-child(even) td { background: #f1f5f9; }
.csv-table tr:hover td { background: #e8f0fe; }
.sheet-title { margin-top: 24px; padding-bottom: 4px; border-bottom: 2px solid #4ecdc4; }
"""

_CODE_CSS = """
.code-block { background: #1e293b; color: #e2e8f0; padding: 16px; border-radius: 8px;
              font-family: 'Cascadia Code', 'Fira Code', Consolas, monospace;
              font-size: 13px; line-height: 1.5; overflow-x: auto; white-space: pre; }
.ln { display: inline-block; width: 3em; text-align: right; margin-right: 12px;
      color: #64748b; user-select: none; }
"""

_MD_CSS = """
.preview-container { font-size: 15px; }
.preview-container h1 { border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; }
.preview-container ul, .preview-container ol { margin: 8px 0 8px 24px; }
.preview-container code { background: #f1f5f9; padding: 2px 6px; border-radius: 4px;
                          font-size: 0.9em; font-family: monospace; }
.preview-container pre code { display: block; padding: 12px; border-radius: 8px;
                              background: #1e293b; color: #e2e8f0; overflow-x: auto; }
.preview-container blockquote { border-left: 3px solid #4ecdc4; padding-left: 12px;
                                color: #64748b; margin: 8px 0; }
.preview-container table { border-collapse: collapse; margin: 8px 0; }
.preview-container th, .preview-container td { border: 1px solid #e2e8f0; padding: 6px 10px; }
.preview-container th { background: #f1f5f9; }
"""

_SLIDE_CSS = """
.slide-card { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px;
              margin: 16px 0; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }
.slide-num { background: #1e3a5f; color: #fff; padding: 6px 14px;
             font-size: 12px; font-weight: 600; }
.slide-body { padding: 16px; font-size: 14px; min-height: 60px; }
.slide-body.empty { color: #94a3b8; font-style: italic; }
"""


class LoginRateLimiter:
    """内存滑动窗口限速器 — 防止暴力破解登录。"""

    def __init__(self, max_attempts: int = 5, window_seconds: int = 300):
        self.max_attempts = max_attempts
        self.window = window_seconds
        self._attempts: dict[str, list[float]] = {}

    def is_blocked(self, key: str) -> bool:
        now = time.time()
        attempts = self._attempts.get(key, [])
        attempts = [t for t in attempts if now - t < self.window]
        self._attempts[key] = attempts
        return len(attempts) >= self.max_attempts

    def record(self, key: str) -> None:
        now = time.time()
        if key not in self._attempts:
            self._attempts[key] = []
        self._attempts[key].append(now)

    def remaining(self, key: str) -> int:
        now = time.time()
        attempts = [t for t in self._attempts.get(key, []) if now - t < self.window]
        return max(0, self.max_attempts - len(attempts))


class SMSCodeRateLimiter:
    """短信验证码限速器 — 同一手机号 60s 内只能发一次。"""

    def __init__(self, cooldown_seconds: int = 60):
        self.cooldown = cooldown_seconds
        self._last_sent: dict[str, float] = {}

    def is_blocked(self, phone: str) -> bool:
        now = time.time()
        last = self._last_sent.get(phone, 0)
        return (now - last) < self.cooldown

    def record(self, phone: str) -> None:
        self._last_sent[phone] = time.time()

    def remaining_seconds(self, phone: str) -> int:
        now = time.time()
        last = self._last_sent.get(phone, 0)
        return max(0, int(self.cooldown - (now - last)))


class APIRateLimiter:
    """全局 API 滑动窗口限速器 — 按 IP + 路径前缀 限速。"""

    def __init__(self, max_requests: int = 30, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window = window_seconds
        self._requests: dict[str, list[float]] = {}  # key -> [timestamps]

    def is_limited(self, key: str) -> bool:
        now = time.time()
        records = self._requests.get(key, [])
        records = [t for t in records if now - t < self.window]
        self._requests[key] = records
        if len(records) >= self.max_requests:
            return True
        records.append(now)
        return False

    def cleanup(self) -> None:
        """清理过期记录，减少内存占用。"""
        now = time.time()
        expired_keys = [
            k for k, v in self._requests.items()
            if not v or (now - max(v)) > self.window
        ]
        for k in expired_keys:
            del self._requests[k]


# ── 文件上传安全常量 ──────────────────────────────────────
MAX_UPLOAD_SIZE = int(os.environ.get("AGENTFORGE_MAX_UPLOAD_MB", "10")) * 1024 * 1024


class APIChannel(BaseChannel):
    """
    REST API 通道。

    提供以下 HTTP 端点:
        POST /api/v1/agent/invoke  — 调用 Agent 执行任务
        POST /api/v1/mission/create — 创建任务
        GET  /api/v1/agents         — Agent 列表
        GET  /api/v1/stats          — 统计数据
        GET  /api/v1/health         — 健康检查

    用法:
        api = APIChannel({"enabled": True, "port": 8080, "auth_key_env": "AGENTFORGE_API_KEY"})
        api.set_message_handler(handler_fn)
        await api.start_server()
    """

    def __init__(self, config: dict):
        super().__init__(config)
        self.channel_type = "api"
        self.port: int = config.get("port", 8080)
        self.auth_key: str = os.environ.get(
            config.get("auth_key_env", "AGENTFORGE_API_KEY"), ""
        )
        self._message_handler: Callable | None = None
        self._agents_provider: Callable | None = None
        self._stats_provider: Callable | None = None
        self._builder_engine = None  # BuilderEngine 实例
        self._engine = None  # ForgeEngine 实例
        self._app = None
        self._runner = None
        self._upload_store: dict[str, dict] = {}  # file_id -> {path, parsed_file, expires_at}
        self._upload_dir: Path | None = None
        self._file_registry: FileParserRegistry | None = None
        self._approval_manager = None  # ApprovalManager 实例（延迟初始化）
        self._knowledge_base = None   # KnowledgeBase 实例（延迟初始化）
        self._knowledge_meta = None   # KnowledgeMetaStore 实例（延迟初始化）
        self._login_limiter = LoginRateLimiter()  # V8: 登录限速
        self._api_rate_limiter = APIRateLimiter()  # P1: API 限速
        self._sms_limiter = SMSCodeRateLimiter()  # V10: 短信验证码限速

    def set_message_handler(self, handler: Callable) -> None:
        """设置消息处理回调: async (UnifiedMessage) -> dict"""
        self._message_handler = handler

    def set_agents_provider(self, provider: Callable) -> None:
        """设置 Agent 列表提供者: () -> list[dict]"""
        self._agents_provider = provider

    def set_stats_provider(self, provider: Callable) -> None:
        """设置统计数据提供者: async () -> dict"""
        self._stats_provider = provider

    def set_builder_engine(self, engine) -> None:
        """设置 BuilderEngine 实例。"""
        self._builder_engine = engine

    def set_engine(self, engine) -> None:
        """设置 ForgeEngine 实例，用于访问 bundle/tracer/scheduler 等组件。"""
        self._engine = engine

    # ── V6.4: JWT 密钥和密码工具 ──────────────────────────────

    _jwt_secret: str = os.environ.get("JWT_SECRET", "")
    _jwt_algorithm: str = "HS256"
    _jwt_expiry_days: int = 7

    @staticmethod
    def _hash_password(password: str, salt: str) -> str:
        """用 PBKDF2-SHA256 哈希密码。"""
        return hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000
        ).hex()

    def _create_jwt(
        self, user_id: str, username: str, role: str,
        org_id: str = "", org_role: str = "",
    ) -> str:
        """创建 JWT Token（含组织信息）。"""
        now = datetime.now(timezone.utc)
        payload = {
            "sub": user_id,
            "username": username,
            "role": role,
            "org_id": org_id,
            "org_role": org_role,
            "iat": now,
            "exp": now + timedelta(days=self._jwt_expiry_days),
        }
        return jwt.encode(payload, self._jwt_secret, algorithm=self._jwt_algorithm)

    # ── V8: JWT 密钥持久化 ──────────────────────────────────

    def _load_or_generate_jwt_secret(self) -> str:
        """从 data/.jwt_secret 文件加载密钥，不存在则生成并保存。"""
        secret_path = Path("data/.jwt_secret")
        if secret_path.exists():
            stored = secret_path.read_text().strip()
            if stored:
                return stored
        new_secret = secrets.token_hex(32)
        secret_path.parent.mkdir(parents=True, exist_ok=True)
        secret_path.write_text(new_secret)
        logger.info("JWT 密钥已生成并保存到 data/.jwt_secret")
        return new_secret

    # ── V8: 输入验证 ────────────────────────────────────────

    @staticmethod
    def _validate_username(username: str) -> str | None:
        """返回错误信息，None=通过。规则: 3-32字符, 仅字母/数字/下划线"""
        if len(username) < 3 or len(username) > 32:
            return "用户名长度须为 3-32 个字符"
        if not re.match(r'^[a-zA-Z0-9_]+$', username):
            return "用户名仅允许字母、数字和下划线"
        return None

    @staticmethod
    def _validate_password(password: str) -> str | None:
        """规则: 至少 8 字符, 至少 1 字母 + 1 数字"""
        if len(password) < 8:
            return "密码长度至少 8 个字符"
        if not re.search(r'[a-zA-Z]', password):
            return "密码须包含至少一个字母"
        if not re.search(r'[0-9]', password):
            return "密码须包含至少一个数字"
        return None

    @staticmethod
    def _validate_display_name(name: str) -> str | None:
        """规则: 1-50 字符, 无特殊 HTML/script 字符"""
        if len(name) > 50:
            return "显示名称不超过 50 个字符"
        if re.search(r'[<>\"\'&]', name):
            return "显示名称不允许包含特殊字符"
        return None

    @staticmethod
    def _sanitize_filename(filename: str) -> str:
        """P1: 文件名净化 — 去路径分隔符、控制字符、截断到 200 字符。"""
        # 去掉路径分隔符 (防止目录遍历)
        name = filename.replace("/", "_").replace("\\", "_").replace("..", "_")
        # 去掉控制字符 (ASCII 0-31)
        name = re.sub(r'[\x00-\x1f]', '', name)
        # 截断到 200 字符
        if len(name) > 200:
            ext = Path(name).suffix[:20]  # 保留扩展名
            name = name[:200 - len(ext)] + ext
        return name or "unnamed"

    def _decode_jwt(self, token: str) -> dict | None:
        """解码 JWT Token。返回 payload 或 None。"""
        try:
            return jwt.decode(token, self._jwt_secret, algorithms=[self._jwt_algorithm])
        except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
            return None

    def verify_auth(self, auth_header: str | None, cookies: dict | None = None) -> bool | dict:
        """
        V6.4: 三重认证模式。

        1. JWT Cookie（httpOnly，最安全）
        2. Bearer JWT Token（API 调用）
        3. Bearer API Key（向后兼容）

        返回:
          - dict: JWT payload（含 sub, username, role）
          - True: API Key 认证通过（无用户信息）
          - False: 认证失败
        """
        # 1) 尝试 JWT Cookie
        if cookies:
            token = cookies.get("agentforge_token")
            if token:
                payload = self._decode_jwt(token)
                if payload:
                    return payload

        # 2) 尝试 Bearer Token（JWT 或 API Key）
        if auth_header:
            parts = auth_header.split()
            if len(parts) == 2 and parts[0] == "Bearer":
                token_val = parts[1]
                # 尝试作为 JWT 解码
                payload = self._decode_jwt(token_val)
                if payload:
                    return payload
                # 降级：作为 API Key 匹配
                if self.auth_key and hmac.compare_digest(token_val, self.auth_key):
                    return True

        # 3) 无认证配置时放行
        if not self.auth_key and not self._jwt_secret:
            return True

        return False

    def build_message(
        self,
        instruction: str,
        agent_id: str | None = None,
        user_id: str = "api_client",
        user_name: str = "API Client",
        metadata: dict | None = None,
        attachments: list | None = None,
        session_id: str = "",
        org_id: str = "",
    ) -> UnifiedMessage:
        """从 API 请求参数构建 UnifiedMessage。"""
        return UnifiedMessage(
            source="api",
            channel="api",
            user_id=user_id,
            user_name=user_name,
            content=instruction,
            agent_target=agent_id,
            timestamp=datetime.now().isoformat(),
            session_id=session_id or f"api_{uuid4().hex[:8]}",
            metadata=metadata or {},
            attachments=attachments or [],
            org_id=org_id,
        )

    async def receive(self, raw_message: dict) -> UnifiedMessage:
        """将 API 请求转为 UnifiedMessage。"""
        return self.build_message(
            instruction=raw_message.get("instruction", ""),
            agent_id=raw_message.get("agent_id"),
            user_id=raw_message.get("user_id", "api_client"),
            metadata=raw_message.get("metadata", {}),
        )

    async def send(
        self,
        user_id: str,
        content: str,
        metadata: dict | None = None,
        agent_name: str | None = None,
    ) -> bool:
        """API 通道通过 JSON 响应返回，此方法记录日志。"""
        logger.info(
            "API 响应: user=%s agent=%s content_len=%d",
            user_id, agent_name, len(content),
        )
        return True

    # ── HTTP 服务器 ────────────────────────────────────────

    async def start_server(self) -> None:
        """启动 aiohttp HTTP 服务器。"""
        try:
            from aiohttp import web
        except ImportError:
            logger.error("aiohttp 未安装，无法启动 API 服务器")
            return

        # 初始化文件上传
        self._upload_dir = Path("data/uploads")
        self._upload_dir.mkdir(parents=True, exist_ok=True)
        self._file_registry = create_default_registry()

        # V8: 初始化 JWT 密钥（环境变量 > 持久化文件 > 新生成）+ 创建默认管理员
        self._jwt_secret = os.environ.get("JWT_SECRET") or self._load_or_generate_jwt_secret()
        await self._ensure_admin_user()

        app = web.Application(client_max_size=100 * 1024 * 1024, middlewares=[  # 100MB
            self._make_timing_middleware(),             # P2 Task 3
            self._make_security_headers_middleware(),
            self._make_cors_middleware(),               # P2 Task 4
            self._make_rate_limit_middleware(),
            self._make_auth_middleware(),
        ])
        app.router.add_get("/api/v1/health", self._handle_health)

        # ── V6.4: Auth 路由（不需要认证）──────────────────
        app.router.add_post("/api/v1/auth/login", self._handle_auth_login)
        app.router.add_post("/api/v1/auth/logout", self._handle_auth_logout)
        app.router.add_get("/api/v1/auth/me", self._handle_auth_me)
        app.router.add_post("/api/v1/auth/change-password", self._handle_change_password)
        # V10: 注册 + 短信验证码路由
        app.router.add_post("/api/v1/auth/send-code", self._handle_send_code)
        app.router.add_post("/api/v1/auth/register", self._handle_register)
        app.router.add_post("/api/v1/auth/register-org", self._handle_register_org)
        # V13: 引导完成
        app.router.add_post("/api/v1/auth/onboarding-complete", self._handle_onboarding_complete)

        # ── V7: 用户管理路由 (admin-only) ────────────────────
        app.router.add_get("/api/v1/audit-logs", self._handle_audit_logs)
        app.router.add_get("/api/v1/users", self._handle_users_list)
        app.router.add_post("/api/v1/users", self._handle_user_create)
        app.router.add_patch("/api/v1/users/{user_id}", self._handle_user_update)
        app.router.add_delete("/api/v1/users/{user_id}", self._handle_user_delete)

        # ── V7: 通知路由 ──────────────────────────────────
        app.router.add_get("/api/v1/notifications", self._handle_notifications_list)
        app.router.add_patch("/api/v1/notifications/{notif_id}/read", self._handle_notification_read)
        app.router.add_post("/api/v1/notifications/read-all", self._handle_notifications_read_all)

        # ── V8: 数据导出路由 (admin-only) ─────────────────
        app.router.add_get("/api/v1/export/conversations", self._handle_export_conversations)
        app.router.add_get("/api/v1/export/audit-logs", self._handle_export_audit_logs)

        app.router.add_get("/api/v1/agents", self._handle_agents_list)
        app.router.add_get("/api/v1/stats", self._handle_stats)
        app.router.add_post("/api/v1/agent/invoke", self._handle_agent_invoke)
        app.router.add_post("/api/v1/mission/create", self._handle_mission_create)

        # ── Frontend 页面路由 ─────────────────────────────
        app.router.add_get("/api/v1/squads", self._handle_squads)
        app.router.add_get("/api/v1/profiles", self._handle_profiles)
        app.router.add_post("/api/v1/profiles/{profile_id}/switch", self._handle_profile_switch)
        app.router.add_get("/api/v1/config", self._handle_config)
        app.router.add_patch("/api/v1/config", self._handle_config_update)
        app.router.add_get("/api/v1/workflows", self._handle_workflows)
        app.router.add_get("/api/v1/workflows/{name}", self._handle_workflow_detail)
        app.router.add_post("/api/v1/workflows", self._handle_workflow_save)
        app.router.add_get("/api/v1/heartbeats", self._handle_heartbeats)
        app.router.add_post("/api/v1/heartbeats", self._handle_heartbeat_create)
        app.router.add_patch("/api/v1/heartbeats/{heartbeat_id}", self._handle_heartbeat_toggle)
        app.router.add_delete("/api/v1/heartbeats/{heartbeat_id}", self._handle_heartbeat_delete)
        app.router.add_post("/api/v1/heartbeats/{heartbeat_id}/run", self._handle_heartbeat_run)
        app.router.add_get("/api/v1/missions", self._handle_missions)
        app.router.add_get("/api/v1/missions/{mission_id}", self._handle_mission_detail)
        app.router.add_get("/api/v1/approvals", self._handle_approvals)
        app.router.add_post("/api/v1/approvals/{approval_id}", self._handle_approval_resolve)
        app.router.add_post("/api/v1/human-input/{mission_id}/{node_id}", self._handle_human_input_submit)
        app.router.add_post("/api/v1/human-input/{mission_id}/{node_id}/cancel", self._handle_human_input_cancel)
        app.router.add_get("/api/v1/knowledge", self._handle_knowledge)
        app.router.add_get("/api/v1/knowledge/stats", self._handle_knowledge_stats)
        app.router.add_post("/api/v1/knowledge/add", self._handle_knowledge_upload)
        app.router.add_post("/api/v1/knowledge/batch-upload", self._handle_knowledge_batch_upload)
        # ── 知识连接器 API（必须在 {file_id} 通配符路由之前注册）──
        app.router.add_get("/api/v1/knowledge/connector-types", self._handle_connector_types)
        app.router.add_get("/api/v1/knowledge/connectors", self._handle_connectors_list)
        app.router.add_post("/api/v1/knowledge/connectors", self._handle_connector_create)
        app.router.add_post("/api/v1/knowledge/connectors/test", self._handle_connector_test_adhoc)
        app.router.add_get("/api/v1/knowledge/connectors/{cid}", self._handle_connector_get)
        app.router.add_put("/api/v1/knowledge/connectors/{cid}", self._handle_connector_update)
        app.router.add_delete("/api/v1/knowledge/connectors/{cid}", self._handle_connector_delete)
        app.router.add_post("/api/v1/knowledge/connectors/{cid}/test", self._handle_connector_test)
        app.router.add_post("/api/v1/knowledge/connectors/{cid}/sync", self._handle_connector_sync)
        app.router.add_get("/api/v1/knowledge/connectors/{cid}/schema", self._handle_connector_schema)
        app.router.add_get("/api/v1/knowledge/connectors/{cid}/logs", self._handle_connector_logs)
        # ── 通配符路由放最后 ──
        app.router.add_delete("/api/v1/knowledge/{file_id}", self._handle_knowledge_delete)
        app.router.add_get("/api/v1/chat/sessions", self._handle_chat_sessions)
        app.router.add_post("/api/v1/chat/sessions", self._handle_chat_create_session)
        app.router.add_delete("/api/v1/chat/sessions/{session_id}", self._handle_chat_delete_session)
        app.router.add_get("/api/v1/chat/sessions/{session_id}/messages", self._handle_chat_messages)
        app.router.add_post("/api/v1/chat/sessions/{session_id}/title", self._handle_session_auto_title)
        app.router.add_patch("/api/v1/chat/sessions/{session_id}/title", self._handle_session_rename)
        app.router.add_get("/api/v1/chat/search", self._handle_chat_search)
        app.router.add_post("/api/v1/chat/send", self._handle_chat_send)
        app.router.add_post("/api/v1/chat/stream", self._handle_chat_stream)
        app.router.add_get("/api/v1/chat/quick-commands", self._handle_quick_commands)
        app.router.add_post("/api/v1/chat/messages/{message_id}/feedback", self._handle_message_feedback)
        app.router.add_delete("/api/v1/chat/messages/{message_id}/feedback", self._handle_message_feedback_delete)
        app.router.add_get("/api/v1/chat/sessions/{session_id}/feedbacks", self._handle_session_feedbacks)

        # ── V21: AI 效能分析路由 ──
        app.router.add_get("/api/v1/analytics/session/{session_id}", self._handle_analytics_session)
        app.router.add_get("/api/v1/analytics/daily", self._handle_analytics_daily)
        app.router.add_get("/api/v1/analytics/weekly", self._handle_analytics_weekly)
        app.router.add_get("/api/v1/analytics/quality", self._handle_analytics_quality)
        app.router.add_get("/api/v1/analytics/quality/trend", self._handle_analytics_quality_trend)
        app.router.add_get("/api/v1/analytics/insights", self._handle_analytics_insights)
        app.router.add_post("/api/v1/analytics/signal", self._handle_analytics_signal)

        # ── 场景体验路由 ──
        app.router.add_get("/api/v1/scenarios", self._handle_scenarios)

        # ── 文件上传路由 ──
        app.router.add_post("/api/v1/chat/upload", self._handle_chat_upload)
        app.router.add_get("/api/v1/chat/uploads/{file_id}", self._handle_chat_upload_serve)

        # ── Agent 生成文件下载 & 预览 ──
        self._output_dir = Path("data/outputs")
        self._output_dir.mkdir(parents=True, exist_ok=True)
        app.router.add_get("/api/v1/files/download/{filename:.+}", self._handle_file_download)
        app.router.add_get("/api/v1/files/preview/{filename:.+}", self._handle_file_preview)

        # ── V11: Admin 管理后台路由 ──────────────────────────
        app.router.add_get("/api/v1/admin/stats", self._handle_admin_stats)
        app.router.add_get("/api/v1/admin/leads", self._handle_admin_leads)
        app.router.add_patch("/api/v1/admin/leads/{lead_id}", self._handle_admin_lead_update)
        app.router.add_get("/api/v1/admin/leads/export", self._handle_admin_leads_export)

        # ── 超级管理员: 组织管理 ──
        app.router.add_get("/api/v1/admin/orgs", self._handle_admin_orgs_list)
        app.router.add_get("/api/v1/admin/orgs/{org_id}", self._handle_admin_org_detail)
        app.router.add_put("/api/v1/admin/orgs/{org_id}", self._handle_admin_org_update)
        app.router.add_patch("/api/v1/admin/orgs/{org_id}/status", self._handle_admin_org_status)
        app.router.add_get("/api/v1/admin/orgs/{org_id}/members", self._handle_admin_org_members)
        app.router.add_post("/api/v1/admin/orgs/{org_id}/members", self._handle_admin_org_member_add)
        app.router.add_put("/api/v1/admin/orgs/{org_id}/members/{user_id}", self._handle_admin_org_member_update)
        app.router.add_delete("/api/v1/admin/orgs/{org_id}/members/{user_id}", self._handle_admin_org_member_remove)

        # ── V12: Skill Pack 管理路由 (admin-only) ──────────────
        app.router.add_get("/api/v1/admin/skill-packs", self._handle_admin_skill_packs)
        app.router.add_post("/api/v1/admin/skill-packs", self._handle_admin_skill_pack_create)
        app.router.add_patch("/api/v1/admin/skill-packs/{pack_id}", self._handle_admin_skill_pack_update)
        app.router.add_delete("/api/v1/admin/skill-packs/{pack_id}", self._handle_admin_skill_pack_delete)
        app.router.add_get("/api/v1/admin/skill-packs/{pack_id}/assignments", self._handle_admin_skill_pack_assignments)
        app.router.add_post("/api/v1/admin/skill-assignments", self._handle_admin_skill_assign)
        app.router.add_delete("/api/v1/admin/skill-assignments/{assign_id}", self._handle_admin_skill_unassign)
        app.router.add_get("/api/v1/admin/skill-assignments", self._handle_admin_skill_assignments_query)
        app.router.add_get("/api/v1/admin/skill-stats", self._handle_admin_skill_stats)

        # ── V22: Skill 市场路由 ──────────────────────────────
        app.router.add_get("/api/v1/skills", self._handle_skill_list)
        app.router.add_get("/api/v1/skills/my", self._handle_my_skills)
        app.router.add_post("/api/v1/skills", self._handle_skill_create)
        app.router.add_put("/api/v1/skills/{skill_id}", self._handle_skill_update)
        app.router.add_post("/api/v1/skills/{skill_id}/submit", self._handle_skill_submit)
        app.router.add_post("/api/v1/skills/{skill_id}/review", self._handle_skill_review)
        app.router.add_post("/api/v1/skills/{skill_id}/suspend", self._handle_skill_suspend)
        app.router.add_post("/api/v1/skills/{skill_id}/assign", self._handle_skill_assign_position)
        app.router.add_get("/api/v1/skills/{skill_id}/audits", self._handle_skill_audit_list)
        app.router.add_post("/api/v1/skills/extract", self._handle_skill_extract)

        # ── V12: 行业管理路由 (admin-only) ──────────────────
        app.router.add_get("/api/v1/industries", self._handle_industries_public)
        app.router.add_get("/api/v1/admin/industries", self._handle_admin_industries)
        app.router.add_post("/api/v1/admin/industries", self._handle_admin_industry_create)
        app.router.add_patch("/api/v1/admin/industries/{ind_id}", self._handle_admin_industry_update)
        app.router.add_delete("/api/v1/admin/industries/{ind_id}", self._handle_admin_industry_delete)
        app.router.add_post("/api/v1/admin/industries/{ind_id}/children", self._handle_admin_sub_industry_create)
        app.router.add_patch("/api/v1/admin/sub-industries/{sub_id}", self._handle_admin_sub_industry_update)
        app.router.add_delete("/api/v1/admin/sub-industries/{sub_id}", self._handle_admin_sub_industry_delete)

        # ── V14: 组织管理路由 ──────────────────────────────
        app.router.add_get("/api/v1/orgs/current", self._handle_org_current)
        app.router.add_put("/api/v1/orgs/current", self._handle_org_update)
        app.router.add_get("/api/v1/orgs/current/members", self._handle_org_members_list)
        app.router.add_post("/api/v1/orgs/current/members", self._handle_org_member_add)
        app.router.add_put("/api/v1/orgs/current/members/{member_user_id}", self._handle_org_member_update)
        app.router.add_delete("/api/v1/orgs/current/members/{member_user_id}", self._handle_org_member_remove)
        app.router.add_get("/api/v1/org/has-profile", self._handle_org_has_profile)

        # ── Builder 路由 ──────────────────────────────────
        app.router.add_post("/api/v1/builder/sessions", self._handle_builder_create_session)
        app.router.add_get("/api/v1/builder/sessions", self._handle_builder_list_sessions)
        app.router.add_get("/api/v1/builder/sessions/{session_id}", self._handle_builder_get_session)
        app.router.add_post("/api/v1/builder/sessions/{session_id}/intake", self._handle_builder_intake)
        app.router.add_post("/api/v1/builder/sessions/{session_id}/intake/docs", self._handle_builder_intake_docs)
        app.router.add_get("/api/v1/builder/sessions/{session_id}/intake/status", self._handle_builder_intake_status)
        app.router.add_post("/api/v1/builder/sessions/{session_id}/generate", self._handle_builder_generate)
        app.router.add_get("/api/v1/builder/sessions/{session_id}/generate/status", self._handle_builder_generate_status)
        app.router.add_get("/api/v1/builder/sessions/{session_id}/preview", self._handle_builder_preview)
        app.router.add_put("/api/v1/builder/sessions/{session_id}/profile/agents/{agent_id}", self._handle_builder_update_agent)
        app.router.add_post("/api/v1/builder/sessions/{session_id}/profile/agents/{agent_id}/regenerate", self._handle_builder_regenerate_agent)
        app.router.add_post("/api/v1/builder/sessions/{session_id}/calibrate", self._handle_builder_calibrate)
        app.router.add_get("/api/v1/builder/sessions/{session_id}/calibrate/results", self._handle_builder_calibrate_results)
        app.router.add_get("/api/v1/builder/sessions/{session_id}/calibrate/suggestions", self._handle_builder_calibrate_suggestions)
        app.router.add_post("/api/v1/builder/sessions/{session_id}/finalize", self._handle_builder_finalize)
        app.router.add_post("/api/v1/builder/sessions/{session_id}/deploy", self._handle_builder_deploy)
        app.router.add_get("/api/v1/builder/sessions/{session_id}/export", self._handle_builder_export)

        # ── 行业模板路由 ─────────────────────────────────
        app.router.add_get("/api/v1/templates", self._handle_templates_list)
        app.router.add_get("/api/v1/templates/{template_id}", self._handle_template_detail)

        # ── Config Agent 路由 ─────────────────────────────
        app.router.add_post("/api/v1/config/analyze", self._handle_config_analyze)
        app.router.add_post("/api/v1/config/apply", self._handle_config_apply)

        # ── LLM Provider Registry 路由 ──────────────────
        app.router.add_get("/api/v1/llm/providers", self._handle_llm_providers)
        app.router.add_post("/api/v1/llm/test-key", self._handle_llm_test_key)

        # ── V4: Soul Evolution 路由 ──────────────────────
        app.router.add_get("/api/v1/soul/suggestions", self._handle_soul_suggestions)
        app.router.add_post("/api/v1/soul/suggestions/{suggestion_id}", self._handle_soul_suggestion_resolve)

        # ── V4: Skill Discovery 路由 ─────────────────────
        app.router.add_get("/api/v1/skills/suggestions", self._handle_skill_suggestions)
        app.router.add_post("/api/v1/skills/suggestions/{suggestion_id}", self._handle_skill_suggestion_resolve)

        # ── V23: Playbook 经验规则管理 ──
        app.router.add_get("/api/v1/playbook/rules", self._handle_playbook_list)
        app.router.add_delete("/api/v1/playbook/rules/{rule_id}", self._handle_playbook_delete)

        # ── V24: AI 记忆管理 ──
        app.router.add_get("/api/v1/memories", self._handle_memories_list)
        app.router.add_put("/api/v1/memories/{memory_id}", self._handle_memory_update)
        app.router.add_delete("/api/v1/memories/{memory_id}", self._handle_memory_delete)

        # ── V4: Learning 路由 ────────────────────────────
        app.router.add_get("/api/v1/learning/overview", self._handle_learning_overview)
        app.router.add_get("/api/v1/learning/agent/{agent_id}", self._handle_learning_agent)

        # ── V5: Marketplace 路由 ──────────────────────────
        app.router.add_get("/api/v1/marketplace/builtin", self._handle_marketplace_builtin)
        app.router.add_get("/api/v1/marketplace/installed", self._handle_marketplace_installed)
        app.router.add_get("/api/v1/marketplace/search", self._handle_marketplace_search)
        app.router.add_post("/api/v1/marketplace/audit", self._handle_marketplace_audit)
        app.router.add_post("/api/v1/marketplace/install", self._handle_marketplace_install)
        app.router.add_post("/api/v1/marketplace/{server_id}/toggle", self._handle_marketplace_toggle)
        app.router.add_delete("/api/v1/marketplace/{server_id}", self._handle_marketplace_uninstall)

        # ── V9: Leads 路由 ────────────────────────────────
        app.router.add_post("/api/v1/leads", self._handle_lead_submit)

        # ── V5: Collaboration 路由 ──────────────────────
        app.router.add_get("/api/v1/collaboration/matrix", self._handle_collaboration_matrix)
        app.router.add_get("/api/v1/collaboration/quality", self._handle_collaboration_quality)
        app.router.add_get("/api/v1/collaboration/bottlenecks", self._handle_collaboration_bottlenecks)
        app.router.add_get("/api/v1/collaboration/suggestions", self._handle_collaboration_suggestions)

        # ── V18: 智能工位路由 ─────────────────────────────
        app.router.add_get("/api/v1/workstation/home", self._handle_workstation_home)
        app.router.add_get("/api/v1/workstation/positions", self._handle_workstation_positions)
        app.router.add_post("/api/v1/workstation/assign", self._handle_workstation_assign)
        app.router.add_post("/api/v1/workstation/run-workflow", self._handle_workstation_run_workflow)

        # ── 岗位管理 CRUD ──
        app.router.add_get("/api/v1/positions", self._handle_position_list)
        app.router.add_get("/api/v1/positions/{position_id}", self._handle_position_detail)
        app.router.add_post("/api/v1/positions", self._handle_position_create)
        app.router.add_put("/api/v1/positions/{position_id}", self._handle_position_update)
        app.router.add_delete("/api/v1/positions/{position_id}", self._handle_position_delete)

        # V19: 工位驾驶舱 API
        app.router.add_get("/api/v1/workstation/focus", self._handle_workstation_focus)
        app.router.add_get("/api/v1/workstation/live-feed", self._handle_workstation_live_feed)
        app.router.add_post("/api/v1/workstation/events/{event_id}/dismiss", self._handle_workstation_event_dismiss)
        app.router.add_post("/api/v1/workstation/signals", self._handle_workstation_signal)
        app.router.add_get("/api/v1/workstation/insights", self._handle_workstation_insights)
        app.router.add_get("/api/v1/workstation/insights-v2", self._handle_workstation_insights_v2)
        app.router.add_get("/api/v1/workstation/risks", self._handle_workstation_risks)
        # 注意：/insights 和 /risks 保留用于旧前端兼容，新前端使用 /insights-v2
        app.router.add_get("/api/v1/workstation/patterns", self._handle_workstation_patterns)
        app.router.add_delete("/api/v1/workstation/patterns/{pattern_id}", self._handle_workstation_pattern_delete)
        app.router.add_get("/api/v1/workstation/recent-outcomes", self._handle_workstation_recent_outcomes)

        # ── V7.2: 每日工位上下文 ─────────────────────────────
        app.router.add_get("/api/v1/daily-context", self._handle_dc_get)
        app.router.add_post("/api/v1/daily-context/priorities", self._handle_dc_priority_add)
        app.router.add_patch("/api/v1/daily-context/priorities/{item_id}", self._handle_dc_priority_update)
        app.router.add_delete("/api/v1/daily-context/priorities/{item_id}", self._handle_dc_priority_delete)
        app.router.add_post("/api/v1/daily-context/schedule", self._handle_dc_schedule_add)
        app.router.add_delete("/api/v1/daily-context/schedule/{item_id}", self._handle_dc_schedule_delete)
        app.router.add_post("/api/v1/daily-context/followups", self._handle_dc_followup_add)
        app.router.add_patch("/api/v1/daily-context/followups/{item_id}", self._handle_dc_followup_update)
        app.router.add_delete("/api/v1/daily-context/followups/{item_id}", self._handle_dc_followup_delete)
        app.router.add_get("/api/v1/work-items", self._handle_wi_list)
        app.router.add_post("/api/v1/work-items", self._handle_wi_add)
        app.router.add_patch("/api/v1/work-items/{item_id}", self._handle_wi_update)
        app.router.add_delete("/api/v1/work-items/{item_id}", self._handle_wi_delete)
        app.router.add_get("/api/v1/missions/{mission_id}/dag-status", self._handle_dag_status)

        # ── V7: 可视化工作流引擎 ────────────────────────────
        app.router.add_get("/api/v1/workflow-engine/nodes", self._handle_wfe_node_catalog)
        app.router.add_get("/api/v1/workflow-engine/workflows", self._handle_wfe_list)
        app.router.add_post("/api/v1/workflow-engine/workflows", self._handle_wfe_create)
        app.router.add_get("/api/v1/workflow-engine/workflows/{wf_id}", self._handle_wfe_get)
        app.router.add_put("/api/v1/workflow-engine/workflows/{wf_id}", self._handle_wfe_update)
        app.router.add_delete("/api/v1/workflow-engine/workflows/{wf_id}", self._handle_wfe_delete)
        app.router.add_post("/api/v1/workflow-engine/workflows/{wf_id}/execute", self._handle_wfe_execute)
        app.router.add_get("/api/v1/workflow-engine/executions", self._handle_wfe_executions)
        app.router.add_get("/api/v1/workflow-engine/executions/{exec_id}", self._handle_wfe_execution_get)
        app.router.add_post("/api/v1/workflow-engine/test-node", self._handle_wfe_test_node)
        app.router.add_get("/api/v1/workflow-engine/workflows/{wf_id}/pinned", self._handle_wfe_pinned_list)
        app.router.add_post("/api/v1/workflow-engine/workflows/{wf_id}/nodes/{node_id}/pin", self._handle_wfe_pin)
        app.router.add_delete("/api/v1/workflow-engine/workflows/{wf_id}/nodes/{node_id}/pin", self._handle_wfe_unpin)
        # 审批恢复 API
        app.router.add_post("/api/v1/workflow-engine/executions/{exec_id}/approve", self._handle_wfe_approve)
        # Webhook catch-all 路由（支持 POST 和 GET）
        app.router.add_post("/api/v1/webhooks/{path:.*}", self._handle_webhook)
        app.router.add_get("/api/v1/webhooks/{path:.*}", self._handle_webhook)
        # 定时调度管理 API
        app.router.add_get("/api/v1/workflow-engine/schedules", self._handle_wfe_schedules)

        # 触发器 CRUD
        app.router.add_get("/api/v1/triggers", self._handle_trigger_list)
        app.router.add_post("/api/v1/triggers", self._handle_trigger_create)
        app.router.add_get("/api/v1/triggers/webhook-logs", self._handle_webhook_logs)
        app.router.add_get("/api/v1/triggers/{trigger_id}", self._handle_trigger_get)
        app.router.add_put("/api/v1/triggers/{trigger_id}", self._handle_trigger_update)
        app.router.add_delete("/api/v1/triggers/{trigger_id}", self._handle_trigger_delete)
        app.router.add_post("/api/v1/triggers/{trigger_id}/pause", self._handle_trigger_pause)
        app.router.add_post("/api/v1/triggers/{trigger_id}/resume", self._handle_trigger_resume)
        app.router.add_post("/api/v1/triggers/{trigger_id}/execute", self._handle_trigger_execute)
        # AI 工作流生成
        app.router.add_post("/api/v1/workflow-engine/generate", self._handle_wfe_generate)

        # ── V7: 自定义工具 CRUD ────────────────────────────
        app.router.add_get("/api/v1/custom-tools/templates", self._handle_custom_tool_templates)
        app.router.add_get("/api/v1/custom-tools", self._handle_custom_tools_list)
        app.router.add_post("/api/v1/custom-tools", self._handle_custom_tool_create)
        app.router.add_put("/api/v1/custom-tools/{tool_id}", self._handle_custom_tool_update)
        app.router.add_delete("/api/v1/custom-tools/{tool_id}", self._handle_custom_tool_delete)

        # ── 语音转写 ──
        app.router.add_post("/api/v1/voice/transcribe", self._handle_voice_transcribe)

        self._app = app
        self._runner = web.AppRunner(app)
        await self._runner.setup()

        # 定期清理过期上传文件
        asyncio.ensure_future(self._cleanup_uploads_loop())

        # 启动指标后台采集服务
        await self._start_metric_collector()

        # 启动前检查端口是否被占用（watchmedo 重启场景）
        import socket as _socket
        try:
            _s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
            _s.settimeout(1)
            if _s.connect_ex(("127.0.0.1", self.port)) == 0:
                logger.warning("API 端口 %d 被占用，等待释放...", self.port)
                await asyncio.sleep(3)
            _s.close()
        except Exception:
            pass

        site = web.TCPSite(self._runner, "0.0.0.0", self.port)
        await site.start()
        logger.info("API 服务器启动: http://0.0.0.0:%d", self.port)

    async def _start_metric_collector(self) -> None:
        """启动指标后台采集服务"""
        try:
            from core.data_source import init_default_registry
            from core.metric_collector import MetricCollector
            from core.workstation import WorkstationEngine

            store = getattr(self._engine, '_memory_store', None)
            db_path = str(self._engine._data_dir / "memories.db") if hasattr(self._engine, '_data_dir') else ""
            registry = init_default_registry(store, db_path=db_path)

            # 加载所有岗位模板
            ws = WorkstationEngine(self._engine.root_dir / "profiles")
            positions = []
            for industry_dir in (self._engine.root_dir / "profiles").iterdir():
                if industry_dir.is_dir() and (industry_dir / "positions").exists():
                    pos_map = ws.load_positions(industry_dir.name)
                    positions.extend(pos_map.values())

            self._metric_collector = MetricCollector(registry, positions)
            await self._metric_collector.start()

            # 配置 BusinessSignalExtractCallback 的指标名映射
            from core.hooks import BusinessSignalExtractCallback
            runner = getattr(self._engine, '_post_mission_runner', None)
            if runner:
                metric_names: dict[str, str] = {}
                for pos in positions:
                    for m in pos.dashboard_metrics:
                        metric_names[m.name] = m.key
                        metric_names[m.key] = m.key  # key 本身也做映射
                for cb in runner._callbacks:
                    if isinstance(cb, BusinessSignalExtractCallback):
                        cb.set_metric_names(metric_names)
                        break
        except Exception as e:
            logger.debug("MetricCollector 启动跳过: %s", e)
            self._metric_collector = None

    async def stop_server(self) -> None:
        """停止 HTTP 服务器。"""
        if getattr(self, '_metric_collector', None):
            await self._metric_collector.stop()
        if self._runner:
            await self._runner.cleanup()
            logger.info("API 服务器已停止")

    @staticmethod
    def _json_response(data: dict, status: int = 200):
        from aiohttp import web
        return web.json_response(data, status=status)

    # ── P1: 安全响应头 + API 限速中间件 ─────────────────────

    def _make_timing_middleware(self):
        """P2 Task 3: 请求耗时计量 — X-Response-Time 头 + 慢请求日志。"""
        import time as _time
        from aiohttp import web

        @web.middleware
        async def timing_middleware(request: web.Request, handler):
            start = _time.monotonic()
            response = await handler(request)
            elapsed_ms = (_time.monotonic() - start) * 1000
            response.headers["X-Response-Time"] = f"{elapsed_ms:.0f}ms"
            if elapsed_ms > 3000:
                logger.warning("Slow request: %s %s %.0fms",
                               request.method, request.path, elapsed_ms)
            return response

        return timing_middleware

    def _make_cors_middleware(self):
        """P2 Task 4: CORS 支持 — 环境变量配置允许的 Origin。"""
        from aiohttp import web

        raw = os.environ.get("AGENTFORGE_CORS_ORIGINS", "http://localhost:3001")
        allowed = [o.strip() for o in raw.split(",") if o.strip()]

        @web.middleware
        async def cors_middleware(request: web.Request, handler):
            origin = request.headers.get("Origin", "")

            # Preflight
            if request.method == "OPTIONS":
                resp = web.Response(status=204)
            else:
                resp = await handler(request)

            if origin and (origin in allowed or "*" in allowed):
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Credentials"] = "true"
                resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
                resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
                resp.headers["Access-Control-Max-Age"] = "3600"

            return resp

        return cors_middleware

    _SECURITY_HEADERS = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "X-XSS-Protection": "1; mode=block",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Content-Security-Policy": (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; connect-src 'self' ws: wss:; font-src 'self'"
        ),
    }

    def _make_security_headers_middleware(self):
        """P1 Task 1: 在所有响应中注入安全响应头。"""
        from aiohttp import web

        headers = self._SECURITY_HEADERS

        # 文件预览路径需要 iframe 嵌入，豁免 X-Frame-Options 和 CSP frame 限制
        _IFRAME_ALLOWED_PREFIXES = ("/api/v1/files/preview/",)

        @web.middleware
        async def security_headers_middleware(request: web.Request, handler):
            response = await handler(request)
            is_preview = any(request.path.startswith(p) for p in _IFRAME_ALLOWED_PREFIXES)
            for k, v in headers.items():
                if is_preview and k in ("X-Frame-Options", "Content-Security-Policy"):
                    continue
                response.headers[k] = v
            if is_preview:
                response.headers["Content-Security-Policy"] = (
                    "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data: blob:; font-src 'self'"
                )
            return response

        return security_headers_middleware

    def _make_rate_limit_middleware(self):
        """P1 Task 9: 全局 API 限速 — 仅限速 POST /chat 和 /mission 路径。"""
        from aiohttp import web

        _RATE_LIMITED_PREFIXES = ("/api/v1/chat", "/api/v1/mission")

        @web.middleware
        async def rate_limit_middleware(request: web.Request, handler):
            if request.method == "POST":
                path = request.path
                for prefix in _RATE_LIMITED_PREFIXES:
                    if path.startswith(prefix):
                        ip = request.remote or "unknown"
                        limiter_key = f"{ip}:{prefix}"
                        if self._api_rate_limiter.is_limited(limiter_key):
                            return self._json_response(
                                {"error": "Too Many Requests", "message": "请求过于频繁，请稍后重试"},
                                status=429,
                            )
                        break
            return await handler(request)

        return rate_limit_middleware

    def _make_auth_middleware(self):
        """
        V6.4: 认证中间件 — 支持 JWT Cookie + Bearer JWT + Bearer API Key。
        跳过认证的路径: /api/v1/health, /api/v1/auth/login, /api/v1/auth/logout
        """
        from aiohttp import web

        # 不需要认证的路径
        _SKIP_AUTH = {"/api/v1/health", "/api/v1/auth/login", "/api/v1/auth/logout", "/api/v1/leads", "/api/v1/auth/register", "/api/v1/auth/send-code", "/api/v1/auth/register-org"}

        @web.middleware
        async def auth_middleware(request: web.Request, handler):
            if request.path in _SKIP_AUTH:
                return await handler(request)

            auth_header = request.headers.get("Authorization")
            cookies = dict(request.cookies) if request.cookies else None
            result = self.verify_auth(auth_header, cookies)

            if result is False:
                return self._json_response(
                    {"error": "Unauthorized", "message": "请先登录"},
                    status=401,
                )

            # 将用户信息挂到 request 上，便于后续 handler 使用
            if isinstance(result, dict):
                # V14: JWT 中可能没有 org_id（旧 token），从 DB 补全
                if not result.get("org_id") and result.get("sub") and self._engine and self._engine._memory_store:
                    try:
                        org_info = await self._engine._memory_store.get_user_org(result["sub"])
                        if org_info:
                            result["org_id"] = org_info.get("org_id", "")
                            result["org_role"] = result.get("org_role") or org_info.get("role", "")
                    except Exception:
                        pass
                request["user"] = result
            else:
                request["user"] = {"sub": "api_client", "username": "api", "role": "admin"}

            return await handler(request)

        return auth_middleware

    async def _handle_health(self, request) -> Any:
        """GET /api/v1/health — P2 Task 2: 深度健康检查"""
        checks: dict[str, Any] = {"db": "ok", "agents": 0, "sessions": 0}
        overall = "ok"

        # DB ping
        try:
            store = self._engine._memory_store if self._engine else None
            if store:
                async with store._connect() as db:
                    await db.execute("SELECT 1")
            else:
                checks["db"] = "not_initialized"
                overall = "degraded"
        except Exception as e:
            checks["db"] = "error"
            overall = "degraded"
            logger.warning("Health check DB error: %s", e)

        # Agent count
        try:
            if self._agents_provider:
                checks["agents"] = len(self._agents_provider())
        except Exception:
            pass

        # Active WS sessions
        try:
            if self._engine and self._engine._gateway:
                checks["sessions"] = self._engine._gateway.active_sessions_count
        except Exception:
            pass

        return self._json_response({
            "status": overall,
            "service": "AgentForge",
            "timestamp": datetime.now().isoformat(),
            "checks": checks,
        })

    # ── V6.4: Auth 处理器 ──────────────────────────────────

    async def _ensure_admin_user(self) -> None:
        """首次启动时创建默认管理员账号。"""
        if not self._engine or not self._engine._memory_store:
            return
        store = self._engine._memory_store
        admin_username = os.environ.get("ADMIN_USERNAME", "admin")
        admin_password = os.environ.get("ADMIN_PASSWORD", "admin123")

        existing = await store.get_user_by_username(admin_username)
        if existing:
            return

        salt = secrets.token_hex(16)
        pw_hash = self._hash_password(admin_password, salt)
        user_id = f"u_{uuid4().hex[:8]}"
        created = await store.create_user(
            user_id=user_id,
            username=admin_username,
            password_hash=pw_hash,
            salt=salt,
            display_name="Admin",
            role="admin",
        )
        if created:
            # V8: 默认密码须首次登录修改
            import aiosqlite
            async with aiosqlite.connect(store.db_path) as db:
                await db.execute(
                    "UPDATE users SET must_change_password = 1 WHERE id = ?",
                    (user_id,),
                )
                await db.commit()
            logger.info("默认管理员账号已创建: %s (须首次登录改密)", admin_username)

    async def _handle_auth_login(self, request) -> Any:
        """POST /api/v1/auth/login — 用户登录，返回 JWT。"""
        from aiohttp import web

        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"},
                status=400,
            )

        username = (body.get("username") or "").strip()
        password = body.get("password") or ""

        if not username or not password:
            return self._json_response(
                {"error": "Bad Request", "message": "用户名和密码不能为空"},
                status=400,
            )

        if not self._engine or not self._engine._memory_store:
            return self._json_response(
                {"error": "Service Unavailable", "message": "服务未就绪"},
                status=503,
            )

        # V8: 登录限速检查
        limiter_key = request.remote or "unknown"
        if self._login_limiter.is_blocked(limiter_key):
            return self._json_response(
                {"error": "Too Many Requests", "message": "登录尝试过多，请 5 分钟后重试"},
                status=429,
            )

        store = self._engine._memory_store
        user = await store.get_user_by_username(username)
        if not user:
            self._login_limiter.record(limiter_key)
            # P1 Task 5: 审计登录失败
            asyncio.ensure_future(store.insert_audit_log(
                action="login_failed", user_id="", username=username,
                target=username, details="user_not_found",
                ip_address=request.remote or "",
            ))
            return self._json_response(
                {"error": "Unauthorized", "message": "用户名或密码错误"},
                status=401,
            )

        # 验证密码
        pw_hash = self._hash_password(password, user["salt"])
        if not hmac.compare_digest(pw_hash, user["password_hash"]):
            self._login_limiter.record(limiter_key)
            # P1 Task 5: 审计登录失败
            asyncio.ensure_future(store.insert_audit_log(
                action="login_failed", user_id=user.get("id", ""), username=username,
                target=username, details="wrong_password",
                ip_address=request.remote or "",
            ))
            return self._json_response(
                {"error": "Unauthorized", "message": "用户名或密码错误"},
                status=401,
            )

        # V14: 查找用户所属组织
        org_info = await store.get_user_org(user["id"])
        org_id = org_info.get("org_id", "") if org_info else user.get("org_id", "")
        org_role = org_info.get("role", "") if org_info else ""

        # 生成 JWT（含组织信息）
        token = self._create_jwt(
            user["id"], user["username"], user["role"],
            org_id=org_id, org_role=org_role,
        )

        # 更新最后登录时间
        await store.update_last_login(user["id"])

        # 审计: 登录 (login 跳过 auth 中间件，手动传 user 信息)
        asyncio.ensure_future(
            store.insert_audit_log(
                action="login", user_id=user["id"], username=username,
                target=username, ip_address=request.remote or "",
            )
        )

        # 计算试用剩余天数
        plan = user.get("plan") or "free"
        trial_expires = user.get("trial_expires_at") or ""
        trial_remaining = None
        if trial_expires and plan == "trial":
            try:
                exp = datetime.fromisoformat(trial_expires)
                now = datetime.utcnow()
                remaining = (exp - now).total_seconds() / 86400
                trial_remaining = max(0, round(remaining, 1))
            except Exception:
                trial_remaining = 0

        # V14: 检查组织是否已配置 AI 团队
        has_profile = False
        if org_id:
            has_profile = await store.has_org_profile(org_id)

        org_name = ""
        if org_id:
            org_data = await store.get_organization(org_id)
            org_name = org_data.get("name", "") if org_data else ""

        resp = self._json_response({
            "user": {
                "id": user["id"],
                "username": user["username"],
                "display_name": user.get("display_name", ""),
                "role": user["role"],
                "must_change_password": bool(user.get("must_change_password")),
                "plan": plan,
                "trial_expires_at": trial_expires,
                "trial_remaining_days": trial_remaining,
                "onboarded": bool(user.get("onboarded")),
                "org_id": org_id,
                "org_role": org_role,
                "org_name": org_name,
                "has_profile": has_profile,
            },
            "token": token,
        })
        # P1 Task 3: Cookie 安全增强 — HTTPS 下启用 Secure + SameSite=Strict
        is_https = request.scheme == "https" or request.headers.get("X-Forwarded-Proto") == "https"
        resp.set_cookie(
            "agentforge_token", token,
            max_age=self._jwt_expiry_days * 86400,
            httponly=True,
            secure=is_https,
            samesite="Strict" if is_https else "Lax",
            path="/",
        )
        return resp

    async def _handle_auth_logout(self, request) -> Any:
        """POST /api/v1/auth/logout — 清除登录 Cookie。"""
        self._audit(request, "logout")
        resp = self._json_response({"ok": True})
        resp.del_cookie("agentforge_token", path="/")
        return resp

    async def _handle_send_code(self, request) -> Any:
        """POST /api/v1/auth/send-code — 发送短信验证码（模拟）。"""
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"}, status=400
            )

        phone = (body.get("phone") or "").strip()
        purpose = body.get("purpose", "register")

        if not phone or not re.match(r'^\d{11}$', phone):
            return self._json_response(
                {"error": "Bad Request", "message": "请输入有效的 11 位手机号"}, status=400
            )

        if purpose not in ("register", "login", "reset"):
            return self._json_response(
                {"error": "Bad Request", "message": "无效的验证码用途"}, status=400
            )

        # 限速：同一手机号 60s 只能发一次
        if self._sms_limiter.is_blocked(phone):
            remaining = self._sms_limiter.remaining_seconds(phone)
            return self._json_response(
                {"error": "Too Many Requests", "message": f"请 {remaining} 秒后重试"},
                status=429,
            )

        if not self._engine or not self._engine._memory_store:
            return self._json_response(
                {"error": "Service Unavailable", "message": "服务未就绪"}, status=503
            )

        store = self._engine._memory_store

        # 如果是注册，检查手机号是否已被注册
        if purpose == "register":
            existing = await store.get_user_by_phone(phone)
            if existing:
                return self._json_response(
                    {"error": "Conflict", "message": "该手机号已注册"}, status=409
                )

        # 生成 6 位验证码
        import random
        code = f"{random.randint(0, 999999):06d}"

        await store.save_sms_code(phone, code, purpose, ttl_minutes=5)
        self._sms_limiter.record(phone)

        # 模拟发送：在控制台打印验证码
        logger.info("SMS verification code for %s: %s (purpose: %s)", phone, code, purpose)

        return self._json_response({
            "success": True,
            "expires_in": 300,
            "message": "验证码已发送",
        })

    async def _handle_register(self, request) -> Any:
        """POST /api/v1/auth/register — 用户注册（手机号+验证码）。"""
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"}, status=400
            )

        username = (body.get("username") or "").strip()
        phone = (body.get("phone") or "").strip()
        code = (body.get("code") or "").strip()
        password = body.get("password") or ""

        # 验证 username
        err = self._validate_username(username)
        if err:
            return self._json_response({"error": "Bad Request", "message": err}, status=400)

        # 验证 password
        err = self._validate_password(password)
        if err:
            return self._json_response({"error": "Bad Request", "message": err}, status=400)

        # 验证手机号
        if not phone or not re.match(r'^\d{11}$', phone):
            return self._json_response(
                {"error": "Bad Request", "message": "请输入有效的 11 位手机号"}, status=400
            )

        # 验证码不能为空
        if not code or len(code) != 6:
            return self._json_response(
                {"error": "Bad Request", "message": "请输入 6 位验证码"}, status=400
            )

        if not self._engine or not self._engine._memory_store:
            return self._json_response(
                {"error": "Service Unavailable", "message": "服务未就绪"}, status=503
            )

        store = self._engine._memory_store

        # 验证短信码
        valid = await store.verify_sms_code(phone, code, "register")
        if not valid:
            return self._json_response(
                {"error": "Bad Request", "message": "验证码无效或已过期"}, status=400
            )

        # 检查唯一性
        if await store.get_user_by_username(username):
            return self._json_response(
                {"error": "Conflict", "message": "用户名已被占用"}, status=409
            )
        if await store.get_user_by_phone(phone):
            return self._json_response(
                {"error": "Conflict", "message": "该手机号已注册"}, status=409
            )

        # 创建用户
        salt = secrets.token_hex(16)
        password_hash = self._hash_password(password, salt)
        user_id = uuid4().hex

        success = await store.create_user_with_trial(
            user_id=user_id,
            username=username,
            phone=phone,
            password_hash=password_hash,
            salt=salt,
            trial_days=3,
        )
        if not success:
            return self._json_response(
                {"error": "Conflict", "message": "注册失败，用户名或手机号已存在"}, status=409
            )

        # V14: 注册时自动创建组织
        org_id = uuid4().hex
        org_name = f"{username} 的团队"
        await store.create_organization(
            org_id=org_id,
            name=org_name,
            created_by=user_id,
        )
        await store.add_org_member(org_id, user_id, role="owner")
        # 更新用户的 org_id
        await store.update_user(user_id, org_id=org_id)

        # 自动登录: 生成 JWT（含组织信息）
        token = self._create_jwt(user_id, username, "user", org_id=org_id, org_role="owner")
        await store.update_last_login(user_id)

        # 审计日志
        asyncio.ensure_future(
            store.insert_audit_log(
                action="register", user_id=user_id, username=username,
                target=username, details=f"phone={phone}",
                ip_address=request.remote or "",
            )
        )

        # 计算 trial 信息
        from datetime import timedelta
        trial_expires = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()

        resp = self._json_response({
            "user": {
                "id": user_id,
                "username": username,
                "role": "user",
                "plan": "trial",
                "trial_expires_at": trial_expires,
                "trial_remaining_days": 3.0,
                "onboarded": True,
                "org_id": org_id,
                "org_role": "owner",
                "org_name": org_name,
                "has_profile": False,
            },
            "token": token,
        })

        # 设置 httpOnly Cookie
        is_https = request.scheme == "https" or request.headers.get("X-Forwarded-Proto") == "https"
        resp.set_cookie(
            "agentforge_token", token,
            max_age=self._jwt_expiry_days * 86400,
            httponly=True,
            secure=is_https,
            samesite="Strict" if is_https else "Lax",
            path="/",
        )
        return resp

    async def _handle_register_org(self, request) -> Any:
        """POST /api/v1/auth/register-org — 企业注册（组织信息+账号，无需短信验证码）。"""
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"}, status=400
            )

        org_name = (body.get("org_name") or "").strip()
        contact_name = (body.get("contact_name") or "").strip()
        contact_phone = (body.get("contact_phone") or "").strip()
        contact_email = (body.get("contact_email") or "").strip()
        industry = (body.get("industry") or "").strip()
        sub_industry = (body.get("sub_industry") or "").strip()
        username = (body.get("username") or "").strip()
        password = body.get("password") or ""

        # 验证必填字段
        if not org_name:
            return self._json_response({"error": "Bad Request", "message": "请输入组织名称"}, status=400)
        if not contact_name:
            return self._json_response({"error": "Bad Request", "message": "请输入负责人姓名"}, status=400)
        if not contact_phone or not re.match(r'^\d{11}$', contact_phone):
            return self._json_response({"error": "Bad Request", "message": "请输入有效的 11 位手机号"}, status=400)

        # 验证 username
        err = self._validate_username(username)
        if err:
            return self._json_response({"error": "Bad Request", "message": err}, status=400)

        # 验证 password
        err = self._validate_password(password)
        if err:
            return self._json_response({"error": "Bad Request", "message": err}, status=400)

        if not self._engine or not self._engine._memory_store:
            return self._json_response(
                {"error": "Service Unavailable", "message": "服务未就绪"}, status=503
            )

        store = self._engine._memory_store

        # 检查唯一性
        if await store.get_user_by_username(username):
            return self._json_response(
                {"error": "Conflict", "message": "用户名已被占用"}, status=409
            )

        # 创建组织
        org_id = uuid4().hex
        await store.create_organization(
            org_id=org_id,
            name=org_name,
            created_by="",
            plan="trial",
            industry=industry,
            sub_industry=sub_industry,
            contact_name=contact_name,
            contact_phone=contact_phone,
            contact_email=contact_email,
        )

        # 创建用户
        salt = secrets.token_hex(16)
        password_hash = self._hash_password(password, salt)
        user_id = uuid4().hex

        success = await store.create_user_with_trial(
            user_id=user_id,
            username=username,
            phone=contact_phone,
            password_hash=password_hash,
            salt=salt,
            trial_days=3,
        )
        if not success:
            return self._json_response(
                {"error": "Conflict", "message": "注册失败，用户名或手机号已存在"}, status=409
            )

        # 设置 org_id + 加入组织
        await store.update_user(user_id, org_id=org_id)
        await store.add_org_member(org_id, user_id, role="owner")

        # 更新组织的 created_by
        await store.update_organization(org_id, created_by=user_id)

        # 创建 lead 记录（用于销售追踪）
        lead_id = uuid4().hex[:12]
        try:
            async with aiosqlite.connect(store.db_path) as db:
                await db.execute(
                    "INSERT INTO leads (id, name, phone, email, company, industry, sub_industry, source, status) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (lead_id, contact_name, contact_phone, contact_email,
                     org_name, industry, sub_industry, "trial_register", "converted"),
                )
                await db.commit()
        except Exception:
            pass  # lead 记录非关键

        # 签发 JWT
        token = self._create_jwt(user_id, username, "user", org_id=org_id, org_role="owner")
        await store.update_last_login(user_id)

        # 审计日志
        asyncio.ensure_future(
            store.insert_audit_log(
                action="register_org", user_id=user_id, username=username,
                target=org_name, details=f"org_id={org_id} phone={contact_phone}",
                ip_address=request.remote or "",
            )
        )

        # 计算 trial 信息
        from datetime import timedelta
        trial_expires = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()

        resp = self._json_response({
            "user": {
                "id": user_id,
                "username": username,
                "role": "user",
                "plan": "trial",
                "trial_expires_at": trial_expires,
                "trial_remaining_days": 3.0,
                "onboarded": True,
                "org_id": org_id,
                "org_role": "owner",
                "org_name": org_name,
                "has_profile": False,
            },
            "token": token,
        })

        # 设置 httpOnly Cookie
        is_https = request.scheme == "https" or request.headers.get("X-Forwarded-Proto") == "https"
        resp.set_cookie(
            "agentforge_token", token,
            max_age=self._jwt_expiry_days * 86400,
            httponly=True,
            secure=is_https,
            samesite="Strict" if is_https else "Lax",
            path="/",
        )
        return resp

    async def _handle_auth_me(self, request) -> Any:
        """GET /api/v1/auth/me — 返回当前登录用户信息（含试用状态 + 组织信息）。"""
        user = request.get("user", {})
        if not user or user.get("sub") == "api_client":
            return self._json_response(
                {"error": "Unauthorized", "message": "未登录"},
                status=401,
            )
        result = {
            "id": user.get("sub"),
            "username": user.get("username"),
            "role": user.get("role"),
            "org_id": user.get("org_id", ""),
            "org_role": user.get("org_role", ""),
        }
        if self._engine and self._engine._memory_store:
            store = self._engine._memory_store
            db_user = await store.get_user_by_id(user.get("sub", ""))
            if db_user:
                result["must_change_password"] = bool(db_user.get("must_change_password"))
                result["plan"] = db_user.get("plan") or "free"
                result["onboarded"] = bool(db_user.get("onboarded"))
                trial_expires = db_user.get("trial_expires_at") or ""
                result["trial_expires_at"] = trial_expires
                # 计算试用剩余天数
                if trial_expires and result["plan"] == "trial":
                    try:
                        from datetime import datetime, timezone
                        exp = datetime.fromisoformat(trial_expires)
                        now = datetime.utcnow()
                        remaining = (exp - now).total_seconds() / 86400
                        result["trial_remaining_days"] = max(0, round(remaining, 1))
                    except Exception:
                        result["trial_remaining_days"] = 0

            # V14: 组织信息
            org_id = user.get("org_id", "") or db_user.get("org_id", "") if db_user else ""
            if org_id:
                org_data = await store.get_organization(org_id)
                result["org_name"] = org_data.get("name", "") if org_data else ""
                result["has_profile"] = await store.has_org_profile(org_id)
                result["org_id"] = org_id
                # 如果 JWT 中没有 org_role，从 DB 查
                if not result.get("org_role"):
                    org_info = await store.get_user_org(user.get("sub", ""))
                    result["org_role"] = org_info.get("role", "") if org_info else ""

        return self._json_response(result)

    async def _handle_onboarding_complete(self, request) -> Any:
        """POST /api/v1/auth/onboarding-complete — 标记当前用户引导完成。"""
        user = request.get("user", {})
        if not user or user.get("sub") == "api_client":
            return self._json_response(
                {"error": "Unauthorized", "message": "未登录"}, status=401
            )
        user_id = user.get("sub", "")
        store = self._engine._memory_store
        await store.update_user(user_id, onboarded=1)
        return self._json_response({"ok": True, "onboarded": True})

    async def _handle_change_password(self, request) -> Any:
        """POST /api/v1/auth/change-password — 修改密码。"""
        user = request.get("user", {})
        if not user or user.get("sub") == "api_client":
            return self._json_response(
                {"error": "Unauthorized", "message": "未登录"}, status=401
            )

        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"}, status=400
            )

        current_password = body.get("current_password", "")
        new_password = body.get("new_password", "")

        if not current_password or not new_password:
            return self._json_response(
                {"error": "Bad Request", "message": "当前密码和新密码不能为空"}, status=400
            )

        # 验证新密码规则
        if err := self._validate_password(new_password):
            return self._json_response({"error": "Bad Request", "message": err}, status=400)

        store = self._engine._memory_store
        db_user = await store.get_user_by_username(user.get("username", ""))
        if not db_user:
            return self._json_response(
                {"error": "Not Found", "message": "用户不存在"}, status=404
            )

        # 验证当前密码
        pw_hash = self._hash_password(current_password, db_user["salt"])
        if not hmac.compare_digest(pw_hash, db_user["password_hash"]):
            return self._json_response(
                {"error": "Unauthorized", "message": "当前密码错误"}, status=401
            )

        # 更新密码
        new_salt = secrets.token_hex(16)
        new_hash = self._hash_password(new_password, new_salt)
        await store.change_user_password(db_user["id"], new_hash, new_salt)

        self._audit(request, "password_change", target=db_user["username"])
        return self._json_response({"ok": True, "message": "密码修改成功"})

    # ── V7: 辅助方法 ──────────────────────────────────────

    def _audit(self, request, action: str, target: str = "", details: str = "") -> None:
        """非阻塞写入审计日志。"""
        user = request.get("user", {})
        ip = request.remote or ""
        if self._engine and self._engine._memory_store:
            import asyncio
            asyncio.ensure_future(
                self._engine._memory_store.insert_audit_log(
                    action=action,
                    user_id=user.get("sub", ""),
                    username=user.get("username", ""),
                    target=target,
                    details=details,
                    ip_address=ip,
                )
            )

    def _notify(self, type: str, title: str, message: str = "", user_id: str = "", related_id: str = "", org_id: str = "") -> None:
        """创建通知 + WebSocket 广播。"""
        if not self._engine or not self._engine._memory_store:
            return
        import asyncio
        async def _do():
            store = self._engine._memory_store
            await store.create_notification(
                user_id=user_id, org_id=org_id, type=type, title=title,
                message=message, related_id=related_id,
            )
            count = await store.count_unread_notifications(user_id, org_id=org_id)
            # 广播通知事件
            if self._engine._gateway:
                await self._engine._gateway.broadcast({
                    "type": "notification",
                    "data": {"title": title, "message": message, "type": type, "unread_count": count},
                })
        asyncio.ensure_future(_do())

    # ── V7: 用户管理 ──────────────────────────────────────

    def _require_admin(self, request) -> dict | None:
        """检查当前用户是否为 superadmin。非 superadmin 返回 403 response。"""
        user = request.get("user", {})
        if user.get("role") not in ("admin", "superadmin"):
            return self._json_response(
                {"error": "Forbidden", "message": "仅管理员可执行此操作"},
                status=403,
            )
        return None

    # ── V14: 组织级权限辅助方法 ──────────────────────────────

    @staticmethod
    def _get_user_id(request) -> str:
        return request.get("user", {}).get("sub", "")

    @staticmethod
    def _get_org_id(request) -> str:
        return request.get("user", {}).get("org_id", "")

    @staticmethod
    def _get_org_role(request) -> str:
        return request.get("user", {}).get("org_role", "")

    @staticmethod
    def _is_superadmin(request) -> bool:
        return request.get("user", {}).get("role") in ("admin", "superadmin")

    def _require_org_admin(self, request) -> dict | None:
        """要求 owner 或 admin 角色。返回 403 response 或 None。"""
        if self._is_superadmin(request):
            return None
        org_role = self._get_org_role(request)
        if org_role in ("owner", "admin"):
            return None
        return self._json_response(
            {"error": "Forbidden", "message": "需要组织管理员权限"},
            status=403,
        )

    def _require_org_owner(self, request) -> dict | None:
        """要求 owner 角色。返回 403 response 或 None。"""
        if self._is_superadmin(request):
            return None
        if self._get_org_role(request) == "owner":
            return None
        return self._json_response(
            {"error": "Forbidden", "message": "需要组织所有者权限"},
            status=403,
        )

    async def _handle_users_list(self, request) -> Any:
        """GET /api/v1/users — 列出所有用户 (admin-only)。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        store = self._engine._memory_store
        users = await store.list_users()
        return self._json_response(users)

    async def _handle_user_create(self, request) -> Any:
        """POST /api/v1/users — 创建新用户 (admin-only)。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"}, status=400
            )
        username = (body.get("username") or "").strip()
        password = body.get("password") or ""
        display_name = (body.get("display_name") or "").strip() or username
        role = body.get("role", "member")
        if not username or not password:
            return self._json_response(
                {"error": "Bad Request", "message": "用户名和密码不能为空"}, status=400
            )
        # V8: 输入验证
        if err := self._validate_username(username):
            return self._json_response({"error": "Bad Request", "message": err}, status=400)
        if err := self._validate_password(password):
            return self._json_response({"error": "Bad Request", "message": err}, status=400)
        if display_name and (err := self._validate_display_name(display_name)):
            return self._json_response({"error": "Bad Request", "message": err}, status=400)
        if role not in ("admin", "member"):
            return self._json_response(
                {"error": "Bad Request", "message": "角色必须为 admin 或 member"}, status=400
            )
        salt = secrets.token_hex(16)
        pw_hash = self._hash_password(password, salt)
        user_id = f"u_{uuid4().hex[:8]}"
        store = self._engine._memory_store
        ok = await store.create_user(
            user_id=user_id, username=username,
            password_hash=pw_hash, salt=salt,
            display_name=display_name, role=role,
        )
        if not ok:
            return self._json_response(
                {"error": "Conflict", "message": "用户名已存在"}, status=409
            )
        self._audit(request, "user_create", target=username, details=f"role={role}")
        user = await store.get_user_by_id(user_id)
        return self._json_response(user, status=201)

    async def _handle_user_update(self, request) -> Any:
        """PATCH /api/v1/users/{user_id} — 更新用户信息 (admin-only)。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        user_id = request.match_info["user_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"}, status=400
            )
        store = self._engine._memory_store
        kwargs: dict = {}
        if "display_name" in body:
            dn = (body["display_name"] or "").strip()
            if dn and (err := self._validate_display_name(dn)):
                return self._json_response({"error": "Bad Request", "message": err}, status=400)
            kwargs["display_name"] = dn
        if "role" in body:
            if body["role"] not in ("admin", "member"):
                return self._json_response(
                    {"error": "Bad Request", "message": "角色必须为 admin 或 member"}, status=400
                )
            kwargs["role"] = body["role"]
        if "password" in body and body["password"]:
            if err := self._validate_password(body["password"]):
                return self._json_response({"error": "Bad Request", "message": err}, status=400)
            salt = secrets.token_hex(16)
            kwargs["password_hash"] = self._hash_password(body["password"], salt)
            kwargs["salt"] = salt
        if "industry" in body:
            kwargs["industry"] = (body["industry"] or "").strip()
        if "sub_industry" in body:
            kwargs["sub_industry"] = (body["sub_industry"] or "").strip()
        if not kwargs:
            return self._json_response(
                {"error": "Bad Request", "message": "没有需要更新的字段"}, status=400
            )
        ok = await store.update_user(user_id, **kwargs)
        if not ok:
            return self._json_response(
                {"error": "Not Found", "message": "用户不存在"}, status=404
            )
        self._audit(request, "user_update", target=user_id, details=str(list(kwargs.keys())))
        user = await store.get_user_by_id(user_id)
        return self._json_response(user)

    async def _handle_user_delete(self, request) -> Any:
        """DELETE /api/v1/users/{user_id} — 删除用户 (admin-only)。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        user_id = request.match_info["user_id"]
        # 不允许删除自己
        current = request.get("user", {})
        if current.get("sub") == user_id:
            return self._json_response(
                {"error": "Bad Request", "message": "不能删除自己的账号"}, status=400
            )
        store = self._engine._memory_store
        ok, msg = await store.delete_user(user_id)
        if not ok:
            return self._json_response({"error": "Bad Request", "message": msg}, status=400)
        self._audit(request, "user_delete", target=user_id)
        return self._json_response({"ok": True, "message": msg})

    async def _handle_audit_logs(self, request) -> Any:
        """GET /api/v1/audit-logs — 查询审计日志 (admin-only)。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        page = int(request.query.get("page", "1"))
        limit = int(request.query.get("limit", "50"))
        action = request.query.get("action") or None
        user_id = request.query.get("user_id") or None
        store = self._engine._memory_store
        result = await store.list_audit_logs(page=page, limit=limit, action=action, user_id=user_id)
        return self._json_response(result)

    # ── V8: 数据导出 ──────────────────────────────────────

    async def _handle_export_conversations(self, request) -> Any:
        """GET /api/v1/export/conversations — 导出会话数据 (admin-only)。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        session_id = request.query.get("session_id") or None
        store = self._engine._memory_store
        data = await store.export_conversations(session_id=session_id)
        self._audit(request, "export", target="conversations", details=f"count={len(data)}")
        return self._json_response({"items": data, "count": len(data)})

    async def _handle_export_audit_logs(self, request) -> Any:
        """GET /api/v1/export/audit-logs — 导出审计日志 (admin-only)。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        store = self._engine._memory_store
        data = await store.export_audit_logs()
        self._audit(request, "export", target="audit-logs", details=f"count={len(data)}")
        return self._json_response({"items": data, "count": len(data)})

    # ── V11: Admin 管理后台 ──────────────────────────────────

    async def _handle_admin_stats(self, request) -> Any:
        """GET /api/v1/admin/stats — 管理后台概览统计。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        store = self._engine._memory_store
        users_by_role = await store.count_users_by_role()
        leads_by_status = await store.count_leads_by_status()
        active_trials = await store.count_active_trials()
        leads_today = await store.count_leads_period('today')
        leads_week = await store.count_leads_period('week')

        return self._json_response({
            "total_users": sum(users_by_role.values()),
            "total_leads": sum(leads_by_status.values()),
            "active_trials": active_trials,
            "users_by_role": users_by_role,
            "leads_by_status": leads_by_status,
            "leads_today": leads_today,
            "leads_this_week": leads_week,
        })

    async def _handle_admin_leads(self, request) -> Any:
        """GET /api/v1/admin/leads — 分页查询线索列表。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        store = self._engine._memory_store
        page = int(request.query.get('page', '1'))
        limit = min(int(request.query.get('limit', '20')), 100)
        status = request.query.get('status', '')
        industry = request.query.get('industry', '')
        search = request.query.get('search', '')
        date_from = request.query.get('date_from', '')
        date_to = request.query.get('date_to', '')

        items, total = await store.query_leads(
            page=page, limit=limit, status=status,
            industry=industry, search=search,
            date_from=date_from, date_to=date_to,
        )

        return self._json_response({
            "items": items,
            "total": total,
            "page": page,
            "limit": limit,
        })

    async def _handle_admin_lead_update(self, request) -> Any:
        """PATCH /api/v1/admin/leads/{lead_id} — 更新线索状态。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        lead_id = request.match_info['lead_id']
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "Bad Request"}, status=400)

        new_status = (body.get("status") or "").strip()
        if not new_status:
            return self._json_response(
                {"error": "Bad Request", "message": "status 不能为空"}, status=400
            )

        store = self._engine._memory_store
        success = await store.update_lead_status(lead_id, new_status)
        if not success:
            return self._json_response(
                {"error": "Bad Request", "message": "无效状态或线索不存在"}, status=400
            )

        return self._json_response({"success": True})

    async def _handle_admin_leads_export(self, request) -> Any:
        """GET /api/v1/admin/leads/export — 导出线索 CSV。"""
        from aiohttp import web
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        store = self._engine._memory_store
        status = request.query.get('status', '')
        industry = request.query.get('industry', '')
        search = request.query.get('search', '')
        date_from = request.query.get('date_from', '')
        date_to = request.query.get('date_to', '')

        items, _ = await store.query_leads(
            page=1, limit=10000, status=status,
            industry=industry, search=search,
            date_from=date_from, date_to=date_to,
        )

        # Build CSV
        import io
        import csv
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(['姓名', '手机号', '邮箱', '公司', '行业', '子行业', '状态', '来源', '创建时间'])
        for item in items:
            writer.writerow([
                item.get('name', ''),
                item.get('phone', ''),
                item.get('email', ''),
                item.get('company', ''),
                item.get('industry', ''),
                item.get('sub_industry', ''),
                item.get('status', ''),
                item.get('source', ''),
                item.get('created_at', ''),
            ])

        csv_content = output.getvalue()
        return web.Response(
            text=csv_content,
            content_type='text/csv',
            charset='utf-8-sig',
            headers={
                'Content-Disposition': 'attachment; filename=leads_export.csv',
            },
        )

    # ── V12: 行业管理 handlers ──────────────────────────────

    async def _handle_industries_public(self, request) -> Any:
        """GET /api/v1/industries — 获取行业树（需登录，非 admin 也可）。"""
        user = request.get("user")
        if not user:
            return self._json_response(
                {"error": "Unauthorized", "message": "请先登录"}, status=401
            )
        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)
        store = self._engine._memory_store
        industries = await store.list_industries()
        return self._json_response(industries)

    async def _handle_admin_industries(self, request) -> Any:
        """GET /api/v1/admin/industries — 获取行业树（admin-only）。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)
        store = self._engine._memory_store
        industries = await store.list_industries()
        return self._json_response(industries)

    async def _handle_admin_industry_create(self, request) -> Any:
        """POST /api/v1/admin/industries — 创建行业（admin-only）。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "Bad Request", "message": "无效的请求体"}, status=400)
        label = (body.get("label") or "").strip()
        if not label:
            return self._json_response({"error": "Bad Request", "message": "行业名称不能为空"}, status=400)
        ind_id = f"ind_{uuid4().hex[:8]}"
        store = self._engine._memory_store
        ok = await store.create_industry(ind_id, label)
        if not ok:
            return self._json_response({"error": "Conflict", "message": "创建失败"}, status=409)
        self._audit(request, "industry_create", target=ind_id, details=f"label={label}")
        industries = await store.list_industries()
        return self._json_response({"success": True, "id": ind_id, "industries": industries}, status=201)

    async def _handle_admin_industry_update(self, request) -> Any:
        """PATCH /api/v1/admin/industries/{ind_id} — 修改行业名称（admin-only）。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)
        ind_id = request.match_info["ind_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "Bad Request", "message": "无效的请求体"}, status=400)
        label = (body.get("label") or "").strip()
        if not label:
            return self._json_response({"error": "Bad Request", "message": "行业名称不能为空"}, status=400)
        store = self._engine._memory_store
        ok = await store.update_industry(ind_id, label)
        if not ok:
            return self._json_response({"error": "Not Found", "message": "行业不存在"}, status=404)
        self._audit(request, "industry_update", target=ind_id, details=f"label={label}")
        return self._json_response({"success": True})

    async def _handle_admin_industry_delete(self, request) -> Any:
        """DELETE /api/v1/admin/industries/{ind_id} — 删除行业（admin-only）。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)
        ind_id = request.match_info["ind_id"]
        store = self._engine._memory_store
        ok, msg = await store.delete_industry(ind_id)
        if not ok:
            return self._json_response({"error": "Bad Request", "message": msg}, status=400)
        self._audit(request, "industry_delete", target=ind_id)
        return self._json_response({"success": True, "message": msg})

    async def _handle_admin_sub_industry_create(self, request) -> Any:
        """POST /api/v1/admin/industries/{ind_id}/children — 创建子行业（admin-only）。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)
        ind_id = request.match_info["ind_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "Bad Request", "message": "无效的请求体"}, status=400)
        label = (body.get("label") or "").strip()
        if not label:
            return self._json_response({"error": "Bad Request", "message": "子行业名称不能为空"}, status=400)
        sub_id = f"sub_{uuid4().hex[:8]}"
        store = self._engine._memory_store
        ok = await store.create_sub_industry(sub_id, ind_id, label)
        if not ok:
            return self._json_response({"error": "Conflict", "message": "创建失败"}, status=409)
        self._audit(request, "sub_industry_create", target=sub_id, details=f"industry_id={ind_id} label={label}")
        industries = await store.list_industries()
        return self._json_response({"success": True, "id": sub_id, "industries": industries}, status=201)

    async def _handle_admin_sub_industry_update(self, request) -> Any:
        """PATCH /api/v1/admin/sub-industries/{sub_id} — 修改子行业名称（admin-only）。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)
        sub_id = request.match_info["sub_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "Bad Request", "message": "无效的请求体"}, status=400)
        label = (body.get("label") or "").strip()
        if not label:
            return self._json_response({"error": "Bad Request", "message": "子行业名称不能为空"}, status=400)
        store = self._engine._memory_store
        ok = await store.update_sub_industry(sub_id, label)
        if not ok:
            return self._json_response({"error": "Not Found", "message": "子行业不存在"}, status=404)
        self._audit(request, "sub_industry_update", target=sub_id, details=f"label={label}")
        return self._json_response({"success": True})

    async def _handle_admin_sub_industry_delete(self, request) -> Any:
        """DELETE /api/v1/admin/sub-industries/{sub_id} — 删除子行业（admin-only）。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)
        sub_id = request.match_info["sub_id"]
        store = self._engine._memory_store
        ok, msg = await store.delete_sub_industry(sub_id)
        if not ok:
            return self._json_response({"error": "Bad Request", "message": msg}, status=400)
        self._audit(request, "sub_industry_delete", target=sub_id)
        return self._json_response({"success": True, "message": msg})

    # ── V12: Skill Pack 管理 handlers ──────────────────────

    def _parse_skill_pack_json_fields(self, pack: dict) -> dict:
        """解析技能包中的 JSON 字段"""
        for field in ("required_tools", "capabilities", "target_industries"):
            val = pack.get(field)
            if isinstance(val, str):
                try:
                    pack[field] = json.loads(val)
                except (json.JSONDecodeError, TypeError):
                    pack[field] = []
        # custom_config in assignments
        if "custom_config" in pack and isinstance(pack["custom_config"], str):
            try:
                pack["custom_config"] = json.loads(pack["custom_config"])
            except (json.JSONDecodeError, TypeError):
                pack["custom_config"] = {}
        return pack

    # ── V22: Skill 市场 API ─────────────────────────────

    async def _handle_skill_list(self, request) -> Any:
        """GET /api/v1/skills — 浏览 Skill 市场（所有 active Skill）"""
        store = self._engine._memory_store
        org_id = self._get_org_id(request)
        position_id = request.rel_url.query.get("position_id", "")
        status = request.rel_url.query.get("status", "active")
        try:
            packs = await store.list_skill_packs()
            filtered = [p for p in packs if p.get("status", "active") == status]
            if position_id:
                filtered = [p for p in filtered
                            if position_id in str(p.get("recommended_positions", ""))]
            return self._json_response({"skills": filtered})
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_my_skills(self, request) -> Any:
        """GET /api/v1/skills/my — 我安装的 + 涌现的 Skill"""
        user = request.get("user")
        if not user:
            return self._json_response({"error": "Unauthorized"}, status=401)
        store = self._engine._memory_store
        user_id = user.get("sub", "")
        org_id = self._get_org_id(request)
        # 获取用户岗位
        pos = await store.get_user_position(user_id, org_id)
        position_id = pos["position_id"] if pos else ""
        if not position_id:
            return self._json_response({"skills": []})
        try:
            skills = await store.get_skills_for_position(position_id, org_id)
            return self._json_response({"skills": skills})
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_skill_create(self, request) -> Any:
        """POST /api/v1/skills — 创建 Skill（状态为 draft）"""
        user = request.get("user")
        if not user:
            return self._json_response({"error": "Unauthorized"}, status=401)
        body = await request.json()
        store = self._engine._memory_store
        import uuid as _uuid
        skill_id = body.get("id") or f"sk_{_uuid.uuid4().hex[:10]}"
        body.setdefault("status", "draft")
        body.setdefault("author_id", user.get("sub", ""))
        body.setdefault("source", "user_created")
        try:
            ok = await store.create_skill_pack(skill_id, body)
            if ok:
                await store.add_skill_audit(skill_id, "created", user.get("sub", ""))
                return self._json_response({"ok": True, "id": skill_id})
            return self._json_response({"error": "创建失败"}, status=400)
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_skill_update(self, request) -> Any:
        """PUT /api/v1/skills/{skill_id} — 更新 Skill（仅 draft 状态可编辑）"""
        user = request.get("user")
        if not user:
            return self._json_response({"error": "Unauthorized"}, status=401)
        skill_id = request.match_info["skill_id"]
        body = await request.json()
        store = self._engine._memory_store
        try:
            existing = await store.get_skill_pack(skill_id)
            if not existing:
                return self._json_response({"error": "Skill 不存在"}, status=404)
            if existing.get("status") not in ("draft", "rejected") and user.get("role") != "admin":
                return self._json_response({"error": "仅 draft/rejected 状态可编辑"}, status=403)
            await store.update_skill_pack(skill_id, body)
            await store.add_skill_audit(skill_id, "updated", user.get("sub", ""))
            return self._json_response({"ok": True})
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_skill_submit(self, request) -> Any:
        """POST /api/v1/skills/{skill_id}/submit — 提交审核（自动安全扫描）"""
        user = request.get("user")
        if not user:
            return self._json_response({"error": "Unauthorized"}, status=401)
        skill_id = request.match_info["skill_id"]
        store = self._engine._memory_store
        try:
            existing = await store.get_skill_pack(skill_id)
            if not existing:
                return self._json_response({"error": "Skill 不存在"}, status=404)
            # 安全扫描
            from core.skill_validator import SkillValidator
            validator = SkillValidator()
            is_safe, violations = validator.validate(existing)
            if not is_safe:
                await store.update_skill_pack(skill_id, {"status": "rejected", "review_notes": "; ".join(violations)})
                await store.add_skill_audit(skill_id, "rejected", "system", f"自动扫描: {'; '.join(violations)}")
                return self._json_response({"ok": False, "violations": violations, "status": "rejected"})
            await store.update_skill_pack(skill_id, {"status": "review"})
            await store.add_skill_audit(skill_id, "submitted", user.get("sub", ""))
            return self._json_response({"ok": True, "status": "review"})
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_skill_review(self, request) -> Any:
        """POST /api/v1/skills/{skill_id}/review — 管理员审核"""
        denied = self._require_admin(request)
        if denied:
            return denied
        skill_id = request.match_info["skill_id"]
        body = await request.json()
        action = body.get("action", "")  # approve / reject
        notes = body.get("notes", "")
        store = self._engine._memory_store
        user = request.get("user", {})
        try:
            if action == "approve":
                await store.update_skill_pack(skill_id, {
                    "status": "active",
                    "reviewed_by": user.get("sub", ""),
                    "review_notes": notes,
                })
                await store.add_skill_audit(skill_id, "approved", user.get("sub", ""), notes)
            elif action == "reject":
                await store.update_skill_pack(skill_id, {
                    "status": "rejected",
                    "reviewed_by": user.get("sub", ""),
                    "review_notes": notes,
                })
                await store.add_skill_audit(skill_id, "rejected", user.get("sub", ""), notes)
            else:
                return self._json_response({"error": "action 必须是 approve 或 reject"}, status=400)
            return self._json_response({"ok": True})
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_skill_suspend(self, request) -> Any:
        """POST /api/v1/skills/{skill_id}/suspend — 紧急冻结"""
        denied = self._require_admin(request)
        if denied:
            return denied
        skill_id = request.match_info["skill_id"]
        store = self._engine._memory_store
        user = request.get("user", {})
        try:
            await store.update_skill_pack(skill_id, {"status": "suspended"})
            await store.add_skill_audit(skill_id, "suspended", user.get("sub", ""))
            return self._json_response({"ok": True})
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_skill_assign_position(self, request) -> Any:
        """POST /api/v1/skills/{skill_id}/assign — 安装到岗位（允许普通用户安装到自己的岗位）"""
        user = request.get("user")
        if not user:
            return self._json_response({"error": "未登录"}, status=401)
        skill_id = request.match_info["skill_id"]
        body = await request.json()
        position_id = body.get("position_id", "")
        if not position_id:
            return self._json_response({"error": "position_id 必填"}, status=400)
        store = self._engine._memory_store
        user_id = user.get("sub", "")
        org_id = self._get_org_id(request)
        is_admin = user.get("role") in ("admin", "superadmin")

        # 非管理员只能安装到自己当前的岗位
        if not is_admin:
            user_pos = await store.get_user_position(user_id, org_id)
            if not user_pos or user_pos.get("position_id") != position_id:
                return self._json_response(
                    {"error": "只能安装到自己当前的岗位"}, status=403,
                )
        import uuid as _uuid
        try:
            ok, msg = await store.create_skill_assignment(
                assign_id=_uuid.uuid4().hex[:12],
                skill_pack_id=skill_id,
                target_type="position",
                target_id=position_id,
                assigned_by=user.get("sub", ""),
            )
            if ok:
                await store.add_skill_audit(skill_id, "installed", user.get("sub", ""), f"position={position_id}")
            return self._json_response({"ok": ok, "message": msg})
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_skill_audit_list(self, request) -> Any:
        """GET /api/v1/skills/{skill_id}/audits — 审计日志"""
        skill_id = request.match_info["skill_id"]
        store = self._engine._memory_store
        try:
            audits = await store.get_skill_audits(skill_id)
            return self._json_response({"audits": audits})
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_skill_extract(self, request) -> Any:
        """POST /api/v1/skills/extract — LLM 从原始内容提取 Skill 定义"""
        user = request.get("user")
        if not user:
            return self._json_response({"error": "Unauthorized"}, status=401)
        body = await request.json()
        content = body.get("content", "")
        if not content.strip():
            return self._json_response({"error": "content 不能为空"}, status=400)
        try:
            from core.skill_emergence import SkillEmergenceDetector
            detector = SkillEmergenceDetector(self._engine._memory_store, self._engine._llm_client)
            result = await detector.extract_from_content(content)
            if result:
                return self._json_response(result)
            return self._json_response({"should_create": False, "reason": "无法从内容中提取技能"})
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_admin_skill_packs(self, request) -> Any:
        """GET /api/v1/admin/skill-packs — 获取所有技能包列表。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        store = self._engine._memory_store
        packs = await store.list_skill_packs()
        packs = [self._parse_skill_pack_json_fields(p) for p in packs]
        return self._json_response({"skill_packs": packs, "total": len(packs)})

    async def _handle_admin_skill_pack_create(self, request) -> Any:
        """POST /api/v1/admin/skill-packs — 创建技能包。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"}, status=400
            )

        name = (body.get("name") or "").strip()
        if not name:
            return self._json_response(
                {"error": "Bad Request", "message": "name 不能为空"}, status=400
            )

        pack_id = f"sp_{uuid4().hex[:8]}"

        # JSON-encode list fields
        data = dict(body)
        for field in ("required_tools", "capabilities", "target_industries"):
            val = data.get(field)
            if isinstance(val, (list, dict)):
                data[field] = json.dumps(val, ensure_ascii=False)

        store = self._engine._memory_store
        success = await store.create_skill_pack(pack_id, data)
        if not success:
            return self._json_response(
                {"error": "Internal Error", "message": "创建失败"}, status=500
            )

        pack = await store.get_skill_pack(pack_id)
        if pack:
            pack = self._parse_skill_pack_json_fields(pack)
        return self._json_response({"success": True, "skill_pack": pack}, status=201)

    async def _handle_admin_skill_pack_update(self, request) -> Any:
        """PATCH /api/v1/admin/skill-packs/{pack_id} — 更新技能包。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        pack_id = request.match_info["pack_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"}, status=400
            )

        # JSON-encode list fields if present
        data = dict(body)
        for field in ("required_tools", "capabilities", "target_industries"):
            val = data.get(field)
            if isinstance(val, (list, dict)):
                data[field] = json.dumps(val, ensure_ascii=False)

        store = self._engine._memory_store
        success = await store.update_skill_pack(pack_id, data)
        if not success:
            return self._json_response(
                {"error": "Not Found", "message": "技能包不存在或无可更新字段"}, status=404
            )

        pack = await store.get_skill_pack(pack_id)
        if pack:
            pack = self._parse_skill_pack_json_fields(pack)
        return self._json_response({"success": True, "skill_pack": pack})

    async def _handle_admin_skill_pack_delete(self, request) -> Any:
        """DELETE /api/v1/admin/skill-packs/{pack_id} — 删除技能包。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        pack_id = request.match_info["pack_id"]
        store = self._engine._memory_store
        success, msg = await store.delete_skill_pack(pack_id)
        if not success:
            return self._json_response(
                {"error": "Bad Request", "message": msg}, status=400
            )
        return self._json_response({"success": True, "message": msg})

    async def _handle_admin_skill_pack_assignments(self, request) -> Any:
        """GET /api/v1/admin/skill-packs/{pack_id}/assignments — 获取特定技能包的分配列表。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        pack_id = request.match_info["pack_id"]
        store = self._engine._memory_store
        assignments = await store.list_skill_assignments(skill_pack_id=pack_id)
        return self._json_response({"assignments": assignments, "total": len(assignments)})

    async def _handle_admin_skill_assign(self, request) -> Any:
        """POST /api/v1/admin/skill-assignments — 分配技能包到行业或用户。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"}, status=400
            )

        skill_pack_id = (body.get("skill_pack_id") or "").strip()
        target_type = (body.get("target_type") or "").strip()
        target_id = (body.get("target_id") or "").strip()

        if not skill_pack_id or not target_type or not target_id:
            return self._json_response(
                {"error": "Bad Request", "message": "skill_pack_id, target_type, target_id 均不能为空"},
                status=400,
            )

        assign_id = f"sa_{uuid4().hex[:8]}"
        user = request.get("user", {})
        assigned_by = user.get("sub", "")

        store = self._engine._memory_store
        success, msg = await store.create_skill_assignment(
            assign_id, skill_pack_id, target_type, target_id, assigned_by
        )
        if not success:
            return self._json_response(
                {"error": "Bad Request", "message": msg}, status=400
            )
        return self._json_response(
            {"success": True, "id": assign_id, "message": msg}, status=201
        )

    async def _handle_admin_skill_unassign(self, request) -> Any:
        """DELETE /api/v1/admin/skill-assignments/{assign_id} — 删除技能包分配。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        assign_id = request.match_info["assign_id"]
        store = self._engine._memory_store
        success = await store.delete_skill_assignment(assign_id)
        if not success:
            return self._json_response(
                {"error": "Not Found", "message": "分配不存在"}, status=404
            )
        return self._json_response({"success": True})

    async def _handle_admin_skill_assignments_query(self, request) -> Any:
        """GET /api/v1/admin/skill-assignments — 查询技能包分配列表。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        skill_pack_id = request.query.get("skill_pack_id", "")
        user_id = request.query.get("user_id", "")
        industry_id = request.query.get("industry_id", "")

        target_type = ""
        target_id = ""
        if user_id:
            target_type = "user"
            target_id = user_id
        elif industry_id:
            target_type = "industry"
            target_id = industry_id

        store = self._engine._memory_store
        assignments = await store.list_skill_assignments(
            skill_pack_id=skill_pack_id,
            target_type=target_type,
            target_id=target_id,
        )
        return self._json_response({"assignments": assignments, "total": len(assignments)})

    async def _handle_admin_skill_stats(self, request) -> Any:
        """GET /api/v1/admin/skill-stats — 获取技能包概览统计。"""
        denied = self._require_admin(request)
        if denied:
            return denied

        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "Service Unavailable"}, status=503)

        store = self._engine._memory_store
        stats = await store.get_skill_pack_stats()
        return self._json_response(stats)

    async def _handle_notifications_list(self, request) -> Any:
        """GET /api/v1/notifications — 列出当前用户的通知。"""
        user = request.get("user", {})
        user_id = user.get("sub", "")
        org_id = self._get_org_id(request)
        store = self._engine._memory_store
        items = await store.list_notifications(user_id, org_id=org_id, limit=30)
        unread = await store.count_unread_notifications(user_id, org_id=org_id)
        return self._json_response({"items": items, "unread_count": unread})

    async def _handle_notification_read(self, request) -> Any:
        """PATCH /api/v1/notifications/{notif_id}/read — 标记单条已读。"""
        notif_id = int(request.match_info["notif_id"])
        store = self._engine._memory_store
        await store.mark_notification_read(notif_id)
        return self._json_response({"ok": True})

    async def _handle_notifications_read_all(self, request) -> Any:
        """POST /api/v1/notifications/read-all — 全部已读。"""
        user = request.get("user", {})
        user_id = user.get("sub", "")
        org_id = self._get_org_id(request)
        store = self._engine._memory_store
        count = await store.mark_all_notifications_read(user_id, org_id=org_id)
        return self._json_response({"ok": True, "marked": count})

    async def _handle_agents_list(self, request) -> Any:
        """GET /api/v1/agents — 返回 Agent[] (plain array, 匹配前端 Agent 类型)"""
        if not self._engine:
            return self._json_response([])

        # V14: 按组织加载 bundle
        org_id = self._get_org_id(request)
        bundle = await self._engine.get_org_bundle(org_id) if org_id else self._engine.bundle
        if not bundle:
            return self._json_response([])

        now = datetime.now().isoformat()

        # 从 stats reporter 获取今日 agent 排行数据
        agent_stats_map: dict[str, dict] = {}
        if self._engine._stats_reporter:
            try:
                ranking = await self._engine._stats_reporter.agent_ranking()
                for r in ranking:
                    agent_stats_map[r["agent_id"]] = {
                        "tokens": r.get("tokens", 0),
                        "calls": r.get("calls", 0),
                        "cost": r.get("cost", 0),
                    }
            except Exception:
                pass

        # 从 tracer 获取 agent 近期质量分数
        agent_quality_map: dict[str, float] = {}
        if self._engine._tracer:
            try:
                import aiosqlite
                await self._engine._tracer.init()
                async with aiosqlite.connect(self._engine._tracer.db_path) as db:
                    cursor = await db.execute(
                        """SELECT agent_id, ROUND(AVG(quality_score), 2)
                           FROM mission_traces
                           WHERE event_type = 'step'
                           AND quality_score IS NOT NULL
                           AND timestamp >= date('now', '-7 days')
                           GROUP BY agent_id"""
                    )
                    for row in await cursor.fetchall():
                        if row[0] and row[1] is not None:
                            # 转为 0-1 范围 (DB 存的是 0-10)
                            agent_quality_map[row[0]] = round(row[1] / 10.0, 2)
            except Exception:
                pass

        agents = []
        for a in bundle.agents:
            # 查找所属 squad
            squad_id = ""
            squad_name = ""
            for s in bundle.squads:
                if a.agent_id in s.members:
                    squad_id = s.squad_id
                    squad_name = s.name
                    break
            stats = agent_stats_map.get(a.agent_id, {})
            agents.append({
                "id": a.agent_id,
                "name": a.name,
                "role": (
                    a.identity.get("role_tag", "")
                    if isinstance(a.identity, dict) and a.identity.get("role_tag")
                    else a.name
                ),
                "status": "idle",
                "squad_id": squad_id,
                "squad_name": squad_name,
                "description": "",
                "soul_core": a.soul_core or "",
                "capabilities": a.capabilities.get("tools", []) if isinstance(a.capabilities, dict) else [],
                "collaborators": a.capabilities.get("can_access_agents", []) if isinstance(a.capabilities, dict) else [],
                "today_tasks": stats.get("calls", 0),
                "today_tokens": stats.get("tokens", 0),
                "quality_score": agent_quality_map.get(a.agent_id, 0),
                "model_preference": a.llm.get("default_model", "") if isinstance(a.llm, dict) else "",
                "updated_at": now,
                "created_at": now,
            })
        return self._json_response(agents)

    async def _handle_stats(self, request) -> Any:
        """GET /api/v1/stats — 返回 DashboardStats 格式（V15: org_id 隔离）"""
        empty_stats = {
            "today": {
                "date": datetime.now().strftime("%Y-%m-%d"),
                "tokens_used": 0, "cost": 0,
                "missions_completed": 0, "quality_score": 0, "agent_count": 0,
            },
            "trend": [], "models": [], "agents": [],
            "quality": {
                "passed": 0, "failed": 0, "retry": 0,
                "escalated": 0, "total": 0, "pass_rate": 0,
            },
            "savings": {
                "methodology": "three_tier_context",
                "full_load_estimate": 0, "actual_used": 0,
                "tokens_saved": 0, "cost_saved": 0, "savings_percentage": 0,
            },
            "timestamp": datetime.now().isoformat(),
        }

        if not self._engine or not self._engine._stats_reporter:
            return self._json_response(empty_stats)

        # V15: org_id 隔离 — 按组织过滤数据
        org_id = self._get_org_id(request)
        bundle = None
        if org_id:
            bundle = await self._engine.get_org_bundle(org_id)
            if not bundle:
                return self._json_response(empty_stats)
        else:
            bundle = self._engine.bundle

        # 创建带 org_id 的 reporter
        from observability.stats import StatsReporter
        base_reporter = self._engine._stats_reporter
        reporter = StatsReporter(
            token_tracker=base_reporter.tracker,
            mission_tracer=base_reporter.tracer,
            org_id=org_id,
        )
        # 传递 bundle agent_ids 用于 mission_traces 过滤
        if bundle:
            reporter._bundle_agent_ids = [a.agent_id for a in bundle.agents]

        now = datetime.now().isoformat()

        # 1) daily_report → today
        daily = await reporter.daily_report()
        tokens_total = daily.get("tokens", {}).get("total", 0)
        missions_info = daily.get("missions", {})
        agent_count = len(bundle.agents) if bundle else 0

        # 预取质量分数用于下面多处
        try:
            _q_stats = await reporter.quality_stats(days=1)
            _today_quality = _q_stats.get("avg_quality_score")
            if _today_quality is not None:
                _today_quality = round(_today_quality / 10.0, 2)  # 转为 0-1 范围
            else:
                _today_quality = 0
        except Exception:
            _today_quality = 0

        today_stats = {
            "date": daily.get("date", datetime.now().strftime("%Y-%m-%d")),
            "tokens_used": tokens_total,
            "cost": daily.get("cost", 0),
            "missions_completed": missions_info.get("total", 0),
            "quality_score": _today_quality,
            "agent_count": agent_count,
        }

        # 2) trend — 最近 7 天
        from datetime import date as date_cls, timedelta
        trend = []
        for i in range(7):
            day = date_cls.today() - timedelta(days=6 - i)
            try:
                day_report = await reporter.daily_report(day)
                trend.append({
                    "date": day.isoformat(),
                    "tokens": day_report.get("tokens", {}).get("total", 0),
                    "cost": day_report.get("cost", 0),
                })
            except Exception:
                trend.append({"date": day.isoformat(), "tokens": 0, "cost": 0})

        # 3) models — 按模型分布
        by_model = daily.get("tokens", {}).get("by_model", {})
        total_model_tokens = sum(by_model.values()) if by_model else 0
        models = []
        for model, tokens in sorted(by_model.items(), key=lambda x: x[1], reverse=True):
            models.append({
                "model": model,
                "tokens_used": tokens,
                "percentage": round(tokens / total_model_tokens * 100, 1) if total_model_tokens else 0,
                "cost": round(tokens * 0.000015, 4),  # rough estimate
            })

        # 4) agents — agent ranking
        try:
            ranking_raw = await reporter.agent_ranking()
        except Exception:
            ranking_raw = []

        # 获取 agent 质量分数（V15: 按 org bundle agents 过滤）
        _agent_q_map: dict[str, float] = {}
        bundle_agent_ids = [a.agent_id for a in bundle.agents] if bundle else []
        if self._engine._tracer and bundle_agent_ids:
            try:
                import aiosqlite
                await self._engine._tracer.init()
                placeholders = ",".join("?" for _ in bundle_agent_ids)
                async with aiosqlite.connect(self._engine._tracer.db_path) as db:
                    cursor = await db.execute(
                        f"""SELECT agent_id, ROUND(AVG(quality_score), 2)
                           FROM mission_traces
                           WHERE event_type = 'step'
                           AND quality_score IS NOT NULL
                           AND timestamp >= date('now', '-7 days')
                           AND agent_id IN ({placeholders})
                           GROUP BY agent_id""",
                        tuple(bundle_agent_ids),
                    )
                    for row in await cursor.fetchall():
                        if row[0] and row[1] is not None:
                            _agent_q_map[row[0]] = round(row[1] / 10.0, 2)
            except Exception:
                pass

        agents_ranking = []
        for r in ranking_raw:
            aid = r.get("agent_id", "")
            agents_ranking.append({
                "agent_id": aid,
                "agent_name": aid,
                "tokens_used": r.get("tokens", 0),
                "missions_completed": r.get("calls", 0),
                "quality_score": _agent_q_map.get(aid, 0),
                "cost": r.get("cost", 0),
            })

        # 5) quality
        try:
            q = await reporter.quality_stats(days=7)
        except Exception:
            q = {}
        q_dist = q.get("quality_distribution", {})
        quality = {
            "passed": q_dist.get("pass", 0),
            "failed": q_dist.get("fail", 0),
            "retry": q_dist.get("retry", 0),
            "escalated": q_dist.get("escalate", 0),
            "total": q.get("total_decisions", 0),
            "pass_rate": q.get("pass_rate", 0),
        }

        # 6) savings
        sav = daily.get("savings", {})
        savings = {
            "methodology": "three_tier_context",
            "full_load_estimate": sav.get("estimated_full_load", 0),
            "actual_used": sav.get("actual_context_tokens", 0),
            "tokens_saved": sav.get("saved_tokens", 0),
            "cost_saved": round(sav.get("saved_tokens", 0) * 0.000015, 4),
            "savings_percentage": round(sav.get("ratio", 0) * 100, 1),
        }

        return self._json_response({
            "today": today_stats,
            "trend": trend,
            "models": models,
            "agents": agents_ranking,
            "quality": quality,
            "savings": savings,
            "timestamp": now,
        })

    async def _handle_agent_invoke(self, request) -> Any:
        """
        POST /api/v1/agent/invoke

        Body:
            {"instruction": "...", "agent_id": "...", "user_id": "...", "metadata": {...}}
        """
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的 JSON 请求体"},
                status=400,
            )

        instruction = body.get("instruction", "").strip()
        if not instruction:
            return self._json_response(
                {"error": "Bad Request", "message": "instruction 不能为空"},
                status=400,
            )

        msg = self.build_message(
            instruction=instruction,
            agent_id=body.get("agent_id"),
            user_id=body.get("user_id", "api_client"),
            user_name=body.get("user_name", "API Client"),
            metadata=body.get("metadata", {}),
        )

        if not self._message_handler:
            return self._json_response(
                {"error": "Service Unavailable", "message": "消息处理器未就绪"},
                status=503,
            )

        result = await self._message_handler(msg)
        return self._json_response(result)

    async def _handle_mission_create(self, request) -> Any:
        """
        POST /api/v1/mission/create

        Body:
            {
                "instruction": "...",
                "agent_id": "...",
                "priority": "P0"|"P1"|"P2",
                "metadata": {...}
            }
        """
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的 JSON 请求体"},
                status=400,
            )

        instruction = body.get("instruction", "").strip()
        if not instruction:
            return self._json_response(
                {"error": "Bad Request", "message": "instruction 不能为空"},
                status=400,
            )

        content = instruction
        agent_target = body.get("agent_id")

        msg = self.build_message(
            instruction=content,
            agent_id=agent_target,
            user_id=body.get("user_id", "api_client"),
            metadata={
                "priority": body.get("priority", "P1"),
                **(body.get("metadata", {})),
            },
        )

        if not self._message_handler:
            return self._json_response(
                {"error": "Service Unavailable", "message": "消息处理器未就绪"},
                status=503,
            )

        result = await self._message_handler(msg)
        return self._json_response(result)

    # ── Frontend Page API Handlers ─────────────────────────────

    async def _handle_squads(self, request) -> Any:
        """GET /api/v1/squads"""
        if not self._engine:
            return self._json_response([])
        # V14: 组织级
        org_id = self._get_org_id(request)
        bundle = await self._engine.get_org_bundle(org_id) if org_id else self._engine.bundle
        if not bundle:
            return self._json_response([])
        squads = []
        for s in bundle.squads:
            members = []
            for mid in s.members:
                a = bundle.get_agent(mid)
                if a:
                    members.append({
                        "id": a.agent_id, "name": a.name,
                        "role": (
                            a.identity.get("role_tag", "")
                            if isinstance(a.identity, dict) and a.identity.get("role_tag")
                            else a.name
                        ),
                        "status": "idle", "squad_id": s.squad_id,
                        "squad_name": s.name,
                    })
            squads.append({
                "id": s.squad_id, "name": s.name,
                "description": s.kpi or "", "members": members,
                "created_at": datetime.now().isoformat(),
            })
        return self._json_response(squads)

    async def _handle_profiles(self, request) -> Any:
        """GET /api/v1/profiles"""
        if not self._engine:
            return self._json_response([])
        profiles = []
        import yaml as _yaml
        for name in self._engine.loader.list_profiles():
            try:
                bundle = self._engine.loader.load_profile(name)
                # 读取场景预览
                scenario_previews = []
                sc_file = Path(self._engine.root_dir) / "profiles" / name / "scenarios.yaml"
                if sc_file.exists():
                    try:
                        with open(sc_file, "r", encoding="utf-8") as f:
                            sc_data = _yaml.safe_load(f) or {}
                        for sc in sc_data.get("scenarios", []):
                            scenario_previews.append({
                                "name": sc.get("name", ""),
                                "tagline": sc.get("tagline", ""),
                                "icon": sc.get("icon", ""),
                            })
                    except Exception:
                        pass
                profiles.append({
                    "id": name, "name": name,
                    "description": bundle.profile.description,
                    "industry": bundle.profile.industry,
                    "agent_count": len(bundle.agents),
                    "workflow_count": len(bundle.workflows),
                    "scenario_previews": scenario_previews,
                    "created_at": datetime.now().isoformat(),
                    "updated_at": datetime.now().isoformat(),
                })
            except Exception:
                pass
        return self._json_response(profiles)

    async def _handle_profile_switch(self, request) -> Any:
        """POST /api/v1/profiles/{profile_id}/switch - 热切换当前 Profile"""
        profile_id = request.match_info["profile_id"]
        if not self._engine:
            return self._json_response({"error": "Engine not ready"}, status=503)
        try:
            available = self._engine.loader.list_profiles()
            if profile_id not in available:
                return self._json_response(
                    {"error": f"Profile '{profile_id}' not found"},
                    status=404,
                )
            self._engine.reload(profile_id)
            return self._json_response({
                "ok": True,
                "profile": profile_id,
                "agent_count": len(self._engine.bundle.agents) if self._engine.bundle else 0,
            })
        except Exception as e:
            logger.exception("Profile switch failed: %s", e)
            return self._json_response({"error": "操作失败，请稍后重试"}, status=500)

    async def _handle_scenarios(self, request) -> Any:
        """GET /api/v1/scenarios - 返回当前 Profile 的体验场景 + demo 数据"""
        if not self._engine:
            return self._json_response({"scenarios": [], "demo_stats": None})

        # V14: 组织级 — 未配置 profile 则返回空（前端显示引导）
        org_id = self._get_org_id(request)
        bundle = await self._engine.get_org_bundle(org_id) if org_id else self._engine.bundle
        if not bundle:
            return self._json_response({"scenarios": [], "demo_stats": None})

        import yaml as _yaml
        profile_dir = Path(self._engine.root_dir) / "profiles" / self._engine.profile_name
        scenarios_file = profile_dir / "scenarios.yaml"
        if not scenarios_file.exists():
            return self._json_response({"scenarios": [], "demo_stats": None})
        try:
            with open(scenarios_file, "r", encoding="utf-8") as f:
                data = _yaml.safe_load(f) or {}
        except Exception:
            return self._json_response({"scenarios": [], "demo_stats": None})
        # KPI definitions
        kpi_defs = {}
        if hasattr(bundle.profile, "kpi_definitions"):
            kpi_defs = bundle.profile.kpi_definitions or {}
        # Squads
        squads = []
        for s in bundle.squads:
            squads.append({
                "squad_id": s.squad_id, "name": s.name,
                "lead": getattr(s, "lead", ""),
                "members": s.members,
            })
        return self._json_response({
            "scenarios": data.get("scenarios", []),
            "demo_stats": data.get("demo_stats"),
            "kpi_definitions": kpi_defs,
            "squads": squads,
        })

    async def _handle_config(self, request) -> Any:
        """GET /api/v1/config"""
        if not self._engine:
            return self._json_response({"error": "Engine not ready"}, status=503)
        cfg = self._engine.forge_config

        # V14: 组织级 — 未配置 profile 则不返回 current_profile_id
        org_id = self._get_org_id(request)
        org_bundle = await self._engine.get_org_bundle(org_id) if org_id else self._engine.bundle
        effective_profile_id = "" if (org_id and not org_bundle) else (self._engine.profile_name or "")

        # Build profiles list (系统模板，仅 superadmin 可见)
        user = request.get("user", {})
        is_superadmin = user.get("role") == "superadmin"
        profiles = []
        if is_superadmin:
            for name in self._engine.loader.list_profiles():
                try:
                    bundle = self._engine.loader.load_profile(name)
                    profiles.append({
                        "id": name, "name": name,
                        "description": bundle.profile.description,
                        "industry": bundle.profile.industry,
                        "agent_count": len(bundle.agents),
                        "workflow_count": len(bundle.workflows),
                        "created_at": datetime.now().isoformat(),
                        "updated_at": datetime.now().isoformat(),
                    })
                except Exception:
                    pass
        # Build channels
        channels = []
        for ch_type in ("api", "feishu", "wecom"):
            ch_cfg = cfg.channels.get(ch_type, {})
            channels.append({
                "type": ch_type,
                "enabled": ch_cfg.get("enabled", ch_type == "api"),
                "config": {},
            })
        # Build guardrails
        gr = cfg.guardrails
        guardrails = {
            "budget_limit_daily": gr.get("budget", {}).get("daily_limit_usd", 10),
            "budget_warning_threshold": gr.get("budget", {}).get("warning_threshold", 0.8),
            "sensitive_words": gr.get("output", {}).get("sensitive_words", []),
            "pii_masking_enabled": gr.get("output", {}).get("pii_masking", False),
        }
        llm_cfg = cfg.llm
        routing = llm_cfg.get("routing", {})
        tiers_cfg = llm_cfg.get("tiers", {})

        # 构建 Tier 信息
        tier_data = {}
        for tier_key in ("tier1", "tier2", "tier3"):
            tier = tiers_cfg.get(tier_key)
            if tier:
                env_name = tier.get("api_key_env", "")
                raw_key = os.environ.get(env_name, "")
                has_key = bool(raw_key)
                # 脱敏: 前3后4
                if raw_key and len(raw_key) > 8:
                    masked = raw_key[:3] + "••••" + raw_key[-4:]
                elif raw_key:
                    masked = "••••••••"
                else:
                    masked = ""
                tier_data[tier_key] = {
                    "provider": tier.get("provider", ""),
                    "model": tier.get("model", ""),
                    "api_key_env": env_name,
                    "api_key_set": has_key,
                    "api_key_masked": masked,
                    "enabled": tier.get("enabled", True) if tier_key != "tier1" else True,
                }

        # Provider Registry
        from core.provider_registry import provider_registry_to_dict

        return self._json_response({
            "current_profile_id": effective_profile_id,
            "profiles": profiles,
            "llm": {
                "simple_model": routing.get("simple_tasks", "default"),
                "standard_model": routing.get("standard_tasks", "default"),
                "complex_model": routing.get("complex_tasks", "default"),
                "fallback_enabled": bool(tiers_cfg.get("tier2", {}).get("enabled")),
                "tiers": tier_data,
                "providers": provider_registry_to_dict(),
            },
            "channels": channels,
            "guardrails": guardrails,
            "updated_at": datetime.now().isoformat(),
        })

    async def _handle_config_update(self, request) -> Any:
        """PATCH /api/v1/config — 保存配置变更到 forge.yaml"""
        if not self._engine:
            return self._json_response({"error": "Engine not ready"}, status=503)

        try:
            patch = await request.json()
        except Exception:
            return self._json_response({"error": "Invalid JSON"}, status=400)

        import yaml as _yaml

        config_path = self._engine.root_dir / "config" / "forge.yaml"
        try:
            raw = config_path.read_text(encoding="utf-8")
            doc = _yaml.safe_load(raw) or {}
        except Exception:
            return self._json_response({"error": "Failed to read forge.yaml"}, status=500)

        # ── 应用 LLM 变更 ──
        if "llm" in patch:
            llm_patch = patch["llm"]

            # Tier 更新 (新)
            if "tiers" in llm_patch:
                tiers_section = doc.setdefault("llm", {}).setdefault("tiers", {})
                for tier_key in ("tier1", "tier2", "tier3"):
                    if tier_key in llm_patch["tiers"]:
                        tier_patch = llm_patch["tiers"][tier_key]
                        tier_cfg = tiers_section.setdefault(tier_key, {})
                        if "provider" in tier_patch:
                            tier_cfg["provider"] = tier_patch["provider"]
                        if "model" in tier_patch:
                            tier_cfg["model"] = tier_patch["model"]
                        if "api_key_env" in tier_patch:
                            tier_cfg["api_key_env"] = tier_patch["api_key_env"]
                        if "enabled" in tier_patch and tier_key != "tier1":
                            tier_cfg["enabled"] = tier_patch["enabled"]
                        # 直接保存 API Key 到 .env
                        if "api_key" in tier_patch and tier_patch["api_key"]:
                            env_name = tier_cfg.get("api_key_env", "")
                            if env_name:
                                self._save_env_key(env_name, tier_patch["api_key"])

            # Legacy routing 更新（向后兼容）
            routing = doc.setdefault("llm", {}).setdefault("routing", {})
            if "simple_model" in llm_patch:
                routing["simple_tasks"] = llm_patch["simple_model"]
            if "standard_model" in llm_patch:
                routing["standard_tasks"] = llm_patch["standard_model"]
            if "complex_model" in llm_patch:
                routing["complex_tasks"] = llm_patch["complex_model"]
            if "fallback_enabled" in llm_patch:
                # 通过 tier2 enabled 控制降级
                tiers = doc.setdefault("llm", {}).setdefault("tiers", {})
                tier2 = tiers.setdefault("tier2", {})
                tier2["enabled"] = llm_patch["fallback_enabled"]

        # ── 应用 Guardrails 变更 ──
        if "guardrails" in patch:
            gr_patch = patch["guardrails"]
            gr = doc.setdefault("guardrails", {})
            if "budget_limit_daily" in gr_patch:
                usd_val = gr_patch["budget_limit_daily"]
                gr.setdefault("budget", {})["daily_limit_usd"] = usd_val
                # 同步更新 llm.budget.daily_limit（token），$1 ≈ 150K tokens
                if usd_val and usd_val > 0:
                    doc.setdefault("llm", {}).setdefault("budget", {})["daily_limit"] = int(usd_val * 150_000)
            if "budget_warning_threshold" in gr_patch:
                gr.setdefault("budget", {})["warning_threshold"] = gr_patch["budget_warning_threshold"]
            if "sensitive_words" in gr_patch:
                gr.setdefault("output", {})["sensitive_words"] = gr_patch["sensitive_words"]
            if "pii_masking_enabled" in gr_patch:
                gr.setdefault("output", {})["pii_masking"] = gr_patch["pii_masking_enabled"]

        # ── 应用 Channels 变更 ──
        if "channels" in patch:
            ch_section = doc.setdefault("channels", {})
            for ch_update in patch["channels"]:
                ch_type = ch_update.get("type")
                if ch_type and ch_type in ch_section:
                    if "enabled" in ch_update:
                        ch_section[ch_type]["enabled"] = ch_update["enabled"]

        # ── 写回 YAML ──
        try:
            config_path.write_text(
                _yaml.dump(doc, allow_unicode=True, default_flow_style=False, sort_keys=False),
                encoding="utf-8",
            )
        except Exception as e:
            logger.error("写入 forge.yaml 失败: %s", e)
            return self._json_response({"error": f"Failed to write: {e}"}, status=500)

        # ── 重新加载配置 ──
        config_reloaded = True
        try:
            self._engine.forge_config = self._engine.loader.load_forge_config()
        except Exception as e:
            logger.warning("重新加载配置失败: %s", e)
            config_reloaded = False

        # ── LLM 变更后连接测试 ──
        llm_test_result = None
        if "llm" in patch and config_reloaded:
            try:
                from core.llm_client import LLMClient
                llm = LLMClient(self._engine.forge_config)
                result = await llm.chat_completion(
                    messages=[{"role": "user", "content": "hi"}],
                    model=self._engine.forge_config.llm.default_model,
                    max_tokens=5,
                )
                llm_test_result = "connected" if result.get("content") else "unknown"
            except Exception as e:
                llm_test_result = f"error: {str(e)[:80]}"

        self._audit(request, "config_update", target=",".join(patch.keys()))
        user = request.get("user", {})
        self._notify(
            type="info", title="配置已更新",
            message=f"已更新: {', '.join(patch.keys())}",
            user_id=user.get("id", ""),
        )
        resp = {"success": True, "message": "配置已保存并已生效", "config_reloaded": config_reloaded}
        if llm_test_result:
            resp["llm_test"] = llm_test_result
        return self._json_response(resp)

    async def _handle_llm_providers(self, request) -> Any:
        """GET /api/v1/llm/providers — 返回 Provider Registry 供前端使用。"""
        from core.provider_registry import provider_registry_to_dict
        return self._json_response(provider_registry_to_dict())

    def _save_env_key(self, env_name: str, value: str) -> None:
        """将 API Key 保存到 .env 文件并更新运行时环境变量。"""
        env_path = self._engine.root_dir / ".env"
        lines: list[str] = []
        if env_path.exists():
            lines = env_path.read_text(encoding="utf-8").splitlines()
        found = False
        for i, line in enumerate(lines):
            if line.startswith(f"{env_name}="):
                lines[i] = f"{env_name}={value}"
                found = True
                break
        if not found:
            lines.append(f"{env_name}={value}")
        env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.environ[env_name] = value
        logger.info("API Key 已保存: %s → .env", env_name)

    async def _handle_llm_test_key(self, request) -> Any:
        """POST /api/v1/llm/test-key — 测试 API Key 有效性。"""
        import aiohttp as _aiohttp

        if not self._engine:
            return self._json_response({"success": False, "error": "Engine not ready"}, status=503)

        try:
            body = await request.json()
        except Exception:
            return self._json_response({"success": False, "error": "Invalid JSON"}, status=400)

        tier = body.get("tier", "tier1")
        tiers_cfg = self._engine.forge_config.llm.get("tiers", {})
        tier_cfg = tiers_cfg.get(tier, {})
        provider_id = tier_cfg.get("provider", "")
        model = tier_cfg.get("model", "")
        api_key_env = tier_cfg.get("api_key_env", "")
        api_key = os.environ.get(api_key_env, "")

        if not api_key:
            return self._json_response({"success": False, "error": "API Key 未配置"})
        if not provider_id:
            return self._json_response({"success": False, "error": "未选择服务商"})

        from core.provider_registry import get_provider
        prov = get_provider(provider_id)
        if not prov:
            return self._json_response({"success": False, "error": f"未知服务商: {provider_id}"})

        try:
            timeout = _aiohttp.ClientTimeout(total=15)
            async with _aiohttp.ClientSession(timeout=timeout) as session:
                if prov.sdk == "anthropic":
                    url = "https://api.anthropic.com/v1/messages"
                    headers = {
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    }
                    payload = {"model": model, "max_tokens": 1,
                               "messages": [{"role": "user", "content": "hi"}]}
                else:
                    base = prov.api_base.rstrip("/")
                    if not base.startswith("http"):
                        base = f"https://{base}"
                    url = f"{base}/chat/completions"
                    headers = {
                        "Authorization": f"Bearer {api_key}",
                        "content-type": "application/json",
                    }
                    payload = {"model": model, "max_tokens": 1,
                               "messages": [{"role": "user", "content": "hi"}]}

                async with session.post(url, headers=headers, json=payload) as resp:
                    if resp.status == 200:
                        return self._json_response({"success": True})
                    if resp.status in (401, 403):
                        return self._json_response({"success": False, "error": "API Key 无效或无权限"})
                    try:
                        data = await resp.json()
                        msg = data.get("error", {}).get("message", f"HTTP {resp.status}")
                    except Exception:
                        msg = f"HTTP {resp.status}"
                    return self._json_response({"success": False, "error": msg})
        except asyncio.TimeoutError:
            return self._json_response({"success": False, "error": "连接超时"})
        except Exception as e:
            return self._json_response({"success": False, "error": f"连接失败: {str(e)[:80]}"})

    async def _handle_workflows(self, request) -> Any:
        """GET /api/v1/workflows"""
        if not self._engine:
            return self._json_response([])

        # V15: org_id 隔离
        org_id = self._get_org_id(request)
        bundle = await self._engine.get_org_bundle(org_id) if org_id else self._engine.bundle
        if not bundle:
            return self._json_response([])

        workflows = []
        for w in bundle.workflows:
            agents_involved = list({
                step.get("agent", "") for step in w.steps if step.get("agent")
            })
            workflows.append({
                "id": w.name, "name": w.name,
                "description": w.trigger,
                "trigger": w.trigger,
                "steps": [
                    {
                        "agent_id": step.get("agent", ""),
                        "agent_name": step.get("agent", ""),
                        "action": step.get("instruction", ""),
                        "order": i,
                    }
                    for i, step in enumerate(w.steps)
                ],
                "enabled": True,
                "created_at": datetime.now().isoformat(),
            })
        return self._json_response(workflows)

    async def _handle_workflow_detail(self, request) -> Any:
        """GET /api/v1/workflows/{name} — return WorkflowV2 JSON."""
        name = request.match_info["name"]
        if not self._engine:
            return self._json_response({"error": "No bundle loaded"}, status=404)

        # V15: org_id 隔离
        org_id = self._get_org_id(request)
        bundle = await self._engine.get_org_bundle(org_id) if org_id else self._engine.bundle
        if not bundle:
            return self._json_response({"error": "No bundle loaded"}, status=404)

        wf = bundle.get_workflow_v2(name)
        if not wf:
            return self._json_response({"error": f"Workflow '{name}' not found"}, status=404)

        from core.workflow_schema import workflow_to_dict
        return self._json_response(workflow_to_dict(wf))

    async def _handle_workflow_save(self, request) -> Any:
        """POST /api/v1/workflows — save WorkflowV2 from JSON body."""
        if not self._engine:
            return self._json_response({"error": "No bundle loaded"}, status=400)

        # V15: org_id 隔离 — 仅限有 bundle 的组织
        org_id = self._get_org_id(request)
        bundle = await self._engine.get_org_bundle(org_id) if org_id else self._engine.bundle
        if not bundle:
            return self._json_response({"error": "No bundle loaded"}, status=400)

        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "Invalid JSON"}, status=400)

        wf_name = body.get("name", "").strip()
        if not wf_name:
            return self._json_response({"error": "Workflow name is required"}, status=400)

        # Parse and validate
        from core.workflow_schema import parse_workflow, workflow_to_dict
        try:
            wf = parse_workflow(body)
        except Exception as e:
            return self._json_response({"error": f"Invalid workflow: {e}"}, status=400)

        # Write YAML file
        import yaml
        profile_dir = self._engine.root_dir / "profiles" / self._engine.profile_name
        wf_dir = profile_dir / "workflows"
        wf_dir.mkdir(parents=True, exist_ok=True)

        safe_name = wf_name.replace(" ", "_").replace("/", "_")
        wf_path = wf_dir / f"{safe_name}.yaml"
        wf_dict = workflow_to_dict(wf)
        with open(wf_path, "w", encoding="utf-8") as f:
            yaml.dump(wf_dict, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

        # Reload bundle to pick up new workflow
        self._engine.bundle = self._engine.loader.load_profile(self._engine.profile_name)

        return self._json_response({"ok": True, "name": wf_name})

    async def _handle_heartbeats(self, request) -> Any:
        """GET /api/v1/heartbeats"""
        if not self._engine or not self._engine._scheduler:
            return self._json_response([])

        # V15: org_id 隔离
        org_id = self._get_org_id(request)
        bundle = await self._engine.get_org_bundle(org_id) if org_id else self._engine.bundle
        if not bundle:
            return self._json_response([])

        jobs = self._engine._scheduler.list_jobs()
        # 只返回属于当前 bundle 的 heartbeat（按 agent_id 匹配）
        bundle_agent_ids = {a.agent_id for a in bundle.agents}
        heartbeats = []
        for j in jobs:
            agent_id = j.get("agent", "")
            if org_id and agent_id not in bundle_agent_ids:
                continue  # 过滤掉不属于本组织的 heartbeat
            agent_cfg = bundle.get_agent(agent_id) if bundle else None
            heartbeats.append({
                "id": j["name"], "name": j["name"],
                "cron": j["schedule"],
                "agent_id": agent_id,
                "agent_name": agent_cfg.name if agent_cfg else agent_id,
                "task_template": j.get("description", ""),
                "enabled": j["enabled"],
                "last_run": j.get("last_run"),
                "next_run": j.get("next_run"),
            })
        return self._json_response(heartbeats)

    async def _handle_heartbeat_toggle(self, request) -> Any:
        """PATCH /api/v1/heartbeats/{heartbeat_id}"""
        if not self._engine or not self._engine._scheduler:
            return self._json_response(
                {"error": "Scheduler not available"}, status=503)
        hb_id = request.match_info["heartbeat_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request"}, status=400)
        enabled = body.get("enabled", True)
        if enabled:
            self._engine._scheduler.enable_job(hb_id)
        else:
            self._engine._scheduler.disable_job(hb_id)
        return self._json_response({"success": True})

    async def _handle_heartbeat_delete(self, request) -> Any:
        """DELETE /api/v1/heartbeats/{heartbeat_id} — 删除定时任务。"""
        if not self._engine or not self._engine._scheduler:
            return self._json_response(
                {"error": "Scheduler not available"}, status=503)
        hb_id = request.match_info["heartbeat_id"]
        removed = self._engine._scheduler.remove_job(hb_id)
        if not removed:
            return self._json_response(
                {"error": "Not Found", "message": f"Task {hb_id} not found"},
                status=404,
            )
        return self._json_response({"success": True})

    async def _handle_heartbeat_run(self, request) -> Any:
        """POST /api/v1/heartbeats/{heartbeat_id}/run — 立即执行定时任务。"""
        if not self._engine or not self._engine._scheduler:
            return self._json_response(
                {"error": "Scheduler not available"}, status=503)
        hb_id = request.match_info["heartbeat_id"]
        scheduler = self._engine._scheduler
        if hb_id not in scheduler.jobs:
            return self._json_response(
                {"error": "Not Found", "message": f"Task {hb_id} not found"},
                status=404,
            )
        job = scheduler.jobs[hb_id]
        # 异步执行，不阻塞响应
        import asyncio
        asyncio.create_task(scheduler._execute_job(job))
        return self._json_response({
            "success": True,
            "message": f"Task '{job.name}' triggered",
        })

    async def _handle_heartbeat_create(self, request) -> Any:
        """POST /api/v1/heartbeats — 创建定时任务（支持自然语言或直接 cron）"""
        if not self._engine or not self._engine._scheduler:
            return self._json_response(
                {"error": "Scheduler not available"}, status=503)
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "Bad Request"}, status=400)

        cron = body.get("cron")
        name = body.get("name")
        agent_id = body.get("agent_id", self._engine.bundle.default_agent if self._engine and self._engine.bundle else "assistant")
        instruction = body.get("instruction", "")

        # 如果传入自然语言文本，尝试解析
        nl_text = body.get("text")
        if nl_text and not cron:
            from scheduler.parse_schedule import parse_schedule
            parsed = parse_schedule(nl_text)
            if not parsed:
                return self._json_response(
                    {"error": "无法从文本中解析定时表达式"}, status=400)
            cron = parsed["cron"]
            name = name or parsed["task_name"]
            instruction = instruction or parsed["instruction"]

        if not cron:
            return self._json_response(
                {"error": "缺少 cron 或 text 参数"}, status=400)
        if not name:
            name = f"task_{uuid4().hex[:6]}"

        from core.models import HeartbeatJobConfig
        config = HeartbeatJobConfig(
            name=name,
            schedule=cron,
            trigger_type="cron",
            agent=agent_id,
            instruction=instruction,
            notify=["log"],
            enabled=True,
        )
        self._engine._scheduler.add_job(config)
        self._engine._scheduler.persist_job(config)

        agent_cfg = (self._engine.bundle.get_agent(agent_id)
                     if self._engine.bundle else None)
        return self._json_response({
            "id": name, "name": name,
            "cron": cron,
            "agent_id": agent_id,
            "agent_name": agent_cfg.name if agent_cfg else agent_id,
            "task_template": instruction,
            "enabled": True,
            "last_run": None, "next_run": None,
        })

    async def _handle_missions(self, request) -> Any:
        """GET /api/v1/missions"""
        if not self._engine or not self._engine._tracer:
            return self._json_response([])
        org_id = self._get_org_id(request)
        try:
            missions_raw = await self._engine._tracer.get_recent_missions(
                limit=int(request.query.get("limit", "20")),
                org_id=org_id,
            )
        except Exception:
            return self._json_response([])
        missions = []
        for m in missions_raw:
            missions.append({
                "id": m.get("mission_id", ""),
                "title": (m.get("instruction", "") or "")[:50],
                "description": m.get("instruction", ""),
                "user_id": "api_client",
                "mode": m.get("mode", "direct"),
                "status": self._map_mission_status(m.get("status", "completed")),
                "involved_agents": m.get("involved_agents") or ([m["agent"]] if m.get("agent") else []),
                "input": m.get("instruction", ""),
                "output": m.get("content_summary", ""),
                "blackboard": {},
                "steps": [],
                "total_tokens": m.get("total_tokens", 0),
                "total_cost": m.get("total_cost", 0.0),
                "duration_ms": int((m.get("total_duration", 0) or 0) * 1000),
                "quality_score": m.get("quality_score"),
                "created_at": m.get("started_at", datetime.now().isoformat()),
                "tags": [],
            })
        return self._json_response(missions)

    async def _handle_mission_detail(self, request) -> Any:
        """GET /api/v1/missions/{mission_id}"""
        mission_id = request.match_info["mission_id"]
        if not self._engine or not self._engine._tracer:
            return self._json_response(
                {"error": "Not Found", "message": "任务未找到"}, status=404)

        try:
            trace = await self._engine._tracer.get_trace(mission_id)
        except Exception:
            trace = []

        if not trace:
            return self._json_response(
                {"error": "Not Found", "message": "任务未找到"}, status=404)

        start_event = next((e for e in trace if e["event_type"] == "start"), None)
        end_event = next((e for e in trace if e["event_type"] == "end"), None)
        step_events = [e for e in trace if e["event_type"] == "step"]

        total_tokens = sum(e.get("total_tokens", 0) for e in step_events)
        total_duration = sum(e.get("duration", 0) for e in step_events)
        total_cost = sum(
            e.get("metadata", {}).get("cost", 0)
            for e in step_events if isinstance(e.get("metadata"), dict)
        )

        instruction = start_event.get("content", "") if start_event else ""
        agent_id = start_event.get("agent_id", "") if start_event else ""
        status_str = end_event["metadata"].get("status", "unknown") if end_event else "running"

        # Build steps
        steps = []
        for i, s in enumerate(step_events):
            meta = s.get("metadata", {}) if isinstance(s.get("metadata"), dict) else {}
            steps.append({
                "id": str(s.get("id", i)),
                "step_number": i + 1,
                "agent_id": s.get("agent_id", ""),
                "agent_name": s.get("agent_id", ""),
                "description": s.get("content", "")[:100],
                "status": "completed",
                "input": "",
                "output": s.get("content", ""),
                "model_used": s.get("model", ""),
                "tokens_used": s.get("total_tokens", 0),
                "duration_ms": int((s.get("duration", 0) or 0) * 1000),
                "quality_score": s.get("quality_score"),
                "quality_decision": s.get("quality_decision", ""),
                "created_at": s.get("timestamp", ""),
            })

        # Content summary from end event
        output = ""
        if end_event:
            meta = end_event.get("metadata", {})
            if isinstance(meta, dict):
                output = meta.get("content_summary", "")

        return self._json_response({
            "id": mission_id,
            "title": instruction[:50],
            "description": instruction,
            "user_id": "api_client",
            "mode": "direct",
            "status": self._map_mission_status(status_str),
            "involved_agents": list({s.get("agent_id", "") for s in step_events if s.get("agent_id")} | ({agent_id} if agent_id else set())),
            "input": instruction,
            "output": output,
            "blackboard": {},
            "steps": steps,
            "total_tokens": end_event.get("total_tokens", total_tokens) if end_event else total_tokens,
            "total_cost": total_cost,
            "duration_ms": int((end_event.get("duration", total_duration) if end_event else total_duration) * 1000),
            "created_at": start_event.get("timestamp", "") if start_event else "",
            "started_at": start_event.get("timestamp", "") if start_event else "",
            "completed_at": end_event.get("timestamp", "") if end_event else None,
            "tags": [],
        })

    @staticmethod
    def _map_mission_status(status: str) -> str:
        mapping = {
            "completed": "completed", "aborted": "failed",
            "failed": "failed", "running": "in_progress",
        }
        return mapping.get(status, "completed")

    def _get_approval_manager(self):
        """延迟初始化 ApprovalManager。"""
        if self._approval_manager is None:
            from core.approval import ApprovalManager
            data_dir = Path("data")
            if self._engine and hasattr(self._engine, 'root_dir'):
                data_dir = self._engine.root_dir / "data"
            self._approval_manager = ApprovalManager(data_dir)
        return self._approval_manager

    def _get_knowledge(self, org_id: str = ""):
        """延迟初始化 KnowledgeBase + KnowledgeMetaStore（按 org_id 隔离）。"""
        # V15: 不同 org 使用不同 collection 和 meta 文件
        cache_key = org_id or "_global_"

        if not hasattr(self, "_knowledge_cache"):
            self._knowledge_cache: dict = {}

        if cache_key in self._knowledge_cache:
            return self._knowledge_cache[cache_key]

        from knowledge.rag import KnowledgeBase
        from knowledge.meta_store import KnowledgeMetaStore

        profile_name = self._engine.profile_name if self._engine else "default"
        chroma_path = str(self._engine.root_dir / "data" / "chroma") if self._engine else "data/chroma"
        data_dir = Path("data")
        if self._engine and hasattr(self._engine, "root_dir"):
            data_dir = self._engine.root_dir / "data"

        if org_id:
            # 组织级知识库：独立 collection 和 meta 文件
            kb = KnowledgeBase(
                profile_name=f"org_{org_id}",
                chroma_path=chroma_path,
            )
            meta = KnowledgeMetaStore(data_dir / f"knowledge_meta_{org_id}.json")
        else:
            kb = KnowledgeBase(
                profile_name=profile_name,
                chroma_path=chroma_path,
            )
            meta = KnowledgeMetaStore(data_dir / "knowledge_meta.json")

        self._knowledge_cache[cache_key] = (kb, meta)
        # 保持向后兼容（旧代码可能直接访问这些属性）
        if not org_id:
            self._knowledge_base = kb
            self._knowledge_meta = meta
        return kb, meta

    async def _handle_approvals(self, request) -> Any:
        """GET /api/v1/approvals — 获取审批请求列表。"""
        mgr = self._get_approval_manager()
        status_filter = request.rel_url.query.get("status", None)
        mission_filter = request.rel_url.query.get("mission_id", None)
        org_id = self._get_org_id(request)

        # 直接使用 org_id 过滤（审批记录已包含 org_id 字段）
        all_requests = mgr.list_requests(
            status=status_filter, mission_id=mission_filter, org_id=org_id,
        )

        return self._json_response([mgr.to_frontend_dict(r) for r in all_requests])

    async def _handle_approval_resolve(self, request) -> Any:
        """POST /api/v1/approvals/{approval_id} — 处理审批决策。"""
        approval_id = request.match_info["approval_id"]
        body = await request.json()
        decision = body.get("decision", "approve")
        comment = body.get("comment", "")

        mgr = self._get_approval_manager()
        resp = mgr.resolve(approval_id, decision, comment)

        if resp is None:
            return self._json_response(
                {"success": False, "message": f"审批请求 {approval_id} 未找到或已处理"},
                status=404,
            )

        # 尝试恢复 DAG 执行
        req = mgr.get_request(approval_id)
        if req:
            engine = mgr.get_engine(req.mission_id)
            if engine:
                try:
                    from core.models import BlackboardState
                    # 获取 blackboard（如果 engine 持有状态则使用它）
                    bb = BlackboardState(
                        mission_id=req.mission_id,
                        goal="",
                        status="executing",
                    )
                    approved = decision in ("approve", "modify")
                    await engine.resume_after_approval(
                        req.node_id, approved, comment, bb,
                    )
                    mgr.unregister_engine(req.mission_id)
                    logger.info("DAG 恢复执行: mission=%s node=%s", req.mission_id, req.node_id)
                except Exception as e:
                    logger.warning("DAG 恢复失败: %s — %s", req.mission_id, e)

        return self._json_response({
            "success": True,
            "message": f"审批已{self._decision_label(decision)}",
            "decision": decision,
        })

    @staticmethod
    def _decision_label(decision: str) -> str:
        return {"approve": "批准", "reject": "拒绝", "modify": "修改后批准"}.get(decision, "处理")

    async def _handle_human_input_submit(self, request) -> Any:
        """POST /api/v1/human-input/{mission_id}/{node_id} — 提交人工输入数据。"""
        mission_id = request.match_info["mission_id"]
        node_id = request.match_info["node_id"]
        body = await request.json()
        user_data = body.get("data", {})

        if not user_data:
            return self._json_response(
                {"success": False, "message": "缺少 data 字段"},
                status=400,
            )

        # 找到 DAG engine 并恢复执行
        mgr = self._get_approval_manager()
        engine = mgr.get_engine(mission_id)
        if not engine:
            return self._json_response(
                {"success": False, "message": f"任务 {mission_id} 的 DAG 引擎未找到"},
                status=404,
            )

        try:
            from core.models import BlackboardState
            bb = BlackboardState(
                mission_id=mission_id,
                goal="",
                status="executing",
            )
            await engine.resume_after_input(node_id, user_data, bb)
            mgr.unregister_engine(mission_id)
            logger.info("人工输入提交成功: mission=%s node=%s", mission_id, node_id)
        except Exception as e:
            logger.warning("人工输入恢复失败: %s — %s", mission_id, e)
            return self._json_response(
                {"success": False, "message": "操作失败，请稍后重试"},
                status=500,
            )

        return self._json_response({
            "success": True,
            "message": "数据已提交，工作流继续执行",
            "node_id": node_id,
        })

    async def _handle_human_input_cancel(self, request) -> Any:
        """POST /api/v1/human-input/{mission_id}/{node_id}/cancel — 取消人工输入，跳过节点并终止任务。"""
        mission_id = request.match_info["mission_id"]
        node_id = request.match_info["node_id"]

        mgr = self._get_approval_manager()
        engine = mgr.get_engine(mission_id)

        # 引擎不存在 = 任务已结束或重启后丢失，取消视为成功
        if engine:
            try:
                from core.dag_engine import NodeStatus
                state = engine._state
                if state:
                    ne = state.node_states.get(node_id)
                    if ne and ne.status == NodeStatus.WAITING:
                        ne.status = NodeStatus.SKIPPED
                        state.active_nodes.discard(node_id)
                        state.status = "completed"
                    mgr.unregister_engine(mission_id)
            except Exception as e:
                logger.warning("人工输入取消失败: %s — %s", mission_id, e)
                return self._json_response(
                    {"success": False, "message": "操作失败，请稍后重试"},
                    status=500,
                )

        logger.info("人工输入已取消: mission=%s node=%s", mission_id, node_id)

        return self._json_response({
            "success": True,
            "message": "已取消，任务因缺少必要信息已停止",
            "node_id": node_id,
        })

    # ── 行业模板 ─────────────────────────────────────────

    def _get_template_loader(self):
        """延迟初始化 TemplateLoader。"""
        if not hasattr(self, '_template_loader') or self._template_loader is None:
            from builder.template_loader import TemplateLoader
            self._template_loader = TemplateLoader()
        return self._template_loader

    async def _handle_templates_list(self, request) -> Any:
        """GET /api/v1/templates — 获取行业模板列表。"""
        loader = self._get_template_loader()
        return self._json_response(loader.list_templates())

    async def _handle_template_detail(self, request) -> Any:
        """GET /api/v1/templates/{template_id} — 获取模板详情。"""
        template_id = request.match_info["template_id"]
        loader = self._get_template_loader()
        detail = loader.get_template_detail(template_id)
        if not detail:
            return self._json_response({"error": f"模板 {template_id} 未找到"}, status=404)
        return self._json_response(detail)

    async def _handle_config_analyze(self, request) -> Any:
        """POST /api/v1/config/analyze — 自然语言配置分析"""
        from core.config_agent import ConfigAgent
        body = await request.json()
        instruction = body.get("instruction", "")
        if not instruction:
            return self._json_response({"error": "缺少 instruction"}, status=400)

        root_dir = self._engine.root_dir if self._engine else Path(".")
        profile_name = self._engine.profile_name if self._engine else "ecommerce"
        profile_path = root_dir / "profiles" / profile_name
        agent = ConfigAgent(profile_path, llm_client=self._engine._llm_client if self._engine else None)
        preview = await agent.analyze(instruction)
        # 分离实际变更和 DAG 预览
        actual_changes = []
        dag_preview = None
        for c in preview.changes:
            if c.change_type == "preview" and c.target_path == ["__dag_preview__"]:
                dag_preview = {
                    "before": str(c.old_value) if c.old_value else None,
                    "after": str(c.new_value) if c.new_value else None,
                }
            else:
                actual_changes.append({
                    "target_file": c.target_file,
                    "target_path": c.target_path,
                    "change_type": c.change_type,
                    "old_value": str(c.old_value)[:200] if c.old_value else None,
                    "new_value": str(c.new_value)[:200] if c.new_value else None,
                    "description": c.description,
                })

        return self._json_response({
            "instruction": preview.instruction,
            "intent": preview.intent,
            "confidence": preview.confidence,
            "changes": actual_changes,
            "dag_preview": dag_preview,
            "warnings": preview.warnings,
        })

    async def _handle_config_apply(self, request) -> Any:
        """POST /api/v1/config/apply — 应用配置变更"""
        from core.config_agent import ConfigAgent, ConfigChangePreview, ConfigChange
        body = await request.json()
        changes_raw = body.get("changes", [])

        root_dir = self._engine.root_dir if self._engine else Path(".")
        profile_name = self._engine.profile_name if self._engine else "ecommerce"
        profile_path = root_dir / "profiles" / profile_name
        agent = ConfigAgent(profile_path)

        # 重建 ConfigChangePreview
        changes = [
            ConfigChange(
                target_file=c.get("target_file", ""),
                target_path=c.get("target_path", []),
                change_type=c.get("change_type", "update"),
                new_value=c.get("new_value"),
                description=c.get("description", ""),
            )
            for c in changes_raw
        ]
        preview = ConfigChangePreview(instruction="", intent="", changes=changes)
        result = await agent.apply(preview)
        return self._json_response({
            "success": result.success,
            "message": result.message,
            "errors": result.errors,
        })

    @staticmethod
    def _meta_to_frontend(entry: dict) -> dict:
        """将内部元数据转换为前端 KnowledgeFile 格式。"""
        return {
            "id": entry["id"],
            "name": entry["name"],
            "file_type": entry.get("file_type", ""),
            "file_size": entry.get("file_size", 0),
            "category": entry.get("category", "custom"),
            "chunk_count": entry.get("chunk_count", 0),
            "index_status": entry.get("index_status", "indexed"),
            "index_error": entry.get("index_error"),
            "created_at": entry.get("created_at", ""),
            "updated_at": entry.get("updated_at", ""),
            "last_indexed_at": entry.get("last_indexed_at"),
            "used_in_missions": entry.get("used_in_missions", 0),
            "position_ids": entry.get("position_ids", []),
            "scope_tags": entry.get("scope_tags", []),
        }

    async def _handle_knowledge(self, request) -> Any:
        """GET /api/v1/knowledge — 列出知识库文件，支持 ?position_id= 过滤。"""
        org_id = self._get_org_id(request)
        _, meta = self._get_knowledge(org_id)
        position_id = request.rel_url.query.get("position_id", "")
        if position_id:
            files = meta.list_for_position(position_id)
        else:
            files = meta.list_all()
        return self._json_response([self._meta_to_frontend(f) for f in files])

    async def _handle_knowledge_stats(self, request) -> Any:
        """GET /api/v1/knowledge/stats — 知识库统计信息。"""
        org_id = self._get_org_id(request)
        _, meta = self._get_knowledge(org_id)
        files = meta.list_all()

        total_files = len(files)
        total_chunks = sum(f.get("chunk_count", 0) for f in files)
        total_size = sum(f.get("file_size", 0) for f in files)

        industry = sum(1 for f in files if f.get("category") == "industry")
        custom = sum(1 for f in files if f.get("category") == "custom")

        indexed = sum(1 for f in files if f.get("index_status") == "indexed")
        progress = round((indexed / total_files * 100) if total_files > 0 else 0)

        last_update = ""
        if files:
            last_update = max(f.get("updated_at", "") for f in files)

        return self._json_response({
            "total_files": total_files,
            "total_chunks": total_chunks,
            "total_size": total_size,
            "last_update": last_update or datetime.now().isoformat(),
            "by_category": {"industry": industry, "custom": custom},
            "index_progress": progress,
        })

    async def _handle_knowledge_delete(self, request) -> Any:
        """DELETE /api/v1/knowledge/{file_id} — 删除一个知识库文件。"""
        file_id = request.match_info.get("file_id", "")
        org_id = self._get_org_id(request)
        kb, meta = self._get_knowledge(org_id)
        entry = meta.get(file_id)

        if not entry:
            return self._json_response(
                {"error": "Not Found", "message": f"File {file_id} not found"},
                status=404,
            )

        # 删除 ChromaDB 中的分块
        stored_path = entry.get("stored_path", "")
        if stored_path:
            kb.delete_source(stored_path)
            # 删除磁盘文件
            try:
                Path(stored_path).unlink(missing_ok=True)
            except Exception as e:
                logger.warning("删除文件失败 %s: %s", stored_path, e)

        meta.remove(file_id)
        return self._json_response({"success": True})

    async def _handle_knowledge_upload(self, request) -> Any:
        """POST /api/v1/knowledge/add — 上传并导入一个知识文件。"""
        try:
            return await self._do_knowledge_upload(request)
        except Exception as e:
            logger.exception("知识库上传异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _do_knowledge_upload(self, request) -> Any:
        logger.info("知识库上传请求开始")
        org_id = self._get_org_id(request)
        kb, meta = self._get_knowledge(org_id)
        if not self._engine:
            return self._json_response(
                {"error": "Service Unavailable", "message": "Engine not initialized"},
                status=503,
            )

        # 解析 multipart
        try:
            reader = await request.multipart()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "请使用 multipart/form-data"},
                status=400,
            )

        # 读取所有 multipart 字段
        file_field = None
        extra_fields: dict[str, str] = {}

        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "file":
                file_field = part
                break  # file 字段后面再继续读取
            else:
                extra_fields[part.name] = (await part.read(decode=True)).decode("utf-8", errors="ignore")

        if not file_field:
            return self._json_response(
                {"error": "Bad Request", "message": "缺少 'file' 字段"},
                status=400,
            )

        field = file_field
        filename = self._sanitize_filename(field.filename or "unknown")
        ext = Path(filename).suffix.lower()

        # 校验文件类型
        from knowledge.ingester import SUPPORTED_EXTENSIONS
        if ext not in SUPPORTED_EXTENSIONS:
            supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
            return self._json_response(
                {"error": "Unsupported file type", "message": f"支持的格式: {supported}"},
                status=415,
            )

        # 保存文件
        upload_dir = self._engine.root_dir / "data" / "knowledge_files"
        upload_dir.mkdir(parents=True, exist_ok=True)

        file_id = uuid4().hex[:12]
        save_path = upload_dir / f"{file_id}{ext}"

        max_size = 50 * 1024 * 1024  # 50 MB
        total_size = 0
        try:
            with open(save_path, "wb") as f:
                while True:
                    chunk = await field.read_chunk(8192)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if total_size > max_size:
                        f.close()
                        save_path.unlink(missing_ok=True)
                        return self._json_response(
                            {"error": "Payload Too Large", "message": "文件超过 50MB 限制"},
                            status=413,
                        )
                    f.write(chunk)
        except Exception as e:
            logger.exception("知识库文件保存失败: path=%s error=%s", save_path, e)
            save_path.unlink(missing_ok=True)
            return self._json_response(
                {"error": "Internal Error", "message": f"文件保存失败: {e}"},
                status=500,
            )

        # 读取 file 之后的其他表单字段
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name != "file":
                extra_fields[part.name] = (await part.read(decode=True)).decode("utf-8", errors="ignore")

        # 解析岗位作用域参数
        import json as _json
        position_ids_raw = extra_fields.get("position_ids", "")
        scope_tags_raw = extra_fields.get("scope_tags", "")
        category = extra_fields.get("category", "custom")

        position_ids: list[str] = []
        scope_tags: list[str] = []
        if position_ids_raw:
            try:
                position_ids = _json.loads(position_ids_raw) if position_ids_raw.startswith("[") else [s.strip() for s in position_ids_raw.split(",") if s.strip()]
            except Exception:
                position_ids = [s.strip() for s in position_ids_raw.split(",") if s.strip()]
        if scope_tags_raw:
            try:
                scope_tags = _json.loads(scope_tags_raw) if scope_tags_raw.startswith("[") else [s.strip() for s in scope_tags_raw.split(",") if s.strip()]
            except Exception:
                scope_tags = [s.strip() for s in scope_tags_raw.split(",") if s.strip()]

        # 导入到 ChromaDB
        logger.info("知识库导入开始: file=%s path=%s", filename, save_path)
        try:
            result = await kb.ingest(str(save_path))
        except Exception as e:
            logger.exception("知识库 ingest 异常: file=%s error=%s", filename, e)
            save_path.unlink(missing_ok=True)
            return self._json_response(
                {"error": {"code": "INGESTION_FAILED", "message": f"文档处理异常: {e}"}},
                status=422,
            )
        logger.info("知识库导入结果: %s", result)

        if result["status"] == "error":
            save_path.unlink(missing_ok=True)
            msg = result.get("message", "文档处理失败")
            return self._json_response(
                {"error": {"code": "INGESTION_FAILED", "message": msg}},
                status=422,
            )

        # 记录元数据（含岗位作用域）
        file_type = ext.lstrip(".")
        entry = meta.add(
            file_id=file_id,
            name=filename,
            file_size=total_size,
            file_type=file_type,
            category=category,
            chunk_count=result.get("chunks_added", 0),
            status="indexed",
            stored_path=str(save_path),
            position_ids=position_ids,
            scope_tags=scope_tags,
        )

        return self._json_response(self._meta_to_frontend(entry))

    # ── 批量上传 + SSE 进度流 ─────────────────────────

    async def _handle_knowledge_batch_upload(self, request) -> Any:
        """POST /api/v1/knowledge/batch-upload — 批量上传，SSE 进度流。"""
        try:
            return await self._do_knowledge_batch_upload(request)
        except Exception as e:
            logger.exception("批量上传顶层异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": f"批量上传失败: {e}"},
                status=500,
            )

    async def _do_knowledge_batch_upload(self, request) -> Any:
        """批量上传实际逻辑。"""
        import json as _json
        import asyncio
        from aiohttp import web

        org_id = self._get_org_id(request)
        kb, meta = self._get_knowledge(org_id)
        if not self._engine:
            return self._json_response(
                {"error": "Service Unavailable", "message": "Engine not initialized"},
                status=503,
            )

        from knowledge.ingester import SUPPORTED_EXTENSIONS

        # ── Phase 1: 读取所有 multipart 字段，存盘 ──
        try:
            reader = await request.multipart()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "请使用 multipart/form-data"},
                status=400,
            )

        saved_files: list[dict] = []  # {file_id, filename, ext, save_path, size}
        extra_fields: dict[str, str] = {}
        upload_dir = self._engine.root_dir / "data" / "knowledge_files"
        upload_dir.mkdir(parents=True, exist_ok=True)
        max_size = 50 * 1024 * 1024

        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "file":
                filename = self._sanitize_filename(part.filename or "unknown")
                ext = Path(filename).suffix.lower()

                # 校验格式
                if ext not in SUPPORTED_EXTENSIONS:
                    saved_files.append({
                        "filename": filename, "error": f"不支持的格式 {ext}",
                    })
                    # drain this part
                    while await part.read_chunk(8192):
                        pass
                    continue

                file_id = uuid4().hex[:12]
                save_path = upload_dir / f"{file_id}{ext}"
                total_size = 0
                save_ok = True

                try:
                    with open(save_path, "wb") as f:
                        while True:
                            chunk = await part.read_chunk(8192)
                            if not chunk:
                                break
                            total_size += len(chunk)
                            if total_size > max_size:
                                f.close()
                                save_path.unlink(missing_ok=True)
                                saved_files.append({
                                    "filename": filename, "error": "文件超过 50MB 限制",
                                })
                                save_ok = False
                                break
                            f.write(chunk)
                except Exception as e:
                    save_path.unlink(missing_ok=True)
                    saved_files.append({"filename": filename, "error": f"保存失败: {e}"})
                    save_ok = False

                if save_ok:
                    saved_files.append({
                        "file_id": file_id, "filename": filename, "ext": ext,
                        "save_path": str(save_path), "size": total_size,
                    })
            else:
                extra_fields[part.name] = (await part.read(decode=True)).decode("utf-8", errors="ignore")

        if not saved_files:
            return self._json_response(
                {"error": "Bad Request", "message": "未收到任何文件"},
                status=400,
            )

        # 解析公共参数
        position_ids_raw = extra_fields.get("position_ids", "")
        scope_tags_raw = extra_fields.get("scope_tags", "")
        category = extra_fields.get("category", "custom")

        position_ids: list[str] = []
        scope_tags: list[str] = []
        if position_ids_raw:
            try:
                position_ids = _json.loads(position_ids_raw) if position_ids_raw.startswith("[") else [s.strip() for s in position_ids_raw.split(",") if s.strip()]
            except Exception:
                position_ids = [s.strip() for s in position_ids_raw.split(",") if s.strip()]
        if scope_tags_raw:
            try:
                scope_tags = _json.loads(scope_tags_raw) if scope_tags_raw.startswith("[") else [s.strip() for s in scope_tags_raw.split(",") if s.strip()]
            except Exception:
                scope_tags = [s.strip() for s in scope_tags_raw.split(",") if s.strip()]

        # ── Phase 2: SSE 流式处理每个文件 ──
        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
                **self._SECURITY_HEADERS,
            },
        )
        await response.prepare(request)

        async def send_event(event: str, data: dict) -> None:
            try:
                payload = f"event: {event}\ndata: {_json.dumps(data, ensure_ascii=False)}\n\n"
                await response.write(payload.encode("utf-8"))
            except Exception:
                pass

        # Keepalive task
        stop_keepalive = asyncio.Event()

        async def keepalive():
            while not stop_keepalive.is_set():
                try:
                    await asyncio.wait_for(stop_keepalive.wait(), timeout=15)
                except asyncio.TimeoutError:
                    try:
                        await response.write(b": keepalive\n\n")
                    except Exception:
                        break

        ka_task = asyncio.create_task(keepalive())

        total_files = len(saved_files)
        success_count = 0
        fail_count = 0
        result_files: list[dict] = []

        try:
            for idx, item in enumerate(saved_files):
                filename = item["filename"]

                # 已经在保存阶段失败的文件
                if "error" in item:
                    await send_event("file_error", {
                        "index": idx, "total": total_files,
                        "filename": filename, "error": item["error"],
                    })
                    fail_count += 1
                    result_files.append({"filename": filename, "status": "error", "error": item["error"]})
                    continue

                file_id = item["file_id"]
                save_path = Path(item["save_path"])

                await send_event("file_start", {
                    "index": idx, "total": total_files,
                    "filename": filename, "size": item["size"],
                })

                # progress callback → SSE
                async def make_cb(i: int, fn: str):
                    def cb(event: str, data: dict):
                        data_with_ctx = {"index": i, "filename": fn, **data}
                        asyncio.get_event_loop().create_task(send_event(event, data_with_ctx))
                    return cb

                progress_cb = await make_cb(idx, filename)

                try:
                    result = await kb.ingest(str(save_path), progress_callback=progress_cb)
                except Exception as e:
                    logger.exception("批量导入 ingest 异常: file=%s error=%s", filename, e)
                    save_path.unlink(missing_ok=True)
                    await send_event("file_error", {
                        "index": idx, "total": total_files,
                        "filename": filename, "error": f"处理异常: {e}",
                    })
                    fail_count += 1
                    result_files.append({"filename": filename, "status": "error", "error": str(e)})
                    continue

                if result["status"] == "error":
                    save_path.unlink(missing_ok=True)
                    msg = result.get("message", "文档处理失败")
                    await send_event("file_error", {
                        "index": idx, "total": total_files,
                        "filename": filename, "error": msg,
                    })
                    fail_count += 1
                    result_files.append({"filename": filename, "status": "error", "error": msg})
                    continue

                # 记录元数据
                file_type = item["ext"].lstrip(".")
                meta.add(
                    file_id=file_id,
                    name=filename,
                    file_size=item["size"],
                    file_type=file_type,
                    category=category,
                    chunk_count=result.get("chunks_added", 0),
                    status="indexed",
                    stored_path=str(save_path),
                    position_ids=position_ids,
                    scope_tags=scope_tags,
                )

                await send_event("file_done", {
                    "index": idx, "total": total_files,
                    "filename": filename,
                    "chunks_added": result.get("chunks_added", 0),
                    "file_id": file_id,
                })
                success_count += 1
                result_files.append({
                    "filename": filename, "status": "success",
                    "file_id": file_id, "chunks_added": result.get("chunks_added", 0),
                })

            # batch done
            await send_event("batch_done", {
                "success": success_count, "failed": fail_count,
                "total": total_files, "files": result_files,
            })

        except Exception as e:
            logger.exception("批量上传流异常: %s", e)
            await send_event("batch_done", {
                "success": success_count, "failed": fail_count + 1,
                "total": total_files, "files": result_files,
                "error": str(e),
            })
        finally:
            stop_keepalive.set()
            ka_task.cancel()

        await response.write_eof()
        return response

    # ── 知识连接器 API ─────────────────────────────────

    def _get_connector_store(self):
        """获取/初始化 ConnectorStore 单例。"""
        if not hasattr(self, "_connector_store"):
            from knowledge.connector_store import ConnectorStore
            db_path = str(self._engine.root_dir / "data" / "memories.db") if self._engine else "data/memories.db"
            self._connector_store = ConnectorStore(db_path)
        return self._connector_store

    def _get_sync_engine(self):
        """获取/初始化 SyncEngine 单例。"""
        if not hasattr(self, "_sync_engine"):
            from knowledge.sync_engine import SyncEngine
            store = self._get_connector_store()
            self._sync_engine = SyncEngine(store)
        return self._sync_engine

    async def _handle_connector_types(self, request) -> Any:
        """GET /api/v1/knowledge/connector-types — 列出所有可用连接器类型。"""
        # 确保连接器已注册（导入触发自动注册）
        try:
            from knowledge.connectors.folder import FolderConnector  # noqa
            from knowledge.connectors.database import DatabaseConnector  # noqa
            from knowledge.connectors.api_connector import ApiConnector  # noqa
            from knowledge.connectors.metric_api import MetricApiConnector  # noqa
            from knowledge.connectors.presets import FeishuConnector, ConfluenceConnector, DingTalkConnector, TencentDocsConnector  # noqa
        except ImportError:
            pass
        from knowledge.connectors.base import registry
        return self._json_response(registry.list_types())

    async def _handle_connectors_list(self, request) -> Any:
        """GET /api/v1/knowledge/connectors — 列出组织下所有连接器。"""
        org_id = self._get_org_id(request)
        store = self._get_connector_store()
        connectors = await store.list_connectors(org_id)

        # 附带同步状态
        result = []
        for cfg in connectors:
            state = await store.get_sync_state(cfg.id)
            item = cfg.to_dict()
            item["sync_state"] = state.to_dict() if state else None
            # 隐藏密码
            if "password" in item.get("config", {}):
                item["config"]["password"] = "***"
            result.append(item)

        return self._json_response(result)

    async def _handle_connector_create(self, request) -> Any:
        """POST /api/v1/knowledge/connectors — 创建新连接器。"""
        org_id = self._get_org_id(request)
        body = await request.json()

        from knowledge.connectors.base import ConnectorConfig
        cfg = ConnectorConfig(
            org_id=org_id,
            connector_type=body.get("connector_type", ""),
            name=body.get("name", ""),
            config=body.get("config", {}),
            field_mapping=body.get("field_mapping", {}),
            sync_strategy=body.get("sync_strategy", "manual"),
            cron_expression=body.get("cron_expression", ""),
            enabled=body.get("enabled", True),
        )

        if not cfg.connector_type or not cfg.name:
            return self._json_response(
                {"error": "Bad Request", "message": "connector_type 和 name 必填"},
                status=400,
            )

        store = self._get_connector_store()
        cfg = await store.create_connector(cfg)

        return self._json_response(cfg.to_dict(), status=201)

    async def _handle_connector_get(self, request) -> Any:
        """GET /api/v1/knowledge/connectors/{cid} — 获取单个连接器详情。"""
        cid = request.match_info["cid"]
        org_id = self._get_org_id(request)
        store = self._get_connector_store()

        cfg = await store.get_connector(cid, org_id)
        if not cfg:
            return self._json_response({"error": "Not Found"}, status=404)

        state = await store.get_sync_state(cid)
        item = cfg.to_dict()
        item["sync_state"] = state.to_dict() if state else None
        if "password" in item.get("config", {}):
            item["config"]["password"] = "***"

        return self._json_response(item)

    async def _handle_connector_update(self, request) -> Any:
        """PUT /api/v1/knowledge/connectors/{cid} — 更新连接器配置。"""
        cid = request.match_info["cid"]
        org_id = self._get_org_id(request)
        store = self._get_connector_store()

        cfg = await store.get_connector(cid, org_id)
        if not cfg:
            return self._json_response({"error": "Not Found"}, status=404)

        body = await request.json()
        if "name" in body:
            cfg.name = body["name"]
        if "config" in body:
            # 保留旧密码（如果前端传回 ***）
            new_config = body["config"]
            if new_config.get("password") == "***" and cfg.config.get("password"):
                new_config["password"] = cfg.config["password"]
            cfg.config = new_config
        if "field_mapping" in body:
            cfg.field_mapping = body["field_mapping"]
        if "sync_strategy" in body:
            cfg.sync_strategy = body["sync_strategy"]
        if "cron_expression" in body:
            cfg.cron_expression = body["cron_expression"]
        if "enabled" in body:
            cfg.enabled = body["enabled"]

        await store.update_connector(cfg)
        return self._json_response(cfg.to_dict())

    async def _handle_connector_delete(self, request) -> Any:
        """DELETE /api/v1/knowledge/connectors/{cid} — 删除连接器。"""
        cid = request.match_info["cid"]
        org_id = self._get_org_id(request)
        store = self._get_connector_store()

        deleted = await store.delete_connector(cid, org_id)
        if not deleted:
            return self._json_response({"error": "Not Found"}, status=404)

        # 同时清理 ChromaDB 中该连接器的知识
        try:
            kb, _ = self._get_knowledge(org_id)
            kb.delete_source(f"connector_{cid}")
        except Exception:
            pass

        return self._json_response({"deleted": True})

    async def _handle_connector_test(self, request) -> Any:
        """POST /api/v1/knowledge/connectors/{cid}/test — 测试连接。"""
        cid = request.match_info["cid"]
        org_id = self._get_org_id(request)
        store = self._get_connector_store()

        # 支持传入临时配置（创建前测试）或使用已保存配置
        body = await request.json() if request.content_length else {}
        config_override = body.get("config")

        if config_override:
            connector_type = body.get("connector_type", "")
        else:
            cfg = await store.get_connector(cid, org_id)
            if not cfg:
                return self._json_response({"error": "Not Found"}, status=404)
            connector_type = cfg.connector_type
            config_override = cfg.config

        from knowledge.connectors.base import registry
        connector = registry.get(connector_type)
        if not connector:
            return self._json_response(
                {"error": "Bad Request", "message": f"连接器类型不存在: {connector_type}"},
                status=400,
            )

        result = await connector.test_connection(config_override)
        return self._json_response({
            "success": result.success,
            "message": result.message,
            "details": result.details,
        })

    async def _handle_connector_sync(self, request) -> Any:
        """POST /api/v1/knowledge/connectors/{cid}/sync — 触发手动同步。"""
        cid = request.match_info["cid"]
        org_id = self._get_org_id(request)

        body = await request.json() if request.content_length else {}
        full_sync = body.get("full_sync", False)

        sync_engine = self._get_sync_engine()

        # 注入 KnowledgeBase
        try:
            kb, _ = self._get_knowledge(org_id)
            sync_engine.set_knowledge_base(kb)
        except Exception:
            pass

        log = await sync_engine.sync_connector(cid, org_id, full_sync=full_sync)
        return self._json_response(log.to_dict())

    async def _handle_connector_schema(self, request) -> Any:
        """GET /api/v1/knowledge/connectors/{cid}/schema — 获取数据源结构。"""
        cid = request.match_info["cid"]
        org_id = self._get_org_id(request)
        store = self._get_connector_store()

        cfg = await store.get_connector(cid, org_id)
        if not cfg:
            return self._json_response({"error": "Not Found"}, status=404)

        from knowledge.connectors.base import registry
        connector = registry.get(cfg.connector_type)
        if not connector:
            return self._json_response({"error": "Connector type not found"}, status=400)

        schema = await connector.fetch_schema(cfg.config)
        return self._json_response({
            "tables": schema.tables,
            "folders": schema.folders,
            "raw": schema.raw,
        })

    async def _handle_connector_test_adhoc(self, request) -> Any:
        """POST /api/v1/knowledge/connectors/test — 临时测试连接（不需要先创建连接器）。"""
        body = await request.json()
        connector_type = body.get("connector_type", "")
        config = body.get("config", {})

        if not connector_type or not config:
            return self._json_response(
                {"error": "Bad Request", "message": "connector_type 和 config 必填"},
                status=400,
            )

        try:
            from knowledge.connectors.folder import FolderConnector  # noqa
            from knowledge.connectors.database import DatabaseConnector  # noqa
            from knowledge.connectors.api_connector import ApiConnector  # noqa
            from knowledge.connectors.presets import FeishuConnector, ConfluenceConnector, DingTalkConnector, TencentDocsConnector  # noqa
        except ImportError:
            pass
        from knowledge.connectors.base import registry
        connector = registry.get(connector_type)
        if not connector:
            return self._json_response(
                {"error": "Bad Request", "message": f"连接器类型不存在: {connector_type}"},
                status=400,
            )

        result = await connector.test_connection(config)
        return self._json_response({
            "success": result.success,
            "message": result.message,
            "details": result.details,
        })

    async def _handle_connector_logs(self, request) -> Any:
        """GET /api/v1/knowledge/connectors/{cid}/logs — 获取同步日志。"""
        cid = request.match_info["cid"]
        store = self._get_connector_store()

        limit = int(request.query.get("limit", "20"))
        logs = await store.get_sync_logs(cid, limit=limit)
        return self._json_response([log.to_dict() for log in logs])

    async def _handle_chat_sessions(self, request) -> Any:
        """GET /api/v1/chat/sessions — 从 conversation_messages 聚合真实会话列表"""
        if not self._engine or not self._engine._memory_store:
            return self._json_response([])
        org_id = self._get_org_id(request)
        try:
            user_id = self._get_user_id(request)
            sessions = await self._engine._memory_store.list_chat_sessions(limit=30, org_id=org_id, user_id=user_id)
        except Exception:
            return self._json_response([])
        return self._json_response(sessions)

    async def _handle_chat_create_session(self, request) -> Any:
        """POST /api/v1/chat/sessions — 创建新的空会话"""
        try:
            body = await request.json()
        except Exception:
            body = {}
        session_id = f"s_{uuid4().hex[:12]}"
        title = body.get("title", "新对话")
        now = datetime.now().isoformat()
        # 持久化空会话记录，带 org_id 隔离
        org_id = self._get_org_id(request)
        user_id = self._get_user_id(request)
        if self._engine and self._engine._memory_store:
            try:
                await self._engine._memory_store.upsert_session_title(
                    session_id, title, user_id, org_id=org_id,
                )
            except Exception:
                pass
        return self._json_response({
            "session_id": session_id,
            "title": title,
            "message_count": 0,
            "last_message_at": now,
        }, status=201)

    async def _handle_chat_delete_session(self, request) -> Any:
        """DELETE /api/v1/chat/sessions/{session_id} — 删除会话及其所有消息"""
        session_id = request.match_info["session_id"]
        if not self._engine or not self._engine._memory_store:
            return self._json_response({"error": "memory store not available"}, status=500)
        org_id = self._get_org_id(request)
        try:
            deleted = await self._engine._memory_store.delete_chat_session(session_id, org_id=org_id)
            return self._json_response({"deleted": deleted})
        except Exception as e:
            logger.exception("删除会话失败: %s", session_id)
            return self._json_response({"error": "操作失败，请稍后重试"}, status=500)

    async def _handle_chat_messages(self, request) -> Any:
        """GET /api/v1/chat/sessions/{session_id}/messages — 加载指定会话的消息"""
        session_id = request.match_info["session_id"]
        if not self._engine or not self._engine._memory_store:
            return self._json_response([])
        org_id = self._get_org_id(request)
        try:
            user_id = self._get_user_id(request)
            rows = await self._engine._memory_store.get_conversation_history(session_id, limit=200, org_id=org_id, user_id=user_id)
        except Exception:
            return self._json_response([])
        messages = []
        for i, row in enumerate(rows):
            messages.append({
                "id": f"{session_id}-{i}",
                "role": row["role"],
                "content": row["content"],
                "agent_id": row.get("agent_id", ""),
                "agent_name": row.get("agent_name", ""),
                "created_at": row.get("created_at", ""),
            })
        return self._json_response(messages)

    async def _handle_session_auto_title(self, request) -> Any:
        """POST /api/v1/chat/sessions/{session_id}/title — LLM 自动生成标题。"""
        session_id = request.match_info["session_id"]
        org_id = self._get_org_id(request)
        store = self._engine._memory_store
        try:
            rows = await store.get_conversation_history(session_id, limit=6, org_id=org_id)
        except Exception:
            rows = []
        if not rows:
            return self._json_response({"title": "新对话"})
        # 取前几条消息拼接，让 LLM 总结标题
        snippets = []
        for r in rows[:6]:
            role = "用户" if r["role"] == "user" else "助手"
            snippets.append(f"{role}: {r['content'][:100]}")
        prompt = "根据以下对话内容，生成一个简短的中文标题（10字以内，不含标点）：\n\n" + "\n".join(snippets)
        # 尝试用 LLM 生成标题
        title = "新对话"
        try:
            from core.llm_client import LLMClient
            llm = LLMClient(self._engine.forge_config)
            result = await llm.chat_completion(
                messages=[{"role": "user", "content": prompt}],
                model=self._engine.forge_config.llm.default_model,
                max_tokens=30,
            )
            generated = result.get("content", "").strip().strip('"').strip("'").strip()
            if generated and len(generated) <= 30:
                title = generated
        except Exception:
            # Fallback: 首条用户消息截断
            for r in rows:
                if r["role"] == "user":
                    title = r["content"][:20].strip() or "新对话"
                    break
        user = request.get("user", {})
        await store.upsert_session_title(session_id, title, user.get("sub", ""), org_id=org_id)
        return self._json_response({"title": title})

    async def _handle_session_rename(self, request) -> Any:
        """PATCH /api/v1/chat/sessions/{session_id}/title — 手动重命名会话。"""
        session_id = request.match_info["session_id"]
        org_id = self._get_org_id(request)
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的请求体"}, status=400
            )
        title = (body.get("title") or "").strip()
        if not title:
            return self._json_response(
                {"error": "Bad Request", "message": "标题不能为空"}, status=400
            )
        store = self._engine._memory_store
        user = request.get("user", {})
        await store.upsert_session_title(session_id, title, user.get("sub", ""), org_id=org_id)
        return self._json_response({"title": title})

    async def _handle_chat_search(self, request) -> Any:
        """GET /api/v1/chat/search?q=keyword — 消息全文搜索。"""
        q = request.query.get("q", "").strip()
        if not q:
            return self._json_response([])
        org_id = self._get_org_id(request)
        store = self._engine._memory_store
        results = await store.search_messages(q, limit=50, org_id=org_id)
        return self._json_response(results)

    # ── 消息反馈（投票） ──────────────────────────────

    async def _handle_message_feedback(self, request) -> Any:
        """POST /api/v1/chat/messages/{message_id}/feedback — 提交/更新消息反馈。"""
        message_id = request.match_info["message_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "Bad Request"}, status=400)
        rating = body.get("rating", "")
        if rating not in ("up", "down"):
            return self._json_response(
                {"error": "Bad Request", "message": "rating must be 'up' or 'down'"}, status=400
            )
        session_id = body.get("session_id", "")
        reason = body.get("reason", "")
        user = request.get("user", {})
        user_id = user.get("sub", "")
        store = self._engine._memory_store
        await store.upsert_message_feedback(session_id, message_id, rating, reason, user_id)

        # V23: 反馈信号 → 影响学习闭环
        if self._engine and self._engine._memory_store:
            try:
                org_id = self._get_org_id(request)

                if rating == "down":
                    # 1. 衰减相关 learned_patterns 的置信度
                    if getattr(self._engine, '_learned_store', None):
                        user_msg = await store.get_message_before(session_id, message_id)
                        if user_msg:
                            pos_data = await store.get_user_position(user_id, org_id) if user_id else None
                            pos_id = pos_data.get("position_id", "") if pos_data else ""
                            await self._engine._learned_store.decay_confidence(
                                user_id=user_id, position_id=pos_id,
                                pattern_key=user_msg[:100], org_id=org_id,
                            )

                    # 2. 降低相关记忆的 importance（防止错误记忆被复用）
                    try:
                        import aiosqlite
                        async with aiosqlite.connect(str(self._engine._data_dir / "memories.db")) as db:
                            await db.execute(
                                """UPDATE memories SET importance = 0.1
                                   WHERE category = 'conversation_outcome'
                                   AND mission_id = ? AND importance > 0.1""",
                                (session_id,),
                            )
                            await db.commit()
                    except Exception:
                        pass

                elif rating == "up":
                    # 1. 正反馈 → 提升相关 learned_pattern 的置信度
                    if getattr(self._engine, '_learned_store', None):
                        user_msg = await store.get_message_before(session_id, message_id)
                        if user_msg:
                            pos_data = await store.get_user_position(user_id, org_id) if user_id else None
                            pos_id = pos_data.get("position_id", "") if pos_data else ""
                            await self._engine._learned_store.boost_confidence(
                                user_id=user_id, position_id=pos_id,
                                pattern_key=user_msg[:100], org_id=org_id,
                            )

                    # 2. 正反馈 → 提升相关记忆的 importance
                    try:
                        import aiosqlite
                        async with aiosqlite.connect(str(self._engine._data_dir / "memories.db")) as db:
                            await db.execute(
                                """UPDATE memories SET importance = MIN(importance + 0.2, 1.0)
                                   WHERE category = 'conversation_outcome'
                                   AND mission_id = ? AND importance < 1.0""",
                                (session_id,),
                            )
                            await db.commit()
                    except Exception:
                        pass

            except Exception as _e:
                logger.debug("反馈信号处理跳过: %s", _e)

        return self._json_response({"ok": True, "message_id": message_id, "rating": rating})

    async def _handle_message_feedback_delete(self, request) -> Any:
        """DELETE /api/v1/chat/messages/{message_id}/feedback — 取消反馈。"""
        message_id = request.match_info["message_id"]
        session_id = request.query.get("session_id", "")
        store = self._engine._memory_store
        await store.delete_message_feedback(session_id, message_id)
        return self._json_response({"ok": True, "message_id": message_id})

    async def _handle_session_feedbacks(self, request) -> Any:
        """GET /api/v1/chat/sessions/{session_id}/feedbacks — 获取会话所有反馈。"""
        session_id = request.match_info["session_id"]
        user_id = self._get_user_id(request)
        store = self._engine._memory_store
        feedbacks = await store.get_session_feedbacks(session_id, user_id=user_id)
        return self._json_response(feedbacks)

    # ── V23: Playbook 经验规则管理 ──────────────────────

    async def _handle_playbook_list(self, request) -> Any:
        """GET /api/v1/playbook/rules — 查看当前岗位的 Playbook 经验规则。"""
        user = request.get("user", {})
        user_id = user.get("sub", "")
        org_id = self._get_org_id(request)
        store = self._engine._memory_store

        # 获取用户岗位 → 用作 agent_id
        agent_id = "assistant"
        try:
            pos = await store.get_user_position(user_id, org_id)
            if pos:
                agent_id = f"position-{pos['position_id']}"
        except Exception:
            pass

        from memory.playbook import PersonalPlaybook
        pb = PersonalPlaybook(agent_id, str(self._engine._data_dir / "memories.db"),
                              user_id=user_id, org_id=org_id)
        rules = await pb.get_all_rules()

        return self._json_response({
            "rules": [
                {
                    "id": r.id,
                    "rule": r.rule,
                    "context": r.context,
                    "confidence": r.confidence,
                    "applied_count": r.applied_count,
                    "success_count": r.success_count,
                    "status": r.status,
                    "created_at": r.created_at,
                    "updated_at": r.updated_at,
                }
                for r in rules
            ],
            "agent_id": agent_id,
        })

    async def _handle_playbook_delete(self, request) -> Any:
        """DELETE /api/v1/playbook/rules/{rule_id} — 删除指定的 Playbook 规则（按用户隔离）。"""
        rule_id = request.match_info["rule_id"]
        user_id = self._get_user_id(request)
        org_id = self._get_org_id(request)
        try:
            import aiosqlite
            db_path = str(self._engine._data_dir / "memories.db")
            async with aiosqlite.connect(db_path) as db:
                # 校验归属后再删除
                sql = "DELETE FROM playbook WHERE id = ?"
                params: list = [rule_id]
                if user_id:
                    sql += " AND user_id = ?"
                    params.append(user_id)
                if org_id:
                    sql += " AND org_id = ?"
                    params.append(org_id)
                cursor = await db.execute(sql, params)
                await db.commit()
                if cursor.rowcount > 0:
                    logger.info("Playbook 规则已删除: %s (user=%s)", rule_id, user_id)
                    return self._json_response({"ok": True, "deleted": rule_id})
                else:
                    return self._json_response({"error": "Not Found"}, status=404)
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    # ── V24: AI 记忆管理 API ──────────────────────────

    async def _handle_memories_list(self, request) -> Any:
        """GET /api/v1/memories — 查看用户的 AI 长期记忆。"""
        user = request.get("user", {})
        user_id = user.get("sub", "")
        org_id = self._get_org_id(request)
        category = request.rel_url.query.get("category", "")  # distilled, conversation_outcome, user_directive, or ""

        try:
            import aiosqlite
            db_path = str(self._engine._data_dir / "memories.db")
            async with aiosqlite.connect(db_path) as db:
                if category:
                    cursor = await db.execute(
                        """SELECT id, content, type, importance, category, source,
                                  importance_label, created_at
                           FROM memories WHERE type = 'long_term' AND org_id = ? AND category = ?
                           ORDER BY importance DESC, created_at DESC LIMIT 50""",
                        (org_id, category),
                    )
                else:
                    cursor = await db.execute(
                        """SELECT id, content, type, importance, category, source,
                                  importance_label, created_at
                           FROM memories WHERE type = 'long_term' AND org_id = ?
                           AND category IN ('distilled', 'conversation_outcome', 'user_directive', 'insight')
                           ORDER BY importance DESC, created_at DESC LIMIT 50""",
                        (org_id,),
                    )
                rows = await cursor.fetchall()

            return self._json_response({
                "memories": [
                    {
                        "id": r[0], "content": r[1], "type": r[2],
                        "importance": r[3], "category": r[4], "source": r[5],
                        "importance_label": r[6], "created_at": r[7],
                    }
                    for r in rows
                ],
            })
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_memory_update(self, request) -> Any:
        """PUT /api/v1/memories/{memory_id} — 编辑记忆内容或重要度。"""
        memory_id = request.match_info["memory_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "Bad Request"}, status=400)

        updates = {}
        if "content" in body:
            updates["content"] = body["content"]
        if "importance" in body:
            updates["importance"] = max(0.0, min(1.0, float(body["importance"])))
        if not updates:
            return self._json_response({"error": "No updates"}, status=400)

        try:
            await self._engine._memory_store.update(memory_id, updates)
            return self._json_response({"ok": True, "updated": memory_id})
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_memory_delete(self, request) -> Any:
        """DELETE /api/v1/memories/{memory_id} — 删除一条记忆。"""
        memory_id = request.match_info["memory_id"]
        try:
            import aiosqlite
            db_path = str(self._engine._data_dir / "memories.db")
            async with aiosqlite.connect(db_path) as db:
                cursor = await db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
                await db.commit()
                if cursor.rowcount > 0:
                    return self._json_response({"ok": True, "deleted": memory_id})
                else:
                    return self._json_response({"error": "Not Found"}, status=404)
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    # ── V21: AI 效能分析 API ──────────────────────────

    async def _handle_analytics_session(self, request) -> Any:
        """GET /api/v1/analytics/session/{session_id} — 会话用量明细。"""
        session_id = request.match_info["session_id"]
        store = self._engine._memory_store
        data = await store.get_session_usage(session_id)
        return self._json_response(data)

    async def _handle_analytics_daily(self, request) -> Any:
        """GET /api/v1/analytics/daily?date=YYYY-MM-DD — 每日用量汇总。"""
        user = request.get("user", {})
        user_id = user.get("sub", "")
        date = request.query.get("date", "")
        store = self._engine._memory_store
        data = await store.get_daily_usage(user_id, date)
        return self._json_response(data)

    async def _handle_analytics_weekly(self, request) -> Any:
        """GET /api/v1/analytics/weekly — 最近7天用量趋势。"""
        user = request.get("user", {})
        user_id = user.get("sub", "")
        store = self._engine._memory_store
        data = await store.get_weekly_usage(user_id)
        return self._json_response(data)

    async def _handle_analytics_quality(self, request) -> Any:
        """GET /api/v1/analytics/quality?days=7 — 质量指标。"""
        user = request.get("user", {})
        user_id = user.get("sub", "")
        days = int(request.query.get("days", "7"))
        store = self._engine._memory_store
        data = await store.get_quality_stats(user_id, days)
        return self._json_response(data)

    async def _handle_analytics_quality_trend(self, request) -> Any:
        """GET /api/v1/analytics/quality/trend?weeks=4 — 质量趋势。"""
        user = request.get("user", {})
        user_id = user.get("sub", "")
        weeks = int(request.query.get("weeks", "4"))
        store = self._engine._memory_store
        data = await store.get_quality_trend(user_id, weeks)
        return self._json_response(data)

    async def _handle_analytics_signal(self, request) -> Any:
        """POST /api/v1/analytics/signal — 前端行为信号。"""
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "Bad Request"}, status=400)
        signal_type = body.get("signal_type", "")
        if signal_type not in ("copy", "download", "regenerate"):
            return self._json_response(
                {"error": "Bad Request", "message": "invalid signal_type"}, status=400
            )
        session_id = body.get("session_id", "")
        message_id = body.get("message_id", "")
        user = request.get("user", {})
        user_id = user.get("sub", "")
        store = self._engine._memory_store
        await store.save_user_signal(session_id, message_id, signal_type, user_id)
        return self._json_response({"ok": True})

    async def _handle_analytics_insights(self, request) -> Any:
        """GET /api/v1/analytics/insights — AI 效能洞察与改进建议。"""
        user = request.get("user", {})
        user_id = user.get("sub", "")
        store = self._engine._memory_store
        quality = await store.get_quality_stats(user_id, 7)
        daily = await store.get_daily_usage(user_id)

        insights = []

        # 知识命中率低 → 建议补充知识库
        if quality["knowledge_hit_rate"] < 0.5 and quality["total_completions"] >= 5:
            insights.append({
                "type": "warning",
                "title": "知识命中率偏低",
                "detail": f"近7天知识命中率 {int(quality['knowledge_hit_rate']*100)}%，"
                          f"建议上传更多相关领域文档到知识库。",
                "action": "upload_knowledge",
            })

        # 负面反馈多 → 提示
        if quality["feedback_down"] > quality["feedback_up"] and quality["feedback_down"] >= 3:
            insights.append({
                "type": "warning",
                "title": "负面反馈较多",
                "detail": f"近7天 {quality['feedback_down']} 条负面反馈 vs {quality['feedback_up']} 条正面，"
                          f"可能需要优化提问方式或补充岗位知识。",
                "action": "review_prompts",
            })

        # 采纳率高 → 正面反馈
        if quality["adoption_rate"] >= 0.6 and quality["total_completions"] >= 10:
            insights.append({
                "type": "success",
                "title": "内容采纳率高",
                "detail": f"近7天内容采纳率 {int(quality['adoption_rate']*100)}%，AI 助手输出质量良好。",
                "action": None,
            })

        # 高消耗能力提示
        by_cap = daily.get("by_capability", {})
        if by_cap:
            total = sum(c.get("tokens", 0) for c in by_cap.values())
            for cap, info in by_cap.items():
                ratio = info["tokens"] / total if total else 0
                if ratio > 0.5 and total > 5000:
                    cap_labels = {
                        "knowledge_retrieval": "知识检索",
                        "content_generation": "内容生成",
                        "data_analysis": "数据分析",
                        "tool_invocation": "工具调用",
                        "chat": "闲聊/澄清",
                    }
                    insights.append({
                        "type": "info",
                        "title": f"{cap_labels.get(cap, cap)}消耗占比 {int(ratio*100)}%",
                        "detail": f"今日 {cap_labels.get(cap, cap)} 消耗了 {info['tokens']} tokens，"
                                  f"占总消耗 {int(ratio*100)}%。",
                        "action": None,
                    })

        # 无数据时给出欢迎提示
        if not insights and quality["total_completions"] < 5:
            insights.append({
                "type": "info",
                "title": "数据积累中",
                "detail": "继续使用 AI 助手，系统将自动分析效能并给出改进建议。",
                "action": None,
            })

        return self._json_response(insights)

    async def _handle_chat_send(self, request) -> Any:
        """POST /api/v1/chat/send"""
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的 JSON 请求体"}, status=400)
        content = body.get("content", "").strip()
        agent_id = body.get("agent_id")
        session_id = body.get("session_id", "")

        # 解析附件
        attachment_ids = body.get("attachments", [])
        attachments = self._resolve_attachments(attachment_ids)

        # content 为空但有附件时也允许发送
        if not content and not attachments:
            return self._json_response(
                {"error": "Bad Request", "message": "content 不能为空"}, status=400)

        auth_user_send = request.get("user") or {}
        real_user_id_send = auth_user_send.get("sub") or body.get("user_id", "api_client")

        msg = self.build_message(
            instruction=content, agent_id=agent_id,
            user_id=real_user_id_send,
            attachments=attachments,
            session_id=session_id,
            org_id=self._get_org_id(request),
        )
        if not self._message_handler:
            return self._json_response(
                {"error": "Service Unavailable", "message": "消息处理器未就绪"}, status=503)
        result = await self._message_handler(msg)

        # 保存对话历史
        chat_org_id = self._get_org_id(request)
        chat_user_id = self._get_user_id(request)
        if session_id and self._engine and self._engine._memory_store:
            try:
                store = self._engine._memory_store
                await store.save_conversation_message(
                    session_id=msg.session_id, role="user", content=content,
                    org_id=chat_org_id, user_id=chat_user_id,
                )
                await store.save_conversation_message(
                    session_id=msg.session_id, role="assistant",
                    content=result.get("content", ""),
                    agent_id=result.get("agent", ""),
                    model_used=result.get("model_used", ""),
                    tokens_used=result.get("tokens_used", 0),
                    org_id=chat_org_id,
                    user_id=chat_user_id,
                )
            except Exception as e:
                logger.warning("保存对话历史失败: %s", e)

        # 任务完成通知
        user = request.get("user", {})
        user_id = user.get("id", "")
        resp_content = result.get("content", "")
        if resp_content.strip():
            short = content[:30] + ("..." if len(content) > 30 else "")
            self._notify(
                type="success", title="任务完成",
                message=f"「{short}」已完成",
                user_id=user_id,
            )

        # Map to ChatMessage format
        now = datetime.now().isoformat()
        return self._json_response({
            "id": f"msg-{uuid4().hex[:8]}",
            "mission_id": result.get("mission_id", ""),
            "role": "agent",
            "agent_id": result.get("agent", ""),
            "agent_name": result.get("agent", ""),
            "content": resp_content,
            "model_used": result.get("model_used", ""),
            "tokens_used": result.get("tokens_used", 0),
            "duration_ms": int((result.get("duration", 0) or 0) * 1000),
            "created_at": now,
        })

    async def _handle_chat_stream(self, request) -> Any:
        """POST /api/v1/chat/stream — SSE 流式聊天"""
        from aiohttp import web

        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的 JSON 请求体"}, status=400)

        content = body.get("content", "").strip()
        agent_id = body.get("agent_id")
        session_id = body.get("session_id", "")
        web_search = bool(body.get("web_search", False))

        # 解析附件
        attachment_ids = body.get("attachments", [])
        attachments = self._resolve_attachments(attachment_ids)

        # content 为空但有附件时也允许发送
        if not content and not attachments:
            return self._json_response(
                {"error": "Bad Request", "message": "content 不能为空"}, status=400)

        if not self._engine:
            return self._json_response(
                {"error": "Service Unavailable", "message": "Engine 未就绪"}, status=503)

        # 从 JWT 认证中获取真实 user_id（岗位上下文查找依赖此字段）
        auth_user = request.get("user") or {}
        real_user_id = auth_user.get("sub") or body.get("user_id", "api_client")

        msg = self.build_message(
            instruction=content, agent_id=agent_id,
            user_id=real_user_id,
            attachments=attachments,
            session_id=session_id,
            org_id=self._get_org_id(request),
        )
        msg.web_search = web_search

        response = web.StreamResponse(
            status=200,
            reason="OK",
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
                # P1 Task 1: SSE 流也需手动添加安全头（prepare 后中间件无法修改）
                **self._SECURITY_HEADERS,
            },
        )
        await response.prepare(request)

        # 收集流式输出的元数据，用于保存对话历史
        final_content = ""
        final_agent_id = ""
        final_agent_name = ""
        final_model = ""
        final_tokens = 0
        # V21: 收集能力分类信号
        _tools_used: list[str] = []
        _rag_hit_count = 0
        _rag_avg_score = 0.0
        _has_reasoning = False

        try:
            # SSE keepalive: 在 async for 等待期间每 15s 发送心跳注释
            keepalive_task = None

            async def _keepalive():
                """定期发送 SSE 注释，防止代理/浏览器因空闲超时断开连接。"""
                try:
                    while True:
                        await asyncio.sleep(15)
                        await response.write(b": keepalive\n\n")
                except (asyncio.CancelledError, ConnectionResetError):
                    pass

            keepalive_task = asyncio.create_task(_keepalive())

            async for event in self._engine.handle_message_stream(msg):
                event_type = event.get("event", "delta")

                # 收集 Agent 回复内容和元数据
                if event_type == "thinking":
                    final_agent_id = event.get("agent_id", "")
                    final_agent_name = event.get("agent_name", "")
                    final_model = event.get("model", "")
                elif event_type == "delta":
                    final_content += event.get("content", "")
                elif event_type == "done":
                    final_agent_id = event.get("agent_id", final_agent_id)
                    final_agent_name = event.get("agent_name", final_agent_name)
                    final_model = event.get("model", final_model)
                    final_tokens = event.get("tokens_used", 0)
                    # V21: 收集 RAG 引用数据
                    citations = event.get("citations", [])
                    if citations:
                        _rag_hit_count = len(citations)
                        _rag_avg_score = sum(c.get("score", 0) for c in citations) / len(citations)
                # V21: 收集工具调用
                elif event_type == "tool_start":
                    tool_name = event.get("tool", "")
                    if tool_name and tool_name not in _tools_used:
                        _tools_used.append(tool_name)
                elif event_type == "reasoning":
                    _has_reasoning = True
                # 多Agent步骤内容也收集
                elif event_type == "step_delta":
                    final_content += event.get("content", "")
                elif event_type == "step_done":
                    final_agent_id = event.get("agent_id", final_agent_id)
                    final_agent_name = event.get("agent_name", final_agent_name)
                elif event_type == "step_tool_start":
                    tool_name = event.get("tool", "")
                    if tool_name and tool_name not in _tools_used:
                        _tools_used.append(tool_name)

                data = json.dumps(event, ensure_ascii=False)
                payload = f"event: {event_type}\ndata: {data}\n\n"
                await response.write(payload.encode("utf-8"))
        except Exception as e:
            logger.exception("Chat stream error: %s", e)
            try:
                error_data = json.dumps({"event": "error", "content": "处理出错，请重试"}, ensure_ascii=False)
                await response.write(f"event: error\ndata: {error_data}\n\n".encode("utf-8"))
            except ConnectionResetError:
                pass  # 客户端已断开，忽略
        finally:
            if keepalive_task:
                keepalive_task.cancel()

        # ── 保存对话历史到数据库 ──
        stream_org_id = self._get_org_id(request)
        stream_user_id = self._get_user_id(request)
        if session_id and self._engine and self._engine._memory_store:
            try:
                store = self._engine._memory_store
                # 保存用户消息
                await store.save_conversation_message(
                    session_id=msg.session_id, role="user", content=content,
                    org_id=stream_org_id, user_id=stream_user_id,
                )
                # 保存 Agent 回复
                if final_content.strip():
                    await store.save_conversation_message(
                        session_id=msg.session_id, role="assistant",
                        content=final_content.strip(),
                        agent_id=final_agent_id,
                        agent_name=final_agent_name,
                        model_used=final_model,
                        tokens_used=final_tokens,
                        org_id=stream_org_id, user_id=stream_user_id,
                    )
            except Exception as e:
                logger.warning("保存对话历史失败: %s", e)

        # ── V23: 跨会话记忆（关联 session+message，支持反馈修正）──
        if final_content.strip() and _tools_used and self._engine and self._engine._memory_store:
            try:
                _mem_summary = f"用户: {content[:80] if content else ''} -> AI 使用 {','.join(_tools_used[:5])} 完成"
                await self._engine._memory_store.store(
                    agent_id=final_agent_id or "_workstation",
                    content=_mem_summary,
                    type="long_term",
                    importance=0.6,
                    mission_id=msg.session_id or "",
                    category="conversation_outcome",
                    source="auto_conversation",
                    importance_label="medium",
                    org_id=stream_org_id,
                )
            except Exception:
                pass

        # ── V24: 对话级语义蒸馏（异步，不阻塞响应）──
        if (final_content.strip() and content and len(content) >= 10
                and len(final_content) >= 50
                and self._engine and self._engine._llm_client):
            try:
                from memory.distiller import MemoryDistiller

                _distiller = MemoryDistiller(
                    self._engine._llm_client,
                    str(self._engine._data_dir / "memories.db"),
                )

                # 获取已有偏好（用于去重）
                _existing_prefs = {}
                _existing_patterns = []
                if getattr(self._engine, '_learned_store', None):
                    pos_data = await self._engine._memory_store.get_user_position(
                        stream_user_id, stream_org_id,
                    ) if stream_user_id else None
                    _pos_id = pos_data.get("position_id", "") if pos_data else ""
                    if _pos_id:
                        _existing_prefs = await self._engine._learned_store.get_param_preferences(
                            stream_user_id, _pos_id, stream_org_id,
                        )
                        _existing_patterns = await self._engine._memory_store.get_user_patterns(
                            stream_user_id, _pos_id,
                        )

                # 异步蒸馏（不等结果）
                asyncio.create_task(_distiller.distill_conversation(
                    user_message=content[:500],
                    assistant_response=final_content[:500],
                    tools_used=_tools_used,
                    agent_id=final_agent_id or "_workstation",
                    user_id=stream_user_id,
                    position_id=_pos_id if '_pos_id' in dir() else "",
                    org_id=stream_org_id,
                    existing_prefs=_existing_prefs,
                    existing_patterns=_existing_patterns,
                ))
            except Exception as _de:
                logger.debug("对话蒸馏启动跳过: %s", _de)

        # ── V21: 保存用量分析 ──
        user = request.get("user", {})
        user_id = user.get("sub", user.get("id", ""))
        if session_id and self._engine and self._engine._memory_store and final_content.strip():
            try:
                # 推断能力类型
                _cap = "chat"
                _knowledge_tools = {"search_knowledge", "web_search", "web_scraper"}
                _data_tools = {"data_analysis", "calculator", "code_executor", "excel_processor", "csv_processor"}
                if _rag_hit_count > 0 or (_knowledge_tools & set(_tools_used)):
                    _cap = "knowledge_retrieval"
                elif _data_tools & set(_tools_used):
                    _cap = "data_analysis"
                elif _tools_used:
                    _cap = "tool_invocation"
                elif len(final_content) > 200:
                    _cap = "content_generation"

                msg_id = f"msg-{session_id[-6:]}-{int(time.time()*1000) % 100000}"
                # 获取岗位 ID
                _pos_id = ""
                if hasattr(msg, 'user_id') and msg.user_id:
                    try:
                        pos_data = await store.get_user_position(msg.user_id, stream_org_id)
                        if pos_data:
                            _pos_id = pos_data.get("position_id", "")
                    except Exception:
                        pass

                await store.save_usage_analytics(
                    session_id=msg.session_id,
                    message_id=msg_id,
                    capability=_cap,
                    tokens_used=final_tokens,
                    tools_used=json.dumps(_tools_used, ensure_ascii=False),
                    rag_hit_count=_rag_hit_count,
                    rag_avg_score=_rag_avg_score,
                    user_id=user_id,
                    position_id=_pos_id,
                )
            except Exception as e:
                logger.warning("保存用量分析失败: %s", e)

        # ── 任务完成/失败通知 ──
        if final_content.strip():
            short = content[:30] + ("..." if len(content) > 30 else "")
            self._notify(
                type="success", title="任务完成",
                message=f"「{short}」已完成",
                user_id=user_id,
            )

        await response.write_eof()
        return response

    def _resolve_attachments(self, file_ids: list[str]) -> list[Attachment]:
        """从 upload store 解析附件 ID 为 Attachment 对象。"""
        attachments = []
        for fid in file_ids:
            entry = self._upload_store.get(fid)
            if not entry:
                continue
            pf = entry["parsed_file"]
            attachments.append(Attachment(
                file_id=pf.file_id,
                filename=pf.filename,
                file_type=pf.file_type,
                mime_type=pf.mime_type,
                size_bytes=pf.size_bytes,
                parsed_text=pf.parsed_text,
                base64_data=pf.base64_data,
                media_type=pf.media_type,
                stored_path=entry.get("path", ""),
            ))
        return attachments

    async def _handle_chat_upload(self, request) -> Any:
        """POST /api/v1/chat/upload — 文件上传（multipart/form-data）"""
        from aiohttp import web

        if not self._file_registry or not self._upload_dir:
            return self._json_response(
                {"error": "Service Unavailable", "message": "文件上传服务未初始化"}, status=503)

        try:
            reader = await request.multipart()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "请使用 multipart/form-data 格式上传"}, status=400)

        field = await reader.next()
        if not field or field.name != "file":
            return self._json_response(
                {"error": "Bad Request", "message": "缺少 file 字段"}, status=400)

        filename = self._sanitize_filename(field.filename or "unknown")

        # 检查文件类型
        if not self._file_registry.is_supported(filename):
            supported = ", ".join(self._file_registry.supported_extensions())
            return self._json_response(
                {"error": "Unsupported Media Type",
                 "message": f"不支持的文件类型。支持: {supported}"}, status=415)

        # 检查大小限制 (取 registry 限制与全局限制的较小值)
        max_size = min(self._file_registry.max_size_for(filename), MAX_UPLOAD_SIZE)

        # 读取文件
        ext = Path(filename).suffix.lower()
        file_id_tmp = uuid4().hex[:12]
        save_path = self._upload_dir / f"{file_id_tmp}{ext}"

        total_size = 0
        try:
            with open(save_path, "wb") as f:
                while True:
                    chunk = await field.read_chunk(8192)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if total_size > max_size:
                        f.close()
                        save_path.unlink(missing_ok=True)
                        return self._json_response(
                            {"error": "Payload Too Large",
                             "message": f"文件过大，限制 {max_size // (1024*1024)}MB"}, status=413)
                    f.write(chunk)
        except Exception as e:
            save_path.unlink(missing_ok=True)
            return self._json_response(
                {"error": "Internal Error", "message": "文件保存失败"}, status=500)

        # 解析文件
        parser = self._file_registry.get_parser(filename)
        if not parser:
            save_path.unlink(missing_ok=True)
            return self._json_response(
                {"error": "Internal Error", "message": "无法找到解析器"}, status=500)

        try:
            parsed = await parser.parse(save_path, filename)
        except Exception as e:
            save_path.unlink(missing_ok=True)
            return self._json_response(
                {"error": "Internal Error", "message": "文件解析失败"}, status=500)

        # 存储到 upload_store
        import time as _time
        expires_at = _time.time() + 3600  # 1 小时 TTL
        self._upload_store[parsed.file_id] = {
            "path": str(save_path),
            "parsed_file": parsed,
            "expires_at": expires_at,
        }

        # 返回元数据
        preview_url = f"/api/v1/chat/uploads/{parsed.file_id}" if parsed.file_type == "image" else None

        return self._json_response({
            "file_id": parsed.file_id,
            "filename": parsed.filename,
            "file_type": parsed.file_type,
            "mime_type": parsed.mime_type,
            "size_bytes": parsed.size_bytes,
            "parsed_text_preview": parsed.parsed_text[:200] if parsed.parsed_text else "",
            "preview_url": preview_url,
        })

    async def _handle_chat_upload_serve(self, request) -> Any:
        """GET /api/v1/chat/uploads/{file_id} — 提供图片预览"""
        from aiohttp import web

        file_id = request.match_info.get("file_id", "")
        entry = self._upload_store.get(file_id)

        if not entry:
            return self._json_response({"error": "Not Found"}, status=404)

        file_path = Path(entry["path"])
        if not file_path.exists():
            return self._json_response({"error": "Not Found"}, status=404)

        parsed = entry["parsed_file"]
        return web.FileResponse(
            file_path,
            headers={"Content-Type": parsed.mime_type},
        )

    async def _cleanup_uploads_loop(self):
        """后台任务: 每 5 分钟清理过期的上传文件。"""
        import time as _time
        while True:
            await asyncio.sleep(300)  # 5 分钟
            try:
                now = _time.time()
                expired_ids = [
                    fid for fid, entry in self._upload_store.items()
                    if entry["expires_at"] < now
                ]
                for fid in expired_ids:
                    entry = self._upload_store.pop(fid, None)
                    if entry:
                        Path(entry["path"]).unlink(missing_ok=True)
                if expired_ids:
                    logger.info("清理 %d 个过期上传文件", len(expired_ids))
                # P1 Task 9: 定期清理 API 限速器过期记录
                self._api_rate_limiter.cleanup()
            except Exception as e:
                logger.warning("上传文件清理异常: %s", e)

    # ── Agent 生成文件下载 ────────────────────────────────

    async def _handle_file_download(self, request) -> Any:
        """
        GET /api/v1/files/download/{filename} — 下载 Agent 生成的文件。

        Agent 通过 file_ops/code_executor 将文件写入 data/outputs/ 目录后，
        用户可通过此端点下载。支持子目录路径，如 pdf/report.pdf。
        """
        from aiohttp import web
        import mimetypes

        filename = request.match_info.get("filename", "")
        if not filename:
            return self._json_response({"error": "Missing filename"}, status=400)

        # 安全检查：防止路径遍历
        file_path = (self._output_dir / filename).resolve()
        if not str(file_path).startswith(str(self._output_dir.resolve())):
            return self._json_response({"error": "Invalid path"}, status=403)

        if not file_path.is_file():
            return self._json_response({"error": f"File not found: {filename}"}, status=404)

        # 推断 MIME 类型
        content_type, _ = mimetypes.guess_type(str(file_path))
        if not content_type:
            content_type = "application/octet-stream"

        logger.info("文件下载: %s (%s)", filename, content_type)

        return web.FileResponse(
            file_path,
            headers={
                "Content-Type": content_type,
                "Content-Disposition": f'attachment; filename="{file_path.name}"',
            },
        )

    async def _handle_file_preview(self, request) -> Any:
        """
        GET /api/v1/files/preview/{filename} — 内联预览 Agent 生成的文件。

        支持:
        - PDF / 图片: 浏览器原生渲染 (Content-Disposition: inline)
        - HTML: 浏览器原生渲染
        - 文本类 (txt/json/yaml/csv/md): 生成带语法高亮的 HTML 页面
        - Office (xlsx/docx/pptx): 后端转 HTML 表格/文档
        - 不支持的类型: 重定向到下载端点
        """
        from aiohttp import web
        import mimetypes

        filename = request.match_info.get("filename", "")
        if not filename:
            return self._json_response({"error": "Missing filename"}, status=400)

        file_path = (self._output_dir / filename).resolve()
        if not str(file_path).startswith(str(self._output_dir.resolve())):
            return self._json_response({"error": "Invalid path"}, status=403)

        if not file_path.is_file():
            return self._json_response({"error": f"File not found: {filename}"}, status=404)

        content_type, _ = mimetypes.guess_type(str(file_path))
        if not content_type:
            content_type = "application/octet-stream"

        ext = file_path.suffix.lower()

        # ── 1) 浏览器原生可渲染: PDF / 图片 / HTML ──
        _NATIVE_INLINE = ("application/pdf", "image/", "text/html")
        if any(content_type.startswith(p) for p in _NATIVE_INLINE):
            logger.info("文件预览(原生): %s (%s)", filename, content_type)
            return web.FileResponse(
                file_path,
                headers={
                    "Content-Type": content_type,
                    "Content-Disposition": f'inline; filename="{file_path.name}"',
                },
            )

        # ── 2) 文本类: 生成带样式的 HTML 预览 ──
        _TEXT_EXTS = {".txt", ".json", ".yaml", ".yml", ".csv", ".md",
                      ".log", ".xml", ".ini", ".toml", ".py", ".js", ".ts"}
        if ext in _TEXT_EXTS:
            try:
                html = await self._preview_text_file(file_path, ext)
                return web.Response(
                    text=html, content_type="text/html",
                    headers={"Content-Disposition": f'inline; filename="{file_path.stem}.html"'},
                )
            except Exception as e:
                logger.warning("文本预览失败: %s — %s", filename, e)
                raise web.HTTPFound(f"/api/v1/files/download/{filename}")

        # ── 3) Office 文件: 后端转 HTML ──
        _OFFICE_EXTS = {".xlsx", ".xls", ".docx", ".pptx"}
        if ext in _OFFICE_EXTS:
            try:
                html = await self._preview_office_file(file_path, ext)
                return web.Response(
                    text=html, content_type="text/html",
                    headers={"Content-Disposition": f'inline; filename="{file_path.stem}.html"'},
                )
            except Exception as e:
                logger.warning("Office预览失败: %s — %s", filename, e)
                raise web.HTTPFound(f"/api/v1/files/download/{filename}")

        # ── 4) 不支持 → 重定向到下载 ──
        raise web.HTTPFound(f"/api/v1/files/download/{filename}")

    # ── 文本文件预览 HTML 生成 ──────────────────────────

    async def _preview_text_file(self, file_path: Path, ext: str) -> str:
        """将文本文件包装成带语法高亮样式的 HTML 页面。"""
        import html as html_mod
        import json as json_mod

        raw = file_path.read_text(encoding="utf-8", errors="replace")

        # Markdown → 渲染为 HTML
        if ext == ".md":
            try:
                import markdown
                body = markdown.markdown(raw, extensions=["tables", "fenced_code"])
            except ImportError:
                body = f"<pre>{html_mod.escape(raw)}</pre>"
            return self._wrap_preview_html(file_path.name, body, extra_css=_MD_CSS)

        # CSV → HTML 表格
        if ext == ".csv":
            import csv
            import io
            reader = csv.reader(io.StringIO(raw))
            rows = list(reader)
            if not rows:
                return self._wrap_preview_html(file_path.name, "<p>空文件</p>")
            table = ['<table class="csv-table">']
            # 首行作为表头
            table.append("<thead><tr>")
            for cell in rows[0]:
                table.append(f"<th>{html_mod.escape(str(cell))}</th>")
            table.append("</tr></thead><tbody>")
            for row in rows[1:]:
                table.append("<tr>")
                for cell in row:
                    table.append(f"<td>{html_mod.escape(str(cell))}</td>")
                table.append("</tr>")
            table.append("</tbody></table>")
            return self._wrap_preview_html(file_path.name, "\n".join(table), extra_css=_TABLE_CSS)

        # JSON → 格式化
        if ext == ".json":
            try:
                obj = json_mod.loads(raw)
                formatted = json_mod.dumps(obj, indent=2, ensure_ascii=False)
                raw = formatted
            except json_mod.JSONDecodeError:
                pass

        # 其他文本 → 带行号的代码块
        lang_map = {
            ".json": "json", ".yaml": "yaml", ".yml": "yaml",
            ".xml": "xml", ".py": "python", ".js": "javascript",
            ".ts": "typescript", ".ini": "ini", ".toml": "toml",
        }
        lang = lang_map.get(ext, "")
        escaped = html_mod.escape(raw)
        lines = escaped.split("\n")
        numbered = []
        for i, line in enumerate(lines, 1):
            numbered.append(
                f'<span class="ln">{i}</span>{line}'
            )
        body = f'<pre class="code-block" data-lang="{lang}">{"chr(10)".join(numbered)}</pre>'
        # 用实际换行而非 chr(10)
        body = f'<pre class="code-block" data-lang="{lang}">' + "\n".join(numbered) + '</pre>'
        return self._wrap_preview_html(file_path.name, body, extra_css=_CODE_CSS)

    # ── Office 文件预览 HTML 生成 ────────────────────────

    async def _preview_office_file(self, file_path: Path, ext: str) -> str:
        """将 Office 文件转换为 HTML 页面。"""
        import html as html_mod

        if ext in (".xlsx", ".xls"):
            return await self._preview_excel(file_path)
        elif ext == ".docx":
            return await self._preview_docx(file_path)
        elif ext == ".pptx":
            return await self._preview_pptx(file_path)
        raise ValueError(f"不支持的 Office 类型: {ext}")

    async def _preview_excel(self, file_path: Path) -> str:
        """Excel → HTML 表格（多 Sheet 支持）。"""
        import html as html_mod
        import openpyxl

        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        parts = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            parts.append(f'<h2 class="sheet-title">{html_mod.escape(sheet_name)}</h2>')
            parts.append('<div class="table-wrap"><table class="csv-table">')
            first_row = True
            for row in ws.iter_rows(values_only=True):
                tag = "th" if first_row else "td"
                parts.append("<tr>")
                for cell in row:
                    val = "" if cell is None else str(cell)
                    parts.append(f"<{tag}>{html_mod.escape(val)}</{tag}>")
                parts.append("</tr>")
                if first_row:
                    first_row = False
            parts.append("</table></div>")
        wb.close()
        return self._wrap_preview_html(file_path.name, "\n".join(parts), extra_css=_TABLE_CSS)

    async def _preview_docx(self, file_path: Path) -> str:
        """Word → HTML（段落 + 表格）。"""
        import html as html_mod
        from docx import Document

        doc = Document(str(file_path))
        parts = []
        for para in doc.paragraphs:
            text = para.text.strip()
            if not text:
                continue
            style = (para.style.name or "").lower()
            if "heading 1" in style:
                parts.append(f"<h1>{html_mod.escape(text)}</h1>")
            elif "heading 2" in style:
                parts.append(f"<h2>{html_mod.escape(text)}</h2>")
            elif "heading 3" in style:
                parts.append(f"<h3>{html_mod.escape(text)}</h3>")
            elif "heading" in style:
                parts.append(f"<h4>{html_mod.escape(text)}</h4>")
            else:
                parts.append(f"<p>{html_mod.escape(text)}</p>")

        # 表格
        for table in doc.tables:
            parts.append('<table class="csv-table">')
            for i, row in enumerate(table.rows):
                tag = "th" if i == 0 else "td"
                parts.append("<tr>")
                for cell in row.cells:
                    parts.append(f"<{tag}>{html_mod.escape(cell.text)}</{tag}>")
                parts.append("</tr>")
            parts.append("</table>")

        return self._wrap_preview_html(file_path.name, "\n".join(parts), extra_css=_MD_CSS + _TABLE_CSS)

    async def _preview_pptx(self, file_path: Path) -> str:
        """PPT → HTML 幻灯片大纲。"""
        import html as html_mod
        from pptx import Presentation

        prs = Presentation(str(file_path))
        parts = []
        for i, slide in enumerate(prs.slides, 1):
            parts.append(f'<div class="slide-card">')
            parts.append(f'<div class="slide-num">Slide {i}</div>')
            texts = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for para in shape.text_frame.paragraphs:
                        t = para.text.strip()
                        if t:
                            texts.append(html_mod.escape(t))
            if texts:
                parts.append(f'<div class="slide-body">{"<br>".join(texts)}</div>')
            else:
                parts.append('<div class="slide-body empty">(无文本内容)</div>')
            parts.append("</div>")

        return self._wrap_preview_html(file_path.name, "\n".join(parts), extra_css=_SLIDE_CSS)

    # ── HTML 预览模板 ────────────────────────────────────

    @staticmethod
    def _wrap_preview_html(title: str, body: str, extra_css: str = "") -> str:
        """将内容包装成完整的 HTML 预览页面。"""
        import html as html_mod
        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html_mod.escape(title)}</title>
<style>
{_BASE_CSS}
{extra_css}
</style>
</head>
<body>
<div class="preview-container">
{body}
</div>
</body>
</html>"""

    async def _handle_quick_commands(self, request) -> Any:
        """GET /api/v1/chat/quick-commands"""
        if not self._engine or not self._engine.bundle:
            return self._json_response([])
        commands = []
        icons = {"ad": "📢", "listing": "📦", "review": "💬",
                 "sales": "📊", "inventory": "📋", "complaint": "😞",
                 "product": "🛍️", "seo": "🔍", "content": "✏️"}
        for w in self._engine.bundle.workflows:
            icon = "⚡"
            for key, emoji in icons.items():
                if key in w.name.lower():
                    icon = emoji
                    break
            commands.append({
                "id": w.name,
                "label": w.trigger or w.name,
                "template": w.trigger or w.name,
                "placeholder": f"运行 {w.name} 工作流...",
                "icon": icon,
                "category": "workflow",
            })
        return self._json_response(commands)

    # ── Builder API Handlers ──────────────────────────────────

    def _require_builder(self):
        """检查 BuilderEngine 是否就绪，返回错误响应或 None。"""
        if not self._builder_engine:
            return self._json_response(
                {"error": "Service Unavailable", "message": "BuilderEngine 未初始化"},
                status=503,
            )
        return None

    def _session_to_dict(self, s) -> dict:
        """将 BuilderSession 对象转为可序列化的 dict。"""
        phase = s.phase.value if hasattr(s.phase, "value") else s.phase
        return {
            "session_id": s.session_id,
            "phase": phase,
            "created_at": getattr(s, "created_at", ""),
            "updated_at": getattr(s, "updated_at", ""),
            "agent_count": len(s.intake_data.roles) if hasattr(s, "intake_data") and s.intake_data else 0,
            "workflow_count": len(s.intake_data.core_workflows) if hasattr(s, "intake_data") and s.intake_data else 0,
        }

    async def _handle_builder_create_session(self, request) -> Any:
        """POST /api/v1/builder/sessions"""
        err = self._require_builder()
        if err:
            return err
        try:
            body = await request.json()
        except Exception:
            body = {}
        user_id = body.get("user_id", "api_client")
        result = await self._builder_engine.create_session(user_id=user_id)
        # result = {session: dict, first_question, ui_type, ui_data}
        return self._json_response({
            "session": result["session"],
            "first_question": result.get("first_question", ""),
            "ui_type": result.get("ui_type", "text"),
            "ui_data": result.get("ui_data", {}),
        }, status=201)

    async def _handle_builder_list_sessions(self, request) -> Any:
        """GET /api/v1/builder/sessions"""
        err = self._require_builder()
        if err:
            return err
        sessions = await self._builder_engine.list_sessions()
        return self._json_response({
            "sessions": [self._session_to_dict(s) for s in sessions],
        })

    async def _handle_builder_get_session(self, request) -> Any:
        """GET /api/v1/builder/sessions/{session_id}"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        session = await self._builder_engine.get_session(sid)
        if not session:
            return self._json_response(
                {"error": "Not Found", "message": f"Session {sid} 不存在"},
                status=404,
            )
        return self._json_response(self._session_to_dict(session))

    async def _handle_builder_intake(self, request) -> Any:
        """POST /api/v1/builder/sessions/{session_id}/intake

        支持两种输入模式:
          - 文本: {"user_input": "xxx"} 或 {"message": "xxx"}
          - 选择: {"selection_type": "industry_select", "selection_data": {...}}
        """
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的 JSON 请求体"},
                status=400,
            )

        selection_type = body.get("selection_type", "")
        selection_data = body.get("selection_data")

        if selection_type and selection_data is not None:
            # 结构化选择模式
            try:
                result = await self._builder_engine.intake_chat(
                    sid,
                    selection_type=selection_type,
                    selection_data=selection_data,
                )
                return self._json_response(result)
            except ValueError as e:
                return self._json_response(
                    {"error": "Not Found", "message": "资源不存在"},
                    status=404,
                )
        else:
            # 文本模式（兼容 user_input 和 message 字段名）
            user_input = (body.get("user_input") or body.get("message", "")).strip()
            if not user_input:
                return self._json_response(
                    {"error": "Bad Request", "message": "user_input 不能为空"},
                    status=400,
                )
            try:
                result = await self._builder_engine.intake_chat(sid, user_input=user_input)
                return self._json_response(result)
            except ValueError as e:
                return self._json_response(
                    {"error": "Not Found", "message": "资源不存在"},
                    status=404,
                )

    async def _handle_builder_intake_docs(self, request) -> Any:
        """POST /api/v1/builder/sessions/{session_id}/intake/docs"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的 JSON 请求体"},
                status=400,
            )
        docs = body.get("documents", [])
        if not docs:
            return self._json_response(
                {"error": "Bad Request", "message": "documents 列表不能为空"},
                status=400,
            )
        try:
            result = await self._builder_engine.intake_docs(sid, docs)
            return self._json_response(result)
        except ValueError as e:
            return self._json_response(
                {"error": "Not Found", "message": "资源不存在"},
                status=404,
            )

    async def _handle_builder_intake_status(self, request) -> Any:
        """GET /api/v1/builder/sessions/{session_id}/intake/status"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        try:
            result = await self._builder_engine.intake_status(sid)
            return self._json_response(result)
        except ValueError as e:
            return self._json_response(
                {"error": "Not Found", "message": "资源不存在"},
                status=404,
            )

    async def _handle_builder_generate(self, request) -> Any:
        """POST /api/v1/builder/sessions/{session_id}/generate — 异步启动生成"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        try:
            status = await self._builder_engine.start_generation(sid)
            return self._json_response(status, status=202)
        except ValueError as e:
            return self._json_response(
                {"error": "Bad Request", "message": str(e)},
                status=400,
            )
        except Exception as e:
            logger.exception("Profile generation start failed for session %s", sid)
            return self._json_response(
                {"error": "Internal Server Error", "message": "启动生成失败"},
                status=500,
            )

    async def _handle_builder_generate_status(self, request) -> Any:
        """GET /api/v1/builder/sessions/{session_id}/generate/status"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        status = self._builder_engine.get_generation_status(sid)
        if not status:
            return self._json_response(
                {"error": "Not Found", "message": "没有生成任务"},
                status=404,
            )
        return self._json_response(status)

    async def _handle_builder_preview(self, request) -> Any:
        """GET /api/v1/builder/sessions/{session_id}/preview"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        try:
            session = await self._builder_engine.get_session(sid)
            if not session:
                return self._json_response(
                    {"error": "Not Found", "message": "会话不存在"},
                    status=404,
                )
            gp = session.generated_profile
            if not gp:
                return self._json_response(
                    {"error": "Not Found", "message": "尚未生成 Profile"},
                    status=404,
                )
            # 获取校验结果
            issues = []
            if hasattr(self._builder_engine, "_validator") and self._builder_engine._validator:
                issues = self._builder_engine._validator.validate(gp)
            return self._json_response({
                "profile_yaml": gp.profile_yaml or "",
                "squads_yaml": gp.squads_yaml or "",
                "agents": gp.agents or {},
                "workflows": gp.workflows or {},
                "heartbeats_yaml": gp.heartbeats_yaml or "",
                "guardrails_yaml": gp.guardrails_yaml or "",
                "knowledge_docs": gp.knowledge_docs or [],
                "validation_issues": issues,
            })
        except Exception as e:
            logger.exception("Preview failed for session %s", sid)
            return self._json_response(
                {"error": "Internal Server Error", "message": str(e)},
                status=500,
            )

    async def _handle_builder_update_agent(self, request) -> Any:
        """PUT /api/v1/builder/sessions/{session_id}/profile/agents/{agent_id}"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        agent_id = request.match_info["agent_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的 JSON 请求体"},
                status=400,
            )
        yaml_content = body.get("yaml", "")
        if not yaml_content:
            return self._json_response(
                {"error": "Bad Request", "message": "yaml 内容不能为空"},
                status=400,
            )
        try:
            result = await self._builder_engine.update_agent(sid, agent_id, yaml_content)
            return self._json_response(result)
        except ValueError as e:
            return self._json_response(
                {"error": "Not Found", "message": "资源不存在"},
                status=404,
            )

    async def _handle_builder_regenerate_agent(self, request) -> Any:
        """POST /api/v1/builder/sessions/{session_id}/profile/agents/{agent_id}/regenerate"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        agent_id = request.match_info["agent_id"]
        try:
            body = await request.json()
        except Exception:
            body = {}
        instruction = body.get("instruction", "")
        try:
            result = await self._builder_engine.regenerate_agent(sid, agent_id, instruction)
            return self._json_response(result)
        except ValueError as e:
            return self._json_response(
                {"error": "Not Found", "message": "资源不存在"},
                status=404,
            )
        except Exception as e:
            logger.exception("Agent 重新生成失败: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _handle_builder_calibrate(self, request) -> Any:
        """POST /api/v1/builder/sessions/{session_id}/calibrate"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response(
                {"error": "Bad Request", "message": "无效的 JSON 请求体"},
                status=400,
            )
        raw_cases = body.get("cases", [])
        if not raw_cases:
            return self._json_response(
                {"error": "Bad Request", "message": "cases 列表不能为空"},
                status=400,
            )
        # ── 将 raw dicts 转为 CalibrationCase 对象 ──
        from builder.models import CalibrationCase
        cases = []
        for c in raw_cases:
            if not isinstance(c, dict):
                continue
            cases.append(CalibrationCase(
                instruction=c.get("instruction", ""),
                expected_behavior=c.get("expected_behavior", ""),
                expected_output_keywords=c.get("expected_output_keywords", []),
                actual_result=c.get("actual_result", ""),
                score=c.get("score", 0.0),
                feedback=c.get("feedback", ""),
                adjustments=c.get("adjustments", []),
            ))
        if not cases:
            return self._json_response(
                {"error": "Bad Request", "message": "cases 列表不能为空"},
                status=400,
            )
        try:
            session, report = await self._builder_engine.calibrate(sid, cases)
            return self._json_response({
                "session": {
                    "session_id": session.session_id,
                    "phase": session.phase.value if hasattr(session.phase, "value") else str(session.phase),
                    "created_at": session.created_at,
                    "updated_at": session.updated_at,
                    "agent_count": len(session.generated_profile.agents) if session.generated_profile else 0,
                    "workflow_count": len(session.generated_profile.workflows) if session.generated_profile else 0,
                },
                "report": report,
            })
        except ValueError as e:
            return self._json_response(
                {"error": "Bad Request", "message": str(e)},
                status=400,
            )
        except Exception as e:
            logger.exception("Calibration failed for session %s", sid)
            return self._json_response(
                {"error": "Internal Server Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _handle_builder_calibrate_suggestions(self, request) -> Any:
        """GET /api/v1/builder/sessions/{session_id}/calibrate/suggestions"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        try:
            cases = await self._builder_engine.get_suggested_cases(sid)
            return self._json_response({"cases": cases})
        except ValueError as e:
            return self._json_response(
                {"error": "Not Found", "message": str(e)},
                status=404,
            )
        except Exception as e:
            logger.exception("Failed to generate suggested cases: %s", sid)
            return self._json_response(
                {"error": "Internal Error", "message": "生成建议用例失败"},
                status=500,
            )

    async def _handle_builder_calibrate_results(self, request) -> Any:
        """GET /api/v1/builder/sessions/{session_id}/calibrate/results"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        try:
            result = await self._builder_engine.get_calibration_results(sid)
            return self._json_response(result)
        except ValueError as e:
            return self._json_response(
                {"error": "Not Found", "message": "资源不存在"},
                status=404,
            )

    async def _handle_builder_finalize(self, request) -> Any:
        """POST /api/v1/builder/sessions/{session_id}/finalize"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        try:
            output_path, summary = await self._builder_engine.finalize(sid)
            return self._json_response({"output_path": output_path, "summary": summary})
        except ValueError as e:
            return self._json_response(
                {"error": "Bad Request", "message": str(e)},
                status=400,
            )
        except Exception as e:
            logger.exception("Finalize failed for session %s", sid)
            return self._json_response(
                {"error": "Internal Server Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _handle_builder_deploy(self, request) -> Any:
        """POST /api/v1/builder/sessions/{session_id}/deploy"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        org_id = self._get_org_id(request)
        try:
            result = await self._builder_engine.deploy(sid, org_id=org_id)
            return self._json_response(result)
        except ValueError as e:
            return self._json_response(
                {"error": "Bad Request", "message": str(e)},
                status=400,
            )
        except Exception as e:
            logger.exception("Deploy failed for session %s", sid)
            return self._json_response(
                {"error": "Internal Server Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _handle_builder_export(self, request) -> Any:
        """GET /api/v1/builder/sessions/{session_id}/export"""
        err = self._require_builder()
        if err:
            return err
        sid = request.match_info["session_id"]
        export_format = request.query.get("format", "zip")
        try:
            result = await self._builder_engine.export(sid, fmt=export_format)
            if export_format == "zip" and isinstance(result, bytes):
                from aiohttp import web
                return web.Response(
                    body=result,
                    content_type="application/zip",
                    headers={
                        "Content-Disposition": f'attachment; filename="profile_{sid}.zip"',
                    },
                )
            return self._json_response(result)
        except ValueError as e:
            return self._json_response(
                {"error": "Not Found", "message": "资源不存在"},
                status=404,
            )

    # ── V4: Soul Evolution Endpoints ─────────────────────

    async def _handle_soul_suggestions(self, request):
        """GET /api/v1/soul/suggestions — 获取 Soul 演化建议"""
        agent_id = request.query.get("agent_id")
        org_id = self._get_org_id(request)
        try:
            from core.soul_evolution import SoulEvolutionEngine
            db_path = str(self._engine._data_dir / "memories.db")
            evolution = SoulEvolutionEngine(self._engine._llm_client, db_path, org_id=org_id)
            suggestions = await evolution.get_pending_suggestions(agent_id)
            return self._json_response({"suggestions": suggestions})
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _handle_soul_suggestion_resolve(self, request):
        """POST /api/v1/soul/suggestions/{suggestion_id} — 处理建议"""
        suggestion_id = request.match_info["suggestion_id"]
        try:
            body = await request.json()
        except Exception:
            body = {}

        action = body.get("action", "accept")  # accept / ignore / modify
        modification = body.get("modification")
        org_id = self._get_org_id(request)

        try:
            from core.soul_evolution import SoulEvolutionEngine
            db_path = str(self._engine._data_dir / "memories.db")
            evolution = SoulEvolutionEngine(self._engine._llm_client, db_path, org_id=org_id)
            if action == "ignore":
                await evolution.ignore_suggestion(suggestion_id)
            else:
                await evolution.accept_suggestion(suggestion_id, modification)
            return self._json_response({"ok": True, "action": action})
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    # ── V4: Skill Discovery Endpoints ────────────────────

    async def _handle_skill_suggestions(self, request):
        """GET /api/v1/skills/suggestions — 获取技能发现建议"""
        org_id = self._get_org_id(request)
        try:
            from core.skill_discovery import SkillDiscovery
            db_path = str(self._engine._data_dir / "memories.db")
            discovery = SkillDiscovery(self._engine._llm_client, db_path, org_id=org_id)
            suggestions = await discovery.get_pending_suggestions()
            return self._json_response({"suggestions": suggestions})
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _handle_skill_suggestion_resolve(self, request):
        """POST /api/v1/skills/suggestions/{suggestion_id} — 处理技能建议"""
        suggestion_id = request.match_info["suggestion_id"]
        try:
            body = await request.json()
        except Exception:
            body = {}

        action = body.get("action", "accept")
        org_id = self._get_org_id(request)

        try:
            from core.skill_discovery import SkillDiscovery
            db_path = str(self._engine._data_dir / "memories.db")
            discovery = SkillDiscovery(self._engine._llm_client, db_path, org_id=org_id)
            if action == "ignore":
                await discovery.ignore_suggestion(suggestion_id)
            else:
                skills_dir = body.get("skills_dir")
                await discovery.accept_suggestion(suggestion_id, skills_dir)
            return self._json_response({"ok": True, "action": action})
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    # ── V4: Learning Endpoints ───────────────────────────

    async def _handle_learning_overview(self, request):
        """GET /api/v1/learning/overview — 学习数据概览"""
        org_id = self._get_org_id(request)
        try:
            db_path = str(self._engine._data_dir / "memories.db")
            from observability.learning_stats import LearningStatsProvider
            provider = LearningStatsProvider(db_path, org_id=org_id)
            overview = await provider.get_overview()
            return self._json_response(overview)
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _handle_learning_agent(self, request):
        """GET /api/v1/learning/agent/{agent_id} — Agent 成长数据"""
        agent_id = request.match_info["agent_id"]
        org_id = self._get_org_id(request)
        try:
            db_path = str(self._engine._data_dir / "memories.db")
            from observability.learning_stats import LearningStatsProvider
            provider = LearningStatsProvider(db_path, org_id=org_id)
            data = await provider.get_agent_growth(agent_id)
            return self._json_response(data)
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    # ── V5: Collaboration Endpoints ──────────────────────

    def _get_collaboration_analyzer(self, agent_ids: list[str] | None = None):
        from observability.collaboration import CollaborationAnalyzer
        db_path = str(self._engine._data_dir / "memories.db")
        return CollaborationAnalyzer(db_path, agent_ids=agent_ids)

    async def _get_org_agent_ids(self, request) -> list[str] | None:
        """获取当前 org 的 agent_ids（用于 collaboration 等查询过滤）。"""
        org_id = self._get_org_id(request)
        if not org_id:
            return None
        bundle = await self._engine.get_org_bundle(org_id)
        if not bundle:
            return []
        return [a.agent_id for a in bundle.agents]

    async def _handle_collaboration_matrix(self, request):
        """GET /api/v1/collaboration/matrix（V15: org_id 隔离）"""
        try:
            days = int(request.query.get("days", "30"))
            agent_ids = await self._get_org_agent_ids(request)
            if agent_ids is not None and len(agent_ids) == 0:
                return self._json_response({"agents": [], "matrix": []})
            analyzer = self._get_collaboration_analyzer(agent_ids=agent_ids)
            data = await analyzer.get_collaboration_matrix(days)
            return self._json_response(data)
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _handle_collaboration_quality(self, request):
        """GET /api/v1/collaboration/quality（V15: org_id 隔离）"""
        try:
            days = int(request.query.get("days", "30"))
            agent_ids = await self._get_org_agent_ids(request)
            if agent_ids is not None and len(agent_ids) == 0:
                return self._json_response([])
            analyzer = self._get_collaboration_analyzer(agent_ids=agent_ids)
            data = await analyzer.get_collaboration_quality(days)
            return self._json_response(data)
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _handle_collaboration_bottlenecks(self, request):
        """GET /api/v1/collaboration/bottlenecks（V15: org_id 隔离）"""
        try:
            days = int(request.query.get("days", "30"))
            agent_ids = await self._get_org_agent_ids(request)
            if agent_ids is not None and len(agent_ids) == 0:
                return self._json_response([])
            analyzer = self._get_collaboration_analyzer(agent_ids=agent_ids)
            data = await analyzer.get_bottleneck_agents(days)
            return self._json_response(data)
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    async def _handle_collaboration_suggestions(self, request):
        """GET /api/v1/collaboration/suggestions（V15: org_id 隔离）"""
        try:
            days = int(request.query.get("days", "30"))
            agent_ids = await self._get_org_agent_ids(request)
            if agent_ids is not None and len(agent_ids) == 0:
                return self._json_response([])
            analyzer = self._get_collaboration_analyzer(agent_ids=agent_ids)
            data = await analyzer.get_optimization_suggestions(days)
            return self._json_response(data)
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"},
                status=500,
            )

    # ── Marketplace Handlers ─────────────────────────────

    async def _get_marketplace(self, org_id: str = ""):
        """获取 MarketplaceService 实例（V15: 支持 org_id 隔离）。"""
        if not self._engine:
            return None
        mkt = await self._engine.get_marketplace()
        if mkt and org_id:
            mkt.org_id = org_id
        return mkt

    async def _refresh_mcp_bridge(self, mkt=None):
        """后台刷新 MCPBridge 连接（fire-and-forget）。"""
        try:
            if not self._engine or not self._engine._tool_provider:
                return
            if mkt is None:
                mkt = await self._get_marketplace()
            if not mkt:
                return
            bridge = self._engine._tool_provider.mcp_bridge
            installed = await mkt.get_installed_servers()
            srv_configs = [
                {"name": s["name"], "command": s["command"], "args": s["args"]}
                for s in installed if s.get("enabled")
            ]
            bridge.update_servers(srv_configs)
            await bridge.reconnect()
            logger.info("MCPBridge 后台刷新完成: %d 个服务器", len(srv_configs))
        except Exception as e:
            logger.warning("MCPBridge 后台刷新跳过: %s", e)

    async def _handle_marketplace_builtin(self, request) -> Any:
        """GET /api/v1/marketplace/builtin — 返回内置工具列表。

        Query params:
            category: 过滤分类 (document/image/audio/web/system/data/developer)
            show_hidden: 1 = 显示隐藏工具（默认不显示）
        """
        try:
            mkt = await self._get_marketplace()
            if not mkt:
                return self._json_response([])
            category = request.rel_url.query.get("category")
            show_hidden = request.rel_url.query.get("show_hidden", "0") == "1"
            tools = mkt.get_builtin_tools(category=category, show_hidden=show_hidden)
            return self._json_response(tools)
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"}, status=500
            )

    async def _handle_marketplace_installed(self, request) -> Any:
        """GET /api/v1/marketplace/installed — 返回已安装的 MCP servers。"""
        try:
            org_id = self._get_org_id(request)
            mkt = await self._get_marketplace(org_id)
            if not mkt:
                return self._json_response([])
            servers = await mkt.get_installed_servers()
            return self._json_response(servers)
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"}, status=500
            )

    async def _handle_marketplace_search(self, request) -> Any:
        """GET /api/v1/marketplace/search?q=xxx&limit=10 — 搜索 MCP Registry。"""
        try:
            q = request.rel_url.query.get("q", "").strip()
            if not q:
                return self._json_response(
                    {"error": "Bad Request", "message": "搜索关键词不能为空"},
                    status=400,
                )
            limit = min(int(request.rel_url.query.get("limit", "10")), 20)
            mkt = await self._get_marketplace()
            if not mkt:
                return self._json_response([])
            results = await mkt.search_registry(q, limit=limit)
            return self._json_response(results)
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"}, status=500
            )

    async def _handle_marketplace_audit(self, request) -> Any:
        """POST /api/v1/marketplace/audit — 安全审查。"""
        try:
            body = await request.json()
            name = body.get("name", "")
            package = body.get("package", {})
            if not package.get("identifier"):
                return self._json_response(
                    {"error": "Bad Request", "message": "缺少包标识符"},
                    status=400,
                )
            mkt = await self._get_marketplace()
            if not mkt:
                return self._json_response(
                    {"error": "Service Unavailable"}, status=503
                )
            report = mkt.audit_security(name, package)
            return self._json_response(report.to_dict())
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"}, status=500
            )

    async def _handle_marketplace_install(self, request) -> Any:
        """POST /api/v1/marketplace/install — 安装 MCP Server。"""
        try:
            body = await request.json()
            server = body.get("server", {})
            package_index = body.get("package_index", 0)
            if not server.get("name") and not server.get("packages"):
                return self._json_response(
                    {"error": "Bad Request", "message": "缺少工具信息"},
                    status=400,
                )
            org_id = self._get_org_id(request)
            mkt = await self._get_marketplace(org_id)
            if not mkt:
                return self._json_response(
                    {"error": "Service Unavailable"}, status=503
                )
            record = await mkt.install_server(server, package_index)

            # 后台刷新 MCPBridge（不阻塞响应）
            asyncio.ensure_future(self._refresh_mcp_bridge(mkt))

            return self._json_response({"success": True, "record": record})
        except ValueError as e:
            return self._json_response(
                {"error": "Bad Request", "message": str(e)}, status=400
            )
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"}, status=500
            )

    async def _handle_marketplace_toggle(self, request) -> Any:
        """POST /api/v1/marketplace/{server_id}/toggle — 启用/禁用。"""
        try:
            server_id = request.match_info["server_id"]
            body = await request.json()
            enabled = body.get("enabled", True)
            org_id = self._get_org_id(request)
            mkt = await self._get_marketplace(org_id)
            if not mkt:
                return self._json_response(
                    {"error": "Service Unavailable"}, status=503
                )
            ok = await mkt.toggle_server(server_id, enabled)
            if not ok:
                return self._json_response(
                    {"error": "Not Found", "message": "未找到该工具"}, status=404
                )

            asyncio.ensure_future(self._refresh_mcp_bridge(mkt))
            return self._json_response({"success": True})
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"}, status=500
            )

    async def _handle_marketplace_uninstall(self, request) -> Any:
        """DELETE /api/v1/marketplace/{server_id} — 卸载。"""
        try:
            server_id = request.match_info["server_id"]
            org_id = self._get_org_id(request)
            mkt = await self._get_marketplace(org_id)
            if not mkt:
                return self._json_response(
                    {"error": "Service Unavailable"}, status=503
                )
            ok = await mkt.uninstall_server(server_id)
            if not ok:
                return self._json_response(
                    {"error": "Not Found", "message": "未找到该工具"}, status=404
                )

            asyncio.ensure_future(self._refresh_mcp_bridge(mkt))
            return self._json_response({"success": True})
        except Exception as e:
            logger.exception("API 请求处理异常: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "操作失败，请稍后重试"}, status=500
            )

    # ── V9: 线索收集 ──────────────────────────────────────

    async def _handle_lead_submit(self, request) -> Any:
        """POST /api/v1/leads — 公开端点，接收营销页线索表单"""
        try:
            body = await request.json()
            name = (body.get("name") or "").strip()
            phone = (body.get("phone") or "").strip()
            email = (body.get("email") or "").strip()
            company = (body.get("company") or "").strip()
            industry = (body.get("industry") or "").strip()
            sub_industry = (body.get("sub_industry") or "").strip()

            if not name:
                return self._json_response(
                    {"error": "Validation Error", "message": "姓名不能为空"}, status=400
                )
            if not phone and not email:
                return self._json_response(
                    {"error": "Validation Error", "message": "请至少填写手机号或邮箱"}, status=400
                )
            if phone and (not phone.isdigit() or len(phone) != 11):
                return self._json_response(
                    {"error": "Validation Error", "message": "请输入 11 位手机号"}, status=400
                )

            store = self._engine._memory_store if self._engine else None
            if not store:
                return self._json_response(
                    {"error": "Internal Error", "message": "服务暂不可用"}, status=503
                )

            lead_id = str(uuid4())
            async with store._connect() as db:
                await db.execute(
                    """INSERT INTO leads (id, name, email, phone, company, industry, sub_industry, source, status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 'landing_page', 'new', datetime('now'))""",
                    (lead_id, name, email, phone, company, industry, sub_industry),
                )
                await db.commit()

            logger.info("新线索提交: name=%s, phone=%s, company=%s", name, phone[:3] + "****" + phone[-4:] if len(phone) >= 7 else phone, company)
            return self._json_response({"success": True, "id": lead_id})
        except Exception as e:
            logger.exception("线索提交失败: %s", e)
            return self._json_response(
                {"error": "Internal Error", "message": "提交失败，请稍后重试"}, status=500
            )

    # ══════════════════════════════════════════════════════
    # V14: 组织管理 API
    # ══════════════════════════════════════════════════════

    async def _handle_org_current(self, request) -> Any:
        """GET /api/v1/orgs/current — 获取当前用户所属组织信息。"""
        org_id = self._get_org_id(request)
        if not org_id:
            return self._json_response({"error": "未加入组织"}, status=404)
        store = self._engine._memory_store
        org = await store.get_organization(org_id)
        if not org:
            return self._json_response({"error": "组织不存在"}, status=404)
        return self._json_response(org)

    async def _handle_org_update(self, request) -> Any:
        """PUT /api/v1/orgs/current — 更新组织信息（owner only）。"""
        denied = self._require_org_owner(request)
        if denied:
            return denied
        org_id = self._get_org_id(request)
        if not org_id:
            return self._json_response({"error": "未加入组织"}, status=404)
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "无效 JSON"}, status=400)
        store = self._engine._memory_store
        allowed = {"name", "industry", "sub_industry", "plan", "max_seats",
                    "contact_name", "contact_phone", "contact_email"}
        updates = {k: v for k, v in body.items() if k in allowed}
        if not updates:
            return self._json_response({"error": "无有效更新字段"}, status=400)
        ok = await store.update_organization(org_id, **updates)
        return self._json_response({"ok": ok})

    async def _handle_org_members_list(self, request) -> Any:
        """GET /api/v1/orgs/current/members — 获取组织坐席列表。"""
        denied = self._require_org_admin(request)
        if denied:
            return denied
        org_id = self._get_org_id(request)
        if not org_id:
            return self._json_response({"error": "未加入组织"}, status=404)
        store = self._engine._memory_store
        members = await store.list_org_members(org_id)
        return self._json_response(members)

    async def _handle_org_member_add(self, request) -> Any:
        """POST /api/v1/orgs/current/members — 添加坐席（owner only）。"""
        denied = self._require_org_owner(request)
        if denied:
            return denied
        org_id = self._get_org_id(request)
        if not org_id:
            return self._json_response({"error": "未加入组织"}, status=404)
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "无效 JSON"}, status=400)
        user_id = body.get("user_id", "")
        role = body.get("role", "member")
        if not user_id:
            return self._json_response({"error": "缺少 user_id"}, status=400)
        if role not in ("owner", "admin", "member"):
            return self._json_response({"error": "无效角色"}, status=400)
        store = self._engine._memory_store
        ok, msg = await store.add_org_member(
            org_id, user_id, role=role,
            invited_by=self._get_user_id(request),
        )
        if not ok:
            return self._json_response({"error": msg}, status=400)
        return self._json_response({"ok": True, "message": msg}, status=201)

    async def _handle_org_member_update(self, request) -> Any:
        """PUT /api/v1/orgs/current/members/{member_user_id} — 修改坐席角色。"""
        denied = self._require_org_owner(request)
        if denied:
            return denied
        org_id = self._get_org_id(request)
        member_user_id = request.match_info["member_user_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "无效 JSON"}, status=400)
        new_role = body.get("role", "")
        if new_role not in ("owner", "admin", "member"):
            return self._json_response({"error": "无效角色"}, status=400)
        store = self._engine._memory_store
        ok, msg = await store.update_org_member_role(org_id, member_user_id, new_role)
        if not ok:
            return self._json_response({"error": msg}, status=400)
        return self._json_response({"ok": True})

    async def _handle_org_member_remove(self, request) -> Any:
        """DELETE /api/v1/orgs/current/members/{member_user_id} — 移除坐席。"""
        denied = self._require_org_owner(request)
        if denied:
            return denied
        org_id = self._get_org_id(request)
        member_user_id = request.match_info["member_user_id"]
        # 不允许移除自己
        if member_user_id == self._get_user_id(request):
            return self._json_response({"error": "不能移除自己"}, status=400)
        store = self._engine._memory_store
        ok, msg = await store.remove_org_member(org_id, member_user_id)
        if not ok:
            return self._json_response({"error": msg}, status=400)
        return self._json_response({"ok": True})

    async def _handle_org_has_profile(self, request) -> Any:
        """GET /api/v1/org/has-profile — 组织是否已配置 AI 团队。"""
        org_id = self._get_org_id(request)
        if not org_id:
            return self._json_response({"has_profile": False})
        store = self._engine._memory_store
        has = await store.has_org_profile(org_id)
        return self._json_response({"has_profile": has, "org_id": org_id})

    # ── 超级管理员: 组织管理 ──────────────────────────────────

    async def _handle_admin_orgs_list(self, request) -> Any:
        """GET /api/v1/admin/orgs — 列出所有组织（支持搜索、分页）。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        search = request.query.get("search", "")
        page = int(request.query.get("page", "1"))
        limit = int(request.query.get("limit", "50"))
        store = self._engine._memory_store
        result = await store.list_organizations(search=search, page=page, limit=limit)
        return self._json_response(result)

    async def _handle_admin_org_detail(self, request) -> Any:
        """GET /api/v1/admin/orgs/{org_id} — 组织详情。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        org_id = request.match_info["org_id"]
        store = self._engine._memory_store
        org = await store.get_organization(org_id)
        if not org:
            return self._json_response({"error": "组织不存在"}, status=404)
        members = await store.list_org_members(org_id)
        org["members"] = members
        org["member_count"] = len(members)
        return self._json_response(org)

    async def _handle_admin_org_update(self, request) -> Any:
        """PUT /api/v1/admin/orgs/{org_id} — 更新组织信息。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        org_id = request.match_info["org_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "无效 JSON"}, status=400)
        store = self._engine._memory_store
        allowed = {"name", "industry", "sub_industry", "plan", "max_seats",
                    "contact_name", "contact_phone", "contact_email"}
        updates = {k: v for k, v in body.items() if k in allowed}
        if not updates:
            return self._json_response({"error": "无有效更新字段"}, status=400)
        ok = await store.update_organization(org_id, **updates)
        return self._json_response({"ok": ok})

    async def _handle_admin_org_status(self, request) -> Any:
        """PATCH /api/v1/admin/orgs/{org_id}/status — 修改组织状态。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        org_id = request.match_info["org_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "无效 JSON"}, status=400)
        status = body.get("status", "")
        if status not in ("active", "suspended"):
            return self._json_response({"error": "状态无效，仅支持 active/suspended"}, status=400)
        store = self._engine._memory_store
        ok = await store.update_organization(org_id, status=status)
        return self._json_response({"ok": ok})

    async def _handle_admin_org_members(self, request) -> Any:
        """GET /api/v1/admin/orgs/{org_id}/members — 组织成员列表。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        org_id = request.match_info["org_id"]
        store = self._engine._memory_store
        members = await store.list_org_members(org_id)
        return self._json_response(members)

    async def _handle_admin_org_member_add(self, request) -> Any:
        """POST /api/v1/admin/orgs/{org_id}/members — 创建用户并加入组织。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        org_id = request.match_info["org_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "无效 JSON"}, status=400)

        username = (body.get("username") or "").strip()
        password = body.get("password") or ""
        display_name = (body.get("display_name") or "").strip()
        role = body.get("role", "member")

        if not username or not password:
            return self._json_response({"error": "用户名和密码不能为空"}, status=400)
        err = self._validate_username(username)
        if err:
            return self._json_response({"error": err}, status=400)
        err = self._validate_password(password)
        if err:
            return self._json_response({"error": err}, status=400)
        if role not in ("owner", "admin", "member"):
            return self._json_response({"error": "无效角色"}, status=400)

        store = self._engine._memory_store

        # 检查组织是否存在
        org = await store.get_organization(org_id)
        if not org:
            return self._json_response({"error": "组织不存在"}, status=404)

        # 检查用户名唯一
        if await store.get_user_by_username(username):
            return self._json_response({"error": "用户名已被占用"}, status=409)

        # 创建用户
        salt = secrets.token_hex(16)
        password_hash = self._hash_password(password, salt)
        user_id = uuid4().hex
        ok = await store.create_user(
            user_id=user_id,
            username=username,
            password_hash=password_hash,
            salt=salt,
            display_name=display_name or username,
            role="user",
        )
        if not ok:
            return self._json_response({"error": "创建用户失败"}, status=500)

        # 设置 org_id
        await store.update_user(user_id, org_id=org_id)

        # 加入组织
        ok, msg = await store.add_org_member(
            org_id, user_id, role=role,
            invited_by=self._get_user_id(request),
        )
        if not ok:
            return self._json_response({"error": msg}, status=400)

        # 审计日志
        asyncio.ensure_future(
            store.insert_audit_log(
                action="admin_create_user", user_id=self._get_user_id(request),
                username=request.get("user", {}).get("username", ""),
                target=username, details=f"org_id={org_id} role={role}",
                ip_address=request.remote or "",
            )
        )

        return self._json_response({
            "ok": True,
            "user_id": user_id,
            "message": f"用户 {username} 已创建并加入组织",
        }, status=201)

    async def _handle_admin_org_member_update(self, request) -> Any:
        """PUT /api/v1/admin/orgs/{org_id}/members/{user_id} — 修改成员角色。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        org_id = request.match_info["org_id"]
        user_id = request.match_info["user_id"]
        try:
            body = await request.json()
        except Exception:
            return self._json_response({"error": "无效 JSON"}, status=400)
        new_role = body.get("role", "")
        if new_role not in ("owner", "admin", "member"):
            return self._json_response({"error": "无效角色"}, status=400)
        store = self._engine._memory_store
        ok, msg = await store.update_org_member_role(org_id, user_id, new_role)
        if not ok:
            return self._json_response({"error": msg}, status=400)
        return self._json_response({"ok": True})

    async def _handle_admin_org_member_remove(self, request) -> Any:
        """DELETE /api/v1/admin/orgs/{org_id}/members/{user_id} — 移除成员。"""
        denied = self._require_admin(request)
        if denied:
            return denied
        org_id = request.match_info["org_id"]
        user_id = request.match_info["user_id"]
        store = self._engine._memory_store
        ok, msg = await store.remove_org_member(org_id, user_id)
        if not ok:
            return self._json_response({"error": msg}, status=400)
        return self._json_response({"ok": True})

    # ── V18: 智能工位 Handlers ─────────────────────────────

    def _get_workstation_engine(self):
        """延迟初始化 WorkstationEngine。"""
        if not hasattr(self, "_workstation_engine") or self._workstation_engine is None:
            from core.workstation import WorkstationEngine
            profiles_dir = self._engine.root_dir / "profiles"
            self._workstation_engine = WorkstationEngine(profiles_dir)
        return self._workstation_engine

    async def _handle_workstation_home(self, request) -> Any:
        """GET /api/v1/workstation/home — 获取当前用户的工位首页数据。"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)
            store = self._engine._memory_store

            # 获取用户岗位
            user_pos = await store.get_user_position(user_id, org_id)
            if not user_pos:
                return self._json_response({
                    "assigned": False,
                    "position": None,
                    "metrics": [],
                    "quick_workflows": [],  # deprecated, kept for frontend compat
                    "tools": [],
                    "knowledge_scope": [],
                    "assistant": {},
                })

            # 加载岗位模板
            ws_engine = self._get_workstation_engine()
            position = ws_engine.get_position(
                user_pos["industry"], user_pos["position_id"]
            )
            if not position:
                return self._json_response({
                    "assigned": True,
                    "position": {"position_id": user_pos["position_id"], "display_name": user_pos["position_id"],
                                 "icon": "briefcase", "color": "#6366f1", "department": "", "description": ""},
                    "error": "岗位模板未找到",
                    "metrics": [],
                    "quick_workflows": [],  # deprecated, kept for frontend compat
                    "tools": [],
                    "knowledge_scope": [],
                    "assistant": {"default_model": ""},
                })

            # 构建首页数据
            home_data = ws_engine.get_workstation_home(position)
            home_data["assigned"] = True

            # 注入真实指标数据（如果有）
            latest_metrics = await store.get_latest_metrics(user_id, org_id)
            metric_map = {m["key"]: m for m in latest_metrics}
            has_real_data = bool(metric_map)
            for metric in home_data["metrics"]:
                stored = metric_map.get(metric["key"])
                if stored:
                    metric["value"] = stored["value"]
                    prev = stored.get("previous_value")
                    if prev is not None and stored["value"] is not None:
                        metric["change"] = round(stored["value"] - prev, 2)

            # 无真实数据时注入演示数据
            if not has_real_data:
                import random
                _DEMO_METRICS: dict[str, tuple[float, float]] = {
                    # 流量运营
                    "daily_revenue": (12.5, 0.8), "overall_ecpm": (38.6, 2.1),
                    "fill_rate": (87.3, 1.2),
                    # 产品运营
                    "new_advertisers": (23, 3), "first_charge_rate": (34.5, -2.1),
                    "active_campaigns": (156, 8),
                    # 项目经理
                    "on_time_delivery": (92.5, 1.5), "blocked_items": (3, -1),
                    "active_projects": (8, 0),
                    # 策略PM
                    "ctr_auc": (0.782, 0.003), "invalid_traffic_rate": (2.1, -0.3),
                    "running_experiments": (5, 1),
                    # 算法工程师
                    "ctr_prediction_auc": (0.785, 0.002), "inference_p99_ms": (12.3, -0.5),
                    "model_versions": (3, 0),
                    # 后端工程师
                    "api_qps": (15800, 200), "p99_latency_ms": (23.5, -1.2),
                    "availability": (99.97, 0.01),
                    # QA
                    "automation_coverage": (78.5, 2.3), "escape_rate": (0.8, -0.1),
                    "open_bugs": (12, -3),
                    # 运维
                    "service_availability": (99.98, 0.01), "mttr_minutes": (8.5, -1.2),
                    "pending_alerts": (2, -1),
                    # 客户运营
                    "open_tickets": (15, -2), "avg_response_time": (28.5, -3.5),
                    "first_resolve_rate": (83.2, 1.8), "nps_score": (42, 3),
                    "ka_retention": (94.5, 1.2),
                    # 汇报管理
                    "redundancy_rate": (24.5, -3.2), "delta_ratio": (68.3, 5.1),
                    "todo_completion_rate": (87.5, 2.8), "todo_overdue_count": (2, -1),
                    "avg_quality_score": (7.6, 0.3),
                }
                for metric in home_data["metrics"]:
                    demo = _DEMO_METRICS.get(metric["key"])
                    if demo:
                        jitter = random.uniform(-0.05, 0.05)
                        metric["value"] = round(demo[0] * (1 + jitter), 2)
                        metric["change"] = demo[1]

            # 注入待处理事项数量
            pending_approvals = 0
            try:
                tracer = self._engine._tracer
                if tracer:
                    approvals = await tracer.get_pending_approvals()
                    pending_approvals = len(approvals)
            except Exception:
                pass

            home_data["assigned"] = True
            home_data["pending_approvals"] = pending_approvals
            home_data["user_name"] = user.get("display_name") or user.get("username", "")

            # 注入 quick_workflows（从岗位 YAML 读取）
            quick_workflows = []
            try:
                pos_yaml_path = (
                    self._engine.root_dir / "profiles"
                    / user_pos["industry"] / "positions"
                    / f"{user_pos['position_id']}.yaml"
                )
                if pos_yaml_path.exists():
                    import yaml as _yaml
                    with open(pos_yaml_path, "r", encoding="utf-8") as _f:
                        pos_data = _yaml.safe_load(_f) or {}
                    for qw in pos_data.get("quick_workflows", []):
                        quick_workflows.append({
                            "id": qw.get("id", ""),
                            "name": qw.get("name", ""),
                            "description": qw.get("description", ""),
                            "icon": qw.get("icon", "play"),
                            "trigger": qw.get("trigger", "manual"),
                            "workflow_ref": qw.get("workflow_ref", ""),
                        })
            except Exception:
                pass
            home_data["quick_workflows"] = quick_workflows

            # 注入最近对话列表
            recent_chats = []
            try:
                recent_chats = await store.get_recent_sessions(
                    limit=5, org_id=org_id, user_id=user_id,
                )
            except Exception:
                pass
            home_data["recent_chats"] = recent_chats

            # 注入待处理审批详情
            pending_items = []
            try:
                mgr = self._get_approval_manager()
                all_pending = mgr.list_requests(status="pending", org_id=org_id)
                for req in all_pending[:10]:
                    pending_items.append(mgr.to_frontend_dict(req))
            except Exception:
                pass
            home_data["pending_items"] = pending_items

            return self._json_response(home_data)

        except Exception as e:
            logger.exception("工位首页加载失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_workstation_positions(self, request) -> Any:
        """GET /api/v1/workstation/positions — 列出可选岗位。"""
        try:
            # 获取当前组织的行业
            org_id = self._get_org_id(request)
            industry = ""

            if org_id and self._engine._memory_store:
                try:
                    store = self._engine._memory_store
                    async with store._connect() as db:
                        cursor = await db.execute(
                            "SELECT industry FROM organizations WHERE id = ?", (org_id,)
                        )
                        row = await cursor.fetchone()
                        if row:
                            industry = row[0] or ""
                except Exception:
                    pass

            # 如果没有组织行业，使用 engine 的 profile
            if not industry and self._engine.profile_name:
                industry = self._engine.profile_name

            if not industry:
                industry = "ecommerce"  # 默认

            ws_engine = self._get_workstation_engine()
            positions = ws_engine.list_positions(industry)

            return self._json_response({
                "industry": industry,
                "positions": positions,
            })

        except Exception as e:
            logger.exception("岗位列表加载失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_workstation_assign(self, request) -> Any:
        """POST /api/v1/workstation/assign — 给当前用户分配岗位。"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            body = await request.json()
            position_id = body.get("position_id", "")
            if not position_id:
                return self._json_response({"error": "position_id 必填"}, status=400)

            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)

            # 确定行业
            industry = body.get("industry", "")
            if not industry and self._engine.profile_name:
                industry = self._engine.profile_name
            if not industry:
                industry = "ecommerce"

            # 验证岗位存在
            ws_engine = self._get_workstation_engine()
            position = ws_engine.get_position(industry, position_id)
            if not position:
                return self._json_response({"error": f"岗位 {position_id} 不存在"}, status=404)

            # 保存
            store = self._engine._memory_store
            await store.set_user_position(user_id, position_id, industry, org_id)

            return self._json_response({
                "ok": True,
                "position_id": position_id,
                "display_name": position.display_name,
            })

        except Exception as e:
            logger.exception("岗位分配失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_workstation_run_workflow(self, request) -> Any:
        """POST /api/v1/workstation/run-workflow — 从工位触发快捷流程（异步执行）。"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            body = await request.json()
            workflow_id = body.get("workflow_id", "")
            params = body.get("params", {})

            if not workflow_id:
                return self._json_response({"error": "workflow_id 必填"}, status=400)

            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)
            user_name = user.get("display_name") or user.get("username", "")

            # 生成 mission_id 提前返回
            import uuid
            mission_id = f"ws_{uuid.uuid4().hex[:12]}"

            # V7: 解析 workflow_ref — 从岗位模板查找快捷流程的真实工作流引用
            resolved_wf_name = workflow_id  # 默认用 workflow_id 本身
            wf_description = ""
            has_dag = False

            try:
                # 策略1: 从岗位模板的 quick_workflows 查找 workflow_ref
                user_pos = await self._engine._memory_store.get_user_position(
                    user_id, org_id,
                )
                if user_pos:
                    # 读取岗位 YAML 中的 quick_workflows 定义
                    pos_yaml_path = (
                        self._engine.root_dir / "profiles"
                        / user_pos["industry"] / "positions"
                        / f"{user_pos['position_id']}.yaml"
                    )
                    if pos_yaml_path.exists():
                        import yaml as _yaml
                        with open(pos_yaml_path, "r", encoding="utf-8") as _f:
                            pos_data = _yaml.safe_load(_f) or {}
                        for qw in pos_data.get("quick_workflows", []):
                            if qw.get("id") == workflow_id and qw.get("workflow_ref"):
                                resolved_wf_name = qw["workflow_ref"]
                                wf_description = qw.get("description", "")
                                break

                # 策略2: 从 bundle 的 V2 工作流中查找（按名称精确匹配）
                bundle = self._engine.bundle
                if bundle:
                    wf = bundle.get_workflow_v2(resolved_wf_name)
                    if wf:
                        has_dag = True
                        wf_description = wf_description or wf.description
                        logger.info("工位快捷流程 '%s' → DAG '%s' (%d nodes)",
                                    workflow_id, resolved_wf_name, len(wf.nodes))
            except Exception as e:
                logger.debug("解析 workflow_ref 跳过: %s", e)

            # 构造任务消息
            if has_dag:
                # 有 DAG 定义 — 直接指定 workflow_name 绕过关键词匹配
                instruction = f"[工位快捷流程] 执行: {workflow_id}"
                metadata = {
                    "workflow_trigger": workflow_id,
                    "workflow_name": resolved_wf_name,
                    "params": params,
                    "source": "workstation",
                    "mission_id_hint": mission_id,
                }
            else:
                # 无 DAG 定义 — 作为 chat 任务，AI 根据描述执行
                instruction = (
                    f"请帮我执行「{workflow_id}」任务。"
                    f"\n任务说明: {wf_description}"
                    if wf_description else
                    f"请帮我执行「{workflow_id}」任务。"
                )
                if params:
                    param_str = ", ".join(f"{k}={v}" for k, v in params.items())
                    instruction += f"\n参数: {param_str}"
                metadata = {
                    "workflow_trigger": workflow_id,
                    "params": params,
                    "source": "workstation",
                    "mission_id_hint": mission_id,
                }

            msg = self.build_message(
                instruction=instruction,
                user_id=user_id,
                user_name=user_name or user_id,
                session_id=f"ws_{user_id}_{workflow_id}_{mission_id}",
                org_id=org_id,
                metadata=metadata,
            )

            # 异步执行（fire-and-forget），前端通过轮询 dag-status 跟踪进度
            async def _run_bg():
                try:
                    await self._engine.handle_message(msg)
                except Exception as exc:
                    logger.exception("工位流程后台执行失败: %s", exc)

            asyncio.ensure_future(_run_bg())

            return self._json_response({
                "ok": True,
                "mission_id": mission_id,
                "status": "running",
                "mode": "dag" if has_dag else "chat",
            })

        except Exception as e:
            logger.exception("工位流程执行失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    # ── 岗位管理 CRUD API ──────────────────────────────────

    async def _resolve_industry(self, request) -> str:
        """解析当前请求的行业（共用逻辑）"""
        org_id = self._get_org_id(request)
        industry = ""
        if org_id and self._engine._memory_store:
            try:
                store = self._engine._memory_store
                async with store._connect() as db:
                    cursor = await db.execute(
                        "SELECT industry FROM organizations WHERE id = ?", (org_id,),
                    )
                    row = await cursor.fetchone()
                    if row:
                        industry = row[0] or ""
            except Exception:
                pass
        if not industry and self._engine.profile_name:
            industry = self._engine.profile_name
        return industry or "ecommerce"

    async def _handle_position_list(self, request) -> Any:
        """GET /api/v1/positions — 列出所有岗位（完整字段）"""
        try:
            industry = await self._resolve_industry(request)
            ws_engine = self._get_workstation_engine()
            positions = ws_engine.load_positions(industry)
            return self._json_response({
                "industry": industry,
                "positions": [p.to_full_dict() for p in positions.values()],
            })
        except Exception as e:
            logger.exception("岗位列表加载失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_position_detail(self, request) -> Any:
        """GET /api/v1/positions/{position_id} — 获取岗位详情"""
        try:
            position_id = request.match_info["position_id"]
            industry = await self._resolve_industry(request)
            ws_engine = self._get_workstation_engine()
            pos = ws_engine.get_position(industry, position_id)
            if not pos:
                return self._json_response({"error": "岗位不存在"}, status=404)
            return self._json_response(pos.to_full_dict())
        except Exception as e:
            logger.exception("岗位详情加载失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_position_create(self, request) -> Any:
        """POST /api/v1/positions — 创建新岗位"""
        try:
            body = await request.json()
            position_id = body.get("position_id", "").strip()
            if not position_id:
                return self._json_response({"error": "position_id 必填"}, status=400)
            if not body.get("display_name", "").strip():
                return self._json_response({"error": "display_name 必填"}, status=400)

            # 校验 position_id 格式
            import re
            if not re.match(r'^[a-z0-9][a-z0-9\-]*$', position_id):
                return self._json_response(
                    {"error": "position_id 只能包含小写字母、数字和连字符"}, status=400,
                )

            industry = await self._resolve_industry(request)
            ws_engine = self._get_workstation_engine()

            # 检查是否已存在
            existing = ws_engine.get_position(industry, position_id)
            if existing:
                return self._json_response({"error": "该岗位ID已存在"}, status=409)

            # 构建 PositionTemplate
            pos = ws_engine._parse_position(body)
            ws_engine.save_position(industry, pos)

            return self._json_response(pos.to_full_dict(), status=201)
        except Exception as e:
            logger.exception("创建岗位失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_position_update(self, request) -> Any:
        """PUT /api/v1/positions/{position_id} — 更新岗位"""
        try:
            position_id = request.match_info["position_id"]
            industry = await self._resolve_industry(request)
            ws_engine = self._get_workstation_engine()

            existing = ws_engine.get_position(industry, position_id)
            if not existing:
                return self._json_response({"error": "岗位不存在"}, status=404)

            body = await request.json()
            # 确保 position_id 不被修改
            body["position_id"] = position_id

            pos = ws_engine._parse_position(body)
            ws_engine.save_position(industry, pos)

            return self._json_response(pos.to_full_dict())
        except Exception as e:
            logger.exception("更新岗位失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_position_delete(self, request) -> Any:
        """DELETE /api/v1/positions/{position_id} — 删除岗位"""
        try:
            position_id = request.match_info["position_id"]
            industry = await self._resolve_industry(request)
            ws_engine = self._get_workstation_engine()

            ok = ws_engine.delete_position(industry, position_id)
            if not ok:
                return self._json_response({"error": "岗位不存在"}, status=404)

            return self._json_response({"ok": True})
        except Exception as e:
            logger.exception("删除岗位失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    # ── V19: 工位驾驶舱 API ──────────────────────────────────

    async def _handle_workstation_focus(self, request):
        """GET /api/v1/workstation/focus — 聚焦项 (支持 range=today|week|month)"""
        try:
            time_range = request.rel_url.query.get("range", "today")
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)
            store = self._engine._memory_store

            # 获取用户岗位
            pos = await store.get_user_position(user_id, org_id)
            position_id = pos["position_id"] if pos else ""

            # ── 周/月视图：基于跟进+工作项聚合 ──
            if time_range in ("week", "month"):
                from datetime import date, timedelta
                today = date.today()
                focus_items = []

                # 获取跟进事项（跨天维度）
                try:
                    from core.daily_context import get_followups as _get_followups
                    followups = await _get_followups(position_id)
                    active_fus = [f for f in followups if not f.get("done")]

                    if time_range == "week":
                        week_start = today - timedelta(days=today.weekday())
                        week_end = week_start + timedelta(days=6)
                        for fu in active_fus:
                            due = fu.get("due_date", "")
                            urgency = "low"
                            if due:
                                try:
                                    due_d = date.fromisoformat(due)
                                    if due_d < today:
                                        urgency = "high"  # 逾期
                                    elif due_d <= week_end:
                                        urgency = "mid"  # 本周到期
                                except ValueError:
                                    pass
                            focus_items.append({
                                "id": fu.get("id", ""),
                                "type": "followup",
                                "title": fu.get("text", ""),
                                "summary": f"{'等我处理' if fu.get('direction') == 'waiting_me' else '等对方'}"
                                           + (f" @{fu.get('person', '')}" if fu.get("person") else "")
                                           + (f" 截止{due}" if due else ""),
                                "urgency": urgency,
                                "actions": ["ai_assist"],
                            })
                    else:
                        # month: 所有未完成跟进
                        for fu in active_fus:
                            due = fu.get("due_date", "")
                            urgency = "mid"
                            if due:
                                try:
                                    if date.fromisoformat(due) < today:
                                        urgency = "high"
                                except ValueError:
                                    pass
                            focus_items.append({
                                "id": fu.get("id", ""),
                                "type": "followup",
                                "title": fu.get("text", ""),
                                "summary": f"截止{due}" if due else "",
                                "urgency": urgency,
                                "actions": ["ai_assist"],
                            })
                except Exception:
                    pass

                # 获取工作项
                try:
                    from core.daily_context import get_work_items as _get_work_items
                    work_items = await _get_work_items(position_id)
                    active_wis = [w for w in work_items if w.get("status") != "done"]
                    for wi in active_wis[:10]:
                        urgency = "low"
                        st = wi.get("status", "")
                        if st == "blocked":
                            urgency = "high"
                        elif st == "at_risk":
                            urgency = "mid"
                        focus_items.append({
                            "id": wi.get("id", ""),
                            "type": "work_item",
                            "title": wi.get("title", ""),
                            "summary": f"进度 {wi.get('progress_pct', 0)}%"
                                       + (f" · {wi.get('milestone', '')}" if wi.get("milestone") else "")
                                       + (f" · 截止{wi.get('due_date', '')}" if wi.get("due_date") else ""),
                            "urgency": urgency,
                            "actions": ["ai_assist"],
                        })
                except Exception:
                    pass

                # 按紧急度排序
                urgency_order = {"high": 0, "mid": 1, "low": 2}
                focus_items.sort(key=lambda x: urgency_order.get(x.get("urgency", "low"), 2))
                return self._json_response({
                    "focus_items": focus_items[:12],
                    "time_range": time_range,
                })

            # Use FocusGenerator if wired
            focus_gen = getattr(self, '_focus_generator', None)
            if focus_gen:
                # Get daily context for priorities/schedule
                priorities = []
                schedule = []
                try:
                    from core.daily_context import get_full_context
                    if position_id:
                        from datetime import date
                        today = date.today().isoformat()
                        ctx = await get_full_context(position_id, today, user_id=user_id)
                        priorities = ctx.get("priorities", [])
                        schedule = ctx.get("schedule", [])
                except Exception:
                    pass

                focus_items = await focus_gen.generate_focus(
                    user_id=user_id,
                    position_id=position_id,
                    priorities=priorities,
                    schedule=schedule,
                )
                return self._json_response({"focus_items": focus_items[:8]})

            # Fallback: original inline logic
            # Get daily context (priorities, schedule)
            priorities = []
            schedule = []
            try:
                from core.daily_context import get_full_context
                if position_id:
                    from datetime import date
                    today = date.today().isoformat()
                    ctx = await get_full_context(position_id, today, user_id=user_id)
                    priorities = ctx.get("priorities", [])
                    schedule = ctx.get("schedule", [])
            except Exception:
                pass

            # Get user patterns for smart sorting
            patterns = await store.get_user_patterns(user_id, position_id)

            # Build focus items
            focus_items = []

            # 1. Today's incomplete priorities
            incomplete = [p for p in priorities if not p.get("done")]
            for p in incomplete:
                focus_items.append({
                    "id": p.get("id", ""),
                    "type": "priority",
                    "title": p.get("text", ""),
                    "summary": "",
                    "urgency": p.get("priority", "mid"),
                    "actions": ["start", "ai_assist"],
                })

            # 3. Today's schedule (未完成的今日日程)
            now = datetime.now()
            for s in schedule:
                try:
                    t = datetime.strptime(s.get("time", ""), "%H:%M").replace(
                        year=now.year, month=now.month, day=now.day
                    )
                    diff_min = (t - now).total_seconds() / 60
                    if diff_min > 0:
                        focus_items.append({
                            "id": s.get("id", ""),
                            "type": "schedule",
                            "title": s.get("title", ""),
                            "summary": f"{s.get('time', '')} - {s.get('duration', '')}分钟",
                            "urgency": "high" if diff_min <= 15 else ("mid" if diff_min <= 60 else "low"),
                            "actions": ["ai_prepare"],
                        })
                except (ValueError, TypeError):
                    pass

            return self._json_response({"focus_items": focus_items[:8]})

        except Exception as e:
            logger.exception("workstation focus 失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_workstation_live_feed(self, request):
        """GET /api/v1/workstation/live-feed — 获取活水流事件

        Query params:
          limit: int (default 30) — 仅 today 模式使用
          range: 'today' | 'week' | 'month' (default 'today')
        """
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            user_id = user.get("sub", "")
            time_range = request.rel_url.query.get("range", "today")
            store = self._engine._memory_store

            if time_range in ("week", "month"):
                data = await store.get_workstation_events_aggregated(user_id, time_range)
                return self._json_response(data)
            else:
                limit = int(request.rel_url.query.get("limit", "30"))
                events = await store.get_workstation_events(user_id, limit=limit)
                return self._json_response({"events": events})

        except Exception as e:
            logger.exception("workstation live-feed 失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_workstation_event_dismiss(self, request):
        """POST /api/v1/workstation/events/{event_id}/dismiss — 折叠/dismiss事件"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            event_id = request.match_info["event_id"]
            store = self._engine._memory_store
            await store.dismiss_workstation_event(event_id)
            return self._json_response({"ok": True})

        except Exception as e:
            logger.exception("workstation event dismiss 失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_workstation_signal(self, request):
        """POST /api/v1/workstation/signals — 记录用户行为信号"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)
            body = await request.json()
            store = self._engine._memory_store

            pos = await store.get_user_position(user_id, org_id)
            position_id = pos["position_id"] if pos else ""

            sig_id = await store.record_user_signal(
                user_id=user_id,
                signal_type=body.get("signal_type", ""),
                context_type=body.get("context_type", ""),
                context_id=body.get("context_id", ""),
                position_id=position_id,
                detail=body.get("detail"),
            )
            return self._json_response({"ok": True, "signal_id": sig_id})

        except Exception as e:
            logger.exception("workstation signal 失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_workstation_insights(self, request):
        """GET /api/v1/workstation/insights — AI洞察（支持 range=today|week|month）"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)
            time_range = request.rel_url.query.get("range", "today")
            store = self._engine._memory_store

            pos = await store.get_user_position(user_id, org_id)
            position_id = pos["position_id"] if pos else ""

            # ── 周/月视图：基于 period_stats 生成洞察 ──
            if time_range in ("week", "month"):
                period_stats = await store.get_period_stats(user_id, time_range)
                return self._json_response({
                    "insights": [],
                    "period_stats": period_stats,
                    "time_range": time_range,
                })

            # Use InsightEngine if wired
            insight_eng = getattr(self, '_insight_engine', None)
            if insight_eng:
                insights = await insight_eng.generate_insights(user_id, position_id)
                return self._json_response({"insights": insights[:5]})

            # Fallback: original inline logic
            # Gather stats for insights
            events = await store.get_workstation_events(user_id, limit=100)
            patterns = await store.get_user_patterns(user_id, position_id)

            # Generate basic insights from available data
            insights = []

            # Insight 1: Automation stats
            completed = [e for e in events if e["event_type"] == "workflow_completed"]
            if completed:
                insights.append({
                    "type": "efficiency",
                    "title": f"AI 已自动处理 {len(completed)} 项任务",
                    "detail": "工作流自动化正在为你节省时间",
                    "action": "view_history",
                })

            # Insight 2: Pattern suggestions
            high_conf = [p for p in patterns if p["confidence"] >= 0.8 and p["pattern_type"] == "default"]
            for p in high_conf[:2]:
                insights.append({
                    "type": "optimization",
                    "title": f"建议将「{p['pattern_key']}」设为默认值",
                    "detail": f"你已经 {p['hit_count']} 次使用该设置（置信度 {p['confidence']:.0%}）",
                    "action": "apply_default",
                    "action_data": {"pattern_id": p["id"]},
                })

            # Insight 3: Knowledge boost
            boosts = await store.get_knowledge_boosts(user_id)
            if len(boosts) > 3:
                insights.append({
                    "type": "knowledge",
                    "title": f"你的 {len(boosts)} 份常用文档已自动提权",
                    "detail": "知识库检索会优先返回你常用的文档",
                })

            return self._json_response({"insights": insights[:5]})

        except Exception as e:
            logger.exception("workstation insights 失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_workstation_risks(self, request):
        """GET /api/v1/workstation/risks — 风险推理（自动从已有数据中发现风险）"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)
            store = self._engine._memory_store

            pos = await store.get_user_position(user_id, org_id)
            if not pos:
                return self._json_response({"risks": []})

            position_id = pos["position_id"]

            # 加载岗位模板的 dashboard_metrics
            dashboard_metrics = None
            try:
                from core.workstation import WorkstationEngine
                ws = WorkstationEngine(self._engine.root_dir / "profiles")
                pt = ws.get_position(pos["industry"], position_id)
                if pt and hasattr(pt, "dashboard_metrics"):
                    dashboard_metrics = [
                        m.__dict__ if hasattr(m, "__dict__") else m
                        for m in pt.dashboard_metrics
                    ]
            except Exception:
                pass

            from core.risk_engine import RiskInferenceEngine
            risk_engine = RiskInferenceEngine(memory_store=store)
            risks = await risk_engine.evaluate(
                position_id=position_id,
                user_id=user_id,
                dashboard_metrics=dashboard_metrics,
            )

            # Phase 4: AI 跨维度综合推理（有 LLM client 且风险 >= 3 时触发）
            llm = getattr(self._engine, '_llm_client', None)
            if llm and len(risks) >= 3:
                try:
                    from core.daily_context import get_full_context
                    ctx = await get_full_context(position_id, user_id=user_id)
                    synthesis = await risk_engine.ai_risk_synthesis(risks, ctx, llm)
                    risks.extend(synthesis)
                except Exception as e:
                    logger.debug("AI 风险综合跳过: %s", e)

            return self._json_response({
                "risks": [r.to_dict() for r in risks],
                "count": len(risks),
                "critical": len([r for r in risks if r.severity == "critical"]),
                "high": len([r for r in risks if r.severity == "high"]),
            })
        except Exception as e:
            import traceback
            traceback.print_exc()
            return self._json_response({"risks": [], "error": str(e)})

    async def _handle_workstation_insights_v2(self, request):
        """GET /api/v1/workstation/insights-v2 — 统一洞察引擎（风险+机会，四层分类）"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)
            store = self._engine._memory_store

            pos = await store.get_user_position(user_id, org_id)
            if not pos:
                return self._json_response({"items": [], "counts": {"risk": 0, "opportunity": 0, "alert": 0}})

            position_id = pos["position_id"]

            # 加载岗位模板的 dashboard_metrics
            dashboard_metrics = None
            try:
                from core.workstation import WorkstationEngine
                ws = WorkstationEngine(self._engine.root_dir / "profiles")
                pt = ws.get_position(pos["industry"], position_id)
                if pt and hasattr(pt, "dashboard_metrics"):
                    dashboard_metrics = [
                        m.__dict__ if hasattr(m, "__dict__") else m
                        for m in pt.dashboard_metrics
                    ]
            except Exception:
                pass

            from core.insight_engine import UnifiedInsightEngine
            engine = UnifiedInsightEngine(memory_store=store)
            llm = getattr(self._engine, '_llm_client', None)

            items = await engine.generate(
                position_id=position_id,
                user_id=user_id,
                dashboard_metrics=dashboard_metrics,
                llm_client=llm,
            )

            # 统计
            counts = {"risk": 0, "opportunity": 0, "alert": 0}
            for item in items:
                t = item.insight_type
                if t in counts:
                    counts[t] += 1

            return self._json_response({
                "items": [item.to_dict() for item in items],
                "counts": counts,
                "total": len(items),
            })
        except Exception as e:
            logger.exception("insights-v2 失败: %s", e)
            return self._json_response({
                "items": [],
                "counts": {"risk": 0, "opportunity": 0, "alert": 0},
                "error": str(e),
            })

    async def _handle_workstation_patterns(self, request):
        """GET /api/v1/workstation/patterns — 获取用户行为模式（AI学习透明度）"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)
            store = self._engine._memory_store

            pos = await store.get_user_position(user_id, org_id)
            position_id = pos["position_id"] if pos else ""

            patterns = await store.get_user_patterns(user_id, position_id)

            # Group by type for frontend
            grouped: dict[str, list] = {}
            for p in patterns:
                ptype = p["pattern_type"]
                grouped.setdefault(ptype, [])
                grouped[ptype].append({
                    "id": p["id"],
                    "key": p["pattern_key"],
                    "value": p["pattern_value"],
                    "confidence": round(p["confidence"], 2),
                    "hit_count": p["hit_count"],
                    "position_id": p["position_id"],
                    "last_hit_at": p["last_hit_at"],
                })

            return self._json_response({
                "total": len(patterns),
                "patterns": grouped,
            })

        except Exception as e:
            logger.exception("workstation patterns 失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_workstation_pattern_delete(self, request):
        """DELETE /api/v1/workstation/patterns/{pattern_id} — 删除用户模式"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            pattern_id = request.match_info["pattern_id"]
            store = self._engine._memory_store
            import aiosqlite
            async with aiosqlite.connect(store.db_path) as db:
                await db.execute(
                    "DELETE FROM user_patterns WHERE id = ? AND user_id = ?",
                    (pattern_id, user.get("sub", "")),
                )
                await db.commit()
            return self._json_response({"ok": True})

        except Exception as e:
            logger.exception("pattern delete 失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    async def _handle_workstation_recent_outcomes(self, request):
        """GET /api/v1/workstation/recent-outcomes — 最近AI产出物"""
        try:
            user = request.get("user")
            if not user:
                return self._json_response({"error": "未登录"}, status=401)

            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)
            limit = int(request.query.get("limit", "10"))
            outcomes: list[dict] = []

            # 1. Completed workflow events
            store = self._engine._memory_store
            events = await store.get_workstation_events(user_id, limit=50, status="active")
            for evt in events:
                if evt["event_type"] == "workflow_completed":
                    ctx = evt.get("context_data", {})
                    outcomes.append({
                        "id": evt["id"],
                        "type": "workflow",
                        "title": evt["title"],
                        "summary": evt["summary"],
                        "created_at": evt["created_at"],
                        "context": ctx,
                    })

            # 2. Recent missions with output
            if self._engine and self._engine._tracer:
                try:
                    missions_raw = await self._engine._tracer.get_recent_missions(
                        limit=limit, org_id=org_id,
                    )
                    for m in missions_raw:
                        output = m.get("content_summary", "")
                        if not output:
                            continue
                        outcomes.append({
                            "id": m.get("mission_id", ""),
                            "type": "mission",
                            "title": (m.get("instruction", "") or "")[:60],
                            "summary": output[:200],
                            "created_at": m.get("started_at", ""),
                            "context": {
                                "agent": m.get("agent", ""),
                                "tokens": m.get("total_tokens", 0),
                            },
                        })
                except Exception:
                    pass

            # Sort by created_at descending, deduplicate
            seen_ids: set[str] = set()
            unique: list[dict] = []
            for o in outcomes:
                if o["id"] not in seen_ids:
                    seen_ids.add(o["id"])
                    unique.append(o)
            unique.sort(key=lambda x: x.get("created_at", ""), reverse=True)

            return self._json_response({"outcomes": unique[:limit]})

        except Exception as e:
            logger.exception("recent outcomes 失败: %s", e)
            return self._json_response({"error": str(e)}, status=500)

    # ── V7.2 每日工位上下文 ──────────────────────────────────────────────────

    async def _dc_position_id(self, request) -> str | None:
        """从当前登录用户取 position_id，失败返回 None。"""
        try:
            user = request.get("user")
            if not user:
                return None
            user_id = user.get("sub", "")
            org_id = self._get_org_id(request)
            user_pos = await self._engine._memory_store.get_user_position(user_id, org_id)
            return user_pos.get("position_id") if user_pos else None
        except Exception:
            return None

    async def _handle_dc_get(self, request) -> Any:
        """GET /api/v1/daily-context?date=YYYY-MM-DD"""
        from core.daily_context import get_full_context
        pos_id = await self._dc_position_id(request)
        if not pos_id:
            return self._json_response({"error": "未分配岗位"}, status=400)
        day = request.rel_url.query.get("date")
        user_id = self._get_user_id(request)
        data = await get_full_context(pos_id, day, user_id=user_id)
        return self._json_response(data)

    async def _handle_dc_priority_add(self, request) -> Any:
        """POST /api/v1/daily-context/priorities"""
        from core.daily_context import add_priority
        pos_id = await self._dc_position_id(request)
        if not pos_id:
            return self._json_response({"error": "未分配岗位"}, status=400)
        body = await request.json()
        text = body.get("text", "").strip()
        if not text:
            return self._json_response({"error": "text 必填"}, status=400)
        user_id = self._get_user_id(request)
        item = await add_priority(
            pos_id, text,
            priority=body.get("priority", "mid"),
            source=body.get("source", "manual"),
            day=body.get("date"),
            user_id=user_id,
        )
        return self._json_response(item)

    async def _handle_dc_priority_update(self, request) -> Any:
        """PATCH /api/v1/daily-context/priorities/{item_id}"""
        from core.daily_context import update_priority
        item_id = request.match_info["item_id"]
        body = await request.json()
        await update_priority(item_id, body)
        return self._json_response({"ok": True})

    async def _handle_dc_priority_delete(self, request) -> Any:
        """DELETE /api/v1/daily-context/priorities/{item_id}"""
        from core.daily_context import delete_priority
        await delete_priority(request.match_info["item_id"])
        return self._json_response({"ok": True})

    async def _handle_dc_schedule_add(self, request) -> Any:
        """POST /api/v1/daily-context/schedule"""
        from core.daily_context import add_schedule
        pos_id = await self._dc_position_id(request)
        if not pos_id:
            return self._json_response({"error": "未分配岗位"}, status=400)
        body = await request.json()
        if not body.get("time") or not body.get("title"):
            return self._json_response({"error": "time 和 title 必填"}, status=400)
        user_id = self._get_user_id(request)
        item = await add_schedule(
            pos_id,
            time=body["time"],
            title=body["title"],
            duration_min=body.get("duration_min", 60),
            type_=body.get("type", "meeting"),
            day=body.get("date"),
            user_id=user_id,
        )
        return self._json_response(item)

    async def _handle_dc_schedule_delete(self, request) -> Any:
        """DELETE /api/v1/daily-context/schedule/{item_id}"""
        from core.daily_context import delete_schedule
        await delete_schedule(request.match_info["item_id"])
        return self._json_response({"ok": True})

    async def _handle_dc_followup_add(self, request) -> Any:
        """POST /api/v1/daily-context/followups"""
        from core.daily_context import add_followup
        pos_id = await self._dc_position_id(request)
        if not pos_id:
            return self._json_response({"error": "未分配岗位"}, status=400)
        body = await request.json()
        text = body.get("text", "").strip()
        if not text:
            return self._json_response({"error": "text 必填"}, status=400)
        user_id = self._get_user_id(request)
        item = await add_followup(
            pos_id, text,
            direction=body.get("direction", "waiting_them"),
            person=body.get("person", ""),
            due_date=body.get("due_date", ""),
            source=body.get("source", "manual"),
            day=body.get("date"),
            user_id=user_id,
        )
        return self._json_response(item)

    async def _handle_dc_followup_update(self, request) -> Any:
        """PATCH /api/v1/daily-context/followups/{item_id}"""
        from core.daily_context import update_followup
        item_id = request.match_info["item_id"]
        body = await request.json()
        await update_followup(item_id, body)
        return self._json_response({"ok": True})

    async def _handle_dc_followup_delete(self, request) -> Any:
        """DELETE /api/v1/daily-context/followups/{item_id}"""
        from core.daily_context import delete_followup
        await delete_followup(request.match_info["item_id"])
        return self._json_response({"ok": True})

    async def _handle_wi_list(self, request) -> Any:
        """GET /api/v1/work-items"""
        from core.daily_context import get_work_items
        pos_id = await self._dc_position_id(request)
        if not pos_id:
            return self._json_response({"error": "未分配岗位"}, status=400)
        items = await get_work_items(pos_id)
        return self._json_response({"items": items})

    async def _handle_wi_add(self, request) -> Any:
        """POST /api/v1/work-items"""
        from core.daily_context import add_work_item
        pos_id = await self._dc_position_id(request)
        if not pos_id:
            return self._json_response({"error": "未分配岗位"}, status=400)
        body = await request.json()
        title = body.get("title", "").strip()
        if not title:
            return self._json_response({"error": "title 必填"}, status=400)
        item = await add_work_item(
            pos_id, title,
            status=body.get("status", "active"),
            progress_pct=body.get("progress_pct", 0),
            due_date=body.get("due_date", ""),
            milestone=body.get("milestone", ""),
            tags=body.get("tags", []),
        )
        return self._json_response(item)

    async def _handle_wi_update(self, request) -> Any:
        """PATCH /api/v1/work-items/{item_id}"""
        from core.daily_context import update_work_item
        item_id = request.match_info["item_id"]
        body = await request.json()
        await update_work_item(item_id, body)
        return self._json_response({"ok": True})

    async def _handle_wi_delete(self, request) -> Any:
        """DELETE /api/v1/work-items/{item_id}"""
        from core.daily_context import delete_work_item
        await delete_work_item(request.match_info["item_id"])
        return self._json_response({"ok": True})

    # ────────────────────────────────────────────────────────────────────────

    async def _handle_dag_status(self, request) -> Any:
        """GET /api/v1/missions/{mission_id}/dag-status — 查询 DAG 节点级执行状态。"""
        mission_id = request.match_info["mission_id"]

        from core.dag_engine import get_dag_state, NodeStatus

        state = get_dag_state(mission_id)
        if not state:
            return self._json_response({
                "mission_id": mission_id,
                "found": False,
                "status": "unknown",
                "nodes": [],
            })

        # 查找该任务关联的审批请求（用于 waiting 节点内联审批）
        approval_map: dict[str, dict] = {}
        if state.status == "paused":
            try:
                mgr = self._get_approval_manager()
                pending = mgr.list_requests(status="pending")
                for req in pending:
                    if req.get("mission_id") == mission_id:
                        node_id = req.get("node_id") or req.get("step_id", "")
                        approval_map[node_id] = {
                            "approval_id": req.get("id", ""),
                            "summary": req.get("summary", ""),
                        }
            except Exception:
                pass

        nodes = []
        for nid, ne in state.node_states.items():
            node_data: dict[str, Any] = {
                "id": nid,
                "status": ne.status.value,
                "duration_ms": int((ne.end_time - ne.start_time) * 1000) if ne.end_time > 0 else 0,
                "error": ne.error or None,
            }
            if ne.result:
                node_data["output_preview"] = (ne.result.content or "")[:500]
                node_data["agent_id"] = ne.result.agent_id
                node_data["tokens_used"] = ne.result.tokens_used
            # 附加审批信息
            if nid in approval_map:
                node_data["approval"] = approval_map[nid]
            nodes.append(node_data)

        return self._json_response({
            "mission_id": mission_id,
            "found": True,
            "workflow_name": state.workflow_name,
            "status": state.status,
            "completed_count": state.completed_count,
            "total_count": state.total_count,
            "nodes": nodes,
        })

    # ── V7: 自定义工具 API ────────────────────────────────

    def _get_custom_tool_manager(self):
        if not hasattr(self, "_custom_tool_mgr"):
            from tools.custom_tools import CustomToolManager
            db_path = str(self._engine.root_dir / "data" / "memories.db") if self._engine else "data/memories.db"
            self._custom_tool_mgr = CustomToolManager(db_path)
        return self._custom_tool_mgr

    async def _handle_custom_tool_templates(self, request) -> Any:
        """GET /api/v1/custom-tools/templates — 获取工具模板列表。"""
        from tools.custom_tools import TOOL_TEMPLATES
        return self._json_response(TOOL_TEMPLATES)

    async def _handle_custom_tools_list(self, request) -> Any:
        """GET /api/v1/custom-tools — 获取自定义工具列表。"""
        auth_user = request.get("user") or {}
        org_id = auth_user.get("org_id", "")
        position_id = request.rel_url.query.get("position_id", "")

        mgr = self._get_custom_tool_manager()
        if position_id:
            tools = await mgr.list_for_position(position_id, org_id)
        else:
            tools = await mgr.list_all(org_id)

        return self._json_response([t.to_dict() for t in tools])

    async def _handle_custom_tool_create(self, request) -> Any:
        """POST /api/v1/custom-tools — 创建自定义工具。"""
        auth_user = request.get("user") or {}
        body = await request.json()

        from tools.custom_tools import CustomTool
        tool = CustomTool(
            id="",
            name=body.get("name", ""),
            tool_name="",
            description=body.get("description", ""),
            template_type=body.get("template_type", "prompt_tool"),
            config=body.get("config", {}),
            position_id=body.get("position_id", ""),
            org_id=auth_user.get("org_id", ""),
            created_by=auth_user.get("sub", ""),
        )

        if not tool.name:
            return self._json_response({"error": "name is required"}, status=400)

        mgr = self._get_custom_tool_manager()
        created = await mgr.create(tool)

        # 注册到 ToolRegistry（如果 ToolProvider 已初始化）
        if self._engine and self._engine._tool_provider:
            try:
                from tools.custom_executor import custom_tool_to_definition, build_custom_handler
                tool_def = custom_tool_to_definition(created)
                handler = build_custom_handler(created, self._engine._llm_client)
                self._engine._tool_provider.registry.register(tool_def, handler)
                logger.info("自定义工具已注册到 Registry: %s", created.tool_name)
            except Exception as e:
                logger.warning("自定义工具注册失败: %s", e)

        return self._json_response(created.to_dict(), status=201)

    async def _handle_custom_tool_update(self, request) -> Any:
        """PUT /api/v1/custom-tools/{tool_id} — 更新自定义工具。"""
        tool_id = request.match_info["tool_id"]
        body = await request.json()

        mgr = self._get_custom_tool_manager()
        ok = await mgr.update(tool_id, body)
        if not ok:
            return self._json_response({"error": "not found"}, status=404)
        return self._json_response({"ok": True})

    async def _handle_custom_tool_delete(self, request) -> Any:
        """DELETE /api/v1/custom-tools/{tool_id} — 删除自定义工具。"""
        tool_id = request.match_info["tool_id"]
        mgr = self._get_custom_tool_manager()

        # 先获取工具名以便从 Registry 注销
        tool = await mgr.get(tool_id)
        ok = await mgr.delete(tool_id)
        if not ok:
            return self._json_response({"error": "not found"}, status=404)

        # 从 ToolRegistry 注销
        if tool and self._engine and self._engine._tool_provider:
            try:
                self._engine._tool_provider.registry.unregister(tool.tool_name)
            except Exception:
                pass

        return self._json_response({"ok": True})

    # ── 语音转写 ──────────────────────────────────────────────

    async def _handle_voice_transcribe(self, request) -> Any:
        """POST /api/v1/voice/transcribe — 上传音频，返回清理后的文本。

        multipart/form-data，字段 audio: 音频文件 (webm/wav/mp3 等)。
        返回: {"raw_text": "...", "cleaned_text": "..."}
        """
        import tempfile
        import os

        try:
            reader = await request.multipart()
        except Exception:
            return self._json_response(
                {"error": "请使用 multipart/form-data 上传音频"}, status=400)

        audio_field = None
        async for field in reader:
            if field.name == "audio":
                audio_field = field
                break

        if not audio_field:
            return self._json_response(
                {"error": "缺少 audio 字段"}, status=400)

        # 读取音频到临时文件
        max_size = 25 * 1024 * 1024  # 25MB
        total = 0
        tmp = tempfile.NamedTemporaryFile(
            suffix=".webm", delete=False,
            dir=str(self._upload_dir or "data/uploads"),
        )
        try:
            while True:
                chunk = await audio_field.read_chunk(8192)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_size:
                    tmp.close()
                    os.unlink(tmp.name)
                    return self._json_response(
                        {"error": "音频文件超过 25MB 限制"}, status=413)
                tmp.write(chunk)
            tmp.close()

            if total < 1000:
                os.unlink(tmp.name)
                return self._json_response(
                    {"error": "音频太短，请重试"}, status=400)

            # ASR 转写
            from core.voice import transcribe_audio, refine_transcript
            raw_text = await transcribe_audio(tmp.name)

            # LLM 润色
            cleaned = raw_text
            llm = getattr(self._engine, '_llm_client', None) if self._engine else None
            if llm and len(raw_text) > 5:
                cleaned = await refine_transcript(llm, raw_text)

            return self._json_response({
                "raw_text": raw_text,
                "cleaned_text": cleaned,
            })
        except Exception as e:
            logger.error("语音转写失败: %s", e)
            return self._json_response(
                {"error": "语音转写失败", "message": str(e)}, status=500)
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass

    # ── 可视化工作流引擎 handlers ────────────────────────

    def _get_wfe(self):
        """获取工作流引擎和存储。"""
        return getattr(self, "_workflow_store", None), getattr(self, "_workflow_engine", None), getattr(self, "_node_registry", None)

    async def _sync_triggers(self, wf) -> None:
        """根据工作流节点同步触发器到统一 TriggerManager。"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return
        await trigger_mgr.sync_from_workflow(wf)

    async def _handle_wfe_node_catalog(self, request) -> Any:
        """GET /api/v1/workflow-engine/nodes — 节点类型目录。"""
        _, _, registry = self._get_wfe()
        if not registry:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        return self._json_response({"nodes": registry.get_catalog()})

    async def _handle_wfe_list(self, request) -> Any:
        """GET /api/v1/workflow-engine/workflows — 列出工作流（按组织隔离）。"""
        store, _, _ = self._get_wfe()
        if not store:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        org_id = self._get_org_id(request)
        user_id = self._get_user_id(request)
        workflows = await store.list_workflows(org_id=org_id, user_id=user_id)
        return self._json_response({"workflows": workflows})

    async def _handle_wfe_create(self, request) -> Any:
        """POST /api/v1/workflow-engine/workflows — 创建工作流（绑定组织和用户）。"""
        store, _, _ = self._get_wfe()
        if not store:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        body = await request.json()
        from core.workflow.types import Workflow as WFModel
        wf = WFModel.from_dict(body)
        org_id = self._get_org_id(request)
        user_id = self._get_user_id(request)
        saved = await store.save_workflow(wf, org_id=org_id, user_id=user_id)
        return self._json_response(saved.to_dict())

    async def _handle_wfe_get(self, request) -> Any:
        """GET /api/v1/workflow-engine/workflows/{wf_id}"""
        store, _, _ = self._get_wfe()
        if not store:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        wf_id = request.match_info["wf_id"]
        wf = await store.get_workflow(wf_id)
        if not wf:
            return self._json_response({"error": "not found"}, status=404)
        return self._json_response(wf.to_dict())

    async def _handle_wfe_update(self, request) -> Any:
        """PUT /api/v1/workflow-engine/workflows/{wf_id}"""
        store, _, _ = self._get_wfe()
        if not store:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        wf_id = request.match_info["wf_id"]
        body = await request.json()
        from core.workflow.types import Workflow as WFModel
        wf = WFModel.from_dict(body)
        wf.id = wf_id
        org_id = self._get_org_id(request)
        user_id = self._get_user_id(request)
        saved = await store.save_workflow(wf, org_id=org_id, user_id=user_id)
        # 自动注册/注销定时和 Webhook 触发器
        await self._sync_triggers(saved)
        return self._json_response(saved.to_dict())

    async def _handle_wfe_delete(self, request) -> Any:
        """DELETE /api/v1/workflow-engine/workflows/{wf_id}"""
        store, _, _ = self._get_wfe()
        if not store:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        wf_id = request.match_info["wf_id"]
        # 删除前注销触发器
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if trigger_mgr:
            await trigger_mgr.delete_by_workflow(wf_id)
        ok = await store.delete_workflow(wf_id)
        if not ok:
            return self._json_response({"error": "not found"}, status=404)
        return self._json_response({"ok": True})

    async def _handle_wfe_execute(self, request) -> Any:
        """POST /api/v1/workflow-engine/workflows/{wf_id}/execute — 执行工作流。"""
        store, engine, _ = self._get_wfe()
        if not store or not engine:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        wf_id = request.match_info["wf_id"]
        wf = await store.get_workflow(wf_id)
        if not wf:
            return self._json_response({"error": "not found"}, status=404)
        body = await request.json() if request.can_read_body else {}
        trigger_data = body.get("triggerData", [{}])
        variables = body.get("variables", {})
        # 自动加载 Pin Data，执行时跳过已固定数据的节点
        pinned_data = await store.list_pinned_nodes(wf_id)

        # 设置节点状态回调 → 写入工作动态（审批等待等实时事件）
        user_id = self._get_user_id(request)
        emitter = getattr(self, '_wf_event_emitter', None)
        if emitter and user_id:
            wf_name = wf.name or wf_id
            async def _node_change_cb(exec_id, node_id, node_name, node_type, status, output=None, error=None):
                try:
                    await emitter.on_node_status_change(
                        user_id=user_id,
                        execution_id=exec_id,
                        workflow_name=wf_name,
                        node_id=node_id,
                        node_name=node_name,
                        node_type=node_type,
                        status=status,
                        output=output,
                        error=error,
                    )
                except Exception:
                    pass
            engine._on_node_change = _node_change_cb

        try:
            state = await asyncio.wait_for(
                engine.execute(
                    wf, trigger_data=trigger_data, variables=variables,
                    pinned_data=pinned_data if pinned_data else None,
                ),
                timeout=280,  # 4分40秒，留余量给前端5分钟超时
            )
        except asyncio.TimeoutError:
            engine._on_node_change = None
            return self._json_response(
                {"error": "工作流执行超时（超过 280 秒），请简化工作流或检查节点配置"}, status=504)

        engine._on_node_change = None  # 清理回调，避免跨请求泄漏

        # 保存执行记录
        org_id = self._get_org_id(request)
        await store.save_execution(
            state.execution_id, wf_id, state.status,
            data=state.to_dict(), trigger_data=body,
            user_id=user_id, org_id=org_id,
        )

        # 写入工作动态事件
        emitter = getattr(self, '_wf_event_emitter', None)
        if emitter and user_id:
            try:
                wf_name = wf.name if hasattr(wf, 'name') else wf_id
                total_nodes = len(state.node_states) if hasattr(state, 'node_states') else 0
                duration = (state.end_time - state.start_time) if state.end_time and state.start_time else 0
                await emitter.on_workflow_completed(
                    user_id=user_id,
                    execution_id=state.execution_id,
                    workflow_name=wf_name,
                    status=state.status,
                    total_nodes=total_nodes,
                    duration_seconds=duration,
                )
            except Exception as e:
                logger.debug("工作流事件写入跳过: %s", e)

        return self._json_response(state.to_dict())

    async def _handle_wfe_executions(self, request) -> Any:
        """GET /api/v1/workflow-engine/executions — 执行记录列表。"""
        store, _, _ = self._get_wfe()
        if not store:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        wf_id = request.query.get("workflowId", "")
        limit = int(request.query.get("limit", "20"))
        records = await store.list_executions(wf_id, limit)
        return self._json_response({"executions": records})

    async def _handle_wfe_execution_get(self, request) -> Any:
        """GET /api/v1/workflow-engine/executions/{exec_id} — 单次执行完整详情（含节点数据）。"""
        store, _, _ = self._get_wfe()
        if not store:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        exec_id = request.match_info["exec_id"]

        # 优先从内存注册表取（执行刚结束时最新）
        from core.workflow.engine import get_execution_state
        state = get_execution_state(exec_id)
        if state:
            return self._json_response(state.to_dict())

        # 内存中没有则从 DB 取
        import json as _json
        record = await store.get_execution(exec_id)
        if not record:
            return self._json_response({"error": "not found"}, status=404)
        data = _json.loads(record.get("data") or "{}")
        return self._json_response(data)

    async def _handle_wfe_test_node(self, request) -> Any:
        """POST /api/v1/workflow-engine/test-node — 单节点测试执行（调试用）。

        Body:
            {
                "nodeType": "ai",
                "parameters": { ... },
                "inputData": [ { ... } ]   // 可选模拟输入
            }
        """
        _, engine, _ = self._get_wfe()
        if not engine:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        body = await request.json()
        node_type = body.get("nodeType", "")
        parameters = body.get("parameters", {})
        input_data = body.get("inputData", None)
        result = await engine.execute_single_node(node_type, parameters, input_data)
        return self._json_response(result)

    async def _handle_wfe_pinned_list(self, request) -> Any:
        """GET /api/v1/workflow-engine/workflows/{wf_id}/pinned — 查询已 Pin 的节点。"""
        store, _, _ = self._get_wfe()
        if not store:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        wf_id = request.match_info["wf_id"]
        pinned = await store.list_pinned_nodes(wf_id)
        return self._json_response({"pinned": {k: len(v) for k, v in pinned.items()}})

    async def _handle_wfe_pin(self, request) -> Any:
        """POST /api/v1/workflow-engine/workflows/{wf_id}/nodes/{node_id}/pin — 固定节点数据。

        Body: { "data": [...] }   // 要 Pin 的数据数组
        """
        store, _, _ = self._get_wfe()
        if not store:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        wf_id = request.match_info["wf_id"]
        node_id = request.match_info["node_id"]
        body = await request.json()
        data = body.get("data", [])
        await store.pin_node_data(wf_id, node_id, data)
        return self._json_response({"ok": True, "nodeId": node_id, "items": len(data)})

    async def _handle_wfe_unpin(self, request) -> Any:
        """DELETE /api/v1/workflow-engine/workflows/{wf_id}/nodes/{node_id}/pin — 取消固定。"""
        store, _, _ = self._get_wfe()
        if not store:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)
        wf_id = request.match_info["wf_id"]
        node_id = request.match_info["node_id"]
        ok = await store.unpin_node_data(wf_id, node_id)
        return self._json_response({"ok": ok})

    # ── 审批恢复 ────────────────────────────────────────────────

    async def _handle_wfe_approve(self, request) -> Any:
        """POST /api/v1/workflow-engine/executions/{exec_id}/approve — 审批恢复。

        Body:
            {
                "nodeId": "approval-node-id",
                "approved": true,
                "feedback": "Looks good, approved."
            }
        """
        store, engine, _ = self._get_wfe()
        if not store or not engine:
            return self._json_response({"error": "Workflow engine not initialized"}, status=503)

        exec_id = request.match_info["exec_id"]
        body = await request.json()
        node_id = body.get("nodeId", "")
        approved = body.get("approved", False)
        feedback = body.get("feedback", "")

        if not node_id:
            return self._json_response({"error": "nodeId is required"}, status=400)

        # 获取工作流定义以恢复执行
        from core.workflow.engine import get_execution_state
        state = get_execution_state(exec_id)
        if not state:
            return self._json_response({"error": "Execution not found"}, status=404)

        wf = await store.get_workflow(state.workflow_id)

        result = await engine.resume_approval(
            execution_id=exec_id,
            node_id=node_id,
            approved=approved,
            feedback=feedback,
            workflow=wf,
        )

        if not result:
            return self._json_response({"error": "Execution not found"}, status=404)

        # 更新执行记录
        await store.save_execution(
            result.execution_id, state.workflow_id, result.status,
            data=result.to_dict(), trigger_data={"trigger": "approval_resume"},
        )

        return self._json_response(result.to_dict())

    # ── Webhook / Schedule 处理 ────────────────────────────────

    async def _handle_webhook(self, request) -> Any:
        """POST/GET /api/v1/webhooks/{path} — Webhook 统一入口。"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)

        path = "/" + request.match_info.get("path", "").strip("/")
        method = request.method

        # 解析请求体
        body = {}
        if request.can_read_body:
            try:
                body = await request.json()
            except Exception:
                body = {"raw": await request.text()}

        # 收集 headers 和 query
        headers = dict(request.headers)
        query = dict(request.query)

        result = await trigger_mgr.handle_webhook(path, method, body, headers, query)
        status_code = result.pop("status", 200)
        return self._json_response(result, status=status_code)

    async def _handle_wfe_schedules(self, request) -> Any:
        """GET /api/v1/workflow-engine/schedules — 当前定时任务列表。"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)

        triggers = await trigger_mgr.list_triggers()
        items = [t.to_dict() for t in triggers]
        return self._json_response({"schedules": items, "triggers": items})

    # ── 触发器 CRUD 端点 ──────────────────────────────────

    async def _handle_trigger_list(self, request) -> Any:
        """GET /api/v1/triggers — 触发器列表（按组织隔离：只返回属于本org工作流的触发器）。"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)
        workflow_id = request.query.get("workflow_id", "")
        triggers = await trigger_mgr.list_triggers(workflow_id=workflow_id)
        # 按 org 隔离：只返回属于当前用户 org 的工作流所关联的触发器
        org_id = self._get_org_id(request)
        if org_id:
            store, _, _ = self._get_wfe()
            if store:
                org_wfs = await store.list_workflows(org_id=org_id)
                org_wf_ids = {w["id"] for w in org_wfs}
                triggers = [t for t in triggers if t.workflow_id in org_wf_ids]
        return self._json_response({"triggers": [t.to_dict() for t in triggers]})

    async def _handle_trigger_create(self, request) -> Any:
        """POST /api/v1/triggers — 创建触发器。"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)
        body = await request.json()

        # 支持自然语言快捷创建
        text = body.pop("text", "")
        if text and not body.get("cron_expression") and not body.get("rule"):
            from scheduler.parse_schedule import parse_schedule
            parsed = parse_schedule(text)
            if not parsed:
                return self._json_response(
                    {"error": "Unable to parse schedule from text"}, status=400)
            body.setdefault("rule", "cron")
            body.setdefault("cron_expression", parsed["cron"])
            body.setdefault("name", parsed.get("task_name", ""))

        from core.workflow.trigger import WorkflowTrigger
        trg = WorkflowTrigger.from_dict(body)
        created = await trigger_mgr.create(trg)
        return self._json_response(created.to_dict())

    async def _handle_trigger_get(self, request) -> Any:
        """GET /api/v1/triggers/{trigger_id}"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)
        trigger_id = request.match_info["trigger_id"]
        trg = await trigger_mgr.get(trigger_id)
        if not trg:
            return self._json_response({"error": "not found"}, status=404)
        return self._json_response(trg.to_dict())

    async def _handle_trigger_update(self, request) -> Any:
        """PUT /api/v1/triggers/{trigger_id}"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)
        trigger_id = request.match_info["trigger_id"]
        existing = await trigger_mgr.get(trigger_id)
        if not existing:
            return self._json_response({"error": "not found"}, status=404)
        body = await request.json()
        # 合并更新: 先转 dict, 合并, 再重建以确保类型正确
        from core.workflow.trigger import WorkflowTrigger
        merged = existing.to_dict()
        merged.update(body)
        merged["id"] = trigger_id  # 确保 id 不被覆盖
        updated_trg = WorkflowTrigger.from_dict(merged)
        updated = await trigger_mgr.update(updated_trg)
        return self._json_response(updated.to_dict())

    async def _handle_trigger_delete(self, request) -> Any:
        """DELETE /api/v1/triggers/{trigger_id}"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)
        trigger_id = request.match_info["trigger_id"]
        ok = await trigger_mgr.delete(trigger_id)
        if not ok:
            return self._json_response({"error": "not found"}, status=404)
        return self._json_response({"ok": True})

    async def _handle_trigger_pause(self, request) -> Any:
        """POST /api/v1/triggers/{trigger_id}/pause"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)
        trigger_id = request.match_info["trigger_id"]
        trg = await trigger_mgr.pause(trigger_id)
        if not trg:
            return self._json_response({"error": "not found"}, status=404)
        return self._json_response(trg.to_dict())

    async def _handle_trigger_resume(self, request) -> Any:
        """POST /api/v1/triggers/{trigger_id}/resume"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)
        trigger_id = request.match_info["trigger_id"]
        trg = await trigger_mgr.resume(trigger_id)
        if not trg:
            return self._json_response({"error": "not found"}, status=404)
        return self._json_response(trg.to_dict())

    async def _handle_trigger_execute(self, request) -> Any:
        """POST /api/v1/triggers/{trigger_id}/execute — 手动触发一次。"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)
        trigger_id = request.match_info["trigger_id"]
        trg = await trigger_mgr.get(trigger_id)
        if not trg:
            return self._json_response({"error": "not found"}, status=404)
        await trigger_mgr._execute_trigger(trg)
        return self._json_response({"ok": True, "trigger": trg.to_dict()})

    async def _handle_webhook_logs(self, request) -> Any:
        """GET /api/v1/triggers/webhook-logs — Webhook 调用日志。"""
        trigger_mgr = getattr(self, "_trigger_manager", None)
        if not trigger_mgr:
            return self._json_response({"error": "Trigger manager not initialized"}, status=503)
        limit = int(request.query.get("limit", "50"))
        logs = trigger_mgr.get_webhook_logs(limit=limit)
        return self._json_response({"logs": logs})

    async def _handle_wfe_generate(self, request) -> Any:
        """POST /api/v1/workflow-engine/generate — AI 生成工作流。

        Body:
          prompt: str — 用户自然语言描述
          history: list[dict] — 多轮对话历史 (可选)
          mindmap: str — 思维导图文本 (可选，Markdown 格式)

        Returns:
          workflow: dict — 完整工作流 JSON (可直接保存)
          explanation: str — AI 对工作流设计的解释
        """
        body = await request.json()
        prompt = body.get("prompt", "").strip()
        history = body.get("history", [])
        mindmap = body.get("mindmap", "")

        if not prompt and not mindmap:
            return self._json_response({"error": "prompt or mindmap is required"}, status=400)

        llm = self._engine._llm_client if self._engine else None
        if not llm:
            return self._json_response({"error": "LLM not initialized"}, status=503)

        # 获取可用节点类型供 AI 参考
        _, _, registry = self._get_wfe()
        node_catalog = []
        if registry:
            for nt in registry.get_catalog():
                node_catalog.append({
                    "name": nt["name"],
                    "displayName": nt["displayName"],
                    "description": nt["description"],
                    "group": nt["group"],
                    "inputs": nt.get("inputs", []),
                    "outputs": nt.get("outputs", []),
                    "outputNames": nt.get("outputNames", []),
                })

        system_prompt = f"""你是一个工作流设计专家。根据用户的描述生成可视化工作流 JSON。

## 可用节点类型
{json.dumps(node_catalog, ensure_ascii=False, indent=2)}

## 工作流 JSON 格式
```json
{{
  "name": "工作流名称",
  "description": "工作流描述",
  "nodes": [
    {{
      "id": "唯一ID如node_1",
      "type": "节点类型名(从上面的name字段选)",
      "name": "节点显示名",
      "position": [x坐标, y坐标],
      "parameters": {{}}
    }}
  ],
  "connections": [
    {{
      "source": "源节点id",
      "sourceOutput": 0,
      "target": "目标节点id",
      "targetInput": 0
    }}
  ]
}}
```

## 关键规则
1. 每个工作流必须以一个 trigger 节点开头 (manualTrigger / webhookTrigger / scheduleTrigger)
2. 用 "set" 节点设置初始数据，用 "ai" 节点进行 AI 处理（支持 generate/classify/extract/summarize/route 操作）
3. 用 "if" 节点做条件分支（输出0=true, 输出1=false），用 "switch" 节点做多路分发（最多3路+1 fallback）
4. 用 "approval" 节点做人工审批（输出0=approved, 输出1=rejected）
5. 用 "notification" 节点发送通知
6. 用 "code" 节点执行自定义 Python 代码（代码中使用 return 返回结果）
7. 用 "loop" 节点循环处理（输出0=loop body, 输出1=done）
8. 节点 position 从左到右排列，x 间隔约 250，分支时 y 方向展开
9. AI 节点的 parameters 示例:
   - generate: {{"operation":"generate","prompt":"你的提示词"}}
   - classify: {{"operation":"classify","instruction":"分类说明","categories":"cat1,cat2,cat3"}}
   - extract: {{"operation":"extract","instruction":"提取说明","extractionSchema":"{{\\"field\\":\\"描述\\"}}"}}
10. If 节点的 conditions 参数: {{"mode":"rules","conditions":"{{\\"combineMode\\":\\"AND\\",\\"rules\\":[{{\\"field\\":\\"xxx\\",\\"operator\\":\\"gte\\",\\"value\\":\\"60\\"}}]}}"}}
11. Switch 节点 value 模式: {{"mode":"value","routeField":"category","routeValues":"val1, val2, val3"}}

## 输出格式
用 JSON 包裹在 ```json ... ``` 代码块中返回，格式:
```json
{{
  "workflow": {{ ... 完整工作流 JSON ... }},
  "explanation": "对工作流设计的简要说明"
}}
```"""

        # 构建消息
        messages = []
        for h in history:
            messages.append({"role": h.get("role", "user"), "content": h.get("content", "")})

        user_content = prompt
        if mindmap:
            user_content = f"请基于以下业务流程图生成工作流。流程图描述了业务的各个步骤、判断条件和分支走向，请将每个步骤转化为对应的工作流节点，保留流程图中的条件判断和分支逻辑：\n\n{mindmap}"
            if prompt:
                user_content += f"\n\n补充说明：{prompt}"

        messages.append({"role": "user", "content": user_content})

        try:
            resp = await llm.chat(
                model_alias="default",
                system=system_prompt,
                messages=messages,
                temperature=0.3,
                max_tokens=4096,
            )
            raw = resp.content if hasattr(resp, "content") else str(resp)

            # 解析 JSON
            import re as _re_mod
            json_match = _re_mod.search(r'```json\s*(.*?)\s*```', raw, _re_mod.DOTALL)
            if json_match:
                parsed = json.loads(json_match.group(1))
                workflow = parsed.get("workflow", parsed)
                explanation = parsed.get("explanation", "")
            else:
                try:
                    parsed = json.loads(raw)
                    workflow = parsed.get("workflow", parsed)
                    explanation = parsed.get("explanation", "")
                except json.JSONDecodeError:
                    return self._json_response({
                        "error": "AI response parsing failed",
                        "raw": raw[:2000],
                    }, status=422)

            # 确保 workflow 有必要的字段
            if "nodes" not in workflow:
                return self._json_response({"error": "Generated workflow missing nodes", "raw": raw[:2000]}, status=422)

            return self._json_response({
                "workflow": workflow,
                "explanation": explanation,
                "raw": raw[:3000],
            })

        except Exception as e:
            logger.error("Workflow generation failed: %s", e)
            return self._json_response({"error": f"Generation failed: {str(e)}"}, status=500)

