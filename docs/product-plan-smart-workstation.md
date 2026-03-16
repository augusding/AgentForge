# AgentForge V7 产品方案：智能工位平台

> 版本：1.1 | 日期：2026-03-11
> 定位：行业AI工作流解决方案 —— 从"多Agent协作平台"转型为"智能工位平台"

---

## 一、产品定义

### 1.1 一句话描述

**AgentForge 智能工位 = 每个员工登录后，看到为其岗位量身配置的AI工作台。**

不模仿人（数字分身），而是服务人（智能工位）。

### 1.2 核心价值主张

| 对象 | 价值 |
|---|---|
| 员工 | 登录即可用的AI助手 + 一键触发的标准流程 + 个人数据看板 |
| 管理者 | 全团队效率数据可视化 + 流程标准化保障 + 合规审批自动化 |
| 企业 | 人效提升可量化 + 行业Know-How数字化沉淀 + 新人快速上手 |

### 1.3 核心设计原则

```
1. 流程驱动，AI辅助 —— 确定性工作流做决策，AI在节点中做执行
2. 岗位即工位 —— 按岗位配置权限、工具、流程、知识
3. 开箱即用 —— 行业模板预置，企业选择后即可使用
4. 可量化 —— 所有操作可追踪，人效提升可衡量
```

---

## 二、产品架构

### 2.1 整体架构

```
┌─────────────────────────────────────────────────────────────────┐
│                        智能工位前端                               │
│  ┌─────────┐  ┌──────────┐  ┌──────────┐  ┌─────────────────┐ │
│  │ 工位首页 │  │ AI 对话   │  │ 流程中心  │  │ 管理后台        │ │
│  │(Workstation)│ │(Chat)    │  │(Workflow) │  │(Admin)          │ │
│  └─────────┘  └──────────┘  └──────────┘  └─────────────────┘ │
└────────────────────────┬────────────────────────────────────────┘
                         │ REST + WebSocket
┌────────────────────────┴────────────────────────────────────────┐
│                        后端服务层                                │
│  ┌─────────┐  ┌──────────┐  ┌──────────┐  ┌─────────────────┐ │
│  │ 工位引擎 │  │ 流程引擎  │  │ AI引擎    │  │ 权限引擎        │ │
│  │Workstation│ │DAG Engine │  │LLM Client │  │RBAC + Guardrails│ │
│  │ Engine   │  │          │  │           │  │                 │ │
│  └─────────┘  └──────────┘  └──────────┘  └─────────────────┘ │
│  ┌─────────┐  ┌──────────┐  ┌──────────┐  ┌─────────────────┐ │
│  │ 工具系统 │  │ 知识库    │  │ 记忆系统  │  │ 调度器          │ │
│  │Tools+MCP │  │RAG       │  │Memory    │  │Scheduler        │ │
│  └─────────┘  └──────────┘  └──────────┘  └─────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
                         │
┌────────────────────────┴────────────────────────────────────────┐
│                     配置与数据层                                  │
│  ┌──────────────┐  ┌──────────────┐  ┌────────────────────────┐│
│  │ 行业模板      │  │ 岗位定义      │  │ SQLite/PostgreSQL     ││
│  │profiles/     │  │positions/    │  │memories.db + traces.db ││
│  └──────────────┘  └──────────────┘  └────────────────────────┘│
└─────────────────────────────────────────────────────────────────┘
```

### 2.2 核心概念模型

```
行业 (Industry)
  └─ 岗位模板 (Position Template)
       ├─ AI 助手配置 (system prompt + personality)
       ├─ 工具集 (该岗位可用的工具)
       ├─ 快捷流程 (该岗位常用的工作流)
       ├─ 数据看板 (该岗位关注的指标)
       └─ 知识库范围 (该岗位可访问的知识)

企业 (Organization)
  └─ 员工 (User)
       ├─ 所属岗位 → 继承岗位模板
       ├─ 个人偏好 (常用流程排序、AI对话历史)
       └─ 权限范围 (数据权限、操作权限)
```

### 2.3 与当前架构的映射关系

| 当前概念 | 新概念 | 变化 |
|---|---|---|
| Agent (CEO/HR/分析师) | Position (运营岗/客服岗/主管岗) | 从"AI角色"变为"人的岗位" |
| Agent YAML (soul/rules/identity) | Position YAML (tools/workflows/dashboard/prompt) | 去掉灵魂/人格，聚焦岗位能力 |
| Squad | Department | 术语变化 |
| Planner (LLM自主规划) | Workflow Engine (确定性流程) | 去掉LLM规划，只用DAG |
| Router (智能路由) | 用户手动选择 或 岗位默认流程 | 去掉不确定性 |
| Blackboard (Agent间通信) | 流程变量传递 (DAG节点间) | 结构化数据代替自然语言 |
| Chat (跟某个Agent对话) | Chat (跟我的AI助手对话) | 每个用户只有一个AI助手 |

---

## 三、岗位模板设计（以手机厂商商业产品部为例）

### 3.1 商业产品部岗位矩阵

| 部门 | 岗位 | 核心流程 | 核心工具 | 关注指标 |
|---|---|---|---|---|
| **产品部** | 项目经理 | 需求评审、发版检查、风险评估 | data_analysis, excel, email | 按期交付率、阻塞事项 |
| | 平台产品经理 | PRD撰写、竞品分析、数据需求 | text_processor, web_search | 平台DAU、自助投放率 |
| | 流量产品经理 | 广告位分析、频控评估、Waterfall优化 | data_analysis, calculator | eCPM、填充率、ARPU |
| | 策略产品经理 | 策略设计、A/B实验、反作弊 | data_analysis, code_executor | CTR预估AUC、无效流量率 |
| **研发部** | 算法工程师 | 模型实验、特征分析、效果复盘 | code_executor, data_analysis | CTR AUC、推理延迟P99 |
| | 服务器开发 | Code Review、API设计、性能分析 | code_executor, http_request | QPS、P99延迟、可用率 |
| | 前端开发 | 组件设计、图表配置、表单Schema | code_executor, text_processor | 首屏加载、测试覆盖率 |
| | 大数据开发 | SQL优化、数据模型、质量检查 | code_executor, data_analysis | 任务成功率、数据延迟 |
| | 移动端开发 | SDK设计、性能Profile、Crash分析 | code_executor, data_analysis | SDK崩溃率、加载耗时 |
| **质量运维** | 测试工程师 | 用例设计、Bug分析、发版报告 | code_executor, http_request | 自动化覆盖率、逃逸率 |
| | 运维工程师 | 故障应急、容量评估、发布审查 | code_executor, http_request | 可用率、MTTR |
| **运营部** | 产品运营 | 活动策划、广告主分析、内容创作 | text_processor, data_analysis | 新增广告主、首充率 |
| | 流量运营 | 每日收入检查、Waterfall调优、填充诊断 | data_analysis, excel | 日收入、eCPM、填充率 |
| | 客户运营 | 工单回复、投放诊断、KA回顾 | text_processor, email_sender | 响应时长、NPS |

### 3.2 岗位模板 YAML 结构

```yaml
# profiles/ad-monetization/positions/traffic-ops.yaml
position_id: "traffic-ops"
display_name: "流量运营"
icon: "radio-tower"
color: "#0D9488"
department: "运营部"
description: "负责广告流量的日常运营管理"

# AI 助手配置（取代 soul + rules）
assistant:
  system_prompt: |
    你是一位广告流量运营的AI助手。
    你帮助运营人员管理广告流量、优化变现效率、监控收入指标。
  personality: "数据敏感、执行力强、善于发现问题"
  default_model: "sonnet"

# 该岗位可用的工具
tools:
  - data_analysis
  - excel_processor
  - calculator
  - text_processor

# 该岗位的快捷流程
quick_workflows:
  - id: daily-revenue-check
    name: "每日收入检查"
    description: "检查各广告位、广告源的收入和eCPM数据"
    trigger: "scheduled"
    schedule: "0 9 * * *"
  - id: waterfall-tuning
    name: "Waterfall调优"
    description: "分析广告源表现，调整优先级和底价"
    trigger: "manual"
  - id: fill-rate-diagnosis
    name: "填充率诊断"
    description: "分析低填充率的原因和改善方案"
    trigger: "manual"

# 该岗位关注的数据看板
dashboard:
  metrics:
    - key: "daily_revenue"
      name: "日收入"
      unit: "万元"
      direction: "higher_is_better"
    - key: "overall_ecpm"
      name: "整体eCPM"
      unit: "元"
      direction: "higher_is_better"
    - key: "fill_rate"
      name: "填充率"
      unit: "%"
      target: ">85"
      direction: "higher_is_better"

# 知识库范围
knowledge_scope:
  - "广告源对接文档"
  - "Waterfall配置手册"
  - "eCPM基准数据"

# 权限
permissions:
  can_execute:
    - "daily-revenue-check"
    - "waterfall-tuning"
    - "fill-rate-diagnosis"
  can_view_data:
    - "revenue_data"
    - "traffic_data"
    - "ad_network_data"
```

---

## 四、前端改造方案

### 4.1 新增 Workstation 页面（核心）

登录后的默认首页，替代当前的 `/chat`。

```
┌─────────────────────────────────────────────────────────────────┐
│  TopBar: [Logo] AgentForge    搜索...    [通知] [头像:张三-广告运营] │
├──────┬──────────────────────────────────────────────────────────┤
│      │                                                          │
│ 侧栏 │  欢迎回来，张三                          2026-03-10 周二  │
│      │                                                          │
│ 工位 │  ┌────────────┐ ┌────────────┐ ┌────────────┐          │
│ 对话 │  │ ACOS 23.5% │ │ ROAS 4.2x  │ │ 日消耗 $850│          │
│ 流程 │  │   ↓ 2.1%   │ │   ↑ 0.3x   │ │   ↑ $120   │          │
│ 知识 │  └────────────┘ └────────────┘ └────────────┘          │
│ 审批 │                                                          │
│ 设置 │  快捷流程                                                │
│      │  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐   │
│      │  │ ▶ 每日广告报告│ │ ▶ 广告优化    │ │ ▶ 关键词拓展  │   │
│      │  │   每日9:00自动│ │   手动触发    │ │   手动触发    │   │
│      │  └──────────────┘ └──────────────┘ └──────────────┘   │
│      │                                                          │
│      │  最近对话                                                │
│      │  ┌─────────────────────────────────────────────┐       │
│      │  │ 💬 "帮我分析昨天的广告数据"     3小时前       │       │
│      │  │ 💬 "把ACOS>40%的campaign暂停"  昨天          │       │
│      │  └─────────────────────────────────────────────┘       │
│      │                                                          │
│      │  待处理                                                  │
│      │  ┌─────────────────────────────────────────────┐       │
│      │  │ ⏳ 预算调整审批 - 等待主管审批                │       │
│      │  │ ⏳ 新Campaign上线确认                        │       │
│      │  └─────────────────────────────────────────────┘       │
│      │                                                          │
└──────┴──────────────────────────────────────────────────────────┘
```

### 4.2 路由调整

```typescript
// 新路由结构
/                     → Landing (未登录) / Workstation (已登录)
/workstation          → 智能工位首页（核心新页面）
/chat                 → AI对话（保留，简化）
/workflows            → 流程中心（保留）
/workflows/run/:id    → 运行中的流程详情
/knowledge            → 知识库（保留）
/approvals            → 审批中心（保留）
/dashboard            → 数据看板（按岗位展示不同指标）
/settings             → 设置（保留）
/admin/*              → 管理后台（保留）
/builder              → 工位配置向导（重新定位）

// 简化掉的路由
/team                 → 移除（不再有"Agent团队"概念）
/learning             → 移除（灵魂进化移除）
/skills               → 合并到设置
/marketplace          → 合并到设置
```

### 4.3 侧栏导航调整

```typescript
// 新导航结构
const navItems = [
  { path: '/workstation', label: '工位',     icon: <LayoutDashboard /> },
  { path: '/chat',        label: '对话',     icon: <MessageSquare /> },
  { path: '/workflows',   label: '流程',     icon: <Zap /> },
  { path: '/knowledge',   label: '知识库',   icon: <BookOpen /> },
  { path: '/approvals',   label: '审批',     icon: <CheckCircle2 />, badge },
  { path: '/dashboard',   label: '数据',     icon: <BarChart3 /> },
  { path: '/settings',    label: '设置',     icon: <Settings /> },
]
```

---

## 五、后端改造方案

### 5.1 引擎简化

```python
# 当前流程（V6）:
# Message → Router(选Agent) → _is_chat? → chat:AgentRuntime / task:Planner(LLM规划)

# 新流程（V7）:
# Message → 用户岗位上下文 → 直接AI对话（单LLM调用 + 工具）
# 或
# 用户点击流程 → DAG Engine 确定性执行 → AI节点调用LLM

# 去掉：Router, Planner的LLM自主规划, Blackboard, Squad协作
# 保留：DAG Engine, ToolProvider, Memory, RAG, Guardrails
```

### 5.2 新增 API

```
POST   /api/v1/workstation/home          → 获取当前用户的工位首页数据
GET    /api/v1/workstation/metrics        → 获取岗位指标数据
GET    /api/v1/workstation/quick-workflows → 获取岗位快捷流程
POST   /api/v1/workstation/run-workflow   → 手动触发一个流程
GET    /api/v1/positions                  → 获取所有岗位模板
POST   /api/v1/positions/assign           → 给用户分配岗位
```

### 5.3 Chat 简化

```python
# 当前：选择Agent → Agent有不同的soul/personality → 多Agent可能协作
# 新：每个用户有且只有一个AI助手 → system prompt来自岗位模板 → 工具来自岗位配置

# chat处理流程：
async def handle_chat(user, message):
    position = get_user_position(user)         # 用户的岗位
    system_prompt = position.assistant.prompt   # 岗位的AI助手prompt
    tools = position.tools                      # 岗位可用工具
    knowledge = position.knowledge_scope        # 岗位知识范围

    # 单次LLM调用 + 工具
    response = await llm.chat(
        system=system_prompt,
        messages=history + [message],
        tools=tools,
        knowledge_context=rag.search(message, scope=knowledge)
    )
    return response
```

---

## 六、实施路线图

### Phase 1：岗位模板体系（Week 1）

- [ ] 设计 Position YAML 格式
- [ ] 将现有 agent YAML 转换为 position YAML
- [ ] 后端加载 position 配置
- [ ] 用户-岗位关联（DB schema）

### Phase 2：工位首页（Week 2）

- [ ] 前端 Workstation 页面
- [ ] 岗位指标看板组件
- [ ] 快捷流程卡片
- [ ] 最近对话列表
- [ ] 待处理事项列表

### Phase 3：Chat 简化（Week 2-3）

- [ ] Chat 改为单AI助手模式
- [ ] 去掉 Agent 选择器
- [ ] system prompt 从岗位模板加载
- [ ] 工具集从岗位配置加载

### Phase 4：流程驱动执行（Week 3-4）

- [ ] 快捷流程一键触发
- [ ] DAG 流程执行页面优化
- [ ] 流程结果展示优化
- [ ] 审批节点体验优化

### Phase 5：后端引擎简化（Week 4-5）

- [ ] 去掉 Planner 的 LLM 自主规划
- [ ] 去掉 Router 的智能路由
- [ ] 简化 Engine 为 WorkstationEngine
- [ ] 清理冗余代码

### Phase 6：行业深耕 - 商业化广告（Week 5-8）

- [ ] 4个核心流程跑通（需求评审、发版检查、故障应急、A/B实验）
- [ ] 真实数据源对接（广告引擎API、BI报表数据）
- [ ] 运营指标看板真实数据（eCPM、填充率、收入）
- [ ] 客户demo验证（以流量运营和策略PM工位为切入点）

---

## 七、数据库变更

### 7.1 新增表

```sql
-- 岗位定义表
CREATE TABLE positions (
    id TEXT PRIMARY KEY,
    industry TEXT NOT NULL,
    position_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    config_json TEXT NOT NULL,    -- 完整的position YAML转JSON
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(industry, position_id)
);

-- 用户-岗位关联表
CREATE TABLE user_positions (
    user_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    custom_preferences TEXT,     -- JSON: 个人偏好（常用流程排序等）
    assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, org_id)
);

-- 工位指标数据表
CREATE TABLE workstation_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    metric_key TEXT NOT NULL,
    metric_value REAL,
    recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

### 7.2 保留的表

- `memories` — 继续用于对话记忆
- `operation_logs` — 继续用于操作审计
- `playbook` — 继续用于经验沉淀（可选）

### 7.3 可移除的表

- `soul_suggestions` — 灵魂进化移除
- `skill_suggestions` — 技能发现移除
- `skill_records` — 技能追踪简化
- `agent_tool_affinity` — 不再需要（工具由岗位配置确定）

---

## 八、MVP 验证标准

### 商业化广告工位 MVP 需要跑通的用户故事

1. **小王（流量运营）登录** → 看到工位首页，显示日收入/eCPM/填充率等指标
2. **点击"每日收入检查"** → 系统自动执行工作流，生成收入波动分析报告
3. **在AI对话中说"分析昨天开屏广告位eCPM下降原因"** → AI基于数据给出分析
4. **点击"Waterfall调优"** → 工作流执行，输出广告源优先级调整建议
5. **策略PM点击"A/B实验设计"** → 工作流引导完成实验方案设计
6. **项目经理发起"需求评审"** → 多岗位协作的DAG工作流自动执行，生成评审结论

### 验证指标

- 4个核心流程（需求评审/发版检查/故障应急/A/B实验）的执行成功率 > 90%
- 单次流程执行时间 < 60秒
- 用户从登录到完成第一个操作 < 30秒
- 生成内容的可用性（可直接使用无需大幅修改）> 70%

---

## 九、风险与规避

| 风险 | 规避策略 |
|---|---|
| 岗位模板不够通用，每个企业都要深度定制 | 模板分层：行业通用层 + 企业自定义层 |
| 确定性流程太死板，用户觉得不智能 | AI对话作为补充，流程外的事通过对话解决 |
| 数据源对接成本高（每个企业API不同） | 先用模拟数据跑通流程，再逐步对接真实API |
| 从多Agent概念转型，前端改动量大 | 渐进式：先加Workstation页面，再逐步移除旧页面 |

---

## 十、文件变更清单

### 新增文件

```
frontend/src/pages/Workstation/
  ├── index.tsx              # 工位首页
  ├── MetricsPanel.tsx       # 指标看板
  ├── QuickWorkflows.tsx     # 快捷流程
  ├── RecentChats.tsx        # 最近对话
  └── PendingItems.tsx       # 待处理事项

profiles/ad-monetization/
  ├── profile.yaml                     # 行业配置（术语表、原则、KPI）
  ├── positions/
  │   ├── project-manager.yaml         # 项目经理
  │   ├── platform-pm.yaml             # 平台产品经理
  │   ├── traffic-pm.yaml              # 流量产品经理
  │   ├── strategy-pm.yaml             # 策略产品经理
  │   ├── algorithm-engineer.yaml      # 算法工程师
  │   ├── backend-engineer.yaml        # 服务器开发工程师
  │   ├── frontend-engineer.yaml       # 前端开发工程师
  │   ├── bigdata-engineer.yaml        # 大数据开发工程师
  │   ├── mobile-engineer.yaml         # 移动端开发工程师
  │   ├── qa-engineer.yaml             # 测试工程师
  │   ├── devops-engineer.yaml         # 运维工程师
  │   ├── product-ops.yaml             # 产品运营
  │   ├── traffic-ops.yaml             # 流量运营
  │   └── customer-ops.yaml            # 客户运营
  └── workflows/
      ├── requirement-review.yaml      # 需求评审流程
      ├── release-checklist.yaml       # 发版检查流程
      ├── incident-response.yaml       # 故障应急流程
      └── ab-experiment.yaml           # A/B实验流程

core/workstation.py          # 工位引擎
```

### 修改文件

```
frontend/src/App.tsx                    # 新增路由
frontend/src/layouts/Sidebar.tsx        # 简化导航
frontend/src/pages/Chat/ChatMain.tsx    # 简化为单AI助手
frontend/src/stores/useChatStore.ts     # 去掉Agent选择逻辑

channels/api.py                         # 新增工位API
core/engine.py                          # 简化引擎
memory/store.py                         # 新增表
```

### 可废弃文件（Phase 5 清理）

```
core/planner.py              # LLM自主规划 → 用DAG替代
core/router.py               # 智能路由 → 用户手动选择
core/blackboard.py           # Agent间通信 → 流程变量
core/soul_evolution.py       # 灵魂进化 → 移除
core/skill_discovery.py      # 技能发现 → 移除
core/skill_tracker.py        # 技能追踪 → 简化
```

---

*本方案基于团队战略反思讨论制定，采用渐进式改造策略，优先保证现有功能不受影响。*
