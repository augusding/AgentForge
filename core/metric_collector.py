"""
AgentForge — 指标后台采集服务

按岗位 YAML 中配置的 source.refresh 频率，定期从数据源拉取指标值，
写入 business_signals 表供风险引擎和洞察引擎消费。

用法：
    collector = MetricCollector(data_registry, positions)
    await collector.start()   # 启动后台任务
    ...
    await collector.stop()    # 停止
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.data_source import DataSourceRegistry
    from core.workstation import PositionMetric, PositionTemplate

logger = logging.getLogger(__name__)

# 刷新频率映射（字符串 → 秒）
_REFRESH_INTERVALS: dict[str, int] = {
    "realtime": 0,       # 不采集（数据实时通过其他方式写入）
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "6h": 21600,
    "1d": 86400,
}


def _parse_refresh(refresh: str) -> int:
    """解析刷新频率字符串为秒数，默认 1h"""
    return _REFRESH_INTERVALS.get(refresh, 3600)


class MetricCollector:
    """
    指标后台采集服务。

    从岗位 YAML 中读取指标的 source 配置，按 refresh 频率定期拉取。
    """

    def __init__(
        self,
        data_registry: DataSourceRegistry,
        positions: list[PositionTemplate] | None = None,
    ):
        self._registry = data_registry
        self._positions = positions or []
        self._tasks: list[asyncio.Task] = []
        self._running = False

    def set_positions(self, positions: list[PositionTemplate]) -> None:
        """更新岗位列表（热更新时使用）"""
        self._positions = positions

    async def start(self) -> None:
        """启动后台采集任务"""
        if self._running:
            return

        self._running = True

        # 按 refresh 间隔分组
        groups: dict[int, list[tuple[str, PositionMetric]]] = {}
        for pos in self._positions:
            for metric in pos.dashboard_metrics:
                source = metric.source
                if not source:
                    continue

                source_type = source.get("type", "manual")
                # manual 和 realtime 不需要主动采集
                if source_type == "manual":
                    continue

                refresh = _parse_refresh(source.get("refresh", "1h"))
                if refresh <= 0:
                    continue

                groups.setdefault(refresh, []).append((pos.position_id, metric))

        if not groups:
            logger.info("MetricCollector: 无需采集的指标")
            return

        # 为每个刷新间隔创建一个后台任务
        for interval, metrics in groups.items():
            task = asyncio.create_task(
                self._collection_loop(interval, metrics),
                name=f"metric_collector_{interval}s",
            )
            self._tasks.append(task)

        total = sum(len(m) for m in groups.values())
        logger.info(
            "MetricCollector 启动: %d 个指标, %d 个采集周期",
            total, len(groups),
        )

    async def stop(self) -> None:
        """停止所有后台采集任务"""
        self._running = False
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        logger.info("MetricCollector 已停止")

    async def _collection_loop(
        self,
        interval: int,
        metrics: list[tuple[str, PositionMetric]],
    ) -> None:
        """单个采集周期的循环"""
        # 首次启动延迟 5 秒，避免启动时集中请求
        await asyncio.sleep(5)

        while self._running:
            for position_id, metric in metrics:
                try:
                    await self._collect_one(position_id, metric)
                except Exception as e:
                    logger.debug(
                        "采集指标 %s/%s 失败: %s",
                        position_id, metric.key, e,
                    )

            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break

    async def _collect_one(
        self, position_id: str, metric: PositionMetric,
    ) -> None:
        """采集单个指标并写入 business_signals"""
        source = metric.source
        if not source:
            return

        source_type = source.get("type", "manual")
        provider = self._registry.get(source_type)
        if not provider:
            return

        endpoint = source.get("endpoint", "")
        query = source.get("query", metric.key)
        # 将整个 source 配置传给 Provider（含 value_path, timestamp_path 等）
        config = dict(source)

        result = await provider.fetch_metric(endpoint, query, config)
        if result is None or result.value is None:
            return

        # 写入 business_signals
        from core.daily_context import add_business_signal
        await add_business_signal(
            position_id=position_id,
            metric_key=metric.key,
            value=result.value,
            value_text=result.value_text,
            direction=metric.direction,
            source=f"collector:{source_type}",
            context=str(result.metadata) if result.metadata else "",
        )

        logger.debug(
            "采集指标: %s/%s = %s",
            position_id, metric.key, result.value,
        )
