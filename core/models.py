"""
AgentForge V3 — 核心数据模型定义

所有模块共用的数据结构，确保模块间接口一致。
使用 dataclass 实现，保持轻量。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# ============================================================
# 配置相关
# ============================================================

@dataclass
class AgentConfig:
    """
    Agent 配置，从 agents/*.yaml 加载。

    V4 四层结构:
      soul     — 灵魂（人格内核，信念、气质、边界）
      rules    — 规则（岗位操作手册，权限、方法论、协作契约）
      identity — 身份（前端展示，头像、颜色）
      config   — 配置（技术参数，LLM、记忆、工具）

    向后兼容 V3 字段: soul_core, soul_interface, soul_full, capabilities
    """
    agent_id: str
    name: str
    squad: str = ""                                     # 所属小队ID

    # ── V4 四层结构 ──
    # Layer 1: Soul（灵魂）
    soul: dict = field(default_factory=dict)             # essence, beliefs, vibe, boundaries

    # Layer 2: Rules（规则）
    rules: dict = field(default_factory=dict)            # authority, methodology, collaboration

    # Layer 3: Identity（身份）
    identity: dict = field(default_factory=dict)         # display_name, avatar_emoji, color

    # Layer 4: Config（技术配置）
    skills: list[dict] = field(default_factory=list)     # [{skill: "...", level: N}, ...]
    capabilities: dict = field(default_factory=dict)     # can_delegate, can_access_agents, tools, permission_level
    llm: dict = field(default_factory=dict)              # default_model, complex_model, temperature
    memory: dict = field(default_factory=dict)           # max_short_term, retrieval_top_k, auto_summarize_after
    blackboard: dict = field(default_factory=dict)       # watch_patterns, trigger_on（可选）

    # ── V3 兼容字段（从 V4 字段派生，或直接从旧格式读取）──
    soul_core: str = ""          # 兼容 V3: ≤50字，Level 0 常驻
    soul_interface: str = ""     # 兼容 V3: ~100字，跨Agent协作时用
    soul_full: str = ""          # 兼容 V3: 不限字数，Level 2 加载

    def __post_init__(self):
        """V3 ↔ V4 双向兼容：确保两种格式的字段都有值。"""
        # V4 → V3: 如果有新格式 soul，生成旧格式兼容字段
        if self.soul and not self.soul_core:
            self.soul_core = self.soul.get("essence", "")
        if self.rules and not self.soul_interface:
            self.soul_interface = self.rules.get("collaboration", "")
        if self.soul and not self.soul_full:
            self.soul_full = self._build_soul_full_from_v4()

        # V3 → V4: 如果只有旧格式，构建新格式兼容字段
        if self.soul_core and not self.soul:
            self.soul = {"essence": self.soul_core}
        if self.soul_interface and not self.rules:
            self.rules = {"collaboration": self.soul_interface}

    def _build_soul_full_from_v4(self) -> str:
        """从 V4 结构化字段合成 V3 的 soul_full 文本。"""
        parts = []
        essence = self.soul.get("essence", "")
        if essence:
            parts.append(f"## 我是谁\n{essence}")

        beliefs = self.soul.get("beliefs", [])
        if beliefs:
            lines = "\n".join(f"- {b}" for b in beliefs)
            parts.append(f"## 我信什么\n{lines}")

        methodology = self.rules.get("methodology", "")
        if methodology:
            parts.append(f"## 我怎么工作\n{methodology}")

        vibe = self.soul.get("vibe", "")
        if vibe:
            parts.append(f"## 我的脾气\n{vibe}")

        boundaries = self.soul.get("boundaries", [])
        authority = self.rules.get("authority", [])
        all_bounds = boundaries + authority
        if all_bounds:
            lines = "\n".join(f"- {b}" for b in all_bounds)
            parts.append(f"## 我的边界\n{lines}")

        return "\n\n".join(parts)

    # ── 便捷属性 ──
    def get_skill_level(self, skill_id: str) -> int:
        """获取 Agent 在指定技能上的等级，没有该技能返回 0。"""
        for s in self.skills:
            if s.get("skill") == skill_id:
                return s.get("level", 1)
        return 0

    def has_skill(self, skill_id: str) -> bool:
        """检查 Agent 是否拥有指定技能。"""
        return any(s.get("skill") == skill_id for s in self.skills)


@dataclass
class SquadConfig:
    """小队配置，从 squads.yaml 加载。"""
    squad_id: str
    name: str
    lead: str               # lead agent_id
    members: list[str]      # agent_id 列表
    kpi: str = ""


@dataclass
class ProfileConfig:
    """行业 Profile 配置，从 profile.yaml 加载。"""
    industry: str
    description: str
    glossary: dict[str, str] = field(default_factory=dict)      # 行业术语
    principles: list[str] = field(default_factory=list)          # 行业原则
    sop_triggers: list[dict] = field(default_factory=list)       # 关键词→工作流映射
    llm_preference: dict = field(default_factory=dict)           # 行业模型偏好
    kpi_definitions: dict = field(default_factory=dict)


@dataclass
class WorkflowConfig:
    """工作流配置（V1 兼容），从 workflows/*.yaml 加载。"""
    name: str
    trigger: str
    steps: list[dict] = field(default_factory=list)  # 每步: id, agent, instruction, input_from, output, type, condition 等


# ── WorkflowV2 DAG 模型 ──────────────────────────────────


@dataclass
class WorkflowNode:
    """
    工作流 DAG 中的一个节点。

    节点类型:
    - task:         普通执行节点，Agent 执行指令
    - condition:    条件分支节点，evaluate expression 选路
    - approval:     人类审批节点，暂停等待审批
    - sub_workflow:  子流程节点，调用另一个 workflow
    - human_input:  人工输入节点，暂停收集用户结构化数据
    - loop:         循环节点，重复执行 body 直到条件不满足
    """
    id: str
    type: str = "task"                # "task" | "condition" | "approval" | "sub_workflow" | "human_input" | "loop"

    # ── task / approval 节点 ──
    skill: str = ""                   # V2: 技能驱动（优先）
    agent: str = ""                   # V1 兼容: 指定 Agent（降级）
    instruction: str = ""
    output: str = ""                  # Blackboard 写入 key
    depends_on: list[str] = field(default_factory=list)  # 显式依赖
    max_retries: int = 2

    # ── condition 节点 ──
    expression: str = ""              # 条件表达式（如 "severity == 'high'"）
    on_true: str | list[str] = ""     # 表达式为 True 时跳转的节点 ID
    on_false: str | list[str] = ""    # 表达式为 False 时跳转的节点 ID

    # ── sub_workflow 节点 ──
    workflow_ref: str = ""            # 引用的 workflow name
    params_map: dict = field(default_factory=dict)  # 参数透传映射

    # ── human_input 节点 ──
    input_schema: list[dict] = field(default_factory=list)
    # 每项: {name, type: "text"|"number"|"select"|"textarea", label, required, options?, default?}
    input_prompt: str = ""            # 展示给用户的提示文字

    # ── loop 节点 ──
    loop_body: list[str] = field(default_factory=list)  # body 节点 ID 列表

    # ── 循环保护 ──
    max_iterations: int = 0           # >0 时该节点可循环，超限自动终止

    # ── 元数据 ──
    metadata: dict = field(default_factory=dict)


@dataclass
class WorkflowTrigger:
    """工作流触发定义。"""
    keywords: list[str] = field(default_factory=list)  # 关键词匹配
    semantic: str = ""                                  # 语义匹配描述
    priority: int = 0                                   # 触发优先级（高→优先）


@dataclass
class WorkflowV2:
    """
    V2 工作流定义 — DAG 结构。

    与 V1 WorkflowConfig 的关键区别:
    - nodes 替代 steps，明确 DAG 语义
    - 节点使用 skill 驱动（兼容 agent 指定）
    - 支持条件分支、循环、子流程、参数化
    - depends_on 显式声明依赖（系统自动推断并行）
    - version 支持多版本共存
    """
    name: str
    description: str = ""
    version: str = "1.0"

    # 触发
    trigger: WorkflowTrigger = field(default_factory=WorkflowTrigger)

    # 参数化模板
    parameters: list[dict] = field(default_factory=list)
    # 每项: {name: str, type: str, required: bool, default: Any, description: str}

    # DAG 节点
    nodes: list[WorkflowNode] = field(default_factory=list)

    # 元数据
    metadata: dict = field(default_factory=dict)
    # changelog, author, created_at 等

    # ── 查询方法 ──

    def get_node(self, node_id: str) -> WorkflowNode | None:
        """按 ID 查找节点。"""
        for n in self.nodes:
            if n.id == node_id:
                return n
        return None

    def get_root_nodes(self) -> list[WorkflowNode]:
        """获取入口节点（无依赖的节点）。"""
        return [n for n in self.nodes if not n.depends_on]

    def get_dependents(self, node_id: str) -> list[WorkflowNode]:
        """获取依赖于指定节点的所有下游节点。"""
        return [n for n in self.nodes if node_id in n.depends_on]

    def get_task_nodes(self) -> list[WorkflowNode]:
        """获取所有 task 类型节点。"""
        return [n for n in self.nodes if n.type == "task"]

    def validate(self) -> list[str]:
        """校验 DAG 合法性，返回错误列表。"""
        errors: list[str] = []
        node_ids = {n.id for n in self.nodes}

        # 检查节点 ID 唯一性
        if len(node_ids) != len(self.nodes):
            seen: set[str] = set()
            for n in self.nodes:
                if n.id in seen:
                    errors.append(f"重复的节点 ID: {n.id}")
                seen.add(n.id)

        # 检查依赖引用合法性
        for n in self.nodes:
            for dep in n.depends_on:
                if dep not in node_ids:
                    errors.append(f"节点 {n.id} 依赖不存在的节点: {dep}")

        # 检查条件节点的跳转目标
        for n in self.nodes:
            if n.type == "condition":
                if not n.expression:
                    errors.append(f"条件节点 {n.id} 缺少 expression")
                for target in self._normalize_targets(n.on_true):
                    if target not in node_ids:
                        errors.append(f"条件节点 {n.id} on_true 引用不存在的节点: {target}")
                for target in self._normalize_targets(n.on_false):
                    if target not in node_ids:
                        errors.append(f"条件节点 {n.id} on_false 引用不存在的节点: {target}")

        # 检查 loop 节点
        for n in self.nodes:
            if n.type == "loop":
                if not n.loop_body:
                    errors.append(f"循环节点 {n.id} 缺少 loop_body")
                for body_id in n.loop_body:
                    if body_id not in node_ids:
                        errors.append(f"循环节点 {n.id} loop_body 引用不存在的节点: {body_id}")
                if n.max_iterations <= 0:
                    errors.append(f"循环节点 {n.id} max_iterations 必须 > 0")

        # 检查 human_input 节点
        for n in self.nodes:
            if n.type == "human_input":
                if not n.input_schema:
                    errors.append(f"人工输入节点 {n.id} 缺少 input_schema")

        # 检查环路（简单 DFS）
        if not errors:
            cycle = self._detect_cycle()
            if cycle:
                errors.append(f"检测到环路: {' → '.join(cycle)}")

        return errors

    def _detect_cycle(self) -> list[str] | None:
        """DFS 检测环路，返回环路节点链或 None。"""
        WHITE, GRAY, BLACK = 0, 1, 2
        color: dict[str, int] = {n.id: WHITE for n in self.nodes}
        parent: dict[str, str] = {}

        # 构建邻接表（包括条件节点的跳转）
        adj: dict[str, list[str]] = {n.id: [] for n in self.nodes}
        for n in self.nodes:
            # depends_on 是反向边（被依赖 → 当前），不构成 adj
            # adj 应该是正向边：当前节点完成后触发的下游
            pass

        # 正向: depends_on 的反向 + condition 跳转
        for n in self.nodes:
            for dep in n.depends_on:
                if dep in adj:
                    adj[dep].append(n.id)
            if n.type == "condition":
                for t in self._normalize_targets(n.on_true) + self._normalize_targets(n.on_false):
                    if t in adj:
                        adj[n.id].append(t)

        def dfs(u: str) -> list[str] | None:
            color[u] = GRAY
            for v in adj.get(u, []):
                if color[v] == GRAY:
                    return [v, u]  # 找到环
                if color[v] == WHITE:
                    parent[v] = u
                    result = dfs(v)
                    if result:
                        return result
            color[u] = BLACK
            return None

        for n in self.nodes:
            if color[n.id] == WHITE:
                result = dfs(n.id)
                if result:
                    return result
        return None

    @staticmethod
    def _normalize_targets(targets: str | list[str]) -> list[str]:
        """将 on_true/on_false 标准化为列表。"""
        if not targets:
            return []
        if isinstance(targets, str):
            return [targets]
        return list(targets)


@dataclass
class HeartbeatJobConfig:
    """定时任务配置，从 heartbeats.yaml 加载。"""
    name: str
    schedule: str           # cron 表达式 或 interval 格式
    trigger_type: str       # "cron" | "interval" | "condition"
    agent: str              # 执行 agent_id
    instruction: str        # 任务指令
    notify: list[str] = field(default_factory=list)  # 通知渠道
    enabled: bool = True


@dataclass
class ForgeConfig:
    """全局配置，从 config/forge.yaml 加载。"""
    name: str
    version: str
    owner: str
    language: str
    llm: dict = field(default_factory=dict)               # providers, routing, budget, fallback_chain
    context: dict = field(default_factory=dict)            # level0/1/2_max_tokens, cache_ttl
    memory: dict = field(default_factory=dict)             # backend, db_path, vector_store
    knowledge: dict = field(default_factory=dict)          # enabled, chunk_size, retrieval_top_k
    reasoning: dict = field(default_factory=dict)           # 深度推理配置: enabled, budgets, enable_for
    tools: dict = field(default_factory=dict)              # dynamic_creation, mcp
    guardrails: dict = field(default_factory=dict)         # budget, output, permission, approval
    channels: dict = field(default_factory=dict)           # cli, feishu, wecom, api, gateway
    feishu: dict = field(default_factory=dict)
    wecom: dict = field(default_factory=dict)
    external_workflows: dict = field(default_factory=dict) # n8n/dify 配置
    heartbeat: dict = field(default_factory=dict)
    observability: dict = field(default_factory=dict)
    logging: dict = field(default_factory=dict)


# ============================================================
# 运行时相关
# ============================================================

@dataclass
class Mission:
    """一次任务实例。"""
    id: str                                     # UUID
    instruction: str                            # 用户原始指令
    mode: str = "plan"                          # "chat" | "plan"
    target_agent: str | None = None             # 指定执行 Agent
    target_squad: str | None = None             # 预留
    target_agents: list[str] | None = None      # 多 Agent 指定
    context: dict = field(default_factory=dict) # 附加上下文
    priority: str = "P1"                        # "P0" | "P1" | "P2"
    constraints: dict = field(default_factory=dict)  # max_steps, max_tokens, timeout 等
    force_model: str | None = None              # 强制使用某个模型


@dataclass
class StepResult:
    """单步执行结果。"""
    step_id: str
    agent_id: str
    content: str
    tokens_used: int = 0
    model: str = ""
    quality_score: float | None = None
    quality_decision: str = "pass"   # "pass" | "retry" | "replan" | "abort"
    duration: float = 0.0
    tool_calls: list[dict] = field(default_factory=list)


@dataclass
class MissionResult:
    """任务最终结果。"""
    mission_id: str
    status: str = "completed"                   # "completed" | "aborted" | "failed"
    content: str = ""                           # 最终输出内容
    results: list[dict] = field(default_factory=list)   # 每步的详细结果
    tokens_used: int = 0
    cost: float = 0.0
    duration: float = 0.0                       # 秒
    trace: list[dict] = field(default_factory=list)     # Mission Trace 追踪链
    model_used: str = ""


# ============================================================
# Blackboard 相关
# ============================================================

@dataclass
class BlackboardState:
    """Blackboard 共享状态。"""
    mission_id: str
    goal: str
    status: str = "planning"                    # "planning" | "executing" | "completed" | "aborted"
    deliverables: dict = field(default_factory=dict)    # {key: {value, author, time}}
    blockers: list[dict] = field(default_factory=list)  # [{desc, author, time}]
    messages: list[dict] = field(default_factory=list)  # [{from, to, content, time}]
    observers: dict = field(default_factory=dict)       # {agent_id: {pattern, trigger}}


# ============================================================
# 记忆相关
# ============================================================

@dataclass
class MemoryEntry:
    """单条记忆。"""
    id: str
    agent_id: str
    content: str
    type: str = "short_term"        # "short_term" | "long_term"
    importance: float = 0.5         # 0-1
    mission_id: str | None = None
    created_at: str = ""
    decay_weight: float = 1.0       # 时间衰减权重
    # === V3.2 新增字段 ===
    category: str = "insight"       # insight/lesson/decision/preference/pattern/warning
    source: str = "auto_extract"    # "auto_extract"（被动提取）| "agent_initiative"（主动写入）
    importance_label: str = "medium" # low/medium/high/critical
    scope: str = "private"          # private/squad/org
    related_to: str | None = None   # 关联实体（产品名、客户名等）
    is_distilled: bool = False      # 是否已被提炼到长期记忆
    distilled_into: str | None = None  # 提炼后的长期记忆ID
    access_count: int = 0           # 被检索引用的次数
    last_accessed_at: str | None = None  # 最近一次被引用的时间


@dataclass
class PlaybookEntry:
    """经验规则条目（Personal Playbook）。"""
    id: str
    agent_id: str
    rule: str                       # 经验规则，一句话描述
    context: str                    # 什么场景下适用
    evidence: list[str] = field(default_factory=list)  # 支撑案例 mission_id 列表
    created_at: str = ""
    updated_at: str = ""
    confidence: float = 0.5         # 置信度 0-1
    applied_count: int = 0          # 被应用的次数
    success_count: int = 0          # 应用后成功的次数
    status: str = "active"          # active / deprecated / merged


@dataclass
class SharedMemoryEntry:
    """共享记忆条目。"""
    id: str
    scope: str              # "squad" | "project" | "org"
    scope_id: str           # squad_id 或 project_id 或 "global"
    content: str
    author: str
    created_at: str = ""


# ============================================================
# 工具相关
# ============================================================

@dataclass
class SkillDefinition:
    """
    技能定义，从 skills/*.yaml 加载。

    Skill ≠ Tool。
    Tool = 原子操作（web_search, code_executor）
    Skill = 解决一类问题的能力，组合多个 Tool + 专业知识
    """
    skill_id: str
    name: str
    description: str = ""
    version: str = "1.0"
    # 工具关联
    required_tools: list[str] = field(default_factory=list)
    optional_tools: list[str] = field(default_factory=list)
    # 知识包
    knowledge: dict = field(default_factory=dict)       # methodology, output_template, domain_hints, learned_patterns
    # 质量标准
    quality_criteria: dict = field(default_factory=dict) # must_have: [], nice_to_have: []
    # 复杂度分级
    complexity_levels: dict = field(default_factory=dict) # basic, intermediate, advanced


@dataclass
class ToolDefinition:
    """工具定义。"""
    name: str
    description: str
    parameters: dict = field(default_factory=dict)          # JSON Schema
    handler: str = ""                                       # 函数路径
    allowed_agents: list[str] | None = None                 # None=所有Agent可用
    level: str = "builtin"          # "builtin" | "official" | "trial" | "temporary"
    risk_level: str = "low"         # "low" | "medium" | "high"
    category: str = "general"       # "document"|"image"|"audio"|"web"|"system"|"data"|"developer"
    visible: bool = True            # False = 前端隐藏，引擎仍可调用


# ============================================================
# 上下文相关
# ============================================================

@dataclass
class ContextResult:
    """上下文构建结果。"""
    system_prompt: str
    complexity: str         # "simple" | "medium" | "complex"
    level: int              # 0, 1, 2
    token_count: int = 0


# ============================================================
# 质量门控相关
# ============================================================

@dataclass
class QualityDecision:
    """质量评估决策。"""
    decision: str           # "pass" | "retry" | "replan" | "abort"
    score: float | None = None
    feedback: str = ""
    method: str = "rule"    # "rule" | "llm"


# ============================================================
# 护栏相关
# ============================================================

@dataclass
class OutputCheckResult:
    """输出安全检查结果。"""
    allowed: bool                                       # 是否通过
    content: str                                        # 净化后的内容
    has_pii: bool = False
    pii_types: list[str] = field(default_factory=list)  # ["phone", "id_card", "email"]
    has_sensitive_keywords: bool = False
    violations: list[str] = field(default_factory=list)
    original_content: str = ""                          # 原始内容（审计）
    reason: str = ""



@dataclass
class ApprovalRequest:
    """人类审批请求 — DAG 审批节点暂停时生成。"""
    id: str                                         # 唯一标识 appr_{uuid8}
    mission_id: str                                 # 所属任务
    node_id: str                                    # DAG 审批节点 ID
    workflow_name: str                              # 工作流名称
    agent_id: str = ""                              # 发起 Agent（审批节点 instruction 的执行者）
    agent_name: str = ""                            # Agent 显示名
    summary: str = ""                               # 摘要（自动从前序交付物汇总）
    full_analysis: str = ""                         # 详情（前序节点完整输出）
    deliverables: dict = field(default_factory=dict)  # 前序步骤产出 key→value
    status: str = "pending"                         # pending | approved | rejected | modified
    decision: str = ""                              # approve | reject | modify
    comment: str = ""                               # 审批人留言
    created_at: str = ""                            # ISO 时间戳
    resolved_at: str = ""                           # 决策时间
    expires_at: str = ""                            # 超时时间（可选）
    org_id: str = ""                                 # 所属组织


@dataclass
class ApprovalResponse:
    """审批决策响应。"""
    request_id: str
    decision: str           # "approve" | "reject" | "modify"
    comment: str = ""
    resolved_by: str = "owner"


# ============================================================
# 文件附件
# ============================================================

@dataclass
class Attachment:
    """文件附件元数据。"""
    file_id: str
    filename: str
    file_type: str          # "image" | "document" | "audio"
    mime_type: str
    size_bytes: int
    parsed_text: str = ""   # 文档提取的文本
    base64_data: str = ""   # 图片 base64
    media_type: str = ""    # 图片 MIME (e.g. "image/png")
    stored_path: str = ""   # 磁盘存储路径（供工具直接操作原始文件）


# ============================================================
# 通信层相关
# ============================================================

@dataclass
class UnifiedMessage:
    """统一消息格式，所有通道共用。"""
    source: str                                         # "cli" | "feishu" | "wecom" | "api" | "webhook"
    channel: str                                        # 通道实例名
    user_id: str                                        # 用户 ID
    user_name: str                                      # 显示名
    content: str                                        # 消息内容
    agent_target: str | None = None                     # 目标 Agent ID
    timestamp: str = ""                                 # ISO 格式
    metadata: dict = field(default_factory=dict)
    session_id: str = ""
    reply_to: str | None = None
    attachments: list[Attachment] = field(default_factory=list)
    org_id: str = ""                                    # V14: 所属组织 ID
    web_search: bool = False                            # 是否启用网络搜索
