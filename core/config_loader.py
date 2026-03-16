"""
AgentForge V3 — 配置加载器

负责从 YAML 文件加载全部配置，合并 _base.yaml 默认值，
解析环境变量引用，返回类型化的 dataclass 实例。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from core.models import (
    AgentConfig,
    ForgeConfig,
    HeartbeatJobConfig,
    ProfileConfig,
    SkillDefinition,
    SquadConfig,
    WorkflowConfig,
    WorkflowV2,
)
from core.skill_loader import SkillLoader
from core.workflow_schema import parse_workflow, to_v1_compat
from core.workflow_version import WorkflowVersionManager

logger = logging.getLogger(__name__)


class ConfigLoader:
    """
    统一配置加载器。

    用法:
        loader = ConfigLoader(root_dir)
        forge_cfg = loader.load_forge_config()
        profile_bundle = loader.load_profile("ecommerce")
    """

    def __init__(self, root_dir: str | Path | None = None):
        self.root_dir = Path(root_dir) if root_dir else Path(__file__).resolve().parent.parent
        self._load_env()

    # ── 环境变量 ──────────────────────────────────────────

    def _load_env(self) -> None:
        """加载 .env 文件（如果存在）。"""
        env_path = self.root_dir / ".env"
        if env_path.exists():
            load_dotenv(env_path)
            logger.debug("已加载 .env 文件: %s", env_path)

    @staticmethod
    def resolve_env(key_or_ref: str) -> str:
        """
        解析环境变量引用。
        支持直接传入环境变量名（如 "ANTHROPIC_API_KEY"）
        或 env: 格式的 dict 在上层处理。
        """
        return os.environ.get(key_or_ref, "")

    # ── YAML 读取 ─────────────────────────────────────────

    @staticmethod
    def _read_yaml(path: Path) -> dict:
        """读取单个 YAML 文件，返回 dict（文件不存在或为空返回 {}）。"""
        if not path.exists():
            logger.warning("YAML 文件不存在: %s", path)
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            return data if isinstance(data, dict) else {}
        except yaml.YAMLError as e:
            logger.error("YAML 解析失败，跳过文件 [%s]: %s", path, e)
            return {}

    # ── 全局配置 ──────────────────────────────────────────

    def load_forge_config(self) -> ForgeConfig:
        """加载 config/forge.yaml → ForgeConfig。"""
        path = self.root_dir / "config" / "forge.yaml"
        raw = self._read_yaml(path)

        forge_section = raw.get("forge", {})
        return ForgeConfig(
            name=forge_section.get("name", "AgentForge"),
            version=forge_section.get("version", "0.0.0"),
            owner=forge_section.get("owner", ""),
            language=forge_section.get("language", "zh-CN"),
            llm=raw.get("llm", {}),
            context=raw.get("context", {}),
            memory=raw.get("memory", {}),
            knowledge=raw.get("knowledge", {}),
            reasoning=raw.get("reasoning", {}),
            tools=raw.get("tools", {}),
            guardrails=raw.get("guardrails", {}),
            channels=raw.get("channels", {}),
            feishu=raw.get("channels", {}).get("feishu", {}),
            wecom=raw.get("channels", {}).get("wecom", {}),
            external_workflows=raw.get("external_workflows", {}),
            heartbeat=raw.get("heartbeat", {}),
            observability=raw.get("observability", {}),
            logging=raw.get("logging", {}),
        )

    # ── _base.yaml ────────────────────────────────────────

    def _load_base(self) -> dict:
        """加载 profiles/_base.yaml 中的默认值。"""
        path = self.root_dir / "profiles" / "_base.yaml"
        raw = self._read_yaml(path)
        return raw.get("base", {})

    # ── Profile 加载 ──────────────────────────────────────

    def load_profile(self, profile_name: str) -> ProfileBundle:
        """
        加载完整的行业 Profile，返回 ProfileBundle。

        合并顺序: _base.yaml defaults → profile.yaml 覆盖
        """
        profile_dir = self.root_dir / "profiles" / profile_name
        if not profile_dir.exists():
            raise FileNotFoundError(f"Profile 目录不存在: {profile_dir}")

        base = self._load_base()

        # profile.yaml
        profile_cfg = self._load_profile_config(profile_dir)

        # agents/*.yaml (合并 base defaults)
        agents = self._load_agents(profile_dir, base)

        # squads.yaml
        squads = self._load_squads(profile_dir)

        # workflows/*.yaml
        workflows = self._load_workflows(profile_dir)

        # heartbeats.yaml
        heartbeats = self._load_heartbeats(profile_dir)

        # guardrails_override.yaml
        guardrails_override = self._load_guardrails_override(profile_dir)

        # skills/*.yaml (V4)
        skill_loader = self._load_skills(profile_dir)

        # workflows V2 (DAG)
        workflows_v2 = self._load_workflows_v2(profile_dir)

        # Version manager (V4)
        version_manager = WorkflowVersionManager(profile_dir)

        return ProfileBundle(
            profile=profile_cfg,
            agents=agents,
            squads=squads,
            workflows=workflows,
            heartbeats=heartbeats,
            guardrails_override=guardrails_override,
            base_config=base,
            skill_loader=skill_loader,
            workflows_v2=workflows_v2,
            version_manager=version_manager,
        )

    def _load_profile_config(self, profile_dir: Path) -> ProfileConfig:
        """加载 profile.yaml → ProfileConfig。"""
        raw = self._read_yaml(profile_dir / "profile.yaml")

        # 归一化 sop_triggers：支持 dict 和 list 两种格式
        # dict 格式 (Builder 生成):  {"workflow-name": ["kw1", "kw2"]}
        # list 格式 (标准):          [{"workflow": "...", "keywords": [...]}]
        raw_triggers = raw.get("sop_triggers", [])
        if isinstance(raw_triggers, dict):
            sop_triggers = [
                {"workflow": wf_name, "keywords": kws if isinstance(kws, list) else []}
                for wf_name, kws in raw_triggers.items()
            ]
        else:
            sop_triggers = raw_triggers if isinstance(raw_triggers, list) else []

        return ProfileConfig(
            industry=raw.get("industry", ""),
            description=raw.get("description", ""),
            glossary=raw.get("glossary", {}),
            principles=raw.get("principles", []),
            sop_triggers=sop_triggers,
            llm_preference=raw.get("llm_preference", {}),
            kpi_definitions=raw.get("kpi_definitions", {}),
        )

    def _load_agents(self, profile_dir: Path, base: dict) -> list[AgentConfig]:
        """
        加载 agents/*.yaml，合并 _base.yaml 的默认值。
        支持 V3（soul_core/soul_interface/soul_full）和 V4（soul/rules/identity/skills）格式。
        """
        agents_dir = profile_dir / "agents"
        if not agents_dir.exists():
            return []

        base_llm = base.get("default_llm", {})
        base_memory = base.get("default_memory", {})
        base_capabilities = base.get("default_capabilities", {})

        agents: list[AgentConfig] = []
        for yaml_file in sorted(agents_dir.glob("*.yaml")):
            raw = self._read_yaml(yaml_file)
            if not raw:
                continue

            # 合并: base defaults ← agent yaml 覆盖
            llm_raw = raw.get("llm", {})
            memory_raw = raw.get("memory", {})
            capabilities_raw = raw.get("capabilities", {})

            # V4 格式: config 字段下嵌套 llm/memory
            config_section = raw.get("config", {})
            if config_section:
                llm_raw = config_section.get("llm", llm_raw)
                memory_raw = config_section.get("memory", memory_raw)
                # delegation 映射到 capabilities
                delegation = config_section.get("delegation", {})
                if delegation:
                    if "enabled" in delegation:
                        capabilities_raw["can_delegate"] = delegation["enabled"]
                    if "can_access" in delegation:
                        capabilities_raw["can_access_agents"] = delegation["can_access"]

            llm = {**base_llm, **llm_raw}
            memory = {**base_memory, **memory_raw}
            capabilities = {**base_capabilities, **capabilities_raw}

            agents.append(AgentConfig(
                agent_id=raw.get("agent_id", yaml_file.stem),
                name=raw.get("name", yaml_file.stem),
                squad=raw.get("squad", ""),
                # V4 四层
                soul=raw.get("soul", {}),
                rules=raw.get("rules", {}),
                identity=raw.get("identity", {}),
                skills=raw.get("skills", []),
                # V3 兼容
                soul_core=raw.get("soul_core", ""),
                soul_interface=raw.get("soul_interface", ""),
                soul_full=raw.get("soul_full", ""),
                # 通用配置
                capabilities=capabilities,
                llm=llm,
                memory=memory,
                blackboard=raw.get("blackboard", {}),
            ))

        return agents

    def _load_squads(self, profile_dir: Path) -> list[SquadConfig]:
        """加载 squads.yaml → list[SquadConfig]。"""
        raw = self._read_yaml(profile_dir / "squads.yaml")
        squads_data = raw.get("squads", [])
        return [
            SquadConfig(
                squad_id=s.get("squad_id", ""),
                name=s.get("name", ""),
                lead=s.get("lead", ""),
                members=s.get("members", []),
                kpi=s.get("kpi", ""),
            )
            for s in squads_data
        ]

    def _load_workflows(self, profile_dir: Path) -> list[WorkflowConfig]:
        """加载 workflows/*.yaml → list[WorkflowConfig]（V1 兼容接口）。"""
        wf_dir = profile_dir / "workflows"
        if not wf_dir.exists():
            return []
        workflows: list[WorkflowConfig] = []
        for yaml_file in sorted(wf_dir.glob("*.yaml")):
            raw = self._read_yaml(yaml_file)
            if not raw:
                continue
            # V2: 通过 workflow_schema 解析后降级为 V1 WorkflowConfig
            wf_v2 = parse_workflow(raw)
            workflows.append(to_v1_compat(wf_v2))
        return workflows

    def _load_workflows_v2(self, profile_dir: Path) -> list[WorkflowV2]:
        """加载 workflows/*.yaml → list[WorkflowV2]（V2 原生接口）。"""
        wf_dir = profile_dir / "workflows"
        if not wf_dir.exists():
            return []
        workflows: list[WorkflowV2] = []
        for yaml_file in sorted(wf_dir.glob("*.yaml")):
            raw = self._read_yaml(yaml_file)
            if not raw:
                continue
            workflows.append(parse_workflow(raw))
        return workflows

    def _load_heartbeats(self, profile_dir: Path) -> list[HeartbeatJobConfig]:
        """加载 heartbeats.yaml → list[HeartbeatJobConfig]。"""
        raw = self._read_yaml(profile_dir / "heartbeats.yaml")
        jobs_data = raw.get("heartbeats", [])
        return [
            HeartbeatJobConfig(
                name=j.get("name", ""),
                schedule=j.get("schedule", ""),
                trigger_type=j.get("trigger_type", "cron"),
                agent=j.get("agent", ""),
                instruction=j.get("instruction", ""),
                notify=j.get("notify", []),
                enabled=j.get("enabled", True),
            )
            for j in jobs_data
        ]

    def _load_guardrails_override(self, profile_dir: Path) -> dict:
        """加载 guardrails_override.yaml（原始 dict，供护栏模块使用）。"""
        return self._read_yaml(profile_dir / "guardrails_override.yaml")

    def _load_skills(self, profile_dir: Path) -> SkillLoader:
        """加载 skills/*.yaml → SkillLoader。"""
        skills_dir = profile_dir / "skills"
        loader = SkillLoader(skills_dir)
        if skills_dir.exists():
            count = loader.load_all()
            logger.info("加载了 %d 个 Skill 定义 (%s)", count, skills_dir)
        return loader

    # ── 便捷方法 ──────────────────────────────────────────

    def list_profiles(self) -> list[str]:
        """列出所有可用的 Profile 名称。"""
        profiles_dir = self.root_dir / "profiles"
        if not profiles_dir.exists():
            return []
        return sorted(
            p.name
            for p in profiles_dir.iterdir()
            if p.is_dir() and (p / "profile.yaml").exists()
        )

    def detect_active_profile(self) -> str | None:
        """
        检测活跃 Profile。

        优先级:
        1. data/.active_profile 持久化记录（上次部署/reload 的 profile）
        2. 回退到第一个可用的 Profile（按字母序）
        """
        # 1. 尝试读取持久化的活跃 profile
        active_file = self.root_dir / "data" / ".active_profile"
        if active_file.exists():
            try:
                saved = active_file.read_text(encoding="utf-8").strip()
                if saved and (self.root_dir / "profiles" / saved / "profile.yaml").exists():
                    return saved
            except OSError:
                pass

        # 2. 回退到第一个可用 profile
        profiles = self.list_profiles()
        return profiles[0] if profiles else None

    @staticmethod
    def save_active_profile(root_dir: Path, profile_name: str) -> None:
        """持久化活跃 Profile 名称，供下次启动时恢复。"""
        data_dir = root_dir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        active_file = data_dir / ".active_profile"
        try:
            active_file.write_text(profile_name, encoding="utf-8")
        except OSError:
            pass

    def get_env_value(self, env_ref: dict | str) -> str:
        """
        从环境变量引用中获取值。
        支持: {"env": "KEY_NAME"} 或直接字符串 "KEY_NAME"。
        """
        if isinstance(env_ref, dict):
            return os.environ.get(env_ref.get("env", ""), "")
        return os.environ.get(str(env_ref), "")

    def resolve_api_keys(self, forge_config: ForgeConfig) -> dict[str, list[str]]:
        """
        解析所有 LLM Provider 的 API Key。
        返回 {provider_name: [key1, key2, ...]}。
        """
        result: dict[str, list[str]] = {}
        providers = forge_config.llm.get("providers", {})
        for provider_name, provider_cfg in providers.items():
            keys: list[str] = []
            for key_ref in provider_cfg.get("api_keys", []):
                val = self.get_env_value(key_ref)
                if val:
                    keys.append(val)
            result[provider_name] = keys
        return result


class ProfileBundle:
    """
    一个行业 Profile 的全部配置打包。

    属性:
        profile: ProfileConfig — 行业DNA
        agents: list[AgentConfig] — Agent列表
        squads: list[SquadConfig] — 小队列表
        workflows: list[WorkflowConfig] — 工作流列表
        heartbeats: list[HeartbeatJobConfig] — 定时任务列表
        guardrails_override: dict — 行业护栏覆盖
        base_config: dict — _base.yaml 原始默认值
    """

    def __init__(
        self,
        profile: ProfileConfig,
        agents: list[AgentConfig],
        squads: list[SquadConfig],
        workflows: list[WorkflowConfig],
        heartbeats: list[HeartbeatJobConfig],
        guardrails_override: dict,
        base_config: dict,
        skill_loader: SkillLoader | None = None,
        workflows_v2: list[WorkflowV2] | None = None,
        version_manager: WorkflowVersionManager | None = None,
    ):
        self.profile = profile
        self.agents = agents
        self.squads = squads
        self.workflows = workflows
        self.heartbeats = heartbeats
        self.guardrails_override = guardrails_override
        self.base_config = base_config
        self.skill_loader = skill_loader or SkillLoader()
        self.workflows_v2: list[WorkflowV2] = workflows_v2 or []
        self.version_manager = version_manager

    @property
    def default_agent(self) -> str:
        """
        Profile 的默认 Agent ID（动态派生，不硬编码行业特定 ID）。

        优先级:
        1. permission_level 最高的 Agent（通常是团队负责人/决策者）
        2. 列表中的第一个 Agent
        3. "assistant" 兜底（无 Agent 时）
        """
        if not self.agents:
            return "assistant"
        best = max(
            self.agents,
            key=lambda a: (
                a.capabilities.get("permission_level", 0)
                if isinstance(a.capabilities, dict)
                else getattr(a.capabilities, "permission_level", 0)
                if a.capabilities else 0
            ),
        )
        return best.agent_id

    def get_agent(self, agent_id: str) -> AgentConfig | None:
        """按 agent_id 查找 Agent。"""
        for a in self.agents:
            if a.agent_id == agent_id:
                return a
        return None

    def get_squad(self, squad_id: str) -> SquadConfig | None:
        """按 squad_id 查找小队。"""
        for s in self.squads:
            if s.squad_id == squad_id:
                return s
        return None

    def get_squad_agents(self, squad_id: str) -> list[AgentConfig]:
        """获取某小队下的所有 Agent。"""
        squad = self.get_squad(squad_id)
        if not squad:
            return []
        return [a for a in self.agents if a.agent_id in squad.members]

    def get_workflow(self, name: str) -> WorkflowConfig | None:
        """按名称查找工作流。"""
        for w in self.workflows:
            if w.name == name:
                return w
        return None

    def match_sop_workflow(self, instruction: str) -> WorkflowConfig | None:
        """根据指令文本匹配 SOP 触发的工作流。"""
        for trigger in self.profile.sop_triggers:
            keywords = trigger.get("keywords", [])
            workflow_name = trigger.get("workflow", "")
            if any(kw in instruction for kw in keywords):
                wf = self.get_workflow(workflow_name)
                if wf:
                    return wf
        return None

    def get_workflow_v2(self, name: str) -> WorkflowV2 | None:
        """按名称查找 V2 工作流。"""
        for w in self.workflows_v2:
            if w.name == name:
                return w
        return None

    def match_sop_workflow_v2(self, instruction: str) -> WorkflowV2 | None:
        """
        根据指令文本匹配 V2 工作流。

        匹配策略（按优先级）：
        1. V2 trigger.keywords 精确匹配（快速路径）
        2. Profile sop_triggers 精确匹配
        3. 如果以上都未命中，不做模糊匹配（柔性匹配由 SOPMatcher 在 Planner 层调用）
        """
        # 1. 优先使用 V2 trigger.keywords（快速精确匹配）
        for wf in self.workflows_v2:
            if wf.trigger.keywords:
                if any(kw in instruction for kw in wf.trigger.keywords):
                    return wf

        # 2. 回退到 profile.sop_triggers
        for trigger in self.profile.sop_triggers:
            keywords = trigger.get("keywords", [])
            workflow_name = trigger.get("workflow", "")
            if any(kw in instruction for kw in keywords):
                wf = self.get_workflow_v2(workflow_name)
                if wf:
                    return wf

        return None

    def get_workflow_v2_versioned(
        self,
        name: str,
        version: str | None = None,
    ) -> WorkflowV2 | None:
        """
        按名称和版本获取 V2 工作流。

        Args:
            name: 工作流名称
            version: 版本号（None = 当前活跃版本）

        如果 version_manager 可用，优先通过版本管理器获取；
        否则回退到内存中的 workflows_v2 列表。
        """
        if self.version_manager:
            wf = self.version_manager.get_version(name, version)
            if wf:
                return wf
        # 回退到内存列表（仅限无版本指定时）
        if version is None:
            return self.get_workflow_v2(name)
        return None

    def get_skill(self, skill_id: str) -> SkillDefinition | None:
        """按 skill_id 查找技能定义。"""
        return self.skill_loader.get(skill_id)

    def summary(self) -> dict:
        """返回 Profile 概要信息。"""
        return {
            "industry": self.profile.industry,
            "description": self.profile.description,
            "agents_count": len(self.agents),
            "squads_count": len(self.squads),
            "workflows_count": len(self.workflows),
            "heartbeats_count": len(self.heartbeats),
            "skills_count": self.skill_loader.count(),
            "agent_ids": [a.agent_id for a in self.agents],
            "squad_ids": [s.squad_id for s in self.squads],
            "skill_ids": self.skill_loader.get_ids(),
        }
