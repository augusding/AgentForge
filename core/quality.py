"""
AgentForge V4 — 质量门控

三层质量评估:
- 规则层（零 Token）：空输出、长度不足、拒绝词、Token 超预算
- Skill 层（零 Token）：基于技能质量标准检查 must_have 关键指标
- LLM 层（仅复杂任务）：Haiku 打分 1-10，结合 Skill 质量标准评分
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

from core.models import QualityDecision, StepResult

if TYPE_CHECKING:
    from core.llm import ResilientLLMClient

logger = logging.getLogger(__name__)

# 拒绝词列表
REFUSAL_PHRASES = [
    "我无法",
    "对不起我不能",
    "我不能为您",
    "I cannot",
    "I'm sorry, I can't",
    "I'm unable to",
    "作为AI",
    "作为一个AI",
    "作为语言模型",
]

# 默认阈值
DEFAULT_MIN_LENGTH = 10          # 最小输出字符数
DEFAULT_MAX_STEP_TOKENS = 500_000  # 单步最大 Token 数（测试阶段放开限制）
DEFAULT_LLM_PASS_SCORE = 6      # LLM 评分通过线


class QualityGate:
    """
    质量门控。

    用法:
        gate = QualityGate(llm_client=llm, min_length=10, max_step_tokens=8000)
        decision = await gate.evaluate("分析销售趋势", step_result)
        if decision.decision == "pass":
            ...
    """

    def __init__(
        self,
        llm_client: "ResilientLLMClient | None" = None,
        min_length: int = DEFAULT_MIN_LENGTH,
        max_step_tokens: int = DEFAULT_MAX_STEP_TOKENS,
        llm_pass_score: int = DEFAULT_LLM_PASS_SCORE,
        enable_llm_scoring: bool = True,
    ):
        self.llm = llm_client
        self.min_length = min_length
        self.max_step_tokens = max_step_tokens
        self.llm_pass_score = llm_pass_score
        self.enable_llm_scoring = enable_llm_scoring

    # ── 主评估入口 ──────────────────────────────────────────

    async def evaluate(
        self,
        mission_goal: str,
        step_result: StepResult,
        use_llm: bool = False,
        skill_criteria: dict | None = None,
        use_reasoning: bool = False,
    ) -> QualityDecision:
        """
        评估单步执行结果的质量。

        Args:
            mission_goal: 任务目标描述
            step_result: 单步执行结果
            use_llm: 是否启用 LLM 评分（仅复杂任务需要）
            skill_criteria: V4 Skill 质量标准 {"must_have": [...], "nice_to_have": [...]}
            use_reasoning: 是否启用深度推理评估（仅 planner reflect 阶段使用）

        Returns:
            QualityDecision
        """
        # 1. 规则层评估（零 Token）
        rule_decision = self._rule_evaluate(step_result)
        if rule_decision.decision != "pass":
            logger.info(
                "规则质检: agent=%s decision=%s feedback='%s'",
                step_result.agent_id, rule_decision.decision, rule_decision.feedback,
            )
            return rule_decision

        # 2. V4 Skill 质量标准评估（零 Token）
        if skill_criteria:
            skill_decision = self._skill_criteria_evaluate(step_result, skill_criteria)
            if skill_decision.decision != "pass":
                logger.info(
                    "Skill 质检: agent=%s decision=%s feedback='%s'",
                    step_result.agent_id, skill_decision.decision, skill_decision.feedback,
                )
                return skill_decision

        # 3. LLM 层评估（可选，传入 skill_criteria 增强评分提示）
        if use_llm and self.enable_llm_scoring and self.llm:
            llm_decision = await self._llm_evaluate(
                mission_goal, step_result,
                skill_criteria=skill_criteria,
                use_reasoning=use_reasoning,
            )
            logger.info(
                "LLM 质检: agent=%s score=%s decision=%s",
                step_result.agent_id, llm_decision.score, llm_decision.decision,
            )
            return llm_decision

        # 规则通过，无需 LLM
        return QualityDecision(decision="pass", method="rule")

    # ── 规则层评估 ──────────────────────────────────────────

    def _rule_evaluate(self, step_result: StepResult) -> QualityDecision:
        """
        规则层质量评估（零 Token 消耗）。

        检查:
        1. 输出为空 → retry
        2. 长度不足 → retry
        3. 含拒绝词 → retry
        4. 单步 Token 超预算 → abort
        """
        content = step_result.content.strip()

        # 1. 输出为空
        if not content:
            return QualityDecision(
                decision="retry",
                feedback="输出为空，请重新生成有实质内容的回答。",
                method="rule",
            )

        # 2. 长度不足
        if len(content) < self.min_length:
            return QualityDecision(
                decision="retry",
                feedback=f"输出过短（{len(content)}字），请提供更详细的回答。",
                method="rule",
            )

        # 3. 拒绝词检测
        refusal = self._detect_refusal(content)
        if refusal:
            return QualityDecision(
                decision="retry",
                feedback=f"检测到拒绝性回答（'{refusal}'），请调整角色设定并重新回答。",
                method="rule",
            )

        # 4. Token 超预算
        if step_result.tokens_used > self.max_step_tokens:
            return QualityDecision(
                decision="abort",
                feedback=f"单步 Token 超预算（{step_result.tokens_used}/{self.max_step_tokens}），中止执行。",
                method="rule",
            )

        # 全部通过
        return QualityDecision(decision="pass", method="rule")

    # ── V4 Skill 质量标准评估 ─────────────────────────────────

    @staticmethod
    def _skill_criteria_evaluate(
        step_result: StepResult,
        skill_criteria: dict,
    ) -> QualityDecision:
        """
        基于 Skill 定义的 must_have 标准做快速规则检查。

        检查逻辑: must_have 中的关键词/短语是否在输出中体现。
        这是一个轻量级启发式检查，不消耗 Token。
        只有明显缺失（一个都没命中）才触发 retry。
        """
        must_have = skill_criteria.get("must_have", [])
        if not must_have:
            return QualityDecision(decision="pass", method="skill_rule")

        content = step_result.content.strip().lower()
        if not content:
            return QualityDecision(decision="pass", method="skill_rule")

        # 检查 must_have 中每条标准的关键词是否在输出中有所体现
        # 提取每条标准中的关键词（取前6个字符作为关键词匹配）
        hits = 0
        missing: list[str] = []
        for criterion in must_have:
            # 将标准拆成关键词段
            keywords = _extract_criterion_keywords(criterion)
            if any(kw in content for kw in keywords):
                hits += 1
            else:
                missing.append(criterion)

        # 如果超过一半的 must_have 缺失，建议 retry
        if len(missing) > len(must_have) // 2:
            missing_text = "；".join(missing[:3])  # 最多显示3条
            return QualityDecision(
                decision="retry",
                feedback=f"输出缺少关键内容: {missing_text}。请补充。",
                method="skill_rule",
            )

        return QualityDecision(decision="pass", method="skill_rule")

    # ── LLM 层评估 ──────────────────────────────────────────

    async def _llm_evaluate(
        self,
        mission_goal: str,
        step_result: StepResult,
        skill_criteria: dict | None = None,
        use_reasoning: bool = False,
    ) -> QualityDecision:
        """
        LLM 层质量评估。

        默认使用 Haiku 快速打分。
        use_reasoning=True 时升级到 default 模型 + 深度推理（仅 planner reflect 阶段）。

        V4: 如果有 skill_criteria，将 must_have/nice_to_have 注入评分提示，
        让 LLM 基于技能专业标准打分而非通用质量。
        """
        summary = step_result.content[:500]

        # V4: 构建带 Skill 标准的评分提示
        system_prompt = (
            "你是质量评估专家。根据任务目标和执行结果打分。\n"
            "只输出一个JSON: {\"score\": <1-10>, \"feedback\": \"<简短反馈>\"}\n"
            "评分标准: 1-3差 4-5一般 6-7良好 8-10优秀"
        )
        if skill_criteria:
            must_have = skill_criteria.get("must_have", [])
            nice_to_have = skill_criteria.get("nice_to_have", [])
            criteria_lines = []
            if must_have:
                criteria_lines.append("必须包含: " + "；".join(must_have))
            if nice_to_have:
                criteria_lines.append("加分项: " + "；".join(nice_to_have))
            if criteria_lines:
                system_prompt += "\n\n专业质量标准:\n" + "\n".join(criteria_lines)

        # 深度推理模式：升级模型 + 启用 thinking_budget
        model_alias = "haiku"
        thinking_budget = 0
        if use_reasoning and self.llm and self.llm.supports_reasoning("default"):
            model_alias = "default"
            thinking_budget = 5000

        try:
            response = await self.llm.chat(
                model_alias=model_alias,
                system=system_prompt,
                messages=[{
                    "role": "user",
                    "content": f"目标: {mission_goal}\n结果: {summary}\n请评分:",
                }],
                max_tokens=100,
                temperature=0.1,
                agent_id="_quality_gate",
                thinking_budget=thinking_budget,
            )

            score, feedback = self._parse_score(response.content)

            if score is not None and score < self.llm_pass_score:
                return QualityDecision(
                    decision="retry",
                    score=score,
                    feedback=feedback or f"评分 {score}/10，低于通过线 {self.llm_pass_score}，请改进。",
                    method="llm",
                )

            return QualityDecision(
                decision="pass",
                score=score,
                feedback=feedback or "",
                method="llm",
            )

        except Exception as e:
            logger.warning("LLM 质检失败，降级为规则通过: %s", e)
            return QualityDecision(
                decision="pass",
                feedback=f"LLM 评分失败（{e}），规则已通过。",
                method="rule",
            )

    # ── 辅助方法 ────────────────────────────────────────────

    # ── V3.2: 经验规则提取 ──────────────────────────────────

    async def try_extract_playbook_rule(
        self,
        instruction: str,
        step_result: StepResult,
        score: float | None,
        feedback: str = "",
    ) -> None:
        """
        从质量评估结果中提取经验规则到 Playbook。

        条件: score >= 8（高质量）或 score < 4（明显失败）
        """
        if score is None or not self.llm:
            return

        try:
            if score >= 8:
                await self._extract_positive_rule(instruction, step_result)
            elif score < 4:
                await self._extract_negative_rule(instruction, step_result, feedback)
        except Exception as e:
            logger.warning("经验规则提取失败: %s", e)

    async def _extract_positive_rule(
        self, instruction: str, step_result: StepResult,
    ) -> None:
        """从高质量输出中提取正面规则。"""
        output_summary = step_result.content[:300]
        try:
            response = await self.llm.chat(
                model_alias="haiku",
                system=(
                    "你是经验提炼专家。分析以下高评分任务，判断是否有值得记录的方法论或技巧。\n"
                    "如果有，用一句话总结为一条可复用的规则（50字以内）。\n"
                    "如果只是常规完成没有特别之处，只回复 NONE"
                ),
                messages=[{
                    "role": "user",
                    "content": f"任务: {instruction[:200]}\n输出摘要: {output_summary}",
                }],
                max_tokens=100,
                temperature=0.2,
                agent_id="_quality_playbook",
            )
            rule_text = response.content.strip()
            if rule_text and rule_text.upper() != "NONE" and len(rule_text) > 5:
                from memory.playbook import PersonalPlaybook
                playbook = PersonalPlaybook(step_result.agent_id)
                await playbook.add_rule(
                    rule=rule_text,
                    context=instruction[:100],
                    evidence_mission_id=step_result.step_id,
                )
                logger.info(
                    "正面规则提取: agent=%s rule='%s'",
                    step_result.agent_id, rule_text[:60],
                )
        except Exception as e:
            logger.warning("正面规则提取失败: %s", e)

    async def _extract_negative_rule(
        self, instruction: str, step_result: StepResult, feedback: str,
    ) -> None:
        """从失败中提取避坑规则。"""
        output_summary = step_result.content[:200]
        try:
            response = await self.llm.chat(
                model_alias="haiku",
                system=(
                    "你是经验提炼专家。分析以下失败的任务，提炼一条简短的避坑规则（50字以内）。"
                ),
                messages=[{
                    "role": "user",
                    "content": (
                        f"任务: {instruction[:200]}\n"
                        f"输出: {output_summary}\n"
                        f"失败原因: {feedback[:200]}"
                    ),
                }],
                max_tokens=100,
                temperature=0.2,
                agent_id="_quality_playbook",
            )
            rule_text = response.content.strip()
            if rule_text and len(rule_text) > 5:
                from memory.playbook import PersonalPlaybook
                playbook = PersonalPlaybook(step_result.agent_id)
                await playbook.add_rule(
                    rule=f"[避坑] {rule_text}",
                    context=instruction[:100],
                    evidence_mission_id=step_result.step_id,
                )
                logger.info(
                    "避坑规则提取: agent=%s rule='%s'",
                    step_result.agent_id, rule_text[:60],
                )
        except Exception as e:
            logger.warning("避坑规则提取失败: %s", e)

    @staticmethod
    def _detect_refusal(content: str) -> str | None:
        """检测内容中是否包含拒绝词。返回匹配到的拒绝词或 None。"""
        for phrase in REFUSAL_PHRASES:
            if phrase in content:
                return phrase
        return None

    @staticmethod
    def _parse_score(text: str) -> tuple[float | None, str]:
        """
        从 LLM 响应中解析评分和反馈。

        尝试解析 JSON 格式，退化为正则匹配数字。
        """
        import json

        # 尝试 JSON 解析
        try:
            # 提取 JSON 块
            json_match = re.search(r"\{[^}]+\}", text)
            if json_match:
                data = json.loads(json_match.group())
                score = float(data.get("score", 0))
                feedback = data.get("feedback", "")
                return score, feedback
        except (json.JSONDecodeError, ValueError):
            pass

        # 退化：正则提取数字
        score_match = re.search(r"(\d+(?:\.\d+)?)\s*/?\s*10", text)
        if score_match:
            return float(score_match.group(1)), text.strip()

        # 单纯数字
        num_match = re.search(r"\b(\d+(?:\.\d+)?)\b", text)
        if num_match:
            val = float(num_match.group(1))
            if 1 <= val <= 10:
                return val, text.strip()

        return None, text.strip()


# ══════════════════════════════════════════════════════════════
# 辅助函数
# ══════════════════════════════════════════════════════════════

def _extract_criterion_keywords(criterion: str) -> list[str]:
    """
    从质量标准描述中提取关键词用于快速匹配。

    策略：
    1. 去除停用词和引号标点
    2. 提取连续中文片段（2-4 字）和英文词
    3. 过滤掉过于通用的词

    例如:
        "包含明确的目标 KPI" → ["目标", "kpi"]
        "预算分配有数据逻辑支撑" → ["预算", "分配", "数据", "逻辑"]
        "标题包含核心关键词且对人有吸引力" → ["标题", "核心", "关键词", "吸引力"]
    """
    # 去除引号和通用标点
    clean = re.sub(r"[\"'""''，。、；：（）()【】\[\]]", " ", criterion)

    # 中文停用词（过于通用的词）
    stopwords = {"包含", "有", "的", "是", "不", "且", "和", "与", "对", "在", "了",
                 "能", "要", "应", "会", "为", "以", "可", "其", "被", "或", "等"}

    keywords: list[str] = []

    # 提取英文词（保留原样小写）
    for m in re.finditer(r"[A-Za-z_]{2,}", clean):
        keywords.append(m.group().lower())

    # 提取连续中文段
    for m in re.finditer(r"[\u4e00-\u9fff]+", clean):
        segment = m.group()
        # 跳过单字和纯停用词
        if len(segment) <= 1:
            continue
        if segment in stopwords:
            continue

        # 长片段拆成 2-4 字的重叠子串
        if len(segment) <= 4:
            if segment not in stopwords:
                keywords.append(segment)
        else:
            # 滑动窗口：提取 2 字和 3 字子串
            for i in range(len(segment) - 1):
                sub2 = segment[i:i+2]
                if sub2 not in stopwords:
                    keywords.append(sub2)

    # 去重并限制数量
    seen: set[str] = set()
    deduped: list[str] = []
    for kw in keywords:
        if kw not in seen:
            seen.add(kw)
            deduped.append(kw)

    # 如果没有提取到关键词，用原始标准的短片段
    if not deduped:
        deduped.append(criterion[:4].lower())

    return deduped
