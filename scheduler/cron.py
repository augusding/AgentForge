"""
AgentForge V3 — Cron 表达式解析器

封装 croniter，提供简洁的 Cron 调度接口。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


class CronParser:
    """
    Cron 表达式解析器。

    用法:
        parser = CronParser()
        next_time = parser.next_run("0 9 * * *")
        if parser.is_due("0 9 * * *"):
            print("该执行了")
    """

    @staticmethod
    def next_run(expression: str, base_time: datetime | None = None) -> datetime:
        """
        计算下一次执行时间。

        Args:
            expression: Cron 表达式 (5段: 分 时 日 月 周)
            base_time: 基准时间，默认 now()

        Returns:
            下一次执行的 datetime
        """
        from croniter import croniter

        base = base_time or datetime.now()
        cron = croniter(expression, base)
        return cron.get_next(datetime)

    @staticmethod
    def prev_run(expression: str, base_time: datetime | None = None) -> datetime:
        """计算上一次执行时间。"""
        from croniter import croniter

        base = base_time or datetime.now()
        cron = croniter(expression, base)
        return cron.get_prev(datetime)

    @staticmethod
    def is_due(
        expression: str,
        base_time: datetime | None = None,
        tolerance_seconds: int = 60,
    ) -> bool:
        """
        检查 Cron 表达式是否到期。

        在 tolerance_seconds 窗口内，如果上次应执行时间与 base_time 之差
        小于容差，则视为到期。

        Args:
            expression: Cron 表达式
            base_time: 基准时间，默认 now()
            tolerance_seconds: 容差秒数 (默认 60s，对应每分钟检查)

        Returns:
            是否到期
        """
        from croniter import croniter

        base = base_time or datetime.now()
        cron = croniter(expression, base)
        prev_time = cron.get_prev(datetime)
        delta = (base - prev_time).total_seconds()
        return delta < tolerance_seconds

    @staticmethod
    def is_valid(expression: str) -> bool:
        """检查 Cron 表达式是否合法。"""
        try:
            from croniter import croniter
            return croniter.is_valid(expression)
        except Exception:
            return False

    @staticmethod
    def describe(expression: str) -> str:
        """
        返回 Cron 表达式的人类可读描述。

        简单实现，覆盖常见模式。
        """
        parts = expression.strip().split()
        if len(parts) != 5:
            return f"无效表达式: {expression}"

        minute, hour, day, month, weekday = parts

        # 常见模式
        if expression == "* * * * *":
            return "每分钟"

        if minute != "*" and hour != "*" and day == "*" and month == "*":
            if weekday == "*":
                return f"每天 {hour}:{minute.zfill(2)}"
            weekday_names = {
                "0": "周日", "1": "周一", "2": "周二", "3": "周三",
                "4": "周四", "5": "周五", "6": "周六", "7": "周日",
            }
            wd = weekday_names.get(weekday, f"周{weekday}")
            return f"每{wd} {hour}:{minute.zfill(2)}"

        if "/" in minute:
            interval = minute.split("/")[1]
            return f"每 {interval} 分钟"

        if "/" in hour:
            interval = hour.split("/")[1]
            return f"每 {interval} 小时"

        return f"Cron: {expression}"

    @staticmethod
    def next_n_runs(
        expression: str,
        n: int = 5,
        base_time: datetime | None = None,
    ) -> list[datetime]:
        """返回接下来 N 次执行时间。"""
        from croniter import croniter

        base = base_time or datetime.now()
        cron = croniter(expression, base)
        return [cron.get_next(datetime) for _ in range(n)]

    @staticmethod
    def parse_interval(interval_str: str) -> timedelta | None:
        """
        解析 interval 格式的调度 (非 Cron)。

        格式: "30m", "2h", "1d"

        Returns:
            timedelta 或 None (解析失败)
        """
        interval_str = interval_str.strip().lower()
        if not interval_str:
            return None

        try:
            unit = interval_str[-1]
            value = int(interval_str[:-1])

            if unit == "s":
                return timedelta(seconds=value)
            elif unit == "m":
                return timedelta(minutes=value)
            elif unit == "h":
                return timedelta(hours=value)
            elif unit == "d":
                return timedelta(days=value)
            else:
                logger.warning("未知 interval 单位: %s", unit)
                return None
        except (ValueError, IndexError):
            logger.warning("无法解析 interval: %s", interval_str)
            return None
