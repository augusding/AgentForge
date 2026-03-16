"""
AgentForge V3 — Heartbeat 定时调度器

基于 asyncio 的轻量级定时任务调度器，
从 Profile 的 heartbeats.yaml 加载任务配置，按 cron/interval/condition 触发执行。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any, Callable
from uuid import uuid4

from core.models import HeartbeatJobConfig, Mission
from scheduler.cron import CronParser

logger = logging.getLogger(__name__)


class HeartbeatJob:
    """运行时的单个定时任务。"""

    def __init__(self, config: HeartbeatJobConfig):
        self.config = config
        self.name = config.name
        self.enabled = config.enabled
        self.last_run: datetime | None = None
        self.next_run: datetime | None = None
        self.run_count: int = 0
        self.fail_count: int = 0
        self.last_result: str = ""
        self.last_error: str = ""

        # 计算首次执行时间
        self._compute_next_run()

    def _compute_next_run(self) -> None:
        """计算下一次执行时间。"""
        if self.config.trigger_type == "cron":
            if CronParser.is_valid(self.config.schedule):
                self.next_run = CronParser.next_run(self.config.schedule)
            else:
                logger.error("无效的 cron 表达式: %s (job=%s)", self.config.schedule, self.name)
                self.enabled = False

        elif self.config.trigger_type == "interval":
            delta = CronParser.parse_interval(self.config.schedule)
            if delta:
                self.next_run = datetime.now() + delta
            else:
                logger.error("无效的 interval: %s (job=%s)", self.config.schedule, self.name)
                self.enabled = False

        elif self.config.trigger_type == "condition":
            # condition 类型按检查间隔轮询
            self.next_run = datetime.now() + timedelta(minutes=1)

    def is_due(self) -> bool:
        """检查当前任务是否到期。"""
        if not self.enabled or not self.next_run:
            return False
        return datetime.now() >= self.next_run

    def advance(self) -> None:
        """执行完毕后，推进到下一次执行时间。"""
        self.last_run = datetime.now()
        self.run_count += 1
        self._compute_next_run()


class HeartbeatScheduler:
    """
    Heartbeat 定时调度器。

    用法:
        scheduler = HeartbeatScheduler(
            check_interval=60,
            mission_executor=my_execute_fn,
            notifier=my_notify_fn,
        )
        scheduler.load_from_profile("profiles/ecommerce")
        await scheduler.run()  # 阻塞主循环
    """

    def __init__(
        self,
        check_interval: int = 60,
        mission_executor: Callable | None = None,
        notifier: Callable | None = None,
    ):
        """
        Args:
            check_interval: 检查间隔 (秒)，默认 60
            mission_executor: 异步任务执行回调
                签名: async (Mission) -> dict  (返回结果)
            notifier: 异步通知回调
                签名: async (channels: list[str], title: str, content: str) -> None
        """
        self.check_interval = check_interval
        self._executor = mission_executor
        self._notifier = notifier
        self.jobs: dict[str, HeartbeatJob] = {}
        self._running = False
        self._task: asyncio.Task | None = None

    # ── 任务管理 ────────────────────────────────────────────

    def load_from_profile(self, profile_path: str) -> int:
        """
        从 Profile 目录加载 heartbeats.yaml。

        Args:
            profile_path: Profile 目录路径 (如 "profiles/ecommerce")

        Returns:
            加载的任务数量
        """
        import os
        import yaml

        heartbeats_file = os.path.join(profile_path, "heartbeats.yaml")
        if not os.path.exists(heartbeats_file):
            logger.warning("heartbeats.yaml 未找到: %s", heartbeats_file)
            return 0

        with open(heartbeats_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        items = data.get("heartbeats", [])
        count = 0
        for item in items:
            try:
                config = HeartbeatJobConfig(
                    name=item["name"],
                    schedule=item["schedule"],
                    trigger_type=item.get("trigger_type", "cron"),
                    agent=item["agent"],
                    instruction=item["instruction"],
                    notify=item.get("notify", ["log"]),
                    enabled=item.get("enabled", True),
                )
                self.add_job(config)
                count += 1
            except (KeyError, TypeError) as e:
                logger.error("heartbeat 配置解析失败: %s — %s", item.get("name", "?"), e)

        logger.info("从 %s 加载了 %d 个定时任务", heartbeats_file, count)
        return count

    def add_job(self, config: HeartbeatJobConfig) -> HeartbeatJob:
        """添加定时任务。"""
        job = HeartbeatJob(config)
        self.jobs[config.name] = job
        logger.info(
            "添加定时任务: %s [%s] schedule=%s agent=%s",
            config.name, config.trigger_type, config.schedule, config.agent,
        )
        return job

    def persist_job(self, config: HeartbeatJobConfig) -> None:
        """将动态创建的 job 追加到 dynamic_heartbeats.yaml 以便重启后恢复。"""
        import os
        import yaml

        persist_file = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data", "dynamic_heartbeats.yaml",
        )
        os.makedirs(os.path.dirname(persist_file), exist_ok=True)

        existing = []
        if os.path.exists(persist_file):
            with open(persist_file, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
                existing = data.get("heartbeats", [])

        existing.append({
            "name": config.name,
            "schedule": config.schedule,
            "trigger_type": config.trigger_type,
            "agent": config.agent,
            "instruction": config.instruction,
            "notify": config.notify,
            "enabled": config.enabled,
        })

        with open(persist_file, "w", encoding="utf-8") as f:
            yaml.dump(
                {"heartbeats": existing},
                f, allow_unicode=True, default_flow_style=False,
            )
        logger.info("已持久化动态定时任务: %s → %s", config.name, persist_file)

    def load_dynamic_jobs(self) -> int:
        """从 data/dynamic_heartbeats.yaml 加载动态创建的定时任务。"""
        import os
        import yaml

        persist_file = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data", "dynamic_heartbeats.yaml",
        )
        if not os.path.exists(persist_file):
            return 0

        with open(persist_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        items = data.get("heartbeats", [])
        count = 0
        for item in items:
            try:
                name = item["name"]
                if name in self.jobs:
                    continue  # 已存在则跳过
                config = HeartbeatJobConfig(
                    name=name,
                    schedule=item["schedule"],
                    trigger_type=item.get("trigger_type", "cron"),
                    agent=item["agent"],
                    instruction=item["instruction"],
                    notify=item.get("notify", ["log"]),
                    enabled=item.get("enabled", True),
                )
                self.add_job(config)
                count += 1
            except (KeyError, TypeError) as e:
                logger.error("动态 heartbeat 加载失败: %s — %s", item.get("name", "?"), e)

        if count > 0:
            logger.info("从 dynamic_heartbeats.yaml 加载了 %d 个动态定时任务", count)
        return count

    def remove_job(self, name: str) -> bool:
        """移除定时任务（内存 + 持久化文件）。"""
        if name not in self.jobs:
            return False
        del self.jobs[name]
        self._unpersist_job(name)
        logger.info("移除定时任务: %s", name)
        return True

    def _unpersist_job(self, name: str) -> None:
        """从 dynamic_heartbeats.yaml 中移除已删除的任务。"""
        import os
        import yaml

        persist_file = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data", "dynamic_heartbeats.yaml",
        )
        if not os.path.exists(persist_file):
            return

        with open(persist_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        items = data.get("heartbeats", [])
        filtered = [item for item in items if item.get("name") != name]
        if len(filtered) == len(items):
            return  # 不在动态文件中（可能是 profile 定义的）

        with open(persist_file, "w", encoding="utf-8") as f:
            yaml.dump(
                {"heartbeats": filtered},
                f, allow_unicode=True, default_flow_style=False,
            )
        logger.info("已从持久化文件移除: %s", name)

    def enable_job(self, name: str) -> bool:
        """启用任务。"""
        job = self.jobs.get(name)
        if job:
            job.enabled = True
            job._compute_next_run()
            return True
        return False

    def disable_job(self, name: str) -> bool:
        """禁用任务。"""
        job = self.jobs.get(name)
        if job:
            job.enabled = False
            return True
        return False

    def list_jobs(self) -> list[dict]:
        """列出所有任务及其状态。"""
        result = []
        for name, job in self.jobs.items():
            result.append({
                "name": name,
                "enabled": job.enabled,
                "trigger_type": job.config.trigger_type,
                "schedule": job.config.schedule,
                "agent": job.config.agent,
                "last_run": job.last_run.isoformat() if job.last_run else None,
                "next_run": job.next_run.isoformat() if job.next_run else None,
                "run_count": job.run_count,
                "fail_count": job.fail_count,
                "description": CronParser.describe(job.config.schedule)
                    if job.config.trigger_type == "cron" else job.config.schedule,
            })
        return result

    # ── 主循环 ────────────────────────────────────────────

    async def run(self) -> None:
        """
        启动调度主循环 (阻塞)。

        每 check_interval 秒检查一次所有任务。
        """
        self._running = True
        logger.info(
            "Heartbeat 调度器启动: %d 个任务, 检查间隔 %ds",
            len(self.jobs), self.check_interval,
        )

        while self._running:
            try:
                await self._tick()
            except Exception as e:
                logger.error("Heartbeat tick 异常: %s", e)

            await asyncio.sleep(self.check_interval)

        logger.info("Heartbeat 调度器已停止")

    async def start(self) -> None:
        """非阻塞启动调度器 (创建后台 asyncio.Task)。"""
        if self._task and not self._task.done():
            logger.warning("调度器已在运行")
            return
        self._task = asyncio.create_task(self.run())
        logger.info("Heartbeat 调度器后台启动")

    async def stop(self) -> None:
        """停止调度器。"""
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        logger.info("Heartbeat 调度器已停止")

    async def _tick(self) -> None:
        """单次检查：遍历所有任务，执行到期的。"""
        due_jobs = [job for job in self.jobs.values() if job.is_due()]

        if not due_jobs:
            return

        logger.info("本轮到期任务: %s", [j.name for j in due_jobs])

        # 并发执行到期任务
        tasks = [self._execute_job(job) for job in due_jobs]
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _execute_job(self, job: HeartbeatJob) -> None:
        """执行单个到期任务。"""
        logger.info("执行定时任务: %s (agent=%s)", job.name, job.config.agent)

        # 构建 Mission
        mission = Mission(
            id=f"hb_{uuid4().hex[:8]}",
            instruction=job.config.instruction,
            mode="solo",
            target_agent=job.config.agent,
            target_squad=None,
            target_agents=None,
            context={"source": "heartbeat", "job_name": job.name},
            priority="P1",
            constraints={"max_steps": 3, "timeout": 300},
        )

        try:
            if self._executor:
                result = await self._executor(mission)
                content = result.get("content", str(result)) if isinstance(result, dict) else str(result)
                job.last_result = content
                job.last_error = ""
            else:
                content = f"[模拟执行] {job.name}: {job.config.instruction}"
                job.last_result = content
                logger.warning("无 mission_executor，任务 %s 模拟执行", job.name)

            # 通知
            await self._notify_result(job, content, success=True)

        except Exception as e:
            job.fail_count += 1
            job.last_error = str(e)
            logger.error("定时任务执行失败: %s — %s", job.name, e)

            # 失败通知
            await self._notify_result(
                job, f"任务执行失败: {e}", success=False
            )

        finally:
            # 推进到下一次
            job.advance()

    async def _notify_result(
        self,
        job: HeartbeatJob,
        content: str,
        success: bool,
    ) -> None:
        """向配置的通知渠道发送结果。"""
        channels = job.config.notify
        title = f"{'[完成]' if success else '[失败]'} {job.name}"

        # 日志通知 (始终执行)
        if success:
            logger.info("Heartbeat 结果 [%s]: %s", job.name, content[:200])
        else:
            logger.error("Heartbeat 失败 [%s]: %s", job.name, content[:200])

        # 通过 notifier 回调推送到其他渠道
        push_channels = [ch for ch in channels if ch != "log"]
        if push_channels and self._notifier:
            try:
                await self._notifier(push_channels, title, content)
            except Exception as e:
                logger.error("Heartbeat 通知推送失败: %s — %s", job.name, e)

    # ── 运行中查询 ────────────────────────────────────────

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def total_jobs(self) -> int:
        return len(self.jobs)

    @property
    def enabled_jobs(self) -> int:
        return sum(1 for j in self.jobs.values() if j.enabled)

    def get_job_status(self, name: str) -> dict | None:
        """获取指定任务的详细状态。"""
        job = self.jobs.get(name)
        if not job:
            return None
        return {
            "name": job.name,
            "enabled": job.enabled,
            "config": {
                "schedule": job.config.schedule,
                "trigger_type": job.config.trigger_type,
                "agent": job.config.agent,
                "instruction": job.config.instruction,
                "notify": job.config.notify,
            },
            "last_run": job.last_run.isoformat() if job.last_run else None,
            "next_run": job.next_run.isoformat() if job.next_run else None,
            "run_count": job.run_count,
            "fail_count": job.fail_count,
            "last_result": job.last_result[:500] if job.last_result else "",
            "last_error": job.last_error,
        }
