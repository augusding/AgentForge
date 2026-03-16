"""
AgentForge V3 — CLI 通道

基于 Rich 的交互式命令行通道。
"""

from __future__ import annotations

import logging
from datetime import datetime
from uuid import uuid4

from channels.base import BaseChannel
from core.models import UnifiedMessage

logger = logging.getLogger(__name__)


class CLIChannel(BaseChannel):
    """
    CLI 通道。

    用法:
        cli = CLIChannel({"enabled": True})
        msg = await cli.receive("@ceo 分析销售数据")
        await cli.send("cli_user", "分析结果...")
    """

    def __init__(self, config: dict):
        super().__init__(config)
        self.channel_type = "cli"
        self.session_id = f"cli_{uuid4().hex[:8]}"
        self.user_name = config.get("user_name", "CLI_User")

    async def receive(self, raw_message: str) -> UnifiedMessage:
        """将 CLI 输入转为 UnifiedMessage。"""
        agent_target, cleaned = self.extract_agent_target(raw_message)

        return UnifiedMessage(
            source="cli",
            channel="cli",
            user_id="cli_user",
            user_name=self.user_name,
            content=cleaned,
            agent_target=agent_target,
            timestamp=datetime.now().isoformat(),
            session_id=self.session_id,
        )

    async def send(
        self,
        user_id: str,
        content: str,
        metadata: dict | None = None,
        agent_name: str | None = None,
    ) -> bool:
        """在 CLI 中显示响应（使用 Rich）。"""
        try:
            from rich.console import Console
            from rich.markdown import Markdown
            from rich.panel import Panel

            console = Console()
            title = f"[green]{agent_name}[/green]" if agent_name else "[cyan]Response[/cyan]"

            console.print(Panel(
                Markdown(content),
                title=title,
                border_style="green",
            ))

            if metadata:
                tokens = metadata.get("tokens_used", 0)
                model = metadata.get("model", "")
                duration = metadata.get("duration", 0)
                console.print(
                    f"[dim]Tokens: {tokens} | Model: {model} | "
                    f"Duration: {duration:.1f}s[/dim]"
                )

            return True

        except Exception as e:
            logger.error("CLI 发送失败: %s", e)
            return False
