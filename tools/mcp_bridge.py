"""
AgentForge V3 — MCP 桥接器

连接 MCP (Model Context Protocol) 服务器，发现和调用外部工具。
Level 2.5 供给。

支持 stdio 传输协议，通过 `mcp` Python SDK 与 MCP 服务器通信。

配置格式 (forge.yaml):
    tools:
      mcp:
        enabled: true
        servers:
          - name: "filesystem"
            command: "npx"
            args: ["-y", "@modelcontextprotocol/server-filesystem", "/path"]
          - name: "custom"
            command: "python"
            args: ["-m", "my_mcp_server"]
            env:
              API_KEY: "xxx"
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack
from dataclasses import dataclass

from core.models import ToolDefinition

logger = logging.getLogger(__name__)


@dataclass
class MCPTool:
    """MCP 发现的工具。"""
    name: str
    description: str
    server: str
    parameters: dict


class MCPBridge:
    """
    MCP 桥接器 — stdio transport。

    用法:
        bridge = MCPBridge(servers=[{"name": "fs", "command": "npx", "args": [...]}])
        await bridge.connect()
        tool = await bridge.discover("读取文件")
        if tool:
            result = await bridge.call(tool, {"path": "/tmp/a.txt"})
        await bridge.disconnect()
    """

    def __init__(
        self,
        servers: list[dict] | None = None,
        timeout: int = 30,
        enabled: bool = False,
    ):
        self.servers = servers or []
        self.timeout = timeout
        self.enabled = enabled
        self._discovered: dict[str, MCPTool] = {}
        self._sessions: dict[str, object] = {}   # server_name -> ClientSession
        self._exit_stack: AsyncExitStack | None = None
        self._connected = False
        self._on_tools_discovered: object | None = None  # 回调: 工具发现后通知注册

    # ── 连接管理 ─────────────────────────────────────────────

    async def connect(self) -> None:
        """
        连接所有配置的 MCP 服务器（stdio transport）。

        自动发现每个服务器暴露的工具并缓存。
        如果 mcp SDK 未安装，则静默跳过。
        """
        if not self.enabled or not self.servers or self._connected:
            return

        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError:
            logger.warning("MCP SDK 未安装 (pip install mcp)，跳过 MCP 连接")
            return

        self._exit_stack = AsyncExitStack()

        for srv_cfg in self.servers:
            name = srv_cfg.get("name", "unnamed")
            command = srv_cfg.get("command", "")
            args = srv_cfg.get("args", [])
            env = srv_cfg.get("env")

            if not command:
                logger.warning("MCP 服务器 '%s' 缺少 command 配置，跳过", name)
                continue

            try:
                server_params = StdioServerParameters(
                    command=command,
                    args=args,
                    env=env,
                )

                # 建立 stdio 连接
                stdio_transport = await self._exit_stack.enter_async_context(
                    stdio_client(server_params)
                )
                read_stream, write_stream = stdio_transport

                # 创建并初始化会话
                session = await self._exit_stack.enter_async_context(
                    ClientSession(read_stream, write_stream)
                )
                await session.initialize()
                self._sessions[name] = session

                # 发现此服务器的所有工具
                tools_result = await session.list_tools()
                for tool in tools_result.tools:
                    input_schema = {}
                    if hasattr(tool, "inputSchema") and tool.inputSchema:
                        input_schema = tool.inputSchema
                    elif hasattr(tool, "input_schema") and tool.input_schema:
                        input_schema = tool.input_schema

                    mcp_tool = MCPTool(
                        name=tool.name,
                        description=tool.description or "",
                        server=name,
                        parameters=input_schema,
                    )
                    self._discovered[tool.name] = mcp_tool

                logger.info(
                    "MCP 服务器 '%s' 已连接，发现 %d 个工具",
                    name, len(tools_result.tools),
                )

            except Exception as e:
                logger.error("MCP 服务器 '%s' 连接失败: %s", name, e)

        self._connected = True
        logger.info("MCP 桥接器初始化完成: %d 个服务器, %d 个工具",
                     len(self._sessions), len(self._discovered))

        # 通知注册回调（ToolProvider 用此将 MCP 工具注册到 Registry）
        if self._on_tools_discovered and self._discovered:
            try:
                self._on_tools_discovered(self._discovered)
            except Exception as e:
                logger.warning("MCP 工具注册回调失败: %s", e)

    async def disconnect(self) -> None:
        """断开所有 MCP 服务器连接。"""
        if self._exit_stack:
            try:
                await self._exit_stack.aclose()
            except Exception as e:
                logger.warning("MCP 断开连接时出错: %s", e)
            self._exit_stack = None
        self._sessions.clear()
        self._connected = False
        logger.info("MCP 桥接器已关闭")

    # ── 工具发现 ─────────────────────────────────────────────

    async def discover(self, need: str) -> MCPTool | None:
        """
        发现能满足需求的 MCP 工具。

        在已发现的工具中按名称和描述做模糊匹配。
        如果尚未连接，会自动尝试连接。

        Args:
            need: 需求描述

        Returns:
            MCPTool 或 None
        """
        if not self.enabled or not self.servers:
            return None

        # 延迟连接
        if not self._connected:
            await self.connect()

        need_lower = need.lower()
        best_match: MCPTool | None = None
        best_score = 0

        for tool in self._discovered.values():
            score = 0
            tool_text = f"{tool.name} {tool.description}".lower()

            # 完整匹配
            if need_lower in tool_text:
                score = 10

            # 关键词匹配
            if score == 0:
                need_words = set(need_lower.replace("_", " ").split())
                tool_words = set(tool_text.replace("_", " ").split())
                overlap = len(need_words & tool_words)
                if overlap > 0:
                    score = overlap

            if score > best_score:
                best_score = score
                best_match = tool

        if best_match:
            logger.debug("MCP discover: need='%s' → %s (score=%d)",
                         need[:40], best_match.name, best_score)
        else:
            logger.debug("MCP discover: need='%s', no tools found", need[:40])

        return best_match

    # ── 工具调用 ─────────────────────────────────────────────

    async def call(
        self,
        tool: MCPTool,
        params: dict,
        timeout: int | None = None,
    ) -> str:
        """
        调用 MCP 工具。

        通过 MCP 会话发送 call_tool 请求，带超时保护和错误降级。

        Args:
            tool: MCP 工具
            params: 参数
            timeout: 超时秒数

        Returns:
            工具执行结果
        """
        if not self.enabled:
            return "[MCP 未启用]"

        session = self._sessions.get(tool.server)
        if not session:
            return f"[MCP 服务器 '{tool.server}' 未连接]"

        actual_timeout = timeout or self.timeout

        try:
            result = await asyncio.wait_for(
                session.call_tool(tool.name, arguments=params),
                timeout=actual_timeout,
            )

            # MCP CallToolResult 包含 content 列表
            texts: list[str] = []
            for content_block in result.content:
                if hasattr(content_block, "text"):
                    texts.append(content_block.text)
                elif hasattr(content_block, "data"):
                    texts.append(f"[二进制数据: {len(content_block.data)} bytes]")

            return "\n".join(texts) if texts else "[MCP 工具无返回内容]"

        except asyncio.TimeoutError:
            logger.warning("MCP 调用超时: tool=%s timeout=%ds", tool.name, actual_timeout)
            return f"[MCP 超时: {tool.name}]"
        except Exception as e:
            logger.warning("MCP 调用失败: tool=%s error=%s", tool.name, e)
            return f"[MCP 错误: {e}]"

    # ── 手动管理 ─────────────────────────────────────────────

    def register_discovered(self, tool: MCPTool) -> None:
        """手动注册已发现的 MCP 工具。"""
        self._discovered[tool.name] = tool

    def list_discovered(self) -> list[MCPTool]:
        """列出所有已发现的 MCP 工具。"""
        return list(self._discovered.values())

    def update_servers(self, servers: list[dict]) -> None:
        """更新服务器配置列表（安装/卸载后调用）。"""
        self.servers = servers
        self.enabled = bool(servers)

    async def reconnect(self) -> None:
        """断开后重连（安装/卸载后刷新工具列表）。"""
        await self.disconnect()
        await self.connect()
