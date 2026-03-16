"""
AgentForge V3 — 飞书通道

飞书机器人消息收发，基于 httpx 调用飞书开放平台 API。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from datetime import datetime
from typing import Any

from channels.base import BaseChannel
from core.models import UnifiedMessage

logger = logging.getLogger(__name__)


class FeishuChannel(BaseChannel):
    """
    飞书机器人通道。

    功能:
    - HTTP 回调接收消息
    - 签名验证
    - Tenant Access Token 自动刷新
    - 富文本消息卡片构建与发送
    - 主动通知（审批、心跳报告等）
    """

    def __init__(self, config: dict):
        super().__init__(config)
        self.channel_type = "feishu"
        self.app_id: str = os.environ.get(config.get("app_id_env", "FEISHU_APP_ID"), "")
        self.app_secret: str = os.environ.get(config.get("app_secret_env", "FEISHU_APP_SECRET"), "")
        self.api_base = "https://open.feishu.cn/open-apis"
        self._tenant_token: str = ""
        self._token_expire: float = 0

    # ── Token 管理 ────────────────────────────────────────

    async def _ensure_token(self) -> str:
        """确保 tenant_access_token 有效，过期则自动刷新。"""
        if self._tenant_token and time.time() < self._token_expire:
            return self._tenant_token

        if not self.app_id or not self.app_secret:
            logger.warning("飞书 app_id/app_secret 未配置，跳过 Token 获取")
            return ""

        try:
            import httpx

            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    f"{self.api_base}/auth/v3/tenant_access_token/internal",
                    json={"app_id": self.app_id, "app_secret": self.app_secret},
                )
                data = resp.json()

            if data.get("code") == 0:
                self._tenant_token = data["tenant_access_token"]
                # 提前 5 分钟刷新
                self._token_expire = time.time() + data.get("expire", 7200) - 300
                logger.info("飞书 tenant_access_token 刷新成功")
            else:
                logger.error("飞书 Token 获取失败: %s", data.get("msg", ""))

        except Exception as e:
            logger.error("飞书 Token 请求异常: %s", e)

        return self._tenant_token

    # ── 签名验证 ────────────────────────────────────────

    def verify_signature(self, timestamp: str, body: str, signature: str) -> bool:
        """验证飞书回调签名。"""
        if not self.app_secret:
            return False
        msg = f"{timestamp}{self.app_secret}{body}"
        expected = hashlib.sha256(msg.encode("utf-8")).hexdigest()
        return hmac.compare_digest(signature, expected)

    # ── 接收消息 ────────────────────────────────────────

    async def receive(self, raw_message: dict) -> UnifiedMessage:
        """
        将飞书回调消息转为 UnifiedMessage。

        raw_message 格式 (简化):
        {
            "event": {
                "sender": {"open_id": "...", "name": "..."},
                "message": {"content": "...", "chat_id": "..."},
            }
        }
        """
        event = raw_message.get("event", {})
        sender = event.get("sender", {})
        message = event.get("message", {})

        # 提取文本内容
        content = ""
        msg_content = message.get("content", "")
        if isinstance(msg_content, str):
            try:
                parsed = json.loads(msg_content)
                content = parsed.get("text", msg_content)
            except json.JSONDecodeError:
                content = msg_content
        else:
            content = str(msg_content)

        # 提取 @agent 指令
        agent_target, cleaned = self.extract_agent_target(content)

        return UnifiedMessage(
            source="feishu",
            channel="feishu",
            user_id=sender.get("open_id", "unknown"),
            user_name=sender.get("name", "飞书用户"),
            content=cleaned,
            agent_target=agent_target,
            timestamp=datetime.now().isoformat(),
            session_id=sender.get("open_id", ""),
            metadata={
                "chat_id": message.get("chat_id", ""),
                "message_id": message.get("message_id", ""),
            },
        )

    # ── 发送消息 ────────────────────────────────────────

    async def send(
        self,
        user_id: str,
        content: str,
        metadata: dict | None = None,
        agent_name: str | None = None,
    ) -> bool:
        """
        发送消息卡片到飞书。

        优先使用 chat_id (群聊)，其次 open_id (私聊)。
        """
        metadata = metadata or {}
        card = self.build_message_card(content, metadata, agent_name)

        # 确定接收者
        chat_id = metadata.get("chat_id", "")
        receive_id = chat_id or user_id
        receive_id_type = "chat_id" if chat_id else "open_id"

        return await self._send_card(receive_id, receive_id_type, card)

    async def _send_card(
        self,
        receive_id: str,
        receive_id_type: str,
        card: dict,
    ) -> bool:
        """调用飞书 im/v1/messages API 发送消息卡片。"""
        token = await self._ensure_token()
        if not token:
            logger.warning("飞书 Token 无效，消息发送跳过")
            return False

        try:
            import httpx

            payload = {
                "receive_id": receive_id,
                "msg_type": "interactive",
                "content": json.dumps(card, ensure_ascii=False),
            }

            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.post(
                    f"{self.api_base}/im/v1/messages",
                    params={"receive_id_type": receive_id_type},
                    headers={"Authorization": f"Bearer {token}"},
                    json=payload,
                )
                data = resp.json()

            if data.get("code") == 0:
                msg_id = data.get("data", {}).get("message_id", "")
                logger.info("飞书消息发送成功: to=%s msg_id=%s", receive_id, msg_id)
                return True
            else:
                logger.error("飞书消息发送失败: code=%s msg=%s", data.get("code"), data.get("msg"))
                return False

        except Exception as e:
            logger.error("飞书消息发送异常: %s", e)
            return False

    # ── 消息卡片构建 ────────────────────────────────────

    def build_message_card(
        self,
        content: str,
        metadata: dict | None = None,
        agent_name: str | None = None,
    ) -> dict:
        """构建飞书消息卡片。"""
        metadata = metadata or {}

        footer_text = (
            f"Tokens: {metadata.get('tokens_used', 0)} | "
            f"Model: {metadata.get('model', '')} | "
            f"Duration: {metadata.get('duration', 0):.1f}s"
        )

        return {
            "config": {"wide_screen_mode": True},
            "header": {
                "template": "blue",
                "title": {
                    "content": agent_name or "AgentForge",
                    "tag": "plain_text",
                },
            },
            "elements": [
                {"tag": "markdown", "content": content},
                {"tag": "note", "elements": [
                    {"tag": "plain_text", "content": footer_text},
                ]},
            ],
        }

    # ── 主动通知 ────────────────────────────────────────

    async def send_notification(
        self,
        chat_id: str,
        title: str,
        content: str,
        level: str = "info",
    ) -> bool:
        """发送主动通知（心跳报告、审批提醒等）。"""
        color_map = {"info": "blue", "warning": "orange", "error": "red"}

        card = {
            "config": {"wide_screen_mode": True},
            "header": {
                "template": color_map.get(level, "blue"),
                "title": {"content": title, "tag": "plain_text"},
            },
            "elements": [
                {"tag": "markdown", "content": content},
            ],
        }

        return await self._send_card(chat_id, "chat_id", card)

    async def close(self) -> None:
        """清理资源。"""
        self._tenant_token = ""
        self._token_expire = 0
