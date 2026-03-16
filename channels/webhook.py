"""
AgentForge V3 — Webhook 通道

接收外部 Webhook 回调（如 n8n、Dify、Zapier 等），转为统一消息。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from datetime import datetime
from typing import Any

from channels.base import BaseChannel
from core.models import UnifiedMessage

logger = logging.getLogger(__name__)


class WebhookChannel(BaseChannel):
    """
    Webhook 通道。

    接收外部系统的 HTTP Webhook 回调，验证签名后转为 UnifiedMessage。
    支持多种 payload 格式的自动适配。

    用法:
        wh = WebhookChannel({"enabled": True, "secret_env": "WEBHOOK_SECRET"})
        msg = await wh.receive(raw_payload)
    """

    def __init__(self, config: dict):
        super().__init__(config)
        self.channel_type = "webhook"
        self.secret: str = os.environ.get(
            config.get("secret_env", "WEBHOOK_SECRET"), ""
        )
        # 注册的 webhook 源 → 处理器映射
        self._source_adapters: dict[str, Any] = {}

    def verify_signature(
        self,
        payload_body: str | bytes,
        signature: str,
        algorithm: str = "sha256",
    ) -> bool:
        """
        验证 Webhook 签名 (HMAC)。

        Args:
            payload_body: 原始请求体
            signature: 请求头中的签名值
            algorithm: 签名算法 (sha256 / sha1)

        Returns:
            签名是否有效
        """
        if not self.secret:
            # 未配置密钥 → 跳过验证
            return True

        if not signature:
            return False

        body = payload_body if isinstance(payload_body, bytes) else payload_body.encode("utf-8")
        secret = self.secret.encode("utf-8")

        if algorithm == "sha256":
            expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
        elif algorithm == "sha1":
            expected = hmac.new(secret, body, hashlib.sha1).hexdigest()
        else:
            logger.warning("不支持的签名算法: %s", algorithm)
            return False

        # 去掉可能的前缀 (如 "sha256=...")
        sig_clean = signature.split("=", 1)[-1] if "=" in signature else signature
        return hmac.compare_digest(sig_clean, expected)

    async def receive(self, raw_message: dict) -> UnifiedMessage:
        """
        将 Webhook 回调转为 UnifiedMessage。

        支持的 payload 格式:

        标准格式:
            {"instruction": "...", "user_id": "...", "agent_id": "...", "metadata": {...}}

        n8n 格式:
            {"body": {"text": "..."}, "headers": {...}}

        通用格式 (自动探测):
            {"text": "...", "content": "...", "message": "..."}
        """
        # 尝试标准格式
        if "instruction" in raw_message:
            return self._parse_standard(raw_message)

        # 尝试 n8n 格式
        if "body" in raw_message and isinstance(raw_message["body"], dict):
            return self._parse_n8n(raw_message)

        # 通用探测
        return self._parse_generic(raw_message)

    def _parse_standard(self, data: dict) -> UnifiedMessage:
        """解析标准 webhook 格式。"""
        return UnifiedMessage(
            source="webhook",
            channel="webhook",
            user_id=data.get("user_id", "webhook_caller"),
            user_name=data.get("user_name", "Webhook"),
            content=data.get("instruction", ""),
            agent_target=data.get("agent_id"),
            timestamp=datetime.now().isoformat(),
            session_id=data.get("session_id", ""),
            metadata=data.get("metadata", {}),
        )

    def _parse_n8n(self, data: dict) -> UnifiedMessage:
        """解析 n8n webhook 格式。"""
        body = data.get("body", {})
        content = body.get("text", body.get("content", body.get("message", "")))
        agent_target, cleaned = self.extract_agent_target(str(content))

        return UnifiedMessage(
            source="webhook",
            channel="webhook:n8n",
            user_id=body.get("user_id", "n8n"),
            user_name=body.get("user_name", "n8n Workflow"),
            content=cleaned,
            agent_target=agent_target or body.get("agent_id"),
            timestamp=datetime.now().isoformat(),
            session_id=body.get("session_id", ""),
            metadata={
                "source_system": "n8n",
                "workflow_id": body.get("workflow_id", ""),
                "execution_id": body.get("execution_id", ""),
            },
        )

    def _parse_generic(self, data: dict) -> UnifiedMessage:
        """通用格式探测。"""
        # 按优先级尝试提取内容
        content = ""
        for key in ("text", "content", "message", "instruction", "query", "input"):
            if key in data and isinstance(data[key], str):
                content = data[key]
                break

        if not content:
            # 最后兜底：整个 payload 作为内容
            content = json.dumps(data, ensure_ascii=False)

        agent_target, cleaned = self.extract_agent_target(content)

        return UnifiedMessage(
            source="webhook",
            channel="webhook:generic",
            user_id=data.get("user_id", data.get("sender", "webhook_caller")),
            user_name=data.get("user_name", "Webhook"),
            content=cleaned,
            agent_target=agent_target or data.get("agent_id"),
            timestamp=datetime.now().isoformat(),
            session_id=data.get("session_id", ""),
            metadata={k: v for k, v in data.items() if k not in (
                "text", "content", "message", "instruction",
                "user_id", "user_name", "agent_id", "session_id",
            )},
        )

    async def send(
        self,
        user_id: str,
        content: str,
        metadata: dict | None = None,
        agent_name: str | None = None,
    ) -> bool:
        """
        Webhook 通道的回调响应。

        Webhook 通常是单向的（接收→处理→HTTP 响应），
        所以 send 仅用于日志记录和需要主动推送回调的场景。
        """
        logger.info(
            "Webhook 响应: user=%s agent=%s content_len=%d",
            user_id, agent_name, len(content),
        )
        # 如有配置回调 URL，可在此处推送结果
        callback_url = (metadata or {}).get("callback_url")
        if callback_url:
            await self._push_callback(callback_url, content, metadata, agent_name)
        return True

    async def _push_callback(
        self,
        url: str,
        content: str,
        metadata: dict | None,
        agent_name: str | None,
    ) -> None:
        """向回调 URL 推送结果。"""
        try:
            import httpx

            payload = {
                "status": "completed",
                "agent": agent_name,
                "content": content,
                "metadata": metadata or {},
            }

            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(url, json=payload)
                logger.info(
                    "Webhook 回调推送: url=%s status=%d", url, resp.status_code
                )
        except Exception as e:
            logger.error("Webhook 回调推送失败: url=%s error=%s", url, e)
