"""
AgentForge V19 — AI 洞察引擎

基于用户个人数据的趋势分析和主动发现：
- 效率报告：自动化处理统计
- 模式发现：时间/频率模式
- 优化建议：参数优化、默认值推荐
- 知识提醒：常用知识追踪
- 趋势预警：指标异常检测

核心原则：所有洞察基于 user_id 隔离，不跨用户。
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

import aiosqlite

logger = logging.getLogger(__name__)


class InsightEngine:
    """
    基于用户数据的洞察生成引擎。

    可定期运行（每日）或按需调用。
    """

    def __init__(self, memory_store):
        self._store = memory_store

    async def generate_insights(
        self,
        user_id: str,
        position_id: str = "",
    ) -> list[dict]:
        """
        Generate personalized insights for a user.

        Returns list of InsightItem dicts: {type, title, detail, action?, action_data?}
        """
        insights: list[dict] = []

        # 1. Efficiency report — automation stats
        efficiency = await self._analyze_efficiency(user_id)
        if efficiency:
            insights.append(efficiency)

        # 2. Pattern-based optimization suggestions
        optimizations = await self._analyze_patterns(user_id, position_id)
        insights.extend(optimizations)

        # 3. Knowledge usage insights
        knowledge = await self._analyze_knowledge(user_id)
        if knowledge:
            insights.append(knowledge)

        # 4. Time pattern discovery
        time_pattern = await self._analyze_time_patterns(user_id)
        if time_pattern:
            insights.append(time_pattern)

        # 5. Signal trend analysis
        trend = await self._analyze_signal_trends(user_id)
        if trend:
            insights.append(trend)

        # 6. Risk summary — 从风险引擎获取摘要
        risk_insight = await self._analyze_risks(user_id, position_id)
        if risk_insight:
            insights.insert(0, risk_insight)  # 风险放最前

        # 7. Cold-start: if no data-driven insights, generate contextual ones
        if not insights:
            cold = await self._cold_start_insights(user_id, position_id)
            insights.extend(cold)

        return insights[:5]  # Max 5 insights per day

    async def _analyze_efficiency(self, user_id: str) -> dict | None:
        """Analyze automation efficiency."""
        events = await self._store.get_workstation_events(user_id, limit=200)
        if not events:
            return None

        # Count by type in last 7 days
        cutoff = (datetime.utcnow() - timedelta(days=7)).isoformat()
        recent = [e for e in events if e.get("created_at", "") >= cutoff]

        completed = [e for e in recent if e["event_type"] == "workflow_completed"]
        approvals = [e for e in recent if e["event_type"] in ("approval_needed", "approval_done")]

        if not completed and not approvals:
            return None

        total_auto = len(completed)
        total_manual = len(approvals)

        if total_auto >= 3:
            # Estimate time saved (rough: 5 min per auto task)
            time_saved_min = total_auto * 5
            hours = time_saved_min / 60

            return {
                "type": "efficiency",
                "title": f"本周 AI 自动处理 {total_auto} 项任务",
                "detail": f"节省约 {hours:.1f} 小时 · 其中 {total_manual} 项需人工介入",
                "action": "view_history",
            }

        return None

    async def _analyze_patterns(self, user_id: str, position_id: str) -> list[dict]:
        """Generate optimization suggestions from high-confidence patterns."""
        patterns = await self._store.get_user_patterns(user_id, position_id)
        suggestions = []

        for p in patterns:
            if p["confidence"] >= 0.8 and p["pattern_type"] == "default":
                param_name = p["pattern_key"].replace("param:", "")
                default_val = p["pattern_value"].get("default_value", "")
                suggestions.append({
                    "type": "optimization",
                    "title": f"建议将「{param_name}」默认值改为 {default_val}",
                    "detail": f"你已 {p['hit_count']} 次使用该设置（置信度 {p['confidence']:.0%}）",
                    "action": "apply_default",
                    "action_data": {"pattern_id": p["id"], "param_key": param_name, "value": default_val},
                })

        # Style suggestions
        style_patterns = [p for p in patterns if p["pattern_type"] == "style" and p["confidence"] >= 0.7]
        if style_patterns:
            suggestions.append({
                "type": "pattern",
                "title": f"已识别 {len(style_patterns)} 项回答风格偏好",
                "detail": "AI 回答会根据你的编辑习惯自动调整风格",
            })

        return suggestions[:2]  # Max 2 optimization insights

    async def _analyze_knowledge(self, user_id: str) -> dict | None:
        """Analyze knowledge usage patterns."""
        boosts = await self._store.get_knowledge_boosts(user_id)
        if len(boosts) < 2:
            return None

        high_boost = {k: v for k, v in boosts.items() if v >= 1.5}
        if high_boost:
            return {
                "type": "knowledge",
                "title": f"{len(high_boost)} 份常用文档已自动提权",
                "detail": "知识检索优先返回你频繁引用的文档，提升回答相关性",
            }

        return {
            "type": "knowledge",
            "title": f"知识库追踪 {len(boosts)} 个文档片段",
            "detail": "使用越多的文档检索权重越高",
        }

    async def _analyze_time_patterns(self, user_id: str) -> dict | None:
        """Discover time-based activity patterns."""
        try:
            async with aiosqlite.connect(self._store.db_path) as db:
                # Get signal counts by hour in last 14 days
                cutoff = (datetime.utcnow() - timedelta(days=14)).isoformat()
                cursor = await db.execute(
                    "SELECT created_at FROM user_signals "
                    "WHERE user_id = ? AND created_at >= ?",
                    (user_id, cutoff),
                )
                rows = await cursor.fetchall()

                if len(rows) < 20:
                    return None

                # Count by hour
                hour_counts: Counter = Counter()
                for (ts,) in rows:
                    try:
                        h = datetime.fromisoformat(ts).hour
                        hour_counts[h] += 1
                    except (ValueError, TypeError):
                        pass

                if not hour_counts:
                    return None

                # Find peak hour
                peak_hour, peak_count = hour_counts.most_common(1)[0]
                avg_count = sum(hour_counts.values()) / max(len(hour_counts), 1)

                if peak_count >= avg_count * 1.5:
                    return {
                        "type": "trend",
                        "title": f"你的工作高峰在 {peak_hour}:00-{peak_hour+1}:00",
                        "detail": f"该时段活动量是平均的 {peak_count/avg_count:.1f} 倍，建议安排重要任务",
                    }
        except Exception as e:
            logger.debug("时间模式分析失败: %s", e)

        return None

    async def _analyze_signal_trends(self, user_id: str) -> dict | None:
        """Analyze positive/negative signal trends."""
        try:
            async with aiosqlite.connect(self._store.db_path) as db:
                # Compare this week vs last week
                now = datetime.utcnow()
                this_week = (now - timedelta(days=7)).isoformat()
                last_week = (now - timedelta(days=14)).isoformat()

                cursor = await db.execute(
                    "SELECT signal_type, COUNT(*) as cnt FROM user_signals "
                    "WHERE user_id = ? AND created_at >= ? "
                    "GROUP BY signal_type",
                    (user_id, this_week),
                )
                this_week_counts = {r[0]: r[1] for r in await cursor.fetchall()}

                cursor = await db.execute(
                    "SELECT signal_type, COUNT(*) as cnt FROM user_signals "
                    "WHERE user_id = ? AND created_at >= ? AND created_at < ? "
                    "GROUP BY signal_type",
                    (user_id, last_week, this_week),
                )
                last_week_counts = {r[0]: r[1] for r in await cursor.fetchall()}

                positive_now = this_week_counts.get("positive", 0)
                positive_prev = last_week_counts.get("positive", 0)

                if positive_now > 0 and positive_prev > 0:
                    change = (positive_now - positive_prev) / positive_prev * 100
                    if abs(change) >= 20:
                        direction = "提升" if change > 0 else "下降"
                        return {
                            "type": "trend",
                            "title": f"AI 采纳率本周{direction} {abs(change):.0f}%",
                            "detail": f"本周 {positive_now} 次采纳 vs 上周 {positive_prev} 次",
                        }
        except Exception as e:
            logger.debug("信号趋势分析失败: %s", e)

        return None


    async def _analyze_risks(self, user_id: str, position_id: str) -> dict | None:
        """从风险推理引擎获取风险摘要，作为洞察条目展示。"""
        if not position_id:
            return None
        try:
            from core.risk_engine import RiskInferenceEngine
            engine = RiskInferenceEngine(memory_store=self._store)
            risks = await engine.evaluate(position_id, user_id)
            if not risks:
                return None

            critical = [r for r in risks if r.severity == "critical"]
            high = [r for r in risks if r.severity == "high"]

            if critical:
                title = f"{len(critical)} 项严重风险需立即处理"
                detail = "; ".join(r.title for r in critical[:3])
            elif high:
                title = f"{len(high)} 项高风险待关注"
                detail = "; ".join(r.title for r in high[:3])
            else:
                title = f"{len(risks)} 项风险提醒"
                detail = "; ".join(r.title for r in risks[:3])

            return {
                "type": "risk",
                "title": title,
                "detail": detail,
                "action": "view_risks",
                "action_data": {"count": len(risks), "critical": len(critical), "high": len(high)},
            }
        except Exception as e:
            logger.debug("风险分析跳过: %s", e)
            return None

    async def _cold_start_insights(self, user_id: str, position_id: str) -> list[dict]:
        """
        冷启动洞察 — 在用户尚无积累数据时提供有价值的初始洞察。

        基于当前时间、岗位信息、系统状态生成，无需历史数据。
        """
        insights: list[dict] = []
        now = datetime.now()
        hour = now.hour
        weekday = now.weekday()  # 0=Monday

        # 1. 时段感知洞察
        if hour < 10:
            insights.append({
                "type": "trend",
                "title": "早间高效时段 — 建议优先处理复杂任务",
                "detail": "研究表明早间 9-11 点认知能力最强，适合战略思考和创造性工作",
            })
        elif hour >= 16:
            insights.append({
                "type": "trend",
                "title": "下午收尾 — 适合整理和规划",
                "detail": "建议回顾今日完成项，整理明日优先级，避免新开大任务",
            })

        # 2. 周期感知洞察
        if weekday == 0:  # Monday
            insights.append({
                "type": "pattern",
                "title": "新一周开始 — AI 可以帮你做周计划",
                "detail": "点击右侧 AI 助手的「生成今日计划」，自动分析待办并排序",
                "action": "ai_plan",
            })
        elif weekday == 4:  # Friday
            insights.append({
                "type": "pattern",
                "title": "周五 — AI 可以帮你起草周报",
                "detail": "使用 AI 主动服务中的「周报草稿」功能，自动汇总本周工作",
                "action": "ai_weekly",
            })

        # 3. 学习系统说明洞察（始终展示给新用户）
        try:
            async with aiosqlite.connect(self._store.db_path) as db:
                cursor = await db.execute(
                    "SELECT COUNT(*) FROM user_signals WHERE user_id = ?",
                    (user_id,),
                )
                signal_count = (await cursor.fetchone())[0]
        except Exception:
            signal_count = 0

        if signal_count < 10:
            insights.append({
                "type": "pattern",
                "title": "AI 正在学习你的工作模式",
                "detail": f"已收集 {signal_count} 个行为信号 · 积累更多使用数据后将自动发现效率模式和优化建议",
            })
        elif signal_count < 50:
            insights.append({
                "type": "pattern",
                "title": f"已积累 {signal_count} 个行为信号，模式识别中",
                "detail": "继续使用工作流和 AI 对话，系统将逐步识别你的偏好并优化体验",
            })

        # 4. 岗位能力提示
        if position_id:
            insights.append({
                "type": "knowledge",
                "title": "知识库已与岗位关联",
                "detail": "AI 检索会优先匹配岗位相关知识，使用越多检索越精准",
            })

        return insights[:3]


class WorkflowEventEmitter:
    """
    工作流事件发射器 — 将工作流执行状态推送到工位活水流。

    绑定到 WorkflowEngine，在节点状态变化时自动触发。
    """

    def __init__(self, memory_store, gateway=None):
        self._store = memory_store
        self._gateway = gateway  # MessageGateway for WebSocket push

    async def on_node_status_change(
        self,
        user_id: str,
        execution_id: str,
        workflow_name: str,
        node_id: str,
        node_name: str,
        node_type: str,
        status: str,
        output: dict | None = None,
        error: str | None = None,
        duration_seconds: float | None = None,
    ) -> None:
        """Called when a workflow node changes status."""

        # Map node status to event type
        event_type_map = {
            "RUNNING": "workflow_running",
            "COMPLETED": "workflow_completed",
            "FAILED": "workflow_running",  # Will show as error in detail
            "WAITING": "approval_needed",
        }
        event_type = event_type_map.get(status)
        if not event_type:
            return

        # Build event title and summary
        if status == "RUNNING":
            title = f"{workflow_name} · {node_name} 执行中"
            summary = f"节点类型: {node_type}"
        elif status == "COMPLETED":
            dur_str = f"{duration_seconds:.1f}s" if duration_seconds else ""
            title = f"{workflow_name} · {node_name} 已完成"
            summary = f"耗时 {dur_str}" if dur_str else "执行完成"
        elif status == "FAILED":
            title = f"{workflow_name} · {node_name} 执行失败"
            summary = error or "未知错误"
            event_type = "workflow_running"  # Keep as running type with error detail
        elif status == "WAITING":
            title = f"{workflow_name} 等待审批"
            summary = f"节点 {node_name} 需要人工确认"
        else:
            return

        # Save to workstation events
        context_data = {
            "execution_id": execution_id,
            "node_id": node_id,
            "node_type": node_type,
            "workflow_name": workflow_name,
            "status": status,
        }
        if error:
            context_data["error"] = error
        if output:
            # Only store preview (first 200 chars)
            preview = str(output.get("items", [{}])[0] if output.get("items") else output)
            context_data["output_preview"] = preview[:200]

        event_id = await self._store.add_workstation_event(
            user_id=user_id,
            event_type=event_type,
            title=title,
            summary=summary,
            context_id=execution_id,
            context_data=context_data,
        )

        # Push via WebSocket if available
        if self._gateway:
            try:
                await self._gateway.push_workstation_event(user_id, {
                    "event_id": event_id,
                    "event_type": event_type,
                    "title": title,
                    "summary": summary,
                    "context_data": context_data,
                })
            except Exception as e:
                logger.debug("WebSocket 推送失败: %s", e)

    async def on_workflow_completed(
        self,
        user_id: str,
        execution_id: str,
        workflow_name: str,
        status: str,
        total_nodes: int,
        duration_seconds: float,
    ) -> None:
        """Called when an entire workflow execution completes."""

        event_type = "workflow_completed" if status == "completed" else "workflow_running"
        title = f"{workflow_name} 执行{'完成' if status == 'completed' else '失败'}"
        summary = f"{total_nodes} 个节点 · 耗时 {duration_seconds:.1f}s"

        event_id = await self._store.add_workstation_event(
            user_id=user_id,
            event_type=event_type,
            title=title,
            summary=summary,
            context_id=execution_id,
            context_data={
                "execution_id": execution_id,
                "workflow_name": workflow_name,
                "status": status,
                "total_nodes": total_nodes,
                "duration_seconds": duration_seconds,
            },
        )

        if self._gateway:
            try:
                await self._gateway.push_workstation_event(user_id, {
                    "event_id": event_id,
                    "event_type": event_type,
                    "title": title,
                    "summary": summary,
                })
            except Exception:
                pass
