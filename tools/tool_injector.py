"""
AgentForge V5.1 — 智能工具注入器

三层筛选: builtin → affinity → task-match
渐进绑定: 临时注入 → 亲和记忆 → ToolEvolution 晋升

Agent 执行任务时，系统自动筛选最相关的 MCP 工具注入 LLM 工具列表，
并通过使用记录逐步建立 Agent-工具亲和关系。
"""

from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING

import aiosqlite

from core.models import ToolDefinition

if TYPE_CHECKING:
    from tools.mcp_bridge import MCPBridge

logger = logging.getLogger(__name__)

# 亲和阈值
AFFINITY_MIN_SUCCESS = 3          # 至少成功 3 次才成为亲和工具
AFFINITY_MIN_RATE = 0.7           # 成功率 ≥ 70%


class ToolInjector:
    """
    智能工具注入器。

    三层筛选决定 Agent 在每次任务中可用的工具列表:
      第一层: 固定工具 (builtin + request_capability)    — 始终包含
      第二层: 亲和工具 (agent 历史成功使用的 MCP 工具)    — 半永久
      第三层: 任务匹配 (mission 关键词 vs MCP 工具描述)  — 临时注入

    渐进绑定:
      首次匹配 → 临时注入
      3 次成功 + 70% 成功率 → 亲和工具（该 Agent 每次都带）
      10 次成功 + 85% 成功率 → ToolEvolution 晋升 official（全局可用）
    """

    def __init__(
        self,
        mcp_bridge: "MCPBridge",
        db_path: str,
        max_tools: int = 25,
        max_mcp_inject: int = 8,
    ):
        self.mcp_bridge = mcp_bridge
        self.db_path = db_path
        self.max_tools = max_tools
        self.max_mcp_inject = max_mcp_inject

        # 亲和缓存: agent_id → (timestamp, list[ToolDefinition])
        self._affinity_cache: dict[str, tuple[float, list[ToolDefinition]]] = {}
        self._cache_ttl = 300  # 5 分钟

    # ── 核心入口 ──────────────────────────────────────────

    async def get_injected_tools(
        self,
        agent_id: str,
        builtin_tools: list[ToolDefinition],
        mission_instruction: str = "",
    ) -> list[ToolDefinition]:
        """
        三层筛选，返回最终工具列表。

        Args:
            agent_id: 当前 Agent ID
            builtin_tools: registry 中已注册的非 MCP 工具
            mission_instruction: 任务指令文本

        Returns:
            合并去重的工具列表，控制在 max_tools 以内
        """
        if not self.mcp_bridge.enabled or not self.mcp_bridge._discovered:
            return builtin_tools

        final = list(builtin_tools)
        used_names = {t.name for t in final}
        mcp_budget = self.max_mcp_inject

        # 第二层: 亲和工具
        try:
            affinity_tools = await self._get_affinity_tools(agent_id)
            for tool_def in affinity_tools:
                if tool_def.name not in used_names and mcp_budget > 0:
                    final.append(tool_def)
                    used_names.add(tool_def.name)
                    mcp_budget -= 1
            if affinity_tools:
                logger.debug(
                    "注入亲和工具: agent=%s count=%d",
                    agent_id, min(len(affinity_tools), self.max_mcp_inject),
                )
        except Exception as e:
            logger.warning("亲和工具加载失败: %s", e)

        # 第三层: 任务匹配
        if mission_instruction and mcp_budget > 0:
            task_tools = self._match_task_tools(mission_instruction, used_names)
            injected = 0
            for tool_def in task_tools:
                if mcp_budget <= 0:
                    break
                final.append(tool_def)
                used_names.add(tool_def.name)
                mcp_budget -= 1
                injected += 1
            if injected:
                logger.debug(
                    "注入任务匹配工具: agent=%s count=%d instruction='%s'",
                    agent_id, injected, mission_instruction[:60],
                )

        total_mcp = len(final) - len(builtin_tools)
        if total_mcp > 0:
            mcp_names = [t.name for t in final[len(builtin_tools):]]
            logger.info(
                "智能注入完成: agent=%s mcp_tools=%d/%d names=%s",
                agent_id, total_mcp, self.max_mcp_inject, mcp_names,
            )

        return final[:self.max_tools]

    # ── 亲和记录 ──────────────────────────────────────────

    async def record_usage(
        self,
        agent_id: str,
        tool_name: str,
        success: bool,
        tool_source: str = "mcp",
    ) -> None:
        """
        记录 Agent 使用工具的结果，更新亲和关系。

        Args:
            agent_id: Agent ID
            tool_name: 工具名称
            success: 是否成功
            tool_source: 来源 (mcp / composed / dynamic)
        """
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute("""
                    INSERT INTO agent_tool_affinity
                        (agent_id, tool_name, tool_source, usage_count,
                         success_count, fail_count, last_used_at)
                    VALUES (?, ?, ?, 1, ?, ?, datetime('now'))
                    ON CONFLICT(agent_id, tool_name) DO UPDATE SET
                        usage_count = usage_count + 1,
                        success_count = success_count + ?,
                        fail_count = fail_count + ?,
                        last_used_at = datetime('now')
                """, (
                    agent_id, tool_name, tool_source,
                    1 if success else 0,
                    0 if success else 1,
                    1 if success else 0,
                    0 if success else 1,
                ))
                await db.commit()

            # 失效缓存
            self._affinity_cache.pop(agent_id, None)

            logger.debug(
                "亲和记录: agent=%s tool=%s success=%s",
                agent_id, tool_name, success,
            )
        except Exception as e:
            logger.warning("亲和记录失败: %s", e)

    # ── 亲和工具加载 ──────────────────────────────────────

    async def _get_affinity_tools(self, agent_id: str) -> list[ToolDefinition]:
        """从 DB 加载亲和工具（带内存缓存）。"""
        # 检查缓存
        cached = self._affinity_cache.get(agent_id)
        if cached:
            ts, tools = cached
            if time.time() - ts < self._cache_ttl:
                return tools

        tools: list[ToolDefinition] = []
        try:
            async with aiosqlite.connect(self.db_path) as db:
                db.row_factory = aiosqlite.Row
                cursor = await db.execute("""
                    SELECT tool_name, success_count, usage_count
                    FROM agent_tool_affinity
                    WHERE agent_id = ?
                      AND success_count >= ?
                      AND CAST(success_count AS REAL) / MAX(usage_count, 1) >= ?
                    ORDER BY success_count DESC
                    LIMIT 20
                """, (agent_id, AFFINITY_MIN_SUCCESS, AFFINITY_MIN_RATE))
                rows = await cursor.fetchall()

            for row in rows:
                tool_name = row["tool_name"]
                mcp_tool = self.mcp_bridge._discovered.get(tool_name)
                if mcp_tool:
                    tools.append(self._mcp_to_tool_def(mcp_tool))

        except Exception as e:
            logger.warning("亲和工具查询失败: %s", e)

        # 更新缓存
        self._affinity_cache[agent_id] = (time.time(), tools)
        return tools

    # ── 任务关键词匹配 ────────────────────────────────────

    def _match_task_tools(
        self,
        instruction: str,
        exclude: set[str],
    ) -> list[ToolDefinition]:
        """
        关键词匹配: 任务描述 vs MCP 工具名+描述。

        纯规则，零延迟，不调用 LLM。

        打分规则:
          - 工具名在 instruction 中出现 → 10 分
          - 关键词重叠 → overlap_count 分
        """
        if not self.mcp_bridge._discovered:
            return []

        # 提取关键词（英文空格分词 + 中文按标点分词）
        keywords = self._extract_keywords(instruction)
        if not keywords:
            return []

        scored: list[tuple[float, ToolDefinition]] = []

        for mcp_tool in self.mcp_bridge._discovered.values():
            if mcp_tool.name in exclude:
                continue

            tool_text = f"{mcp_tool.name} {mcp_tool.description}".lower()
            tool_name_lower = mcp_tool.name.lower()

            # 精确名称匹配（工具名出现在指令中）
            if tool_name_lower in instruction.lower():
                score = 10.0
            else:
                # 关键词重叠
                tool_words = set(
                    re.split(r'[\s_\-/.:]+', tool_text)
                )
                tool_words.discard("")
                overlap = len(keywords & tool_words)
                score = float(overlap)

            if score > 0:
                scored.append((score, self._mcp_to_tool_def(mcp_tool)))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [t for _, t in scored]

    # ── 辅助方法 ──────────────────────────────────────────

    @staticmethod
    def _extract_keywords(text: str) -> set[str]:
        """
        从文本中提取关键词集合。

        支持英文（空格/下划线分词）和中文（按标点符号分词后取长度>1的片段）。
        """
        # 英文关键词
        en_words = set(re.split(r'[\s_\-/.:,;!?]+', text.lower()))
        en_words.discard("")

        # 中文关键词（简单切分：按标点和空格分，取 2 字以上）
        zh_segments = re.split(r'[，。！？、；：\s,.:;!?]+', text)
        zh_words = set()
        for seg in zh_segments:
            seg = seg.strip()
            if len(seg) >= 2:
                zh_words.add(seg.lower())

        return en_words | zh_words

    @staticmethod
    def _mcp_to_tool_def(mcp_tool) -> ToolDefinition:
        """将 MCPTool 转为 ToolDefinition。"""
        return ToolDefinition(
            name=mcp_tool.name,
            description=mcp_tool.description,
            parameters=mcp_tool.parameters,
            level="mcp",
            handler=f"mcp:{mcp_tool.server}",
        )
