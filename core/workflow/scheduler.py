"""
工作流调度器 — 定时触发和 Webhook 触发的运行时管理。

基于 asyncio 实现，无需外部依赖（如 APScheduler）。

功能:
1. ScheduleManager: 管理定时工作流（interval / cron）
2. WebhookManager: 管理 Webhook 路由 → 工作流映射
"""

from __future__ import annotations

import asyncio
import logging
import time
import re
from datetime import datetime, timedelta
from typing import Any, Callable, Awaitable

logger = logging.getLogger(__name__)


# ── Cron 解析器（轻量级，支持标准 5 字段 cron）────────────────


def _parse_cron_field(field: str, min_val: int, max_val: int) -> set[int]:
    """解析单个 cron 字段，返回匹配的值集合。"""
    values: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        # */n — 步进
        if part.startswith("*/"):
            step = int(part[2:])
            values.update(range(min_val, max_val + 1, step))
        # n-m/s or n-m — 范围
        elif "-" in part:
            step = 1
            if "/" in part:
                range_part, step_str = part.split("/")
                step = int(step_str)
            else:
                range_part = part
            start, end = range_part.split("-")
            values.update(range(int(start), int(end) + 1, step))
        # * — 全部
        elif part == "*":
            values.update(range(min_val, max_val + 1))
        # 单值
        else:
            values.add(int(part))
    return values


def cron_matches(expression: str, dt: datetime) -> bool:
    """判断 datetime 是否匹配 cron 表达式（minute hour day month weekday）。"""
    parts = expression.strip().split()
    if len(parts) != 5:
        return False
    try:
        minutes = _parse_cron_field(parts[0], 0, 59)
        hours = _parse_cron_field(parts[1], 0, 23)
        days = _parse_cron_field(parts[2], 1, 31)
        months = _parse_cron_field(parts[3], 1, 12)
        weekdays = _parse_cron_field(parts[4], 0, 6)  # 0=Sunday
    except (ValueError, IndexError):
        return False

    # Python weekday: Monday=0, cron: Sunday=0
    cron_weekday = (dt.weekday() + 1) % 7

    return (
        dt.minute in minutes
        and dt.hour in hours
        and dt.day in days
        and dt.month in months
        and cron_weekday in weekdays
    )


# ── 调度任务定义 ──────────────────────────────────────────


class ScheduledJob:
    """一个定时调度任务。"""

    def __init__(
        self,
        workflow_id: str,
        rule: str,  # "interval" | "cron"
        interval_minutes: int = 60,
        cron_expression: str = "",
    ):
        self.workflow_id = workflow_id
        self.rule = rule
        self.interval_minutes = interval_minutes
        self.cron_expression = cron_expression
        self.last_run: float = 0.0
        self.run_count: int = 0


# ── ScheduleManager ──────────────────────────────────────


class ScheduleManager:
    """
    定时工作流调度管理器。

    启动后每 30 秒检查一次是否有到期的定时工作流，到期则触发执行。
    """

    def __init__(
        self,
        execute_fn: Callable[[str, list[dict]], Awaitable[Any]],
        check_interval: float = 30.0,
    ):
        """
        Args:
            execute_fn: 异步函数 (workflow_id, trigger_data) -> state
            check_interval: 调度检查间隔（秒）
        """
        self._execute_fn = execute_fn
        self._check_interval = check_interval
        self._jobs: dict[str, ScheduledJob] = {}
        self._task: asyncio.Task | None = None
        self._running = False

    def add_job(self, workflow_id: str, rule: str,
                interval_minutes: int = 60, cron_expression: str = "") -> None:
        """注册或更新一个定时任务。"""
        self._jobs[workflow_id] = ScheduledJob(
            workflow_id=workflow_id,
            rule=rule,
            interval_minutes=interval_minutes,
            cron_expression=cron_expression,
        )
        logger.info(
            "Schedule added: workflow=%s, rule=%s, interval=%dm, cron=%s",
            workflow_id, rule, interval_minutes, cron_expression,
        )

    def remove_job(self, workflow_id: str) -> None:
        """移除定时任务。"""
        self._jobs.pop(workflow_id, None)
        logger.info("Schedule removed: workflow=%s", workflow_id)

    def start(self) -> None:
        """启动调度循环。"""
        if self._running:
            return
        self._running = True
        self._task = asyncio.ensure_future(self._loop())
        logger.info("ScheduleManager started (check every %.0fs)", self._check_interval)

    async def stop(self) -> None:
        """停止调度循环。"""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("ScheduleManager stopped")

    async def _loop(self) -> None:
        """调度主循环。"""
        while self._running:
            try:
                await self._check_jobs()
            except Exception as e:
                logger.error("Schedule check error: %s", e, exc_info=True)
            await asyncio.sleep(self._check_interval)

    async def _check_jobs(self) -> None:
        """检查并执行到期的任务。"""
        now = time.time()
        now_dt = datetime.fromtimestamp(now)

        for job in list(self._jobs.values()):
            should_run = False

            if job.rule == "interval":
                elapsed = now - job.last_run
                if elapsed >= job.interval_minutes * 60:
                    should_run = True

            elif job.rule == "cron":
                # cron 模式: 每分钟检查，匹配则执行（同一分钟内只执行一次）
                if cron_matches(job.cron_expression, now_dt):
                    # 确保同一分钟不重复执行
                    last_dt = datetime.fromtimestamp(job.last_run) if job.last_run else datetime.min
                    if last_dt.minute != now_dt.minute or last_dt.hour != now_dt.hour or last_dt.date() != now_dt.date():
                        should_run = True

            if should_run:
                job.last_run = now
                job.run_count += 1
                logger.info(
                    "Schedule triggered: workflow=%s, run #%d",
                    job.workflow_id, job.run_count,
                )
                try:
                    trigger_data = [{
                        "trigger": "schedule",
                        "rule": job.rule,
                        "timestamp": now_dt.isoformat(),
                        "runCount": job.run_count,
                    }]
                    await self._execute_fn(job.workflow_id, trigger_data)
                except Exception as e:
                    logger.error(
                        "Scheduled workflow %s failed: %s",
                        job.workflow_id, e, exc_info=True,
                    )

    @property
    def jobs(self) -> dict[str, ScheduledJob]:
        return dict(self._jobs)


# ── WebhookManager ───────────────────────────────────────


class WebhookManager:
    """
    Webhook 路由管理器 — 将 Webhook 路径映射到工作流。

    不直接注册 aiohttp 路由，而是通过一个统一的 catch-all 路由处理:
      POST/GET /api/v1/webhooks/{path:.*}
    """

    def __init__(
        self,
        execute_fn: Callable[[str, list[dict]], Awaitable[Any]],
    ):
        self._execute_fn = execute_fn
        # path -> {workflow_id, method}
        self._routes: dict[str, dict[str, str]] = {}

    def register(self, path: str, workflow_id: str, method: str = "POST") -> None:
        """注册 webhook 路由。"""
        # 标准化路径
        path = "/" + path.strip("/")
        self._routes[path] = {
            "workflow_id": workflow_id,
            "method": method.upper(),
        }
        logger.info("Webhook registered: %s %s -> workflow %s", method, path, workflow_id)

    def unregister(self, path: str) -> None:
        """注销 webhook 路由。"""
        path = "/" + path.strip("/")
        self._routes.pop(path, None)
        logger.info("Webhook unregistered: %s", path)

    def get_route(self, path: str, method: str) -> str | None:
        """根据路径和方法查找对应的 workflow_id。"""
        path = "/" + path.strip("/")
        route = self._routes.get(path)
        if route and route["method"] == method.upper():
            return route["workflow_id"]
        return None

    @property
    def routes(self) -> dict[str, dict[str, str]]:
        return dict(self._routes)

    async def handle_request(self, path: str, method: str, body: dict,
                             headers: dict, query: dict) -> dict[str, Any]:
        """处理 webhook 请求，返回执行结果。"""
        workflow_id = self.get_route(path, method)
        if not workflow_id:
            return {"error": "No webhook registered for this path", "status": 404}

        trigger_data = [{
            "trigger": "webhook",
            "path": path,
            "method": method,
            "body": body,
            "headers": headers,
            "query": query,
            "timestamp": datetime.now().isoformat(),
        }]

        try:
            state = await self._execute_fn(workflow_id, trigger_data)
            return {
                "status": 200,
                "executionId": state.execution_id if hasattr(state, "execution_id") else "",
                "workflowStatus": state.status if hasattr(state, "status") else "unknown",
            }
        except Exception as e:
            logger.error("Webhook workflow %s failed: %s", workflow_id, e)
            return {"error": str(e), "status": 500}
