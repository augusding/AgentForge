"""
AgentForge V3 — 动态工具创造器

Level 4 供给: LLM 生成代码 → 静态安全扫描 → 沙箱测试 → 注册。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.models import ToolDefinition
from tools.sandbox import Sandbox

if TYPE_CHECKING:
    from core.llm import ResilientLLMClient

logger = logging.getLogger(__name__)


@dataclass
class DynamicTool:
    """动态创建的工具。"""
    definition: ToolDefinition
    code: str
    test_passed: bool = False
    risk_assessment: str = "low"


class ToolCreator:
    """
    动态工具创造器。

    用法:
        creator = ToolCreator(llm_client=llm, sandbox=sandbox)
        tool = await creator.create("计算两个日期之间的天数")
    """

    def __init__(
        self,
        llm_client: "ResilientLLMClient | None" = None,
        sandbox: Sandbox | None = None,
        max_code_lines: int = 50,
    ):
        self.llm = llm_client
        self.sandbox = sandbox or Sandbox(timeout=10)
        self.max_code_lines = max_code_lines

    async def create(self, need: str) -> DynamicTool | None:
        """
        创建动态工具。

        流程: LLM 生成代码 → 静态扫描 → 沙箱测试 → 返回

        Args:
            need: 工具需求描述

        Returns:
            DynamicTool 或 None（创建失败）
        """
        if not self.llm:
            return None

        # 1. LLM 生成代码
        try:
            response = await self.llm.chat(
                model_alias="sonnet",
                system=(
                    "你是 Python 工具生成专家。根据需求生成一个简单的 Python async 函数。\n"
                    "要求:\n"
                    "- 函数名用 snake_case\n"
                    "- 函数签名: async def tool_name(params: dict) -> str\n"
                    "- 只用标准库\n"
                    f"- 不超过 {self.max_code_lines} 行\n"
                    "- 不使用 os.system/subprocess/eval/exec/open\n"
                    "输出格式:\n"
                    '```python\nasync def tool_name(params: dict) -> str:\n    ...\n```\n'
                    '{"name": "<tool_name>", "description": "<描述>", "test_input": {"key": "value"}}'
                ),
                messages=[{"role": "user", "content": f"需求: {need}"}],
                max_tokens=600,
                temperature=0.3,
                agent_id="_tool_creator",
            )
        except Exception as e:
            logger.warning("LLM 生成工具失败: %s", e)
            return None

        # 2. 解析代码和元数据
        code, metadata = self._parse_generated(response.content)
        if not code:
            logger.warning("无法解析生成的代码")
            return None

        tool_name = metadata.get("name", "dynamic_tool")
        description = metadata.get("description", need)
        test_input = metadata.get("test_input", {})

        # 3. 静态安全扫描
        safe, reason = self.sandbox.validate_code(code, self.max_code_lines)
        if not safe:
            logger.warning("代码安全扫描未通过: %s", reason)
            return DynamicTool(
                definition=ToolDefinition(
                    name=tool_name,
                    description=description,
                    level="temporary",
                    risk_level="high",
                ),
                code=code,
                test_passed=False,
                risk_assessment=f"rejected: {reason}",
            )

        # 4. 沙箱测试
        test_code = code + f"\n\nimport asyncio\nresult = asyncio.run({tool_name}({json.dumps(test_input)}))\nprint(result)"
        sandbox_result = await self.sandbox.execute(test_code)

        test_passed = sandbox_result.success
        if not test_passed:
            logger.warning("沙箱测试失败: %s", sandbox_result.error[:200])

        # 5. 构建 DynamicTool
        return DynamicTool(
            definition=ToolDefinition(
                name=tool_name,
                description=description,
                level="temporary",
                risk_level="medium" if test_passed else "high",
            ),
            code=code,
            test_passed=test_passed,
            risk_assessment="passed" if test_passed else f"test_failed: {sandbox_result.error[:100]}",
        )

    @staticmethod
    def _parse_generated(text: str) -> tuple[str, dict]:
        """从 LLM 响应中解析代码和元数据。"""
        # 提取代码块
        code_match = re.search(r"```python\n([\s\S]*?)```", text)
        code = code_match.group(1).strip() if code_match else ""

        # 提取 JSON 元数据（支持嵌套大括号）
        metadata = {}
        for i, c in enumerate(text):
            if c == "{":
                depth = 1
                j = i + 1
                while j < len(text) and depth > 0:
                    if text[j] == "{":
                        depth += 1
                    elif text[j] == "}":
                        depth -= 1
                    j += 1
                candidate = text[i:j]
                if '"name"' in candidate:
                    try:
                        metadata = json.loads(candidate)
                        break
                    except json.JSONDecodeError:
                        continue

        # 如果没有元数据，从代码中推断函数名
        if not metadata.get("name") and code:
            func_match = re.search(r"async def (\w+)", code)
            if func_match:
                metadata["name"] = func_match.group(1)

        return code, metadata
