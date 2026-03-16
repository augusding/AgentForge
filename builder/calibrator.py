"""
AgentForge V3 — ProfileCalibrator: 校准器

校准循环：
1. 客户提供 3-5 个真实业务场景（CalibrationCase）
2. 用生成的 Profile 实际执行每个场景（调用 ForgeEngine）
3. profile-reviewer Agent 对比结果与期望，评分并生成修正建议
4. 自动应用修正到 Profile
5. 重新执行测试验证改善
6. 重复直到所有 case 评分 >= 7.0 或达到最大 5 轮
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from builder.models import BuildSession, CalibrationCase

logger = logging.getLogger(__name__)

MAX_CALIBRATION_ROUNDS = 5
MIN_PASS_SCORE = 7.0


class ProfileCalibrator:
    """Profile 校准器。"""

    def __init__(self, llm_client, forge_engine=None, templates_dir: str = "builder/templates"):
        self._llm = llm_client
        self._forge_engine = forge_engine
        self._templates: dict = {}
        self._load_templates(templates_dir)

    def _load_templates(self, templates_dir: str) -> None:
        """加载校准 prompt 模板。"""
        path = Path(templates_dir) / "calibration_prompts.yaml"
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                self._templates = yaml.safe_load(f) or {}

    async def run_calibration(
        self,
        session: "BuildSession",
        cases: list["CalibrationCase"],
        max_rounds: int = MAX_CALIBRATION_ROUNDS,
    ) -> "BuildSession":
        """运行校准循环，直到所有 case 达标或达到最大轮数。"""
        session.calibration_cases = cases

        for round_num in range(1, max_rounds + 1):
            session.calibration_rounds = round_num
            logger.info("校准第 %d 轮开始（共 %d 个 case）", round_num, len(cases))

            # 执行每个 case
            for case in cases:
                result = await self._execute_case(session, case)
                case.actual_result = result

            # 评估每个 case
            all_adjustments: list[str] = []
            all_passed = True
            for case in cases:
                eval_result = await self._evaluate_case(case)
                case.score = eval_result.get("score", 0.0)
                case.feedback = eval_result.get("analysis", "")
                case.adjustments = eval_result.get("adjustments", [])

                if case.score < MIN_PASS_SCORE:
                    all_passed = False
                    all_adjustments.extend(case.adjustments)

                logger.info(
                    "Case '%s' 评分: %.1f %s",
                    case.instruction[:30],
                    case.score,
                    "PASS" if case.score >= MIN_PASS_SCORE else "FAIL",
                )

            # 全部通过则停止
            if all_passed:
                logger.info("所有 case 达标，校准完成（第 %d 轮）", round_num)
                break

            # 未全部通过，应用修正
            if round_num < max_rounds and all_adjustments:
                # 去重
                unique_adjustments = list(dict.fromkeys(all_adjustments))[:5]
                await self._apply_adjustments(session, unique_adjustments)
                logger.info("第 %d 轮应用了 %d 条修正", round_num, len(unique_adjustments))
            elif round_num >= max_rounds:
                logger.warning("达到最大校准轮数 %d，部分 case 仍未达标", max_rounds)

        return session

    async def _execute_case(self, session: "BuildSession", case: "CalibrationCase") -> str:
        """用当前 Profile 实际执行一个 case。"""
        # 如果有 ForgeEngine 实例，则真实执行
        if self._forge_engine:
            try:
                result = await self._forge_engine.process_instruction(
                    instruction=case.instruction,
                )
                return result if isinstance(result, str) else str(result)
            except Exception as e:
                logger.warning("ForgeEngine 执行失败: %s，使用 LLM 模拟", e)

        # 无 ForgeEngine 时，用 LLM 模拟执行
        return await self._simulate_execution(session, case)

    async def _simulate_execution(
        self, session: "BuildSession", case: "CalibrationCase"
    ) -> str:
        """用 LLM 模拟 Agent 执行（当 ForgeEngine 不可用时）。"""
        if not session.generated_profile:
            return "(无 Profile 可用)"

        # 找到最相关的 Agent
        agents_desc = "\n".join(
            f"- {aid}: {self._extract_soul_core(yaml_str)}"
            for aid, yaml_str in session.generated_profile.agents.items()
        )

        prompt = f"""你正在模拟一个 AI Agent 团队处理业务指令。

## 可用 Agent
{agents_desc}

## 指令
{case.instruction}

## 要求
请模拟团队执行这个指令的完整输出结果。
输出要专业、具体、符合 Agent 的能力定义。
直接输出结果，不要说明你在模拟。"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="你在模拟 AI Agent 团队执行业务指令。按照 Agent 的 soul 定义行事。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.5,
            max_tokens=3000,
            agent_id="profile-reviewer",
        )

        return response.content

    async def _evaluate_case(self, case: "CalibrationCase") -> dict:
        """使用 profile-reviewer Agent 评估 case 结果。"""
        tmpl = self._templates.get("evaluation_prompt", "")

        keywords_str = ", ".join(case.expected_output_keywords) if case.expected_output_keywords else "(无)"
        prompt = tmpl.format(
            instruction=case.instruction,
            expected_behavior=case.expected_behavior,
            expected_output_keywords=keywords_str,
            actual_result=case.actual_result[:3000],  # 截断防止过长
        ) if tmpl else f"""评估以下执行结果。

指令: {case.instruction}
期望: {case.expected_behavior}
关键词: {keywords_str}
结果: {case.actual_result[:3000]}

输出 JSON: {{"score": 0-10, "analysis": "分析", "adjustments": ["建议"]}}"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="你是 Profile 质量评估专家。严格评估 Agent 执行结果。只输出 JSON。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=1500,
            agent_id="profile-reviewer",
        )

        return self._parse_json(response.content) or {
            "score": 5.0,
            "analysis": "JSON 解析失败",
            "adjustments": [],
        }

    async def _apply_adjustments(
        self, session: "BuildSession", adjustments: list[str]
    ) -> None:
        """将修正建议应用到 Profile 配置。"""
        if not session.generated_profile:
            return

        tmpl = self._templates.get("adjustment_prompt", "")
        adjustments_str = "\n".join(f"- {a}" for a in adjustments)

        # 对每个可能需要修改的 Agent 应用修正
        for aid, agent_yaml in list(session.generated_profile.agents.items()):
            # 检查修正建议是否涉及该 Agent
            relevant = [a for a in adjustments if aid in a.lower() or "所有" in a or "agent" in a.lower()]
            if not relevant:
                continue

            relevant_str = "\n".join(f"- {a}" for a in relevant)

            prompt = tmpl.format(
                original_yaml=agent_yaml,
                adjustments=relevant_str,
            ) if tmpl else f"""修改以下 Agent 配置：

原始配置：
{agent_yaml}

修正建议：
{relevant_str}

只修改建议相关部分，其他保持不变。输出完整 YAML。"""

            response = await self._llm.chat(
                model_alias="sonnet",
                system="你是 AgentForge 配置修改专家。只输出修改后的完整 YAML。",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=2000,
                agent_id="profile-builder",
            )

            new_yaml = self._extract_yaml(response.content)
            # 验证修改后的 YAML 仍然有效
            try:
                data = yaml.safe_load(new_yaml)
                if isinstance(data, dict) and data.get("agent_id"):
                    session.generated_profile.agents[aid] = new_yaml
                    logger.info("已修正 Agent: %s", aid)
            except yaml.YAMLError:
                logger.warning("修正后的 YAML 语法错误，跳过 Agent: %s", aid)

        # 记录修正历史
        session.review_notes.append(
            f"第 {session.calibration_rounds} 轮修正: {adjustments_str}"
        )

    async def generate_calibration_report(self, session: "BuildSession") -> dict:
        """生成校准总结报告。"""
        if not session.calibration_cases:
            return {"overall_score": 0, "passed": False, "recommendation": "未进行校准"}

        cases_summary = []
        for case in session.calibration_cases:
            cases_summary.append(
                f"- 指令: {case.instruction}\n"
                f"  评分: {case.score}/10\n"
                f"  反馈: {case.feedback}"
            )
        cases_str = "\n".join(cases_summary)

        tmpl = self._templates.get("summary_prompt", "")
        prompt = tmpl.format(cases_summary=cases_str) if tmpl else f"""总结校准结果:

{cases_str}

输出 JSON: {{"overall_score": 平均分, "passed": true/false, "strengths": [], "weaknesses": [], "recommendation": ""}}"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="总结校准结果。只输出 JSON。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=1000,
            agent_id="profile-reviewer",
        )

        return self._parse_json(response.content) or {
            "overall_score": sum(c.score for c in session.calibration_cases) / max(len(session.calibration_cases), 1),
            "passed": all(c.score >= MIN_PASS_SCORE for c in session.calibration_cases),
            "recommendation": "自动生成的摘要",
        }

    # ── 工具方法 ─────────────────────────────────────────

    @staticmethod
    def _extract_soul_core(agent_yaml: str) -> str:
        """从 Agent YAML 中提取 soul_core。"""
        try:
            data = yaml.safe_load(agent_yaml)
            if isinstance(data, dict):
                return data.get("soul_core", "")
        except yaml.YAMLError:
            pass
        return ""

    @staticmethod
    def _extract_yaml(text: str) -> str:
        """从 LLM 输出中提取 YAML。"""
        import re
        text = text.strip()
        if "```yaml" in text or "```yml" in text:
            match = re.search(r"```(?:yaml|yml)\s*\n(.*?)```", text, re.DOTALL)
            if match:
                return match.group(1).strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            return "\n".join(lines).strip()
        return text

    @staticmethod
    def _parse_json(text: str) -> dict | None:
        """安全解析 JSON。"""
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            text = "\n".join(lines)

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # 尝试找到 JSON 对象
            for i, c in enumerate(text):
                if c == "{":
                    for j in range(len(text) - 1, i, -1):
                        if text[j] == "}":
                            try:
                                return json.loads(text[i : j + 1])
                            except json.JSONDecodeError:
                                break
                    break
            return None
