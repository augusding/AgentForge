# AgentForge V4.0 开发任务清单

> 涵盖话题：Agent 能力化、Soul 重构、Skill 体系、工作流 DAG 化、混合编排、自我学习与进化、客户交付 UX
> 整理日期：2026-03-01
> 状态：待确认

---

## 总览

| 阶段 | 主题 | 任务数 | 优先级 | 依赖 |
|------|------|--------|--------|------|
| Phase 1 | Agent 能力化 + Soul 重构 | 7 | P0 | 无 |
| Phase 2 | 工作流 DAG 引擎 + 混合编排 | 6 | P1 | Phase 1 |
| Phase 3 | 客户交付 UX | 6 | P1 | Phase 1 |
| Phase 4 | 自我学习与进化 | 5 | P2 | Phase 1 |
| Phase 5 | 高级特性 | 3 | P3 | Phase 2 + 3 |
| **合计** | | **27** | | |

---

## Phase 1：Agent 能力化 + Soul 重构（P0 基础层）

> 所有后续功能的地基。改变 Agent 的定义方式和匹配逻辑。

### 任务 1.1：Skill 定义规范与注册表

**目标**：建立全局技能目录，定义 Skill 的标准结构

**交付物**：
- `skills/` 目录及 YAML Schema 规范
- `skills/_registry.yaml` 全局技能注册表
- 电商行业预置技能 8-10 个（market_research, content_writing, seo_optimization, ad_optimization, data_analysis, customer_service, logistics_management, strategic_decision 等）

**每个 Skill 文件包含**：
- skill_id / name / description
- required_tools / optional_tools（关联工具）
- knowledge.methodology（方法论）
- knowledge.output_template（交付模板）
- knowledge.domain_hints（按行业的特定知识）
- quality_criteria.must_have / nice_to_have（验收标准）
- complexity_levels（basic / intermediate / advanced）

**新增文件**：
- `D:\AgentForge\profiles\ecommerce\skills\*.yaml`（每个技能一个文件）
- `D:\AgentForge\profiles\ecommerce\skills\_registry.yaml`
- `D:\AgentForge\core\skill_loader.py`（加载和解析 Skill YAML）

**修改文件**：
- `core/models.py` — 新增 SkillDefinition 数据模型

---

### 任务 1.2：Agent YAML 四层重构

**目标**：将现有 Agent 定义从 soul_core/soul_interface/soul_full 重构为 Soul/Rules/Identity/Config 四层

**新结构**：
```yaml
agent_id: "ceo"
name: "老板"

soul:
  essence: "..."          # ← 原 soul_core
  beliefs: [...]          # ← 从 soul_full 拆出
  vibe: "..."             # ← 新增：气质风格
  boundaries: [...]       # ← 从 soul_full 拆出

rules:
  authority: [...]        # ← 从 soul_full 拆出（审批规则等）
  methodology: "..."      # ← 从 soul_full 拆出（工作方法）
  collaboration: "..."    # ← 原 soul_interface

identity:
  display_name: "老板"
  avatar_emoji: "👔"
  color: "#1a56db"

skills:                   # ← 新增：声明式技能列表
  - skill: "strategic_decision"
    level: 5
  - skill: "team_management"
    level: 4

config:
  llm: { default: "sonnet", complex: "opus", temperature: 0.6 }
  memory: { max_short_term: 30, retrieval_top_k: 5 }
  delegation: { enabled: true, can_access: ["*"] }
```

**交付物**：
- 8 个现有 Agent YAML 迁移为新格式
- 兼容层：支持读取旧格式 Agent YAML（向后兼容）

**修改文件**：
- `profiles/ecommerce/agents/*.yaml`（全部 8 个）
- `core/models.py` — AgentConfig 模型重构
- `core/config_loader.py` — 新旧格式兼容解析

---

### 任务 1.3：Context Builder 适配四层 Soul

**目标**：三级上下文加载逻辑适配新的四层结构

**映射关系**：
- Level 0（简单）→ `soul.essence`
- Level 1（中等）→ `soul.essence` + `rules.collaboration` + Skill.knowledge.methodology
- Level 2（复杂）→ 完整 `soul` + 完整 `rules` + Skill.knowledge 全量 + playbook

**修改文件**：
- `core/context.py` — 三级 context builder 适配新字段名
- `core/agent.py` — `_get_agent_interfaces()` 改读 `rules.collaboration`

---

### 任务 1.4：Skill-based Agent Resolver

**目标**：工作流步骤声明所需技能，系统自动匹配最优 Agent

**核心逻辑**：
1. 从 step 获取 required_skill + complexity
2. 过滤具备该 skill 且 level 达标的 Agent
3. 按 skill_level 降序 → active_tasks 升序 排序
4. 返回最优 Agent

**向后兼容**：如果步骤仍然写了 `agent: "ceo"`（旧格式），直接使用指定 Agent

**新增文件**：
- `core/skill_resolver.py`（~150 行）

**修改文件**：
- `core/planner.py` — `_workflow_to_plan()` 和 LLM planning 中集成 skill resolver
- `core/router.py` — SOP 匹配路由时考虑 skill 可用性

---

### 任务 1.5：Skill Knowledge 注入执行上下文

**目标**：Agent 执行某 Skill 关联任务时，自动注入该 Skill 的 knowledge 到 system prompt

**逻辑**：
- 从 PlanStep 获取 skill_id → 加载 Skill YAML
- 将 methodology + output_template + domain_hints[当前行业] 注入上下文
- 如果 Skill 有 learned_patterns（后续 Phase 4 产生），一并注入

**修改文件**：
- `core/context.py` — Level 1/2 context 增加 Skill knowledge 注入段

---

### 任务 1.6：Skill 驱动的 QualityGate

**目标**：质量检查从通用 LLM 打分升级为 Skill-specific 验收

**逻辑**：
- 如果当前步骤关联了 Skill，使用 `skill.quality_criteria.must_have` 作为检查项
- 逐条让 LLM 判断（"输出中是否包含至少3个竞品对比数据？是/否"）
- must_have 全通过 → pass；有未通过 → retry 并附上未通过的条目
- 无关联 Skill 时，回退到现有通用评分逻辑

**修改文件**：
- `core/quality.py` — evaluate() 增加 skill-aware 分支

---

### 任务 1.7：Builder 适配新 Agent 格式

**目标**：Profile Builder 生成新格式的 Agent YAML

**修改文件**：
- `builder/templates/agent_generation.yaml` — prompt 模板适配四层结构
- `builder/templates/soul_examples.yaml` — 示例适配新格式
- `builder/generator.py` — 生成逻辑适配
- `builder/validator.py` — 校验规则适配新字段名

---

## Phase 2：工作流 DAG 引擎 + 混合编排（P1）

> 依赖 Phase 1 的 Skill 体系。将线性工作流升级为任务图。

### 任务 2.1：新工作流 YAML Schema

**目标**：设计并实现支持条件分支、循环、子流程、参数化的工作流定义格式

**新格式核心特性**：
- `parameters:` — 参数化模板（`{{product_name}}`）
- `nodes:` 替代 `steps:` — 明确 DAG 语义
- `skill:` 替代 `agent:` — 技能驱动（保留 agent 作为向后兼容）
- `type: "condition"` — 条件分支节点（expression / on_true / on_false）
- `type: "sub_workflow"` — 子流程引用节点
- `max_iterations:` — 循环保护
- `depends_on:` — 显式依赖（系统自动推断并行）
- `version:` — 工作流版本号
- `trigger.semantic:` — 语义匹配触发（补充关键词触发）

**交付物**：
- WorkflowV2 数据模型（兼容读取 V1 格式）
- 4 个现有电商工作流迁移为新格式
- Schema 文档

**新增文件**：
- `core/workflow_schema.py`（V2 schema 定义 + V1 兼容解析）

**修改文件**：
- `core/models.py` — WorkflowV2, WorkflowNode, ConditionNode, SubWorkflowNode 等模型
- `profiles/ecommerce/workflows/*.yaml` — 迁移为新格式

---

### 任务 2.2：DAG 执行引擎

**目标**：实现基于 DAG 拓扑的工作流执行器，替代现有线性步骤执行

**核心能力**：
- DAG 拓扑排序 + 自动并行检测（无依赖关系的节点并行执行）
- 条件分支执行（evaluate expression → 选择分支）
- 循环执行（条件节点指向前序节点 + max_iterations 保护）
- 子流程调用（加载并执行另一个 workflow）
- 参数化模板渲染（`{{var}}` → 实际值）
- Blackboard 数据传递（保持现有 deliverables 机制）

**新增文件**：
- `core/dag_engine.py`（~500 行，DAG 解析 + 调度 + 执行）
- `core/expression_eval.py`（~100 行，安全的条件表达式求值）

**修改文件**：
- `core/planner.py` — `_workflow_to_plan()` 适配 DAG 结构
- `core/engine.py` — squad/custom 模式集成 DAG 引擎

---

### 任务 2.3：SOP 柔性匹配

**目标**：SOP 匹配从二元关键词匹配升级为语义评分匹配

**逻辑**：
- 语义相似度（embedding 向量匹配）× 0.7 + 关键词重叠 × 0.3
- 返回 top-3 匹配结果及分数，而非第一个命中
- 阈值 > 0.6 → 高置信匹配（直接用）
- 阈值 0.4-0.6 → 中置信（SOP 作为参考，LLM 可调整）
- 阈值 < 0.4 → 不匹配（LLM 从零规划）

**修改文件**：
- `core/router.py` — match_sop_workflow 升级为语义评分
- `core/config_loader.py` — ProfileBundle 增加 workflow embedding 缓存

---

### 任务 2.4：混合编排 Planner

**目标**：Planner 能在 SOP 基础上动态增删步骤

**核心能力**：
- **跳过步骤**：用户已提供某步骤输出时（检测 input 中是否包含对应交付物）
- **插入步骤**：LLM 判断需要额外步骤时（如"数据异常需要先清洗"）
- **替换执行者**：指定技能的 Agent 不可用时，降级到次优

**修改文件**：
- `core/planner.py` — plan 阶段增加 SOP 柔性调整逻辑（新增 `_adapt_sop_plan()` 方法）

---

### 任务 2.5：工作流参数化执行

**目标**：支持工作流在调用时传入参数，模板变量自动渲染

**逻辑**：
- 用户输入 → Router 提取参数（LLM 从自然语言中提取 workflow.parameters 定义的变量）
- `{{product_name}}` 等模板变量在执行前渲染为实际值
- 参数写入 Blackboard 供所有步骤读取

**修改文件**：
- `core/planner.py` — 增加参数提取和模板渲染
- `core/router.py` — 路由时提取参数

---

### 任务 2.6：工作流版本管理

**目标**：支持工作流多版本共存、灰度切换、回滚

**逻辑**：
- 每个 workflow YAML 带 `version` 字段
- `workflow_versions/` 目录存储历史版本
- 支持指定版本执行（默认最新）
- 变更记录（changelog）

**新增文件**：
- `core/workflow_version.py`（~200 行）

---

## Phase 3：客户交付 UX（P1）

> 与 Phase 2 可并行开发。让客户能低成本使用和维护系统。

### 任务 3.1：Agent 卡片化审核组件

**目标**：Builder 生成的 Agent 以可视化卡片（而非 YAML）呈现给客户审核

**卡片内容**：
- 角色名 + 头像 emoji + 性格标签
- 技能列表（星级展示）
- 核心信念（bullet points）
- 工作红线
- 权限范围
- 操作按钮：通过 / 修改（对话式）/ 重新生成

**新增文件**：
- `frontend/src/pages/Builder/AgentReviewCard.tsx`
- `frontend/src/pages/Builder/AgentReviewPanel.tsx`

**修改文件**：
- `frontend/src/pages/Builder/ProfilePreview.tsx` — 集成卡片审核

---

### 任务 3.2：自然语言配置变更代理

**目标**：客户通过自然语言修改系统配置，无需编辑 YAML

**支持的操作**：
- 修改规则（"退款审批额度改成100"）
- 修改 Agent 属性（"把客服的性格改温和一点"）
- 修改工作流（"在SEO检查后面加一个法务审核步骤"）
- 修改权限（"分析师也可以委派任务给文案"）

**核心流程**：
1. 用户自然语言输入
2. LLM 解析意图 → 定位目标文件和字段
3. 生成变更预览（人话展示差异）
4. 用户确认
5. 系统写入 YAML + 热加载

**新增文件**：
- `core/config_agent.py`（~300 行，自然语言→配置变更的解析和执行）
- `frontend/src/pages/Settings/ConfigChat.tsx`（配置对话界面）

**修改文件**：
- `api/` — 新增配置变更 API 端点

---

### 任务 3.3：人类审批节点

**目标**：工作流 Gate 节点支持真人审批（而非 Agent 模拟审批）

**核心流程**：
1. 工作流执行到 `type: "approval"` 节点
2. 暂停执行，生成审批卡片推送到前端
3. 卡片展示：前序步骤的交付物摘要 + 批准/驳回/加批注
4. 用户操作后，恢复工作流执行
5. 驳回时附带批注反馈到前序步骤重做

**新增文件**：
- `core/approval.py`（~200 行，审批状态管理）
- `frontend/src/pages/Chat/ApprovalCard.tsx` — 已有文件，需重构为真人审批
- `frontend/src/pages/Approvals/` — 审批列表页面

**修改文件**：
- `core/planner.py` — Act 阶段遇到 approval 节点时暂停
- `core/dag_engine.py` — DAG 执行中的暂停/恢复机制
- `core/models.py` — ApprovalRequest / ApprovalResponse 模型

---

### 任务 3.4：行业模板库

**目标**：预置多个行业的角色/流程/技能模板，客户选择后在此基础上修改

**首批模板**：
- 跨境电商（现有，迁移到新格式）
- 国内电商
- SaaS/软件服务
- 内容/新媒体

**每个模板包含**：
- 预定义角色 5-8 个
- 预定义工作流 3-5 个
- 预定义技能 8-12 个
- 行业术语表
- 预设测试用例 3-5 个

**新增文件**：
- `builder/templates/industries/` 目录，每个行业一个子目录
- 含 agents/、workflows/、skills/、glossary.yaml、test_cases.yaml

**修改文件**：
- `builder/intake.py` — 选择行业后加载模板，客户在模板基础上修改
- `builder/generator.py` — 模板加载 + 差异化生成

---

### 任务 3.5：Workflow 自然语言编辑

**目标**：客户通过自然语言描述工作流变更，系统翻译为 DAG 修改

**支持的操作**：
- "在 X 步骤后面加一个 Y 步骤"
- "把 A 步骤和 B 步骤改成并行"
- "删掉 C 步骤"
- "把 D 步骤的执行者从客服改成运营"

**核心流程**：
1. 加载当前工作流 DAG
2. LLM 解析修改意图
3. 生成修改后的流程预览（文字版 DAG 展示）
4. 用户确认后写入

**复用**：集成到任务 3.2 的 ConfigAgent 中，作为 workflow 类变更的处理分支

**修改文件**：
- `core/config_agent.py` — 增加 workflow 编辑能力

---

### 任务 3.6：Builder 选择式改版

**目标**：Builder 初始搭建从纯对话式改为"选择 + 补充"混合模式

**改进**：
- 第 1 轮：行业选择（选择题）→ 加载行业模板
- 第 2 轮：角色确认（模板角色列表，客户勾选/删除/新增）
- 第 3 轮：流程确认（模板工作流列表，客户勾选/删除/新增）
- 第 4 轮：知识和规则（保持对话式，但有预设选项引导）
- 第 5 轮：偏好确认

**修改文件**：
- `builder/intake.py` — 重构为模板驱动的收集流程
- `builder/templates/intake_questionnaire.yaml` — 适配新流程
- `frontend/src/pages/Builder/IntakeChat.tsx` — 支持选择题组件

---

## Phase 4：自我学习与进化（P2）

> 依赖 Phase 1 的 Skill 体系。让系统越用越好。

### 任务 4.1：Skill Tracker（技能熟练度追踪）

**目标**：追踪每个 Agent 在每个 Skill 上的执行表现，自动升降级

**核心逻辑**：
- 每次任务执行完毕，记录 (agent_id, skill_id, quality_score, duration, token_cost)
- 最近 10 次平均分 ≥ 8 且 level < 5 → 升级
- 最近 10 次平均分 < 4 且 level > 1 → 降级
- 升降级事件记录到 memory（category: "skill_milestone"）

**新增文件**：
- `core/skill_tracker.py`（~200 行）
- 数据库表：`skill_records`

**修改文件**：
- `core/planner.py` — Act 阶段完成后调用 SkillTracker.record_execution()
- `observability/stats.py` — 增加技能维度统计

---

### 任务 4.2：Skill Knowledge 蒸馏

**目标**：从 Agent 个体 Playbook 中提取可泛化的经验，沉淀到 Skill 的 learned_patterns

**核心流程**：
1. 定时任务：扫描高置信度 playbook 规则（confidence > 0.7, applied > 5）
2. LLM 评估泛化性（"这条经验只对该 Agent 有用，还是对所有使用该 Skill 的 Agent 有用？"）
3. 可泛化的规则写入 Skill YAML 的 `knowledge.learned_patterns`
4. 后续所有执行该 Skill 的 Agent 都会接收到这些经验

**修改文件**：
- `memory/distiller.py` — 增加 `distill_to_skill()` 方法
- `memory/playbook.py` — 增加按 skill_id 查询规则的方法

---

### 任务 4.3：Soul 演化建议系统

**目标**：基于长期执行数据，自动生成 Soul（信念/气质）调整建议，人类审批后生效

**建议来源**：
- 高置信度 playbook 规则中体现的价值观洞察 → 建议新增 belief
- 执行统计异常（如持续高 retry 率）→ 建议调整 vibe 或 methodology
- 协作模式变化（某些 Agent 搭配效果更好）→ 建议调整 collaboration

**频率**：每月运行一次

**审批方式**：推送建议卡片到前端，包含：
- 建议内容
- 数据依据（基于 N 次执行的统计）
- 置信度
- 采纳 / 修改后采纳 / 忽略

**新增文件**：
- `core/soul_evolution.py`（~300 行）
- `frontend/src/pages/Team/SoulSuggestionCard.tsx`

**修改文件**：
- Agent YAML — 增加 `soul_changelog` 追踪历史变更记录

---

### 任务 4.4：Skill 自动发现

**目标**：系统从执行数据中识别未定义的高频任务模式，建议创建新 Skill

**核心逻辑**：
- 分析最近 N 天的任务描述和 tool 调用组合
- 识别反复出现但未对应 Skill 的任务模式
- 生成 Skill 建议（包括 name, description, required_tools, 初始 methodology）
- 推送确认通知给客户

**新增文件**：
- `core/skill_discovery.py`（~250 行）

**修改文件**：
- `observability/stats.py` — 增加任务模式聚类分析

---

### 任务 4.5：学习数据看板

**目标**：前端展示 Agent 成长轨迹和学习成果

**看板内容**：
- 每个 Agent 的技能雷达图（level 变化趋势）
- Skill knowledge 沉淀数量和来源
- Playbook 规则置信度排行
- Soul 演化时间线
- 质量分趋势图

**新增文件**：
- `frontend/src/pages/Dashboard/LearningDashboard.tsx`
- `frontend/src/pages/Team/AgentGrowth.tsx`

---

## Phase 5：高级特性（P3）

> 依赖 Phase 2 + 3 完成。属于体验优化层。

### 任务 5.1：可视化工作流编辑器

**目标**：拖拽式 DAG 工作流编辑界面

**功能**：
- 画布上拖拽创建节点
- 连线表示依赖关系
- 节点类型选择（任务/条件/审批/子流程）
- 实时验证（检测环路、缺失依赖等）
- 保存时生成 YAML

**技术选型**：React Flow / XYFlow

**新增文件**：
- `frontend/src/pages/Workflows/WorkflowCanvas.tsx`
- `frontend/src/pages/Workflows/NodePalette.tsx`
- `frontend/src/pages/Workflows/NodeEditor.tsx`

---

### 任务 5.2：工作流执行可视化

**目标**：工作流执行时实时展示 DAG 进度

**功能**：
- DAG 图上实时高亮当前执行节点
- 已完成节点显示绿色 + 质量分
- 失败/重试节点显示红色/黄色
- 并行执行节点同时高亮
- 条件分支高亮选中的路径

**新增文件**：
- `frontend/src/pages/Chat/WorkflowProgress.tsx`（替代现有的 MissionProgress）

---

### 任务 5.3：跨 Agent 协作分析

**目标**：分析和优化 Agent 之间的协作效率

**功能**：
- Agent 协作频率热力图（谁和谁经常搭配）
- 协作质量分析（某些搭配的平均质量分更高）
- 瓶颈识别（哪个 Agent 经常是流程的最慢环节）
- 优化建议（如"分析师+文案搭配质量分比分析师+listing专家高20%"）

**新增文件**：
- `observability/collaboration.py`
- `frontend/src/pages/Dashboard/CollaborationMap.tsx`

---

## 实施建议

### 开发顺序

```
Week 1-2:  Phase 1（任务 1.1 ~ 1.7）— Agent/Skill 基础
Week 3-4:  Phase 2（任务 2.1 ~ 2.6）— DAG 引擎
           Phase 3（任务 3.1 ~ 3.3）— 可与 Phase 2 并行
Week 5-6:  Phase 3（任务 3.4 ~ 3.6）— Builder 改版
           Phase 4（任务 4.1 ~ 4.3）— 学习核心
Week 7-8:  Phase 4（任务 4.4 ~ 4.5）— 学习看板
           Phase 5（任务 5.1 ~ 5.3）— 高级特性
```

### 向后兼容策略

- Agent YAML：旧格式（soul_core/soul_interface/soul_full）兼容读取，自动映射到新结构
- Workflow YAML：V1 格式（steps + agent）兼容读取，自动映射到 V2（nodes + skill）
- API：现有 API 接口不变，新增功能通过新端点暴露
- 前端：新组件增量添加，不破坏现有页面

### 测试策略

- 每个 Phase 完成后运行现有电商 profile 的端到端测试
- 兼容层测试：旧格式 YAML 必须能正常加载和执行
- Builder 回归测试：重新生成电商 profile 并验证
