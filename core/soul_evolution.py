"""
AgentForge V4 — Soul 演化建议系统

基于长期运行数据（Playbook、执行异常、协作模式）自动生成
Soul 调整建议（信念增删、气质微调、边界补充），
由人类审批后应用到 Agent 配置。

触发: 月度 Heartbeat 或手动调用
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import aiosqlite

if TYPE_CHECKING:
    from core.llm import ResilientLLMClient
    from core.models import AgentConfig

logger = logging.getLogger(__name__)

# ── 建表 SQL ────────────────────────────────────────────

CREATE_SOUL_SUGGESTIONS_SQL = """
CREATE TABLE IF NOT EXISTS soul_suggestions (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    suggestion_type TEXT NOT NULL,
    target_field TEXT NOT NULL,
    current_value TEXT DEFAULT '',
    suggested_value TEXT NOT NULL,
    reasoning TEXT NOT NULL,
    evidence TEXT DEFAULT '[]',
    confidence REAL DEFAULT 0.5,
    status TEXT DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT
)
"""

CREATE_SOUL_SUGGESTIONS_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_ss_agent ON soul_suggestions(agent_id)",
    "CREATE INDEX IF NOT EXISTS idx_ss_status ON soul_suggestions(status)",
    "CREATE INDEX IF NOT EXISTS idx_ss_created ON soul_suggestions(created_at DESC)",
]


class SoulEvolutionEngine:
    """
    Soul 演化建议引擎。

    分析 Agent 的长期执行数据，生成 Soul 调整建议：
    - belief_add: 建议新增一条信念
    - belief_modify: 建议修改现有信念
    - vibe_adjust: 建议调整气质风格
    - boundary_add: 建议新增一条边界/规则

    用法:
        engine = SoulEvolutionEngine(llm_client, "data/memories.db")
        await engine.init()
        suggestions = await engine.generate_suggestions("analyst", agent_config, days=30)
    """

    def __init__(
        self,
        llm_client: "ResilientLLMClient",
        db_path: str = "data/memories.db",
        org_id: str = "",
    ):
        self.llm = llm_client
        self.db_path = db_path
        self.org_id = org_id
        self._initialized = False

    async def init(self) -> None:
        """建表。"""
        if self._initialized:
            return
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(CREATE_SOUL_SUGGESTIONS_SQL)
            for sql in CREATE_SOUL_SUGGESTIONS_INDEX_SQL:
                await db.execute(sql)
            await db.commit()
        self._initialized = True

    # ── 生成建议 ──────────────────────────────────────────

    async def generate_suggestions(
        self,
        agent_id: str,
        agent_config: "AgentConfig",
        days: int = 30,
    ) -> list[dict]:
        """
        分析近 N 天数据，为指定 Agent 生成 Soul 调整建议。

        Returns:
            list of suggestion dicts
        """
        await self.init()

        # 收集证据
        playbook_insights = await self._analyze_playbook_values(agent_id)
        anomalies = await self._analyze_execution_anomalies(agent_id, days)
        collab_patterns = await self._analyze_collaboration_patterns(agent_id, days)

        evidence_count = len(playbook_insights) + len(anomalies) + len(collab_patterns)
        if evidence_count == 0:
            logger.info("Soul 演化: agent=%s 无足够证据", agent_id)
            return []

        # LLM 综合分析
        suggestions = await self._llm_synthesize_suggestions(
            agent_id, agent_config, playbook_insights, anomalies, collab_patterns,
        )

        # 持久化到数据库
        now = datetime.now().isoformat()
        saved = []
        async with aiosqlite.connect(self.db_path) as db:
            for s in suggestions:
                sid = uuid.uuid4().hex[:12]
                await db.execute(
                    """INSERT INTO soul_suggestions
                       (id, agent_id, suggestion_type, target_field,
                        current_value, suggested_value, reasoning,
                        evidence, confidence, status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
                    (
                        sid, agent_id, s.get("type", "belief_add"),
                        s.get("target_field", ""),
                        s.get("current_value", ""),
                        s.get("suggested_value", ""),
                        s.get("reasoning", ""),
                        json.dumps(s.get("evidence", []), ensure_ascii=False),
                        s.get("confidence", 0.5),
                        now,
                    ),
                )
                s["id"] = sid
                s["status"] = "pending"
                s["created_at"] = now
                saved.append(s)
            await db.commit()

        logger.info("Soul 演化: agent=%s 生成 %d 条建议", agent_id, len(saved))
        return saved

    # ── 证据收集 ──────────────────────────────────────────

    async def _analyze_playbook_values(self, agent_id: str) -> list[dict]:
        """从 Playbook 高置信规则中提取行为价值观模式。"""
        insights = []
        try:
            async with aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    """SELECT rule, confidence, applied_count, success_count
                       FROM playbook
                       WHERE agent_id = ? AND status = 'active'
                         AND confidence >= 0.7 AND applied_count >= 3
                       ORDER BY confidence DESC LIMIT 10""",
                    (agent_id,),
                )
                rows = await cursor.fetchall()
                for r in rows:
                    insights.append({
                        "source": "playbook",
                        "rule": r[0],
                        "confidence": r[1],
                        "applied": r[2],
                        "success": r[3],
                    })
        except Exception as e:
            logger.warning("Playbook 分析失败: %s", e)
        return insights

    async def _analyze_execution_anomalies(self, agent_id: str, days: int) -> list[dict]:
        """检测执行异常模式（如频繁 retry、质量波动大）。"""
        anomalies = []
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()
        try:
            async with aiosqlite.connect(self.db_path) as db:
                # 检查 skill_records 表是否存在
                cursor = await db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='skill_records'"
                )
                if not await cursor.fetchone():
                    return anomalies

                # 查找质量分波动大的技能
                cursor = await db.execute(
                    """SELECT skill_id,
                              AVG(quality_score) as avg_score,
                              MIN(quality_score) as min_score,
                              MAX(quality_score) as max_score,
                              COUNT(*) as cnt
                       FROM skill_records
                       WHERE agent_id = ? AND created_at >= ?
                       GROUP BY skill_id
                       HAVING cnt >= 5""",
                    (agent_id, cutoff),
                )
                for row in await cursor.fetchall():
                    spread = row[3] - row[2]  # max - min
                    if spread > 5.0:  # 分差超过5分
                        anomalies.append({
                            "source": "quality_variance",
                            "skill_id": row[0],
                            "avg_score": round(row[1], 2),
                            "spread": round(spread, 2),
                            "count": row[4],
                        })

                # 查找频繁低分的模式
                cursor = await db.execute(
                    """SELECT skill_id, COUNT(*) as low_cnt
                       FROM skill_records
                       WHERE agent_id = ? AND created_at >= ?
                         AND quality_score < 5.0
                       GROUP BY skill_id
                       HAVING low_cnt >= 3""",
                    (agent_id, cutoff),
                )
                for row in await cursor.fetchall():
                    anomalies.append({
                        "source": "frequent_low_quality",
                        "skill_id": row[0],
                        "low_count": row[1],
                    })
        except Exception as e:
            logger.warning("执行异常分析失败: %s", e)
        return anomalies

    async def _analyze_collaboration_patterns(self, agent_id: str, days: int) -> list[dict]:
        """分析协作模式（从 mission_traces 中提取）。"""
        patterns = []
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()
        try:
            async with aiosqlite.connect(self.db_path) as db:
                # 检查 mission_traces 表是否存在
                cursor = await db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='mission_traces'"
                )
                if not await cursor.fetchone():
                    return patterns

                # 查看该 Agent 最常与哪些 Agent 在同一 mission 中协作
                cursor = await db.execute(
                    """SELECT t2.agent_id as collaborator, COUNT(DISTINCT t1.mission_id) as collab_count
                       FROM mission_traces t1
                       JOIN mission_traces t2 ON t1.mission_id = t2.mission_id
                       WHERE t1.agent_id = ? AND t2.agent_id != ?
                         AND t1.timestamp >= ?
                         AND t1.event_type = 'step' AND t2.event_type = 'step'
                       GROUP BY t2.agent_id
                       HAVING collab_count >= 2
                       ORDER BY collab_count DESC LIMIT 5""",
                    (agent_id, agent_id, cutoff),
                )
                for row in await cursor.fetchall():
                    patterns.append({
                        "source": "collaboration",
                        "collaborator": row[0],
                        "count": row[1],
                    })
        except Exception as e:
            logger.warning("协作模式分析失败: %s", e)
        return patterns

    # ── LLM 综合 ──────────────────────────────────────────

    async def _llm_synthesize_suggestions(
        self,
        agent_id: str,
        agent_config: "AgentConfig",
        playbook_insights: list[dict],
        anomalies: list[dict],
        collab_patterns: list[dict],
    ) -> list[dict]:
        """调用 LLM 综合所有证据，生成 Soul 调整建议。"""
        # 当前 Soul 快照
        soul = agent_config.soul or {}
        current_beliefs = soul.get("beliefs", [])
        current_vibe = soul.get("vibe", "")
        current_boundaries = soul.get("boundaries", [])

        evidence_text = json.dumps({
            "playbook_insights": playbook_insights,
            "execution_anomalies": anomalies,
            "collaboration_patterns": collab_patterns,
        }, ensure_ascii=False, indent=2)

        current_soul_text = json.dumps({
            "essence": soul.get("essence", ""),
            "beliefs": current_beliefs,
            "vibe": current_vibe,
            "boundaries": current_boundaries,
        }, ensure_ascii=False, indent=2)

        prompt = f"""你是 Agent 人格演化专家。基于以下运行数据证据，为 Agent "{agent_id}" 的 Soul 提出改进建议。

## 当前 Soul
{current_soul_text}

## 运行数据证据
{evidence_text}

## 建议类型
1. **belief_add** — 从高置信度的行为模式中提炼新信念
2. **belief_modify** — 基于执行数据调整现有信念
3. **vibe_adjust** — 基于质量/协作模式调整气质风格
4. **boundary_add** — 基于频繁失败或异常模式新增边界

## 原则
- 保守改动：只建议有充分数据支撑的变化
- 最多 3 条建议
- 每条建议需要清晰的推理依据
- confidence 范围 0.4-0.9

## 输出格式（严格JSON数组）
[
  {{
    "type": "belief_add",
    "target_field": "soul.beliefs",
    "current_value": "",
    "suggested_value": "新信念表述",
    "reasoning": "为什么建议这个变化",
    "evidence": ["evidence_summary_1"],
    "confidence": 0.7
  }}
]

只输出JSON，不要其他文字。如果证据不足，输出空数组 []。"""

        try:
            response = await self.llm.chat(
                model_alias="haiku",
                system="你是Agent人格演化专家。严格输出JSON格式。",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=1500,
                temperature=0.3,
                agent_id="_soul_evolution",
            )

            text = response.content.strip()
            start = text.find("[")
            end = text.rfind("]")
            if start >= 0 and end > start:
                text = text[start:end + 1]
            return json.loads(text)
        except Exception as e:
            logger.warning("Soul 演化 LLM 综合失败: %s", e)
            return []

    # ── 建议管理 ──────────────────────────────────────────

    async def accept_suggestion(
        self,
        suggestion_id: str,
        modification: str | None = None,
    ) -> bool:
        """采纳一条建议（可附修改说明）。"""
        await self.init()
        now = datetime.now().isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            if modification:
                await db.execute(
                    """UPDATE soul_suggestions
                       SET status = 'modified', resolved_at = ?,
                           suggested_value = ?
                       WHERE id = ?""",
                    (now, modification, suggestion_id),
                )
            else:
                await db.execute(
                    """UPDATE soul_suggestions
                       SET status = 'accepted', resolved_at = ?
                       WHERE id = ?""",
                    (now, suggestion_id),
                )
            await db.commit()
        return True

    async def ignore_suggestion(self, suggestion_id: str) -> bool:
        """忽略一条建议。"""
        await self.init()
        now = datetime.now().isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE soul_suggestions SET status = 'ignored', resolved_at = ? WHERE id = ?",
                (now, suggestion_id),
            )
            await db.commit()
        return True

    async def get_pending_suggestions(
        self, agent_id: str | None = None,
    ) -> list[dict]:
        """获取待处理的建议。"""
        await self.init()
        org_and = "AND org_id = ?" if self.org_id else ""
        org_params = (self.org_id,) if self.org_id else ()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if agent_id:
                cursor = await db.execute(
                    f"""SELECT * FROM soul_suggestions
                       WHERE agent_id = ? AND status = 'pending' {org_and}
                       ORDER BY confidence DESC, created_at DESC""",
                    (agent_id, *org_params),
                )
            else:
                cursor = await db.execute(
                    f"""SELECT * FROM soul_suggestions
                       WHERE status = 'pending' {org_and}
                       ORDER BY confidence DESC, created_at DESC""",
                    org_params,
                )
            return [dict(r) for r in await cursor.fetchall()]

    async def get_suggestion_history(
        self,
        agent_id: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """获取建议历史（含已处理的）。"""
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if agent_id:
                cursor = await db.execute(
                    """SELECT * FROM soul_suggestions
                       WHERE agent_id = ?
                       ORDER BY created_at DESC LIMIT ?""",
                    (agent_id, limit),
                )
            else:
                cursor = await db.execute(
                    """SELECT * FROM soul_suggestions
                       ORDER BY created_at DESC LIMIT ?""",
                    (limit,),
                )
            return [dict(r) for r in await cursor.fetchall()]
