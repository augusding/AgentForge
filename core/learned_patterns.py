"""
AgentForge V7.2 -- 学习模式存储 (Learned Patterns Store)

存储和检索用户使用中沉淀的行为模式:
    - query_mapping: "收入明细" → daily-revenue-check
    - param_preference: 报表格式=excel, 时间范围=yesterday
    - sequence: [daily-revenue-check, revenue-anomaly-analysis]

设计原则:
    - 每次用户做出选择（选工作流、确认参数），自动学习
    - 查询时按 (user_id, position_id, pattern_key) 精确匹配
    - confidence 随使用次数递增
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Any

import aiosqlite

logger = logging.getLogger(__name__)

CREATE_LEARNED_PATTERNS_SQL = """
CREATE TABLE IF NOT EXISTS learned_patterns (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    org_id TEXT DEFAULT '',
    pattern_type TEXT NOT NULL,
    pattern_key TEXT NOT NULL,
    mapped_value TEXT NOT NULL,
    confidence REAL DEFAULT 0.5,
    usage_count INTEGER DEFAULT 1,
    last_used_at TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""

CREATE_LEARNED_PATTERNS_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_lp_user_pos ON learned_patterns(user_id, position_id)",
    "CREATE INDEX IF NOT EXISTS idx_lp_key ON learned_patterns(pattern_key)",
    "CREATE INDEX IF NOT EXISTS idx_lp_type ON learned_patterns(pattern_type)",
]


class LearnedPatternsStore:
    """学习模式存储 -- 基于 SQLite"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._initialized = False

    async def init(self) -> None:
        """初始化数据库表"""
        if self._initialized:
            return
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(CREATE_LEARNED_PATTERNS_SQL)
            for idx_sql in CREATE_LEARNED_PATTERNS_INDEX_SQL:
                await db.execute(idx_sql)
            await db.commit()
        self._initialized = True
        logger.info("LearnedPatternsStore 初始化完成: %s", self.db_path)

    async def record_mapping(
        self,
        user_id: str,
        position_id: str,
        pattern_key: str,
        mapped_workflow_id: str,
        default_params: dict | None = None,
        keywords: list[str] | None = None,
        org_id: str = "",
    ) -> None:
        """
        记录一次用户选择（学习映射）。

        如果已存在相同的 (user_id, position_id, pattern_key) 映射，
        则更新 usage_count 和 confidence。
        """
        await self.init()
        now = datetime.utcnow().isoformat()

        mapped_value = json.dumps({
            "mapped_workflow_id": mapped_workflow_id,
            "default_params": default_params or {},
            "keywords": keywords or [],
        }, ensure_ascii=False)

        async with aiosqlite.connect(self.db_path) as db:
            # 查找是否已有映射
            cursor = await db.execute(
                """SELECT id, usage_count, confidence FROM learned_patterns
                   WHERE user_id = ? AND position_id = ? AND pattern_key = ?
                   AND org_id = ? AND pattern_type = 'query_mapping'""",
                (user_id, position_id, pattern_key, org_id),
            )
            row = await cursor.fetchone()

            if row:
                # 更新已有映射
                old_id, old_count, old_conf = row
                new_count = old_count + 1
                # confidence 随使用次数递增，上限 0.98
                new_conf = min(0.5 + 0.1 * new_count, 0.98)
                await db.execute(
                    """UPDATE learned_patterns
                       SET mapped_value = ?, usage_count = ?, confidence = ?,
                           last_used_at = ?
                       WHERE id = ?""",
                    (mapped_value, new_count, new_conf, now, old_id),
                )
            else:
                # 新建映射
                await db.execute(
                    """INSERT INTO learned_patterns
                       (id, user_id, position_id, org_id, pattern_type,
                        pattern_key, mapped_value, confidence, usage_count,
                        last_used_at, created_at)
                       VALUES (?, ?, ?, ?, 'query_mapping', ?, ?, 0.6, 1, ?, ?)""",
                    (str(uuid.uuid4()), user_id, position_id, org_id,
                     pattern_key, mapped_value, now, now),
                )
            await db.commit()

        logger.info(
            "学习映射: user=%s pos=%s '%s' → %s",
            user_id, position_id, pattern_key, mapped_workflow_id,
        )

    async def record_param_preference(
        self,
        user_id: str,
        position_id: str,
        param_key: str,
        param_value: Any,
        org_id: str = "",
    ) -> None:
        """记录用户的参数偏好"""
        await self.init()
        now = datetime.utcnow().isoformat()

        mapped_value = json.dumps({"value": param_value}, ensure_ascii=False)

        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """SELECT id, usage_count FROM learned_patterns
                   WHERE user_id = ? AND position_id = ? AND pattern_key = ?
                   AND org_id = ? AND pattern_type = 'param_preference'""",
                (user_id, position_id, param_key, org_id),
            )
            row = await cursor.fetchone()

            if row:
                await db.execute(
                    """UPDATE learned_patterns
                       SET mapped_value = ?, usage_count = usage_count + 1,
                           last_used_at = ?
                       WHERE id = ?""",
                    (mapped_value, now, row[0]),
                )
            else:
                await db.execute(
                    """INSERT INTO learned_patterns
                       (id, user_id, position_id, org_id, pattern_type,
                        pattern_key, mapped_value, confidence, usage_count,
                        last_used_at, created_at)
                       VALUES (?, ?, ?, ?, 'param_preference', ?, ?, 0.7, 1, ?, ?)""",
                    (str(uuid.uuid4()), user_id, position_id, org_id,
                     param_key, mapped_value, now, now),
                )
            await db.commit()

    async def decay_confidence(
        self,
        user_id: str,
        position_id: str,
        pattern_key: str,
        org_id: str = "",
        decay_amount: float = 0.15,
    ) -> bool:
        """
        负反馈：衰减匹配到的 pattern 的置信度。

        触发场景：
        - 用户对 AI 回复点了👎
        - 用户在意图路由命中后重新提问（隐性否定）
        - 用户手动选择了不同的工作流（修正映射）

        如果衰减后 confidence < 0.3，自动删除该 pattern。
        """
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """SELECT id, confidence FROM learned_patterns
                   WHERE user_id = ? AND position_id = ? AND org_id = ?
                   AND pattern_type = 'query_mapping' AND pattern_key = ?""",
                (user_id, position_id, org_id, pattern_key),
            )
            row = await cursor.fetchone()
            if not row:
                return False

            old_id, old_conf = row
            new_conf = max(old_conf - decay_amount, 0.0)

            if new_conf < 0.3:
                await db.execute("DELETE FROM learned_patterns WHERE id = ?", (old_id,))
                logger.info("学习映射删除(置信过低): user=%s key='%s' conf=%.2f→%.2f",
                            user_id, pattern_key, old_conf, new_conf)
            else:
                await db.execute(
                    "UPDATE learned_patterns SET confidence = ? WHERE id = ?",
                    (new_conf, old_id),
                )
                logger.info("学习映射衰减: user=%s key='%s' conf=%.2f→%.2f",
                            user_id, pattern_key, old_conf, new_conf)
            await db.commit()
            return True

    async def boost_confidence(
        self,
        user_id: str,
        position_id: str,
        pattern_key: str,
        org_id: str = "",
        boost_amount: float = 0.1,
    ) -> bool:
        """
        正反馈：提升匹配到的 pattern 的置信度。

        触发场景：
        - 用户对 AI 回复点了👍
        - 用户采纳了意图路由的建议（执行了匹配的工作流）

        置信度上限 0.98。
        """
        await self.init()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """SELECT id, confidence FROM learned_patterns
                   WHERE user_id = ? AND position_id = ? AND org_id = ?
                   AND pattern_type = 'query_mapping' AND pattern_key = ?""",
                (user_id, position_id, org_id, pattern_key),
            )
            row = await cursor.fetchone()
            if not row:
                return False

            old_id, old_conf = row
            new_conf = min(old_conf + boost_amount, 0.98)

            await db.execute(
                "UPDATE learned_patterns SET confidence = ? WHERE id = ?",
                (new_conf, old_id),
            )
            await db.commit()
            logger.info("学习映射增强: user=%s key='%s' conf=%.2f->%.2f",
                        user_id, pattern_key, old_conf, new_conf)
            return True

    async def decay_by_session(
        self,
        user_id: str,
        position_id: str,
        org_id: str = "",
        previous_query: str = "",
        decay_amount: float = 0.10,
    ) -> bool:
        """
        隐性否定：用户在同一会话中改述/重试时，衰减上一次命中的 pattern。

        比 decay_confidence 衰减幅度更小（0.10 vs 0.15），因为改述不一定是否定。
        """
        if not previous_query:
            return False
        return await self.decay_confidence(
            user_id=user_id,
            position_id=position_id,
            pattern_key=previous_query[:100],
            org_id=org_id,
            decay_amount=decay_amount,
        )

    async def find_matching_pattern(
        self,
        user_id: str,
        position_id: str,
        query: str,
        org_id: str = "",
    ) -> dict | None:
        """
        查找与用户消息匹配的历史映射。

        匹配策略:
        1. 精确匹配 pattern_key
        2. pattern_key 包含在 query 中
        3. query 包含在 pattern_key 中
        """
        await self.init()

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row

            # 策略1: 精确匹配
            cursor = await db.execute(
                """SELECT * FROM learned_patterns
                   WHERE user_id = ? AND position_id = ? AND org_id = ?
                   AND pattern_type = 'query_mapping' AND pattern_key = ?
                   ORDER BY confidence DESC LIMIT 1""",
                (user_id, position_id, org_id, query),
            )
            row = await cursor.fetchone()
            if row:
                return self._row_to_pattern(row)

            # 策略2: 模糊匹配 — 获取该用户的所有映射，做子串匹配
            cursor = await db.execute(
                """SELECT * FROM learned_patterns
                   WHERE user_id = ? AND position_id = ? AND org_id = ?
                   AND pattern_type = 'query_mapping'
                   ORDER BY confidence DESC""",
                (user_id, position_id, org_id),
            )
            rows = await cursor.fetchall()

            best_match = None
            best_score = 0.0
            for r in rows:
                pk = r["pattern_key"]
                score = 0.0
                if pk in query:
                    score = len(pk) / len(query) * r["confidence"]
                elif query in pk:
                    score = len(query) / len(pk) * r["confidence"] * 0.8
                if score > best_score and score >= 0.4:
                    best_score = score
                    best_match = r

            if best_match:
                result = self._row_to_pattern(best_match)
                result["confidence"] = best_score
                return result

        return None

    async def get_param_preferences(
        self,
        user_id: str,
        position_id: str,
        org_id: str = "",
    ) -> dict:
        """获取用户的所有参数偏好"""
        await self.init()

        prefs: dict[str, Any] = {}
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT pattern_key, mapped_value FROM learned_patterns
                   WHERE user_id = ? AND position_id = ? AND org_id = ?
                   AND pattern_type = 'param_preference'""",
                (user_id, position_id, org_id),
            )
            async for row in cursor:
                try:
                    val = json.loads(row["mapped_value"])
                    prefs[row["pattern_key"]] = val.get("value")
                except (json.JSONDecodeError, KeyError):
                    pass

            # 合并 user_patterns 表中凝练出的偏好（PatternEngine 产出）
            try:
                cursor2 = await db.execute(
                    """SELECT pattern_key, pattern_value FROM user_patterns
                       WHERE user_id = ? AND position_id = ?
                       AND pattern_type = 'default' AND confidence >= 0.6""",
                    (user_id, position_id),
                )
                async for row2 in cursor2:
                    key = row2["pattern_key"]
                    if key not in prefs:  # learned_patterns 优先
                        try:
                            val2 = json.loads(row2["pattern_value"])
                            prefs[key] = val2.get("value", val2) if isinstance(val2, dict) else val2
                        except (json.JSONDecodeError, KeyError):
                            pass
            except Exception:
                pass  # user_patterns 表可能不存在
        return prefs

    def _row_to_pattern(self, row: Any) -> dict:
        """将数据库行转为 dict"""
        try:
            mapped = json.loads(row["mapped_value"])
        except (json.JSONDecodeError, TypeError):
            mapped = {}

        return {
            "id": row["id"],
            "pattern_key": row["pattern_key"],
            "mapped_workflow_id": mapped.get("mapped_workflow_id", ""),
            "default_params": mapped.get("default_params", {}),
            "keywords": mapped.get("keywords", []),
            "confidence": row["confidence"],
            "usage_count": row["usage_count"],
        }
