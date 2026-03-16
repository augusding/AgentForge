# 风险推理引擎设计文档

> 创建日期: 2026-03-15
> 状态: 方案设计阶段，待开发

## 1. 核心定义

**风险 = 承诺与现实之间正在扩大的裂缝**

- 承诺: 用户设定的优先级、截止日期、会议、跟进事项
- 现实: 实际进度、完成率、响应速度、业务指标
- 风险度: 两者差距 x 剩余时间的倒数 x 影响范围

风险不是一个需要手动创建的条目，而是**对已有数据的推理**。系统已经收集了足够的信号，需要的是一个推理引擎把信号变成风险洞察。

## 2. 双层风险模型

### 2.1 执行层风险（任务做没做）

基于系统内部已有数据，无需外部集成。

| 类型 | 信号来源（系统已有） | 推理规则 | 示例 |
|------|---------------------|----------|------|
| **交付风险** | work_items (progress_pct + due_date) | 剩余时间 < 预期所需时间 | 项目还剩3天截止但进度才20% |
| **依赖风险** | daily_followups (direction + created_at) | waiting_them 超过N天无更新 | 等小王验证数据已经5天了 |
| **准备风险** | daily_schedule + conversation_history | 会议临近但无相关准备行为 | 2小时后汇报但今天没查过相关数据 |
| **负荷风险** | daily_priorities (count + done率) | 当日高优任务堆积, 完成率低 | 下午了还有4个high优先级未完成 |
| **流程风险** | workstation_events (failed/rejected) | 工作流失败或审批被拒 | 季度报告审批被拒，但截止日明天 |
| **盲区风险** | conversation_history + knowledge_usage | 同类问题反复问但无知识沉淀 | 三次问"合规流程"但知识库里没有 |

### 2.2 业务层风险（做了之后效果好不好）

基于业务数据，来源多样（对话、工作流、文档、外部API）。

| 类型 | 数据来源 | 推理规则 | 示例 |
|------|----------|----------|------|
| **指标偏离** | dashboard_metrics 目标值 vs 实际值 | 偏离超过阈值 | 填充率 78%（目标 85%），偏离 -7pp |
| **趋势恶化** | business_signals 时间序列 | 连续 N 天同向变化 | eCPM 连续3天下降 |
| **线上事件** | 对话中提及 / webhook | 影响范围 x 严重度 | 线上 bug 影响 20% 用户 |
| **产出下降** | 工作流输出 / 周报数据 | 本周 vs 上周同比 | 新签客户连续两周下降 |
| **复合风险** | 多指标交叉关联 | A 降 + B 降 = 根因 C | 填充率 + eCPM 双降 = 广告主预算收紧 |

## 3. 业务风险数据采集：三层漏斗

### 第一层：被动采集（对话即信号）— 最高价值

用户在对话中自然地"说出"业务信号，系统识别并结构化。

```
用户说 "今天填充率掉了5个点"
  → AI 识别为业务信号
  → record_business_signal 工具捕获
  → 结构化: {metric: "fill_rate", value: 78, direction: "down", context: "..."}
  → 与 position YAML dashboard_metrics.target 对比
  → 偏离超阈值 → 生成风险事件
  → 同时正常回应用户并给出建议
```

优势:
- 零成本: 用户本来就会说这些
- 实时: 比任何定时拉取都快
- 带上下文: 用户说"CPM跌了"通常还会说原因猜测

### 第二层：主动采集（定时工作流）

利用已有的工作流引擎，定时拉取外部系统数据。

```
定时工作流 "每天9点拉取核心指标"
  → httpRequest 节点调 BI 系统 API
  → AI 节点对比昨日/目标值
  → 异常数据写入 business_signals
  → 推送到活动流
```

### 第三层：文档采集（知识库 + RAG）

用户上传周报/数据报表到知识库，系统提取关键指标。

```
用户上传周报到知识库
  → 结构化提取关键指标
  → 与历史数据对比
  → 发现趋势变化
  → 生成趋势风险
```

## 4. 与岗位模板的天然结合

Position YAML 的 `dashboard_metrics` 定义了业务风险的基准:

```yaml
# profiles/ad-monetization/positions/project-manager.yaml
dashboard_metrics:
  - key: fill_rate
    name: 广告填充率
    unit: "%"
    target: 85
    direction: higher_is_better
  - key: ecpm
    name: eCPM
    unit: "元"
    target: 12
    direction: higher_is_better
```

每个指标有目标值和方向, 偏离目标 = 风险。不同岗位关注的指标不同, 这已在 position 模板里定义。

```
Position YAML (dashboard_metrics)
    = 定义了"什么是风险"（哪些指标、目标值、方向）

Business Signals (对话/工作流/文档采集)
    = 提供了"现实数据"（当前值、变化趋势）

Risk = |现实值 - 目标值| × 时间权重 × 影响范围
```

## 5. 推理规则设计

### 5.1 交付风险（上下文感知，非简单阈值）

```python
剩余天数 = due_date - today
所需进度 = (1 - progress_pct / 100)
日均产能 = 历史同类任务的日均进度（从 patterns 中学习）
风险度 = 所需进度 / (剩余天数 × 日均产能)
# 风险度 > 1.5 → 按当前节奏无法完成
```

### 5.2 依赖风险

```python
等待时长 = today - followup.created_at
该人历史响应时长 = patterns 中该 person 的平均响应天数
异常系数 = 等待时长 / 历史响应时长
# 异常系数 > 2 → 这次异常缓慢
```

### 5.3 准备风险

```python
upcoming_meeting = schedule 中 2 小时内的会议
related_activity = 今天的对话/工具调用中是否涉及该会议主题
has_knowledge = 知识库中是否有相关文档
# 有会议但无任何准备行为 → 提醒准备
```

### 5.4 业务指标偏离

```python
metric_def = position.dashboard_metrics[key]  # target, direction
current_value = business_signals.latest(key)
deviation = current_value - metric_def.target
if metric_def.direction == "higher_is_better":
    risk = max(0, -deviation / metric_def.target)  # 低于目标为风险
else:
    risk = max(0, deviation / metric_def.target)   # 高于目标为风险
# risk > 0.1 (偏离10%) → 生成预警
```

## 6. 风险呈现方式

风险不应是独立页面，应**渗透到已有面板**:

1. **今日聚焦** — 任务旁边出现风险标记（黄/红点）
2. **活动流** — 插入风险预警卡片（比普通事件更醒目）
3. **AI 对话** — 主动提醒（"你还有2小时就要汇报了，要不要准备一下？"）
4. **InsightBar** — 底部条出现紧急风险摘要
5. **AI 主动服务** — 推荐动作关联到风险（"3个风险项需关注"）

渗透式设计 > 独立风险页面。用户不会主动去看风险页面，但会看到任务旁边的红点。

## 7. 完整场景示例

用户: 广告变现项目经理

### 上午 9:00 — 对话采集

> 用户: "看了下昨天的数据，填充率掉到78%了"

系统行为:
1. `record_business_signal` 捕获: `{metric: "fill_rate", value: 78, target: 85}`
2. 偏差 = -7pp, 超阈值 → 生成业务风险
3. 关联检查: 有没有进行中的 work_item 跟填充率相关?
4. 活动流推送: `⚠️ 填充率 78%（目标 85%），偏离 -7pp`
5. AI 回应: "填充率降到78%, 已帮你记录。偏离目标7个点, 建议排查是流量端还是广告主端。要不要跑一下'广告填充诊断'工作流?"

### 下午 2:00 — 工作流采集

定时工作流拉取当日实时数据:
1. httpRequest 节点调 BI API
2. 发现 eCPM 也在下降
3. 交叉关联: 填充率 ↓ + eCPM ↓ = 可能是广告主预算收紧
4. 推送复合风险: "填充率和eCPM双降, 建议检查广告主侧变化"

### 下午 5:00 — 文档采集

用户上传周报到知识库:
1. RAG 提取周报中的关键数据
2. 对比上周: 新签客户减少
3. 生成趋势风险: "连续两周新签客户下降, 是否需要调整获客策略?"

## 8. 架构设计

```
已有数据层（全部就绪）
├─ daily_priorities       → 负荷风险
├─ daily_schedule         → 准备风险
├─ daily_followups        → 依赖风险
├─ work_items             → 交付风险
├─ workstation_events     → 流程风险
├─ user_patterns          → 盲区风险
└─ dashboard_metrics(YAML)→ 业务风险基准

新增数据层
└─ business_signals 表    → 业务指标时间序列
   (metric_key, value, source, context, position_id, created_at)

推理引擎（新建）
└─ RiskInferenceEngine
   ├─ 输入: 以上全部数据
   ├─ 规则: 执行层6类 + 业务层5类
   ├─ 输出: RiskItem[] (类型、等级、标题、建议动作、关联实体)
   └─ 触发: 定时(每小时) + 按需(工位加载时) + 实时(信号写入时)

对话采集工具（新建）
└─ record_business_signal
   ├─ 触发: LLM 识别对话中的业务指标变化
   ├─ 参数: metric_key, value, direction, context
   └─ 后处理: 对比 dashboard_metrics.target → 超阈值生成风险
```

## 9. 实施计划

### 阶段一: 执行层风险 + 对话采集（优先）

- 新建 `core/risk_engine.py` — RiskInferenceEngine
  - 交付风险: work_items progress vs due_date
  - 依赖风险: followups 超时检测
  - 负荷风险: priorities 完成率
- 新建 `record_business_signal` 工具 — 对话中捕获业务信号
- 新建 `business_signals` 表 — 存储业务指标时间序列
- 风险事件渗透到活动流和今日聚焦

### 阶段二: 业务层风险 + AI 推理（进阶）

- 定时工作流模板 — 自动拉取外部 BI 数据
- LLM 跨指标关联推理 — "A 降 + B 降 = 可能因为 C"
- 趋势预测 — 连续 N 天同向变化时预警
- 准备风险 — 会议 + 行为交叉分析
- 盲区风险 — 重复问题 + 知识缺失检测

## 10. 已实现：10 个风险检测方法

> 更新日期: 2026-03-15 | 状态: Phase 1-4 全部实现

### RiskInferenceEngine 方法清单

文件: `core/risk_engine.py`

| # | 方法 | 阶段 | 风险类型 | 数据源 | 推理逻辑 |
|---|------|------|----------|--------|----------|
| 1 | `_check_delivery_risks` | P1 | delivery (交付) | work_items | 进度 vs 截止日：逾期→critical，2天内<80%→high，7天内<50%→medium；blocked 状态→critical |
| 2 | `_check_dependency_risks` | P1 | dependency (依赖) | daily_followups | waiting_them 等待超时：超截止日→high，5天无响应→medium，7天→high |
| 3 | `_check_overload_risks` | P1 | overload (负荷) | daily_priorities | 14:00后仍有3+高优未完成→high，总未完成>=6→medium |
| 4 | `_check_process_risks` | P1 | process (流程) | workstation_events | 24小时内: workflow_failed→high，approval_rejected→medium |
| 5 | `_check_metric_risks` | P2 | metric (指标) | business_signals + dashboard_metrics | 最新值 vs target：偏离>=30%→critical，>=20%→high，>=10%→medium |
| 6 | `_check_trend_risks` | P3 | trend (趋势) | business_signals 时间序列 | 连续3天同向变化→medium，5天→high |
| 7 | `_check_compound_risks` | P3 | compound (复合) | 多个 metric_risks 交叉 | 2+个high指标同时异常→critical，3+个任意异常→medium |
| 8 | `_check_preparation_risks` | P4 | preparation (准备) | daily_schedule + workstation_events | 2小时内有会议但今日无相关准备活动：<=60分钟→high，否则→medium |
| 9 | `_check_blind_spot_risks` | P4 | blind_spot (盲区) | user_patterns | 同类查询>=3次且置信度<0.5(无满意答案)→low，建议上传知识库文档 |
| 10 | `ai_risk_synthesis` | P4 | synthesis (AI推理) | 全量风险 + daily_context → LLM | 当风险>=3项时触发，LLM 分析关联根因、优先级排序、隐藏风险 |

### 触发与调用链

```
GET /api/v1/workstation/risks
    │
    ▼
RiskInferenceEngine.evaluate(position_id, user_id, dashboard_metrics)
    │
    ├── P1: _check_delivery_risks(work_items)
    ├── P1: _check_dependency_risks(followups)
    ├── P1: _check_overload_risks(priorities)
    ├── P1: _check_process_risks(user_id)          [async, 查 events]
    ├── P2: _check_metric_risks(position_id, metrics) [async, 查 signals]
    ├── P3: _check_trend_risks(position_id)         [async, 查 7天历史]
    ├── P3: _check_compound_risks(metric_risks)     [sync, 交叉分析]
    ├── P4: _check_preparation_risks(schedule, uid) [async, 查 events]
    └── P4: _check_blind_spot_risks(uid, pid)       [async, 查 patterns]
    │
    ▼ (如果 risks >= 3 且 LLM 可用)
ai_risk_synthesis(risks, daily_context, llm_client)
    │
    ▼
去重 → 按 severity 排序 → 返回 RiskItem[]
```

### RiskItem 数据结构

```python
@dataclass
class RiskItem:
    id: str               # "delivery:work_item_id:overdue"
    risk_type: str        # delivery|dependency|overload|process|metric|trend|compound|preparation|blind_spot|synthesis
    severity: str         # critical|high|medium|low
    title: str            # "逾期: Q2推广计划"
    detail: str           # "已逾期 3 天，进度 20%"
    source_type: str      # work_item|followup|priority|schedule|event|signal|pattern|compound|ai
    source_id: str        # 关联实体 ID
    suggested_action: str # "立即评估延期影响，重新排期"
    action_data: dict     # 可执行操作参数
```

### 渗透呈现接入点

| 面板 | 接入方式 | 文件 |
|------|----------|------|
| AI 动态中心（风险预警区） | fetchRisks() → RiskCard 组件 | WorkstationAssistant.tsx |
| InsightBar（底部洞察条） | InsightEngine._analyze_risks() → 风险摘要 | insight_engine.py |
| 对话窗口 | LLM 主动提醒（准备风险触发时） | context.py / prompt_assembler.py |

## 11. 关键设计原则

1. **风险是推理出来的, 不是录入的** — 用户不应该手动创建风险条目
2. **对话是最好的数据采集通道** — 用户自然地"说出"业务信号
3. **岗位模板定义风险基准** — dashboard_metrics.target 是判定偏离的锚点
4. **渗透式呈现 > 独立页面** — 风险标记出现在任务/日程/活动流旁边
5. **越用越准** — 从 user_patterns 中学习响应时长、产能基线等个性化参数
