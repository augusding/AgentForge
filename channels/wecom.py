"""
AgentForge V3 — 企业微信通道

企业微信机器人消息收发，基于 httpx 调用企业微信 API。
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from typing import Any

from channels.base import BaseChannel
from core.models import UnifiedMessage

logger = logging.getLogger(__name__)


class WeComChannel(BaseChannel):
    """
    企业微信通道。

    功能:
    - 接收企微回调消息
    - Access Token 自动刷新
    - 文本/Markdown 消息发送
    - 主动通知推送
    """

    def __init__(self, config: dict):
        super().__init__(config)
        self.channel_type = "wecom"
        self.corp_id: str = os.environ.get(config.get("corp_id_env", "WECOM_CORP_ID"), "")
        self.agent_id_str: str = os.environ.get(config.get("agent_id_env", "WECOM_AGENT_ID"), "")
        self.secret: str = os.environ.get(config.get("secret_env", "WECOM_SECRET"), "")
        self.api_base = "https://qyapi.weixin.qq.com/cgi-bin"
        self._access_token: str = ""
        self._token_expire: float = 0

    # ── Token 管理 ────────────────────────────────────────

    async def _ensure_token(self) -> str:
        """确保 access_token 有效，过期则自动刷新。"""
        if self._access_token and time.time() < self._token_expire:
            return self._access_token

        if not self.corp_id or not self.secret:
            logger.warning("企微 corp_id/secret 未配置，跳过 Token 获取")
            return ""

        try:
            import httpx

            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(
                    f"{self.api_base}/gettoken",
                    params={"corpid": self.corp_id, "corpsecret": self.secret},
                )
                data = resp.json()

            if data.get("errcode") == 0:
                self._access_token = data["access_token"]
                # 提前 5 分钟刷新
                self._token_expire = time.time() + data.get("expires_in", 7200) - 300
                logger.info("企微 access_token 刷新成功")
            else:
                logger.error(
                    "企微 Token 获取失败: errcode=%s errmsg=%s",
                    data.get("errcode"), data.get("errmsg"),
                )

        except Exception as e:
            logger.error("企微 Token 请求异常: %s", e)

        return self._access_token

    # ── 接收消息 ────────────────────────────────────────

    async def receive(self, raw_message: dict) -> UnifiedMessage:
        """
        将企业微信回调消息转为 UnifiedMessage。

        raw_message 格式 (简化):
        {
            "FromUserName": "user_id",
            "Content": "消息内容",
            "MsgType": "text"
        }
        """
        user_id = raw_message.get("FromUserName", "unknown")
        content = raw_message.get("Content", "")

        agent_target, cleaned = self.extract_agent_target(content)

        return UnifiedMessage(
            source="wecom",
            channel="wecom",
            user_id=user_id,
            user_name=user_id,
            content=cleaned,
            agent_target=agent_target,
            timestamp=datetime.now().isoformat(),
            session_id=user_id,
            metadata={
                "msg_type": raw_message.get("MsgType", "text"),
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
        发送消息到企业微信。

        自动选择 Markdown (支持时) 或纯文本格式。
        """
        # 构建带 Agent 前缀的内容
        display_content = content
        if agent_name:
            display_content = f"**[{agent_name}]**\n{content}"

        # 添加元信息
        if metadata:
            tokens = metadata.get("tokens_used", 0)
            model = metadata.get("model", "")
            if tokens or model:
                display_content += f"\n\n> Tokens: {tokens} | Model: {model}"

        return await self._send_markdown(user_id, display_content)

    async def _send_markdown(self, user_id: str, content: str) -> bool:
        """通过企微 API 发送 Markdown 消息。"""
        token = await self._ensure_token()
        if not token:
            logger.warning("企微 Token 无效，消息发送跳过")
            return False

        payload = self.build_markdown_message(user_id, content)

        try:
            import httpx

            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    f"{self.api_base}/message/send",
                    params={"access_token": token},
                    json=payload,
                )
                data = resp.json()

            if data.get("errcode") == 0:
                logger.info("企微消息发送成功: user=%s", user_id)
                return True
            else:
                logger.error(
                    "企微消息发送失败: errcode=%s errmsg=%s",
                    data.get("errcode"), data.get("errmsg"),
                )
                return False

        except Exception as e:
            logger.error("企微消息发送异常: %s", e)
            return False

    async def _send_text(self, user_id: str, content: str) -> bool:
        """通过企微 API 发送纯文本消息。"""
        token = await self._ensure_token()
        if not token:
            return False

        payload = self.build_text_message(user_id, content)

        try:
            import httpx

            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    f"{self.api_base}/message/send",
                    params={"access_token": token},
                    json=payload,
                )
                data = resp.json()

            return data.get("errcode") == 0

        except Exception as e:
            logger.error("企微文本消息发送异常: %s", e)
            return False

    # ── 消息构建 ────────────────────────────────────────

    def build_text_message(self, user_id: str, content: str) -> dict:
        """构建企微文本消息。"""
        return {
            "touser": user_id,
            "msgtype": "text",
            "agentid": self.agent_id_str,
            "text": {"content": content},
        }

    def build_markdown_message(self, user_id: str, content: str) -> dict:
        """构建企微 Markdown 消息。"""
        return {
            "touser": user_id,
            "msgtype": "markdown",
            "agentid": self.agent_id_str,
            "markdown": {"content": content},
        }

    # ── 主动通知 ────────────────────────────────────────

    async def send_notification(
        self,
        user_id: str,
        title: str,
        content: str,
        level: str = "info",
    ) -> bool:
        """发送主动通知（心跳报告、审批提醒等）。"""
        level_prefix = {"info": "", "warning": "**[警告]** ", "error": "**[错误]** "}
        prefix = level_prefix.get(level, "")
        full_content = f"{prefix}**{title}**\n\n{content}"
        return await self._send_markdown(user_id, full_content)

    async def close(self) -> None:
        """清理资源。"""
        self._access_token = ""
        self._token_expire = 0
