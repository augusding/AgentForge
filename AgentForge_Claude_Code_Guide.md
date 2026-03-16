# AgentForge V3 — Claude Code 开发指南

## 给 Claude Code 的总纲

> 这是一个 AI 多智能体协作引擎项目。请严格按照本文档的架构设计、目录结构和模块规格进行开发。
> 开发语言：Python 3.11+
> 开发原则：轻量、模块化、配置驱动、Token精算优先

---

# 一、项目概述

AgentForge 是一个自托管的多智能体协作引擎，核心能力包括：
1. 三级上下文动态加载（Token精算）
2. 多Agent协作（Blackboard + P2P双模式）
3. 自主规划（Plan-Act-Reflect循环）
4. 行业模板体系（Profile）
5. 飞书/企微深度集成
6. 分层记忆系统（三层私有 + 三级共享）
7. RAG知识库
8. 四级工具供给链 + MCP桥接
9. Guardrails四层护栏
10. 可观测性（Mission Trace + Token统计）
11. Heartbeat定时任务
12. 高可用（故障切换/Key轮换/上下文压缩/消息网关）

---

# 二、技术选型

```
语言: Python 3.11+
LLM SDK: anthropic (Claude), openai (DeepSeek/Qwen兼容接口)
存储: SQLite (aiosqlite)
向量: chromadb
CLI: typer + rich
异步: asyncio
飞书: lark-oapi (飞书开放平台官方SDK)
企微: 企业微信SDK或直接HTTP API
WebSocket: websockets
Cron解析: croniter
HTTP客户端: httpx
YAML: pyyaml
文档处理: pypdf, python-docx, pdfplumber
部署: Docker Compose
测试: pytest + pytest-asyncio
```

---

# 三、完整目录结构

请严格按以下结构创建项目：

```
agent-forge/
├── forge.py                        # 主入口CLI (typer)
├── docker-compose.yml
├── Dockerfile
├── install.sh
├── requirements.txt
├── README.md
├── .env.example                    # 环境变量模板
│
├── config/
│   └── forge.yaml                  # 全局配置
│
├── profiles/                       # 行业模板库
│   ├── _base.yaml                  # 所有行业共享的基础配置
│   │
│   ├── internet-product/           # 互联网产品
│   │   ├── profile.yaml            # 行业DNA
│   │   ├── squads.yaml             # 小队编制
│   │   ├── heartbeats.yaml         # 定时任务
│   │   ├── guardrails_override.yaml
│   │   ├── agents/
│   │   │   ├── ceo.yaml
│   │   │   ├── pm.yaml
│   │   │   ├── fullstack.yaml
│   │   │   ├── qa.yaml
│   │   │   ├── tech-writer.yaml
│   │   │   ├── growth-lead.yaml
│   │   │   ├── content.yaml
│   │   │   ├── analyst.yaml
│   │   │   ├── cs.yaml
│   │   │   └── ops.yaml
│   │   ├── workflows/
│   │   │   ├── feature-launch.yaml
│   │   │   ├── bug-fix.yaml
│   │   │   ├── sprint-planning.yaml
│   │   │   ├── code-review.yaml
│   │   │   └── content-publish.yaml
│   │   └── knowledge/
│   │       └── README.md           # 知识库文档放这里
│   │
│   ├── ecommerce/                  # 跨境电商
│   │   ├── profile.yaml
│   │   ├── squads.yaml
│   │   ├── heartbeats.yaml
│   │   ├── guardrails_override.yaml
│   │   ├── agents/
│   │   │   ├── ceo.yaml
│   │   │   ├── sourcing-manager.yaml
│   │   │   ├── listing-specialist.yaml
│   │   │   ├── ad-optimizer.yaml
│   │   │   ├── content.yaml
│   │   │   ├── analyst.yaml
│   │   │   ├── cs.yaml
│   │   │   └── logistics.yaml
│   │   ├── workflows/
│   │   │   ├── new-product-listing.yaml
│   │   │   ├── ad-campaign.yaml
│   │   │   ├── customer-complaint.yaml
│   │   │   └── inventory-check.yaml
│   │   └── knowledge/
│   │
│   ├── real-estate/                # 房产租赁
│   │   ├── profile.yaml
│   │   ├── squads.yaml
│   │   ├── heartbeats.yaml
│   │   ├── agents/
│   │   │   ├── ceo.yaml
│   │   │   ├── listing-agent.yaml
│   │   │   ├── tenant-advisor.yaml
│   │   │   ├── pricing-analyst.yaml
│   │   │   ├── content.yaml
│   │   │   └── cs.yaml
│   │   ├── workflows/
│   │   │   ├── listing-publish.yaml
│   │   │   ├── tenant-matching.yaml
│   │   │   └── dispute-resolution.yaml
│   │   └── knowledge/
│   │
│   └── education/                  # 教育培训
│       ├── profile.yaml
│       ├── squads.yaml
│       ├── heartbeats.yaml
│       ├── agents/
│       │   ├── ceo.yaml
│       │   ├── course-designer.yaml
│       │   ├── content-creator.yaml
│       │   ├── student-advisor.yaml
│       │   ├── marketing.yaml
│       │   └── ops.yaml
│       ├── workflows/
│       │   ├── course-launch.yaml
│       │   └── student-onboarding.yaml
│       └── knowledge/
│
├── core/
│   ├── __init__.py
│   ├── engine.py                   # ForgeEngine: 核心调度引擎
│   ├── agent.py                    # AgentRuntime: Agent运行时
│   ├── planner.py                  # AutonomousPlanner: Plan-Act-Reflect
│   ├── blackboard.py               # Blackboard: 多Agent共享协作
│   ├── context.py                  # ContextBuilder: 三级上下文构建
│   ├── context_window.py           # ContextWindowManager: 上下文压缩
│   ├── quality.py                  # QualityGate: 质量门控
│   ├── router.py                   # MissionRouter: 任务路由
│   ├── llm.py                      # ResilientLLMClient: 高可用LLM调用
│   └── models.py                   # 数据模型定义 (dataclass/pydantic)
│
├── memory/
│   ├── __init__.py
│   ├── store.py                    # MemoryStore: 记忆存储
│   ├── retriever.py                # MemoryRetriever: 语义检索
│   ├── compressor.py               # MemoryCompressor: 自动摘要压缩
│   ├── shared.py                   # SharedMemory: 共享记忆空间
│   └── cache.py                    # ResultCache: 结果缓存
│
├── knowledge/
│   ├── __init__.py
│   ├── rag.py                      # KnowledgeBase: RAG管理器
│   ├── ingester.py                 # DocumentIngester: 文档导入
│   └── chunker.py                  # TextChunker: 文本分块
│
├── tools/
│   ├── __init__.py
│   ├── provider.py                 # ToolProvider: 四级供给链主控
│   ├── registry.py                 # ToolRegistry: 工具注册中心
│   ├── mcp_bridge.py               # MCPBridge: MCP桥接层
│   ├── composer.py                 # ToolComposer: 工具组合器
│   ├── creator.py                  # ToolCreator: 动态创造
│   ├── evolution.py                # ToolEvolution: 工具沉淀进化
│   ├── sandbox.py                  # Sandbox: 沙箱执行
│   └── builtin/
│       ├── __init__.py
│       ├── web_search.py
│       ├── file_ops.py
│       ├── code_executor.py
│       ├── http_request.py
│       ├── data_analysis.py
│       ├── shell_executor.py
│       ├── email_sender.py
│       └── workflow_trigger.py     # 外部工作流触发(n8n等)
│
├── guardrails/
│   ├── __init__.py
│   ├── budget.py                   # BudgetGuard: Token预算护栏
│   ├── output.py                   # OutputGuard: 输出安全过滤
│   ├── permission.py               # PermissionGuard: 权限分级
│   └── approval.py                 # ApprovalGuard: 人工审批
│
├── channels/
│   ├── __init__.py
│   ├── gateway.py                  # MessageGateway: WebSocket消息网关
│   ├── base.py                     # BaseChannel: 通道基类
│   ├── cli.py                      # CLIChannel
│   ├── feishu.py                   # FeishuChannel: 飞书
│   ├── wecom.py                    # WeComChannel: 企业微信
│   ├── webhook.py                  # WebhookChannel
│   └── api.py                      # APIChannel: REST API
│
├── scheduler/
│   ├── __init__.py
│   ├── heartbeat.py                # HeartbeatScheduler: 定时调度
│   └── cron.py                     # CronParser: Cron表达式
│
├── observability/
│   ├── __init__.py
│   ├── tracer.py                   # MissionTracer: 任务追踪链
│   ├── token_tracker.py            # TokenTracker: Token消耗追踪
│   └── stats.py                    # StatsReporter: 统计报告
│
├── data/                           # 运行时数据（gitignore）
│   ├── memories.db
│   ├── chroma/
│   ├── cache/
│   ├── tools_generated/
│   └── logs/
│
└── tests/
    ├── __init__.py
    ├── test_context.py             # 三级上下文测试
    ├── test_llm.py                 # LLM调用测试
    ├── test_agent.py               # Agent运行时测试
    ├── test_planner.py             # 规划器测试
    ├── test_blackboard.py          # Blackboard测试
    ├── test_memory.py              # 记忆系统测试
    ├── test_tools.py               # 工具体系测试
    ├── test_rag.py                 # RAG测试
    ├── test_guardrails.py          # 护栏测试
    └── test_integration.py         # 集成测试
```

---

# 四、核心数据模型

请在 `core/models.py` 中定义以下数据模型（使用 dataclass 或 pydantic）：

```python
"""
核心数据模型定义

所有模块共用的数据结构，确保模块间接口一致。
"""

# === 配置相关 ===

@dataclass
class AgentConfig:
    agent_id: str
    name: str
    soul_core: str          # ≤50字，Level 0常驻
    soul_interface: str     # ~100字，跨Agent协作时用
    soul_full: str          # 不限字数，Level 2加载
    capabilities: dict      # can_delegate, can_access_agents, tools, permission_level
    llm: dict               # default_model, complex_model, temperature
    memory: dict            # max_short_term, retrieval_top_k, auto_summarize_after
    squad: str              # 所属小队ID
    blackboard: dict        # watch_patterns, trigger_on（可选）

@dataclass
class SquadConfig:
    squad_id: str
    name: str
    lead: str               # lead agent_id
    members: list[str]      # agent_id列表
    kpi: str

@dataclass
class ProfileConfig:
    industry: str
    description: str
    glossary: dict[str, str]        # 行业术语
    principles: list[str]           # 行业原则
    sop_triggers: list[dict]        # 关键词→工作流映射
    llm_preference: dict            # 行业模型偏好
    kpi_definitions: dict

@dataclass
class WorkflowConfig:
    name: str
    trigger: str
    steps: list[dict]       # 每步: id, agent, instruction, input_from, output, type, condition等

@dataclass
class ForgeConfig:
    name: str
    version: str
    owner: str
    language: str
    llm: dict               # providers, routing, budget, fallback_chain
    context: dict            # level0/1/2_max_tokens, cache_ttl
    memory: dict             # backend, db_path, vector_store
    feishu: dict             # enabled, app_id_env, app_secret_env
    wecom: dict
    external_workflows: dict # n8n/dify配置
    logging: dict

# === 运行时相关 ===

@dataclass
class Mission:
    id: str                 # UUID
    instruction: str        # 用户原始指令
    mode: str               # "solo" | "squad" | "custom"
    target_agent: str | None        # solo模式指定
    target_squad: str | None        # squad模式指定
    target_agents: list[str] | None # custom模式指定
    context: dict           # 附加上下文
    priority: str           # "P0" | "P1" | "P2"
    constraints: dict       # max_steps, max_tokens, timeout等
    force_model: str | None # 强制使用某个模型

@dataclass
class MissionResult:
    mission_id: str
    status: str             # "completed" | "aborted" | "failed"
    content: str            # 最终输出内容
    results: list[dict]     # 每步的详细结果
    tokens_used: int
    cost: float
    duration: float         # 秒
    trace: list[dict]       # Mission Trace追踪链
    model_used: str

@dataclass
class StepResult:
    step_id: str
    agent_id: str
    content: str
    tokens_used: int
    model: str
    quality_score: float | None
    quality_decision: str   # "pass" | "retry" | "replan" | "abort"
    duration: float
    tool_calls: list[dict]

# === Blackboard相关 ===

@dataclass
class BlackboardState:
    mission_id: str
    goal: str
    status: str             # "planning" | "executing" | "completed" | "aborted"
    deliverables: dict      # {key: {value, author, time}}
    blockers: list[dict]    # [{desc, author, time}]
    messages: list[dict]    # [{from, to, content, time}]
    observers: dict         # {agent_id: {pattern, trigger}}

# === 记忆相关 ===

@dataclass
class MemoryEntry:
    id: str
    agent_id: str
    content: str
    type: str               # "short_term" | "long_term"
    importance: float       # 0-1
    mission_id: str | None
    created_at: str
    decay_weight: float     # 时间衰减权重

@dataclass
class SharedMemoryEntry:
    id: str
    scope: str              # "squad" | "project" | "org"
    scope_id: str           # squad_id 或 project_id 或 "global"
    content: str
    author: str
    created_at: str

# === 工具相关 ===

@dataclass
class ToolDefinition:
    name: str
    description: str
    parameters: dict        # JSON Schema
    handler: str            # 函数路径
    allowed_agents: list[str] | None  # None=所有Agent可用
    level: str              # "builtin" | "official" | "trial" | "temporary"
    risk_level: str         # "low" | "medium" | "high"
```

---

# 五、全局配置文件规格

## config/forge.yaml

```yaml
forge:
  name: "AgentForge"
  version: "3.0.0"
  owner: "Rocky"
  language: "zh-CN"

llm:
  providers:
    anthropic:
      api_keys:
        - env: "ANTHROPIC_API_KEY"
      models:
        haiku: "claude-haiku-4-5-20251001"
        sonnet: "claude-sonnet-4-5-20250929"
        opus: "claude-opus-4-6"
    deepseek:
      api_keys:
        - env: "DEEPSEEK_API_KEY"
      api_base: "https://api.deepseek.com/v1"
      models:
        default: "deepseek-chat"
    qwen:
      api_keys:
        - env: "DASHSCOPE_API_KEY"
      api_base: "https://dashscope.aliyuncs.com/compatible-mode/v1"
      models:
        default: "qwen-max"

  routing:
    quality_scoring: "haiku"
    simple_tasks: "haiku"
    standard_tasks: "sonnet"
    complex_tasks: "opus"
    budget_fallback: "deepseek"

  fallback_chain:
    - "sonnet"
    - "haiku"
    - "deepseek"
    - "qwen"
  cooldown_seconds: 300

  budget:
    daily_limit: 500000
    warning_threshold: 0.8
    downgrade_threshold: 0.9
    hard_stop: true

context:
  level0_max_tokens: 500
  level1_max_tokens: 1500
  level2_max_tokens: 3000
  cache_ttl_hours: 24
  complexity_rules:
    simple_max_chars: 100
    complex_keywords: ["战略", "架构", "重构", "规划", "分析竞品", "制定方案"]

memory:
  backend: "sqlite"
  db_path: "data/memories.db"
  vector_store: "chroma"
  vector_path: "data/chroma"
  default_short_term_limit: 20
  default_retrieval_top_k: 3
  auto_summarize_threshold: 50

knowledge:
  enabled: true
  chunk_size: 500
  chunk_overlap: 100
  retrieval_top_k: 3

tools:
  dynamic_creation:
    enabled: true
    allowed_agents: ["ceo", "fullstack", "analyst"]
    max_code_lines: 50
    max_execution_time: 10
    max_creations_per_day: 20
  mcp:
    enabled: false
    servers: []

guardrails:
  budget:
    enabled: true
  output:
    enabled: true
    pii_detection: true
  permission:
    enabled: true
    levels:
      1: { access: ["public_data", "own_memory"] }
      2: { access: ["public_data", "squad_data", "own_memory"] }
      3: { access: ["all"] }
  approval:
    enabled: true
    triggers:
      - keywords: ["价格", "合同", "法律", "删除"]
        action: "notify_owner"

channels:
  cli:
    enabled: true
  feishu:
    enabled: false
    app_id_env: "FEISHU_APP_ID"
    app_secret_env: "FEISHU_APP_SECRET"
  wecom:
    enabled: false
    corp_id_env: "WECOM_CORP_ID"
    agent_id_env: "WECOM_AGENT_ID"
    secret_env: "WECOM_SECRET"
  api:
    enabled: true
    port: 8080
    auth_key_env: "AGENTFORGE_API_KEY"
  gateway:
    enabled: true
    port: 8765

external_workflows:
  n8n:
    enabled: false
    base_url: ""
    auth_key_env: "N8N_API_KEY"

heartbeat:
  enabled: true
  check_interval: 60

observability:
  token_tracking: true
  mission_tracing: true
  log_level: "INFO"
  log_file: "data/logs/forge.log"
```

---

# 六、开发顺序（按依赖关系）

请严格按以下顺序开发，每完成一个模块确保可独立测试：

## 步骤1: 项目初始化 + 数据模型

```
创建项目目录结构
创建 requirements.txt
创建 core/models.py（所有数据模型）
创建 config/forge.yaml
创建 .env.example
创建基础的 forge.py（CLI框架，只有 help 命令）
确保 pip install 和 python forge.py --help 能运行
```

## 步骤2: 配置加载器

```
创建配置加载模块（可以在 core/engine.py 中先写）：
- 加载 forge.yaml
- 加载 Profile（profile.yaml + squads.yaml + agents/*.yaml + workflows/*.yaml）
- 加载 heartbeats.yaml
- 加载 guardrails_override.yaml
- 合并 _base.yaml 和行业 profile
- 环境变量解析（从 .env 读取 API Key 等）

创建1个完整的行业Profile作为测试数据：
- profiles/ecommerce/ 全部文件

forge.py 添加命令：
- forge config show（显示当前配置）
- forge agents list（列出当前Profile的所有Agent）
- forge squads list（列出小队）
```

## 步骤3: LLM调用层

```
创建 core/llm.py — ResilientLLMClient:
- 支持 Anthropic (Claude) API 调用
- 支持 OpenAI兼容接口 (DeepSeek, Qwen)
- 模型分级路由（规则判断：任务类型→模型选择）
- 故障自动切换链
- API Key轮换 + 冷却机制
- Token消耗记录（每次调用记录 input/output tokens）
- 流式响应支持

创建 observability/token_tracker.py — TokenTracker:
- 记录每次LLM调用的token消耗
- 按agent/model/日期聚合统计
- SQLite存储

创建 guardrails/budget.py — BudgetGuard:
- 检查日Token消耗是否超限
- 超warning阈值→日志警告
- 超downgrade阈值→返回降级模型建议
- 超hard_stop→拒绝调用

测试：直接调用 ResilientLLMClient 发送一条消息，验证多模型切换和Token记录。
```

## 步骤4: 三级上下文构建器

```
创建 core/context.py — ContextBuilder:
- assess_complexity(mission): 规则判断任务复杂度（simple/medium/complex）
  - 简单：instruction < 100字 且 无协作 且 不含复杂关键词
  - 复杂：有多Agent协作 或 含"战略/架构/规划"等关键词
  - 其余为中等
- build(agent_config, mission, complexity): 构建prompt
  - Level 0: soul_core + instruction + output_format + profile.principles
  - Level 1: + 记忆检索结果 + 协作agent接口 + blackboard摘要 + RAG结果
  - Level 2: + soul_full + 决策链 + glossary
- 返回构建好的system prompt字符串
- 记录实际使用的token数

创建 core/context_window.py — ContextWindowManager:
- 监控当前对话messages的token数
- <70%: 不处理
- 70-85%: 用Haiku摘要压缩旧消息
- 85-95%: 激进压缩（仅保留最近1轮+全局摘要）
- >95%: 抛出ContextOverflowError

创建 memory/cache.py — ResultCache:
- 基于instruction的哈希做key
- TTL过期机制
- 命中时直接返回缓存结果（零Token消耗）

测试：给定一个agent_config和mission，验证三级上下文构建输出正确，token数在预期范围内。
```

## 步骤5: 记忆系统

```
创建 memory/store.py — MemoryStore:
- SQLite表设计：memories(id, agent_id, content, type, importance, mission_id, created_at, embedding_id)
- store(agent_id, content, type, importance, mission_id)
- get_short_term(agent_id, limit)
- get_decisions(agent_id, limit)
- auto_summarize(agent_id): 超阈值时用Haiku摘要压缩旧记忆
- delete / clear

创建 memory/retriever.py — MemoryRetriever:
- ChromaDB集合管理
- store_embedding(memory_entry)
- search(query, agent_id, top_k): 语义检索
- 返回相关记忆列表

创建 memory/shared.py — SharedMemory:
- SQLite表：shared_memories(id, scope, scope_id, content, author, created_at)
- store(scope, scope_id, content, author)
- get(scope, scope_id, limit)
- 权限检查：agent只能访问自己权限范围内的共享记忆

创建 memory/compressor.py — MemoryCompressor:
- compress(memories: list) -> str: 用Haiku将多条记忆压缩为一段摘要
- 压缩后替换原始记忆条目

测试：存入记忆→语义检索→验证返回结果相关性。
```

## 步骤6: Agent运行时

```
创建 core/agent.py — AgentRuntime:
- __init__(agent_config, llm_client, memory_store, memory_retriever, ...): 初始化
- execute(mission) -> MissionResult: 核心执行流程
  1. context = context_builder.build(self.config, mission)
  2. model = self._select_model(mission)
  3. response = await llm_client.chat(model, system=context, messages=...)
  4. 如果response有tool_calls → 调用ToolProvider处理 → 结果回传LLM → 循环
  5. 存储记忆
  6. 返回MissionResult
- _select_model(mission): 根据复杂度和预算选模型

创建 core/router.py — MissionRouter:
- route(user_input) -> Mission: 解析用户输入，判断模式
  - 包含 @agent_id → solo模式
  - 包含"小队/团队" → squad模式
  - 匹配SOP关键词 → 对应workflow
  - 其他 → 自动判断（默认solo，让CEO决定是否需要协作）
- 解析目标agent/squad

forge.py 添加命令：
- forge chat: 交互式对话（调用router→agent执行→显示结果）
- forge chat --agent <id>: 指定Agent对话
- forge mission "<instruction>": 一次性任务
- forge mission "<instruction>" --agent <id>

测试：通过CLI与单个Agent对话，验证完整的 输入→路由→上下文构建→LLM调用→输出 链路。
```

## 步骤7: Quality Gate + Plan-Act-Reflect

```
创建 core/quality.py — QualityGate:
- evaluate(mission_goal, step_result) -> QualityDecision:
  规则层（零Token）：
  - 输出为空 → retry
  - 长度<最小阈值 → retry
  - 含拒绝词("我无法"/"对不起我不能") → retry（调整prompt）
  - 单步Token超预算 → abort
  返回 "pass" 如果规则都通过

  LLM层（仅规则无法判断复杂任务时）：
  - Haiku打分 "目标:{goal} 结果:{summary} 评分1-10"
  - max_tokens=100
  - <6分 → retry(附反馈)
  - >=6分 → pass

创建 core/planner.py — AutonomousPlanner:
- plan(goal, constraints) -> ExecutionPlan:
  1. 尝试匹配预定义workflow（SOP关键词匹配）
  2. 命中→workflow作为初始计划
  3. 未命中→调用LLM自主规划（Sonnet，输出JSON格式的步骤列表）

- run_mission(goal, constraints, blackboard) -> MissionResult:
  Plan-Act-Reflect循环：
  for i in range(max_steps):
      step = plan.next_step()
      # Act
      result = await execute_step(step)
      blackboard.write(step.id, result)
      # Reflect
      reflection = await reflect(goal, plan, result, blackboard)
      match reflection.decision:
          "continue" → 继续
          "retry" → plan.requeue(step, feedback)
          "replan" → plan = await revise_plan(plan, reason)
          "abort" → return aborted
          "done" → break

- reflect(goal, plan, result, blackboard) -> Reflection:
  1. 调用QualityGate评估
  2. 检查Blackboard是否有blocker
  3. 返回决策

- execute_step(step) -> StepResult:
  - 实例化目标agent的Runtime
  - 执行
  - 记录trace

测试：创建一个2步的squad任务，验证Plan→Act→Reflect→Quality Gate完整循环。
```

## 步骤8: Blackboard

```
创建 core/blackboard.py — Blackboard:
- __init__(mission_id, goal)
- write(key, value, author): 写入成果
- read(key): 读取成果
- raise_blocker(description, author): 标记阻塞
- resolve_blocker(blocker_id, resolver): 解除阻塞
- post_message(from_agent, content, to_agent=None): 发消息
- subscribe(agent_id, pattern, trigger_condition): 订阅事件
- get_summary(for_agent, max_tokens): 为特定agent生成摘要（只返回相关内容）
- get_blockers(): 获取所有未解决的阻塞项
- _notify_observers(event_type, data): 触发观察者回调

Blackboard实例生命周期：每个Mission创建一个，Mission完成后归档。

与Planner集成：
- squad模式下，Planner创建Blackboard
- 每步执行结果自动写入Blackboard
- Reflect时检查Blackboard状态

测试：3个Agent通过Blackboard协作完成一个任务，验证写入/读取/阻塞/消息功能。
```

## 步骤9: 工具体系

```
创建 tools/registry.py — ToolRegistry:
- register(tool_definition): 注册工具
- exact_match(name) -> ToolDefinition: 精确匹配
- semantic_search(description, top_k) -> list: 语义模糊匹配
- all() -> list: 所有工具
- get_for_agent(agent_id) -> list: 获取agent可用的工具

创建 tools/provider.py — ToolProvider:
- resolve(need, agent_id) -> ToolDefinition:
  Level 1 → Level 2 → Level 2.5(MCP) → Level 3(组合) → Level 4(创造)
- execute(tool, params) -> str: 执行工具

创建 tools/composer.py — ToolComposer:
- try_compose(need, available_tools) -> ComposedTool | None
  用Haiku判断是否可以用现有工具组合完成

创建 tools/creator.py — ToolCreator:
- create(need) -> DynamicTool
  Sonnet生成代码→静态安全扫描→沙箱测试→风险评估

创建 tools/sandbox.py — Sandbox:
- execute(code, test_input, timeout, memory_limit) -> SandboxResult
  subprocess执行，资源限制

创建 tools/evolution.py — ToolEvolution:
- record_usage(tool_name, success): 记录使用情况
- check_promotion(tool_name): 检查是否可以晋升
- promote(tool_name, level): 晋升

创建 tools/mcp_bridge.py — MCPBridge:
- discover(need) -> MCPTool | None
- call(tool, params) -> result（带超时和降级保护）

创建所有内置工具 tools/builtin/*:
- 每个工具是一个async函数
- 用装饰器注册到registry

测试：验证四级供给链的逐级降级逻辑。
```

## 步骤10: RAG知识库

```
创建 knowledge/chunker.py — TextChunker:
- chunk(text, chunk_size, overlap) -> list[str]

创建 knowledge/ingester.py — DocumentIngester:
- ingest_file(file_path): 根据扩展名选择提取方式
  - .txt/.md: 直接读取
  - .pdf: pypdf/pdfplumber提取
  - .docx: python-docx提取
- ingest_directory(dir_path): 批量导入

创建 knowledge/rag.py — KnowledgeBase:
- __init__(profile_name, chroma_client)
- ingest(file_path): 文档→文本→分块→Embedding→ChromaDB
- query(question, top_k) -> list[str]: 语义检索
- load_profile_knowledge(profile_path): 加载Profile自带知识

与ContextBuilder集成：
- Level 1上下文中，如果有RAG结果，注入为"[参考知识]"

forge.py添加命令：
- forge knowledge add <file_path>
- forge knowledge list
- forge knowledge clear

测试：导入一个PDF→查询→验证返回相关片段。
```

## 步骤11: Guardrails护栏

```
完善 guardrails/budget.py（步骤3已创建基础版）

创建 guardrails/output.py — OutputGuard:
- check(content, profile_config) -> OutputCheckResult
  - 正则过滤（行业敏感词，从guardrails_override加载）
  - PII检测（手机号/身份证/邮箱等正则）
  - 脱敏处理

创建 guardrails/permission.py — PermissionGuard:
- check_access(agent_config, resource_type) -> bool
  根据agent的permission_level和config中的levels定义判断

创建 guardrails/approval.py — ApprovalGuard:
- check(content, agent_config) -> ApprovalCheckResult
  - 关键词触发检查
  - 需要审批时标记为pending，通知owner（飞书/日志）
  - 返回 approved / pending / blocked

测试：验证敏感词过滤、PII脱敏、权限检查。
```

## 步骤12: 通信层

```
创建 channels/base.py — BaseChannel:
- receive(message) -> UnifiedMessage: 接收并转为统一格式
- send(agent_id, content, metadata): 发送
- 定义 UnifiedMessage 格式: {source, channel, user_id, content, agent_target, metadata}

创建 channels/gateway.py — MessageGateway:
- WebSocket服务
- 统一消息路由
- 跨渠道上下文管理（同一用户不同渠道共享上下文）
- 消息分发到ForgeEngine

创建 channels/cli.py — CLIChannel:
- Rich美化的交互式对话界面
- 支持 @agent 指令
- 显示任务进度、Token消耗

创建 channels/feishu.py — FeishuChannel:
- 飞书机器人消息接收（HTTP回调）
- @Agent路由解析
- 消息卡片构建（任务进度/成本/操作按钮）
- 多Agent身份显示（通过卡片头像和名称区分）
- 主动消息推送（Heartbeat结果/告警）

创建 channels/wecom.py — WeComChannel:
- 企业微信机器人消息接收
- 类似飞书通道的功能

创建 channels/api.py — APIChannel:
- POST /api/v1/agent/invoke: 外部调用Agent
- POST /api/v1/mission/create: 创建任务
- GET /api/v1/stats: 获取统计
- GET /api/v1/agents: Agent列表

创建 channels/webhook.py — WebhookChannel:
- 接收外部Webhook回调

测试：CLI对话测试、API调用测试。
```

## 步骤13: Heartbeat定时任务

```
创建 scheduler/cron.py — CronParser:
- 封装croniter
- parse(expression) -> 下次执行时间
- is_due(expression) -> bool

创建 scheduler/heartbeat.py — HeartbeatScheduler:
- load_from_profile(profile_path): 从heartbeats.yaml加载
- add_job(config): 添加定时任务
- remove_job(name): 移除
- run(): asyncio主循环，每分钟检查到期任务
- 到期任务→调用ForgeEngine执行→结果通知（飞书/企微/日志）
- 支持: cron / interval / condition 三种触发模式

forge.py添加命令:
- forge heartbeat list
- forge heartbeat run（启动调度器）

测试：创建一个每分钟执行的测试任务，验证调度正确。
```

## 步骤14: 可观测性

```
完善 observability/token_tracker.py（步骤3已创建基础版）:
- 添加按日/周/月聚合
- 按agent/model分组统计
- 节省比例计算（对比全量加载的预估值）

创建 observability/tracer.py — MissionTracer:
- start_trace(mission): 开始追踪
- log_step(step_id, agent_id, model, tokens, duration, quality_decision): 记录步骤
- log_replan(reason): 记录重规划
- end_trace(status): 结束追踪
- get_trace(mission_id) -> list[dict]: 获取完整追踪链
- 存储到SQLite

创建 observability/stats.py — StatsReporter:
- daily_report() -> str: 日报（Rich格式化）
- agent_ranking() -> str: Agent消耗排行
- quality_stats() -> str: 质量门控统计
- tool_stats() -> str: 工具调用统计

forge.py添加命令:
- forge stats: 今日统计
- forge stats --week: 本周统计
- forge stats --agent <id>: 指定Agent
- forge trace <mission_id>: 查看任务追踪链
```

## 步骤15: 行业Profile填充

```
完整填充4个行业Profile：

每个Profile需要：
1. profile.yaml: 行业DNA（术语/原则/SOP触发/模型偏好/KPI）
2. squads.yaml: 小队编制
3. agents/*.yaml: 每个Agent的完整配置
   - soul_core: 严格≤50字
   - soul_interface: ~100字
   - soul_full: 详细的角色定义（200-500字）
   - capabilities, llm, memory, squad, blackboard
4. workflows/*.yaml: 工作流模板（串行/并行/条件分支）
5. heartbeats.yaml: 定时任务配置
6. guardrails_override.yaml: 行业特殊安全规则
7. knowledge/: 放置行业知识文档（至少一个示例文档）
```

## 步骤16: 集成与部署

```
创建 forge.py 完整CLI命令集：
- forge init --profile <name>: 初始化
- forge chat / forge chat --agent <id> / forge chat --squad <id>
- forge mission "<text>" [--agent/--squad/--agents]
- forge agents list / forge squads list
- forge config show
- forge stats [--today/--week/--agent]
- forge trace <mission_id>
- forge memory show --agent <id> / forge memory clear --agent <id>
- forge knowledge add/list/clear
- forge heartbeat list/run
- forge profile switch/merge
- forge doctor: 健康检查
- forge reload: 热加载配置
- forge serve: 启动所有服务（Gateway + API + Heartbeat）

创建 Dockerfile + docker-compose.yml:
- 单容器部署
- 挂载 data/ 目录
- 环境变量注入

创建 install.sh:
- 检查Python版本
- pip install
- 创建data/目录
- 复制.env.example → .env
- 提示用户配置API Key

创建 README.md:
- 项目介绍
- 快速开始
- 配置说明
- CLI命令参考
- 行业Profile说明
- API文档

集成测试 tests/test_integration.py:
- Solo任务端到端
- Squad协作端到端
- Heartbeat定时任务
- 故障切换
- Token精算节省验证
```

---

# 七、关键开发约束

1. **所有IO操作必须是async的** — 使用 asyncio, aiosqlite, httpx(async)
2. **Token消耗必须追踪** — 每次LLM调用都要记录，任何地方都不能遗漏
3. **配置驱动** — 不要硬编码任何行业/角色/流程相关的内容，全部从YAML加载
4. **错误处理** — 所有外部调用（LLM, MCP, 飞书API）必须有 try/except + 重试/降级
5. **日志规范** — 使用 Python logging，关键操作都要记录
6. **模块解耦** — 模块间通过数据模型(models.py)通信，不直接导入内部实现
7. **内存友好** — Agent Runtime 按需创建用完释放，不要全部常驻

---

*本文档是 AgentForge V3 的完整开发规格，Claude Code 应严格按此执行。*
