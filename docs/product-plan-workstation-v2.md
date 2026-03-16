# 产品方案：智能工位驾驶舱 V2

**版本**：2.0
**日期**：2026-03-12
**状态**：开发中

---

## 一、产品目标

将工位页从"系统状态展示"升级为"岗位认知伙伴"：

- **用户价值**：让每个岗位员工每天打开工位就知道该干什么、下一步怎么做
- **AI 价值**：AI 的每一次响应都有充分的岗位上下文，而非通用回答
- **组织价值**：汇报/会议效率提升，行动项自动跟踪闭环

---

## 二、核心数据模型

### 2.1 DailyContext（每日上下文）

```
daily_context
├── id
├── user_id / position_id
├── date                    // 所属日期
├── priorities[]            // 今日工作重心（最多5条）
│   ├── id, text, priority(high/mid/low), done, source
│   └── source: manual | ai_suggest | from_meeting
├── schedule[]              // 今日日程
│   ├── id, time, title, duration_min, type(meeting/deadline/reminder)
│   └── prep_triggered      // 是否已触发会前准备
├── follow_ups[]            // 跟进事项
│   ├── id, text, direction(waiting_them | waiting_me), person, due_date, done
│   └── source: manual | from_meeting | ai_extract
└── ai_briefing             // AI今日简报（每日晨间生成）
    ├── summary_text
    ├── generated_at
    └── based_on[]          // 引用的上下文来源
```

### 2.2 WorkItem（工作项）

```
work_items
├── id, title, position_id
├── status: active | at_risk | blocked | done
├── progress_pct            // 0-100
├── due_date, milestone_text
├── tags[]
└── history[]               // 状态变更历史（用于差量对比）
```

### 2.3 Report（汇报）

```
reports
├── id, title, position_id, user_id
├── period_start, period_end
├── status: draft | confirmed | submitted
├── sections
│   ├── completed[]         // 完成项
│   ├── in_progress[]       // 进行中
│   ├── risks[]             // 风险
│   └── next_plans[]        // 下期计划
├── action_items[]          // 行动项
│   ├── id, text, owner_id, due_date, status, source_meeting
│   └── completed_at
└── delta_from_last         // 与上次汇报的差量摘要（AI生成）
```

---

## 三、功能模块规格

### 模块 A：4-Zone 工位布局

**ZONE 1 — 今日驾驶台（顶部通栏）**

| 元素 | 内容 | 数据来源 |
|------|------|----------|
| 日期星期 | 当前日期 | 系统时间 |
| 强度信号 | 今日会议数 + 今日截止数 | daily_context.schedule |
| 下一事项 | 最近一条日程，倒计时 | daily_context.schedule |
| AI简报 | 1-2句今日重点提示 | ai_briefing（晨间生成） |

**ZONE 2A — 今日工作重心（左上）**

- 今日必做清单（来源：手动 + AI推荐 + 会议行动项）
- 优先级标色（高/中/低）
- 快速添加（一行文本即可）
- AI 建议今日关注（基于工作项风险 + 截止情况）

**ZONE 2B — 岗位核心看板（右上）**

各岗位通过 position YAML 中的 `dashboard.widgets` 配置：

```yaml
# positions/project_manager.yaml
dashboard:
  widgets:
    - type: project_health_matrix    # 项目健康矩阵
    - type: upcoming_milestones      # 即将到来的里程碑
    - type: risk_summary             # 风险汇总

# positions/data_analyst.yaml
dashboard:
  widgets:
    - type: metric_anomaly_feed      # 数据异常播报
    - type: analysis_request_queue  # 分析请求队列

# positions/sales.yaml
dashboard:
  widgets:
    - type: deal_funnel              # 商机漏斗
    - type: quota_progress           # 配额进度
```

Widget 数据来源：V1 阶段全部由用户手动维护工作项，V2 阶段可接外部系统。

**ZONE 3A — 日程与协作（左下）**

- 今日日程时间轴（按小时排列）
- 等待他人回复列表
- 需要我处理列表
- 本周截止提醒（醒目标记）
- 快速添加日程/跟进（inline，不跳转）

**ZONE 3B — AI 智能能力（右下）**

场景化按钮，根据当日状态动态显示优先级：

```
固定常用（按岗位配置）：
[生成本周汇报] [起草周报] [准备会议材料] [写工作总结]

动态出现（基于今日上下文）：
- 今天有评审会 → [准备评审材料]
- 某工作项变红 → [生成风险沟通方案]
- 周五 → [起草本周工作总结]
- 有汇报行动项逾期 → [更新行动项状态]
```

点击后：跳转到 Chat 页面，并预填完整的上下文 prompt（包含岗位信息 + 今日重心 + 相关工作项）。

**ZONE 4 — 资产与活动（底部）**

- 常用工具（按使用频率排序）
- 知识库快捷入口（按岗位知识范围分类）
- 最近对话（最近5条，可点击继续）
- 工作流执行记录（最近执行，含状态）

---

### 模块 B：汇报系统

**B1 — 汇报草稿生成**

触发方式：
1. 用户点击 [生成本期汇报] 按钮
2. 系统定时（汇报前48h）提醒并触发

生成逻辑（AI Prompt 上下文组装）：
```
系统收集：
- 近期对话摘要（本周/本期内）
- 工作流执行记录（完成项）
- 工作项状态变更历史（对比上次汇报时间点）
- 上次汇报的行动项完成情况
- 今日重心中已完成的条目

AI 生成：
- 完成项（从工作流+对话中提取）
- 进行中（从工作项状态提取，标注进度）
- 风险（从 at_risk/blocked 状态工作项提取）
- 下期计划（从待办+工作重心提取）
- 与上次汇报的差量摘要
```

**B2 — 多人汇报聚合（主持人视图）**

- 收集所有参与人已确认的汇报草稿
- AI 识别跨人重叠主题 → 合并为共同议题
- 标注无变化内容（建议快速过）
- 生成会议议程（含各议题预估时间）

**B3 — 差量展示模式**

```
对比维度：当前汇报 vs 上次汇报
展示规则：
  - 无变化内容 → 折叠，显示"与上次相同"
  - 进度提升 → 绿色高亮 + 变化幅度
  - 延期/风险新增 → 橙/红色警告
  - 新增内容 → 蓝色标注"新"
  - 完成 → 打勾，可一键折叠
```

**B4 — 行动项闭环**

会中标记 → 会后分发 → 工位跟踪 → 下次汇报对比

```
行动项生命周期：
  created（会中标记）
  → assigned（分配责任人，同步到其工位 ZONE 2A）
  → in_progress（责任人更新进展）
  → done（标记完成）
  → reviewed（下次汇报中确认）
```

---

## 四、API 接口规划

### 新增后端接口

```
/api/v1/daily-context
  GET    ?date=&position_id=    获取指定日期的工位上下文
  PUT                           更新（priorities/schedule/follow_ups）
  POST   /priorities            添加一条今日重心
  DELETE /priorities/:id        删除
  POST   /schedule              添加日程
  DELETE /schedule/:id          删除
  POST   /follow-ups            添加跟进
  PATCH  /follow-ups/:id        更新状态

/api/v1/work-items
  GET    ?position_id=          获取工作项列表
  POST                          新建工作项
  PATCH  /:id                   更新状态/进度
  DELETE /:id

/api/v1/reports
  GET    ?position_id=&limit=   获取汇报列表
  POST   /generate              AI生成汇报草稿
  PUT    /:id                   更新汇报内容
  POST   /:id/confirm           确认汇报草稿
  GET    /aggregate?meeting_id= 多人汇报聚合包
  POST   /action-items          新建行动项
  PATCH  /action-items/:id      更新行动项状态

/api/v1/daily-context/briefing
  POST   /generate              生成今日AI简报
```

---

## 五、开发计划

### Phase 1 — 工位基础改造（当前执行）

**目标**：完成 4-Zone 布局 + 核心数据录入功能，让用户能实际使用工位页。

| # | 任务 | 模块 | 预估 |
|---|------|------|------|
| 1 | 后端：daily_context 数据表 + CRUD API | 后端 | M |
| 2 | 后端：work_items 数据表 + API | 后端 | S |
| 3 | 前端：4-Zone 布局框架重构 | 前端 | M |
| 4 | 前端：ZONE 1 今日驾驶台组件 | 前端 | S |
| 5 | 前端：ZONE 2A 今日工作重心（增删改/优先级） | 前端 | M |
| 6 | 前端：ZONE 2B 岗位看板（通用工作项展示） | 前端 | M |
| 7 | 前端：ZONE 3A 日程与跟进（时间轴+列表） | 前端 | M |
| 8 | 前端：ZONE 3B AI 快捷能力按钮（场景化） | 前端 | S |
| 9 | 前端：ZONE 4 资产区重构 | 前端 | S |
| 10 | Zustand store 更新 | 前端 | S |

规模估算：S=半天，M=1天

### Phase 2 — AI 智能增强

| # | 任务 | 说明 |
|---|------|------|
| 1 | AI 今日简报生成接口 | 基于对话历史+工作项，晨间自动生成 |
| 2 | 对话式捕获（Chat → 工位） | "帮我记一下…" → AI解析 → 确认卡 → 写入 daily_context |
| 3 | 会议纪要行动项自动提取 | 上传纪要 → AI解析 → 行动项分发 |
| 4 | ZONE 3B 动态按钮 | 根据今日上下文动态调整 AI 能力按钮 |

### Phase 3 — 汇报系统

| # | 任务 | 说明 |
|---|------|------|
| 1 | 汇报草稿 AI 生成 | 基于工位上下文，标准化模板 |
| 2 | 汇报确认页（个人视图） | 编辑确认 AI 草稿 |
| 3 | 多人汇报聚合（主持人视图） | 合并+去重+议程生成 |
| 4 | 差量展示模式 | 对比上次汇报 |
| 5 | 行动项管理 | 标记/分发/跟踪/下次汇报对比 |

### Phase 4 — 外部集成（待规划）

- 飞书日历 API 接入
- 企业 IM 消息过滤
- BI 数据指标接入

---

## 六、技术实现要点

### 前端

- 工位页使用 `useWorkstationStore` + 新增 `useDailyContextStore`
- ZONE 2B 岗位看板通过 position YAML 的 `dashboard.widgets` 配置驱动，前端 widget 注册表对应渲染
- AI 简报和快捷能力按钮通过调用 `/api/v1/chat/stream` 实现，预填 prompt 包含完整上下文

### 后端

- `daily_context` 表使用 aiosqlite，按 (user_id, date) 索引
- 汇报草稿生成：调用现有 engine 的 `handle_message` 接口，注入 daily_context + work_items + 对话摘要作为 system context
- 行动项分发：写入对应 position 的 daily_context.priorities（标注 source=from_meeting）

### 数据持久化

- daily_context：按日存储，历史保留（用于汇报差量和趋势分析）
- work_items：长期存储，记录状态变更历史
- 数据库文件：`data/workstation.db`（独立于现有 memory.db）

---

## 七、成功指标

| 指标 | Phase 1 目标 | Phase 3 目标 |
|------|-------------|-------------|
| 工位页日活 | 用户每天打开工位页 | 用户每天在工位页有操作 |
| 今日重心填写率 | ≥ 60% 用户每周填写 | AI 建议采纳率 ≥ 70% |
| 汇报准备时间 | - | 从均值2h → ≤30min |
| 行动项完成追踪 | - | 100% 会议行动项可追溯 |
