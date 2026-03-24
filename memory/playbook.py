"""
AgentForge V3.2 — Personal Playbook (Agent 个人经验手册)

Agent 在工作中积累的经验规则。不修改 Soul（核心身份），
而是作为 Soul 的"实战补丁"注入 Level 2 上下文。

Soul 定义"我是谁"，Playbook 记录"我在实战中学到了什么"。

V7.8: 增加 user_id + org_id 用户级隔离。
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime

import aiosqlite

from core.models import PlaybookEntry

logger = logging.getLogger(__name__)


class PersonalPlaybook:
    """
    Agent 个人经验手册（按用户隔离）。

    用法:
        playbook = PersonalPlaybook("analyst", "data/memories.db", user_id="u_xxx", org_id="org_xxx")
        rules = await playbook.get_active_rules()
        context_text = playbook.format_for_context(rules)
    """

    MAX_ENTRIES = 20                # 每 Agent 最多 20 条规则
    CONFIDENCE_THRESHOLD = 0.6     # 注入上下文的最低置信度

    def __init__(self, agent_id: str, db_path: str = "data/memories.db",
                 user_id: str = "", org_id: str = ""):
        self.agent_id = agent_id
        self.db_path = db_path
        self.user_id = user_id
        self.org_id = org_id

    def _build_where(self, base_where: str = "") -> tuple[str, list]:
        """构建带用户隔离的 WHERE 子句。"""
        parts = [base_where] if base_where else []
        params: list = []
        parts.append("agent_id = ?")
        params.append(self.agent_id)
        if self.user_id:
            parts.append("user_id = ?")
            params.append(self.user_id)
        if self.org_id:
            parts.append("org_id = ?")
            params.append(self.org_id)
        return " AND ".join(parts), params

    async def get_active_rules(self) -> list[PlaybookEntry]:
        """获取所有活跃且置信度达标的规则，按置信度降序。"""
        where, params = self._build_where("status = 'active'")
        params.append(self.CONFIDENCE_THRESHOLD)
        params.append(self.MAX_ENTRIES)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                f"""SELECT id, agent_id, rule, context, evidence,
                          created_at, updated_at, confidence,
                          applied_count, success_count, status
                   FROM playbook
                   WHERE {where} AND confidence >= ?
                   ORDER BY confidence DESC
                   LIMIT ?""",
                params,
            )
            rows = await cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    async def get_all_rules(self) -> list[PlaybookEntry]:
        """获取所有规则（含 deprecated）。"""
        where, params = self._build_where()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                f"""SELECT id, agent_id, rule, context, evidence,
                          created_at, updated_at, confidence,
                          applied_count, success_count, status
                   FROM playbook
                   WHERE {where}
                   ORDER BY confidence DESC""",
                params,
            )
            rows = await cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    async def add_rule(
        self,
        rule: str,
        context: str = "",
        evidence_mission_id: str | None = None,
    ) -> PlaybookEntry | None:
        """
        新增一条经验规则。

        1. 查重：语义相似 → 合并（更新已有规则的证据）
        2. 超限 → 替换置信度最低的规则
        3. 初始置信度 = 0.5
        """
        now = datetime.now().isoformat()
        evidence = [evidence_mission_id] if evidence_mission_id else []

        # 查重：简单文本相似性
        existing_rules = await self.get_all_rules()
        for existing in existing_rules:
            if self._text_similarity(rule, existing.rule) > 0.8:
                # 合并到已有规则
                merged_evidence = list(set(existing.evidence + evidence))
                await self._update_rule(existing.id, {
                    "evidence": json.dumps(merged_evidence),
                    "updated_at": now,
                })
                logger.info(
                    "Playbook: 合并规则 agent=%s existing_id=%s",
                    self.agent_id, existing.id,
                )
                return existing

        # 超限检查
        active_count = sum(1 for r in existing_rules if r.status == "active")
        if active_count >= self.MAX_ENTRIES:
            # 替换置信度最低的
            lowest = min(
                (r for r in existing_rules if r.status == "active"),
                key=lambda r: r.confidence,
                default=None,
            )
            if lowest:
                await self._update_rule(lowest.id, {"status": "deprecated"})
                logger.info(
                    "Playbook: 替换最低置信度规则 agent=%s removed=%s",
                    self.agent_id, lowest.id,
                )

        # 新增
        entry_id = uuid.uuid4().hex[:12]
        entry = PlaybookEntry(
            id=entry_id,
            agent_id=self.agent_id,
            rule=rule,
            context=context,
            evidence=evidence,
            created_at=now,
            updated_at=now,
            confidence=0.5,
        )

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO playbook
                   (id, agent_id, rule, context, evidence,
                    created_at, updated_at, confidence, applied_count,
                    success_count, status, user_id, org_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 'active', ?, ?)""",
                (
                    entry.id, entry.agent_id, entry.rule, entry.context,
                    json.dumps(entry.evidence), entry.created_at,
                    entry.updated_at, entry.confidence,
                    self.user_id, self.org_id,
                ),
            )
            await db.commit()

        logger.info(
            "Playbook: 新增规则 agent=%s user=%s id=%s rule='%s'",
            self.agent_id, self.user_id, entry.id, rule[:60],
        )
        return entry

    async def record_application(self, entry_id: str, was_successful: bool) -> None:
        """
        记录一条规则被应用的结果。

        - applied_count += 1
        - success_count += 1 (如果成功)
        - confidence = success_count / applied_count
        - 如果 applied_count >= 5 且 confidence < 0.3 → deprecated
        """
        async with aiosqlite.connect(self.db_path) as db:
            # 校验规则归属
            where, params = self._build_where()
            params_check = [entry_id] + params
            cursor = await db.execute(
                f"SELECT applied_count, success_count FROM playbook WHERE id = ? AND {where}",
                params_check,
            )
            row = await cursor.fetchone()
            if not row:
                return

            applied = row[0] + 1
            success = row[1] + (1 if was_successful else 0)
            confidence = success / applied if applied > 0 else 0.5
            status = "active"
            if applied >= 5 and confidence < 0.3:
                status = "deprecated"
                logger.info(
                    "Playbook: 规则 %s 置信度过低，标记 deprecated (%.1f%%)",
                    entry_id, confidence * 100,
                )

            await db.execute(
                """UPDATE playbook
                   SET applied_count = ?, success_count = ?,
                       confidence = ?, status = ?, updated_at = ?
                   WHERE id = ?""",
                (applied, success, confidence, status,
                 datetime.now().isoformat(), entry_id),
            )
            await db.commit()

    def format_for_context(self, rules: list[PlaybookEntry]) -> str:
        """
        将规则列表格式化为上下文注入文本。

        输出约 200-400 tokens。
        """
        if not rules:
            return ""

        lines = ["\n## 我的实战经验（从工作中积累）\n"]
        for r in rules:
            confidence_label = "高置信" if r.confidence >= 0.8 else "中置信"
            lines.append(
                f"- [{confidence_label}] {r.rule}\n"
                f"  (验证{r.applied_count}次，成功{r.success_count}次)"
            )
        return "\n".join(lines)

    async def get_high_confidence_rules(
        self,
        min_confidence: float = 0.7,
        min_applied: int = 5,
    ) -> list[PlaybookEntry]:
        """获取高置信度且经过充分验证的规则（用于知识蒸馏）。"""
        where, params = self._build_where("status = 'active'")
        params.extend([min_confidence, min_applied])
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                f"""SELECT id, agent_id, rule, context, evidence,
                          created_at, updated_at, confidence,
                          applied_count, success_count, status
                   FROM playbook
                   WHERE {where} AND confidence >= ? AND applied_count >= ?
                   ORDER BY confidence DESC""",
                params,
            )
            rows = await cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    # ── 内部方法 ──────────────────────────────────────────

    async def _update_rule(self, entry_id: str, updates: dict) -> None:
        """更新规则字段。"""
        set_parts = [f"{k} = ?" for k in updates]
        values = list(updates.values()) + [entry_id]
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                f"UPDATE playbook SET {', '.join(set_parts)} WHERE id = ?",
                values,
            )
            await db.commit()

    @staticmethod
    def _text_similarity(a: str, b: str) -> float:
        """简单字符级相似度（Jaccard）用于去重。"""
        set_a = set(a)
        set_b = set(b)
        if not set_a or not set_b:
            return 0.0
        intersection = set_a & set_b
        union = set_a | set_b
        return len(intersection) / len(union) if union else 0.0

    @staticmethod
    def _row_to_entry(row: tuple) -> PlaybookEntry:
        evidence_raw = row[4]
        try:
            evidence = json.loads(evidence_raw) if evidence_raw else []
        except (json.JSONDecodeError, TypeError):
            evidence = []

        return PlaybookEntry(
            id=row[0],
            agent_id=row[1],
            rule=row[2],
            context=row[3] or "",
            evidence=evidence,
            created_at=row[5],
            updated_at=row[6],
            confidence=row[7],
            applied_count=row[8],
            success_count=row[9],
            status=row[10],
        )
