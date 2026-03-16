"""
统一触发器系统 -- WorkflowTrigger 模型 + TriggerManager。

替代原有的 ScheduleManager + WebhookManager + HeartbeatScheduler 三套系统,
提供统一的触发器生命周期管理: 创建 -> 启用 -> 暂停 -> 删除。

触发器类型:
- schedule: 定时触发 (cron / interval)
- webhook: HTTP 回调触发
- once: 一次性延迟执行
- manual: 手动触发 (仅标记, 不注册调度)
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from typing import Any, Callable, Awaitable
from uuid import uuid4

logger = logging.getLogger(__name__)


# ── Cron 解析器 (从 scheduler.py 复用) ──────────────────────


def _parse_cron_field(field_str: str, min_val: int, max_val: int) -> set[int]:
    """解析单个 cron 字段, 返回匹配的值集合。"""
    values: set[int] = set()
    for part in field_str.split(","):
        part = part.strip()
        if part.startswith("*/"):
            step = int(part[2:])
            values.update(range(min_val, max_val + 1, step))
        elif "-" in part:
            step = 1
            if "/" in part:
                range_part, step_str = part.split("/")
                step = int(step_str)
            else:
                range_part = part
            start, end = range_part.split("-")
            values.update(range(int(start), int(end) + 1, step))
        elif part == "*":
            values.update(range(min_val, max_val + 1))
        else:
            values.add(int(part))
    return values


def cron_matches(expression: str, dt: datetime) -> bool:
    """判断 datetime 是否匹配 cron 表达式 (minute hour day month weekday)。"""
    parts = expression.strip().split()
    if len(parts) != 5:
        return False
    try:
        minutes = _parse_cron_field(parts[0], 0, 59)
        hours = _parse_cron_field(parts[1], 0, 23)
        days = _parse_cron_field(parts[2], 1, 31)
        months = _parse_cron_field(parts[3], 1, 12)
        weekdays = _parse_cron_field(parts[4], 0, 6)
    except (ValueError, IndexError):
        return False
    cron_weekday = (dt.weekday() + 1) % 7
    return (
        dt.minute in minutes
        and dt.hour in hours
        and dt.day in days
        and dt.month in months
        and cron_weekday in weekdays
    )


def compute_next_run(rule: str, cron_expression: str = "",
                     interval_minutes: int = 60,
                     run_at: float = 0.0) -> float | None:
    """计算下次执行时间 (UTC timestamp)。"""
    now = time.time()
    if rule == "once":
        return run_at if run_at > now else None
    if rule == "interval":
        return now + interval_minutes * 60
    if rule == "cron" and cron_expression:
        # 暴力搜索未来 48 小时内的下一个匹配点
        dt = datetime.fromtimestamp(now).replace(second=0, microsecond=0)
        for _ in range(2880):  # 48h * 60min
            dt += timedelta(minutes=1)
            if cron_matches(cron_expression, dt):
                return dt.timestamp()
    return None


# ── WorkflowTrigger 数据模型 ────────────────────────────────


@dataclass
class WorkflowTrigger:
    """一个触发器实例。"""
    id: str = ""
    workflow_id: str = ""
    type: str = "schedule"         # schedule | webhook | once | manual
    name: str = ""
    enabled: bool = True

    # 调度配置 (schedule / once)
    rule: str = "cron"             # cron | interval | once
    cron_expression: str = ""
    interval_minutes: int = 60
    run_at: float = 0.0            # once 模式的目标时间 (timestamp)

    # Webhook 配置
    webhook_path: str = ""
    webhook_method: str = "POST"
    webhook_secret: str = ""

    # 运行时状态
    last_run: float = 0.0
    next_run: float = 0.0
    run_count: int = 0
    last_status: str = ""          # success | failed | ""

    # 元信息
    created_by: str = "editor"     # chat | editor | api
    created_at: float = 0.0
    trigger_params: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.id:
            self.id = f"trg_{uuid4().hex[:8]}"
        if not self.created_at:
            self.created_at = time.time()

    def to_dict(self) -> dict:
        d = asdict(self)
        # 转换时间为 ISO 格式便于前端展示
        for ts_key in ("last_run", "created_at", "run_at"):
            v = d.get(ts_key)
            if v and v > 0:
                d[f"{ts_key}_iso"] = datetime.fromtimestamp(v).isoformat()
        if d.get("next_run") and d["next_run"] > 0:
            d["next_run_iso"] = datetime.fromtimestamp(d["next_run"]).isoformat()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> WorkflowTrigger:
        known_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in d.items() if k in known_fields}
        # 类型修正 (SQLite 返回 int 而非 bool, JSON 可能返回 str)
        if "enabled" in filtered:
            filtered["enabled"] = bool(filtered["enabled"])
        for float_key in ("last_run", "next_run", "run_at", "created_at"):
            if float_key in filtered and filtered[float_key] is not None:
                filtered[float_key] = float(filtered[float_key])
        for int_key in ("interval_minutes", "run_count"):
            if int_key in filtered and filtered[int_key] is not None:
                filtered[int_key] = int(filtered[int_key])
        if "trigger_params" in filtered and isinstance(filtered["trigger_params"], str):
            import json
            try:
                filtered["trigger_params"] = json.loads(filtered["trigger_params"])
            except (json.JSONDecodeError, TypeError):
                filtered["trigger_params"] = {}
        return cls(**filtered)

    def compute_next(self) -> float | None:
        """计算并更新 next_run。"""
        nr = compute_next_run(
            self.rule, self.cron_expression,
            self.interval_minutes, self.run_at,
        )
        if nr:
            self.next_run = nr
        return nr


# ── TriggerManager -- 统一触发器管理 ────────────────────────


class TriggerManager:
    """
    统一触发器管理器, 合并 ScheduleManager + WebhookManager。

    职责:
    1. 内存中维护活跃触发器, 30s 轮询检查到期的 schedule/once 触发器
    2. 管理 webhook path -> trigger 映射
    3. 提供 CRUD + pause/resume 接口
    4. 持久化到 SQLite (通过外部传入的 store)
    """

    def __init__(
        self,
        execute_fn: Callable[[str, list[dict]], Awaitable[Any]],
        store: Any = None,   # WorkflowStore (带 trigger 方法)
        check_interval: float = 30.0,
        on_complete: Callable | None = None,  # async (trigger, status, error) -> None
    ):
        self._execute_fn = execute_fn
        self._store = store
        self._check_interval = check_interval
        self._on_complete = on_complete

        # 内存索引
        self._triggers: dict[str, WorkflowTrigger] = {}    # id -> trigger
        self._webhook_map: dict[str, str] = {}              # path -> trigger_id
        self._webhook_logs: list[dict] = []                 # 调用日志 ring buffer
        self._task: asyncio.Task | None = None
        self._running = False

    # ── 生命周期 ──────────────────────────────────────────

    async def load_from_db(self) -> int:
        """从数据库加载所有 enabled 触发器到内存。"""
        if not self._store:
            return 0
        rows = await self._store.list_triggers(enabled_only=True)
        count = 0
        for row in rows:
            trg = WorkflowTrigger.from_dict(row)
            self._register_memory(trg)
            count += 1
        logger.info("TriggerManager loaded %d triggers from DB", count)
        return count

    def start(self) -> None:
        """启动调度轮询。"""
        if self._running:
            return
        self._running = True
        self._task = asyncio.ensure_future(self._loop())
        logger.info("TriggerManager started (check every %.0fs)", self._check_interval)

    async def stop(self) -> None:
        """停止调度轮询。"""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("TriggerManager stopped")

    # ── CRUD ──────────────────────────────────────────────

    async def create(self, trigger: WorkflowTrigger) -> WorkflowTrigger:
        """创建触发器, 持久化并注册到内存。"""
        trigger.compute_next()
        if self._store:
            await self._store.save_trigger(trigger)
        if trigger.enabled:
            self._register_memory(trigger)
        logger.info("Trigger created: %s (%s) for workflow %s",
                     trigger.id, trigger.type, trigger.workflow_id)
        return trigger

    async def update(self, trigger: WorkflowTrigger) -> WorkflowTrigger:
        """更新触发器。"""
        trigger.compute_next()
        if self._store:
            await self._store.save_trigger(trigger)
        # 重新注册
        self._unregister_memory(trigger.id)
        if trigger.enabled:
            self._register_memory(trigger)
        return trigger

    async def delete(self, trigger_id: str) -> bool:
        """删除触发器。"""
        self._unregister_memory(trigger_id)
        if self._store:
            return await self._store.delete_trigger(trigger_id)
        return True

    async def pause(self, trigger_id: str) -> WorkflowTrigger | None:
        """暂停触发器。"""
        trg = await self.get(trigger_id)
        if not trg:
            return None
        trg.enabled = False
        if self._store:
            await self._store.save_trigger(trg)
        self._unregister_memory(trigger_id)
        logger.info("Trigger paused: %s", trigger_id)
        return trg

    async def resume(self, trigger_id: str) -> WorkflowTrigger | None:
        """恢复触发器。"""
        trg = await self.get(trigger_id)
        if not trg:
            return None
        trg.enabled = True
        trg.compute_next()
        if self._store:
            await self._store.save_trigger(trg)
        self._register_memory(trg)
        logger.info("Trigger resumed: %s", trigger_id)
        return trg

    async def get(self, trigger_id: str) -> WorkflowTrigger | None:
        """获取单个触发器 (优先内存, 回退 DB)。"""
        trg = self._triggers.get(trigger_id)
        if trg:
            return trg
        if self._store:
            row = await self._store.get_trigger(trigger_id)
            if row:
                return WorkflowTrigger.from_dict(row)
        return None

    async def list_triggers(self, workflow_id: str = "") -> list[WorkflowTrigger]:
        """列出触发器 (从 DB 获取完整列表)。"""
        if self._store:
            rows = await self._store.list_triggers(workflow_id=workflow_id)
            return [WorkflowTrigger.from_dict(r) for r in rows]
        return list(self._triggers.values())

    async def find_by_workflow(self, workflow_id: str) -> list[WorkflowTrigger]:
        """查找某工作流的所有触发器。"""
        return await self.list_triggers(workflow_id=workflow_id)

    async def find_by_name(self, name_query: str) -> list[WorkflowTrigger]:
        """按名称模糊搜索触发器。"""
        if self._store:
            rows = await self._store.search_triggers(name_query)
            return [WorkflowTrigger.from_dict(r) for r in rows]
        query_lower = name_query.lower()
        return [t for t in self._triggers.values()
                if query_lower in t.name.lower()]

    async def delete_by_workflow(self, workflow_id: str) -> int:
        """删除某工作流的所有触发器。"""
        triggers = await self.find_by_workflow(workflow_id)
        for trg in triggers:
            await self.delete(trg.id)
        return len(triggers)

    # ── Webhook 处理 ──────────────────────────────────────

    async def handle_webhook(self, path: str, method: str,
                             body: dict, headers: dict,
                             query: dict) -> dict[str, Any]:
        """处理 webhook 请求, 含签名验证和调用日志。"""
        path = "/" + path.strip("/")
        trigger_id = self._webhook_map.get(path)
        if not trigger_id:
            self._log_webhook_call(path, method, 404, "no_route")
            return {"error": "No webhook registered for this path", "status": 404}

        trg = self._triggers.get(trigger_id)
        if not trg:
            self._log_webhook_call(path, method, 404, "trigger_missing")
            return {"error": "Trigger not found", "status": 404}

        # 验证 HTTP 方法
        if trg.webhook_method.upper() != method.upper():
            self._log_webhook_call(path, method, 405, "method_mismatch")
            return {"error": f"Method {method} not allowed", "status": 405}

        # 签名验证 (如果配置了 secret)
        if trg.webhook_secret:
            sig_header = headers.get("X-Webhook-Signature", headers.get("x-webhook-signature", ""))
            if not self._verify_signature(trg.webhook_secret, body, sig_header):
                self._log_webhook_call(path, method, 401, "sig_invalid", trg.id)
                return {"error": "Invalid signature", "status": 401}

        trigger_data = [{
            "trigger": "webhook",
            "trigger_id": trg.id,
            "path": path,
            "method": method,
            "body": body,
            "headers": {k: v for k, v in headers.items()
                        if k.lower() not in ("authorization", "cookie", "x-webhook-signature")},
            "query": query,
            "timestamp": datetime.now().isoformat(),
        }]

        try:
            state = await self._execute_fn(trg.workflow_id, trigger_data)
            await self._update_run_status(trg, "success")
            exec_id = state.execution_id if hasattr(state, "execution_id") else ""
            self._log_webhook_call(path, method, 200, "success", trg.id, exec_id)
            return {
                "status": 200,
                "executionId": exec_id,
                "workflowStatus": state.status if hasattr(state, "status") else "unknown",
            }
        except Exception as e:
            await self._update_run_status(trg, "failed")
            self._log_webhook_call(path, method, 500, "execution_error", trg.id, error=str(e))
            logger.error("Webhook workflow %s failed: %s", trg.workflow_id, e)
            return {"error": str(e), "status": 500}

    @staticmethod
    def _verify_signature(secret: str, body: dict, signature: str) -> bool:
        """验证 HMAC-SHA256 签名: X-Webhook-Signature = sha256=<hex>"""
        if not signature:
            return False
        body_bytes = json.dumps(body, sort_keys=True, ensure_ascii=False).encode()
        expected = hmac.new(secret.encode(), body_bytes, hashlib.sha256).hexdigest()
        # 支持 "sha256=xxx" 和裸 hex 两种格式
        sig_value = signature.removeprefix("sha256=")
        return hmac.compare_digest(expected, sig_value)

    def _log_webhook_call(self, path: str, method: str, status: int,
                          result: str, trigger_id: str = "",
                          execution_id: str = "", error: str = "") -> None:
        """记录 webhook 调用日志 (append to in-memory ring buffer)。"""
        entry = {
            "path": path,
            "method": method,
            "status": status,
            "result": result,
            "trigger_id": trigger_id,
            "execution_id": execution_id,
            "error": error,
            "timestamp": datetime.now().isoformat(),
        }
        self._webhook_logs.append(entry)
        # 保留最近 100 条
        if len(self._webhook_logs) > 100:
            self._webhook_logs = self._webhook_logs[-100:]
        level = logging.INFO if status < 400 else logging.WARNING
        logger.log(level, "Webhook call: %s %s -> %d (%s)", method, path, status, result)

    def get_webhook_logs(self, limit: int = 50) -> list[dict]:
        """获取最近的 webhook 调用日志。"""
        return list(reversed(self._webhook_logs[-limit:]))

    # ── 同步触发器 (从工作流节点) ─────────────────────────

    async def sync_from_workflow(self, wf) -> None:
        """
        从工作流的触发器节点同步到 trigger 表。
        用于可视化编辑器保存时自动同步 (P2 功能, 但基础逻辑先实现)。
        """
        # 删除该工作流通过 editor 创建的旧触发器
        existing = await self.find_by_workflow(wf.id)
        for trg in existing:
            if trg.created_by == "editor":
                await self.delete(trg.id)

        if not wf.active:
            return

        for nd in wf.nodes:
            if nd.disabled:
                continue
            p = nd.parameters

            if nd.type == "scheduleTrigger":
                trg = WorkflowTrigger(
                    workflow_id=wf.id,
                    type="schedule",
                    name=f"{wf.name} - Schedule",
                    rule=p.get("rule", "interval"),
                    cron_expression=p.get("cronExpression", ""),
                    interval_minutes=int(p.get("intervalMinutes", 60)),
                    created_by="editor",
                )
                await self.create(trg)

            elif nd.type == "webhookTrigger":
                path = p.get("path", "")
                if path:
                    trg = WorkflowTrigger(
                        workflow_id=wf.id,
                        type="webhook",
                        name=f"{wf.name} - Webhook",
                        webhook_path=path,
                        webhook_method=p.get("method", "POST"),
                        created_by="editor",
                    )
                    await self.create(trg)

    # ── 内部方法 ──────────────────────────────────────────

    def _register_memory(self, trg: WorkflowTrigger) -> None:
        """注册触发器到内存索引。"""
        self._triggers[trg.id] = trg
        if trg.type == "webhook" and trg.webhook_path:
            path = "/" + trg.webhook_path.strip("/")
            self._webhook_map[path] = trg.id

    def _unregister_memory(self, trigger_id: str) -> None:
        """从内存索引移除触发器。"""
        trg = self._triggers.pop(trigger_id, None)
        if trg and trg.type == "webhook" and trg.webhook_path:
            path = "/" + trg.webhook_path.strip("/")
            self._webhook_map.pop(path, None)

    async def _update_run_status(self, trg: WorkflowTrigger, status: str) -> None:
        """更新触发器执行状态。"""
        trg.last_run = time.time()
        trg.run_count += 1
        trg.last_status = status
        trg.compute_next()
        if self._store:
            await self._store.save_trigger(trg)

    async def _loop(self) -> None:
        """调度主循环。"""
        while self._running:
            try:
                await self._check_triggers()
            except Exception as e:
                logger.error("Trigger check error: %s", e, exc_info=True)
            await asyncio.sleep(self._check_interval)

    async def _check_triggers(self) -> None:
        """检查并执行到期的定时/一次性触发器。"""
        now = time.time()
        now_dt = datetime.fromtimestamp(now)

        for trg in list(self._triggers.values()):
            if not trg.enabled:
                continue
            if trg.type not in ("schedule", "once"):
                continue

            should_run = False

            if trg.type == "once":
                # 一次性: 到达目标时间则执行
                if trg.run_at and now >= trg.run_at:
                    should_run = True

            elif trg.rule == "interval":
                elapsed = now - trg.last_run
                if elapsed >= trg.interval_minutes * 60:
                    should_run = True

            elif trg.rule == "cron":
                if cron_matches(trg.cron_expression, now_dt):
                    # 同一分钟不重复执行
                    if trg.last_run:
                        last_dt = datetime.fromtimestamp(trg.last_run)
                        if (last_dt.minute == now_dt.minute
                                and last_dt.hour == now_dt.hour
                                and last_dt.date() == now_dt.date()):
                            continue
                    should_run = True

            if should_run:
                await self._execute_trigger(trg)

    async def _execute_trigger(self, trg: WorkflowTrigger) -> None:
        """执行一个触发器, 完成后发送通知。"""
        logger.info("Trigger fired: %s (%s) for workflow %s",
                     trg.id, trg.type, trg.workflow_id)

        trigger_data = [{
            "trigger": trg.type,
            "trigger_id": trg.id,
            "rule": trg.rule,
            "timestamp": datetime.now().isoformat(),
            "runCount": trg.run_count + 1,
        }]

        status = "success"
        error_msg = ""
        try:
            state = await self._execute_fn(trg.workflow_id, trigger_data)
            if state and hasattr(state, "status") and state.status == "failed":
                status = "failed"
                error_msg = "workflow execution failed"
            await self._update_run_status(trg, status)
        except Exception as e:
            status = "failed"
            error_msg = str(e)
            await self._update_run_status(trg, "failed")
            logger.error("Trigger %s execution failed: %s", trg.id, e, exc_info=True)

        # 执行完成通知 (通过回调, 由外部处理推送)
        if self._on_complete:
            try:
                await self._on_complete(trg, status, error_msg)
            except Exception as e:
                logger.warning("Trigger completion callback error: %s", e)

        # 一次性触发器执行后自动禁用
        if trg.type == "once":
            trg.enabled = False
            self._unregister_memory(trg.id)
            if self._store:
                await self._store.save_trigger(trg)
            logger.info("One-time trigger %s auto-disabled after execution", trg.id)

    # ── 兼容旧接口 (供 api.py 平滑迁移) ──────────────────

    @property
    def jobs(self) -> dict[str, Any]:
        """兼容旧 ScheduleManager.jobs 属性, 返回 schedule 类型触发器。"""
        result = {}
        for trg in self._triggers.values():
            if trg.type in ("schedule", "once"):
                result[trg.workflow_id] = trg
        return result

    @property
    def routes(self) -> dict[str, dict[str, str]]:
        """兼容旧 WebhookManager.routes 属性。"""
        result = {}
        for path, tid in self._webhook_map.items():
            trg = self._triggers.get(tid)
            if trg:
                result[path] = {
                    "workflow_id": trg.workflow_id,
                    "method": trg.webhook_method,
                }
        return result
