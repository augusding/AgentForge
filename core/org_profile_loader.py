"""
AgentForge V4 — 组织级 ProfileBundle 加载器

从 DB（org_profiles / org_agents / org_workflows / org_skills / org_heartbeats）
加载组织级 ProfileBundle，带内存 LRU 缓存。
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from core.config_loader import ProfileBundle
from core.models import (
    AgentConfig,
    HeartbeatJobConfig,
    ProfileConfig,
    SquadConfig,
    WorkflowConfig,
)
from core.skill_loader import SkillLoader

if TYPE_CHECKING:
    from memory.store import MemoryStore

logger = logging.getLogger(__name__)

# 缓存 TTL（秒）
_DEFAULT_CACHE_TTL = 300  # 5 分钟


class OrgProfileLoader:
    """
    从 DB 加载组织级 ProfileBundle，带内存缓存。

    用法:
        loader = OrgProfileLoader(memory_store)
        bundle = await loader.get_bundle("org_xxx")
        if bundle:
            agent = bundle.get_agent("sales")
    """

    def __init__(self, memory_store: MemoryStore, cache_ttl: int = _DEFAULT_CACHE_TTL):
        self._store = memory_store
        self._cache: dict[str, tuple[ProfileBundle, float]] = {}  # org_id → (bundle, ts)
        self._cache_ttl = cache_ttl

    async def get_bundle(self, org_id: str) -> ProfileBundle | None:
        """
        获取组织的 ProfileBundle。

        查找顺序: 内存缓存 → DB → 返回 None。
        """
        if not org_id:
            return None

        # 1. 缓存命中
        cached = self._cache.get(org_id)
        if cached:
            bundle, ts = cached
            if time.time() - ts < self._cache_ttl:
                return bundle
            else:
                del self._cache[org_id]

        # 2. 从 DB 加载
        bundle = await self._load_from_db(org_id)
        if bundle:
            self._cache[org_id] = (bundle, time.time())
            logger.info("OrgProfileLoader: 已加载组织 %s 的 ProfileBundle（%d agents）",
                        org_id, len(bundle.agents))
        return bundle

    async def has_profile(self, org_id: str) -> bool:
        """组织是否已配置 AI 团队。"""
        return await self._store.has_org_profile(org_id)

    def invalidate(self, org_id: str) -> None:
        """Profile 变更时清缓存。"""
        self._cache.pop(org_id, None)
        logger.debug("OrgProfileLoader: 已清除组织 %s 的缓存", org_id)

    def invalidate_all(self) -> None:
        """清除所有缓存。"""
        self._cache.clear()

    # ── 内部方法 ──────────────────────────────────────────

    async def _load_from_db(self, org_id: str) -> ProfileBundle | None:
        """从 DB 加载并组装 ProfileBundle。"""
        # 加载 org_profiles
        profile_row = await self._store.get_org_profile(org_id)
        if not profile_row:
            return None

        # 解析 profile_config JSON
        import json
        profile_config_raw = profile_row.get("profile_config", "{}")
        if isinstance(profile_config_raw, str):
            try:
                profile_config_raw = json.loads(profile_config_raw)
            except (json.JSONDecodeError, TypeError):
                profile_config_raw = {}

        profile = ProfileConfig(
            industry=profile_row.get("industry", ""),
            description=profile_row.get("company_name", ""),
            glossary=profile_config_raw.get("glossary", {}),
            principles=profile_config_raw.get("principles", []),
            sop_triggers=profile_config_raw.get("sop_triggers", []),
            llm_preference=profile_config_raw.get("llm_preference", {}),
            kpi_definitions=profile_config_raw.get("kpi_definitions", {}),
        )

        # 加载 org_agents
        agent_rows = await self._store.list_org_agents(org_id)
        agents = [self._row_to_agent_config(r) for r in agent_rows if r.get("enabled", 1)]

        if not agents:
            return None

        # 加载 org_workflows
        wf_rows = await self._store.list_org_workflows(org_id)
        workflows = [self._row_to_workflow_config(r) for r in wf_rows if r.get("enabled", 1)]

        # 加载 org_heartbeats
        hb_rows = await self._store.list_org_heartbeats(org_id)
        heartbeats = [self._row_to_heartbeat_config(r) for r in hb_rows if r.get("enabled", 1)]

        # 加载 org_skills → SkillLoader
        skill_rows = await self._store.list_org_skills(org_id)
        skill_loader = self._build_skill_loader(skill_rows)

        # 解析 squad_config
        squad_config_raw = profile_row.get("squad_config", "{}")
        if isinstance(squad_config_raw, str):
            try:
                squad_config_raw = json.loads(squad_config_raw)
            except (json.JSONDecodeError, TypeError):
                squad_config_raw = {}
        squads = self._parse_squads(squad_config_raw, agents)

        # 解析 guardrails
        guardrails_raw = profile_row.get("guardrails", "{}")
        if isinstance(guardrails_raw, str):
            try:
                guardrails_raw = json.loads(guardrails_raw)
            except (json.JSONDecodeError, TypeError):
                guardrails_raw = {}

        bundle = ProfileBundle(
            profile=profile,
            agents=agents,
            squads=squads,
            workflows=workflows,
            heartbeats=heartbeats,
            guardrails_override=guardrails_raw,
            base_config={},
            skill_loader=skill_loader,
        )

        return bundle

    @staticmethod
    def _row_to_agent_config(row: dict) -> AgentConfig:
        """DB 行 → AgentConfig。"""
        import json

        def _parse_json_field(val, default=None):
            if default is None:
                default = {}
            if isinstance(val, str):
                try:
                    return json.loads(val)
                except (json.JSONDecodeError, TypeError):
                    return default
            return val if val is not None else default

        config = _parse_json_field(row.get("config"), {})
        skill_ids = _parse_json_field(row.get("skill_ids"), [])
        identity = _parse_json_field(row.get("identity"), {})
        rules = _parse_json_field(row.get("rules"), [])

        # rules 字段：DB 中可能存为 list 或 dict
        rules_dict = {}
        if isinstance(rules, dict):
            rules_dict = rules
        elif isinstance(rules, list):
            # 兼容：规则列表 → rules.authority
            rules_dict = {"authority": rules}

        return AgentConfig(
            agent_id=row.get("agent_id", ""),
            name=row.get("name", ""),
            soul={"essence": row.get("persona", ""), "snippet": row.get("soul_snippet", "")},
            rules=rules_dict,
            identity=identity,
            skills=[{"skill": sid, "level": 1} for sid in skill_ids] if isinstance(skill_ids, list) else [],
            capabilities=config.get("capabilities", {}),
            llm=config.get("llm", {}),
            memory=config.get("memory", {}),
            soul_core=row.get("persona", ""),
        )

    @staticmethod
    def _row_to_workflow_config(row: dict) -> WorkflowConfig:
        """DB 行 → WorkflowConfig。"""
        import json
        nodes = row.get("nodes", "[]")
        if isinstance(nodes, str):
            try:
                nodes = json.loads(nodes)
            except (json.JSONDecodeError, TypeError):
                nodes = []

        trigger_config = row.get("trigger_config", "{}")
        if isinstance(trigger_config, str):
            try:
                trigger_config = json.loads(trigger_config)
            except (json.JSONDecodeError, TypeError):
                trigger_config = {}

        return WorkflowConfig(
            name=row.get("name", ""),
            trigger=trigger_config.get("trigger", ""),
            steps=nodes,
        )

    @staticmethod
    def _row_to_heartbeat_config(row: dict) -> HeartbeatJobConfig:
        """DB 行 → HeartbeatJobConfig。"""
        return HeartbeatJobConfig(
            name=row.get("name", ""),
            schedule=row.get("cron", ""),
            trigger_type="cron",
            agent=row.get("agent_id", ""),
            instruction=row.get("instruction", ""),
            enabled=bool(row.get("enabled", 1)),
        )

    @staticmethod
    def _build_skill_loader(skill_rows: list[dict]) -> SkillLoader:
        """从 DB skill 行构建 SkillLoader（仅注入组织级技能定义）。"""
        loader = SkillLoader()
        # 组织级技能目前不从 YAML 加载，后续可扩展
        # skill_rows 中每行包含 steps JSON，可以注册为 SkillDefinition
        return loader

    @staticmethod
    def _parse_squads(squad_config: dict, agents: list[AgentConfig]) -> list[SquadConfig]:
        """从 squad_config JSON 解析小队列表。"""
        if not squad_config:
            # 无显式小队配置 → 创建一个包含所有 Agent 的默认小队
            if agents:
                return [SquadConfig(
                    squad_id="default",
                    name="默认小队",
                    lead=agents[0].agent_id,
                    members=[a.agent_id for a in agents],
                )]
            return []

        squads = []
        for sq_id, sq_data in squad_config.items():
            if not isinstance(sq_data, dict):
                continue
            squads.append(SquadConfig(
                squad_id=sq_id,
                name=sq_data.get("name", sq_id),
                lead=sq_data.get("lead", ""),
                members=sq_data.get("members", []),
                kpi=sq_data.get("kpi", ""),
            ))
        return squads
