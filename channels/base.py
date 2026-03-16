"""
AgentForge V3 — 通道基类

所有通信通道的抽象接口，定义统一的消息收发协议。
"""

from __future__ import annotations

import re
import logging
from abc import ABC, abstractmethod
from typing import Any

from core.models import UnifiedMessage

logger = logging.getLogger(__name__)

# @agent_id 提取正则
_AGENT_MENTION_RE = re.compile(r"@([\w-]+)")


class BaseChannel(ABC):
    """
    通道基类。

    所有通道实现 receive() 和 send()，
    将各自协议的消息转为 UnifiedMessage。
    """

    def __init__(self, config: dict):
        self.config = config
        self.enabled: bool = config.get("enabled", False)
        self.channel_type: str = "unknown"

    @abstractmethod
    async def receive(self, raw_message: Any) -> UnifiedMessage:
        """将原始消息转为 UnifiedMessage。"""
        ...

    @abstractmethod
    async def send(
        self,
        user_id: str,
        content: str,
        metadata: dict | None = None,
        agent_name: str | None = None,
    ) -> bool:
        """向用户发送响应。"""
        ...

    def extract_agent_target(self, content: str) -> tuple[str | None, str]:
        """
        从内容中提取 @agent_id 指令。

        Returns:
            (agent_id 或 None, 清理后的内容)

        示例:
            "@ceo 请分析" → ("ceo", "请分析")
            "帮我查 @analyst" → ("analyst", "帮我查")
            "普通消息" → (None, "普通消息")
        """
        match = _AGENT_MENTION_RE.search(content)
        if not match:
            return None, content

        agent_id = match.group(1)
        cleaned = _AGENT_MENTION_RE.sub("", content, count=1).strip()
        return agent_id, cleaned

    async def close(self) -> None:
        """清理资源。"""
        pass
