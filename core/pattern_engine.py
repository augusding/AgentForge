"""
AgentForge V19 -- 模式凝结引擎 & 聚焦生成器

PatternEngine: 从用户行为信号中凝结模式
  - 同类信号 >=3 次 -> 凝结为 pattern
  - 置信度随使用增长，30天未命中自动衰减
  - 模式跨岗位携带（通用 vs 岗位特定）

FocusGenerator: AI 驱动的今日聚焦生成
  - 综合待办、日程、工作流状态、历史模式
  - 智能排序（紧急度 x 重要度 x 阻塞度）
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)


class PatternEngine:
    """
    从用户信号中凝结行为模式。

    设计为可定期运行（如每小时/每日），分析最近的信号并更新模式表。
    """

    def __init__(self, memory_store):
        self._store = memory_store

    async def condense_patterns(self, user_id: str, position_id: str = "") -> dict:
        """
        分析最近的用户信号，凝结为模式。

        Returns dict with counts: {"new": N, "updated": N, "decayed": N}
        """
        stats = {"new": 0, "updated": 0, "decayed": 0}

        # 1. Fetch recent signals (last 7 days)
        signals = await self._fetch_recent_signals(user_id, days=7)
        if not signals:
            return stats

        # 2. Group signals by type and extract patterns
        signal_groups = self._group_signals(signals)

        # 3. Condense each group into patterns
        for pattern_type, candidates in signal_groups.items():
            for key, value_data in candidates.items():
                if value_data["count"] >= 3:
                    await self._store.upsert_user_pattern(
                        user_id=user_id,
                        pattern_type=pattern_type,
                        pattern_key=key,
                        pattern_value=value_data["value"],
                        position_id=value_data.get("position_id", ""),
                    )
                    stats["new" if value_data["count"] == 3 else "updated"] += 1

        # 4. Decay stale patterns (not hit in 30 days)
        decayed = await self._decay_stale_patterns(user_id)
        stats["decayed"] = decayed

        logger.info(
            "模式凝结完成: user=%s new=%d updated=%d decayed=%d",
            user_id, stats["new"], stats["updated"], stats["decayed"],
        )
        return stats

    async def _fetch_recent_signals(self, user_id: str, days: int = 7) -> list[dict]:
        """Fetch user signals from the last N days."""
        import aiosqlite
        async with aiosqlite.connect(self._store.db_path) as db:
            db.row_factory = aiosqlite.Row
            cutoff = (datetime.utcnow() - timedelta(days=days)).isoformat()
            cursor = await db.execute(
                "SELECT id, signal_type, context_type, context_id, position_id, detail, created_at "
                "FROM user_signals WHERE user_id = ? AND created_at >= ? "
                "ORDER BY created_at DESC",
                (user_id, cutoff),
            )
            rows = await cursor.fetchall()
            return [
                {
                    "id": r["id"],
                    "signal_type": r["signal_type"],
                    "context_type": r["context_type"],
                    "context_id": r["context_id"],
                    "position_id": r["position_id"],
                    "detail": json.loads(r["detail"] or "{}"),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def _group_signals(self, signals: list[dict]) -> dict[str, dict[str, dict]]:
        """
        Group signals into pattern candidates.

        Returns: {pattern_type: {pattern_key: {count, value, position_id}}}
        """
        groups: dict[str, dict[str, dict]] = {}

        for sig in signals:
            detail = sig.get("detail", {})
            sig_type = sig["signal_type"]
            pos_id = sig.get("position_id", "")

            if sig_type == "positive" and sig.get("context_type") == "chat":
                # User adopted AI response -> track style preference
                pass  # Style patterns need content analysis

            elif sig_type == "edit":
                # User edited AI output -> track what they changed
                diff = detail.get("diff", "")
                if diff:
                    groups.setdefault("style", {})
                    key = f"edit_pattern:{sig.get('context_type', '')}"
                    if key not in groups["style"]:
                        groups["style"][key] = {"count": 0, "value": {"edits": []}, "position_id": pos_id}
                    groups["style"][key]["count"] += 1
                    groups["style"][key]["value"]["edits"].append(diff[:200])

            elif sig_type == "override":
                # Workflow parameter override
                param_key = detail.get("param_key", "")
                new_value = detail.get("new_value", "")
                if param_key:
                    groups.setdefault("default", {})
                    key = f"param:{param_key}"
                    if key not in groups["default"]:
                        groups["default"][key] = {"count": 0, "value": {"default_value": new_value}, "position_id": pos_id}
                    groups["default"][key]["count"] += 1
                    groups["default"][key]["value"]["default_value"] = new_value  # Latest wins

            elif sig_type == "priority":
                # Focus item interaction
                item_type = detail.get("item_type", "")
                if item_type:
                    groups.setdefault("priority", {})
                    key = f"focus:{item_type}"
                    if key not in groups["priority"]:
                        groups["priority"][key] = {"count": 0, "value": {"preferred_type": item_type}, "position_id": ""}
                    groups["priority"][key]["count"] += 1

            elif sig_type == "insight":
                action = detail.get("action", "")
                insight_type = detail.get("insight_type", "")
                if action == "adopt" and insight_type:
                    groups.setdefault("format", {})
                    key = f"insight_pref:{insight_type}"
                    if key not in groups["format"]:
                        groups["format"][key] = {"count": 0, "value": {"preferred": True}, "position_id": ""}
                    groups["format"][key]["count"] += 1

        return groups

    async def _decay_stale_patterns(self, user_id: str) -> int:
        """Decay patterns not hit in 30+ days. Returns count of decayed patterns."""
        import aiosqlite
        cutoff = (datetime.utcnow() - timedelta(days=30)).isoformat()
        decayed = 0
        async with aiosqlite.connect(self._store.db_path) as db:
            # Decay confidence by 0.9x for stale patterns
            cursor = await db.execute(
                "UPDATE user_patterns SET confidence = confidence * 0.9 "
                "WHERE user_id = ? AND last_hit_at < ? AND confidence > 0.3",
                (user_id, cutoff),
            )
            decayed = cursor.rowcount
            # Delete patterns with confidence < 0.2
            await db.execute(
                "DELETE FROM user_patterns WHERE user_id = ? AND confidence < 0.2",
                (user_id,),
            )
            await db.commit()
        return decayed

    async def get_patterns_for_context(self, user_id: str, position_id: str = "") -> str:
        """
        Get formatted user patterns for injection into AI context.

        Returns a formatted string ready for system prompt injection.
        """
        patterns = await self._store.get_user_patterns(user_id, position_id)
        if not patterns:
            return ""

        lines = ["[用户行为偏好]"]
        lines.append("以下是该用户的历史行为偏好，请在回答时参考：")

        style_patterns = [p for p in patterns if p["pattern_type"] == "style"]
        default_patterns = [p for p in patterns if p["pattern_type"] == "default"]
        format_patterns = [p for p in patterns if p["pattern_type"] == "format"]
        priority_patterns = [p for p in patterns if p["pattern_type"] == "priority"]

        if style_patterns:
            lines.append("\n风格偏好：")
            for p in style_patterns[:5]:
                lines.append(f"  - {p['pattern_key']}（置信度{p['confidence']:.0%}）")

        if default_patterns:
            lines.append("\n常用默认值：")
            for p in default_patterns[:5]:
                val = p["pattern_value"]
                default_val = val.get("default_value", "")
                lines.append(f"  - {p['pattern_key'].replace('param:', '')} = {default_val}（{p['hit_count']}次使用）")

        if format_patterns:
            lines.append("\n格式偏好：")
            for p in format_patterns[:3]:
                lines.append(f"  - {p['pattern_key']}（置信度{p['confidence']:.0%}）")

        if priority_patterns:
            lines.append("\n优先级偏好：")
            for p in priority_patterns[:3]:
                val = p["pattern_value"]
                lines.append(f"  - 偏好处理{val.get('preferred_type', '')}类任务")

        return "\n".join(lines)


class FocusGenerator:
    """
    AI 驱动的今日聚焦生成器。

    综合多个数据源生成智能排序的行动清单：
    - 待办优先级（从 daily context）
    - 工作流状态（从 workstation events）
    - 日程安排（从 daily context）
    - 用户历史模式（从 user patterns）
    """

    def __init__(self, memory_store, llm_client=None):
        self._store = memory_store
        self._llm = llm_client

    async def generate_focus(
        self,
        user_id: str,
        position_id: str = "",
        priorities: list[dict] | None = None,
        schedule: list[dict] | None = None,
        work_items: list[dict] | None = None,
    ) -> list[dict]:
        """
        Generate today's focus items, intelligently sorted.

        Returns list of focus items with actions.
        """
        focus_items: list[dict] = []
        now = datetime.now()

        # 1. Pending workstation events (highest priority)
        events = await self._store.get_workstation_events(user_id, limit=20, status="active")
        for evt in events:
            if evt["event_type"] in ("approval_needed", "workflow_waiting"):
                focus_items.append({
                    "id": evt["id"],
                    "type": "action_needed",
                    "title": evt["title"],
                    "summary": evt["summary"],
                    "urgency": "high",
                    "context_id": evt["context_id"],
                    "context_data": evt["context_data"],
                    "actions": ["handle", "view_detail", "ai_assist"],
                    "_score": 100,  # Highest priority
                })

        # 2. Incomplete priorities
        for p in (priorities or []):
            if p.get("done"):
                continue
            urgency = p.get("priority", "mid")
            score = {"high": 80, "mid": 50, "low": 30}.get(urgency, 50)
            focus_items.append({
                "id": p.get("id", ""),
                "type": "priority",
                "title": p.get("text", ""),
                "summary": "",
                "urgency": urgency,
                "actions": ["start", "ai_assist"],
                "_score": score,
            })

        # 3. At-risk or blocked work items
        for w in (work_items or []):
            if w.get("status") in ("at_risk", "blocked"):
                focus_items.append({
                    "id": w.get("id", ""),
                    "type": "action_needed",
                    "title": f"[{w['status']}] {w.get('title', '')}",
                    "summary": f"进度 {w.get('progress_pct', 0)}%",
                    "urgency": "high" if w["status"] == "blocked" else "mid",
                    "actions": ["handle", "ai_assist"],
                    "_score": 90 if w["status"] == "blocked" else 70,
                })

        # 4. Upcoming schedule (within 2 hours)
        for s in (schedule or []):
            if s.get("done"):
                continue
            try:
                t = datetime.strptime(s.get("time", ""), "%H:%M").replace(
                    year=now.year, month=now.month, day=now.day
                )
                diff_min = (t - now).total_seconds() / 60
                if 0 < diff_min <= 120:
                    urgency = "high" if diff_min <= 15 else ("mid" if diff_min <= 30 else "low")
                    focus_items.append({
                        "id": s.get("id", ""),
                        "type": "schedule",
                        "title": s.get("title", ""),
                        "summary": f"{s.get('time', '')} - {s.get('duration_min', 30)}分钟 - {int(diff_min)}分钟后",
                        "urgency": urgency,
                        "actions": ["ai_prepare"],
                        "_score": 60 + (120 - diff_min) / 2,  # Closer = higher score
                    })
            except (ValueError, TypeError):
                pass

        # 5. Recently completed workflows (for awareness)
        completed_events = [e for e in events if e["event_type"] == "workflow_completed"]
        for evt in completed_events[:2]:
            focus_items.append({
                "id": evt["id"],
                "type": "action_needed",
                "title": f"已完成：{evt['title']}",
                "summary": evt["summary"],
                "urgency": "low",
                "context_id": evt["context_id"],
                "context_data": evt["context_data"],
                "actions": ["view_detail"],
                "_score": 20,
            })

        # 6. Apply user pattern preferences for re-ranking
        patterns = await self._store.get_user_patterns(user_id, position_id)
        priority_prefs = {
            p["pattern_value"].get("preferred_type", ""): p["confidence"]
            for p in patterns if p["pattern_type"] == "priority"
        }
        if priority_prefs:
            for item in focus_items:
                pref_boost = priority_prefs.get(item["type"], 0)
                item["_score"] = item.get("_score", 50) * (1 + pref_boost * 0.3)

        # Sort by score descending, limit to 8
        focus_items.sort(key=lambda x: x.get("_score", 0), reverse=True)

        # Remove internal scoring field
        for item in focus_items:
            item.pop("_score", None)

        return focus_items[:8]
