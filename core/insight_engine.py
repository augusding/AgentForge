"""
AgentForge V24 — 统一洞察引擎

实时扫描雷达，覆盖四个层面：
  - 执行层 (execution): 交付延期、依赖超时、负荷过载、准备不足
  - 结果层 (results):   工作流失败、审批被拒
  - 业务层 (business):  指标偏离目标、多指标关联异常、指标超额达标
  - 指标层 (indicators): 趋势恶化/改善、知识盲区

核心原则：
  1. 只展示需要注意的事项，不做仪表盘展示
  2. 风险发现为主，机会挖掘为辅
  3. 复用 RiskInferenceEngine 已有算法，在其上包装统一分层
  4. 所有数据基于 user_id 隔离
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from core.risk_engine import RiskInferenceEngine, RiskItem
    from memory.store import MemoryStore

logger = logging.getLogger(__name__)


# ── 统一洞察数据模型 ─────────────────────────────────────────────

@dataclass
class InsightItem:
    """统一洞察条目 — 风险和机会共用同一模型"""
    id: str
    layer: str              # "execution" | "results" | "business" | "indicators"
    insight_type: str       # "risk" | "opportunity" | "alert"
    severity: str           # "critical" | "high" | "medium" | "low"
    title: str
    detail: str
    suggested_action: str = ""
    data_evidence: dict = field(default_factory=dict)
    source_type: str = ""
    source_id: str = ""
    created_at: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "layer": self.layer,
            "insight_type": self.insight_type,
            "severity": self.severity,
            "title": self.title,
            "detail": self.detail,
            "suggested_action": self.suggested_action,
            "data_evidence": self.data_evidence,
            "source_type": self.source_type,
            "source_id": self.source_id,
            "created_at": self.created_at,
        }


# ── RiskItem → InsightItem 层映射 ──────────────────────────────

_RISK_TYPE_TO_LAYER: dict[str, str] = {
    # 执行层
    "delivery": "execution",
    "dependency": "execution",
    "overload": "execution",
    "preparation": "execution",
    # 结果层
    "process": "results",
    # 业务层
    "metric": "business",
    "compound": "business",
    "opportunity": "business",
    # 指标层
    "trend": "indicators",
    "blind_spot": "indicators",
    "trend_opportunity": "indicators",
    # AI 综合
    "synthesis": "business",
}

_SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _risk_to_insight(risk: "RiskItem") -> InsightItem:
    """将 RiskItem 转为 InsightItem"""
    is_opportunity = risk.risk_type in ("opportunity", "trend_opportunity")
    return InsightItem(
        id=risk.id,
        layer=_RISK_TYPE_TO_LAYER.get(risk.risk_type, "business"),
        insight_type="opportunity" if is_opportunity else "risk",
        severity=risk.severity,
        title=risk.title,
        detail=risk.detail,
        suggested_action=risk.suggested_action,
        data_evidence=risk.action_data,
        source_type=risk.source_type,
        source_id=risk.source_id,
        created_at=datetime.now().isoformat(),
    )


# ── 统一洞察引擎 ──────────────────────────────────────────────

class UnifiedInsightEngine:
    """
    统一洞察引擎 — 整合风险推理 + 机会发现。

    用法:
        engine = UnifiedInsightEngine(memory_store)
        items = await engine.generate(position_id, user_id, dashboard_metrics)
    """

    def __init__(
        self,
        memory_store: "MemoryStore | None" = None,
        risk_engine: "RiskInferenceEngine | None" = None,
    ):
        self._store = memory_store
        self._risk_engine = risk_engine

    def _get_risk_engine(self) -> "RiskInferenceEngine":
        if self._risk_engine:
            return self._risk_engine
        from core.risk_engine import RiskInferenceEngine
        self._risk_engine = RiskInferenceEngine(memory_store=self._store)
        return self._risk_engine

    async def generate(
        self,
        position_id: str,
        user_id: str = "",
        dashboard_metrics: list[dict] | None = None,
        llm_client: Any = None,
    ) -> list[InsightItem]:
        """
        生成所有洞察（风险 + 机会），按严重度排序。

        Args:
            position_id:      岗位 ID
            user_id:          用户 ID
            dashboard_metrics: 岗位定义的指标列表（含 target）
            llm_client:       可选 LLM 客户端（用于 AI 综合分析）

        Returns:
            排序后的 InsightItem 列表
        """
        risk_engine = self._get_risk_engine()
        items: list[InsightItem] = []

        # ── 1. 风险检测（复用 RiskInferenceEngine 全部已有算法）──
        try:
            risks = await risk_engine.evaluate(
                position_id=position_id,
                user_id=user_id,
                dashboard_metrics=dashboard_metrics,
            )
            for r in risks:
                items.append(_risk_to_insight(r))
        except Exception as e:
            logger.debug("风险评估失败: %s", e)

        # ── 2. 机会发现（新增）──
        try:
            opportunities = await risk_engine.evaluate_opportunities(
                position_id=position_id,
                user_id=user_id,
                dashboard_metrics=dashboard_metrics,
            )
            for r in opportunities:
                items.append(_risk_to_insight(r))
        except Exception as e:
            logger.debug("机会评估失败: %s", e)

        # ── 3. AI 综合分析（可选，需要 LLM + 3 条以上风险）──
        risk_items_for_synthesis = [r for r in items if r.insight_type == "risk"]
        if llm_client and len(risk_items_for_synthesis) >= 3:
            try:
                from core.daily_context import get_full_context
                ctx = await get_full_context(position_id, user_id=user_id)

                # 提取 RiskItem 列表用于 AI 综合
                risk_objs = await risk_engine.evaluate(
                    position_id=position_id,
                    user_id=user_id,
                    dashboard_metrics=dashboard_metrics,
                )
                synthesis = await risk_engine.ai_risk_synthesis(risk_objs, ctx, llm_client)
                for s in synthesis:
                    items.append(_risk_to_insight(s))
            except Exception as e:
                logger.debug("AI 综合分析跳过: %s", e)

        # ── 4. 排序：severity → risk 优先于 opportunity ──
        items.sort(key=lambda x: (
            _SEVERITY_ORDER.get(x.severity, 9),
            0 if x.insight_type == "risk" else 1,
        ))

        # 去重
        seen = set()
        unique = []
        for item in items:
            if item.id not in seen:
                seen.add(item.id)
                unique.append(item)

        return unique


# ═══════════════════════════════════════════════════════════════════
# WorkflowEventEmitter — 保留原有实现
# ═══════════════════════════════════════════════════════════════════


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
