"""
AgentForge V7.4 -- 意图路由器 (Intent Router)

在 LLM 之前对用户消息进行工作流匹配。

处理链路:
    用户消息 → learned_patterns → 工作流关键词匹配 → freeform
    路由结果 → confirm_execute / pick_workflow / ask_params / freeform

设计原则:
    - 工作流匹配: 基于 quick_workflows 的 keywords + 名称，确定性高
    - 意图理解: 交给 LLM（不做关键词枚举式意图分类）
    - 工具选择: 交给 LLM（不做 regex 检测强制工具调用）
    - 参数提取: 保留时间参数提取（结构化数据，非语义判断）
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.workstation import PositionTemplate, QuickWorkflow
    from core.learned_patterns import LearnedPatternsStore

logger = logging.getLogger(__name__)

# ── 意图类型（保留常量用于兼容，LLM 自行判断不再依赖关键词分类）──

INTENT_EXECUTE = "execute"
INTENT_QUERY = "query"
INTENT_CONSULT = "consult"
INTENT_CREATE = "create"
INTENT_CHAT = "chat"

# 时间参数提取模式（结构化数据提取，非语义判断，保留）
_TIME_PATTERNS: list[tuple[str, str]] = [
    (r"今[天日]", "today"),
    (r"昨[天日]", "yesterday"),
    (r"前天", "day_before_yesterday"),
    (r"本周", "this_week"),
    (r"上周", "last_week"),
    (r"本月", "this_month"),
    (r"上[个]?月", "last_month"),
    (r"(\d{4}[-/]\d{1,2}[-/]\d{1,2})", "absolute"),  # 2026-03-12
]


# ── 路由结果 ──────────────────────────────────────────────

@dataclass
class IntentResult:
    """意图路由结果"""
    intent_type: str = INTENT_CHAT         # execute / query / consult / create / chat
    confidence: float = 0.0                # 0.0 ~ 1.0
    matched_workflow: QuickWorkflow | None = None   # 匹配到的工作流
    candidates: list[Any] = field(default_factory=list)  # 候选工作流列表
    extracted_params: dict = field(default_factory=dict)  # 从消息中提取的参数
    response_strategy: str = "freeform"    # confirm_execute / pick_workflow / ask_params / freeform
    matched_keywords: list[str] = field(default_factory=list)  # 命中的关键词
    knowledge_refs: list[str] = field(default_factory=list)    # 应加载的知识
    @property
    def has_route(self) -> bool:
        """是否有明确路由（非 freeform）"""
        return self.response_strategy != "freeform"


class IntentRouter:
    """
    意图路由器 -- 在 LLM 之前识别用户意图并匹配工作流。

    使用方式:
        router = IntentRouter(position_template, learned_store)
        result = await router.resolve(message, user_id)
    """

    def __init__(
        self,
        position: "PositionTemplate",
        learned_store: "LearnedPatternsStore | None" = None,
    ):
        self.position = position
        self.learned_store = learned_store

        # 工作流关键词索引 (quick_workflows 已移除, 索引为空)
        self._workflow_index: dict[str, list] = {}

    async def resolve(
        self,
        message: str,
        user_id: str = "",
        org_id: str = "",
    ) -> IntentResult:
        """
        解析用户消息，返回意图路由结果。

        三步走: learned_patterns → 规则匹配 → LLM兜底(未来)
        """
        if not message or not message.strip():
            return IntentResult()

        message = message.strip()

        # Step 1: 查 learned_patterns（最高优先级，历史学习的映射）
        if self.learned_store and user_id:
            learned_result = await self._match_learned_patterns(
                message, user_id, org_id,
            )
            if learned_result and learned_result.confidence >= 0.8:
                logger.info(
                    "意图路由[learned]: message=%s → workflow=%s confidence=%.2f",
                    message[:30], learned_result.matched_workflow.id if learned_result.matched_workflow else "none",
                    learned_result.confidence,
                )
                return learned_result

        # Step 2: 工作流关键词匹配
        rule_result = self._match_by_rules(message)
        if rule_result.confidence >= 0.5:
            logger.info(
                "意图路由[rules]: message=%s → strategy=%s confidence=%.2f candidates=%d",
                message[:30], rule_result.response_strategy, rule_result.confidence,
                len(rule_result.candidates),
            )
            return rule_result

        # Step 3: 无匹配 → freeform（让 LLM 自主判断）
        logger.info("意图路由[freeform]: message=%s", message[:30])
        return IntentResult(confidence=0.3)

    def _match_by_rules(self, message: str) -> IntentResult:
        """工作流关键词匹配：基于 quick_workflows 的 keywords + 名称"""
        result = IntentResult()

        # 1. 提取时间参数
        result.extracted_params = self._extract_params(message)

        # 3. 在工作流索引中查找匹配
        matched_workflows: dict[str, tuple["QuickWorkflow", float]] = {}  # wf_id → (wf, score)

        message_tokens = _tokenize_chinese(message)

        for token in message_tokens:
            # 精确匹配工作流 keywords
            if token in self._workflow_index:
                for wf in self._workflow_index[token]:
                    if wf.id not in matched_workflows:
                        matched_workflows[wf.id] = (wf, 0.0)
                    # keywords 命中权重更高
                    is_keyword = token in wf.keywords
                    score_delta = 0.3 if is_keyword else 0.15
                    old_score = matched_workflows[wf.id][1]
                    matched_workflows[wf.id] = (wf, min(old_score + score_delta, 1.0))
                    result.matched_keywords.append(token)

        # 4. 根据匹配结果决定策略
        if not matched_workflows:
            return result

        # 按得分排序
        sorted_matches = sorted(
            matched_workflows.values(), key=lambda x: x[1], reverse=True,
        )

        if len(sorted_matches) == 1 and sorted_matches[0][1] >= 0.3:
            # 唯一高分匹配
            wf, score = sorted_matches[0]
            result.matched_workflow = wf
            result.confidence = min(score + 0.3, 0.95)  # 单一匹配加分
            result.candidates = [wf]

            # 检查参数是否完整
            if wf.default_params:
                missing = self._check_missing_params(wf, result.extracted_params)
                if missing:
                    result.response_strategy = "ask_params"
                else:
                    result.response_strategy = "confirm_execute"
            else:
                result.response_strategy = "confirm_execute"

        elif len(sorted_matches) > 1:
            # 多个候选
            result.candidates = [wf for wf, _ in sorted_matches[:5]]
            result.confidence = sorted_matches[0][1]
            result.response_strategy = "pick_workflow"

        return result

    async def _match_learned_patterns(
        self,
        message: str,
        user_id: str,
        org_id: str,
    ) -> IntentResult | None:
        """从 learned_patterns 中查找历史映射"""
        if not self.learned_store:
            return None

        pattern = await self.learned_store.find_matching_pattern(
            user_id=user_id,
            position_id=self.position.position_id,
            query=message,
            org_id=org_id,
        )
        if not pattern:
            return None

        # 找到对应的工作流 (quick_workflows 已移除, 跳过匹配)
        matched_wf = None
        if not matched_wf:
            return None

        # 合并学习到的默认参数 + 消息中提取的参数
        params = dict(pattern.get("default_params", {}))
        params.update(self._extract_params(message))

        return IntentResult(
            intent_type=INTENT_EXECUTE,
            confidence=pattern.get("confidence", 0.9),
            matched_workflow=matched_wf,
            candidates=[matched_wf],
            extracted_params=params,
            response_strategy="confirm_execute",
            matched_keywords=pattern.get("keywords", []),
        )

    def _extract_params(self, message: str) -> dict:
        """从消息中提取参数（时间、数量等）"""
        params: dict[str, Any] = {}

        # 提取时间参数
        for pattern, value in _TIME_PATTERNS:
            match = re.search(pattern, message)
            if match:
                if value == "absolute":
                    params["date"] = match.group(1)
                else:
                    params["date"] = value
                break

        # 提取 "全部/所有" 类范围词
        if re.search(r"全[部渠道]|所有", message):
            params["scope"] = "all"

        return params

    def _check_missing_params(self, wf: "QuickWorkflow", extracted: dict) -> list[str]:
        """检查工作流必要参数是否缺失"""
        missing = []
        for key, default_val in wf.default_params.items():
            if key not in extracted and default_val is None:
                missing.append(key)
        return missing



# ── 辅助函数 ──────────────────────────────────────────────

def _tokenize_chinese(text: str) -> list[str]:
    """简单的中文分词：按标点分割 + 滑动窗口提取2~4字词"""
    if not text:
        return []

    # 去除标点和空白
    clean = re.sub(r"[^\u4e00-\u9fff\w]", " ", text)
    segments = clean.split()

    tokens: list[str] = []
    for seg in segments:
        tokens.append(seg)
        # 滑动窗口提取 n-gram (2~4)
        for n in range(2, min(5, len(seg) + 1)):
            for i in range(len(seg) - n + 1):
                tokens.append(seg[i:i + n])

    return list(set(tokens))


# ── 响应生成器 ──────────────────────────────────────────────

class IntentResponseBuilder:
    """
    根据 IntentResult 生成响应消息。

    用于：
    - confirm_execute: 生成确认执行卡片
    - pick_workflow: 生成选择列表
    - ask_params: 生成参数确认表单
    """

    @staticmethod
    def build_confirm_message(result: IntentResult, position_name: str = "") -> str:
        """生成确认执行消息"""
        wf = result.matched_workflow
        if not wf:
            return ""

        lines = [f"为您执行【{wf.name}】"]

        # 展示参数
        params = dict(wf.default_params)
        params.update(result.extracted_params)
        if params:
            lines.append("")
            lines.append("已自动填入:")
            for key, val in params.items():
                display_val = _format_param_value(val)
                lines.append(f"  - {key}: {display_val}")

        lines.append("")
        lines.append("直接执行？还是要调整参数？")
        return "\n".join(lines)

    @staticmethod
    def build_pick_message(result: IntentResult, original_msg: str = "") -> str:
        """生成多选列表消息"""
        lines = []
        if original_msg:
            lines.append(f"关于「{original_msg[:20]}」，你想执行哪个？")
        else:
            lines.append("找到以下相关工作流：")
        lines.append("")

        for i, wf in enumerate(result.candidates[:5], 1):
            lines.append(f"  {i}. {wf.name} -- {wf.description}")

        lines.append("")
        lines.append("选择后我会记住，下次直接执行。")
        return "\n".join(lines)

    @staticmethod
    def build_params_message(result: IntentResult) -> str:
        """生成参数确认消息"""
        wf = result.matched_workflow
        if not wf:
            return ""

        lines = [f"为您准备【{wf.name}】，请确认："]
        lines.append("")

        all_params = dict(wf.default_params)
        all_params.update(result.extracted_params)
        for key, val in all_params.items():
            if key in result.extracted_params:
                lines.append(f"  - {key}: {_format_param_value(val)} (已识别)")
            elif val is not None:
                lines.append(f"  - {key}: {_format_param_value(val)} (默认)")
            else:
                lines.append(f"  - {key}: ? (需要填写)")

        return "\n".join(lines)


def _format_param_value(val: Any) -> str:
    """格式化参数值的显示"""
    if val == "today":
        return "今天"
    elif val == "yesterday":
        return "昨天"
    elif val == "this_week":
        return "本周"
    elif val == "last_week":
        return "上周"
    elif val == "this_month":
        return "本月"
    elif val == "last_month":
        return "上月"
    elif val == "all":
        return "全部"
    return str(val)
