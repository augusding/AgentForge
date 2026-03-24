"""
AgentForge V7.3 — 风险推理引擎

从已有数据中自动推理风险，不需要用户手动创建风险条目。
风险 = 承诺与现实之间正在扩大的裂缝。

数据源（全部已有）:
  - daily_priorities  → 负荷风险
  - daily_schedule    → 准备风险
  - daily_followups   → 依赖风险
  - work_items        → 交付风险
  - workstation_events → 流程风险
  - business_signals  → 业务指标风险 (Phase 2)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from memory.store import MemoryStore

logger = logging.getLogger(__name__)


# ── 风险模型 ──────────────────────────────────────────────────────

@dataclass
class RiskItem:
    """一条推理出的风险"""
    id: str                     # 唯一标识（source_type:source_id:risk_type）
    risk_type: str              # delivery | dependency | overload | process | metric | trend
    severity: str               # critical | high | medium | low
    title: str                  # 简短标题
    detail: str                 # 详细描述
    source_type: str            # work_item | followup | priority | schedule | event | signal
    source_id: str              # 关联实体 ID
    suggested_action: str = ""  # 建议操作
    action_data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "risk_type": self.risk_type,
            "severity": self.severity,
            "title": self.title,
            "detail": self.detail,
            "source_type": self.source_type,
            "source_id": self.source_id,
            "suggested_action": self.suggested_action,
            "action_data": self.action_data,
        }


# 严重度排序权重
_SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


class RiskInferenceEngine:
    """
    风险推理引擎 — 从已有数据中自动发现风险。

    用法:
        engine = RiskInferenceEngine(memory_store)
        risks = await engine.evaluate(position_id, user_id)
    """

    def __init__(self, memory_store: "MemoryStore | None" = None):
        self._store = memory_store

    async def evaluate(
        self,
        position_id: str,
        user_id: str = "",
        dashboard_metrics: list[dict] | None = None,
    ) -> list[RiskItem]:
        """
        一次性评估所有风险，返回按严重度排序的列表。

        Args:
            position_id: 岗位 ID
            user_id: 用户 ID（用于查事件）
            dashboard_metrics: 岗位定义的指标（含 target）
        """
        from core.daily_context import get_full_context

        ctx = await get_full_context(position_id, user_id=user_id)
        risks: list[RiskItem] = []

        # 执行层风险
        risks.extend(self._check_delivery_risks(ctx.get("work_items", [])))
        risks.extend(self._check_dependency_risks(ctx.get("followups", [])))
        risks.extend(self._check_overload_risks(ctx.get("priorities", [])))

        # 流程风险（工作流失败/审批被拒）
        if self._store and user_id:
            process_risks = await self._check_process_risks(user_id)
            risks.extend(process_risks)

        # 业务指标风险
        if dashboard_metrics:
            metric_risks = await self._check_metric_risks(
                position_id, dashboard_metrics,
            )
            risks.extend(metric_risks)

            # Phase 3: 趋势恶化检测
            trend_risks = await self._check_trend_risks(position_id)
            risks.extend(trend_risks)

            # Phase 3: 复合风险（多指标关联）
            compound_risks = self._check_compound_risks(metric_risks)
            risks.extend(compound_risks)

        # Phase 4: 准备风险（会议临近无准备行为）
        if self._store and user_id:
            prep_risks = await self._check_preparation_risks(
                ctx.get("schedule", []), user_id,
            )
            risks.extend(prep_risks)

            # Phase 4: 盲区风险（知识缺口）
            blind_risks = await self._check_blind_spot_risks(user_id, position_id)
            risks.extend(blind_risks)

        # 去重（相同 source 不同规则可能产生重复）
        seen_ids = set()
        unique_risks = []
        for r in risks:
            if r.id not in seen_ids:
                seen_ids.add(r.id)
                unique_risks.append(r)

        # 按严重度排序
        unique_risks.sort(key=lambda r: _SEVERITY_ORDER.get(r.severity, 9))
        return unique_risks

    # ── 交付风险 ────────────────────────────────────────────────

    def _check_delivery_risks(self, work_items: list[dict]) -> list[RiskItem]:
        """
        交付风险: work_item 进度 vs 截止日期。
        不是简单阈值，而是考虑剩余时间和所需进度。
        """
        risks = []
        today = date.today()

        for w in work_items:
            if w.get("status") == "done":
                continue

            due = w.get("due_date", "")
            progress = w.get("progress_pct", 0)
            title = w.get("title", "未知")
            wid = w.get("id", "")

            # 已经标记为 blocked → 直接 critical
            if w.get("status") == "blocked":
                risks.append(RiskItem(
                    id=f"work_item:{wid}:blocked",
                    risk_type="delivery",
                    severity="critical",
                    title=f"阻塞: {title}",
                    detail=f"工作项 '{title}' 处于阻塞状态，进度 {progress}%",
                    source_type="work_item",
                    source_id=wid,
                    suggested_action="排查阻塞原因，协调资源解除阻塞",
                ))
                continue

            # 已经标记为 at_risk
            if w.get("status") == "at_risk":
                risks.append(RiskItem(
                    id=f"work_item:{wid}:at_risk",
                    risk_type="delivery",
                    severity="high",
                    title=f"风险: {title}",
                    detail=f"工作项 '{title}' 已标记为风险状态，进度 {progress}%",
                    source_type="work_item",
                    source_id=wid,
                    suggested_action="评估是否需要调整计划或增加资源",
                ))
                continue

            # 有截止日的主动推理
            if not due:
                continue

            try:
                due_date = date.fromisoformat(due)
            except (ValueError, TypeError):
                continue

            remaining_days = (due_date - today).days

            if remaining_days < 0:
                # 已逾期
                risks.append(RiskItem(
                    id=f"work_item:{wid}:overdue",
                    risk_type="delivery",
                    severity="critical",
                    title=f"逾期: {title}",
                    detail=f"已逾期 {-remaining_days} 天，进度 {progress}%",
                    source_type="work_item",
                    source_id=wid,
                    suggested_action="立即评估延期影响，重新排期或申请资源",
                ))
            elif remaining_days <= 2 and progress < 80:
                # 2 天内截止但进度不足 80%
                risks.append(RiskItem(
                    id=f"work_item:{wid}:urgent",
                    risk_type="delivery",
                    severity="high",
                    title=f"紧急: {title}",
                    detail=f"还剩 {remaining_days} 天截止，但进度仅 {progress}%",
                    source_type="work_item",
                    source_id=wid,
                    suggested_action="集中精力冲刺，或考虑缩减范围",
                ))
            elif remaining_days <= 7 and progress < 50:
                # 一周内截止但进度不到一半
                risks.append(RiskItem(
                    id=f"work_item:{wid}:lagging",
                    risk_type="delivery",
                    severity="medium",
                    title=f"滞后: {title}",
                    detail=f"还剩 {remaining_days} 天，进度 {progress}%，节奏偏慢",
                    source_type="work_item",
                    source_id=wid,
                    suggested_action="检查是否有阻塞因素，调整优先级",
                ))

        return risks

    # ── 依赖风险 ────────────────────────────────────────────────

    def _check_dependency_risks(self, followups: list[dict]) -> list[RiskItem]:
        """
        依赖风险: waiting_them 的跟进事项超时未响应。
        """
        risks = []
        today = date.today()

        for f in followups:
            if f.get("done"):
                continue
            if f.get("direction") != "waiting_them":
                continue

            fid = f.get("id", "")
            text = f.get("text", "")
            person = f.get("person", "未知")
            created = f.get("created_at", "")

            # 计算等待天数
            try:
                created_date = datetime.fromisoformat(created).date()
                wait_days = (today - created_date).days
            except (ValueError, TypeError):
                continue

            # 有明确截止日且已过
            due = f.get("due_date", "")
            if due:
                try:
                    due_date = date.fromisoformat(due)
                    if today > due_date:
                        risks.append(RiskItem(
                            id=f"followup:{fid}:overdue",
                            risk_type="dependency",
                            severity="high",
                            title=f"跟进逾期: {text[:25]}",
                            detail=f"等待 {person} 已超过截止日 {due}，已等 {wait_days} 天",
                            source_type="followup",
                            source_id=fid,
                            suggested_action=f"催促 {person}，或考虑备选方案",
                        ))
                        continue
                except (ValueError, TypeError):
                    pass

            # 无截止日，按等待天数判断
            if wait_days >= 5:
                risks.append(RiskItem(
                    id=f"followup:{fid}:stale",
                    risk_type="dependency",
                    severity="high" if wait_days >= 7 else "medium",
                    title=f"等待超时: {text[:25]}",
                    detail=f"等待 {person} 已 {wait_days} 天无响应",
                    source_type="followup",
                    source_id=fid,
                    suggested_action=f"主动跟进 {person}，确认进展",
                ))

        return risks

    # ── 负荷风险 ────────────────────────────────────────────────

    def _check_overload_risks(self, priorities: list[dict]) -> list[RiskItem]:
        """
        负荷风险: 高优先级任务堆积，完成率低。
        """
        if not priorities:
            return []

        high_items = [p for p in priorities if p.get("priority") == "high"]
        undone_high = [p for p in high_items if not p.get("done")]
        total_undone = [p for p in priorities if not p.get("done")]

        risks = []

        # 下午了（14:00 后）仍有 3+ 个 high 未完成
        now_hour = datetime.now().hour
        if now_hour >= 14 and len(undone_high) >= 3:
            risks.append(RiskItem(
                id=f"overload:high_afternoon:{date.today().isoformat()}",
                risk_type="overload",
                severity="high",
                title=f"任务过载: {len(undone_high)} 项高优未完成",
                detail=(
                    f"今日 {len(high_items)} 项高优任务，{len(undone_high)} 项未完成，"
                    f"已过下午 {now_hour} 点。"
                    f"未完成项: {', '.join(p['text'][:15] for p in undone_high[:3])}"
                ),
                source_type="priority",
                source_id="",
                suggested_action="评估优先级，考虑延后低优任务或寻求协助",
            ))
        elif len(total_undone) >= 6:
            # 总未完成数过多
            risks.append(RiskItem(
                id=f"overload:total:{date.today().isoformat()}",
                risk_type="overload",
                severity="medium",
                title=f"待办堆积: {len(total_undone)} 项未完成",
                detail=f"今日 {len(priorities)} 项任务，{len(total_undone)} 项未完成",
                source_type="priority",
                source_id="",
                suggested_action="梳理优先级，将非紧急任务移到明天",
            ))

        return risks

    # ── 流程风险 ────────────────────────────────────────────────

    async def _check_process_risks(self, user_id: str) -> list[RiskItem]:
        """
        流程风险: 工作流失败或审批被拒。
        从 workstation_events 中查找最近 24 小时的失败事件。
        """
        risks = []
        if not self._store:
            return risks

        try:
            events = await self._store.get_workstation_events(
                user_id, limit=50, status="active",
            )
        except Exception:
            return risks

        yesterday = (datetime.now() - timedelta(hours=24)).isoformat()

        for evt in events:
            created = evt.get("created_at", "")
            if created < yesterday:
                continue

            etype = evt.get("event_type", "")
            title = evt.get("title", "")
            eid = evt.get("id", "")

            if etype == "workflow_failed":
                risks.append(RiskItem(
                    id=f"event:{eid}:wf_failed",
                    risk_type="process",
                    severity="high",
                    title=f"工作流失败: {title[:25]}",
                    detail=evt.get("summary", "工作流执行失败"),
                    source_type="event",
                    source_id=eid,
                    suggested_action="检查失败原因，修复后重新执行",
                ))
            elif etype == "approval_rejected":
                risks.append(RiskItem(
                    id=f"event:{eid}:rejected",
                    risk_type="process",
                    severity="medium",
                    title=f"审批被拒: {title[:25]}",
                    detail=evt.get("summary", "审批请求被拒绝"),
                    source_type="event",
                    source_id=eid,
                    suggested_action="查看拒绝原因，修改后重新提交",
                ))

        return risks

    # ── 业务指标风险（Phase 2 启用）──────────────────────────────

    async def _check_metric_risks(
        self,
        position_id: str,
        dashboard_metrics: list[dict],
    ) -> list[RiskItem]:
        """
        业务指标偏离风险: business_signals 最新值 vs dashboard_metrics target。
        """
        risks = []

        try:
            from core.daily_context import get_latest_signals
            latest = await get_latest_signals(position_id)
        except (ImportError, Exception):
            return risks

        for metric_def in dashboard_metrics:
            key = metric_def.get("key", "")
            target_raw = metric_def.get("target", "")
            direction = metric_def.get("direction", "")
            name = metric_def.get("name", key)

            if not target_raw or not key:
                continue

            # 解析 target（支持 ">90" 或 "85" 格式）
            try:
                target_str = str(target_raw).lstrip("<>=")
                target = float(target_str)
            except (ValueError, TypeError):
                continue

            signal = latest.get(key)
            if not signal:
                continue

            value = signal.get("value")
            if value is None:
                continue

            # 计算偏离
            if direction == "higher_is_better":
                deviation_pct = (target - value) / target * 100 if target else 0
                is_risky = value < target
            elif direction == "lower_is_better":
                deviation_pct = (value - target) / target * 100 if target else 0
                is_risky = value > target
            else:
                continue

            if not is_risky:
                continue

            abs_dev = abs(deviation_pct)
            if abs_dev >= 30:
                severity = "critical"
            elif abs_dev >= 20:
                severity = "high"
            elif abs_dev >= 10:
                severity = "medium"
            else:
                severity = "low"

            risks.append(RiskItem(
                id=f"metric:{key}:deviation",
                risk_type="metric",
                severity=severity,
                title=f"{name} 偏离目标",
                detail=f"{name}: 当前 {value}{metric_def.get('unit', '')}，"
                       f"目标 {target}{metric_def.get('unit', '')}，偏离 {abs_dev:.1f}%",
                source_type="signal",
                source_id=key,
                suggested_action=f"排查 {name} 变化原因，评估影响范围",
            ))

        return risks

    # ── Phase 3: 趋势恶化检测 ──────────────────────────────────

    async def _check_trend_risks(self, position_id: str) -> list[RiskItem]:
        """
        趋势风险: 连续 N 天同向变化的指标。
        3 天连降 → medium, 5 天连降 → high。
        """
        risks = []
        try:
            from core.daily_context import get_signal_history
        except ImportError:
            return risks

        # 获取所有有记录的 metric_key
        try:
            from core.daily_context import get_latest_signals
            latest = await get_latest_signals(position_id)
        except Exception:
            return risks

        for metric_key in latest:
            try:
                history = await get_signal_history(position_id, metric_key, days=7)
            except Exception:
                continue

            if len(history) < 3:
                continue

            # 检查值序列的单调性
            values = [h.get("value") for h in history if h.get("value") is not None]
            if len(values) < 3:
                continue

            # 连续下降检测
            consecutive_down = 0
            for i in range(1, len(values)):
                if values[i] < values[i - 1]:
                    consecutive_down += 1
                else:
                    consecutive_down = 0

            # 连续上升检测（对 lower_is_better 指标）
            consecutive_up = 0
            for i in range(1, len(values)):
                if values[i] > values[i - 1]:
                    consecutive_up += 1
                else:
                    consecutive_up = 0

            streak = max(consecutive_down, consecutive_up)
            if streak < 3:
                continue

            direction = "下降" if consecutive_down >= consecutive_up else "上升"
            severity = "high" if streak >= 5 else "medium"
            first_val = values[-(streak + 1)] if len(values) > streak else values[0]
            last_val = values[-1]

            risks.append(RiskItem(
                id=f"trend:{metric_key}:{direction}",
                risk_type="trend",
                severity=severity,
                title=f"{metric_key} 连续{streak}天{direction}",
                detail=f"{metric_key}: {first_val} → {last_val}，连续 {streak} 天{direction}趋势",
                source_type="signal",
                source_id=metric_key,
                suggested_action=f"关注 {metric_key} 变化趋势，排查根因并制定应对策略",
            ))

        return risks

    # ── Phase 3: 复合风险 ──────────────────────────────────────

    def _check_compound_risks(self, metric_risks: list[RiskItem]) -> list[RiskItem]:
        """
        复合风险: 多个指标同时异常，可能存在关联根因。
        如: 填充率 + eCPM 同时下降 → 广告主预算收紧。
        """
        if len(metric_risks) < 2:
            return []

        risks = []

        # 提取所有异常指标的 key 和 severity
        risk_keys = [(r.source_id, r.severity) for r in metric_risks]
        high_or_above = [k for k, s in risk_keys if s in ("critical", "high")]

        if len(high_or_above) >= 2:
            names = ", ".join(high_or_above[:4])
            risks.append(RiskItem(
                id=f"compound:multi_metric:{len(high_or_above)}",
                risk_type="compound",
                severity="critical" if len(high_or_above) >= 3 else "high",
                title=f"{len(high_or_above)} 项指标同时异常",
                detail=f"以下指标同时出现显著偏离: {names}。可能存在共同根因，建议综合排查。",
                source_type="compound",
                source_id="multi_metric",
                suggested_action="分析多指标关联性，排查是否有系统性原因（如市场变化、技术故障）",
            ))
        elif len(metric_risks) >= 3:
            names = ", ".join(r.source_id for r in metric_risks[:4])
            risks.append(RiskItem(
                id=f"compound:multi_warning:{len(metric_risks)}",
                risk_type="compound",
                severity="medium",
                title=f"{len(metric_risks)} 项指标需关注",
                detail=f"多项指标出现偏离: {names}",
                source_type="compound",
                source_id="multi_warning",
                suggested_action="全面检查业务健康度，关注是否有联动影响",
            ))

        return risks

    # ── Phase 4: 准备风险 ──────────────────────────────────────

    async def _check_preparation_risks(
        self, schedule: list[dict], user_id: str,
    ) -> list[RiskItem]:
        """
        准备风险: 会议/汇报临近但无相关准备行为。
        检查: 2 小时内有会议 + 今天的对话/工具调用中无相关行为。
        """
        risks = []
        now = datetime.now()
        today_str = date.today().isoformat()

        for s in schedule:
            if s.get("done"):
                continue
            if s.get("date", today_str) != today_str:
                continue

            time_str = s.get("time", "")
            title = s.get("title", "")
            stype = s.get("type", "meeting")

            if stype not in ("meeting", "deadline"):
                continue

            # 解析会议时间
            try:
                hour, minute = map(int, time_str.split(":"))
                meeting_time = now.replace(hour=hour, minute=minute, second=0)
            except (ValueError, TypeError):
                continue

            # 只关注未来 2 小时内的会议
            time_diff = (meeting_time - now).total_seconds()
            if time_diff < 0 or time_diff > 7200:
                continue

            minutes_left = int(time_diff / 60)

            # 检查是否有相关准备行为（从 workstation_events 中搜索）
            has_preparation = False
            try:
                events = await self._store.get_workstation_events(
                    user_id, limit=30, status="active",
                )
                today_events = [
                    e for e in events
                    if e.get("created_at", "").startswith(today_str)
                ]
                # 简单匹配: 事件标题或摘要中包含会议标题的关键词
                title_keywords = [w for w in title.replace("的", " ").split() if len(w) >= 2]
                for evt in today_events:
                    evt_text = f"{evt.get('title', '')} {evt.get('summary', '')}"
                    if any(kw in evt_text for kw in title_keywords):
                        has_preparation = True
                        break
            except Exception:
                pass

            if not has_preparation:
                severity = "high" if minutes_left <= 60 else "medium"
                risks.append(RiskItem(
                    id=f"preparation:{s.get('id', '')}",
                    risk_type="preparation",
                    severity=severity,
                    title=f"会议准备: {title[:20]}",
                    detail=f"'{title}' 将在 {minutes_left} 分钟后开始，尚未检测到相关准备活动",
                    source_type="schedule",
                    source_id=s.get("id", ""),
                    suggested_action=f"建议花 10-15 分钟整理要点，或让 AI 帮你生成准备材料",
                ))

        return risks

    # ── Phase 4: 盲区风险 ──────────────────────────────────────

    async def _check_blind_spot_risks(
        self, user_id: str, position_id: str,
    ) -> list[RiskItem]:
        """
        盲区风险: 用户反复询问同类问题但知识库中缺乏覆盖。
        从 user_patterns 中提取高频查询模式，检查知识库覆盖。
        """
        risks = []
        if not self._store:
            return risks

        try:
            patterns = await self._store.get_user_patterns(user_id, position_id)
        except Exception:
            return risks

        # 找高频但低置信度的查询模式（频繁问但没找到好答案）
        query_patterns = [
            p for p in patterns
            if p.get("pattern_type") == "query_mapping"
            and p.get("hit_count", 0) >= 3
            and p.get("confidence", 0) < 0.5
        ]

        for p in query_patterns[:3]:
            key = p.get("pattern_key", "")
            count = p.get("hit_count", 0)
            risks.append(RiskItem(
                id=f"blind_spot:{p.get('id', key)}",
                risk_type="blind_spot",
                severity="low",
                title=f"知识盲区: {key[:20]}",
                detail=f"你已 {count} 次询问相关问题，但系统未能提供满意答案。建议上传相关文档到知识库。",
                source_type="pattern",
                source_id=p.get("id", ""),
                suggested_action="上传相关文档到知识库，或创建标准操作流程 (SOP)",
            ))

        return risks

    # ── Phase 4: AI 跨维度综合推理 ─────────────────────────────

    async def ai_risk_synthesis(
        self,
        risks: list[RiskItem],
        daily_context: dict,
        llm_client: Any = None,
    ) -> list[RiskItem]:
        """
        使用 LLM 对已发现的风险做跨维度关联分析。

        将所有风险 + 工位上下文作为 context，让 AI 发现:
        1. 风险之间的关联（如: 项目 A 阻塞 → 影响项目 B 的里程碑）
        2. 隐藏的根因（如: 多指标同时下降 → 外部市场变化）
        3. 优先级排序建议

        需要 LLM client，如不可用则跳过。
        """
        if not llm_client or not risks:
            return []

        # 构建摘要 context
        risk_lines = []
        for r in risks[:10]:
            risk_lines.append(f"- [{r.severity}] {r.title}: {r.detail}")

        ctx_lines = []
        for p in daily_context.get("priorities", [])[:5]:
            done = "[done]" if p.get("done") else "[todo]"
            ctx_lines.append(f"- {done} {p.get('text', '')}")

        for w in daily_context.get("work_items", [])[:5]:
            ctx_lines.append(f"- {w.get('title', '')} ({w.get('progress_pct', 0)}%, {w.get('status', '')})")

        prompt = (
            "你是风险分析助手。根据以下信息，分析风险之间是否有关联，是否存在隐藏根因。\n\n"
            f"当前风险项:\n" + "\n".join(risk_lines) + "\n\n"
            f"今日工位:\n" + "\n".join(ctx_lines) + "\n\n"
            "请输出 JSON 数组，每项包含 {title, detail, severity, suggested_action}。\n"
            "只输出你发现的新关联或根因洞察，不要重复已有风险。如果没有新发现，返回空数组 []。"
        )

        try:
            import json as _json
            response = await llm_client.chat(
                model_alias="tier1",
                system="你是企业风险分析引擎，只输出 JSON。",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=1024,
            )

            content = response.content.strip()
            # 提取 JSON
            if "```" in content:
                content = content.split("```")[1].strip()
                if content.startswith("json"):
                    content = content[4:].strip()

            items = _json.loads(content)
            if not isinstance(items, list):
                return []

            synthesis_risks = []
            for i, item in enumerate(items[:3]):
                synthesis_risks.append(RiskItem(
                    id=f"ai_synthesis:{i}",
                    risk_type="synthesis",
                    severity=item.get("severity", "medium"),
                    title=item.get("title", "AI 洞察"),
                    detail=item.get("detail", ""),
                    source_type="ai",
                    source_id="synthesis",
                    suggested_action=item.get("suggested_action", ""),
                ))
            return synthesis_risks

        except Exception as e:
            logger.debug("AI 风险综合分析跳过: %s", e)
            return []

    # ═══════════════════════════════════════════════════════════════
    # 机会发现（V24 新增）
    # ═══════════════════════════════════════════════════════════════

    async def evaluate_opportunities(
        self,
        position_id: str,
        user_id: str = "",
        dashboard_metrics: list[dict] | None = None,
    ) -> list[RiskItem]:
        """
        发现业务机会 — 与风险检测互补。

        机会类型：
        1. 指标超额达标 — value 比 target 好 >10%
        2. 趋势持续向好 — 连续 3+ 天改善
        """
        opportunities: list[RiskItem] = []

        if dashboard_metrics:
            metric_opps = await self._check_metric_opportunities(
                position_id, dashboard_metrics,
            )
            opportunities.extend(metric_opps)

            trend_opps = await self._check_trend_opportunities_positive(position_id)
            opportunities.extend(trend_opps)

        # 去重 + 排序
        seen = set()
        unique = []
        for o in opportunities:
            if o.id not in seen:
                seen.add(o.id)
                unique.append(o)

        unique.sort(key=lambda r: _SEVERITY_ORDER.get(r.severity, 9))
        return unique

    # ── 指标超额达标 ──────────────────────────────────────────────

    async def _check_metric_opportunities(
        self,
        position_id: str,
        dashboard_metrics: list[dict],
    ) -> list[RiskItem]:
        """指标超额达标：value 超过 target 方向 >10%"""
        opportunities = []

        try:
            from core.daily_context import get_latest_signals
            latest = await get_latest_signals(position_id)
        except Exception:
            return opportunities

        for metric_def in dashboard_metrics:
            key = metric_def.get("key", "")
            target_raw = metric_def.get("target", "")
            direction = metric_def.get("direction", "")
            name = metric_def.get("name", key)

            if not target_raw or not key:
                continue

            try:
                target_str = str(target_raw).lstrip("<>=")
                target = float(target_str)
            except (ValueError, TypeError):
                continue

            signal = latest.get(key)
            if not signal:
                continue

            value = signal.get("value")
            if value is None or target == 0:
                continue

            # 检查是否超额达标
            if direction == "higher_is_better":
                exceed_pct = (value - target) / target * 100
                is_exceeding = value > target and exceed_pct >= 10
            elif direction == "lower_is_better":
                exceed_pct = (target - value) / target * 100
                is_exceeding = value < target and exceed_pct >= 10
            else:
                continue

            if not is_exceeding:
                continue

            severity = "low" if exceed_pct < 20 else "medium"
            opportunities.append(RiskItem(
                id=f"opportunity:{key}:exceeding",
                risk_type="opportunity",
                severity=severity,
                title=f"{name} 超额达标 +{exceed_pct:.0f}%",
                detail=f"{name}: 当前 {value}{metric_def.get('unit', '')}，"
                       f"目标 {target}{metric_def.get('unit', '')}，超额 {exceed_pct:.1f}%",
                source_type="signal",
                source_id=key,
                suggested_action=f"分析 {name} 向好原因，评估是否可提高目标或复制到其他领域",
                action_data={"value": value, "target": target, "exceed_pct": round(exceed_pct, 1)},
            ))

        return opportunities

    # ── 趋势持续向好 ──────────────────────────────────────────────

    async def _check_trend_opportunities_positive(
        self, position_id: str,
    ) -> list[RiskItem]:
        """趋势向好：连续 3+ 天改善的指标"""
        opportunities = []

        try:
            from core.daily_context import get_latest_signals, get_signal_history
            latest = await get_latest_signals(position_id)
        except Exception:
            return opportunities

        for metric_key in latest:
            try:
                history = await get_signal_history(position_id, metric_key, days=7)
            except Exception:
                continue

            if len(history) < 3:
                continue

            values = [h.get("value") for h in history if h.get("value") is not None]
            if len(values) < 3:
                continue

            # 检测连续上升
            consecutive_up = 0
            for i in range(1, len(values)):
                if values[i] > values[i - 1]:
                    consecutive_up += 1
                else:
                    consecutive_up = 0

            # 检测连续下降
            consecutive_down = 0
            for i in range(1, len(values)):
                if values[i] < values[i - 1]:
                    consecutive_down += 1
                else:
                    consecutive_down = 0

            # 判断是否为正向趋势（需要知道 direction）
            signal_info = latest.get(metric_key, {})
            direction = signal_info.get("direction", "")

            is_positive = False
            streak = 0
            trend_word = ""

            if direction == "higher_is_better" and consecutive_up >= 3:
                is_positive = True
                streak = consecutive_up
                trend_word = "上升"
            elif direction == "lower_is_better" and consecutive_down >= 3:
                is_positive = True
                streak = consecutive_down
                trend_word = "下降"

            if not is_positive:
                continue

            first_val = values[-(streak + 1)] if len(values) > streak else values[0]
            last_val = values[-1]
            severity = "medium" if streak >= 5 else "low"

            opportunities.append(RiskItem(
                id=f"trend_opportunity:{metric_key}:{trend_word}",
                risk_type="trend_opportunity",
                severity=severity,
                title=f"{metric_key} 连续{streak}天向好",
                detail=f"{metric_key}: {first_val} -> {last_val}，连续 {streak} 天{trend_word}",
                source_type="signal",
                source_id=metric_key,
                suggested_action=f"关注 {metric_key} 向好原因，总结经验并考虑放大",
            ))

        return opportunities
