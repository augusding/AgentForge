# V7.2 设计文档：岗位定义重构 + 意图路由 + 冷启动引导

> 日期: 2026-03-12
> 状态: 设计完成，待实施
> 关联: V7 智能工位架构

---

## 一、问题背景

### 1.1 当前消息处理流程的缺陷

当前架构中，用户消息的处理完全依赖 LLM 自主判断：

```
用户消息 → ForgeEngine → AgentRuntime → LLM 自主决定调什么工具
```

`context.py` 中的 `[操作指南]` 告诉 LLM "根据用户需求自主判断"。
这导致了一个典型问题：

**案例**：用户（流量运营岗）发送 "跑一下今天的收入明细"

- **期望行为**：匹配到"每日收入检查"工作流 → 确认参数 → 执行
- **实际行为**：LLM 调用 `search_knowledge` → 返回一篇关于"收入明细"的科普文章

**根因**：没有预处理层来理解意图、匹配工作流。一切靠 LLM 的"直觉"。

### 1.2 岗位模板定义的困境

当前 `position.yaml` 试图用 `system_prompt` 写一本工作手册，存在三个问题：

1. **静态知识灌输**：模板作者不可能穷举所有场景
2. **重要信息未结构化**：工作流程、评估标准藏在自然语言中，系统无法利用
3. **没有成长性**：写完就是终态，用户使用习惯无法回流

---

## 二、岗位模板四层架构

### 设计原则

> 岗位模板不应该试图"定义完整"，而应该提供一个最小骨架，让系统在使用中自动长出血肉。

### 2.1 第一层：身份骨架（人工定义，极简）

只定义"这个岗位是什么"，不定义"怎么做"：

```yaml
position_id: "traffic-ops"
display_name: "流量运营"
department: "运营部"
domain: "广告变现"

# 一句话定义，不写工作手册
description: "管理广告流量，优化变现效率"

# 核心职责关键词（用于意图匹配，不是给 LLM 看的）
responsibilities:
  - keyword: "收入"
    scope: ["查看", "分析", "导出", "对比"]
  - keyword: "eCPM"
    scope: ["监控", "分析", "优化"]
  - keyword: "填充率"
    scope: ["诊断", "优化"]
  - keyword: "Waterfall"
    scope: ["调优", "配置", "测试"]
  - keyword: "广告源"
    scope: ["管理", "对接", "上下架"]
```

设计要点：
- **薄**：50行以内，不了解岗位的人10分钟能写完
- **结构化的是系统需要的**（关键词、权限），不是给 LLM 的散文
- **不写 system_prompt 工作手册**——领域知识应来自知识库

### 2.2 第二层：能力声明（人工定义 + 系统推导）

声明岗位"能用什么、能看什么"：

```yaml
capabilities:
  tools:
    - data_analysis
    - excel_processor

  data_access:
    - source: "revenue_api"
      operations: ["query", "export"]
    - source: "waterfall_config"
      operations: ["read", "update"]

  workflow_access:
    - "daily-revenue-*"
    - "waterfall-*"
```

### 2.3 第三层：行为模式（系统从使用中学习）

这一层不是人写的，是系统自动沉淀：

```yaml
# 系统自动维护，存储在 SQLite
learned_patterns:
  frequent_queries:
    - pattern: "收入明细"
      mapped_to: "daily-revenue-check"
      default_params: { date: "today", channels: "all" }
      confidence: 0.95
      usage_count: 47

  preferred_formats:
    report: "excel"
    time_range: "yesterday"

  common_sequences:
    - ["daily-revenue-check", "revenue-anomaly-analysis"]
```

### 2.4 第四层：知识上下文（动态绑定，按需加载）

```yaml
knowledge_binding:
  auto_tags: ["广告变现", "流量运营"]

  contextual:
    - trigger_intent: "waterfall调优"
      knowledge: ["Waterfall配置手册", "历史调优记录"]
    - trigger_intent: "收入异常"
      knowledge: ["eCPM基准数据", "广告源故障记录"]
```

### 2.5 向后兼容

新模板兼容旧格式：
- 保留 `assistant.system_prompt`（降级为第一层的补充描述）
- 保留 `tools` 列表（映射到第二层 capabilities.tools）
- 保留 `quick_workflows`（扩展 keywords 字段用于意图匹配）
- 新增字段 `responsibilities`、`knowledge_binding` 为可选

---

## 三、意图路由器 (Intent Router)

### 3.1 架构位置

在 `engine.py` 的 `handle_message_stream()` 中，AgentRuntime **之前**加一层：

```
用户消息
    ↓
ForgeEngine (组织/岗位加载、能力门控)
    ↓
┌────────────────────────┐
│  IntentRouter (新增)    │
│  1. 规则匹配（快速路径） │
│  2. LLM 分类（兜底）    │
│  3. 参数提取            │
│  4. 响应策略决策         │
└────────────────────────┘
    ↓
├─ 高置信匹配 → 注入 routed_intent 到 mission.context → AgentRuntime
├─ 多候选 → 直接返回选择卡片（不调 LLM）
├─ 首次使用 → 返回引导消息（不调 LLM）
└─ 无匹配 → 走原有 LLM 自主路径
```

### 3.2 意图分类

企业场景下的消息类型：

| 意图类型 | 示例 | 处理路径 |
|---------|------|---------|
| **执行** (execute) | "跑一下收入明细" | 匹配工作流 → 确认 → 执行 |
| **查询** (query) | "昨天的DAU是多少" | 匹配数据工具 → 查 → 返回 |
| **咨询** (consult) | "广告SDK接入流程" | 搜索知识库 → 组织回答 |
| **操作** (create) | "帮我写一份周报" | 匹配文档工具 → 生成 |
| **闲聊** (chat) | "帮我看看数据" | 结合上下文澄清或自由回复 |

### 3.3 匹配逻辑

采用混合方案：规则优先，LLM 兜底。

**规则匹配**（0ms，确定性高）：
1. 提取用户消息中的关键词
2. 与岗位 `responsibilities` 关键词匹配
3. 与 `quick_workflows` 的名称和 keywords 匹配
4. 检查 `learned_patterns` 中的历史映射

**LLM 兜底分类**（~500ms，灵活）：
- 仅在规则匹配无结果时触发
- 用轻量 structured output 调用
- 输出：意图类型 + 关键词 + 匹配建议

### 3.4 匹配结果和响应策略

```python
@dataclass
class IntentResult:
    intent_type: str          # execute / query / consult / create / chat
    confidence: float         # 0.0 ~ 1.0
    matched_workflow: str     # 匹配到的工作流 ID（可空）
    candidates: list          # 候选工作流列表
    extracted_params: dict    # 从消息中提取的参数
    response_strategy: str    # confirm_execute / pick_workflow / ask_params / freeform
```

| confidence | candidates | 策略 |
|-----------|-----------|------|
| > 0.8 | 1个 | `confirm_execute` — 展示参数确认执行 |
| > 0.5 | 多个 | `pick_workflow` — 列出选项让用户选 |
| > 0.5 | 1个但缺参数 | `ask_params` — 展示默认值请用户确认 |
| < 0.5 | 0个 | `freeform` — 走原有 LLM 自主路径 |

---

## 四、冷启动引导系统

### 4.1 三阶引导

**阶段一：首次使用（0次交互）— 主动亮牌**

用户被分配岗位后首次打开对话，系统主动介绍：

```
你好，我是你的流量运营AI助手。

我可以帮你执行这些日常工作：
 - 每日收入检查 — 查看各广告位/广告源的收入和eCPM
 - Waterfall调优 — 分析广告源表现，调整优先级和底价
 - 填充率诊断 — 分析低填充率的原因和改善方案
 - 收入异常分析 — 排查收入波动的原因

你可以直接说「跑一下每日收入」，也可以点击上面的快捷操作。
使用过程中我会逐渐记住你的习惯，越用越顺手。
```

**阶段二：模糊消息（无历史匹配）— 选项式澄清**

```
关于「收入明细」，你想执行哪个？

① 每日收入检查 — 全渠道收入汇总
② 分广告源收入对比 — 穿山甲/AdMob/优量汇分开看
③ 导出收入明细表 — 生成Excel

选择后我会记住，下次你说「收入明细」我直接执行。
```

**阶段三：参数缺失（有匹配无细节）— 智能默认 + 确认**

```
为你执行【每日收入检查】

已自动填入：
· 日期：今天（2026-03-12）
· 渠道：全部
· 对比：环比昨日

直接执行？还是要调整参数？
```

### 4.2 引导消退机制

| 交互次数 | 行为 |
|---------|------|
| 0-5次 | 主动展示选项 + "我会记住"承诺 |
| 5-20次 | 只在模糊时给选项，不再说"我会记住" |
| 20次+ | 高频操作直接确认执行，只对新场景给选项 |

引导阶段追踪：
```python
onboarding_stage: "guided"      # guided → transitional → proficient
total_interactions: int
unique_workflows_used: int
```

### 4.3 学习反馈

每次用户选择后，系统明确告知学到了什么：

```
已记住：你说「收入明细」= 执行【每日收入检查】，默认全渠道。
正在执行...
```

---

## 五、动态 System Prompt 组装

### 5.1 设计思路

不再使用静态的 `system_prompt` 文本。根据当次对话的意图，从各层动态拼装：

```python
def build_position_prompt(position, intent_result, learned):
    parts = []

    # 身份（始终包含，极简）
    parts.append(f"你是{position.display_name}的AI助手。{position.description}")

    # 根据意图加载相关知识（不是全塞进去）
    if intent_result and intent_result.knowledge_refs:
        knowledge = fetch_knowledge(intent_result.knowledge_refs)
        parts.append(f"[相关知识]\n{knowledge}")

    # 根据意图加载工作流说明
    if intent_result and intent_result.matched_workflow:
        wf = intent_result.matched_workflow
        parts.append(f"[当前任务] 用户要求执行工作流: {wf.name}\n参数: {wf.params}")

    # 用户偏好（从 learned_patterns）
    if learned and learned.preferred_formats:
        parts.append(f"[用户偏好] 报表格式: {learned.preferred_formats.get('report', '默认')}")

    return "\n\n".join(parts)
```

### 5.2 与原有 ContextBuilder 的关系

- `ContextBuilder` 的三级结构保留（Level 0/1/2）
- 新增：Level 0 中的 `soul.essence` 从静态文本变为动态组装
- 新增：`[操作指南]` 根据意图路由结果调整（有明确任务时不需要泛泛的自主判断指南）

---

## 六、数据存储设计

### 6.1 learned_patterns 表

```sql
CREATE TABLE IF NOT EXISTS learned_patterns (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    org_id TEXT DEFAULT '',
    pattern_type TEXT NOT NULL,     -- 'query_mapping' / 'param_preference' / 'sequence'
    pattern_key TEXT NOT NULL,      -- 用户原始表述，如 "收入明细"
    mapped_value TEXT NOT NULL,     -- JSON: workflow_id, params, format 等
    confidence REAL DEFAULT 0.5,
    usage_count INTEGER DEFAULT 1,
    last_used_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_lp_user_pos ON learned_patterns(user_id, position_id);
CREATE INDEX IF NOT EXISTS idx_lp_pattern ON learned_patterns(pattern_key);
```

### 6.2 onboarding_state 表

```sql
CREATE TABLE IF NOT EXISTS onboarding_state (
    user_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    org_id TEXT DEFAULT '',
    stage TEXT DEFAULT 'guided',          -- guided / transitional / proficient
    total_interactions INTEGER DEFAULT 0,
    unique_workflows_used INTEGER DEFAULT 0,
    first_interaction_at TEXT,
    last_interaction_at TEXT,
    PRIMARY KEY (user_id, position_id, org_id)
);
```

---

## 七、实施文件清单

| 文件 | 说明 | 类型 |
|------|------|------|
| `core/intent_router.py` | 意图路由器（规则匹配 + LLM兜底 + 参数提取） | 新增 |
| `core/onboarding.py` | 冷启动引导（阶段管理 + 引导消息生成） | 新增 |
| `core/learned_patterns.py` | 学习模式存储（CRUD + 匹配 + 更新） | 新增 |
| `core/prompt_assembler.py` | 动态 system prompt 组装 | 新增 |
| `core/grounding_guard.py` | 事实锚定守卫（防 LLM 幻觉） | 新增 |
| `core/workstation.py` | 扩展 PositionTemplate 支持新字段 | 修改 |
| `core/engine.py` | 集成 IntentRouter 到消息处理流程 | 修改 |
| `core/context.py` | 适配动态 prompt，调整操作指南 | 修改 |
| `memory/store.py` | 新增 learned_patterns + onboarding_state 表 | 修改 |
| `profiles/ad-monetization/positions/*.yaml` | 全部14个岗位迁移到新格式 | 修改 |

---

## 八、Grounding Guard（事实锚定守卫）

### 8.1 问题

意图路由走 freeform 路径时（无匹配工作流），消息直接丢给 LLM。LLM 在没有实际数据时会"编造"看似专业的回答——这在企业场景下危害极大。

**案例**：用户问 "广告联盟项目目前的P0级需求有哪些"
- **期望行为**：系统没有这个数据 → 诚实告知"我没有相关数据" → 建议查看 Jira/TAPD
- **实际行为**：LLM 基于通用知识编造了一份"P0需求分析框架" → 用户误以为是真实数据

### 8.2 解决方案：三类查询分级处理

```
用户消息 → 意图路由(freeform) → Grounding Guard
    ├─ factual（事实性查询） → 搜索 RAG
    │   ├─ 有数据 → 带数据让 LLM 回答
    │   └─ 无数据 → 诚实回退（不调 LLM）
    ├─ consultative（咨询类） → LLM 回答 + disclaimer 标注
    └─ chat（闲聊） → LLM 自由回答
```

### 8.3 查询类型分类规则

| 类型 | 判定依据 | 示例 |
|------|----------|------|
| **factual** | 包含具体指代（"我们的"、"XX项目"）、时间限定（"目前"、"今天"）、特定实体（"P0"、项目名） | "广告联盟项目目前的P0需求有哪些" |
| **consultative** | 包含泛化提问（"一般怎么"、"什么是"、"最佳实践"） | "P0需求一般怎么定义" |
| **chat** | 无明确指标，短消息，问候/感谢 | "谢谢"、"好的" |

### 8.4 诚实回退策略

当 factual 查询无数据支撑时，生成包含三部分的回退响应：

1. **明确告知**：直接说"我没有找到相关数据"
2. **具体建议**：根据查询内容建议去哪里获取（Jira/数据后台/联系负责人）
3. **引导补充**：提示用户上传文档到知识库

### 8.5 Disclaimer 机制

咨询类查询走 LLM 回答，但在 system prompt 中注入 disclaimer 指令，要求 LLM：
- 在回答中标注"以上为通用建议，非实际数据"
- 不编造具体数字、名称、日期
- 不确定的信息明确告知用户

### 8.6 实现文件

| 文件 | 说明 |
|------|------|
| `core/grounding_guard.py` | GroundingGuard 类：查询分类 + RAG 检查 + 诚实回退生成 |
| `core/engine.py` | 在 freeform 路径中集成 Grounding Guard |
| `core/prompt_assembler.py` | 新增 `_build_disclaimer()` + `add_disclaimer` 参数 |

---

## 九、核心设计决策记录

| 决策 | 选择 | 理由 |
|------|------|------|
| 意图分类方式 | 规则优先 + LLM 兜底 | 规则快且确定；LLM 处理自然语言模糊性 |
| 匹配后是否自动执行 | 首次确认，重复可跳过 | 安全与效率平衡 |
| position.yaml 改动 | 新增字段可选，兼容旧格式 | 渐进式迁移，不破坏现有功能 |
| 路由层厚度 | 轻量（关键词+工作流匹配） | 解决80%场景，避免过度工程 |
| system_prompt 来源 | 动态组装替代静态文本 | 按需加载，减少 token 浪费 |
| 无数据时策略 | 诚实回退，不调 LLM | 企业场景幻觉比"不知道"危害大 |
| 咨询类处理 | LLM 回答 + disclaimer | 通用知识有价值，但必须标注来源 |
