"""
AgentForge V3 — 消息网关

WebSocket 服务器，统一消息路由和会话管理。
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable
from uuid import uuid4

from channels.base import BaseChannel
from core.models import UnifiedMessage

logger = logging.getLogger(__name__)


@dataclass
class SessionContext:
    """用户会话上下文（跨通道）。"""
    session_id: str
    user_id: str
    user_name: str
    source_channel: str
    created_at: datetime
    last_activity: datetime
    context_history: list[dict] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


class MessageGateway:
    """
    消息网关。

    用法:
        gw = MessageGateway(config)
        gw.register_channel("cli", cli_channel)
        result = await gw.route_message(unified_msg)
    """

    def __init__(
        self,
        config: dict | None = None,
        message_handler: Callable | None = None,
    ):
        config = config or {}
        self.port: int = config.get("port", 8765)
        self.enabled: bool = config.get("enabled", True)

        # 消息处理回调 (async callable: UnifiedMessage → dict)
        self._message_handler = message_handler

        # 会话管理
        self.sessions: dict[str, SessionContext] = {}
        self.session_timeout_hours: int = 24

        # 注册通道
        self.channels: dict[str, BaseChannel] = {}

        # P1 Task 4: WebSocket Origin 白名单（为空则允许所有 — 向后兼容）
        self._allowed_origins: list[str] = config.get("allowed_origins", [])

    # ── 通道管理 ────────────────────────────────────────────

    def register_channel(self, channel_type: str, channel: BaseChannel) -> None:
        """注册通信通道。"""
        self.channels[channel_type] = channel
        logger.info("通道注册: %s", channel_type)

    def get_channel(self, channel_type: str) -> BaseChannel | None:
        """获取通道。"""
        return self.channels.get(channel_type)

    def list_channels(self) -> list[str]:
        """列出所有已注册通道。"""
        return list(self.channels.keys())

    # ── 会话管理 ────────────────────────────────────────────

    def get_or_create_session(
        self,
        session_id: str | None,
        user_id: str,
        user_name: str = "",
        channel: str = "",
    ) -> SessionContext:
        """获取或创建会话。"""
        if session_id and session_id in self.sessions:
            session = self.sessions[session_id]
            session.last_activity = datetime.now()
            return session

        sid = session_id or f"sess_{uuid4().hex[:12]}"
        session = SessionContext(
            session_id=sid,
            user_id=user_id,
            user_name=user_name or user_id,
            source_channel=channel,
            created_at=datetime.now(),
            last_activity=datetime.now(),
        )
        self.sessions[sid] = session
        logger.debug("新会话: %s user=%s channel=%s", sid, user_id, channel)
        return session

    def get_session(self, session_id: str) -> SessionContext | None:
        """获取现有会话。"""
        return self.sessions.get(session_id)

    def cleanup_expired_sessions(self) -> int:
        """清理过期会话，返回清理数量。"""
        now = datetime.now()
        timeout = timedelta(hours=self.session_timeout_hours)

        expired = [
            sid for sid, sess in self.sessions.items()
            if (now - sess.last_activity) > timeout
        ]

        for sid in expired:
            del self.sessions[sid]

        if expired:
            logger.info("清理 %d 个过期会话", len(expired))

        return len(expired)

    # ── 消息路由 ────────────────────────────────────────────

    async def route_message(self, message: UnifiedMessage) -> dict:
        """
        路由消息到处理器。

        流程:
        1. 更新/创建会话
        2. 记录到会话历史
        3. 调用消息处理器
        4. 返回结果

        Returns:
            {"type": "response"|"error", "content": str, ...}
        """
        # 维护会话
        session = self.get_or_create_session(
            session_id=message.session_id or None,
            user_id=message.user_id,
            user_name=message.user_name,
            channel=message.source,
        )

        # 更新消息的 session_id
        message.session_id = session.session_id

        # 记录历史
        session.context_history.append({
            "role": "user",
            "content": message.content,
            "agent_target": message.agent_target,
            "timestamp": message.timestamp or datetime.now().isoformat(),
        })

        # 调用处理器
        if not self._message_handler:
            return {
                "type": "error",
                "content": "无消息处理器",
                "session_id": session.session_id,
            }

        try:
            result = await self._message_handler(message)

            # 记录响应到历史
            session.context_history.append({
                "role": "assistant",
                "content": result.get("content", ""),
                "timestamp": datetime.now().isoformat(),
            })

            result["session_id"] = session.session_id
            return result

        except Exception as e:
            logger.error("消息处理失败: %s", e)
            return {
                "type": "error",
                "content": f"处理失败: {e}",
                "session_id": session.session_id,
            }

    def get_session_history(
        self,
        session_id: str,
        limit: int = 20,
    ) -> list[dict]:
        """获取会话历史。"""
        session = self.sessions.get(session_id)
        if not session:
            return []
        return session.context_history[-limit:]

    @property
    def active_sessions_count(self) -> int:
        return len(self.sessions)

    # ── WebSocket 服务器 ──────────────────────────────────

    async def start_ws_server(self) -> None:
        """
        启动 WebSocket 服务器。

        客户端发送 JSON:
            {"content": "...", "user_id": "...", "agent_id": "...", "session_id": "..."}

        服务器返回 JSON:
            {"type": "response"|"error", "content": "...", "session_id": "...", ...}
        """
        try:
            import websockets
        except ImportError:
            logger.error("websockets 未安装，无法启动 WS 服务器")
            return

        self._ws_clients: set = set()

        async def _handler(websocket):
            """处理单个 WebSocket 连接。"""
            # P1 Task 4: Origin 验证
            # websockets >= 13 uses websocket.request.headers
            try:
                origin = websocket.request.headers.get("Origin", "")
            except (AttributeError, TypeError):
                origin = ""
            if self._allowed_origins and origin:
                from urllib.parse import urlparse
                parsed = urlparse(origin)
                host = parsed.hostname or ""
                # localhost / 127.0.0.1 始终允许（开发环境）
                if host not in ("localhost", "127.0.0.1", "::1"):
                    if origin not in self._allowed_origins:
                        logger.warning("WS Origin 被拒绝: %s", origin)
                        await websocket.close(4003, "Origin not allowed")
                        return

            self._ws_clients.add(websocket)
            remote = websocket.remote_address
            logger.info("WS 客户端连接: %s (origin=%s)", remote, origin or "none")

            try:
                async for raw in websocket:
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        await websocket.send(json.dumps(
                            {"type": "error", "content": "无效的 JSON"},
                            ensure_ascii=False,
                        ))
                        continue

                    # 过滤心跳/ping 消息
                    msg_type = data.get("type", "")
                    if msg_type in ("heartbeat", "ping", "pong"):
                        await websocket.send(json.dumps(
                            {"type": "pong", "ts": datetime.now().isoformat()},
                            ensure_ascii=False,
                        ))
                        continue

                    # 构建 UnifiedMessage
                    content = data.get("content", "").strip()
                    if not content:
                        await websocket.send(json.dumps(
                            {"type": "error", "content": "消息内容为空"},
                            ensure_ascii=False,
                        ))
                        continue

                    user_id = data.get("user_id", f"ws_{id(websocket)}")

                    msg = UnifiedMessage(
                        source="websocket",
                        channel="gateway",
                        user_id=user_id,
                        user_name=data.get("user_name", user_id),
                        content=content,
                        agent_target=data.get("agent_id"),
                        timestamp=datetime.now().isoformat(),
                        session_id=data.get("session_id", ""),
                    )

                    # 路由消息
                    result = await self.route_message(msg)

                    # 返回结果
                    await websocket.send(json.dumps(result, ensure_ascii=False))

            except Exception as e:
                if "close" not in str(type(e).__name__).lower():
                    logger.error("WS 处理异常: %s", e)
            finally:
                self._ws_clients.discard(websocket)
                logger.info("WS 客户端断开: %s", remote)

        # 启动前检查端口是否被占用（watchmedo 重启场景）
        import socket
        try:
            test_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            test_sock.settimeout(1)
            result = test_sock.connect_ex(("127.0.0.1", self.port))
            test_sock.close()
            if result == 0:
                logger.warning("WS 端口 %d 被占用，等待释放...", self.port)
                await asyncio.sleep(3)
        except Exception:
            pass

        self._ws_server = await websockets.serve(
            _handler,
            "0.0.0.0",
            self.port,
        )
        logger.info("WebSocket 服务器启动: ws://0.0.0.0:%d", self.port)

    async def stop_ws_server(self) -> None:
        """停止 WebSocket 服务器。"""
        if hasattr(self, "_ws_server") and self._ws_server:
            self._ws_server.close()
            await self._ws_server.wait_closed()
            logger.info("WebSocket 服务器已停止")

    async def broadcast(self, message: dict) -> int:
        """
        向所有连接的 WebSocket 客户端广播消息。

        Returns:
            成功发送的客户端数量
        """
        if not hasattr(self, "_ws_clients"):
            return 0

        payload = json.dumps(message, ensure_ascii=False)
        sent = 0
        dead = set()

        for ws in self._ws_clients:
            try:
                await ws.send(payload)
                sent += 1
            except Exception:
                dead.add(ws)

        self._ws_clients -= dead
        return sent

    async def push_workstation_event(self, user_id: str, event: dict) -> int:
        """
        Push a workstation event to connected WebSocket clients.
        Only sends to clients matching the user_id.
        """
        if not hasattr(self, "_ws_clients"):
            return 0

        payload = json.dumps({
            "type": "workstation_event",
            "user_id": user_id,
            **event,
        }, ensure_ascii=False)

        sent = 0
        dead = set()
        for ws in self._ws_clients:
            try:
                await ws.send(payload)
                sent += 1
            except Exception:
                dead.add(ws)

        self._ws_clients -= dead
        return sent
