"""
AgentForge V3 — Token 预算护栏

检查日 Token 消耗是否超限，返回预算检查结果。
- 超 warning 阈值 → 日志警告
- 超 downgrade 阈值 → 返回降级模型建议
- 超 hard_stop → 拒绝调用
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from core.models import ForgeConfig
from observability.token_tracker import TokenTracker

logger = logging.getLogger(__name__)


@dataclass
class BudgetCheckResult:
    """预算检查结果。"""
    allowed: bool           # 是否允许调用
    level: str              # "normal" | "warning" | "downgrade" | "blocked"
    usage_ratio: float      # 当前使用比例 (0-1)
    daily_used: int         # 今日已消耗 token 数
    daily_limit: int        # 日上限
    suggested_model: str    # 建议使用的模型（降级时有值）
    reason: str = ""


class BudgetGuard:
    """
    Token 预算护栏。

    用法:
        guard = BudgetGuard(forge_config, token_tracker)
        result = await guard.check()
        if not result.allowed:
            raise BudgetExhaustedError(result.reason)
        if result.suggested_model:
            model = result.suggested_model  # 降级
    """

    # 粗略换算: $1 ≈ 多少 token（基于 Claude Sonnet 均价 ~$6/M input+output 混合）
    USD_TO_TOKENS = 150_000  # $1 ≈ 150K tokens（保守估计）

    def __init__(self, forge_config: ForgeConfig, token_tracker: TokenTracker):
        self.config = forge_config
        self.tracker = token_tracker

        llm_budget = forge_config.llm.get("budget", {})
        gr_budget = forge_config.guardrails.get("budget", {})

        # 优先使用 guardrails 中的美元预算（前端 UI 设置），换算为 token
        daily_limit_usd = gr_budget.get("daily_limit_usd")
        if daily_limit_usd is not None and daily_limit_usd > 0:
            self.daily_limit: int = int(daily_limit_usd * self.USD_TO_TOKENS)
            logger.info("预算护栏: 使用 USD 预算 $%s → %d tokens", daily_limit_usd, self.daily_limit)
        else:
            self.daily_limit = llm_budget.get("daily_limit", 500_000)

        self.warning_threshold: float = (
            gr_budget.get("warning_threshold")
            or llm_budget.get("warning_threshold", 0.8)
        )
        self.downgrade_threshold: float = llm_budget.get("downgrade_threshold", 0.9)
        self.hard_stop: bool = llm_budget.get("hard_stop", True)

        routing = forge_config.llm.get("routing", {})
        self.fallback_model: str = routing.get("budget_fallback", "tier2")

    async def check(self, requested_model: str = "") -> BudgetCheckResult:
        """
        检查当前预算状态。

        Args:
            requested_model: 请求使用的模型别名（用于判断是否需要降级）

        Returns:
            BudgetCheckResult
        """
        daily_used = await self.tracker.get_daily_total()
        ratio = daily_used / self.daily_limit if self.daily_limit > 0 else 0.0

        # 正常范围
        if ratio < self.warning_threshold:
            return BudgetCheckResult(
                allowed=True,
                level="normal",
                usage_ratio=ratio,
                daily_used=daily_used,
                daily_limit=self.daily_limit,
                suggested_model="",
            )

        # 警告阈值
        if ratio < self.downgrade_threshold:
            logger.warning(
                "Token预算警告: 已使用 %d/%d (%.0f%%)，接近上限",
                daily_used, self.daily_limit, ratio * 100,
            )
            return BudgetCheckResult(
                allowed=True,
                level="warning",
                usage_ratio=ratio,
                daily_used=daily_used,
                daily_limit=self.daily_limit,
                suggested_model="",
                reason=f"已使用 {ratio:.0%}，接近日预算上限",
            )

        # 降级阈值
        if ratio < 1.0:
            suggested = self.fallback_model
            logger.warning(
                "Token预算降级: 已使用 %d/%d (%.0f%%)，建议切换到 %s",
                daily_used, self.daily_limit, ratio * 100, suggested,
            )
            return BudgetCheckResult(
                allowed=True,
                level="downgrade",
                usage_ratio=ratio,
                daily_used=daily_used,
                daily_limit=self.daily_limit,
                suggested_model=suggested,
                reason=f"已使用 {ratio:.0%}，建议降级到 {suggested}",
            )

        # 超限
        if self.hard_stop:
            logger.error(
                "Token预算耗尽: 已使用 %d/%d (%.0f%%)，拒绝调用",
                daily_used, self.daily_limit, ratio * 100,
            )
            return BudgetCheckResult(
                allowed=False,
                level="blocked",
                usage_ratio=ratio,
                daily_used=daily_used,
                daily_limit=self.daily_limit,
                suggested_model="",
                reason=f"日预算已耗尽 ({daily_used}/{self.daily_limit})，调用被拒绝",
            )

        # hard_stop=false 时仍允许但强制降级
        return BudgetCheckResult(
            allowed=True,
            level="downgrade",
            usage_ratio=ratio,
            daily_used=daily_used,
            daily_limit=self.daily_limit,
            suggested_model=self.fallback_model,
            reason=f"已超预算但 hard_stop=false，强制降级到 {self.fallback_model}",
        )
