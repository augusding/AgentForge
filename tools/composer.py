"""
AgentForge V3 — 工具组合器

尝试用现有工具组合完成新需求（Level 3 供给）。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from core.models import ToolDefinition

if TYPE_CHECKING:
    from core.llm import ResilientLLMClient

logger = logging.getLogger(__name__)


@dataclass
class ComposedTool:
    """组合工具。"""
    name: str
    description: str
    steps: list[dict] = field(default_factory=list)  # [{tool_name, params_mapping}]
    source_tools: list[str] = field(default_factory=list)


class ToolComposer:
    """
    工具组合器。

    用法:
        composer = ToolComposer(llm_client=llm)
        result = await composer.try_compose("获取网页并提取数据", available_tools)
    """

    def __init__(self, llm_client: "ResilientLLMClient | None" = None):
        self.llm = llm_client

    async def try_compose(
        self,
        need: str,
        available_tools: list[ToolDefinition],
    ) -> ComposedTool | None:
        """
        尝试组合现有工具满足需求。

        Args:
            need: 需求描述
            available_tools: 可用工具列表

        Returns:
            ComposedTool 或 None（无法组合）
        """
        if not available_tools or not self.llm:
            return None

        # 构建工具描述
        tool_desc = "\n".join(
            f"- {t.name}: {t.description}"
            for t in available_tools
        )

        try:
            response = await self.llm.chat(
                model_alias="haiku",
                system=(
                    "你是工具组合专家。判断能否用现有工具组合满足需求。\n"
                    '能组合则输出JSON: {"can_compose": true, "steps": [{"tool": "<name>", "purpose": "<用途>"}]}\n'
                    '不能则输出: {"can_compose": false, "reason": "<原因>"}'
                ),
                messages=[{
                    "role": "user",
                    "content": f"需求: {need}\n\n可用工具:\n{tool_desc}",
                }],
                max_tokens=200,
                temperature=0.1,
                agent_id="_tool_composer",
            )

            return self._parse_response(need, response.content, available_tools)

        except Exception as e:
            logger.warning("工具组合失败: %s", e)
            return None

    def _parse_response(
        self,
        need: str,
        text: str,
        available_tools: list[ToolDefinition],
    ) -> ComposedTool | None:
        """解析 LLM 组合响应。"""
        import re

        try:
            json_match = re.search(r"\{[\s\S]*\}", text)
            if not json_match:
                return None

            data = json.loads(json_match.group())
            if not data.get("can_compose"):
                return None

            steps = data.get("steps", [])
            if not steps:
                return None

            # 验证步骤中的工具都存在
            tool_names = {t.name for t in available_tools}
            valid_steps = [s for s in steps if s.get("tool") in tool_names]
            if not valid_steps:
                return None

            return ComposedTool(
                name=f"composed_{need[:20].replace(' ', '_')}",
                description=f"组合工具: {need}",
                steps=valid_steps,
                source_tools=[s["tool"] for s in valid_steps],
            )

        except (json.JSONDecodeError, KeyError):
            return None
