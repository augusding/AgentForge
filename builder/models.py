"""
AgentForge V3 — Profile Builder 数据模型

定义构建流程各阶段的数据结构。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class BuildPhase(Enum):
    """构建阶段枚举。"""
    INTAKE = "intake"
    GENERATION = "generation"
    REVIEW = "review"
    CALIBRATION = "calibration"
    FINALIZED = "finalized"
    DEPLOYED = "deployed"


@dataclass
class IntakeData:
    """
    客户业务采集数据。

    四个维度：组织、流程、知识、规则。
    """

    # ── 基本信息 ──────────────────────────────────────────
    company_name: str = ""
    industry: str = ""
    industry_description: str = ""
    team_size: int = 0

    # ── 组织维度 ──────────────────────────────────────────
    # 每个 role: {
    #   name: str,              # 岗位名称
    #   responsibilities: str,  # 主要职责描述
    #   daily_tasks: str,       # 日常工作内容
    #   reports_to: str,        # 向谁汇报
    #   collaborates_with: list[str],  # 协作岗位
    #   tools_used: str,        # 使用什么工具
    #   skills_required: str,   # 需要什么技能
    #   experience_tips: str,   # 业务经验/窍门
    #   decision_authority: str # 可以做什么决策，什么需要请示
    # }
    roles: list[dict] = field(default_factory=list)

    # ── 流程维度 ──────────────────────────────────────────
    # 每个 workflow: {
    #   name: str,              # 流程名称
    #   trigger: str,           # 触发条件
    #   description: str,       # 流程描述
    #   steps: list[dict],      # 步骤列表
    #     每个 step: { order, responsible, action, input, output, tools, duration, notes }
    #   exceptions: str,        # 异常处理
    #   success_criteria: str   # 成功标准
    # }
    core_workflows: list[dict] = field(default_factory=list)

    # ── 知识维度 ──────────────────────────────────────────
    # 每个: { type, name, description, file_path, key_points }
    knowledge_sources: list[dict] = field(default_factory=list)

    # 行业术语表: { 术语: 解释 }
    glossary: dict[str, str] = field(default_factory=dict)

    # ── 规则维度 ──────────────────────────────────────────
    # 每个: { scenario, approver, threshold }
    approval_rules: list[dict] = field(default_factory=list)

    sensitive_info: list[str] = field(default_factory=list)
    compliance_requirements: list[str] = field(default_factory=list)
    budget_constraints: dict = field(default_factory=dict)

    # ── 偏好 ─────────────────────────────────────────────
    communication_style: str = ""
    language_preference: str = "zh-CN"
    priority_focus: str = ""


@dataclass
class GeneratedProfile:
    """Builder 生成的 Profile 配置集合。"""
    profile_yaml: str                    # profile.yaml 内容
    squads_yaml: str                     # squads.yaml 内容
    agents: dict[str, str] = field(default_factory=dict)       # {agent_id: yaml内容}
    workflows: dict[str, str] = field(default_factory=dict)    # {workflow_name: yaml内容}
    heartbeats_yaml: str = ""            # heartbeats.yaml 内容
    guardrails_yaml: str = ""            # guardrails_override.yaml 内容
    knowledge_docs: list[dict] = field(default_factory=list)   # [{name, content}]
    industry_intelligence: str = ""      # 阶段1行业知识包 JSON（供前端展示/调试）


@dataclass
class CalibrationCase:
    """校准测试用例。"""
    instruction: str                     # 测试指令
    expected_behavior: str               # 期望行为描述
    expected_output_keywords: list[str] = field(default_factory=list)  # 期望关键词
    actual_result: str = ""              # 实际执行结果
    score: float = 0.0                   # 评分 (0-10)
    feedback: str = ""                   # 评估反馈
    adjustments: list[str] = field(default_factory=list)  # 修正建议


@dataclass
class BuildSession:
    """一次 Profile 构建会话。"""
    session_id: str
    phase: BuildPhase
    intake_data: IntakeData = field(default_factory=IntakeData)
    generated_profile: GeneratedProfile | None = None
    calibration_cases: list[CalibrationCase] = field(default_factory=list)
    calibration_rounds: int = 0
    review_notes: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    org_id: str = ""
    user_id: str = ""
