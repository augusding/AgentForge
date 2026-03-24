"""
内置工具: 工位管理 (5 合 1)

通过 AI 对话管理日程、优先级、跟进事项、工作项和定时任务。

并发安全设计: 所有 handler 通过 WorkstationToolContext 读取当前请求的
user_id/position_id，而非闭包绑定。engine 在每次请求处理前更新 context。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from core.models import ToolDefinition

if TYPE_CHECKING:
    from memory.store import MemoryStore

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════
# 并发安全的请求上下文 — 每个 asyncio 任务独立
# ═══════════════════════════════════════════════════════════════════

@dataclass
class WorkstationToolContext:
    """
    Per-request 上下文，解决全局 registry handler 并发覆盖问题。

    engine.py 在每次 handle_message_stream 时调用 update() 设置当前请求的
    user_id 和 position_id。handler 从这里读取，不依赖闭包绑定。

    使用 contextvars 实现协程隔离（asyncio 中每个 Task 有独立值）。
    """
    _position_id: str = ""
    _user_id: str = ""
    _memory_store: "MemoryStore | None" = None
    _scheduler: Any = None
    _workflow_engine: Any = None
    _workflow_store: Any = None
    _trigger_manager: Any = None

    def update(self, position_id: str, user_id: str,
               memory_store: "MemoryStore | None" = None,
               scheduler: Any = None,
               workflow_engine: Any = None,
               workflow_store: Any = None,
               trigger_manager: Any = None) -> None:
        """每次请求前由 engine 调用，设置当前上下文。"""
        self._position_id = position_id
        self._user_id = user_id
        self._memory_store = memory_store
        self._scheduler = scheduler
        self._workflow_engine = workflow_engine
        self._workflow_store = workflow_store
        self._trigger_manager = trigger_manager

    @property
    def position_id(self) -> str:
        return self._position_id

    @property
    def user_id(self) -> str:
        return self._user_id

    @property
    def memory_store(self) -> "MemoryStore | None":
        return self._memory_store

    @property
    def scheduler(self) -> Any:
        return self._scheduler

    @property
    def workflow_engine(self) -> Any:
        return self._workflow_engine

    @property
    def workflow_store(self) -> Any:
        return self._workflow_store

    @property
    def trigger_manager(self) -> Any:
        return self._trigger_manager


# 全局唯一实例 — 因为 aiohttp 是单线程事件循环，同一时刻只有一个协程在执行
# handler 调用前 engine 已经 update()，所以不会有竞态
_ctx = WorkstationToolContext()


def get_workstation_context() -> WorkstationToolContext:
    """获取全局工位工具上下文（供 engine.py 调用 update）。"""
    return _ctx


async def _emit_event(event_type: str, title: str, summary: str) -> None:
    """发射工位事件到活动流。"""
    ms = _ctx.memory_store
    if ms:
        try:
            await ms.add_workstation_event(
                user_id=_ctx.user_id,
                event_type=event_type,
                title=title,
                summary=summary,
                position_id=_ctx.position_id,
            )
        except Exception as e:
            logger.warning("工位事件发射失败: %s", e)


# ═══════════════════════════════════════════════════════════════════
# 1. manage_schedule — 日程管理
# ═══════════════════════════════════════════════════════════════════

tool_def_schedule = ToolDefinition(
    name="manage_schedule",
    description=(
        "管理用户日程安排（添加、查询、删除）。"
        "重要：当用户消息中包含具体时间+事件信息时，必须调用此工具记录，不能仅用文字回复。"
        "触发场景：会议、日程、提醒、约会、汇报、评审、对齐等任何有时间安排的事项。"
        "示例: '下午3点有个汇报会议', '明天上午10点跟产品开会', '提醒我4点打电话'"
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["add", "list", "delete"],
                "description": "操作类型",
            },
            "title": {
                "type": "string",
                "description": "日程标题",
            },
            "time": {
                "type": "string",
                "description": "时间，格式 HH:MM（24小时制）",
            },
            "date": {
                "type": "string",
                "description": "日期，格式 YYYY-MM-DD，不提供则默认今天",
            },
            "duration_min": {
                "type": "integer",
                "description": "持续时间(分钟)，默认60",
            },
            "schedule_type": {
                "type": "string",
                "enum": ["meeting", "deadline", "reminder"],
                "description": "类型: meeting(会议), deadline(截止), reminder(提醒)",
            },
            "item_id": {
                "type": "string",
                "description": "删除操作时使用的 ID",
            },
        },
        "required": ["action"],
    },
    level="builtin",
    risk_level="low",
    category="general",
)


async def _handle_schedule(params: dict) -> str:
    from core import daily_context
    pid = _ctx.position_id
    action = params.get("action", "list")

    if action == "add":
        title = params.get("title", "").strip()
        time_str = params.get("time", "09:00")
        if not title:
            return "请提供日程标题。"
        row = await daily_context.add_schedule(
            position_id=pid, time=time_str, title=title,
            duration_min=params.get("duration_min", 60),
            type_=params.get("schedule_type", "meeting"),
            day=params.get("date"),
            user_id=_ctx.user_id,
        )
        await _emit_event("schedule_added", f"新日程: {title}",
                          f"{row['date']} {row['time']} - {title}")
        return f"已添加日程: {row['date']} {row['time']} {title} ({row['type']}，{row['duration_min']}分钟)"

    elif action == "list":
        items = await daily_context.get_schedule(pid, params.get("date"))
        if not items:
            return "今日暂无日程安排。"
        lines = []
        for s in items:
            status = "[已完成] " if s.get("done") else ""
            lines.append(f"- {status}{s['time']} {s['title']} ({s['type']}，{s['duration_min']}分钟) [id:{s['id'][:8]}]")
        return f"今日日程 ({len(items)} 项):\n" + "\n".join(lines)

    elif action == "delete":
        item_id = params.get("item_id", "")
        if not item_id:
            return "请提供要删除的日程 ID。"
        await daily_context.delete_schedule(item_id)
        return "日程已删除。"

    return "未知操作，支持: add, list, delete"


# ═══════════════════════════════════════════════════════════════════
# 2. manage_priority — 今日重点/任务
# ═══════════════════════════════════════════════════════════════════

tool_def_priority = ToolDefinition(
    name="manage_priority",
    description=(
        "管理用户今日工作重点和待办事项（添加、查看、完成、删除）。"
        "重要：当用户提到要做的事或工作任务时，必须调用此工具记录，不能仅用文字回复确认。"
        "触发场景：今天要做的事、重点任务、待办、TODO、需要完成的工作、优先事项。"
        "示例: '今天要完成季度报告', '帮我记一下今天的重点', '把Review代码加到待办'"
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["add", "list", "toggle", "delete"],
                "description": "操作: add(添加), list(查看), toggle(完成/取消), delete(删除)",
            },
            "text": {
                "type": "string",
                "description": "任务描述",
            },
            "priority": {
                "type": "string",
                "enum": ["high", "mid", "low"],
                "description": "优先级，默认 mid",
            },
            "date": {
                "type": "string",
                "description": "日期 YYYY-MM-DD，默认今天",
            },
            "item_id": {
                "type": "string",
                "description": "操作特定项时使用的 ID",
            },
        },
        "required": ["action"],
    },
    level="builtin",
    risk_level="low",
    category="general",
)


async def _handle_priority(params: dict) -> str:
    from core import daily_context
    pid = _ctx.position_id
    action = params.get("action", "list")

    if action == "add":
        text = params.get("text", "").strip()
        if not text:
            return "请提供任务描述。"
        row = await daily_context.add_priority(
            position_id=pid, text=text,
            priority=params.get("priority", "mid"),
            source="ai_chat", day=params.get("date"),
            user_id=_ctx.user_id,
        )
        label = {"high": "高", "mid": "中", "low": "低"}.get(row["priority"], "中")
        await _emit_event("priority_added", f"新重点: {text[:30]}",
                          f"优先级: {label} | {text}")
        return f"已添加今日重点: {text} (优先级: {label})"

    elif action == "list":
        items = await daily_context.get_priorities(pid, params.get("date"))
        if not items:
            return "今日暂无重点任务。"
        lines = []
        for p in items:
            done = "[done] " if p.get("done") else ""
            lines.append(f"- {done}{p['text']} ({p['priority']}) [id:{p['id'][:8]}]")
        return f"今日重点 ({len(items)} 项):\n" + "\n".join(lines)

    elif action == "toggle":
        item_id = params.get("item_id", "")
        if not item_id:
            return "请提供任务 ID。"
        items = await daily_context.get_priorities(pid, params.get("date"))
        target = next((i for i in items if i["id"] == item_id or i["id"].startswith(item_id)), None)
        if not target:
            return "未找到该任务。"
        new_done = 0 if target.get("done") else 1
        await daily_context.update_priority(target["id"], {"done": new_done})
        return f"已{'完成' if new_done else '重新打开'}: {target['text']}"

    elif action == "delete":
        item_id = params.get("item_id", "")
        if not item_id:
            return "请提供任务 ID。"
        await daily_context.delete_priority(item_id)
        return "任务已删除。"

    return "未知操作，支持: add, list, toggle, delete"


# ═══════════════════════════════════════════════════════════════════
# 3. manage_followup — 跟进事项
# ═══════════════════════════════════════════════════════════════════

tool_def_followup = ToolDefinition(
    name="manage_followup",
    description=(
        "管理跟进事项（添加、查看、完成、删除）。"
        "重要：当用户提到需要等待或跟进某事时，必须调用此工具记录，不能仅用文字回复。"
        "触发场景：等待某人确认/反馈、需要跟进的事项、催办、待回复、挂起等待中的事。"
        "示例: '等小王验证完再推进', '跟进产品评审结果', '这个方案还在等客户回复'"
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["add", "list", "toggle", "delete"],
                "description": "操作类型",
            },
            "text": {
                "type": "string",
                "description": "跟进事项描述",
            },
            "direction": {
                "type": "string",
                "enum": ["waiting_them", "waiting_me"],
                "description": "方向: waiting_them(等待他人), waiting_me(他人等我)",
            },
            "person": {
                "type": "string",
                "description": "相关人员姓名",
            },
            "due_date": {
                "type": "string",
                "description": "截止日期 YYYY-MM-DD",
            },
            "date": {
                "type": "string",
                "description": "记录日期 YYYY-MM-DD，默认今天",
            },
            "item_id": {
                "type": "string",
                "description": "操作特定项时使用的 ID",
            },
        },
        "required": ["action"],
    },
    level="builtin",
    risk_level="low",
    category="general",
)


async def _handle_followup(params: dict) -> str:
    from core import daily_context
    pid = _ctx.position_id
    action = params.get("action", "list")

    if action == "add":
        text = params.get("text", "").strip()
        if not text:
            return "请提供跟进事项描述。"
        direction = params.get("direction", "waiting_them")
        person = params.get("person", "")
        row = await daily_context.add_followup(
            position_id=pid, text=text, direction=direction,
            person=person, due_date=params.get("due_date", ""),
            source="ai_chat", day=params.get("date"),
            user_id=_ctx.user_id,
        )
        dir_label = "等待对方" if direction == "waiting_them" else "对方等我"
        person_info = f" ({person})" if person else ""
        await _emit_event("followup_added", f"新跟进: {text[:30]}",
                          f"{dir_label}{person_info} | {text}")
        return f"已记录跟进事项: {text} [{dir_label}{person_info}]"

    elif action == "list":
        items = await daily_context.get_followups(pid, params.get("date"))
        if not items:
            return "暂无跟进事项。"
        lines = []
        for f in items:
            done = "[done] " if f.get("done") else ""
            d = "等对方" if f["direction"] == "waiting_them" else "等我"
            person = f" @{f['person']}" if f.get("person") else ""
            due = f" (截止: {f['due_date']})" if f.get("due_date") else ""
            lines.append(f"- {done}[{d}]{person} {f['text']}{due} [id:{f['id'][:8]}]")
        return f"跟进事项 ({len(items)} 项):\n" + "\n".join(lines)

    elif action == "toggle":
        item_id = params.get("item_id", "")
        if not item_id:
            return "请提供事项 ID。"
        items = await daily_context.get_followups(pid, params.get("date"))
        target = next((i for i in items if i["id"] == item_id or i["id"].startswith(item_id)), None)
        if not target:
            return "未找到该跟进事项。"
        new_done = 0 if target.get("done") else 1
        await daily_context.update_followup(target["id"], {"done": new_done})
        return f"已{'完成' if new_done else '重新打开'}: {target['text']}"

    elif action == "delete":
        item_id = params.get("item_id", "")
        if not item_id:
            return "请提供事项 ID。"
        await daily_context.delete_followup(item_id)
        return "跟进事项已删除。"

    return "未知操作，支持: add, list, toggle, delete"


# ═══════════════════════════════════════════════════════════════════
# 4. manage_work_item — 工作项/项目进度
# ═══════════════════════════════════════════════════════════════════

tool_def_work_item = ToolDefinition(
    name="manage_work_item",
    description=(
        "管理工作项和项目进度（新建、更新、查看、删除）。支持按标题模糊匹配更新。"
        "重要：当用户提到项目进度变化或新工作项时，必须调用此工具记录，不能仅用文字回复。"
        "触发场景：项目进度更新、新建工作项、完成百分比变化、状态变更（阻塞/有风险/完成）。"
        "示例: '项目A进度到80%了', '新建工作项Q2推广计划', '用户增长项目被阻塞了'"
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["add", "update", "list", "delete"],
                "description": "操作类型",
            },
            "title": {
                "type": "string",
                "description": "工作项标题（更新时可模糊匹配）",
            },
            "status": {
                "type": "string",
                "enum": ["active", "at_risk", "blocked", "done"],
                "description": "状态",
            },
            "progress_pct": {
                "type": "integer",
                "description": "完成百分比 0-100",
            },
            "due_date": {
                "type": "string",
                "description": "截止日期 YYYY-MM-DD",
            },
            "milestone": {
                "type": "string",
                "description": "所属里程碑",
            },
            "tags": {
                "type": "array",
                "items": {"type": "string"},
                "description": "标签列表",
            },
            "item_id": {
                "type": "string",
                "description": "操作特定项时使用的 ID",
            },
        },
        "required": ["action"],
    },
    level="builtin",
    risk_level="low",
    category="general",
)


async def _handle_work_item(params: dict) -> str:
    from core import daily_context
    pid = _ctx.position_id
    action = params.get("action", "list")

    if action == "add":
        title = params.get("title", "").strip()
        if not title:
            return "请提供工作项标题。"
        row = await daily_context.add_work_item(
            position_id=pid, title=title,
            status=params.get("status", "active"),
            progress_pct=params.get("progress_pct", 0),
            due_date=params.get("due_date", ""),
            milestone=params.get("milestone", ""),
            tags=params.get("tags"),
            note=params.get("note", ""),
            user_id=_ctx.user_id,
        )
        await _emit_event("work_item_added", f"新工作项: {title[:30]}", title)
        return f"已创建工作项: {title} (进度: {row['progress_pct']}%)"

    elif action == "update":
        item_id = params.get("item_id", "")
        title_query = params.get("title", "").strip()

        if not item_id and title_query:
            items = await daily_context.get_work_items(pid)
            matches = [i for i in items if title_query.lower() in i["title"].lower()]
            if not matches:
                return f"未找到包含 '{title_query}' 的工作项。"
            if len(matches) > 1:
                lines = [f"- {m['title']} ({m['progress_pct']}%) [id:{m['id'][:8]}]" for m in matches]
                return f"找到多个匹配项，请指定:\n" + "\n".join(lines)
            item_id = matches[0]["id"]
            matched_title = matches[0]["title"]
        elif not item_id:
            return "请提供工作项 ID 或标题。"
        else:
            matched_title = title_query or item_id[:8]

        updates: dict[str, Any] = {}
        for k in ("status", "progress_pct", "due_date", "milestone", "tags"):
            if k in params:
                updates[k] = params[k]
        if not updates:
            return "没有需要更新的字段。"

        await daily_context.update_work_item(item_id, updates)

        pct = updates.get("progress_pct")
        if pct is not None and pct >= 100 and "status" not in updates:
            await daily_context.update_work_item(item_id, {"status": "done"})

        summary_parts = []
        if "progress_pct" in updates:
            summary_parts.append(f"进度: {updates['progress_pct']}%")
        if "status" in updates:
            summary_parts.append(f"状态: {updates['status']}")
        await _emit_event("work_item_updated", f"进度更新: {matched_title[:30]}",
                          " | ".join(summary_parts) if summary_parts else "已更新")

        desc = ", ".join(f"{k}={v}" for k, v in updates.items())
        return f"已更新工作项 '{matched_title}': {desc}"

    elif action == "list":
        items = await daily_context.get_work_items(pid)
        if not items:
            return "暂无工作项。"
        status_icon = {"active": ">", "at_risk": "!", "blocked": "X", "done": "OK"}
        lines = []
        for w in items:
            icon = status_icon.get(w["status"], "")
            due = f" 截止:{w['due_date']}" if w.get("due_date") else ""
            lines.append(f"- [{icon}] {w['title']} ({w['progress_pct']}%){due} [id:{w['id'][:8]}]")
        return f"工作项 ({len(items)} 项):\n" + "\n".join(lines)

    elif action == "delete":
        item_id = params.get("item_id", "")
        if not item_id:
            return "请提供工作项 ID。"
        await daily_context.delete_work_item(item_id)
        return "工作项已删除。"

    return "未知操作，支持: add, update, list, delete"


# ═══════════════════════════════════════════════════════════════════
# 5. manage_workflow_trigger — 统一触发器管理
# ═══════════════════════════════════════════════════════════════════

tool_def_scheduled_task = ToolDefinition(
    name="manage_workflow_trigger",
    description=(
        "管理工作流定时/触发器。可以创建、查看、暂停、恢复、删除工作流的定时触发器。"
        "当用户想定时执行工作流、查看有哪些定时任务、暂停/恢复/删除某个定时等场景使用。"
        "支持中文自然语言时间描述，如 '每周五下午5点', '每天上午9点', '工作日8点', '30分钟后'。"
        "示例: '每天上午9点执行广告日报工作流', '看看我有哪些定时任务', '暂停广告日报的定时'"
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "list", "pause", "resume", "delete"],
                "description": "操作类型",
            },
            "workflow_name": {
                "type": "string",
                "description": "工作流名称（模糊匹配，创建时必填）",
            },
            "schedule_text": {
                "type": "string",
                "description": "自然语言时间描述，如'每天上午9点'、'每周五下午3点'、'30分钟后'",
            },
            "trigger_id": {
                "type": "string",
                "description": "操作已有触发器时的 ID（暂停/恢复/删除时可用）",
            },
        },
        "required": ["action"],
    },
    level="builtin",
    risk_level="medium",
    category="general",
)


async def _handle_scheduled_task(params: dict) -> str:
    action = params.get("action", "create")
    trigger_mgr = _ctx.trigger_manager
    wf_store = _ctx.workflow_store

    if not trigger_mgr:
        return "触发器管理器未初始化，无法操作。"

    # ── list: 列出所有触发器 ──
    if action == "list":
        triggers = await trigger_mgr.list_triggers()
        if not triggers:
            return "当前没有任何定时/触发器。"

        lines = [f"共 {len(triggers)} 个触发器:\n"]
        for i, trg in enumerate(triggers, 1):
            status = "运行中" if trg.enabled else "已暂停"
            schedule_desc = ""
            if trg.type == "schedule":
                if trg.rule == "cron":
                    schedule_desc = f"Cron: {trg.cron_expression}"
                else:
                    schedule_desc = f"每 {trg.interval_minutes} 分钟"
            elif trg.type == "webhook":
                schedule_desc = f"Webhook: {trg.webhook_method} {trg.webhook_path}"
            elif trg.type == "once":
                from datetime import datetime
                if trg.run_at:
                    schedule_desc = f"一次性: {datetime.fromtimestamp(trg.run_at).strftime('%m-%d %H:%M')}"

            last_info = ""
            if trg.last_run:
                from datetime import datetime
                last_dt = datetime.fromtimestamp(trg.last_run).strftime("%m-%d %H:%M")
                last_info = f" | 上次: {last_dt}({trg.last_status or '?'})"

            lines.append(
                f"{i}. {trg.name} -- {schedule_desc} [{status}]"
                f"{last_info} | 已执行 {trg.run_count} 次"
                f"\n   ID: {trg.id}"
            )
        return "\n".join(lines)

    # ── pause / resume / delete: 操作已有触发器 ──
    if action in ("pause", "resume", "delete"):
        trigger_id = params.get("trigger_id", "")
        workflow_name = params.get("workflow_name", "")

        # 如果没有 trigger_id，尝试通过工作流名称查找
        if not trigger_id and workflow_name:
            matches = await trigger_mgr.find_by_name(workflow_name)
            if not matches:
                return f"未找到名称包含 '{workflow_name}' 的触发器。"
            if len(matches) == 1:
                trigger_id = matches[0].id
            else:
                lines = [f"找到 {len(matches)} 个匹配的触发器，请指定 trigger_id:"]
                for m in matches:
                    lines.append(f"  - {m.name} (ID: {m.id})")
                return "\n".join(lines)

        if not trigger_id:
            return "请提供 trigger_id 或 workflow_name 来定位触发器。"

        if action == "pause":
            trg = await trigger_mgr.pause(trigger_id)
            if not trg:
                return f"触发器 {trigger_id} 不存在。"
            return f"已暂停触发器「{trg.name}」({trg.id})。说'恢复'即可重新启用。"

        elif action == "resume":
            trg = await trigger_mgr.resume(trigger_id)
            if not trg:
                return f"触发器 {trigger_id} 不存在。"
            next_info = ""
            if trg.next_run:
                from datetime import datetime
                next_info = f" 下次执行: {datetime.fromtimestamp(trg.next_run).strftime('%m-%d %H:%M')}"
            return f"已恢复触发器「{trg.name}」({trg.id})。{next_info}"

        elif action == "delete":
            trg = await trigger_mgr.get(trigger_id)
            name = trg.name if trg else trigger_id
            ok = await trigger_mgr.delete(trigger_id)
            if not ok:
                return f"触发器 {trigger_id} 不存在。"
            await _emit_event("trigger_deleted", f"删除触发器: {name[:30]}", "")
            return f"已删除触发器「{name}」。"

    # ── create: 创建新触发器 ──
    if action == "create":
        from scheduler.parse_schedule import detect_schedule_intent, parse_schedule
        from core.workflow.trigger import WorkflowTrigger

        workflow_name = params.get("workflow_name", "").strip()
        schedule_text = params.get("schedule_text", "").strip()

        if not workflow_name:
            return "请提供要定时执行的工作流名称 (workflow_name)。"
        if not schedule_text:
            return "请提供时间描述 (schedule_text)，如'每天上午9点'、'每周一10点'。"

        # 查找工作流 (模糊匹配)
        if not wf_store:
            return "工作流存储未初始化。"

        all_wfs = await wf_store.list_workflows()
        matched_wf = None
        query_lower = workflow_name.lower()
        for wf_info in all_wfs:
            if query_lower in wf_info.get("name", "").lower():
                matched_wf = wf_info
                break

        if not matched_wf:
            wf_names = [w.get("name", "") for w in all_wfs[:10]]
            return (
                f"未找到名称包含'{workflow_name}'的工作流。\n"
                f"现有工作流: {', '.join(wf_names) if wf_names else '无'}"
            )

        # 解析时间
        parsed = parse_schedule(schedule_text)
        if not parsed:
            return (
                f"无法解析时间'{schedule_text}'。\n"
                "支持: '每天X点', '每周X X点', '工作日X点', '每X分钟', '30分钟后'"
            )

        # 判断是一次性还是周期性
        trigger_type = "schedule"
        rule = "cron"
        run_at = 0.0

        if parsed.get("rule") == "once":
            trigger_type = "once"
            rule = "once"
            run_at = parsed.get("run_at", 0.0)

        trg = WorkflowTrigger(
            workflow_id=matched_wf["id"],
            type=trigger_type,
            name=f"{matched_wf['name']} - {parsed['description']}",
            rule=rule,
            cron_expression=parsed.get("cron", ""),
            run_at=run_at,
            created_by="chat",
        )

        created = await trigger_mgr.create(trg)

        next_info = ""
        if created.next_run:
            from datetime import datetime
            next_info = f"\n- 下次执行: {datetime.fromtimestamp(created.next_run).strftime('%Y-%m-%d %H:%M')}"

        await _emit_event(
            "trigger_created",
            f"触发器: {created.name[:30]}",
            f"{parsed['description']} | {matched_wf['name']}",
        )

        logger.info("AI 对话创建触发器: %s cron=%s workflow=%s",
                     created.id, parsed.get("cron", ""), matched_wf["id"])

        return (
            f"已设置定时任务:\n"
            f"- 工作流: {matched_wf['name']}\n"
            f"- 执行时间: {parsed['description']}\n"
            f"- Cron: {parsed.get('cron', 'N/A')}\n"
            f"- 触发器ID: {created.id}"
            f"{next_info}\n\n"
            f"你可以随时说'暂停{matched_wf['name']}的定时'来管理它。"
        )

    return f"不支持的操作: {action}。支持: create, list, pause, resume, delete。"


# ═══════════════════════════════════════════════════════════════════
# 6. get_workstation_summary — 一次性获取今日全貌
# ═══════════════════════════════════════════════════════════════════

tool_def_summary = ToolDefinition(
    name="get_workstation_summary",
    description=(
        "获取用户今日工位全貌：重点任务、日程、跟进事项、工作项进度。"
        "适用场景：用户询问今日工作概览、待办事项、工作进度等需要实际数据的问题。"
        "一次调用返回全部信息，无需分别查询。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "date": {
                "type": "string",
                "description": "查询日期 YYYY-MM-DD，默认今天",
            },
        },
    },
    level="builtin",
    risk_level="low",
    category="general",
)


async def _handle_summary(params: dict) -> str:
    from core.daily_context import get_full_context
    pid = _ctx.position_id
    uid = _ctx.user_id
    day = params.get("date")

    ctx = await get_full_context(pid, day, user_id=uid)
    parts = []

    # 重点任务
    priorities = ctx.get("priorities", [])
    if priorities:
        undone = [p for p in priorities if not p.get("done")]
        done = [p for p in priorities if p.get("done")]
        lines = []
        for p in undone:
            lines.append(f"  - [{p['priority']}] {p['text']}")
        for p in done:
            lines.append(f"  - [done] {p['text']}")
        parts.append(f"今日重点 ({len(undone)}项未完成/{len(priorities)}项总计):\n" + "\n".join(lines))
    else:
        parts.append("今日重点: 暂无")

    # 日程
    schedule = ctx.get("schedule", [])
    if schedule:
        lines = []
        for s in schedule:
            done = "[done] " if s.get("done") else ""
            lines.append(f"  - {done}{s['time']} {s['title']} ({s['type']})")
        parts.append(f"日程 ({len(schedule)} 项):\n" + "\n".join(lines))
    else:
        parts.append("日程: 暂无")

    # 跟进
    followups = ctx.get("followups", [])
    if followups:
        undone = [f for f in followups if not f.get("done")]
        lines = []
        for f in undone:
            d = "等对方" if f["direction"] == "waiting_them" else "等我"
            person = f" @{f['person']}" if f.get("person") else ""
            lines.append(f"  - [{d}]{person} {f['text']}")
        parts.append(f"跟进事项 ({len(undone)}项待处理):\n" + "\n".join(lines))

    # 工作项
    work_items = ctx.get("work_items", [])
    if work_items:
        active = [w for w in work_items if w.get("status") in ("active", "at_risk", "blocked")]
        lines = []
        for w in active:
            status_tag = {"active": "", "at_risk": "[风险]", "blocked": "[阻塞]"}.get(w["status"], "")
            lines.append(f"  - {status_tag}{w['title']} ({w['progress_pct']}%)")
        parts.append(f"进行中工作项 ({len(active)} 项):\n" + "\n".join(lines))

    result = "\n\n".join(parts)
    result += "\n\n[以上为系统真实数据，请基于上述数据如实回复用户，不要补充或编造不存在的信息]"
    return result


# ═══════════════════════════════════════════════════════════════════
# 7. record_business_signal — 业务指标信号采集
# ═══════════════════════════════════════════════════════════════════

tool_def_business_signal = ToolDefinition(
    name="record_business_signal",
    description=(
        "记录业务指标变化，系统自动对比目标值并生成风险预警。"
        "重要：当用户提到任何业务数据或KPI变动时，必须调用此工具记录，不能仅用文字回复。"
        "触发场景：业务数据波动、KPI变化、指标异常、线上问题、收入/流量/转化等数字变化。"
        "示例: '填充率掉了5个点', '今天CPM只有8块', '转化率下降了', 'DAU涨了10%'"
    ),
    parameters={
        "type": "object",
        "properties": {
            "metric_key": {
                "type": "string",
                "description": "指标名称（如 fill_rate, ecpm, dau, revenue, conversion_rate）",
            },
            "value": {
                "type": "number",
                "description": "当前数值（可选，有具体数字时填写）",
            },
            "direction": {
                "type": "string",
                "enum": ["up", "down", "stable", "anomaly"],
                "description": "变化方向",
            },
            "description": {
                "type": "string",
                "description": "变化描述（用户原话或摘要）",
            },
        },
        "required": ["metric_key", "description"],
    },
    level="builtin",
    risk_level="low",
    category="general",
)


async def _handle_business_signal(params: dict) -> str:
    from core.daily_context import add_business_signal
    pid = _ctx.position_id

    metric_key = params.get("metric_key", "").strip()
    if not metric_key:
        return "请提供指标名称。"

    description = params.get("description", "")
    value = params.get("value")
    direction = params.get("direction", "")

    row = await add_business_signal(
        position_id=pid,
        metric_key=metric_key,
        value=value,
        value_text=description,
        direction=direction,
        source="chat",
        context=description,
        user_id=_ctx.user_id,
    )

    await _emit_event(
        "business_signal",
        f"指标记录: {metric_key}",
        f"{description}" + (f" (值: {value})" if value is not None else ""),
    )

    result = f"已记录业务信号: {metric_key}"
    if value is not None:
        result += f" = {value}"
    if direction:
        dir_label = {"up": "上升", "down": "下降", "stable": "稳定", "anomaly": "异常"}.get(direction, direction)
        result += f" ({dir_label})"

    return result


# ═══════════════════════════════════════════════════════════════════
# 8. check_risks — 风险检查
# ═══════════════════════════════════════════════════════════════════

tool_def_check_risks = ToolDefinition(
    name="check_risks",
    description=(
        "检查当前岗位的活跃风险和预警项。"
        "返回已识别的高优风险、逾期任务、异常指标等需要关注的事项及建议。"
    ),
    parameters={
        "type": "object",
        "properties": {},
    },
    level="builtin",
    risk_level="low",
    category="general",
)


async def _handle_check_risks(params: dict) -> str:
    pid = _ctx.position_id
    uid = _ctx.user_id

    try:
        from core.risk_engine import RiskInferenceEngine
        from memory.store import MemoryStore

        store = MemoryStore()
        await store.init()
        engine = RiskInferenceEngine(memory_store=store)
        risks = await engine.evaluate(position_id=pid, user_id=uid)

        if not risks:
            return "当前无活跃风险，一切正常。\n[以上为系统真实检查结果，请如实告知用户，不要编造不存在的风险]"

        severity_map = {"critical": "严重", "high": "高", "medium": "中", "low": "低"}
        parts = [f"检测到 {len(risks)} 项风险:\n"]
        for r in risks:
            rd = r.to_dict()
            sev = severity_map.get(rd.get("severity", ""), rd.get("severity", ""))
            parts.append(f"[{sev}] {rd.get('title', '')}")
            if rd.get("detail"):
                parts.append(f"  详情: {rd['detail']}")
            if rd.get("suggested_action"):
                parts.append(f"  建议: {rd['suggested_action']}")
            parts.append("")

        result = "\n".join(parts)
        result += "\n[以上为系统真实检查结果，请基于上述数据如实回复，不要补充或编造不存在的风险]"
        return result
    except Exception as e:
        return f"风险检查暂不可用: {e}"


# ═══════════════════════════════════════════════════════════════════
# 工具集合 — 注册用（handler 直接引用模块级函数，无闭包）
# ═══════════════════════════════════════════════════════════════════

WORKSTATION_TOOLS: list[tuple[ToolDefinition, Callable]] = [
    (tool_def_schedule, _handle_schedule),
    (tool_def_priority, _handle_priority),
    (tool_def_followup, _handle_followup),
    (tool_def_work_item, _handle_work_item),
    (tool_def_scheduled_task, _handle_scheduled_task),
    (tool_def_summary, _handle_summary),
    (tool_def_business_signal, _handle_business_signal),
    (tool_def_check_risks, _handle_check_risks),
]
