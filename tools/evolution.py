"""
AgentForge V3 — 工具进化管理

跟踪工具使用情况，根据成功率自动晋升工具等级。

晋升链: temporary → trial → official → builtin
         mcp → official → builtin
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

logger = logging.getLogger(__name__)

# 晋升规则
PROMOTION_RULES = {
    "temporary": {
        "target": "trial",
        "min_uses": 3,
        "min_success_rate": 0.7,
    },
    "mcp": {
        "target": "official",
        "min_uses": 10,
        "min_success_rate": 0.85,
    },
    "trial": {
        "target": "official",
        "min_uses": 10,
        "min_success_rate": 0.85,
    },
    "official": {
        "target": "builtin",
        "min_uses": 50,
        "min_success_rate": 0.95,
    },
}


@dataclass
class ToolUsageRecord:
    """工具使用记录。"""
    tool_name: str
    total_uses: int = 0
    successes: int = 0
    failures: int = 0
    last_used: str = ""
    level: str = "temporary"
    created_at: str = ""

    @property
    def success_rate(self) -> float:
        if self.total_uses == 0:
            return 0.0
        return self.successes / self.total_uses


class ToolEvolution:
    """
    工具进化管理器。

    用法:
        evo = ToolEvolution()
        evo.record_usage("my_tool", success=True)
        can_promote, target = evo.check_promotion("my_tool")
        if can_promote:
            evo.promote("my_tool", target)
    """

    def __init__(self):
        self._records: dict[str, ToolUsageRecord] = {}

    def record_usage(self, tool_name: str, success: bool) -> None:
        """记录一次工具使用。"""
        if tool_name not in self._records:
            self._records[tool_name] = ToolUsageRecord(
                tool_name=tool_name,
                created_at=datetime.now().isoformat(),
            )

        record = self._records[tool_name]
        record.total_uses += 1
        if success:
            record.successes += 1
        else:
            record.failures += 1
        record.last_used = datetime.now().isoformat()

    def check_promotion(self, tool_name: str) -> tuple[bool, str]:
        """
        检查工具是否可以晋升。

        Returns:
            (可否晋升, 目标等级)
        """
        record = self._records.get(tool_name)
        if not record:
            return False, ""

        rules = PROMOTION_RULES.get(record.level)
        if not rules:
            return False, ""  # builtin 级别无需晋升

        if (record.total_uses >= rules["min_uses"]
                and record.success_rate >= rules["min_success_rate"]):
            return True, rules["target"]

        return False, ""

    def promote(self, tool_name: str, level: str) -> bool:
        """
        晋升工具等级。

        Returns:
            是否成功
        """
        record = self._records.get(tool_name)
        if not record:
            return False

        old_level = record.level
        record.level = level
        logger.info(
            "工具晋升: %s %s -> %s (uses=%d, success_rate=%.1f%%)",
            tool_name, old_level, level,
            record.total_uses, record.success_rate * 100,
        )
        return True

    def get_record(self, tool_name: str) -> ToolUsageRecord | None:
        """获取工具使用记录。"""
        return self._records.get(tool_name)

    def get_all_records(self) -> list[ToolUsageRecord]:
        """获取所有工具记录。"""
        return list(self._records.values())
