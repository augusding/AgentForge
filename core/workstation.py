"""
AgentForge V7 — 工位引擎 (Workstation Engine)

职责:
    - 加载岗位模板 (Position Templates) from YAML
    - 管理用户-岗位关联
    - 构建工位首页数据
    - 提供岗位上下文给 Chat 和 Workflow
"""

from __future__ import annotations

import logging
import yaml
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class PositionMetric:
    """岗位看板指标定义"""
    key: str
    name: str
    unit: str = ""
    target: str = ""
    direction: str = ""  # higher_is_better / lower_is_better
    value: float | None = None  # runtime value
    change: float | None = None  # vs previous period
    source: dict | None = None   # 数据来源配置 {type, endpoint?, query?, refresh?}



@dataclass
class PositionTemplate:
    """
    岗位模板 — 从 YAML 加载

    字段设计原则（CrewAI pattern）:
        人为定义: role（角色定位）、goal（工作目标）、context（背景约束）
        → 这三个字段组装成 system_prompt，是 LLM 输出质量的核心驱动
        LLM 判断: 意图理解、工具选择、回复策略
    """
    position_id: str
    display_name: str
    icon: str = "briefcase"
    color: str = "#6366f1"
    department: str = ""
    description: str = ""       # 简短描述（用于列表展示）
    domain: str = ""            # 所属业务域

    # ── 核心三要素（组装 system_prompt） ──
    role: str = ""              # 角色定位: "你是...的AI助手"
    goal: str = ""              # 工作目标: "你的目标是..."
    context: str = ""           # 背景约束: 工作原则、行业知识、注意事项

    # ── 向后兼容（旧 YAML 仍可用，优先使用 role/goal/context） ──
    system_prompt: str = ""
    personality: str = ""

    # ── 模型配置 ──
    default_model: str = "sonnet"
    complex_model: str = "opus"

    # ── 资源声明（人为定义 AI "能用什么"） ──
    tools: list[str] = field(default_factory=list)
    dashboard_metrics: list[PositionMetric] = field(default_factory=list)
    knowledge_scope: list[str] = field(default_factory=list)

    # ── V22: Skill 配置 ──
    default_skills: list[str] = field(default_factory=list)
    skills_enabled: bool = True

    # ── V24: 新手引导（千岗千面） ──
    onboarding: dict = field(default_factory=dict)
    # {tip: str, prompts: [str], steps?: [{title, desc, action?}]}

    def to_dict(self) -> dict:
        """序列化为 YAML 兼容的 dict（inverse of _parse_position）"""
        data: dict[str, Any] = {
            "position_id": self.position_id,
            "display_name": self.display_name,
            "icon": self.icon,
            "color": self.color,
        }
        if self.department:
            data["department"] = self.department
        if self.domain:
            data["domain"] = self.domain
        if self.description:
            data["description"] = self.description

        # 核心三要素
        if self.role:
            data["role"] = self.role
        if self.goal:
            data["goal"] = self.goal
        if self.context:
            data["context"] = self.context

        # 模型
        data["default_model"] = self.default_model
        if self.complex_model and self.complex_model != "opus":
            data["complex_model"] = self.complex_model

        # 资源
        if self.tools:
            data["tools"] = self.tools
        if self.dashboard_metrics:
            data["dashboard"] = {
                "metrics": [
                    {
                        k: v for k, v in {
                            "key": m.key,
                            "name": m.name,
                            "unit": m.unit,
                            "target": m.target,
                            "direction": m.direction,
                        }.items() if v  # 省略空值
                    }
                    for m in self.dashboard_metrics
                ]
            }
        if self.knowledge_scope:
            data["knowledge_scope"] = self.knowledge_scope
        if self.default_skills:
            data["default_skills"] = self.default_skills

        return data

    def to_full_dict(self) -> dict:
        """序列化全部字段（用于 API 返回，包含空值）"""
        return {
            "position_id": self.position_id,
            "display_name": self.display_name,
            "icon": self.icon,
            "color": self.color,
            "department": self.department,
            "domain": self.domain,
            "description": self.description,
            "role": self.role,
            "goal": self.goal,
            "context": self.context,
            "default_model": self.default_model,
            "complex_model": self.complex_model,
            "tools": self.tools,
            "dashboard_metrics": [
                {
                    "key": m.key, "name": m.name, "unit": m.unit,
                    "target": m.target, "direction": m.direction,
                    **({"source": m.source} if m.source else {}),
                }
                for m in self.dashboard_metrics
            ],
            "knowledge_scope": self.knowledge_scope,
            "default_skills": self.default_skills,
            "skills_enabled": self.skills_enabled,
            "onboarding": self.onboarding,
        }

    @property
    def effective_system_prompt(self) -> str:
        """
        组装有效的 system prompt。

        优先使用 role/goal/context 三要素组装；
        如果未配置，回退到旧的 system_prompt 字段。
        """
        if self.role or self.goal:
            parts = []
            if self.role:
                parts.append(self.role)
            if self.goal:
                parts.append(f"你的工作目标: {self.goal}")
            if self.context:
                parts.append(self.context)
            return "\n\n".join(parts)
        # 回退: 旧格式兼容
        return self.system_prompt or self.description or ""


class WorkstationEngine:
    """工位引擎 — 管理岗位模板和用户工位数据"""

    def __init__(self, profiles_dir: str | Path):
        self.profiles_dir = Path(profiles_dir)
        self._positions: dict[str, dict[str, PositionTemplate]] = {}  # industry -> {position_id -> template}

    def load_positions(self, industry: str) -> dict[str, PositionTemplate]:
        """加载指定行业的所有岗位模板"""
        if industry in self._positions:
            return self._positions[industry]

        positions_dir = self.profiles_dir / industry / "positions"
        if not positions_dir.exists():
            logger.warning("岗位目录不存在: %s", positions_dir)
            self._positions[industry] = {}
            return {}

        result = {}
        for yaml_file in sorted(positions_dir.glob("*.yaml")):
            try:
                with open(yaml_file, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}

                template = self._parse_position(data)
                result[template.position_id] = template
                logger.info("加载岗位模板: %s/%s", industry, template.position_id)
            except Exception as e:
                logger.error("加载岗位模板失败 %s: %s", yaml_file.name, e)

        self._positions[industry] = result
        logger.info("行业 %s 共加载 %d 个岗位模板", industry, len(result))
        return result

    def _parse_position(self, data: dict) -> PositionTemplate:
        """解析 YAML 数据为 PositionTemplate（兼容新旧格式）"""
        # 新格式: role/goal/context 直接在顶层
        # 旧格式: assistant.system_prompt + assistant.personality
        assistant = data.get("assistant") or data.get("A") or {}

        # Parse dashboard metrics
        metrics = []
        dashboard = data.get("dashboard", {})
        for m in dashboard.get("metrics", []):
            metrics.append(PositionMetric(
                key=m.get("key", ""),
                name=m.get("name", ""),
                unit=m.get("unit", ""),
                target=m.get("target", ""),
                direction=m.get("direction", ""),
                source=m.get("source"),
            ))

        return PositionTemplate(
            position_id=data.get("position_id", "unknown"),
            display_name=data.get("display_name", ""),
            icon=data.get("icon", "briefcase"),
            color=data.get("color", "#6366f1"),
            department=data.get("department", ""),
            description=data.get("description", ""),
            domain=data.get("domain", ""),
            # 核心三要素（新格式）
            role=data.get("role", ""),
            goal=data.get("goal", ""),
            context=data.get("context", ""),
            # 旧格式兼容
            system_prompt=assistant.get("system_prompt", ""),
            personality=assistant.get("personality", ""),
            default_model=assistant.get("default_model", data.get("default_model", "sonnet")),
            complex_model=assistant.get("complex_model", data.get("complex_model", "opus")),
            # 资源
            tools=data.get("tools", []),
            dashboard_metrics=metrics,
            knowledge_scope=data.get("knowledge_scope", []),
            default_skills=data.get("default_skills", []),
            skills_enabled=data.get("skills_enabled", True),
            onboarding=data.get("onboarding", {}),
        )

    def get_position(self, industry: str, position_id: str) -> PositionTemplate | None:
        """获取指定岗位模板"""
        positions = self._positions.get(industry)
        if not positions:
            positions = self.load_positions(industry)
        return positions.get(position_id)

    def list_positions(self, industry: str) -> list[dict]:
        """列出指定行业所有岗位（用于前端展示）"""
        positions = self._positions.get(industry)
        if not positions:
            positions = self.load_positions(industry)

        return [
            {
                "position_id": p.position_id,
                "display_name": p.display_name,
                "icon": p.icon,
                "color": p.color,
                "department": p.department,
                "description": p.description,
            }
            for p in positions.values()
        ]

    def save_position(self, industry: str, position: PositionTemplate) -> Path:
        """将岗位模板写回 YAML 文件（创建或更新）"""
        positions_dir = self.profiles_dir / industry / "positions"
        positions_dir.mkdir(parents=True, exist_ok=True)

        yaml_path = positions_dir / f"{position.position_id}.yaml"
        data = position.to_dict()

        # 原子写入：先写临时文件再重命名
        tmp_path = yaml_path.with_suffix(".yaml.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(
                data, f,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            )
        tmp_path.replace(yaml_path)

        # 清除缓存
        self.invalidate_cache(industry)
        logger.info("保存岗位模板: %s/%s", industry, position.position_id)
        return yaml_path

    def delete_position(self, industry: str, position_id: str) -> bool:
        """删除岗位模板 YAML 文件"""
        yaml_path = self.profiles_dir / industry / "positions" / f"{position_id}.yaml"
        if not yaml_path.exists():
            return False
        yaml_path.unlink()
        self.invalidate_cache(industry)
        logger.info("删除岗位模板: %s/%s", industry, position_id)
        return True

    def invalidate_cache(self, industry: str) -> None:
        """清除指定行业的岗位缓存"""
        self._positions.pop(industry, None)

    def get_workstation_home(self, position: PositionTemplate) -> dict:
        """构建工位首页数据"""
        return {
            "position": {
                "position_id": position.position_id,
                "display_name": position.display_name,
                "icon": position.icon,
                "color": position.color,
                "department": position.department,
                "description": position.description,
            },
            "assistant": {
                "default_model": position.default_model,
            },
            "metrics": [
                {
                    "key": m.key,
                    "name": m.name,
                    "unit": m.unit,
                    "target": m.target,
                    "direction": m.direction,
                    "value": m.value,
                    "change": m.change,
                }
                for m in position.dashboard_metrics
            ],
            "tools": position.tools,
            "knowledge_scope": position.knowledge_scope,
            "onboarding": position.onboarding,
        }

    def get_chat_context(self, position: PositionTemplate) -> dict:
        """获取 Chat 所需的岗位上下文"""
        return {
            "system_prompt": position.effective_system_prompt,
            "tools": position.tools,
            "knowledge_scope": position.knowledge_scope,
            "model": position.default_model,
            "complex_model": position.complex_model,
        }

    def to_agent_config(
        self,
        position: PositionTemplate,
        dynamic_prompt: str | None = None,
    ) -> Any:
        """
        将 PositionTemplate 转为 AgentConfig，用于 V7 岗位感知的 Chat 路径。

        V7.2: 支持 dynamic_prompt 参数，由 PromptAssembler 动态组装。
        如果未提供，回退到静态 system_prompt。
        """
        from core.models import AgentConfig

        essence = dynamic_prompt or position.effective_system_prompt

        return AgentConfig(
            agent_id=f"position-{position.position_id}",
            name=f"{position.display_name}AI助手",
            soul={
                "essence": essence,
            },
            rules={
                "methodology": f"你是{position.display_name}的专属AI助手。{position.description}",
            },
            identity={
                "display_name": f"{position.display_name}AI助手",
                "avatar_emoji": position.icon,
                "color": position.color,
            },
            capabilities={
                "tools": position.tools,
            },
            llm={
                "default_model": position.default_model,
                "complex_model": position.complex_model,
            },
        )
