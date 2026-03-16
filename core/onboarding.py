"""
AgentForge V7.2 -- 冷启动引导系统 (Onboarding)

管理用户在岗位上的引导阶段和引导消息生成。

三阶段:
    guided (0-5次)      → 主动展示选项 + "我会记住" 承诺
    transitional (5-20)  → 模糊时给选项，不再赘述
    proficient (20+)     → 高频操作直接确认执行
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import TYPE_CHECKING

import aiosqlite

if TYPE_CHECKING:
    from core.workstation import PositionTemplate

logger = logging.getLogger(__name__)

# ── 引导阶段 ──────────────────────────────────────────────

STAGE_GUIDED = "guided"            # 新手引导
STAGE_TRANSITIONAL = "transitional"  # 过渡期
STAGE_PROFICIENT = "proficient"      # 熟练期

# 阶段晋升阈值
THRESHOLD_TRANSITIONAL = 5
THRESHOLD_PROFICIENT = 20

CREATE_ONBOARDING_SQL = """
CREATE TABLE IF NOT EXISTS onboarding_state (
    user_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    org_id TEXT DEFAULT '',
    stage TEXT DEFAULT 'guided',
    total_interactions INTEGER DEFAULT 0,
    unique_workflows_used TEXT DEFAULT '[]',
    first_interaction_at TEXT,
    last_interaction_at TEXT,
    PRIMARY KEY (user_id, position_id, org_id)
)
"""


class OnboardingManager:
    """冷启动引导管理器"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._initialized = False

    async def init(self) -> None:
        """初始化数据库表"""
        if self._initialized:
            return
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(CREATE_ONBOARDING_SQL)
            await db.commit()
        self._initialized = True

    async def get_state(
        self,
        user_id: str,
        position_id: str,
        org_id: str = "",
    ) -> dict:
        """获取用户的引导状态"""
        await self.init()

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT * FROM onboarding_state
                   WHERE user_id = ? AND position_id = ? AND org_id = ?""",
                (user_id, position_id, org_id),
            )
            row = await cursor.fetchone()

        if row:
            return {
                "stage": row["stage"],
                "total_interactions": row["total_interactions"],
                "unique_workflows_used": json.loads(row["unique_workflows_used"] or "[]"),
                "first_interaction_at": row["first_interaction_at"],
                "last_interaction_at": row["last_interaction_at"],
            }

        # 首次使用
        return {
            "stage": STAGE_GUIDED,
            "total_interactions": 0,
            "unique_workflows_used": [],
            "first_interaction_at": None,
            "last_interaction_at": None,
        }

    async def record_interaction(
        self,
        user_id: str,
        position_id: str,
        org_id: str = "",
        workflow_id: str = "",
    ) -> dict:
        """
        记录一次交互并更新引导阶段。

        返回更新后的 state。
        """
        await self.init()
        now = datetime.utcnow().isoformat()

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT * FROM onboarding_state
                   WHERE user_id = ? AND position_id = ? AND org_id = ?""",
                (user_id, position_id, org_id),
            )
            row = await cursor.fetchone()

            if row:
                total = row["total_interactions"] + 1
                used_wfs = json.loads(row["unique_workflows_used"] or "[]")
                if workflow_id and workflow_id not in used_wfs:
                    used_wfs.append(workflow_id)

                # 计算新阶段
                stage = self._compute_stage(total, len(used_wfs))

                await db.execute(
                    """UPDATE onboarding_state
                       SET total_interactions = ?, unique_workflows_used = ?,
                           stage = ?, last_interaction_at = ?
                       WHERE user_id = ? AND position_id = ? AND org_id = ?""",
                    (total, json.dumps(used_wfs), stage, now,
                     user_id, position_id, org_id),
                )
            else:
                total = 1
                used_wfs = [workflow_id] if workflow_id else []
                stage = STAGE_GUIDED

                await db.execute(
                    """INSERT INTO onboarding_state
                       (user_id, position_id, org_id, stage,
                        total_interactions, unique_workflows_used,
                        first_interaction_at, last_interaction_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (user_id, position_id, org_id, stage,
                     total, json.dumps(used_wfs), now, now),
                )

            await db.commit()

        return {
            "stage": stage,
            "total_interactions": total,
            "unique_workflows_used": used_wfs,
        }

    def _compute_stage(self, total: int, unique_wf_count: int) -> str:
        """根据交互次数和使用的工作流数计算阶段"""
        if total >= THRESHOLD_PROFICIENT and unique_wf_count >= 3:
            return STAGE_PROFICIENT
        elif total >= THRESHOLD_TRANSITIONAL:
            return STAGE_TRANSITIONAL
        return STAGE_GUIDED

    def is_first_interaction(self, state: dict) -> bool:
        """是否是首次交互"""
        return state["total_interactions"] == 0


class OnboardingMessageBuilder:
    """引导消息生成器"""

    @staticmethod
    def build_welcome_message(position: "PositionTemplate") -> str:
        """生成首次使用的欢迎消息（阶段一：主动亮牌）"""
        lines = [f"你好，我是你的{position.display_name}AI助手。"]
        lines.append("")
        lines.append("你可以直接用自然语言描述需求，我会帮你高效完成。")
        lines.append("如需查看可用工作流，可以问我「有哪些工作流」。")
        lines.append("使用过程中我会逐渐记住你的习惯，越用越顺手。")

        return "\n".join(lines)

    @staticmethod
    def build_learning_feedback(
        pattern_key: str,
        workflow_name: str,
        extra: str = "",
    ) -> str:
        """生成学习反馈消息（"已记住"）"""
        msg = f"已记住: 你说「{pattern_key}」= 执行【{workflow_name}】"
        if extra:
            msg += f"，{extra}"
        msg += "。"
        return msg

    @staticmethod
    def should_show_learning_hint(stage: str) -> bool:
        """当前阶段是否应展示"我会记住"提示"""
        return stage in (STAGE_GUIDED, STAGE_TRANSITIONAL)

    @staticmethod
    def should_show_options(stage: str, confidence: float) -> bool:
        """当前阶段是否应展示选项列表"""
        if stage == STAGE_GUIDED:
            return True  # 新手期总是展示
        elif stage == STAGE_TRANSITIONAL:
            return confidence < 0.7  # 过渡期只在不确定时展示
        else:
            return confidence < 0.5  # 熟练期只在很不确定时展示
