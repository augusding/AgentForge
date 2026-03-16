# 风险推理引擎 — 开发计划

> 创建日期: 2026-03-15
> 设计文档: docs/design-risk-inference-engine.md
> 状态: 待开发

## 现有基础设施盘点

| 组件 | 状态 | 说明 |
|------|------|------|
| work_items.status=at_risk/blocked | ✅ 已有 | daily_context.py 表结构已支持 |
| workstation_events 表 | ✅ 已有 | 支持任意 event_type，context_data JSON |
| user_signals / user_patterns 表 | ✅ 已有 | 信号采集和模式学习基础 |
| InsightEngine 分析框架 | ✅ 已有 | core/insight_engine.py，可扩展 |
| WorkflowEventEmitter | ✅ 已有 | 工作流失败/审批拒绝检测 |
| Position dashboard_metrics | ✅ 已有 | 岗位模板中定义指标+目标值 |
| 前端风险分区 | ✅ 已有 | WorkstationAssistant 已有 "风险预警" section |
| TodayFocus 紧急度颜色系统 | ✅ 已有 | high=danger, mid=warning, low=info |
| 工位管理工具 6 个 | ✅ 已有 | manage_* + get_workstation_summary |
| business_signals 表 | ❌ 待建 | 业务指标时间序列存储 |
| record_business_signal 工具 | ❌ 待建 | 对话中捕获业务信号 |
| RiskInferenceEngine | ❌ 待建 | 风险推理核心逻辑 |
| 风险渗透到各面板 | ❌ 待建 | 今日聚焦标记、活动流卡片、InsightBar |

---

## 开发阶段

### Phase 1: 执行层风险引擎（核心）

> 目标: 从已有数据中自动推理出交付/依赖/负荷三类最高频风险
> 预计工作量: 后端为主

#### 1.1 新建 `core/risk_engine.py` — RiskInferenceEngine

```python
@dataclass
class RiskItem:
    id: str
    risk_type: str          # delivery | dependency | overload | preparation | process | blind_spot
    severity: str           # critical | high | medium | low
    title: str
    detail: str
    source_type: str        # work_item | followup | priority | schedule | event | signal
    source_id: str          # 关联实体 ID
    suggested_action: str   # 建议操作描述
    action_data: dict       # 可执行的操作参数（如工作流 ID）
    created_at: str

class RiskInferenceEngine:
    async def evaluate(self, position_id: str, user_id: str) -> list[RiskItem]:
        """一次性评估所有风险，返回按严重度排序的风险列表"""

    async def _check_delivery_risks(self, work_items) -> list[RiskItem]:
        """交付风险: work_item 进度 vs 截止日期"""
        # 剩余天数 < 所需天数(按日均产能估算) → risk

    async def _check_dependency_risks(self, followups) -> list[RiskItem]:
        """依赖风险: followup 等待超时"""
        # waiting_them 超过 3 天(可配置) → risk

    async def _check_overload_risks(self, priorities) -> list[RiskItem]:
        """负荷风险: 高优任务堆积"""
        # 下午仍有 3+ high 未完成 → risk
```

**数据源**: 全部来自 `daily_context.get_full_context()`，无需新表。

**触发时机**:
- 工位首页加载时（`/workstation/focus` API 调用）
- 定时（每小时，通过 InsightEngine 扩展）

#### 1.2 新增 API 端点

```
GET /api/v1/workstation/risks
  → RiskInferenceEngine.evaluate(position_id, user_id)
  → 返回 list[RiskItem]
```

集成到 `channels/api.py`，复用现有的鉴权和岗位加载逻辑。

#### 1.3 风险渗透到现有面板

**WorkstationAssistant（活动流右侧面板）**:
- 已有 `risk` section，当前只展示 work_items status=at_risk/blocked
- 改为: 同时展示 RiskInferenceEngine 推理出的 RiskItem
- 前端调用 `/workstation/risks` 获取数据

**TodayFocus（今日聚焦）**:
- FocusItem 增加 `risk_level` 可选字段
- 后端 `_handle_workstation_focus()` 中交叉检查: 如果某个 priority 关联的 work_item 是 at_risk，标记 urgency=high
- 前端: 有风险的聚焦项旁边加红点标记

**InsightBar（底部洞察条）**:
- 在 `generate_insights()` 中增加风险摘要类型
- 如: "2 项交付风险, 1 项依赖超时" → 点击展开详情

#### 1.4 修改文件清单

| 文件 | 操作 | 说明 |
|------|------|------|
| `core/risk_engine.py` | 新建 | RiskInferenceEngine + RiskItem 模型 |
| `channels/api.py` | 修改 | 新增 `/workstation/risks` 端点 |
| `core/insight_engine.py` | 修改 | generate_insights 中加入风险摘要 |
| `frontend/src/api/workstation.ts` | 修改 | 新增 `fetchRisks()` API |
| `frontend/src/pages/Workstation/WorkstationAssistant.tsx` | 修改 | risk section 接入 RiskItem 数据 |
| `frontend/src/pages/Workstation/TodayFocus.tsx` | 修改 | 风险标记渲染 |

---

### Phase 2: 业务信号采集

> 目标: 通过对话自动捕获业务指标变化，建立时间序列
> 依赖: Phase 1 完成

#### 2.1 新建 `business_signals` 表

```sql
-- 存储在 data/workstation.db
CREATE TABLE IF NOT EXISTS business_signals (
    id          TEXT PRIMARY KEY,
    position_id TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    metric_key  TEXT NOT NULL,       -- 对应 dashboard_metrics.key
    value       REAL,                -- 数值
    value_text  TEXT DEFAULT '',     -- 非数值描述（如 "严重下降"）
    direction   TEXT DEFAULT '',     -- up | down | stable
    source      TEXT DEFAULT 'chat', -- chat | workflow | manual | api
    context     TEXT DEFAULT '',     -- 原始对话上下文
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bs_pos_metric ON business_signals(position_id, metric_key, created_at DESC);
```

#### 2.2 新增 `record_business_signal` 对话工具

注册到 workstation_tools.py，与 manage_schedule 等并列。

```python
tool_def_business_signal = ToolDefinition(
    name="record_business_signal",
    description=(
        "记录业务指标变化。当用户在对话中提到业务数据波动、KPI变化、线上问题时使用。"
        "示例: '填充率掉了5个点', '今天CPM只有8块', '线上出了个影响20%用户的bug'"
    ),
    parameters={
        "type": "object",
        "properties": {
            "metric_key": {"type": "string", "description": "指标名称（如 fill_rate, ecpm, dau）"},
            "value": {"type": "number", "description": "当前数值（可选）"},
            "direction": {"type": "string", "enum": ["up", "down", "stable"], "description": "变化方向"},
            "description": {"type": "string", "description": "变化描述"},
        },
        "required": ["metric_key", "description"],
    },
)
```

**handler 逻辑**:
1. 写入 business_signals 表
2. 查找 position YAML 中对应的 dashboard_metrics，对比 target
3. 偏离超阈值 → 调用 RiskInferenceEngine 生成业务风险
4. 发射 workstation_event（event_type="risk_detected"）
5. 返回确认 + 偏离分析

#### 2.3 意图检测扩展

`core/intent_router.py` 的 `_detect_action_hints()` 增加:

```python
# 业务信号
if re.search(
    r'(填充率|CPM|eCPM|DAU|MAU|收入|营收|转化率|留存).*?(跌|降|掉|下降|上升|涨|波动)'
    r'|线上.*(bug|故障|问题|异常)'
    r'|\d+%.*?(下降|上升|波动)',
    message,
):
    hints.append("business_signal")
```

#### 2.4 系统提示词扩展

`core/context.py` 的工位管理指南增加:

```
- 用户提到业务指标变化/数据波动/线上问题 → 调用 record_business_signal 记录
```

#### 2.5 修改文件清单

| 文件 | 操作 | 说明 |
|------|------|------|
| `core/daily_context.py` | 修改 | 新增 business_signals 表 DDL + CRUD |
| `tools/builtin/workstation_tools.py` | 修改 | 新增 record_business_signal 工具 |
| `core/intent_router.py` | 修改 | _detect_action_hints 增加 business_signal |
| `core/context.py` | 修改 | 工具提示词补充 |
| `tools/provider.py` | 修改 | _CAPABILITY_TOOLS 增加 record_business_signal |
| `core/risk_engine.py` | 修改 | 新增 _check_metric_risks 方法 |

---

### Phase 3: 业务层风险推理

> 目标: 基于 business_signals 时间序列做趋势检测和交叉关联
> 依赖: Phase 2 完成

#### 3.1 RiskInferenceEngine 扩展

```python
async def _check_metric_risks(self, position_id, dashboard_metrics) -> list[RiskItem]:
    """业务指标偏离风险"""
    # 取每个指标最近的 signal
    # 与 dashboard_metrics.target 对比
    # 偏离 > 10% → medium, > 20% → high, > 30% → critical

async def _check_trend_risks(self, position_id) -> list[RiskItem]:
    """趋势恶化风险"""
    # 取最近 7 天的 signals，按 metric_key 分组
    # 连续 3 天同向下降 → medium
    # 连续 5 天同向下降 → high

async def _check_compound_risks(self, metric_risks) -> list[RiskItem]:
    """复合风险（多指标关联）"""
    # 如果 fill_rate 和 ecpm 同时下降 → 可能是广告主预算收紧
    # 规则来自 position YAML 或 LLM 推理
```

#### 3.2 定时工作流模板

为每个行业/岗位提供预置的数据采集工作流模板:

```yaml
# profiles/ad-monetization/workflows/daily-metric-check.yaml
name: 每日核心指标检查
trigger: schedule
schedule: "0 9 * * 1-5"  # 工作日 9 点
nodes:
  - type: httpRequest
    name: 拉取 BI 数据
    parameters:
      url: "{{$env.BI_API_URL}}/metrics/daily"
  - type: ai
    name: 分析异常
    parameters:
      operation: extract
      prompt: "对比昨日数据，提取异常指标"
  - type: notification
    name: 推送异常
    parameters:
      channel: workstation_event
```

#### 3.3 修改文件清单

| 文件 | 操作 | 说明 |
|------|------|------|
| `core/risk_engine.py` | 修改 | 新增趋势检测 + 复合风险 + 指标偏离 |
| `profiles/*/workflows/` | 新建 | 预置数据采集工作流模板 |
| `frontend/src/pages/Workstation/WorkstationAssistant.tsx` | 修改 | 风险卡片展示指标偏离详情 |

---

### Phase 4: 高级风险能力

> 目标: 准备风险、盲区风险、AI 跨维度推理
> 依赖: Phase 1-3 完成

#### 4.1 准备风险

```python
async def _check_preparation_risks(self, schedule, conversation_history) -> list[RiskItem]:
    """会议准备风险: 会议临近但无相关准备行为"""
    for meeting in upcoming_2h:
        # 检查今日对话/工具调用是否涉及该会议主题
        # 检查知识库是否有相关文档
        # 无任何准备 → medium risk
```

#### 4.2 盲区风险

```python
async def _check_blind_spot_risks(self, user_patterns, knowledge_usage) -> list[RiskItem]:
    """知识盲区: 同类问题反复问但无知识沉淀"""
    # 从 conversation_history 提取重复主题
    # 检查知识库覆盖度
    # 高频问题无知识覆盖 → 建议上传文档
```

#### 4.3 AI 跨维度推理

将所有风险数据作为 context 输入 LLM，做关联分析:

```python
async def ai_risk_synthesis(self, all_risks, daily_context, signals) -> list[RiskItem]:
    """LLM 做跨维度关联推理"""
    prompt = f"""
    当前风险项: {risks_summary}
    今日工位: {context_summary}
    业务信号: {signals_summary}

    请分析:
    1. 这些风险之间是否有关联？
    2. 是否有隐藏的根因？
    3. 优先级排序建议？
    """
    # 调 LLM → 返回结构化风险分析
```

---

## 开发优先级与依赖关系

```
Phase 1 (执行层风险)
  ├── risk_engine.py 核心
  ├── /workstation/risks API
  ├── 前端风险渗透
  └── 无外部依赖，纯内部数据
        │
        ▼
Phase 2 (业务信号采集)
  ├── business_signals 表
  ├── record_business_signal 工具
  ├── 意图检测扩展
  └── 依赖 Phase 1 的 RiskItem 模型
        │
        ▼
Phase 3 (业务层风险推理)
  ├── 趋势检测
  ├── 复合风险
  ├── 定时工作流模板
  └── 依赖 Phase 2 的信号数据积累
        │
        ▼
Phase 4 (高级风险)
  ├── 准备风险（需要对话历史分析）
  ├── 盲区风险（需要知识库覆盖分析）
  ├── AI 跨维度推理
  └── 依赖 Phase 1-3 全部完成 + 数据积累
```

## 验证方案

### Phase 1 验证

1. 创建一个 work_item: "Q2推广计划"，进度 20%，截止日 3 天后
2. 创建一个 followup: "等小王验证数据"，3 天前创建
3. 创建 4 个 high 优先级未完成任务
4. 访问工位首页 → 验证:
   - 今日聚焦中相关项有风险标记
   - 活动流右侧风险预警区有 3 条风险
   - InsightBar 显示风险摘要

### Phase 2 验证

1. 在对话中说 "今天填充率掉到78%了"
2. 验证:
   - AI 调用 record_business_signal 工具
   - business_signals 表有记录
   - 对比 dashboard_metrics target=85 → 偏离 -7pp
   - 活动流出现 "填充率 78%（目标 85%），偏离 -7pp" 风险预警

### Phase 3 验证

1. 连续 3 天记录 fill_rate 下降: 85 → 82 → 78
2. 验证趋势检测生成 "填充率连续 3 天下降" 风险
3. 同时记录 ecpm 下降 → 验证复合风险 "填充率+eCPM双降"
