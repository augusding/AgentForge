"""
AgentForge V4 — 自主规划器

Plan-Act-Reflect 循环:
1. Plan: 匹配 SOP workflow 或 LLM 自主规划
2. Act: 按步骤执行 Agent 任务
3. Reflect: QualityGate 评估 + Blackboard 检查 → 决策

V4 新增:
- DAG 工作流引擎集成（WorkflowV2 → 并行调度 + 条件分支 + 审批暂停）
- plan() 优先匹配 V2 workflow，命中时走 DAG 路径
- run_mission_dag() / run_mission_stream_dag() 专用 DAG 执行入口

支持: continue / retry / replan / abort / done
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.models import (
    BlackboardState,
    ForgeConfig,
    Mission,
    MissionResult,
    StepResult,
    WorkflowConfig,
    WorkflowV2,
    WorkflowNode,
)
from core.quality import QualityGate
from core.dag_engine import DAGEngine, DAGExecutionState, NodeStatus, topological_sort
from core.sop_matcher import SOPMatcher, SOPMatch, THRESHOLD_HIGH, THRESHOLD_MEDIUM

if TYPE_CHECKING:
    from core.agent import AgentRuntime
    from core.config_loader import ProfileBundle
    from core.llm import ResilientLLMClient
    from memory.store import MemoryStore

logger = logging.getLogger(__name__)

# Plan-Act-Reflect 默认上限
DEFAULT_MAX_STEPS = 10
DEFAULT_MAX_RETRIES = 2


# ── 数据结构 ────────────────────────────────────────────

@dataclass
class PlanStep:
    """执行计划中的一个步骤。"""
    step_id: str
    agent_id: str
    instruction: str
    depends_on: list[str] = field(default_factory=list)  # 依赖的 step_id
    output_key: str = ""          # Blackboard 写入 key
    retry_count: int = 0
    feedback: str = ""            # 上次 retry 的反馈
    skill_id: str = ""            # V4: 技能 ID（显式或推断）


@dataclass
class ExecutionPlan:
    """执行计划。"""
    goal: str
    steps: list[PlanStep] = field(default_factory=list)
    current_index: int = 0
    source: str = "workflow"      # "workflow" | "llm" | "manual"

    def next_step(self) -> PlanStep | None:
        """获取下一步。"""
        if self.current_index < len(self.steps):
            return self.steps[self.current_index]
        return None

    def advance(self) -> None:
        """推进到下一步。"""
        self.current_index += 1

    def requeue(self, step: PlanStep, feedback: str) -> None:
        """将当前步骤重新入队（附反馈），不推进 index。"""
        step.retry_count += 1
        step.feedback = feedback

    def is_complete(self) -> bool:
        """计划是否全部完成。"""
        return self.current_index >= len(self.steps)

    def remaining(self) -> int:
        """剩余步骤数。"""
        return max(0, len(self.steps) - self.current_index)


@dataclass
class Reflection:
    """反思结果。"""
    decision: str       # "continue" | "retry" | "replan" | "abort" | "done"
    feedback: str = ""
    quality_score: float | None = None


# ── 自主规划器 ──────────────────────────────────────────

class AutonomousPlanner:
    """
    自主规划器 — Plan-Act-Reflect 循环。

    用法:
        planner = AutonomousPlanner(
            forge_config=forge_cfg,
            llm_client=llm,
            profile_bundle=bundle,
            memory_store=store,
        )
        result = await planner.run_mission(goal, constraints, blackboard)
    """

    def __init__(
        self,
        forge_config: ForgeConfig,
        llm_client: "ResilientLLMClient | None" = None,
        profile_bundle: "ProfileBundle | None" = None,
        memory_store: "MemoryStore | None" = None,
        quality_gate: QualityGate | None = None,
        max_steps: int = DEFAULT_MAX_STEPS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        tool_provider: Any = None,
        skill_tracker: Any = None,
        dag_event_callback: Any = None,
        org_id: str = "",
    ):
        self.forge_config = forge_config
        self.llm = llm_client
        self.bundle = profile_bundle
        self.memory_store = memory_store
        self.quality_gate = quality_gate or QualityGate(llm_client=llm_client)
        self.max_steps = max_steps
        self.max_retries = max_retries
        self.tool_provider = tool_provider
        self._skill_tracker = skill_tracker
        self._dag_event_callback = dag_event_callback
        self._org_id = org_id

        # 缓存 SkillBasedResolver（避免每次节点执行时重建索引）
        self._skill_resolver = None
        if self.bundle:
            from core.router import SkillBasedResolver
            self._skill_resolver = SkillBasedResolver(self.bundle)

    # ── 规划 ────────────────────────────────────────────────

    def match_dag_workflow(self, goal: str) -> WorkflowV2 | None:
        """尝试匹配 V2 DAG 工作流（精确关键词匹配）。"""
        if not self.bundle:
            return None
        return self.bundle.match_sop_workflow_v2(goal)

    async def match_dag_workflow_flex(self, goal: str) -> tuple[WorkflowV2 | None, SOPMatch | None]:
        """
        柔性匹配 V2 DAG 工作流（语义 + 关键词评分）。

        Returns:
            (workflow, match_result) — workflow 可能为 None（无匹配）
            match_result 包含详细分数和置信度
        """
        if not self.bundle or not self.bundle.workflows_v2:
            return None, None

        # 1. 先尝试精确关键词匹配
        exact = self.bundle.match_sop_workflow_v2(goal)
        if exact:
            return exact, SOPMatch(
                workflow_name=exact.name,
                score=1.0,
                keyword_score=1.0,
                semantic_score=1.0,
                confidence="high",
            )

        # 2. 柔性评分匹配
        matcher = SOPMatcher(self.bundle.workflows_v2, llm_client=self.llm)
        results = await matcher.match(goal, top_n=3)

        if not results:
            return None, None

        best = results[0]
        logger.info(
            "SOP 柔性匹配: '%s' → %s (score=%.3f, confidence=%s)",
            goal[:40], best.workflow_name, best.score, best.confidence,
        )

        if best.confidence == "high":
            wf = self.bundle.get_workflow_v2(best.workflow_name)
            return wf, best
        elif best.confidence == "medium":
            # 中置信度：返回 workflow 但标记为参考（调用方可选择使用或 LLM 规划）
            wf = self.bundle.get_workflow_v2(best.workflow_name)
            return wf, best

        return None, best  # 低置信度不返回 workflow

    async def plan(
        self,
        goal: str,
        constraints: dict | None = None,
    ) -> ExecutionPlan:
        """
        生成执行计划。

        优先级（快速路径在前，昂贵路径在后）:
        1. V2 DAG 精确关键词匹配（0ms，命中率高）
        2. V1 SOP 关键词匹配（0ms，无 LLM 开销）
        3. V2 DAG 柔性语义匹配（可能需要 LLM，已优化跳过策略）
        4. LLM 自主规划（Sonnet，最慢的后备方案）
        """
        t0 = time.time()

        # 1. V2 DAG 精确匹配（关键词命中 → 直接用，0ms）
        wf_v2 = self.match_dag_workflow(goal)
        if wf_v2:
            logger.info("V2 DAG 精确匹配: workflow=%s (%.1fms)", wf_v2.name, (time.time() - t0) * 1000)
            return self._dag_to_plan(goal, wf_v2)

        # 2. V1 SOP 匹配（纯关键词，0ms，提前到柔性匹配之前）
        if self.bundle:
            workflow = self.bundle.match_sop_workflow(goal)
            if workflow:
                logger.info("SOP 匹配: workflow=%s (%.1fms)", workflow.name, (time.time() - t0) * 1000)
                return self._workflow_to_plan(goal, workflow)

        # 3. V2 DAG 柔性匹配（语义评分，已优化：高关键词分跳过 LLM）
        wf_flex, match_result = await self.match_dag_workflow_flex(goal)
        if wf_flex and match_result:
            if match_result.confidence == "high":
                logger.info(
                    "V2 DAG 柔性高置信匹配: workflow=%s score=%.3f (%.1fs)",
                    wf_flex.name, match_result.score, time.time() - t0,
                )
                return self._dag_to_plan(goal, wf_flex)
            elif match_result.confidence == "medium":
                logger.info(
                    "V2 DAG 柔性中置信匹配: workflow=%s score=%.3f (混合编排, %.1fs)",
                    wf_flex.name, match_result.score, time.time() - t0,
                )
                # 中置信：应用混合编排调整后使用
                user_ctx = constraints or {}
                adapted_wf = self._adapt_sop_plan(wf_flex, goal, user_ctx)
                plan = self._dag_to_plan(goal, adapted_wf)
                plan.source = "dag_ref"
                return plan

        # 4. 无工作流匹配 → 默认单步直接响应
        # 核心设计：如果没有任何工作流（DAG/SOP）匹配，说明这不是一个领域特定任务
        # 此时不应该用 LLM 规划多步（LLM 会强行把无关任务分配给专业 Agent），
        # 而是直接让默认 Agent 回答（它有完整的 LLM 能力处理通用请求）
        default_agent = self.bundle.default_agent if self.bundle else "assistant"
        logger.info("无工作流匹配，单步直接响应: agent=%s (%.1fms)", default_agent, (time.time() - t0) * 1000)

        return ExecutionPlan(
            goal=goal,
            steps=[PlanStep(
                step_id="step-001",
                agent_id=default_agent,
                instruction=goal,
                output_key="result",
            )],
            source="direct",
        )

    def _workflow_to_plan(self, goal: str, workflow: WorkflowConfig) -> ExecutionPlan:
        """将 WorkflowConfig 转为 ExecutionPlan。"""
        steps = []
        for i, wf_step in enumerate(workflow.steps):
            step = PlanStep(
                step_id=wf_step.get("id", f"step-{i+1:03d}"),
                agent_id=wf_step.get("agent", default_agent),
                instruction=wf_step.get("instruction", ""),
                depends_on=wf_step.get("input_from", []) if isinstance(wf_step.get("input_from"), list) else [],
                output_key=wf_step.get("output", f"step_{i+1}_result"),
            )
            steps.append(step)

        return ExecutionPlan(goal=goal, steps=steps, source="workflow")

    def _dag_to_plan(self, goal: str, wf: WorkflowV2) -> ExecutionPlan:
        """
        将 WorkflowV2 包装为 ExecutionPlan（source="dag"）。

        实际执行时走 DAG 引擎，这里只是标记来源和基本信息。
        steps 按拓扑序展平，供展示和兼容。
        """
        layers = topological_sort(wf)
        steps = []
        for layer in layers:
            for node_id in layer:
                node = wf.get_node(node_id)
                if not node:
                    continue
                steps.append(PlanStep(
                    step_id=node.id,
                    agent_id=node.agent or node.skill or "system",
                    instruction=node.instruction,
                    depends_on=list(node.depends_on),
                    output_key=node.output,
                ))

        plan = ExecutionPlan(goal=goal, steps=steps, source="dag")
        plan._workflow_v2 = wf  # 附带原始 V2 对象供 DAG 执行
        return plan

    # ── 混合编排：SOP 柔性调整 ─────────────────────────────

    def _adapt_sop_plan(
        self,
        workflow: WorkflowV2,
        goal: str,
        user_context: dict | None = None,
    ) -> WorkflowV2:
        """
        基于用户上下文动态调整 SOP 工作流。

        三种调整方式:
        1. **跳过步骤** — 用户已提供某步骤的输出（检测 user_context 中有匹配的交付物）
        2. **替换执行者** — 指定的 Agent 不可用时，按 skill 降级匹配
        3. **插入预处理** — 检测到数据问题时，在依赖节点前插入清洗步骤

        Args:
            workflow: 原始 V2 工作流
            goal: 用户目标
            user_context: 用户已提供的信息（如 {"market_research_report": "..."}）

        Returns:
            调整后的 WorkflowV2（可能是原始对象或新拷贝）
        """
        import copy
        user_context = user_context or {}
        adapted = copy.deepcopy(workflow)
        changes_made = []

        # ── 1. 跳过已有输出的步骤 ──
        skip_node_ids = set()
        for node in adapted.nodes:
            if not node.output:
                continue
            # 检查用户是否已提供该节点的输出
            if node.output in user_context:
                skip_node_ids.add(node.id)
                changes_made.append(f"skip:{node.id}(用户已提供 {node.output})")

        if skip_node_ids:
            # 移除被跳过的节点，并修正下游节点的依赖
            remaining_nodes = []
            for node in adapted.nodes:
                if node.id in skip_node_ids:
                    continue
                # 修正 depends_on：移除被跳过的依赖
                node.depends_on = [d for d in node.depends_on if d not in skip_node_ids]
                remaining_nodes.append(node)
            adapted.nodes = remaining_nodes

        # ── 2. 替换不可用的 Agent ──
        if self.bundle:
            from core.router import SkillBasedResolver
            resolver = SkillBasedResolver(self.bundle)

            for node in adapted.nodes:
                if node.type != "task":
                    continue
                # 检查 agent 是否可用
                if node.agent:
                    agent_cfg = self.bundle.get_agent(node.agent)
                    if not agent_cfg:
                        # Agent 不存在，尝试按 skill 降级匹配
                        if node.skill:
                            fallback = resolver.resolve(node.skill)
                            if fallback:
                                old_agent = node.agent
                                node.agent = fallback.agent_id
                                changes_made.append(
                                    f"replace:{node.id}({old_agent}→{fallback.agent_id})"
                                )
                        else:
                            # 无 skill 信息，回退到默认 Agent
                            old_agent = node.agent
                            fb = self.bundle.default_agent if self.bundle else "assistant"
                            node.agent = fb
                            changes_made.append(
                                f"fallback:{node.id}({old_agent}→{fb})"
                            )

        # ── 3. 标记调整信息 ──
        if changes_made:
            adapted.metadata = adapted.metadata or {}
            adapted.metadata["adaptations"] = changes_made
            logger.info("SOP 计划调整: %s", ", ".join(changes_made))

        return adapted

    async def _adapt_sop_plan_llm(
        self,
        workflow: WorkflowV2,
        goal: str,
        user_context: dict | None = None,
    ) -> WorkflowV2:
        """
        使用 LLM 智能调整 SOP 计划（需要 LLM 可用）。

        在 _adapt_sop_plan 基础上，让 LLM 判断是否需要:
        - 插入额外步骤（如"数据需要先清洗"）
        - 调整步骤顺序
        - 修改指令内容以匹配用户具体需求
        """
        import copy

        # 先做规则化调整
        adapted = self._adapt_sop_plan(workflow, goal, user_context)

        if not self.llm:
            return adapted

        # 构建节点描述
        node_descs = []
        for node in adapted.nodes:
            node_descs.append(
                f"- {node.id} ({node.type}): agent={node.agent}, "
                f"skill={node.skill}, instruction={node.instruction[:50]}"
            )
        nodes_text = "\n".join(node_descs)

        context_text = ""
        if user_context:
            context_text = "\n用户已提供信息: " + ", ".join(user_context.keys())

        try:
            response = await self.llm.chat(
                model_alias="fast",
                system=(
                    "你是任务规划优化专家。给定 SOP 计划和用户目标，判断是否需要微调。\n"
                    "仅输出 JSON 对象:\n"
                    "{\n"
                    '  "insert_before": {"<node_id>": {"instruction": "...", "agent": "..."}},\n'
                    '  "modify_instructions": {"<node_id>": "new instruction"},\n'
                    '  "no_changes": true\n'
                    "}\n"
                    "如无需修改，只输出 {\"no_changes\": true}。"
                ),
                messages=[{
                    "role": "user",
                    "content": (
                        f"目标: {goal}\n{context_text}\n\n"
                        f"当前计划:\n{nodes_text}\n\n"
                        "需要调整吗？"
                    ),
                }],
                max_tokens=300,
                temperature=0.1,
                agent_id="_planner",
            )

            # 解析 LLM 建议
            import re as _re
            json_match = _re.search(r"\{[\s\S]*\}", response.content)
            if json_match:
                suggestions = json.loads(json_match.group())

                if suggestions.get("no_changes"):
                    return adapted

                # 修改指令
                for node_id, new_inst in suggestions.get("modify_instructions", {}).items():
                    node = adapted.get_node(node_id)
                    if node:
                        node.instruction = new_inst
                        logger.info("LLM 修改指令: %s", node_id)

                # 插入节点
                for before_id, insert_info in suggestions.get("insert_before", {}).items():
                    new_node = WorkflowNode(
                        id=f"inserted-before-{before_id}",
                        type="task",
                        agent=insert_info.get("agent", self.bundle.default_agent if self.bundle else "assistant"),
                        instruction=insert_info.get("instruction", ""),
                        output=f"insert_{before_id}_output",
                    )
                    # 找到 before_id 节点的位置并插入
                    for i, n in enumerate(adapted.nodes):
                        if n.id == before_id:
                            # 新节点继承 before_id 的依赖
                            new_node.depends_on = list(n.depends_on)
                            # before_id 改为依赖新节点
                            n.depends_on = [new_node.id]
                            adapted.nodes.insert(i, new_node)
                            logger.info("LLM 插入节点: %s before %s", new_node.id, before_id)
                            break

        except Exception as e:
            logger.warning("LLM SOP 调整失败: %s", e)

        return adapted

    async def _llm_plan(
        self,
        goal: str,
        constraints: dict | None,
    ) -> ExecutionPlan:
        """LLM 自主规划，输出 JSON 步骤列表。"""
        # 构建 Agent 列表描述（增强版：含协作说明）
        agent_desc = ""
        if self.bundle:
            agent_lines = []
            for a in self.bundle.agents:
                desc = a.soul_core or ""
                # 添加协作能力描述
                collab = ""
                if a.rules and a.rules.get("collaboration"):
                    collab = str(a.rules["collaboration"])
                elif a.soul_interface:
                    collab = str(a.soul_interface)
                if collab:
                    desc += f"\n    协作说明: {collab[:150]}"
                agent_lines.append(f"- {a.agent_id}: {desc}")
            agent_desc = "\n".join(agent_lines)

        constraint_str = ""
        if constraints:
            constraint_str = f"\n约束: {json.dumps(constraints, ensure_ascii=False)}"

        # 自主规划启用深度推理
        reasoning_cfg = getattr(self.forge_config, "reasoning", None) or {}
        thinking_budget = 0
        if reasoning_cfg.get("enabled") and reasoning_cfg.get("enable_for", {}).get("planning"):
            thinking_budget = reasoning_cfg.get("planning_budget", 10000)

        # 获取默认 Agent 信息
        default_agent = self.bundle.default_agent if self.bundle else "assistant"

        response = await self.llm.chat(
            model_alias="sonnet",
            system=(
                "你是一个智能任务路由器。根据用户目标和可用 Agent 的专业领域，决定如何处理。\n\n"
                "## 核心原则\n"
                "1. **判断任务是否匹配可用 Agent 的专业领域**\n"
                "   - 如果任务属于 Agent 们的专业领域 → 生成多步执行计划（2-6步）\n"
                "   - 如果任务与 Agent 专业领域无关（如通用问答、文件处理、翻译等通用请求）→ 生成 1 步计划，交给默认 Agent 直接处理\n"
                "2. 不要强行把不相关的任务分配给专业 Agent\n"
                "3. 每步的 instruction 要具体、可执行\n"
                "4. 用 depends_on 表示步骤间的依赖关系\n\n"
                "## 输出格式\n"
                "输出纯 JSON 数组，每项包含:\n"
                '  {"step_id": "step-001", "agent_id": "<agent>", '
                '"instruction": "<具体任务>", "depends_on": ["step-xxx"], '
                '"output_key": "<key>"}\n\n'
                f"默认 Agent: {default_agent}（用于处理不属于特定专业领域的通用任务）\n"
            ),
            messages=[{
                "role": "user",
                "content": f"目标: {goal}{constraint_str}\n\n可用Agent（含专业领域描述）:\n{agent_desc}\n\n请判断并生成执行计划:",
            }],
            max_tokens=1000,
            temperature=0.3,
            agent_id="_planner",
            thinking_budget=thinking_budget,
        )

        steps = self._parse_plan_json(response.content)
        return ExecutionPlan(goal=goal, steps=steps, source="llm")

    @staticmethod
    def _parse_plan_json(text: str) -> list[PlanStep]:
        """从 LLM 响应中解析 JSON 步骤列表。"""
        import re

        # 提取 JSON 数组
        json_match = re.search(r"\[[\s\S]*\]", text)
        if not json_match:
            raise ValueError(f"无法从 LLM 响应解析 JSON 计划: {text[:200]}")

        data = json.loads(json_match.group())
        steps = []
        for item in data:
            steps.append(PlanStep(
                step_id=item.get("step_id", f"step-{len(steps)+1:03d}"),
                agent_id=item.get("agent_id", "assistant"),
                instruction=item.get("instruction", ""),
                depends_on=item.get("depends_on", []),
                output_key=item.get("output_key", f"step_{len(steps)+1}_result"),
            ))
        return steps

    # ── 工作流参数提取 ──────────────────────────────────

    async def extract_workflow_params(
        self,
        goal: str,
        workflow: WorkflowV2,
    ) -> dict[str, Any]:
        """
        从用户自然语言中提取工作流定义的参数。

        两种方式:
        1. LLM 提取（精确，有 LLM 时使用）
        2. 规则提取（降级，纯正则匹配）

        Args:
            goal: 用户输入的自然语言目标
            workflow: V2 工作流（含 parameters 定义）

        Returns:
            {param_name: extracted_value} — 提取到的参数值
        """
        if not workflow.parameters:
            return {}

        # 先尝试规则提取
        params = self._extract_params_rules(goal, workflow)

        # 有 LLM 时，用 LLM 补充未提取到的参数
        if self.llm:
            missing_params = [
                p for p in workflow.parameters
                if p.get("name") not in params and not p.get("default")
            ]
            if missing_params:
                try:
                    llm_params = await self._extract_params_llm(goal, workflow)
                    # LLM 结果补充未提取到的参数
                    for k, v in llm_params.items():
                        if k not in params:
                            params[k] = v
                except Exception as e:
                    logger.warning("LLM 参数提取失败: %s", e)

        # 填充默认值
        for p in workflow.parameters:
            name = p.get("name", "")
            if name and name not in params:
                default = p.get("default")
                if default is not None:
                    params[name] = default

        logger.info(
            "参数提取: workflow=%s, params=%s",
            workflow.name, {k: str(v)[:30] for k, v in params.items()},
        )
        return params

    @staticmethod
    def _extract_params_rules(goal: str, workflow: WorkflowV2) -> dict[str, Any]:
        """
        规则化参数提取（无 LLM 降级方案）。

        策略:
        - 冒号分隔: "产品名称：厨房秤" → product_name = "厨房秤"
        - 等号分隔: "market=US" → target_market = "US"
        - 描述中的关键词匹配: 参数 description 中的关键词与用户输入匹配
        """
        import re
        params = {}

        for p in workflow.parameters:
            name = p.get("name", "")
            desc = p.get("description", "")
            p_type = p.get("type", "string")

            if not name:
                continue

            # 1. 冒号提取: "产品名称：厨房秤"
            desc_keywords = [w for w in re.findall(r'[\u4e00-\u9fff]+|[a-zA-Z_]+', desc) if len(w) >= 2]
            for kw in desc_keywords:
                pattern = re.compile(rf'{re.escape(kw)}\s*[：:=]\s*(.+?)(?:[，,。\s]|$)')
                match = pattern.search(goal)
                if match:
                    params[name] = match.group(1).strip()
                    break

            # 2. 参数名直接匹配: "product_name=widget"
            if name not in params:
                pattern = re.compile(rf'{re.escape(name)}\s*[=:]\s*(\S+)')
                match = pattern.search(goal)
                if match:
                    params[name] = match.group(1).strip()

        return params

    async def _extract_params_llm(
        self,
        goal: str,
        workflow: WorkflowV2,
    ) -> dict[str, Any]:
        """使用 LLM 从自然语言中提取参数。"""
        param_descs = []
        for p in workflow.parameters:
            name = p.get("name", "")
            desc = p.get("description", "")
            p_type = p.get("type", "string")
            required = p.get("required", False)
            default = p.get("default", "")
            param_descs.append(
                f"- {name} ({p_type}{'*' if required else ''}): {desc}"
                + (f" [默认: {default}]" if default else "")
            )

        params_text = "\n".join(param_descs)

        response = await self.llm.chat(
            model_alias="fast",
            system=(
                "你是参数提取专家。从用户的自然语言中提取指定参数的值。\n"
                "输出纯 JSON 对象: {\"param_name\": \"value\", ...}\n"
                "如果某参数在用户输入中未提及，不要包含该参数。\n"
                "只输出 JSON，不要其他文字。"
            ),
            messages=[{
                "role": "user",
                "content": (
                    f"用户输入: {goal}\n\n"
                    f"需要提取的参数:\n{params_text}\n\n"
                    "请提取:"
                ),
            }],
            max_tokens=200,
            temperature=0.0,
            agent_id="_param_extractor",
        )

        import re as _re
        json_match = _re.search(r"\{[\s\S]*\}", response.content)
        if json_match:
            return json.loads(json_match.group())
        return {}

    # ── DAG 节点执行回调 ──────────────────────────────────

    async def _dag_execute_node(
        self,
        node: WorkflowNode,
        blackboard: BlackboardState,
        params: dict,
    ) -> StepResult:
        """
        DAG 引擎的节点执行回调。

        为每个 task 节点实例化 AgentRuntime 并执行。
        """
        from core.agent import AgentRuntime

        start = time.time()

        # 构建指令（注入用户目标、参数、上游输出作为上下文）
        instruction = node.instruction

        # 注入用户原始目标和提取的参数，让 Agent 理解完整上下文
        ctx_parts = []
        if blackboard.goal:
            ctx_parts.append(f"用户需求: {blackboard.goal}")
        if params:
            param_str = "、".join(f"{k}={v}" for k, v in params.items() if v)
            if param_str:
                ctx_parts.append(f"已知信息: {param_str}")
        if ctx_parts:
            instruction = "\n".join(ctx_parts) + "\n\n" + instruction

        if node.depends_on:
            dep_ctx = []
            for dep_id in node.depends_on:
                dep_data = blackboard.deliverables.get(dep_id)
                # 也尝试用 output key 查找
                if not dep_data:
                    # 遍历 deliverables 找 step_id 匹配的
                    for k, v in blackboard.deliverables.items():
                        if isinstance(v, dict) and v.get("step_id") == dep_id:
                            dep_data = v
                            break
                if dep_data:
                    val = dep_data.get("value", "") if isinstance(dep_data, dict) else str(dep_data)
                    dep_ctx.append(f"[{dep_id}]: {str(val)[:300]}")
            if dep_ctx:
                instruction += "\n\n[前序步骤结果]\n" + "\n".join(dep_ctx)

        # 获取 Agent 配置（按 agent > position > skill 匹配）
        agent_cfg = None
        if self.bundle:
            if node.agent:
                agent_cfg = self.bundle.get_agent(node.agent)
            # V7: Agent 未找到 → 尝试从岗位模板构建 AgentConfig
            if not agent_cfg and node.agent:
                try:
                    from core.workstation import WorkstationEngine
                    ws = WorkstationEngine(Path("profiles"))
                    pos = ws.get_position(self.bundle.profile.industry, node.agent)
                    if pos:
                        agent_cfg = ws.to_agent_config(pos)
                        logger.debug("V7 岗位回退: agent=%s → position=%s", node.agent, pos.display_name)
                except Exception:
                    pass
            if not agent_cfg and node.skill and self._skill_resolver:
                # 通过 SkillBasedResolver 匹配最佳 Agent
                agent_cfg = self._skill_resolver.resolve(node.skill)
            if not agent_cfg:
                agent_cfg = self.bundle.get_agent(self.bundle.default_agent)

        if not agent_cfg:
            return StepResult(
                step_id=node.id,
                agent_id=node.agent or "unknown",
                content=f"Agent '{node.agent}' 未找到",
                quality_decision="abort",
                duration=time.time() - start,
            )

        mission = Mission(
            id=f"dag-{node.id}",
            instruction=instruction,
            mode="solo",
            target_agent=agent_cfg.agent_id,
            context={"org_id": self._org_id} if self._org_id else {},
        )

        runtime = AgentRuntime(
            agent_config=agent_cfg,
            forge_config=self.forge_config,
            llm_client=self.llm,
            memory_store=self.memory_store,
            profile_bundle=self.bundle,
            tool_provider=self.tool_provider,
        )

        result = await runtime.execute(mission)
        duration = time.time() - start

        step_result = StepResult(
            step_id=node.id,
            agent_id=agent_cfg.agent_id,
            content=result.content,
            tokens_used=result.tokens_used,
            model=result.model_used,
            duration=duration,
        )

        # V4: Skill Tracking（DAG 路径）
        if self._skill_tracker and node.skill:
            try:
                current_level = agent_cfg.get_skill_level(node.skill)
                # DAG 节点没有 reflect 质量评分，用 7.0 作为默认 pass 分
                level_change = await self._skill_tracker.record_execution(
                    agent_id=agent_cfg.agent_id,
                    skill_id=node.skill,
                    quality_score=7.0,
                    duration=duration,
                    token_cost=result.tokens_used,
                    mission_id=f"dag-{node.id}",
                    step_id=node.id,
                    current_level=current_level,
                )
                if level_change and self.memory_store:
                    direction = "升级" if level_change["direction"] == "up" else "降级"
                    await self.memory_store.store(
                        agent_id=agent_cfg.agent_id,
                        content=(
                            f"技能 {node.skill} {direction}: "
                            f"lv{level_change['old_level']}→lv{level_change['new_level']} "
                            f"(最近{self._skill_tracker.WINDOW_SIZE}次平均{level_change['avg_score']}分)"
                        ),
                        type="long_term",
                        importance=0.9,
                        category="skill_milestone",
                        mission_id=f"dag-{node.id}",
                        org_id=self._org_id,
                    )
            except Exception as e:
                logger.warning("DAG Skill tracking 失败: %s", e)

        return step_result

    # ── Agent 卡住检测 ────────────────────────────────────

    _STUCK_PATTERNS = [
        re.compile(r"无法凭空"),
        re.compile(r"缺少必要"),
        re.compile(r"需要.{0,10}(信息|数据|产品|资料|内容)"),
        re.compile(r"没有.{0,10}(数据|信息|产品|资料|内容)"),
        re.compile(r"无法完成.{0,20}缺少"),
        re.compile(r"请(您|你)?提供"),
        re.compile(r"需要(您|你)?(先|提供|给)"),
        re.compile(r"I cannot proceed", re.IGNORECASE),
        re.compile(r"missing.{0,20}information", re.IGNORECASE),
        re.compile(r"unable to.{0,20}without", re.IGNORECASE),
    ]

    def _detect_stuck(self, content: str) -> str | None:
        """
        检测 Agent 输出是否表明无法继续执行。

        Returns:
            如果卡住，返回 agent 原文作为提示语；否则返回 None。
        """
        if not content or len(content) < 10:
            return None

        text = content[:500]
        for pattern in self._STUCK_PATTERNS:
            if pattern.search(text):
                prompt = text[:200].strip()
                if len(text) > 200:
                    prompt += "..."
                return prompt
        return None

    @staticmethod
    def _extract_stuck_ask(content: str, agent_name: str) -> str:
        """
        从 Agent 卡住输出中提取精简的补充信息提示。

        不输出 Agent 的冗长原文，而是提取关键缺失项，
        生成简短的用户提示语（不超过 80 字）。
        """
        # 提取 Agent 提到的需要用户提供的具体信息
        import re
        asks: list[str] = []

        # 匹配 "需要您提供XXX" / "请提供XXX" / "缺少XXX"
        for m in re.finditer(r"(?:需要|请|缺少).{0,5}(?:提供|补充|确认|告知).{0,30}?(?=[。\n；;]|$)", content[:500]):
            item = m.group().strip().rstrip("。；;，,")
            if 4 < len(item) < 50:
                asks.append(item)

        # 匹配编号列表 "1. XXX" / "- XXX"
        for m in re.finditer(r"(?:\d+[.、]\s*|[-·]\s*)(.{2,40}?)(?=[。\n；;]|$)", content[:500]):
            item = m.group(1).strip().rstrip("。；;，,")
            if 2 < len(item) < 40 and item not in asks:
                asks.append(item)

        if asks:
            items = "、".join(asks[:3])
            return f"{agent_name} 需要补充: {items}"

        # fallback: 取第一句话精简
        first_line = content.split("\n")[0].strip()[:60]
        if len(first_line) > 50:
            first_line = first_line[:50] + "..."
        return f"{agent_name} 需要更多信息才能继续"

    # ── DAG 执行入口 ──────────────────────────────────────

    async def run_mission_dag(
        self,
        goal: str,
        workflow: WorkflowV2,
        blackboard: BlackboardState | None = None,
        params: dict | None = None,
    ) -> MissionResult:
        """
        通过 DAG 引擎执行 V2 工作流。

        Args:
            goal: 任务目标
            workflow: V2 工作流定义
            blackboard: 可选的共享 Blackboard
            params: 工作流参数

        Returns:
            MissionResult
        """
        start_time = time.time()

        if blackboard is None:
            mission_id = uuid.uuid4().hex[:12]
            blackboard = BlackboardState(
                mission_id=mission_id,
                goal=goal,
                status="executing",
            )

        mission_id = blackboard.mission_id

        # 子流程解析
        def resolve_wf(name: str) -> WorkflowV2 | None:
            if self.bundle:
                return self.bundle.get_workflow_v2(name)
            return None

        engine = DAGEngine(
            workflow,
            self._dag_execute_node,
            resolve_workflow_fn=resolve_wf,
            event_callback=self._dag_event_callback,
        )

        dag_state = await engine.run(mission_id, blackboard, params or {})

        duration = time.time() - start_time

        # 汇总结果
        results = []
        total_tokens = 0
        final_content = ""

        for node in workflow.nodes:
            ne = dag_state.node_states.get(node.id)
            if ne and ne.result:
                results.append({
                    "step_id": ne.result.step_id,
                    "agent_id": ne.result.agent_id,
                    "content": ne.result.content,
                    "tokens_used": ne.result.tokens_used,
                    "model": ne.result.model,
                    "duration": ne.result.duration,
                })
                total_tokens += ne.result.tokens_used
                final_content = ne.result.content  # 最后完成的节点内容

        status = dag_state.status
        if status == "paused":
            # 创建审批请求用于恢复
            try:
                from core.approval import ApprovalManager
                data_dir = getattr(self, '_data_dir', None) or "data"
                approval_mgr = ApprovalManager(data_dir)
                waiting = [
                    nid for nid, ne in dag_state.node_states.items()
                    if ne.status == NodeStatus.WAITING
                ]
                for nid in waiting:
                    node = workflow.get_node(nid)
                    summary, analysis, deliverables = ApprovalManager.summarize_deliverables(
                        blackboard, nid, workflow.nodes,
                    )
                    approval_mgr.create_request(
                        mission_id=mission_id,
                        node_id=nid,
                        workflow_name=workflow.name,
                        agent_id=node.agent if node else "",
                        summary=summary,
                        full_analysis=analysis,
                        deliverables=deliverables,
                        org_id=self._org_id,
                    )
                    approval_mgr.register_engine(mission_id, engine)
            except Exception as e:
                logger.warning("创建审批请求失败: %s", e)
            status = "paused"
        elif status != "completed":
            status = "failed"

        return MissionResult(
            mission_id=mission_id,
            status=status,
            content=final_content,
            results=results,
            tokens_used=total_tokens,
            duration=duration,
            trace=[engine.get_execution_summary()],
        )

    async def run_mission_stream_dag(
        self,
        goal: str,
        workflow: WorkflowV2,
        blackboard: BlackboardState | None = None,
        params: dict | None = None,
    ):
        """
        流式 DAG 执行，yield SSE 事件。

        事件类型:
        - dag_plan: DAG 计划（节点列表、层级、并行关系）
        - dag_node_start: 节点开始执行
        - dag_node_done: 节点完成
        - dag_node_skip: 节点被跳过
        - dag_approval: 审批暂停
        - delta: 最终内容
        - done: 完成
        """
        start_time = time.time()
        mission_id = uuid.uuid4().hex[:12]

        if blackboard is None:
            blackboard = BlackboardState(
                mission_id=mission_id,
                goal=goal,
                status="executing",
            )

        # 发送 DAG 计划
        layers = topological_sort(workflow)
        plan_nodes = []
        for node in workflow.nodes:
            agent_name = node.agent or node.skill or "system"
            if self.bundle and node.agent:
                acfg = self.bundle.get_agent(node.agent)
                if acfg:
                    agent_name = acfg.name
            plan_nodes.append({
                "id": node.id,
                "type": node.type,
                "agent": agent_name,
                "instruction": node.instruction[:80],
                "depends_on": node.depends_on,
            })

        yield {
            "event": "dag_plan",
            "mission_id": mission_id,
            "workflow": workflow.name,
            "layers": layers,
            "nodes": plan_nodes,
            "total": len(workflow.nodes),
        }

        # 同时发送 plan_ready 事件（前端 StepCard 渲染所需）
        node_index_map = {node["id"]: i for i, node in enumerate(plan_nodes)}
        yield {
            "event": "plan_ready",
            "mission_id": mission_id,
            "plan_source": "dag",
            "steps": [
                {
                    "step_id": node["id"],
                    "step_index": i,
                    "agent_id": node.get("agent", "system"),
                    "agent_name": node["agent"],
                    "instruction": node["instruction"],
                }
                for i, node in enumerate(plan_nodes)
            ],
        }

        # 包装执行函数以发送实时事件
        event_queue: list[dict] = []

        async def tracked_execute(node, bb, prms):
            agent_name = node.agent or node.skill or "system"
            if self.bundle and node.agent:
                acfg = self.bundle.get_agent(node.agent)
                if acfg:
                    agent_name = acfg.name

            event_queue.append({
                "event": "dag_node_start",
                "node_id": node.id,
                "type": node.type,
                "agent": agent_name,
            })

            result = await self._dag_execute_node(node, bb, prms)

            # ── 卡住检测: Agent 表示无法继续时转为人工输入 ──
            stuck_prompt = self._detect_stuck(result.content)
            if stuck_prompt:
                # 精简提示：只提取 Agent 实际需要的信息点，不输出冗长原文
                concise_prompt = self._extract_stuck_ask(result.content, agent_name)
                event_queue.append({
                    "event": "dag_stuck_input",
                    "node_id": node.id,
                    "agent": result.agent_id,
                    "agent_name": agent_name,
                    "mission_id": mission_id,
                    "input_schema": [{
                        "name": "user_input",
                        "type": "textarea",
                        "label": "请提供所需信息",
                        "required": True,
                    }],
                    "input_prompt": concise_prompt,
                })
                result.quality_decision = "stuck"
                return result

            event_queue.append({
                "event": "dag_node_done",
                "node_id": node.id,
                "agent": result.agent_id,
                "agent_name": agent_name,
                "content_preview": result.content[:100] if result.content else "",
                "content": result.content or "",
                "tokens_used": result.tokens_used,
                "duration_ms": int(result.duration * 1000),
                "model": result.model or "",
            })

            return result

        def resolve_wf(name):
            if self.bundle:
                return self.bundle.get_workflow_v2(name)
            return None

        engine = DAGEngine(workflow, tracked_execute, resolve_workflow_fn=resolve_wf, event_callback=self._dag_event_callback)

        # 因为 DAG 引擎的调度循环是同步的（内部 await），
        # 无法在执行过程中 yield events。所以我们在执行完成后批量发送。
        # 未来可改为 async generator 模式。
        dag_state = await engine.run(mission_id, blackboard, params or {})

        # 发送收集的事件，同时翻译为前端兼容的 step 事件
        for ev in event_queue:
            yield ev
            if ev["event"] == "dag_node_start":
                yield {
                    "event": "step_start",
                    "step_id": ev["node_id"],
                    "step_index": node_index_map.get(ev["node_id"], 0),
                    "total_steps": len(plan_nodes),
                    "agent_id": ev.get("agent", "system"),
                    "agent_name": ev.get("agent", "system"),
                    "instruction": "",
                }
            elif ev["event"] == "dag_node_done":
                yield {
                    "event": "step_done",
                    "step_id": ev["node_id"],
                    "step_index": node_index_map.get(ev["node_id"], 0),
                    "agent_id": ev.get("agent", ""),
                    "agent_name": ev.get("agent_name", ev.get("agent", "")),
                    "content": ev.get("content", ev.get("content_preview", "")),
                    "tokens_used": ev.get("tokens_used", 0),
                    "model": ev.get("model", ""),
                    "duration_ms": ev.get("duration_ms", 0),
                }
            elif ev["event"] == "dag_stuck_input":
                # 翻译为前端已有的 dag_human_input 格式
                yield {
                    "event": "dag_human_input",
                    "node_id": ev["node_id"],
                    "mission_id": ev["mission_id"],
                    "input_schema": ev["input_schema"],
                    "input_prompt": ev["input_prompt"],
                }

        # 发送跳过节点
        for node_id in dag_state.skipped_nodes:
            yield {
                "event": "dag_node_skip",
                "node_id": node_id,
            }

        # 暂停处理 — 区分审批节点和人工输入节点
        if dag_state.status == "paused":
            waiting = [
                nid for nid, ne in dag_state.node_states.items()
                if ne.status == NodeStatus.WAITING
            ]

            # 分类等待节点
            approval_waiting = []
            human_input_waiting = []
            stuck_waiting = []
            for nid in waiting:
                node = workflow.get_node(nid)
                if node and node.type == "human_input":
                    human_input_waiting.append(nid)
                elif node and node.type == "task":
                    # task 节点处于 WAITING = 卡住检测触发的
                    stuck_waiting.append(nid)
                else:
                    approval_waiting.append(nid)

            # ── 处理审批节点 ──
            approval_requests = []
            if approval_waiting:
                try:
                    from core.approval import ApprovalManager
                    data_dir = getattr(self, '_data_dir', None) or "data"
                    approval_mgr = ApprovalManager(data_dir)

                    for node_id in approval_waiting:
                        node = workflow.get_node(node_id)
                        agent_name = ""
                        if node and node.agent and self.bundle:
                            acfg = self.bundle.get_agent(node.agent)
                            if acfg:
                                agent_name = acfg.name

                        summary, analysis, deliverables = ApprovalManager.summarize_deliverables(
                            blackboard, node_id, workflow.nodes,
                        )

                        req = approval_mgr.create_request(
                            mission_id=mission_id,
                            node_id=node_id,
                            workflow_name=workflow.name,
                            agent_id=node.agent if node else "",
                            agent_name=agent_name or (node.agent if node else "system"),
                            summary=summary,
                            full_analysis=analysis,
                            deliverables=deliverables,
                            org_id=self._org_id,
                        )

                        approval_mgr.register_engine(mission_id, engine)

                        approval_requests.append({
                            "id": req.id,
                            "node_id": node_id,
                            "summary": req.summary,
                            "agent_name": req.agent_name,
                            "deliverables": req.deliverables,
                        })
                except Exception as e:
                    logger.warning("创建审批请求失败: %s", e)

                yield {
                    "event": "dag_approval",
                    "waiting_nodes": approval_waiting,
                    "approval_requests": approval_requests,
                }

            # ── 处理人工输入节点 ──
            human_input_requests = []
            if human_input_waiting:
                try:
                    from core.approval import ApprovalManager
                    data_dir = getattr(self, '_data_dir', None) or "data"
                    approval_mgr = ApprovalManager(data_dir)

                    for node_id in human_input_waiting:
                        node = workflow.get_node(node_id)
                        if not node:
                            continue

                        # 注册 engine 以便提交后恢复
                        approval_mgr.register_engine(mission_id, engine)

                        hi_req = {
                            "node_id": node_id,
                            "mission_id": mission_id,
                            "input_schema": node.input_schema,
                            "input_prompt": node.input_prompt or "请提供所需信息",
                        }
                        human_input_requests.append(hi_req)

                        yield {
                            "event": "dag_human_input",
                            **hi_req,
                        }
                except Exception as e:
                    logger.warning("创建人工输入请求失败: %s", e)

            # ── 处理卡住的 task 节点 ──
            if stuck_waiting:
                try:
                    from core.approval import ApprovalManager
                    data_dir = getattr(self, '_data_dir', None) or "data"
                    approval_mgr = ApprovalManager(data_dir)
                    # 注册 engine 以便用户提交后恢复执行
                    approval_mgr.register_engine(mission_id, engine)
                except Exception as e:
                    logger.warning("Stuck 节点 engine 注册失败: %s", e)

            # 发送暂停提示 + done 事件
            completed_count = sum(
                1 for ne in dag_state.node_states.values()
                if ne.status == NodeStatus.COMPLETED
            )

            pause_parts = []
            if approval_requests:
                names = ", ".join(
                    r.get("agent_name", r.get("node_id", ""))
                    for r in approval_requests
                )
                pause_parts.append(f"等待 **{names}** 审批")
            if human_input_requests or stuck_waiting:
                pause_parts.append("等待用户补充信息")

            pause_reason = "、".join(pause_parts) if pause_parts else "等待操作"
            pause_msg = (
                f"\n\n---\n"
                f"已完成 {completed_count}/{len(workflow.nodes)} 个节点，"
                f"{pause_reason}后继续执行。"
            )
            yield {"event": "delta", "content": pause_msg}

            duration = time.time() - start_time
            total_tokens = sum(
                ne.result.tokens_used
                for ne in dag_state.node_states.values()
                if ne.result
            )
            yield {
                "event": "done",
                "mission_id": mission_id,
                "agent_id": "_dag_planner",
                "agent_name": "DAG 规划器",
                "model": "dag",
                "tokens_used": total_tokens,
                "duration_ms": int(duration * 1000),
                "content": "",
                "dag_status": "paused",
            }
            return

        # 汇总
        duration = time.time() - start_time
        total_tokens = sum(
            ne.result.tokens_used
            for ne in dag_state.node_states.values()
            if ne.result
        )

        # 最终内容
        final_content = ""
        for node in workflow.nodes:
            ne = dag_state.node_states.get(node.id)
            if ne and ne.result and ne.status == NodeStatus.COMPLETED:
                final_content = ne.result.content

        if final_content:
            chunk_size = 80
            for i in range(0, len(final_content), chunk_size):
                yield {"event": "delta", "content": final_content[i:i + chunk_size]}

        yield {
            "event": "done",
            "mission_id": mission_id,
            "agent_id": "_dag_planner",
            "agent_name": "DAG 规划器",
            "model": "dag",
            "tokens_used": total_tokens,
            "duration_ms": int(duration * 1000),
            "content": final_content,
            "dag_summary": engine.get_execution_summary(),
        }

    # ── Plan-Act-Reflect 主循环 ──────────────────────────

    async def run_mission(
        self,
        goal: str,
        constraints: dict | None = None,
        blackboard: BlackboardState | None = None,
    ) -> MissionResult:
        """
        执行 Plan-Act-Reflect 完整循环。

        Args:
            goal: 任务目标
            constraints: 约束条件
            blackboard: 可选的共享 Blackboard

        Returns:
            MissionResult
        """
        start_time = time.time()
        mission_id = uuid.uuid4().hex[:12]
        all_step_results: list[dict] = []
        total_tokens = 0
        trace: list[dict] = []

        # 初始化 Blackboard
        if blackboard is None:
            blackboard = BlackboardState(
                mission_id=mission_id,
                goal=goal,
                status="planning",
            )

        # 1. Plan
        plan = await self.plan(goal, constraints)

        # 1.5 如果匹配到 DAG 工作流，走 DAG 路径（含参数提取）
        if plan.source in ("dag", "dag_ref") and hasattr(plan, "_workflow_v2"):
            wf_v2 = plan._workflow_v2
            params = await self.extract_workflow_params(goal, wf_v2)
            # 参数写入 Blackboard
            if params:
                for k, v in params.items():
                    blackboard.deliverables[k] = {"value": v, "author": "user", "step_id": "params"}
            return await self.run_mission_dag(goal, wf_v2, blackboard, params)

        # 1.6 单步计划 → 轻量执行，跳过 Reflect 循环
        if len(plan.steps) == 1:
            step = plan.steps[0]
            logger.info(
                "单步计划轻量执行: agent=%s source=%s",
                step.agent_id, plan.source,
            )
            blackboard.status = "executing"
            step_result = await self.execute_step(step, mission_id, blackboard)
            duration = time.time() - start_time
            return MissionResult(
                mission_id=mission_id,
                status="completed" if step_result.content else "failed",
                content=step_result.content,
                results=[{
                    "step_id": step_result.step_id,
                    "agent_id": step_result.agent_id,
                    "content": step_result.content,
                    "tokens_used": step_result.tokens_used,
                }],
                tokens_used=step_result.tokens_used,
                duration=duration,
            )

        logger.info(
            "计划生成: goal='%s' steps=%d source=%s",
            goal[:50], len(plan.steps), plan.source,
        )
        trace.append({
            "phase": "plan",
            "steps": len(plan.steps),
            "source": plan.source,
            "step_ids": [s.step_id for s in plan.steps],
        })

        blackboard.status = "executing"

        # 2. Act-Reflect 循环
        loop_count = 0
        final_content = ""

        while not plan.is_complete() and loop_count < self.max_steps:
            loop_count += 1
            step = plan.next_step()
            if step is None:
                break

            logger.info(
                "执行步骤 %d/%d: step=%s agent=%s",
                plan.current_index + 1, len(plan.steps),
                step.step_id, step.agent_id,
            )

            # Act
            step_result = await self.execute_step(step, mission_id, blackboard)
            total_tokens += step_result.tokens_used

            all_step_results.append({
                "step_id": step_result.step_id,
                "agent_id": step_result.agent_id,
                "content": step_result.content,
                "tokens_used": step_result.tokens_used,
                "model": step_result.model,
                "quality_score": step_result.quality_score,
                "quality_decision": step_result.quality_decision,
                "duration": step_result.duration,
            })

            # 写入 Blackboard
            if step.output_key:
                blackboard.deliverables[step.output_key] = {
                    "value": step_result.content,
                    "author": step.agent_id,
                    "step_id": step.step_id,
                }

            # Reflect
            reflection = await self.reflect(goal, plan, step_result, blackboard)

            # V4: 将质量评分回写到 StepResult
            if reflection.quality_score is not None:
                step_result.quality_score = reflection.quality_score
                step_result.quality_decision = reflection.decision

            # V4: Skill Tracking — 记录技能执行并检查升降级
            await self._track_skill_execution(
                step, step_result, mission_id, reflection.quality_score,
            )

            trace.append({
                "phase": "act-reflect",
                "step_id": step.step_id,
                "agent_id": step.agent_id,
                "decision": reflection.decision,
                "quality_score": reflection.quality_score,
                "feedback": reflection.feedback,
            })

            # 根据反思决策分支
            if reflection.decision == "continue":
                final_content = step_result.content
                plan.advance()

            elif reflection.decision == "retry":
                if step.retry_count >= self.max_retries:
                    logger.warning(
                        "步骤 %s 重试次数超限 (%d)，跳过",
                        step.step_id, self.max_retries,
                    )
                    final_content = step_result.content
                    plan.advance()
                else:
                    plan.requeue(step, reflection.feedback)
                    logger.info("步骤 %s retry #%d", step.step_id, step.retry_count)

            elif reflection.decision == "replan":
                logger.info("触发 replan: %s", reflection.feedback)
                try:
                    new_plan = await self._revise_plan(plan, reflection.feedback, blackboard)
                    plan = new_plan
                    trace.append({
                        "phase": "replan",
                        "new_steps": len(plan.steps),
                        "reason": reflection.feedback,
                    })
                except Exception as e:
                    logger.warning("Replan 失败: %s", e)
                    plan.advance()

            elif reflection.decision == "abort":
                logger.warning("任务中止: %s", reflection.feedback)
                blackboard.status = "aborted"
                duration = time.time() - start_time
                return MissionResult(
                    mission_id=mission_id,
                    status="aborted",
                    content=reflection.feedback,
                    results=all_step_results,
                    tokens_used=total_tokens,
                    duration=duration,
                    trace=trace,
                )

            elif reflection.decision == "done":
                final_content = step_result.content
                break

        # 完成
        blackboard.status = "completed"
        duration = time.time() - start_time

        # 汇总最终内容
        if not final_content and all_step_results:
            final_content = all_step_results[-1].get("content", "")

        logger.info(
            "Mission 完成: id=%s steps=%d tokens=%d duration=%.1fs",
            mission_id, len(all_step_results), total_tokens, duration,
        )

        return MissionResult(
            mission_id=mission_id,
            status="completed",
            content=final_content,
            results=all_step_results,
            tokens_used=total_tokens,
            duration=duration,
            trace=trace,
        )

    # ── 流式执行（实时进度反馈） ────────────────────────────

    async def run_mission_stream(
        self,
        goal: str,
        constraints: dict | None = None,
        blackboard: BlackboardState | None = None,
    ):
        """
        流式 Plan-Act-Reflect 循环，实时 yield SSE 进度事件。

        利用前端已支持的事件类型:
        - delta: 实时文本（计划概览、进度提示）
        - tool_start: 步骤开始（显示当前 Agent 和任务）
        - tool_result: 步骤完成（显示摘要）
        - done / error: 结束
        """
        start_time = time.time()
        mission_id = uuid.uuid4().hex[:12]
        all_step_results: list[dict] = []
        total_tokens = 0

        if blackboard is None:
            blackboard = BlackboardState(
                mission_id=mission_id,
                goal=goal,
                status="planning",
            )

        # ── 1. Plan ──
        plan_t0 = time.time()
        plan = await self.plan(goal, constraints)
        plan_elapsed = time.time() - plan_t0
        logger.info("规划阶段完成: source=%s, steps=%d, 耗时=%.1fs", plan.source, len(plan.steps), plan_elapsed)

        # 仅对多步计划/工作流显示"执行计划"标题
        if plan.source not in ("direct", "manual") or len(plan.steps) > 1:
            yield {"event": "delta", "content": "📋 **正在制定执行计划...**\n\n"}

        # 1.5 如果匹配到 DAG 工作流，走 DAG 流式路径（含参数提取）
        if plan.source in ("dag", "dag_ref") and hasattr(plan, "_workflow_v2"):
            wf_v2 = plan._workflow_v2
            param_t0 = time.time()
            params = await self.extract_workflow_params(goal, wf_v2)
            logger.info("参数提取完成: 耗时=%.1fs, params=%d", time.time() - param_t0, len(params))
            if params:
                for k, v in params.items():
                    blackboard.deliverables[k] = {"value": v, "author": "user", "step_id": "params"}
            async for event in self.run_mission_stream_dag(
                goal, wf_v2, blackboard, params,
            ):
                yield event
            return

        # 1.6 单步计划 → 轻量执行，跳过 Reflect 循环
        if len(plan.steps) == 1:
            step = plan.steps[0]
            agent_name = step.agent_id
            if self.bundle:
                acfg = self.bundle.get_agent(step.agent_id)
                if acfg:
                    agent_name = acfg.name

            logger.info(
                "流式单步轻量执行: agent=%s source=%s",
                step.agent_id, plan.source,
            )

            # 直接流式执行，不走 Reflect
            async for event in self.execute_step_stream(
                step, mission_id, blackboard,
                step_index=0, total_steps=1,
            ):
                yield event

            duration = time.time() - start_time
            total_tokens = 0
            step_content = ""
            if step.output_key and step.output_key in blackboard.deliverables:
                d = blackboard.deliverables[step.output_key]
                step_content = d.get("value", "") if isinstance(d, dict) else str(d)

            yield {
                "event": "done",
                "mission_id": mission_id,
                "agent_id": step.agent_id,
                "agent_name": agent_name,
                "model": plan.source,
                "tokens_used": total_tokens,
                "duration_ms": int(duration * 1000),
                "content": step_content,
            }
            return

        logger.info(
            "流式计划生成: goal='%s' steps=%d source=%s",
            goal[:50], len(plan.steps), plan.source,
        )

        # 向前端展示计划步骤
        plan_lines = []
        for i, s in enumerate(plan.steps):
            agent_name = s.agent_id
            if self.bundle:
                acfg = self.bundle.get_agent(s.agent_id)
                if acfg:
                    agent_name = acfg.name
            plan_lines.append(f"  {i+1}. **{agent_name}**: {s.instruction[:60]}")

        plan_text = (
            f"已生成 {len(plan.steps)} 步执行计划（{plan.source}）：\n"
            + "\n".join(plan_lines)
            + "\n\n"
        )
        yield {"event": "delta", "content": plan_text}

        # 发送结构化计划数据，前端用于初始化 StepCard
        plan_steps_data = []
        for i, s in enumerate(plan.steps):
            a_name = s.agent_id
            if self.bundle:
                a_cfg = self.bundle.get_agent(s.agent_id)
                if a_cfg:
                    a_name = a_cfg.name
            plan_steps_data.append({
                "step_id": s.step_id,
                "step_index": i,
                "agent_id": s.agent_id,
                "agent_name": a_name,
                "instruction": s.instruction[:80],
            })

        yield {
            "event": "plan_ready",
            "mission_id": mission_id,
            "plan_source": plan.source,
            "steps": plan_steps_data,
        }

        blackboard.status = "executing"

        # ── 2. Act-Reflect 循环 ──
        loop_count = 0
        final_content = ""

        while not plan.is_complete() and loop_count < self.max_steps:
            loop_count += 1
            step = plan.next_step()
            if step is None:
                break

            # 获取 Agent 名称
            agent_name = step.agent_id
            if self.bundle:
                acfg = self.bundle.get_agent(step.agent_id)
                if acfg:
                    agent_name = acfg.name

            progress = f"{plan.current_index + 1}/{len(plan.steps)}"

            logger.info(
                "流式执行步骤 %s: step=%s agent=%s",
                progress, step.step_id, step.agent_id,
            )

            # Act — 流式执行步骤，实时推送 step_ 事件
            step_content = ""
            step_tokens = 0
            step_model = ""
            step_duration_ms = 0
            step_error = False

            try:
                async for step_event in self.execute_step_stream(
                    step, mission_id, blackboard,
                    step_index=plan.current_index,
                    total_steps=len(plan.steps),
                ):
                    yield step_event  # 透传给前端

                    if step_event.get("event") == "step_done":
                        step_content = step_event.get("content", "")
                        step_tokens = step_event.get("tokens_used", 0)
                        step_model = step_event.get("model", "")
                        step_duration_ms = step_event.get("duration_ms", 0)
                        step_error = step_event.get("error", False)
            except Exception as e:
                logger.error(
                    "run_mission_stream 步骤执行异常: step=%s error=%s",
                    step.step_id, e,
                )
                step_content = f"步骤执行出错: {e}"
                step_error = True
                # 发出 step_done 确保前端不卡住
                yield {
                    "event": "step_done",
                    "step_id": step.step_id,
                    "step_index": plan.current_index,
                    "agent_id": step.agent_id,
                    "agent_name": step.agent_id,
                    "content": step_content,
                    "tokens_used": 0,
                    "model": "",
                    "duration_ms": 0,
                    "error": True,
                }

            # 构建 StepResult（供 reflect 使用）
            step_result = StepResult(
                step_id=step.step_id,
                agent_id=step.agent_id,
                content=step_content,
                tokens_used=step_tokens,
                model=step_model,
                duration=step_duration_ms / 1000,
            )
            total_tokens += step_result.tokens_used

            all_step_results.append({
                "step_id": step_result.step_id,
                "agent_id": step_result.agent_id,
                "content": step_result.content,
                "tokens_used": step_result.tokens_used,
                "model": step_result.model,
                "duration": step_result.duration,
            })

            # 写入 Blackboard
            if step.output_key:
                blackboard.deliverables[step.output_key] = {
                    "value": step_result.content,
                    "author": step.agent_id,
                    "step_id": step.step_id,
                }

            # Reflect
            reflection = await self.reflect(goal, plan, step_result, blackboard)

            # V4: 将质量评分回写到 StepResult（流式路径）
            if reflection.quality_score is not None:
                step_result.quality_score = reflection.quality_score
                step_result.quality_decision = reflection.decision

            # V4: Skill Tracking — 记录技能执行并检查升降级（流式路径）
            await self._track_skill_execution(
                step, step_result, mission_id, reflection.quality_score,
            )

            # 通知前端反思结果
            yield {
                "event": "step_reflect",
                "step_id": step.step_id,
                "decision": reflection.decision,
                "feedback": (reflection.feedback or "")[:100],
                "quality_score": reflection.quality_score,
            }

            # 根据反思决策分支
            if reflection.decision == "continue":
                final_content = step_result.content
                plan.advance()

            elif reflection.decision == "retry":
                if step.retry_count >= self.max_retries:
                    logger.warning(
                        "步骤 %s 重试次数超限 (%d)，跳过",
                        step.step_id, self.max_retries,
                    )
                    final_content = step_result.content
                    plan.advance()
                else:
                    plan.requeue(step, reflection.feedback)
                    yield {"event": "delta", "content": f"\n⚠️ 步骤重试: {reflection.feedback[:80]}\n"}
                    logger.info("步骤 %s retry #%d", step.step_id, step.retry_count)

            elif reflection.decision == "replan":
                yield {"event": "delta", "content": f"\n🔄 重新规划: {reflection.feedback[:80]}\n"}
                logger.info("触发 replan: %s", reflection.feedback)
                try:
                    new_plan = await self._revise_plan(plan, reflection.feedback, blackboard)
                    plan = new_plan
                except Exception as e:
                    logger.warning("Replan 失败: %s", e)
                    plan.advance()

            elif reflection.decision == "abort":
                logger.warning("任务中止: %s", reflection.feedback)
                blackboard.status = "aborted"
                yield {"event": "delta", "content": f"\n❌ 任务中止: {reflection.feedback}\n"}
                yield {"event": "error", "content": reflection.feedback}
                return

            elif reflection.decision == "done":
                final_content = step_result.content
                break

        # ── 3. 完成 ──
        blackboard.status = "completed"
        duration = time.time() - start_time

        if not final_content and all_step_results:
            final_content = all_step_results[-1].get("content", "")

        # 输出最终内容
        if final_content:
            yield {"event": "delta", "content": "\n\n"}
            chunk_size = 80
            for i in range(0, len(final_content), chunk_size):
                yield {"event": "delta", "content": final_content[i:i + chunk_size]}

        logger.info(
            "流式 Mission 完成: id=%s steps=%d tokens=%d duration=%.1fs",
            mission_id, len(all_step_results), total_tokens, duration,
        )

        yield {
            "event": "done",
            "mission_id": mission_id,
            "agent_id": "_planner",
            "agent_name": "规划器",
            "model": "planner",
            "tokens_used": total_tokens,
            "duration_ms": int(duration * 1000),
            "content": final_content,
        }

    # ── V4: Skill Tracking ───────────────────────────────────

    async def _track_skill_execution(
        self,
        step: PlanStep,
        step_result: "StepResult",
        mission_id: str,
        quality_score: float | None,
    ) -> None:
        """记录技能执行并检查升降级，失败时静默跳过。"""
        if not self._skill_tracker or quality_score is None:
            return
        try:
            from core.skill_tracker import infer_skill_id

            # 推断 skill_id
            skill_id = step.skill_id
            if not skill_id and self.bundle:
                agent_cfg = self.bundle.get_agent(step.agent_id)
                if agent_cfg:
                    skill_loader = getattr(self.bundle, "skill_loader", None)
                    skill_id = infer_skill_id(agent_cfg, step.instruction, skill_loader) or ""

            if not skill_id:
                return

            # 获取当前等级
            current_level = 1
            if self.bundle:
                agent_cfg = self.bundle.get_agent(step.agent_id)
                if agent_cfg:
                    current_level = agent_cfg.get_skill_level(skill_id)

            level_change = await self._skill_tracker.record_execution(
                agent_id=step.agent_id,
                skill_id=skill_id,
                quality_score=quality_score,
                duration=step_result.duration or 0.0,
                token_cost=step_result.tokens_used,
                mission_id=mission_id,
                step_id=step.step_id,
                current_level=current_level,
            )

            if level_change and self.memory_store:
                direction = "升级" if level_change["direction"] == "up" else "降级"
                await self.memory_store.store(
                    agent_id=step.agent_id,
                    content=(
                        f"技能 {skill_id} {direction}: "
                        f"lv{level_change['old_level']}→lv{level_change['new_level']} "
                        f"(最近{self._skill_tracker.WINDOW_SIZE}次平均{level_change['avg_score']}分)"
                    ),
                    type="long_term",
                    importance=0.9,
                    category="skill_milestone",
                    mission_id=mission_id,
                    org_id=self._org_id,
                )
                logger.info(
                    "技能%s: agent=%s skill=%s lv%d→lv%d",
                    direction, step.agent_id, skill_id,
                    level_change["old_level"], level_change["new_level"],
                )
        except Exception as e:
            logger.warning("Skill tracking 失败: %s", e)

    # ── Reflect ─────────────────────────────────────────────

    async def reflect(
        self,
        goal: str,
        plan: ExecutionPlan,
        step_result: StepResult,
        blackboard: BlackboardState,
    ) -> Reflection:
        """
        反思: 评估当前步骤结果，决定下一步行动。

        1. QualityGate 评估
        2. 检查 Blackboard 是否有 blocker
        3. 判断是否完成
        """
        # 1. 质量评估
        use_llm = (plan.source == "llm")  # LLM 规划的任务用 LLM 评分
        quality = await self.quality_gate.evaluate(
            mission_goal=goal,
            step_result=step_result,
            use_llm=use_llm,
        )

        # 质量不通过 → 按 quality 决策
        if quality.decision == "retry":
            return Reflection(
                decision="retry",
                feedback=quality.feedback,
                quality_score=quality.score,
            )
        if quality.decision == "abort":
            return Reflection(
                decision="abort",
                feedback=quality.feedback,
                quality_score=quality.score,
            )

        # 2. 检查 Blackboard blocker
        if blackboard.blockers:
            active_blockers = [
                b for b in blackboard.blockers
                if not b.get("resolved", False)
            ]
            if active_blockers:
                blocker_desc = "; ".join(b.get("desc", "") for b in active_blockers)
                return Reflection(
                    decision="replan",
                    feedback=f"Blackboard 有阻塞: {blocker_desc}",
                    quality_score=quality.score,
                )

        # 3. 判断是否已完成全部步骤
        if plan.current_index >= len(plan.steps) - 1:
            return Reflection(
                decision="done",
                feedback="所有步骤已完成",
                quality_score=quality.score,
            )

        # 继续
        return Reflection(
            decision="continue",
            feedback="",
            quality_score=quality.score,
        )

    # ── 步骤执行 ────────────────────────────────────────────

    async def execute_step(
        self,
        step: PlanStep,
        mission_id: str,
        blackboard: BlackboardState,
    ) -> StepResult:
        """
        执行计划中的一个步骤。

        实例化目标 Agent 的 Runtime 并执行任务。
        """
        from core.agent import AgentRuntime

        start = time.time()

        # 构建指令（附带上下文）
        instruction = step.instruction
        if step.feedback:
            instruction += f"\n\n[上次反馈] {step.feedback}"

        # 附带依赖步骤的输出
        if step.depends_on:
            dep_context = []
            for dep_id in step.depends_on:
                dep_data = blackboard.deliverables.get(dep_id)
                if dep_data:
                    dep_context.append(f"[{dep_id}]: {str(dep_data.get('value', ''))[:200]}")
            if dep_context:
                instruction += "\n\n[前序步骤结果]\n" + "\n".join(dep_context)

        # 获取 Agent 配置
        agent_cfg = None
        if self.bundle:
            agent_cfg = self.bundle.get_agent(step.agent_id)

        if not agent_cfg:
            return StepResult(
                step_id=step.step_id,
                agent_id=step.agent_id,
                content=f"Agent '{step.agent_id}' 未找到",
                quality_decision="abort",
                duration=time.time() - start,
            )

        # 构建 Mission
        mission = Mission(
            id=f"{mission_id}-{step.step_id}",
            instruction=instruction,
            mode="solo",
            target_agent=step.agent_id,
            context={"org_id": self._org_id} if self._org_id else {},
        )

        # 实例化 Runtime（注入 ToolProvider）
        runtime = AgentRuntime(
            agent_config=agent_cfg,
            forge_config=self.forge_config,
            llm_client=self.llm,
            memory_store=self.memory_store,
            profile_bundle=self.bundle,
            tool_provider=self.tool_provider,
        )

        # 执行
        result = await runtime.execute(mission)
        duration = time.time() - start

        return StepResult(
            step_id=step.step_id,
            agent_id=step.agent_id,
            content=result.content,
            tokens_used=result.tokens_used,
            model=result.model_used,
            duration=duration,
        )

    # ── 步骤流式执行 ─────────────────────────────────────────

    async def execute_step_stream(
        self,
        step: PlanStep,
        mission_id: str,
        blackboard: BlackboardState,
        step_index: int,
        total_steps: int,
    ):
        """
        流式执行计划中的一个步骤，yield step 级别 SSE 事件。

        将 AgentRuntime.execute_stream() 的 agent 级事件
        重新标记为 step_ 前缀事件，使前端能按步骤组织展示。
        """
        from core.agent import AgentRuntime

        start = time.time()

        # 构建指令（同 execute_step 逻辑）
        instruction = step.instruction
        if step.feedback:
            instruction += f"\n\n[上次反馈] {step.feedback}"

        if step.depends_on:
            dep_context = []
            for dep_id in step.depends_on:
                dep_data = blackboard.deliverables.get(dep_id)
                if dep_data:
                    dep_context.append(
                        f"[{dep_id}]: {str(dep_data.get('value', ''))[:200]}"
                    )
            if dep_context:
                instruction += "\n\n[前序步骤结果]\n" + "\n".join(dep_context)

        # 获取 Agent 配置
        agent_cfg = None
        if self.bundle:
            agent_cfg = self.bundle.get_agent(step.agent_id)

        agent_name = agent_cfg.name if agent_cfg else step.agent_id

        if not agent_cfg:
            yield {
                "event": "step_done",
                "step_id": step.step_id,
                "step_index": step_index,
                "agent_id": step.agent_id,
                "agent_name": agent_name,
                "content": f"Agent '{step.agent_id}' 未找到",
                "tokens_used": 0,
                "model": "",
                "duration_ms": 0,
            }
            return

        # 构建 Mission
        mission = Mission(
            id=f"{mission_id}-{step.step_id}",
            instruction=instruction,
            mode="solo",
            target_agent=step.agent_id,
            context={"org_id": self._org_id} if self._org_id else {},
        )

        # 实例化 Runtime
        runtime = AgentRuntime(
            agent_config=agent_cfg,
            forge_config=self.forge_config,
            llm_client=self.llm,
            memory_store=self.memory_store,
            profile_bundle=self.bundle,
            tool_provider=self.tool_provider,
        )

        collected_content = ""
        tokens_used = 0
        model_used = ""
        error_occurred = False

        # 通知前端步骤开始
        yield {
            "event": "step_start",
            "step_id": step.step_id,
            "step_index": step_index,
            "total_steps": total_steps,
            "agent_id": step.agent_id,
            "agent_name": agent_name,
            "instruction": step.instruction[:120],
        }

        # 流式执行 Agent，将事件重新标记为 step 级别
        # V3.2: 用 try-except 包裹，确保 step_done 始终发出
        try:
            async for event in runtime.execute_stream(mission):
                evt_type = event.get("event")

                if evt_type == "thinking":
                    # 补充 model 信息到 step_start
                    yield {
                        "event": "step_start",
                        "step_id": step.step_id,
                        "step_index": step_index,
                        "total_steps": total_steps,
                        "agent_id": step.agent_id,
                        "agent_name": agent_name,
                        "model": event.get("model", ""),
                        "instruction": step.instruction[:120],
                    }

                elif evt_type == "delta":
                    collected_content += event.get("content", "")
                    yield {
                        "event": "step_delta",
                        "step_id": step.step_id,
                        "content": event.get("content", ""),
                    }

                elif evt_type == "tool_start":
                    yield {
                        "event": "step_tool_start",
                        "step_id": step.step_id,
                        "tool": event.get("tool", ""),
                        "input": event.get("input", {}),
                    }

                elif evt_type == "tool_result":
                    yield {
                        "event": "step_tool_result",
                        "step_id": step.step_id,
                        "tool": event.get("tool", ""),
                        "result": event.get("result", ""),
                    }

                elif evt_type == "done":
                    tokens_used = event.get("tokens_used", 0)
                    model_used = event.get("model", "")
                    if event.get("content"):
                        collected_content = event["content"]

                elif evt_type == "error":
                    collected_content = event.get("content", "执行失败")
                    error_occurred = True

        except Exception as e:
            logger.error(
                "execute_step_stream 异常: step=%s agent=%s error=%s",
                step.step_id, step.agent_id, e,
            )
            error_occurred = True
            if not collected_content:
                collected_content = f"步骤执行出错: {e}"

        duration = time.time() - start

        # 通知前端步骤完成（无论成功还是失败，必须发出 step_done）
        yield {
            "event": "step_done",
            "step_id": step.step_id,
            "step_index": step_index,
            "agent_id": step.agent_id,
            "agent_name": agent_name,
            "content": collected_content,
            "tokens_used": tokens_used,
            "model": model_used,
            "duration_ms": int(duration * 1000),
            "error": error_occurred,
        }

    # ── Replan ──────────────────────────────────────────────

    async def _revise_plan(
        self,
        current_plan: ExecutionPlan,
        reason: str,
        blackboard: BlackboardState,
    ) -> ExecutionPlan:
        """
        修订计划：基于反馈和当前 Blackboard 状态重新规划。
        """
        if not self.llm:
            raise RuntimeError("无 LLM 客户端，无法 replan")

        # 已完成的步骤摘要
        completed = []
        for key, val in blackboard.deliverables.items():
            completed.append(f"- {key}: {str(val.get('value', ''))[:100]}")
        completed_str = "\n".join(completed) if completed else "无"

        # 剩余步骤
        remaining = current_plan.steps[current_plan.current_index:]
        remaining_str = "\n".join(
            f"- {s.step_id}: {s.agent_id} -> {s.instruction[:60]}"
            for s in remaining
        )

        # 错误恢复/修订计划 — 最需要深度推理
        reasoning_cfg = getattr(self.forge_config, "reasoning", None) or {}
        thinking_budget = 0
        if reasoning_cfg.get("enabled") and reasoning_cfg.get("enable_for", {}).get("error_recovery"):
            thinking_budget = reasoning_cfg.get("error_recovery_budget", 8000)

        response = await self.llm.chat(
            model_alias="sonnet",
            system=(
                "你是任务规划专家。需要根据反馈修订执行计划。\n"
                "输出纯 JSON 数组，每项包含:\n"
                '  {"step_id": "step-001", "agent_id": "<agent>", "instruction": "<任务>", "output_key": "<key>"}\n'
            ),
            messages=[{
                "role": "user",
                "content": (
                    f"原目标: {current_plan.goal}\n"
                    f"修订原因: {reason}\n"
                    f"已完成: \n{completed_str}\n"
                    f"原剩余计划:\n{remaining_str}\n\n"
                    "请输出修订后的剩余步骤:"
                ),
            }],
            max_tokens=600,
            temperature=0.3,
            agent_id="_planner",
            thinking_budget=thinking_budget,
        )

        new_steps = self._parse_plan_json(response.content)

        return ExecutionPlan(
            goal=current_plan.goal,
            steps=new_steps,
            current_index=0,
            source="llm",
        )
