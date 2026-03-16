"""
AgentForge V3 — Blackboard 协作面板

跨 Agent 协作的共享状态面板。每个 Mission 创建一个实例。

功能:
- 成果读写 (deliverables)
- 阻塞管理 (blockers)
- Agent 间消息传递 (messages)
- 事件订阅与通知 (observers)
- 按 Agent 生成摘要 (get_summary)
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Callable

from core.models import BlackboardState

logger = logging.getLogger(__name__)


class Blackboard:
    """
    Blackboard 协作面板。

    用法:
        bb = Blackboard(mission_id="m001", goal="处理客户投诉")
        bb.write("complaint_detail", "客户反馈物流延迟3天", author="cs")
        detail = bb.read("complaint_detail")
        bb.raise_blocker("缺少物流追踪号", author="logistics")
        bb.post_message("cs", "已联系客户确认", to_agent="logistics")
        summary = bb.get_summary(for_agent="ceo", max_tokens=200)
    """

    def __init__(self, mission_id: str, goal: str):
        self.state = BlackboardState(
            mission_id=mission_id,
            goal=goal,
            status="planning",
        )
        # 观察者回调: {agent_id: [{pattern, trigger_condition, callback}]}
        self._callbacks: dict[str, list[dict]] = {}
        # blocker id 计数器
        self._blocker_counter = 0

    # ── 属性代理（兼容 Planner 直接访问 state 字段）────────

    @property
    def mission_id(self) -> str:
        return self.state.mission_id

    @property
    def goal(self) -> str:
        return self.state.goal

    @property
    def status(self) -> str:
        return self.state.status

    @status.setter
    def status(self, value: str) -> None:
        old = self.state.status
        self.state.status = value
        if old != value:
            self._notify_observers("status_change", {
                "old": old,
                "new": value,
            })

    @property
    def deliverables(self) -> dict:
        return self.state.deliverables

    @property
    def blockers(self) -> list[dict]:
        return self.state.blockers

    @property
    def messages(self) -> list[dict]:
        return self.state.messages

    @property
    def observers(self) -> dict:
        return self.state.observers

    # ── 成果读写 ────────────────────────────────────────────

    def write(self, key: str, value: Any, author: str) -> None:
        """
        写入成果到 Blackboard。

        Args:
            key: 成果标识
            value: 成果内容
            author: 写入者 agent_id
        """
        self.state.deliverables[key] = {
            "value": value,
            "author": author,
            "time": datetime.now().isoformat(),
        }
        logger.debug("Blackboard write: key=%s author=%s", key, author)

        self._notify_observers("deliverable", {
            "key": key,
            "value": value,
            "author": author,
        })

    def read(self, key: str) -> Any | None:
        """
        读取成果。

        Returns:
            成果内容（value 字段），不存在返回 None
        """
        entry = self.state.deliverables.get(key)
        if entry is None:
            return None
        return entry.get("value")

    def read_full(self, key: str) -> dict | None:
        """读取成果的完整记录（含 author, time）。"""
        return self.state.deliverables.get(key)

    def list_keys(self) -> list[str]:
        """列出所有成果 key。"""
        return list(self.state.deliverables.keys())

    # ── 阻塞管理 ────────────────────────────────────────────

    def raise_blocker(self, description: str, author: str) -> str:
        """
        标记阻塞。

        Args:
            description: 阻塞描述
            author: 提出者 agent_id

        Returns:
            blocker_id
        """
        self._blocker_counter += 1
        blocker_id = f"blk-{self._blocker_counter:03d}"

        blocker = {
            "id": blocker_id,
            "desc": description,
            "author": author,
            "time": datetime.now().isoformat(),
            "resolved": False,
            "resolver": None,
            "resolved_time": None,
        }
        self.state.blockers.append(blocker)

        logger.info("Blocker raised: id=%s author=%s desc='%s'", blocker_id, author, description[:50])

        self._notify_observers("blocker_raised", {
            "blocker_id": blocker_id,
            "desc": description,
            "author": author,
        })

        return blocker_id

    def resolve_blocker(self, blocker_id: str, resolver: str) -> bool:
        """
        解除阻塞。

        Args:
            blocker_id: 阻塞 ID
            resolver: 解决者 agent_id

        Returns:
            是否找到并解决
        """
        for blocker in self.state.blockers:
            if blocker.get("id") == blocker_id and not blocker.get("resolved"):
                blocker["resolved"] = True
                blocker["resolver"] = resolver
                blocker["resolved_time"] = datetime.now().isoformat()

                logger.info("Blocker resolved: id=%s resolver=%s", blocker_id, resolver)

                self._notify_observers("blocker_resolved", {
                    "blocker_id": blocker_id,
                    "resolver": resolver,
                })
                return True

        return False

    def get_blockers(self, include_resolved: bool = False) -> list[dict]:
        """
        获取阻塞项。

        Args:
            include_resolved: 是否包含已解决的

        Returns:
            阻塞列表
        """
        if include_resolved:
            return list(self.state.blockers)
        return [b for b in self.state.blockers if not b.get("resolved")]

    # ── 消息传递 ────────────────────────────────────────────

    def post_message(
        self,
        from_agent: str,
        content: str,
        to_agent: str | None = None,
    ) -> dict:
        """
        发送消息。

        Args:
            from_agent: 发送者 agent_id
            content: 消息内容
            to_agent: 接收者 agent_id（None 表示广播）

        Returns:
            消息记录
        """
        msg = {
            "id": uuid.uuid4().hex[:8],
            "from": from_agent,
            "to": to_agent,  # None = 广播
            "content": content,
            "time": datetime.now().isoformat(),
        }
        self.state.messages.append(msg)

        logger.debug(
            "Blackboard message: from=%s to=%s content='%s'",
            from_agent, to_agent or "ALL", content[:40],
        )

        self._notify_observers("message", {
            "from": from_agent,
            "to": to_agent,
            "content": content,
        })

        return msg

    def get_messages(
        self,
        for_agent: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        """
        获取消息。

        Args:
            for_agent: 过滤特定 Agent 可见的消息（发给他的 + 广播的 + 他发出的）
            limit: 最大返回数量

        Returns:
            消息列表（按时间倒序）
        """
        msgs = self.state.messages
        if for_agent:
            msgs = [
                m for m in msgs
                if m.get("to") is None  # 广播
                or m.get("to") == for_agent  # 发给他的
                or m.get("from") == for_agent  # 他发出的
            ]
        return list(reversed(msgs[-limit:]))

    # ── 事件订阅 ────────────────────────────────────────────

    def subscribe(
        self,
        agent_id: str,
        pattern: str,
        trigger_condition: str = "any",
        callback: Callable[[str, dict], None] | None = None,
    ) -> None:
        """
        订阅 Blackboard 事件。

        Args:
            agent_id: 订阅者 agent_id
            pattern: 事件模式（如 "deliverable", "blocker_*", "message", "*"）
            trigger_condition: 触发条件描述
            callback: 可选的回调函数 (event_type, data) -> None
        """
        # 注册到 state（供 context 使用）
        self.state.observers[agent_id] = {
            "pattern": pattern,
            "trigger": trigger_condition,
        }

        # 注册回调
        if callback:
            if agent_id not in self._callbacks:
                self._callbacks[agent_id] = []
            self._callbacks[agent_id].append({
                "pattern": pattern,
                "trigger_condition": trigger_condition,
                "callback": callback,
            })

        logger.debug(
            "Blackboard subscribe: agent=%s pattern=%s",
            agent_id, pattern,
        )

    def unsubscribe(self, agent_id: str) -> None:
        """取消订阅。"""
        self.state.observers.pop(agent_id, None)
        self._callbacks.pop(agent_id, None)

    # ── 摘要生成 ────────────────────────────────────────────

    def get_summary(
        self,
        for_agent: str | None = None,
        max_tokens: int = 300,
    ) -> str:
        """
        为特定 Agent 生成 Blackboard 摘要。

        只返回与该 Agent 相关的内容:
        - 他参与的 deliverables
        - 他可见的消息
        - 未解决的 blockers

        Args:
            for_agent: 目标 Agent ID（None 返回全部）
            max_tokens: 粗略 Token 预算（按字符估算）

        Returns:
            摘要文本
        """
        parts: list[str] = []
        # 粗略：1 token ≈ 1.5 chars
        max_chars = int(max_tokens * 1.5)
        used_chars = 0

        # 1. 状态
        status_line = f"[任务状态] {self.state.status} | 目标: {self.state.goal[:60]}"
        parts.append(status_line)
        used_chars += len(status_line)

        # 2. 成果
        if self.state.deliverables:
            deliverable_lines = []
            for key, entry in self.state.deliverables.items():
                author = entry.get("author", "?")
                value_str = str(entry.get("value", ""))[:100]

                # 过滤：如果指定 agent，只显示他写的或全部（max 5 条）
                if for_agent and author != for_agent and len(deliverable_lines) >= 3:
                    continue

                line = f"  {key}: {value_str} (@{author})"
                if used_chars + len(line) > max_chars:
                    break
                deliverable_lines.append(line)
                used_chars += len(line)

            if deliverable_lines:
                parts.append("[成果]\n" + "\n".join(deliverable_lines))

        # 3. 未解决的阻塞
        active_blockers = self.get_blockers(include_resolved=False)
        if active_blockers:
            blocker_lines = []
            for b in active_blockers:
                line = f"  [{b.get('id', '?')}] {b.get('desc', '')} (@{b.get('author', '?')})"
                if used_chars + len(line) > max_chars:
                    break
                blocker_lines.append(line)
                used_chars += len(line)
            if blocker_lines:
                parts.append("[阻塞]\n" + "\n".join(blocker_lines))

        # 4. 最近消息
        recent_msgs = self.get_messages(for_agent=for_agent, limit=5)
        if recent_msgs:
            msg_lines = []
            for m in recent_msgs:
                target = f"@{m['to']}" if m.get("to") else "ALL"
                line = f"  {m['from']} -> {target}: {m['content'][:60]}"
                if used_chars + len(line) > max_chars:
                    break
                msg_lines.append(line)
                used_chars += len(line)
            if msg_lines:
                parts.append("[消息]\n" + "\n".join(msg_lines))

        return "\n".join(parts)

    # ── 内部：通知观察者 ────────────────────────────────────

    def _notify_observers(self, event_type: str, data: dict) -> None:
        """
        触发观察者回调。

        匹配规则:
        - "*" 匹配所有事件
        - "blocker_*" 匹配 blocker_raised, blocker_resolved
        - 精确匹配 event_type
        """
        for agent_id, subscriptions in self._callbacks.items():
            for sub in subscriptions:
                pattern = sub.get("pattern", "")
                if self._match_pattern(pattern, event_type):
                    try:
                        sub["callback"](event_type, data)
                    except Exception as e:
                        logger.warning(
                            "Observer callback 异常: agent=%s event=%s error=%s",
                            agent_id, event_type, e,
                        )

    @staticmethod
    def _match_pattern(pattern: str, event_type: str) -> bool:
        """模式匹配。支持 *, prefix_*, 精确匹配。"""
        if pattern == "*":
            return True
        if pattern.endswith("*"):
            prefix = pattern[:-1]
            return event_type.startswith(prefix)
        return pattern == event_type

    # ── 归档 ────────────────────────────────────────────────

    def archive(self) -> BlackboardState:
        """
        归档 Blackboard（Mission 完成后调用）。

        Returns:
            最终的 BlackboardState 快照
        """
        if self.state.status not in ("completed", "aborted"):
            self.state.status = "completed"

        logger.info(
            "Blackboard archived: mission=%s deliverables=%d blockers=%d messages=%d",
            self.state.mission_id,
            len(self.state.deliverables),
            len(self.state.blockers),
            len(self.state.messages),
        )

        return self.state

    # ── 序列化 ──────────────────────────────────────────────

    def to_dict(self) -> dict:
        """导出为字典。"""
        return {
            "mission_id": self.state.mission_id,
            "goal": self.state.goal,
            "status": self.state.status,
            "deliverables": self.state.deliverables,
            "blockers": self.state.blockers,
            "messages": self.state.messages,
            "observers": self.state.observers,
        }
