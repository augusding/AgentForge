"""
AgentForge V4 — 人类审批管理器

持久化审批请求，支持 DAG 审批节点暂停/恢复。

功能:
- JSON 文件持久化存储审批请求
- 创建审批请求（DAG 暂停时）
- 批准/拒绝/修改决策
- 列表查询 + 筛选
- 与 DAGEngine 恢复集成
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from core.models import ApprovalRequest, ApprovalResponse, BlackboardState

logger = logging.getLogger(__name__)


class ApprovalManager:
    """
    审批请求持久化管理器。

    使用 JSON 文件存储每个审批请求，支持重启后恢复。

    用法:
        mgr = ApprovalManager(data_dir)
        req = mgr.create_request(mission_id, node_id, ...)
        mgr.resolve(req.id, "approve", comment="OK")
        pending = mgr.list_requests(status="pending")
    """

    # 类级别共享：所有实例共享（解决 planner 和 API 各自创建实例的问题）
    _engines: dict[str, Any] = {}
    _cache: dict[str, ApprovalRequest] = {}
    _cache_loaded: bool = False

    def __init__(self, data_dir: str | Path | None = None):
        """
        Args:
            data_dir: 数据根目录，审批数据存入 {data_dir}/approvals/
        """
        self._data_dir = Path(data_dir or "data") / "approvals"
        self._data_dir.mkdir(parents=True, exist_ok=True)

        # 首次实例化时从文件加载
        if not ApprovalManager._cache_loaded:
            self._load_all()
            ApprovalManager._cache_loaded = True

    # ── 公共接口 ────────────────────────────────────────────

    def create_request(
        self,
        mission_id: str,
        node_id: str,
        workflow_name: str,
        agent_id: str = "",
        agent_name: str = "",
        summary: str = "",
        full_analysis: str = "",
        deliverables: dict | None = None,
        expires_hours: float = 24.0,
        org_id: str = "",
    ) -> ApprovalRequest:
        """
        创建审批请求。

        Args:
            mission_id: 所属任务 ID
            node_id: DAG 审批节点 ID
            workflow_name: 工作流名称
            agent_id: 触发审批的 Agent
            agent_name: Agent 显示名
            summary: 摘要说明
            full_analysis: 详细分析
            deliverables: 前序步骤产出
            expires_hours: 超时小时数

        Returns:
            ApprovalRequest
        """
        now = datetime.utcnow()
        request_id = f"appr_{uuid.uuid4().hex[:8]}"

        req = ApprovalRequest(
            id=request_id,
            mission_id=mission_id,
            node_id=node_id,
            workflow_name=workflow_name,
            agent_id=agent_id,
            agent_name=agent_name,
            summary=summary,
            full_analysis=full_analysis,
            deliverables=deliverables or {},
            status="pending",
            created_at=now.isoformat() + "Z",
            expires_at=(now + timedelta(hours=expires_hours)).isoformat() + "Z",
            org_id=org_id,
        )

        self._cache[request_id] = req
        self._save(req)

        logger.info(
            "审批请求创建: id=%s mission=%s node=%s summary=%s",
            request_id, mission_id, node_id, summary[:60],
        )

        return req

    def resolve(
        self,
        request_id: str,
        decision: str,
        comment: str = "",
        resolved_by: str = "owner",
    ) -> ApprovalResponse | None:
        """
        处理审批决策。

        Args:
            request_id: 审批请求 ID
            decision: "approve" | "reject" | "modify"
            comment: 审批人留言
            resolved_by: 审批人标识

        Returns:
            ApprovalResponse 或 None（请求不存在时）
        """
        req = self._cache.get(request_id)
        if not req:
            # 尝试从磁盘加载
            req = self._load_single(request_id)
            if not req:
                logger.warning("审批请求未找到: %s", request_id)
                return None

        if req.status != "pending":
            logger.warning("审批请求已处理: %s status=%s", request_id, req.status)
            return None

        # 更新请求状态
        now = datetime.utcnow()
        req.status = self._decision_to_status(decision)
        req.decision = decision
        req.comment = comment
        req.resolved_at = now.isoformat() + "Z"
        self._save(req)

        logger.info(
            "审批决策: id=%s decision=%s comment=%s",
            request_id, decision, comment[:60] if comment else "",
        )

        return ApprovalResponse(
            request_id=request_id,
            decision=decision,
            comment=comment,
            resolved_by=resolved_by,
        )

    def get_request(self, request_id: str) -> ApprovalRequest | None:
        """获取单个审批请求。"""
        return self._cache.get(request_id) or self._load_single(request_id)

    def list_requests(
        self,
        status: str | None = None,
        mission_id: str | None = None,
        org_id: str | None = None,
    ) -> list[ApprovalRequest]:
        """
        列出审批请求。

        Args:
            status: 按状态筛选 (pending/approved/rejected/modified)
            mission_id: 按任务 ID 筛选
            org_id: 按组织 ID 筛选

        Returns:
            审批请求列表（按创建时间倒序）
        """
        results = list(self._cache.values())

        if org_id:
            results = [r for r in results if r.org_id == org_id]

        if status:
            results = [r for r in results if r.status == status]

        if mission_id:
            results = [r for r in results if r.mission_id == mission_id]

        # 按创建时间倒序
        results.sort(key=lambda r: r.created_at, reverse=True)
        return results

    def pending_count(self) -> int:
        """返回待处理审批数量。"""
        return sum(1 for r in self._cache.values() if r.status == "pending")

    # ── DAGEngine 集成 ──────────────────────────────────────

    def register_engine(self, mission_id: str, engine: Any) -> None:
        """
        注册 DAGEngine 实例以便审批后恢复。

        Args:
            mission_id: 任务 ID
            engine: DAGEngine 实例
        """
        self._engines[mission_id] = engine

    def unregister_engine(self, mission_id: str) -> None:
        """移除 DAGEngine 引用。"""
        self._engines.pop(mission_id, None)

    def get_engine(self, mission_id: str) -> Any | None:
        """获取任务的 DAGEngine 实例。"""
        return self._engines.get(mission_id)

    # ── 汇总前序交付物 ──────────────────────────────────────

    @staticmethod
    def summarize_deliverables(
        blackboard: BlackboardState,
        node_id: str,
        workflow_nodes: list,
    ) -> tuple[str, str, dict]:
        """
        汇总审批节点前序步骤的交付物。

        Args:
            blackboard: Blackboard 状态
            node_id: 当前审批节点 ID
            workflow_nodes: 工作流所有节点

        Returns:
            (summary, full_analysis, deliverables_dict)
        """
        # 找审批节点的依赖
        approval_node = None
        for n in workflow_nodes:
            if n.id == node_id:
                approval_node = n
                break

        if not approval_node:
            return "审批请求", "", {}

        depends = approval_node.depends_on or []

        # 收集前序交付物
        deliverables = {}
        analysis_parts = []

        for dep_id in depends:
            dep_node = None
            for n in workflow_nodes:
                if n.id == dep_id:
                    dep_node = n
                    break

            # 从 blackboard 获取该节点产出
            if dep_node and dep_node.output and dep_node.output in blackboard.deliverables:
                entry = blackboard.deliverables[dep_node.output]
                value = entry.get("value", entry) if isinstance(entry, dict) else entry
                deliverables[dep_node.output] = str(value)[:500]

                agent_label = dep_node.agent or dep_node.skill or dep_node.id
                analysis_parts.append(
                    f"[{agent_label}] {dep_node.instruction[:80]}\n"
                    f"  产出: {str(value)[:200]}"
                )

        summary = (
            f"工作流 '{approval_node.instruction or node_id}' "
            f"需要审批（{len(depends)} 个前序步骤已完成）"
        )
        full_analysis = "\n\n".join(analysis_parts) if analysis_parts else "无前序交付物"

        return summary, full_analysis, deliverables

    # ── 内部方法 ────────────────────────────────────────────

    def _save(self, req: ApprovalRequest) -> None:
        """保存审批请求到 JSON 文件。"""
        path = self._data_dir / f"{req.id}.json"
        try:
            data = asdict(req)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error("保存审批请求失败: %s — %s", req.id, e)

    def _load_single(self, request_id: str) -> ApprovalRequest | None:
        """从磁盘加载单个审批请求。"""
        path = self._data_dir / f"{request_id}.json"
        if not path.is_file():
            return None

        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            req = ApprovalRequest(**data)
            self._cache[request_id] = req
            return req
        except Exception as e:
            logger.error("加载审批请求失败: %s — %s", request_id, e)
            return None

    def _load_all(self) -> None:
        """启动时加载所有审批请求。"""
        count = 0
        for path in self._data_dir.glob("appr_*.json"):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                req = ApprovalRequest(**data)
                self._cache[req.id] = req
                count += 1
            except Exception as e:
                logger.warning("加载审批请求跳过: %s — %s", path.name, e)

        if count > 0:
            logger.info("加载 %d 个审批请求", count)

    @staticmethod
    def _decision_to_status(decision: str) -> str:
        """将决策映射为状态。"""
        mapping = {
            "approve": "approved",
            "reject": "rejected",
            "modify": "modified",
        }
        return mapping.get(decision, "approved")

    def to_frontend_dict(self, req: ApprovalRequest) -> dict:
        """将 ApprovalRequest 转为前端兼容的 JSON 格式。"""
        return {
            "id": req.id,
            "mission_id": req.mission_id,
            "step_id": req.node_id,
            "agent_id": req.agent_id,
            "agent_name": req.agent_name,
            "summary": req.summary,
            "full_analysis": req.full_analysis,
            "deliverables": req.deliverables,
            "options": [
                {"id": "approve", "label": "批准", "icon": "check", "value": "approve"},
                {"id": "reject", "label": "拒绝", "icon": "x", "value": "reject"},
                {"id": "modify", "label": "修改后批准", "icon": "edit", "value": "modify"},
            ],
            "created_at": req.created_at,
            "expires_at": req.expires_at,
            "status": req.status,
            "resolved_at": req.resolved_at or None,
            "resolved_by": None,
            "comment": req.comment,
        }
