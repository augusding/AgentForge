"""
AgentForge V4 — 任务路由器 + 技能匹配器

路由职责（V6 统一入口架构）:
- 仅负责解析目标 Agent（@提及 / 强制指定 / 默认 CEO）
- 不再决定执行模式（solo/squad 分流已移除）
- 所有 Mission 统一 mode="plan"，由 Engine._is_chat() 前置过滤闲聊

V4 保留: SkillBasedResolver
- Workflow 步骤声明 required_skill 而非 hardcoded agent_id
- Resolver 根据技能等级 + 复杂度匹配最佳 Agent
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import TYPE_CHECKING

from core.models import AgentConfig, Mission

if TYPE_CHECKING:
    from core.config_loader import ProfileBundle

logger = logging.getLogger(__name__)

# Agent @ 引用正则
AGENT_MENTION_RE = re.compile(r"@([\w-]+)")

class MissionRouter:
    """
    任务路由器（V6 统一入口架构）。

    仅负责解析目标 Agent，不再决定执行模式。
    所有 Mission 统一 mode="plan"，由 Engine._is_chat() 前置过滤闲聊。

    用法:
        router = MissionRouter(profile_bundle)  # default_agent 自动取 profile 最高权限 Agent
        mission = router.route("@analyst 分析本周销售趋势")
        mission = router.route("帮我招一个前端工程师")
    """

    def __init__(
        self,
        profile_bundle: "ProfileBundle",
        default_agent: str | None = None,
    ):
        self.bundle = profile_bundle
        self.default_agent = default_agent or profile_bundle.default_agent

        # 构建 agent_id 集合用于快速验证
        self._agent_ids = {a.agent_id for a in profile_bundle.agents}
        # 构建 squad_id 集合
        self._squad_ids = {s.squad_id for s in profile_bundle.squads}
        # Agent 所属 squad 映射
        self._agent_squads: dict[str, str] = {}
        for a in profile_bundle.agents:
            if a.squad:
                self._agent_squads[a.agent_id] = a.squad

    # ── 核心路由 ────────────────────────────────────────────

    def route(
        self,
        user_input: str,
        force_agent: str | None = None,
        mission_id: str | None = None,
    ) -> Mission:
        """
        解析用户输入，确定目标 Agent 并生成 Mission。

        仅负责解析目标 Agent（@提及 / 强制指定 / 默认 CEO），
        不再决定执行模式。所有 Mission 统一 mode="plan"，
        由 Engine._is_chat() 前置过滤闲聊后再分流。

        Args:
            user_input: 用户原始输入
            force_agent: 强制指定 Agent（来自 CLI --agent 或前端选择）
            mission_id: 可选，预分配的 mission_id（用于工位流程异步跟踪）

        Returns:
            Mission 实例（mode="plan"）
        """
        mission_id = mission_id or uuid.uuid4().hex[:12]
        instruction = user_input.strip()

        # 1. 强制指定 Agent
        if force_agent:
            if force_agent not in self._agent_ids:
                logger.warning("Agent '%s' 不存在，回退到默认 '%s'", force_agent, self.default_agent)
                force_agent = self.default_agent
            return Mission(
                id=mission_id, instruction=instruction,
                mode="plan", target_agent=force_agent,
            )

        # 2. 检测 @agent_id 引用
        mentions = AGENT_MENTION_RE.findall(instruction)
        valid_mentions = [m for m in mentions if m in self._agent_ids]
        if valid_mentions:
            clean_instruction = AGENT_MENTION_RE.sub("", instruction).strip()
            if len(valid_mentions) == 1:
                return Mission(
                    id=mission_id,
                    instruction=clean_instruction or instruction,
                    mode="plan",
                    target_agent=valid_mentions[0],
                )
            # 多个 @mention → 传入 target_agents
            return Mission(
                id=mission_id,
                instruction=clean_instruction or instruction,
                mode="plan",
                target_agents=valid_mentions,
            )

        # 3. 默认 → 交给默认 Agent（CEO），由 Planner 决定执行方式
        return Mission(
            id=mission_id, instruction=instruction,
            mode="plan", target_agent=self.default_agent,
        )

    def describe_route(self, mission: Mission) -> str:
        """返回路由结果的人类可读描述。"""
        if mission.target_agents:
            return f"Plan(multi) -> {', '.join(mission.target_agents)}"
        agent_id = mission.target_agent or self.default_agent
        agent = self.bundle.get_agent(agent_id)
        name = agent.name if agent else agent_id
        return f"Plan -> {name} ({agent_id})"


# ══════════════════════════════════════════════════════════════
# V4: Skill-based Agent Resolver
# ══════════════════════════════════════════════════════════════

class SkillBasedResolver:
    """
    基于技能的 Agent 匹配器。

    用法:
        resolver = SkillBasedResolver(profile_bundle)

        # 按技能匹配最佳 Agent
        agent = resolver.resolve("listing_optimization")

        # 按技能+复杂度匹配
        agent = resolver.resolve("ad_optimization", complexity="advanced")

        # Workflow 步骤解析（优先 agent_id，回退到 skill 匹配）
        agent_id = resolver.resolve_step(step_config)
    """

    def __init__(self, profile_bundle: "ProfileBundle"):
        self.bundle = profile_bundle

        # 构建技能索引: {skill_id: [(agent_id, level), ...]}
        self._skill_index: dict[str, list[tuple[str, int]]] = {}
        for agent in profile_bundle.agents:
            for skill_entry in agent.skills:
                sid = skill_entry.get("skill", "")
                level = skill_entry.get("level", 1)
                if sid:
                    if sid not in self._skill_index:
                        self._skill_index[sid] = []
                    self._skill_index[sid].append((agent.agent_id, level))

        # 按 level 降序排列（最高等级优先）
        for sid in self._skill_index:
            self._skill_index[sid].sort(key=lambda x: x[1], reverse=True)

    def resolve(
        self,
        skill_id: str,
        complexity: str = "basic",
        exclude_agents: list[str] | None = None,
    ) -> AgentConfig | None:
        """
        根据技能需求匹配最佳 Agent。

        Args:
            skill_id: 所需技能 ID
            complexity: 任务复杂度 "basic" | "intermediate" | "advanced"
            exclude_agents: 排除的 Agent ID 列表（避免分配给已占用的 Agent）

        Returns:
            最匹配的 AgentConfig，无匹配返回 None
        """
        candidates = self._skill_index.get(skill_id, [])
        if not candidates:
            logger.warning("没有 Agent 拥有技能: %s", skill_id)
            return None

        # 最低技能等级要求
        min_level = self._min_level_for_complexity(complexity)
        exclude = set(exclude_agents or [])

        # 过滤: 等级 >= 要求 且 不在排除列表
        for agent_id, level in candidates:
            if agent_id in exclude:
                continue
            if level >= min_level:
                agent = self.bundle.get_agent(agent_id)
                if agent:
                    logger.info(
                        "Skill 匹配: %s → %s (level=%d, required=%d)",
                        skill_id, agent_id, level, min_level,
                    )
                    return agent

        # 如果没有达到最低等级的，返回等级最高的可用候选
        for agent_id, level in candidates:
            if agent_id in exclude:
                continue
            agent = self.bundle.get_agent(agent_id)
            if agent:
                logger.warning(
                    "Skill 降级匹配: %s → %s (level=%d < required=%d)",
                    skill_id, agent_id, level, min_level,
                )
                return agent

        return None

    def resolve_step(self, step_config: dict) -> str | None:
        """
        解析 Workflow 步骤中的 Agent。

        优先级:
        1. step_config["agent"] — 直接指定 agent_id（兼容旧格式）
        2. step_config["required_skill"] — 按技能匹配（V4 新方式）
        3. 返回 None（调用方需自行处理）

        Args:
            step_config: Workflow step 配置 dict

        Returns:
            agent_id 或 None
        """
        # 优先：直接指定 agent_id
        explicit_agent = step_config.get("agent", "")
        if explicit_agent:
            # 验证 agent 存在
            agent = self.bundle.get_agent(explicit_agent)
            if agent:
                return explicit_agent
            logger.warning("Workflow 步骤指定的 Agent '%s' 不存在", explicit_agent)

        # V4: 按技能匹配
        required_skill = step_config.get("required_skill", "")
        if required_skill:
            complexity = step_config.get("complexity", "basic")
            exclude = step_config.get("exclude_agents", [])
            agent = self.resolve(required_skill, complexity=complexity, exclude_agents=exclude)
            if agent:
                return agent.agent_id

        return None

    def resolve_multiple(
        self,
        skill_requirements: list[dict],
    ) -> dict[str, str]:
        """
        为多个步骤批量解析 Agent，避免同一 Agent 被重复分配给并行任务。

        Args:
            skill_requirements: [{skill: str, complexity: str, step_id: str}, ...]

        Returns:
            {step_id: agent_id} 映射
        """
        result: dict[str, str] = {}
        assigned: list[str] = []

        for req in skill_requirements:
            skill_id = req.get("skill", "")
            complexity = req.get("complexity", "basic")
            step_id = req.get("step_id", "")

            agent = self.resolve(skill_id, complexity=complexity, exclude_agents=assigned)
            if agent:
                result[step_id] = agent.agent_id
                assigned.append(agent.agent_id)
            else:
                logger.warning("无法为步骤 '%s' 匹配技能 '%s'", step_id, skill_id)

        return result

    def get_agents_with_skill(self, skill_id: str) -> list[tuple[str, int]]:
        """返回拥有指定技能的所有 Agent 及其等级。"""
        return list(self._skill_index.get(skill_id, []))

    def get_skill_coverage(self) -> dict[str, list[str]]:
        """返回技能覆盖报告: {skill_id: [agent_id, ...]}。"""
        return {
            sid: [agent_id for agent_id, _ in agents]
            for sid, agents in self._skill_index.items()
        }

    @staticmethod
    def _min_level_for_complexity(complexity: str) -> int:
        """根据复杂度返回最低技能等级要求。"""
        return {
            "basic": 1,
            "intermediate": 3,
            "advanced": 4,
        }.get(complexity, 1)
