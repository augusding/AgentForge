"""
Knowledge Sync Engine — 知识同步引擎

负责协调：连接器 → 数据拉取 → 转换管道 → 向量化存储
支持：手动触发、定时调度（cron）、增量同步

流程：
1. 从 ConnectorStore 读取配置和同步状态
2. 调用连接器 fetch_data() 拉取数据（含增量）
3. 通过 Transform Pipeline 转换为文本块
4. 存入 KnowledgeBase（ChromaDB）
5. 更新同步状态和日志
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

from knowledge.connectors.base import (
    BaseConnector,
    ConnectorConfig,
    Document,
    FetchResult,
    SyncLog,
    SyncState,
    registry,
)
from knowledge.connector_store import ConnectorStore

logger = logging.getLogger(__name__)


class SyncEngine:
    """知识同步引擎。"""

    def __init__(
        self,
        connector_store: ConnectorStore,
        knowledge_base: Any = None,  # KnowledgeBase 实例（可选，延迟注入）
        db_path: str = "data/memories.db",
    ):
        self._store = connector_store
        self._kb = knowledge_base
        self._db_path = db_path
        self._running_syncs: set[str] = set()  # 正在同步的 connector_id

    def set_knowledge_base(self, kb: Any) -> None:
        """注入 KnowledgeBase 实例。"""
        self._kb = kb

    async def sync_connector(
        self,
        connector_id: str,
        org_id: str = "",
        full_sync: bool = False,
    ) -> SyncLog:
        """
        执行单个连接器的同步。

        Args:
            connector_id: 连接器ID
            org_id: 组织ID
            full_sync: True=全量同步（忽略游标），False=增量同步
        Returns:
            SyncLog 同步日志
        """
        # 防止重复同步
        if connector_id in self._running_syncs:
            return SyncLog(
                connector_id=connector_id,
                status="skipped",
                errors=["同步正在进行中，跳过"],
            )

        self._running_syncs.add(connector_id)
        sync_log = SyncLog(connector_id=connector_id)
        start_time = time.time()

        try:
            # 1. 读取配置
            cfg = await self._store.get_connector(connector_id, org_id)
            if not cfg:
                sync_log.status = "failed"
                sync_log.errors = ["连接器不存在"]
                return sync_log
            if not cfg.enabled:
                sync_log.status = "skipped"
                sync_log.errors = ["连接器已禁用"]
                return sync_log

            # 2. 获取连接器实例
            connector = registry.get(cfg.connector_type)
            if not connector:
                sync_log.status = "failed"
                sync_log.errors = [f"连接器类型不存在: {cfg.connector_type}"]
                return sync_log

            # 3. 读取同步状态（增量游标）
            state = await self._store.get_sync_state(connector_id)
            last_cursor = "" if full_sync else (state.last_sync_cursor if state else "")

            # 4. 更新状态为同步中
            if state:
                state.last_sync_status = "syncing"
                await self._store.update_sync_state(state)

            logger.info("开始同步: %s (%s) %s",
                        cfg.name, cfg.connector_type,
                        "全量" if full_sync else "增量")

            # 5. 拉取数据（可能分页）
            all_docs: list[Document] = []
            all_deleted: list[str] = []
            all_errors: list[str] = []
            cursor = last_cursor

            while True:
                result: FetchResult = await connector.fetch_data(
                    config=cfg.config,
                    field_mapping=cfg.field_mapping,
                    last_cursor=cursor,
                )
                all_docs.extend(result.documents)
                all_deleted.extend(result.deleted_ids)
                all_errors.extend(result.errors)
                cursor = result.new_cursor

                if not result.has_more:
                    break

                # 安全阀：最多拉取 50 页
                if len(all_docs) > 25000:
                    all_errors.append("数据量过大，已截断（最大 25000 条）")
                    break

            logger.info("拉取完成: %d 文档, %d 删除, %d 错误",
                        len(all_docs), len(all_deleted), len(all_errors))

            # 6. 转换 + 入库（通过 KnowledgeBase 的分块和向量化管道）
            docs_added = 0
            docs_updated = 0
            docs_deleted = 0

            if self._kb and all_docs:
                for doc in all_docs:
                    try:
                        # 组合前缀标识来源连接器
                        chunk_prefix = f"connector_{connector_id}_{doc.source_id}"
                        await self._kb.ingest_text(
                            text=doc.content,
                            source=chunk_prefix,
                            metadata={
                                "connector_id": connector_id,
                                "source_id": doc.source_id,
                                "title": doc.title,
                                "source_type": doc.source_type,
                                **doc.metadata,
                            },
                        )
                        docs_added += 1
                    except Exception as e:
                        all_errors.append(f"入库失败 {doc.source_id}: {e}")
                        logger.warning("文档入库失败: %s — %s", doc.source_id, e)

            if self._kb and all_deleted:
                for del_id in all_deleted:
                    try:
                        chunk_prefix = f"connector_{connector_id}_{del_id}"
                        await self._kb.delete_by_source(chunk_prefix)
                        docs_deleted += 1
                    except Exception as e:
                        logger.debug("删除文档失败: %s — %s", del_id, e)

            # 7. 更新同步状态
            duration = time.time() - start_time
            status = "success" if not all_errors else ("partial" if all_docs else "failed")

            if state:
                state.last_sync_at = datetime.utcnow().isoformat()
                state.last_sync_status = status
                state.last_sync_cursor = cursor
                state.docs_total = (state.docs_total or 0) + docs_added - docs_deleted
                state.docs_added = docs_added
                state.docs_updated = docs_updated
                state.docs_deleted = docs_deleted
                state.error_message = "; ".join(all_errors[:5]) if all_errors else ""
                await self._store.update_sync_state(state)

            # 8. 记录同步日志
            sync_log.finished_at = datetime.utcnow().isoformat()
            sync_log.status = status
            sync_log.docs_added = docs_added
            sync_log.docs_updated = docs_updated
            sync_log.docs_deleted = docs_deleted
            sync_log.errors = all_errors[:20]
            sync_log.duration_seconds = round(duration, 2)
            await self._store.add_sync_log(sync_log)

            logger.info("同步完成: %s — %s (%.1fs, +%d/-%d, %d 错误)",
                        cfg.name, status, duration, docs_added, docs_deleted, len(all_errors))

        except Exception as e:
            sync_log.finished_at = datetime.utcnow().isoformat()
            sync_log.status = "failed"
            sync_log.errors = [str(e)]
            sync_log.duration_seconds = round(time.time() - start_time, 2)
            logger.error("同步异常: %s — %s", connector_id, e, exc_info=True)

            try:
                await self._store.add_sync_log(sync_log)
                state = await self._store.get_sync_state(connector_id)
                if state:
                    state.last_sync_at = datetime.utcnow().isoformat()
                    state.last_sync_status = "failed"
                    state.error_message = str(e)
                    await self._store.update_sync_state(state)
            except Exception:
                pass

        finally:
            self._running_syncs.discard(connector_id)

        return sync_log

    async def sync_all_cron(self, org_id: str = "") -> list[SyncLog]:
        """
        执行所有启用了 cron 同步的连接器。
        由定时调度器调用。
        """
        connectors = await self._store.list_connectors(org_id)
        logs = []
        for cfg in connectors:
            if cfg.enabled and cfg.sync_strategy == "cron":
                log = await self.sync_connector(cfg.id, org_id)
                logs.append(log)
        return logs

    def is_syncing(self, connector_id: str) -> bool:
        """检查是否正在同步。"""
        return connector_id in self._running_syncs
