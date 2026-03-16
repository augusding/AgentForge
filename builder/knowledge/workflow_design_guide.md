# Workflow 设计最佳实践

## 设计原则

1. **每步的 instruction 必须具体可执行**，Agent拿到就能干
2. **input_from 明确指定数据来源** step 的 output 键名
3. **关键决策点必须有审核步骤**（type: "gate"）
4. **trigger 关键词要全覆盖**，包括口语化表达和同义词

## 步骤类型

| 类型 | 说明 | 使用场景 |
|------|------|----------|
| `serial` | 串行执行，等上一步完成 | 大多数步骤 |
| `gate` | 审核步骤，暂停等待人工确认 | 关键决策点 |
| `parallel` | 并行执行多个子步骤 | 独立且可同时进行的任务 |

## 步骤配置字段

```yaml
- id: "step-id"          # 英文小写+短横线，唯一标识
  agent: "agent-id"       # 执行此步骤的 Agent
  instruction: "..."      # 具体可执行的指令
  input_from: ["key1"]    # 依赖的上游 output 键名列表
  output: "output_key"    # 本步骤产出键名
  type: "serial"          # serial | gate | parallel
  condition: "..."        # gate 类型的通过条件（可选）
```

## Trigger 关键词设计

### 原则

- 覆盖正式表述和口语表述
- 包含动词和名词组合
- 考虑简写和别名

### 示例

```yaml
# 好的 trigger 设计
trigger: "新品上架"
# 在 profile.yaml 的 sop_triggers 中配置全部触发词：
keywords: ["新品", "上架", "新产品", "上新", "新品上架"]

# 差的设计（只有一个词）
trigger: "上架"
```

## 常见 Workflow 模式

### 模式1：分析→创作→审核

适用于：内容生产类流程（文案、报告、方案）

```
step1: analyst → 数据分析/市场调研
step2: content → 基于分析结果创作内容
step3: reviewer → 内容质量审核
step4: content → 根据反馈修改
step5: ceo → 最终审批 (gate)
```

### 模式2：监控→判断→执行→通知

适用于：自动化运维类流程（库存预警、差评监控）

```
step1: monitor → 检查数据/收集信息
step2: analyst → 分析是否达到阈值
step3: executor → 执行处理动作
step4: notifier → 通知相关人员
```

### 模式3：采集→分析→决策→执行→复盘

适用于：策略类流程（广告投放、定价调整）

```
step1: collector → 采集竞品/市场数据
step2: analyst → 数据分析和趋势判断
step3: strategist → 制定策略方案
step4: ceo → 审批方案 (gate)
step5: executor → 执行策略
step6: analyst → 效果复盘
```

## instruction 编写要点

### 好的 instruction

```yaml
instruction: "对目标产品进行市场调研：分析市场容量、竞争格局、价格区间、头部竞品Listing特点。输出Markdown表格。"
```

关键点：
- 明确任务（市场调研）
- 明确维度（市场容量、竞争格局...）
- 明确输出格式（Markdown表格）

### 差的 instruction

```yaml
instruction: "做一下市场分析"
```

问题：分析什么？分析哪些维度？输出什么格式？

## Gate 步骤设计

### 何时使用 Gate

- 涉及金额的决策（定价、预算、采购）
- 涉及品牌形象的内容（对外发布的文案、广告）
- 涉及合规的操作（合同、法律相关）
- 涉及不可逆操作（删除、下架、终止合作）

### Gate 配置示例

```yaml
- id: "ceo-approval"
  agent: "ceo"
  instruction: "审批新品上架方案。检查：1.利润率是否达标 2.库存计划是否合理 3.预算是否在范围内。"
  input_from: ["listing_final", "ad_plan", "market_report"]
  output: "approval_decision"
  type: "gate"
  condition: "approval_decision.approved == true"
```

## 常见错误

1. **步骤之间缺少数据流**：step2 需要 step1 的结果，但没有设 input_from
2. **instruction 太模糊**：Agent 不知道具体要做什么
3. **缺少审核步骤**：关键决策没有 gate，直接执行有风险
4. **trigger 覆盖不全**：客户说"上新品"触发不了"新品上架"流程
5. **步骤粒度不当**：一步做太多事（应拆分）或太细碎（应合并）
