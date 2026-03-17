"""
AgentForge V7 — 工具使用记录器

替代旧版 ToolEvolution 的晋升机制，仅保留使用记录功能。
数据用途：Skill 涌现 + 效率分析。
"""

import logging
import time
from collections import defaultdict
from typing import Any

logger = logging.getLogger(__name__)


class ToolEvolution:
    """
    工具使用记录器 — 记录每次工具调用的结果，供 Skill 涌现和效率分析使用。

    数据存储在内存中，定期通过 flush() 写入数据库。
    也可被 SkillEmergenceDetector 直接读取内存数据。
    """

    def __init__(self, *args, **kwargs):
        # 内存中的使用统计: {tool_name: {calls, successes, failures, total_ms, last_used}}
        self._stats: dict[str, dict[str, Any]] = defaultdict(lambda: {
            "calls": 0,
            "successes": 0,
            "failures": 0,
            "last_used": 0.0,
        })
        # 最近的调用记录（环形缓冲，最多保留 200 条）
        self._recent_calls: list[dict] = []
        self._max_recent = 200

    def record_usage(self, tool_name: str, success: bool = True, **kwargs) -> None:
        """记录一次工具调用。"""
        stats = self._stats[tool_name]
        stats["calls"] += 1
        if success:
            stats["successes"] += 1
        else:
            stats["failures"] += 1
        stats["last_used"] = time.time()

        # 追加到最近调用记录
        record = {
            "tool": tool_name,
            "success": success,
            "timestamp": time.time(),
        }
        self._recent_calls.append(record)
        if len(self._recent_calls) > self._max_recent:
            self._recent_calls = self._recent_calls[-self._max_recent:]

    def check_promotion(self, tool_name: str) -> tuple[bool, None]:
        """V7 不再使用晋升机制，始终返回 False。"""
        return False, None

    def promote(self, tool_name: str, target: Any) -> None:
        """V7 不再使用晋升机制，空操作。"""
        pass

    def get_stats(self) -> dict[str, dict]:
        """获取所有工具的使用统计，供 Skill 涌现和效率分析使用。"""
        return dict(self._stats)

    def get_tool_stats(self, tool_name: str) -> dict:
        """获取单个工具的使用统计。"""
        s = self._stats.get(tool_name)
        if not s:
            return {"calls": 0, "successes": 0, "failures": 0, "success_rate": 0.0}
        rate = s["successes"] / s["calls"] if s["calls"] > 0 else 0.0
        return {**s, "success_rate": round(rate, 3)}

    def get_recent_calls(self, limit: int = 50) -> list[dict]:
        """获取最近的工具调用记录。"""
        return self._recent_calls[-limit:]

    def get_tool_cooccurrence(self) -> dict[str, list[str]]:
        """
        分析工具共现模式 — 哪些工具经常在短时间内一起被调用。
        用于 Skill 涌现：发现工具组合模式。
        """
        window_seconds = 60  # 60 秒内的调用视为同一任务
        cooccurrence: dict[str, set[str]] = defaultdict(set)

        calls = self._recent_calls
        for i, call in enumerate(calls):
            for j in range(i + 1, len(calls)):
                other = calls[j]
                if other["timestamp"] - call["timestamp"] > window_seconds:
                    break
                if call["tool"] != other["tool"]:
                    cooccurrence[call["tool"]].add(other["tool"])
                    cooccurrence[other["tool"]].add(call["tool"])

        return {k: sorted(v) for k, v in cooccurrence.items()}

    def get_top_tools(self, limit: int = 10) -> list[dict]:
        """获取调用频率最高的工具，供效率分析使用。"""
        sorted_tools = sorted(
            self._stats.items(),
            key=lambda x: x[1]["calls"],
            reverse=True,
        )
        result = []
        for name, s in sorted_tools[:limit]:
            rate = s["successes"] / s["calls"] if s["calls"] > 0 else 0.0
            result.append({
                "tool": name,
                "calls": s["calls"],
                "success_rate": round(rate, 3),
                "last_used": s["last_used"],
            })
        return result
