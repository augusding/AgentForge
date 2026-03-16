"""
AgentForge V4 — SOP 柔性匹配器

将 SOP 匹配从二元关键词匹配升级为综合评分匹配:
- 语义相似度（embedding / LLM 评分） × 0.7 + 关键词重叠 × 0.3
- 返回 top-N 匹配结果及分数
- 阈值: > 0.6 高置信（直接用），0.4-0.6 中置信（SOP 作为参考），< 0.4 不匹配

层级降级策略:
1. 有 LLM → 用 LLM 做语义评分（单次调用评分所有候选）
2. 无 LLM → 纯关键词 + 文本重叠度（Jaccard + 子序列匹配）
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.llm import ResilientLLMClient
    from core.models import WorkflowV2

logger = logging.getLogger(__name__)


# ── 匹配结果 ────────────────────────────────────────────

@dataclass
class SOPMatch:
    """SOP 匹配结果。"""
    workflow_name: str
    score: float            # 综合评分 0.0 - 1.0
    keyword_score: float    # 关键词分数
    semantic_score: float   # 语义分数
    confidence: str         # "high" | "medium" | "low"

    @staticmethod
    def confidence_label(score: float) -> str:
        if score > 0.6:
            return "high"
        elif score > 0.4:
            return "medium"
        return "low"


# ── 阈值常量 ──────────────────────────────────────────

THRESHOLD_HIGH = 0.6
THRESHOLD_MEDIUM = 0.4
WEIGHT_SEMANTIC = 0.7
WEIGHT_KEYWORD = 0.3
DEFAULT_TOP_N = 3


# ── SOP 匹配器 ──────────────────────────────────────────

class SOPMatcher:
    """
    SOP 柔性匹配器。

    用法:
        matcher = SOPMatcher(workflows_v2, llm_client=llm)
        results = await matcher.match("帮我上架一个新产品", top_n=3)
        if results and results[0].confidence == "high":
            workflow = ...  # 直接使用
    """

    def __init__(
        self,
        workflows: list["WorkflowV2"],
        llm_client: "ResilientLLMClient | None" = None,
    ):
        self.workflows = workflows
        self.llm = llm_client

        # 预构建关键词索引
        self._keyword_index: dict[str, list[str]] = {}  # {workflow_name: [keywords]}
        self._semantic_index: dict[str, str] = {}  # {workflow_name: semantic_desc}

        for wf in workflows:
            kws = list(wf.trigger.keywords) if wf.trigger.keywords else []
            self._keyword_index[wf.name] = kws
            # 语义描述 = trigger.semantic + description
            semantic = wf.trigger.semantic or ""
            if wf.description:
                semantic = f"{wf.description}. {semantic}" if semantic else wf.description
            self._semantic_index[wf.name] = semantic

    # ── 主入口 ─────────────────────────────────────────

    async def match(
        self,
        instruction: str,
        top_n: int = DEFAULT_TOP_N,
    ) -> list[SOPMatch]:
        """
        对用户指令进行 SOP 匹配评分。

        快速路径优化:
        - 关键词得分 >= 0.7 的工作流直接视为高置信，跳过 LLM 语义评分
        - 所有关键词得分 < 0.15 时跳过 LLM（不可能匹配，省掉无效调用）
        - 仅在中间区间 (0.15-0.7) 调用 LLM 做精确语义判定

        Args:
            instruction: 用户输入文本
            top_n: 返回 top N 结果

        Returns:
            按分数降序排列的 SOPMatch 列表
        """
        if not self.workflows:
            return []

        # 1. 关键词评分（极快，< 1ms）
        keyword_scores = self._compute_keyword_scores(instruction)
        max_kw = max(keyword_scores.values()) if keyword_scores else 0.0

        # 2. 语义评分（分层策略，避免不必要的 LLM 调用）
        if max_kw >= 0.7:
            # 快速路径：关键词已强匹配，复用关键词分数作为语义分数
            logger.info("SOP 快速匹配: 关键词高分 %.2f，跳过 LLM 语义评分", max_kw)
            semantic_scores = keyword_scores
        elif max_kw < 0.15:
            # 快速路径：关键词几乎无命中，用文本匹配即可（不值得调 LLM）
            logger.info("SOP 快速跳过: 关键词极低 %.2f，使用文本匹配", max_kw)
            semantic_scores = self._compute_semantic_scores_text(instruction)
        elif self.llm:
            # 中间区间：关键词有部分线索但不确定，需要 LLM 精确判定
            try:
                semantic_scores = await self._compute_semantic_scores_llm(instruction)
            except Exception as e:
                logger.warning("LLM 语义评分失败，回退到文本匹配: %s", e)
                semantic_scores = self._compute_semantic_scores_text(instruction)
        else:
            semantic_scores = self._compute_semantic_scores_text(instruction)

        # 3. 综合评分
        results = []
        for wf in self.workflows:
            kw_score = keyword_scores.get(wf.name, 0.0)
            sem_score = semantic_scores.get(wf.name, 0.0)
            combined = WEIGHT_SEMANTIC * sem_score + WEIGHT_KEYWORD * kw_score
            results.append(SOPMatch(
                workflow_name=wf.name,
                score=round(combined, 3),
                keyword_score=round(kw_score, 3),
                semantic_score=round(sem_score, 3),
                confidence=SOPMatch.confidence_label(combined),
            ))

        # 排序 + top_n
        results.sort(key=lambda x: x.score, reverse=True)
        return results[:top_n]

    # ── 关键词评分 ─────────────────────────────────────

    def _compute_keyword_scores(self, instruction: str) -> dict[str, float]:
        """
        关键词重叠评分。

        对每个 workflow:
        - 统计 instruction 中出现了多少个关键词
        - 分数 = 命中数 / max(关键词总数, 1)
        - 精确命中得 1.0，部分匹配得 0.5
        """
        scores = {}
        inst_lower = instruction.lower()

        for wf_name, keywords in self._keyword_index.items():
            if not keywords:
                scores[wf_name] = 0.0
                continue

            total = len(keywords)
            hit = 0.0
            for kw in keywords:
                kw_lower = kw.lower()
                if kw_lower in inst_lower:
                    hit += 1.0
                elif any(c in inst_lower for c in kw_lower if len(c) > 1):
                    # 单字符关键词的部分匹配（中文场景常见）
                    hit += 0.3

            scores[wf_name] = min(hit / total, 1.0)

        return scores

    # ── 语义评分（LLM 方式）──────────────────────────────

    async def _compute_semantic_scores_llm(self, instruction: str) -> dict[str, float]:
        """
        使用 LLM 做语义匹配评分。

        一次调用，让 LLM 对所有候选 workflow 评分。
        """
        candidates = []
        for wf in self.workflows:
            desc = self._semantic_index.get(wf.name, wf.description or wf.name)
            candidates.append(f"- {wf.name}: {desc}")

        candidates_text = "\n".join(candidates)

        response = await self.llm.chat(
            model_alias="fast",  # 用最快的模型
            system=(
                "你是 SOP 匹配评分专家。给定用户指令和多个候选工作流，"
                "为每个工作流评一个语义相关度分数 (0.0-1.0)。\n"
                "输出纯 JSON 对象: {\"workflow_name\": score, ...}\n"
                "只输出 JSON，不要其他文字。"
            ),
            messages=[{
                "role": "user",
                "content": (
                    f"用户指令: {instruction}\n\n"
                    f"候选工作流:\n{candidates_text}\n\n"
                    "请评分:"
                ),
            }],
            max_tokens=200,
            temperature=0.0,
            agent_id="_sop_matcher",
        )

        # 解析 JSON
        try:
            text = response.content.strip()
            # 提取 JSON 部分
            json_match = re.search(r"\{[\s\S]*\}", text)
            if json_match:
                scores = json.loads(json_match.group())
                return {k: min(max(float(v), 0.0), 1.0) for k, v in scores.items()}
        except (json.JSONDecodeError, ValueError) as e:
            logger.warning("LLM 评分响应解析失败: %s", e)

        return {}

    # ── 语义评分（文本方式 — 无 LLM 降级）─────────────────

    def _compute_semantic_scores_text(self, instruction: str) -> dict[str, float]:
        """
        纯文本语义相似度评分（无 LLM 降级方案）。

        综合：
        - 字级 Jaccard 相似度
        - 子序列匹配（关键词碎片）
        - 描述中的关键词覆盖
        """
        scores = {}
        inst_chars = set(instruction)
        inst_words = set(_tokenize(instruction))

        for wf_name, semantic_desc in self._semantic_index.items():
            if not semantic_desc:
                scores[wf_name] = 0.0
                continue

            desc_chars = set(semantic_desc)
            desc_words = set(_tokenize(semantic_desc))

            # 1. 字级 Jaccard (0-1)
            char_jaccard = _jaccard(inst_chars, desc_chars)

            # 2. 词级 Jaccard (0-1)
            word_jaccard = _jaccard(inst_words, desc_words)

            # 3. 描述 → 指令覆盖度（描述中的有意义词在指令中出现的比例）
            meaningful_words = {w for w in desc_words if len(w) >= 2}
            if meaningful_words:
                coverage = len(meaningful_words & inst_words) / len(meaningful_words)
            else:
                coverage = 0.0

            # 加权组合
            score = char_jaccard * 0.2 + word_jaccard * 0.4 + coverage * 0.4
            scores[wf_name] = min(score, 1.0)

        return scores


# ── 工具函数 ──────────────────────────────────────────────

def _tokenize(text: str) -> list[str]:
    """
    简单分词：中文按字/bigram，英文按空格分词。
    返回 2-gram 和完整词的混合。
    """
    tokens = []
    # 按非汉字/非字母数字字符分割
    parts = re.findall(r'[\u4e00-\u9fff]+|[a-zA-Z0-9]+', text.lower())
    for part in parts:
        if re.match(r'[\u4e00-\u9fff]', part):
            # 中文：单字 + bigram
            tokens.extend(list(part))
            for i in range(len(part) - 1):
                tokens.append(part[i:i+2])
        else:
            # 英文：完整词
            tokens.append(part)
    return tokens


def _jaccard(set_a: set, set_b: set) -> float:
    """Jaccard 相似度。"""
    if not set_a and not set_b:
        return 0.0
    intersection = set_a & set_b
    union = set_a | set_b
    return len(intersection) / len(union) if union else 0.0
