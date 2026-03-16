# AI Agent 工作流节点 — 产品设计文档

> 版本: v1.0 | 日期: 2026-03-14 | 状态: 待开发

## 1. 背景与目标

AgentForge V7 的核心理念是「流程驱动、AI 辅助」—— 工作流决定做什么，AI 负责执行智能环节。

当前工作流引擎已有 31 个节点（触发器、数据处理、流程控制、通讯、数据库、LLM、文档），但缺少一个**通用的 AI Agent 节点** —— 能自主推理、调用工具、检索知识、维护对话记忆的智能执行单元。

### 目标

- 用户可在工作流中拖入 AI Agent 节点，配置模型 + 工具 + 记忆 + 知识，覆盖任意单 Agent 业务场景
- 通过 Webhook / 定时 / 手动触发，外部系统可直接调用包含 Agent 的工作流
- 复用已有基础设施（LLM 集成、Tool 系统、RAG 知识库、岗位权限）

### 定位

| 现有 AI 节点 | AI Agent 节点 |
|---|---|
| 单次 LLM 调用（generate/classify/extract/summarize） | 自主推理循环 + 工具调用 + 记忆 + 知识检索 |
| 无状态 | 可维护对话记忆（跨执行） |
| 无工具 | 可调用内置/自定义/工作流工具 |
| 固定输入输出 | 灵活的多轮推理，输出可控 |

现有 AI 节点保留不动，AI Agent 是更高级的独立节点。

---

## 2. 架构设计：配置驱动（非子节点连线）

### 设计决策

n8n 采用子节点连线方式（Model / Memory / Tool 各自作为独立节点挂在 Agent 下方），UI 实现复杂度极高。

AgentForge 采用 **配置面板内分 Tab 管理**：

| 对比维度 | n8n 子节点方式 | AgentForge Tab 配置方式 |
|---|---|---|
| UI 复杂度 | 极高（特殊 handle + 子画布） | 低（复用现有 PropertyPanel） |
| 可视化 | 节点下方挂子节点 | 节点参数面板内多 Tab |
| 灵活性 | 每种组合都是独立节点 | 同样灵活，选项更集中 |
| 适配性 | 需大量新架构 | 与现有 NodeProperty 体系一致 |

核心优势：已有 LLM 集成、Tool 系统、RAG 知识库、岗位权限体系，Agent 节点直接内联调用，不需要拆成子节点。

---

## 3. 节点参数设计

### 3.1 Tab 1: Model（模型配置）

| 参数名 | 显示名 | 类型 | 默认值 | 说明 |
|---|---|---|---|---|
| provider | Provider | OPTIONS | deepseek | DeepSeek / Qwen / MiniMax / Doubao / OpenAI Compatible |
| model | Model | STRING | - | 模型名称（按 provider 动态推荐） |
| baseUrl | Base URL | STRING | - | provider=custom 时显示 |
| apiKey | API Key | STRING | - | 模型 API Key |
| systemPrompt | System Prompt | TEXT | - | 系统指令，支持 `{{ }}` 表达式 |
| userPrompt | User Prompt | TEXT | - | 用户消息模板，`{{ $input.item.xxx }}` |
| temperature | Temperature | NUMBER | 0.7 | 0-2 |
| maxTokens | Max Tokens | NUMBER | 2048 | - |
| responseFormat | Response Format | OPTIONS | text | text / json / structured |
| jsonSchema | JSON Schema | JSON | {} | responseFormat=structured 时显示 |

**Provider 默认模型映射：**

| Provider | 默认模型 | Base URL |
|---|---|---|
| deepseek | deepseek-chat | https://api.deepseek.com/v1 |
| qwen | qwen-plus | https://dashscope.aliyuncs.com/compatible-mode/v1 |
| minimax | MiniMax-Text-01 | https://api.minimax.chat/v1 |
| doubao | (endpoint-id) | https://ark.cn-beijing.volces.com/api/v3 |
| custom | - | 用户填写 |

### 3.2 Tab 2: Tools（工具配置）

| 参数名 | 显示名 | 类型 | 默认值 | 说明 |
|---|---|---|---|---|
| toolMode | Tool Mode | OPTIONS | none | none / auto / manual |
| builtinTools | Built-in Tools | MULTI_SELECT | [] | 从 UNIVERSAL_TOOLS 选择 |
| customTools | Custom Tools | MULTI_SELECT | [] | 从用户自定义工具选择 |
| workflowTools | Workflow Tools | MULTI_SELECT | [] | 选择其他工作流作为工具 |
| mcpServers | MCP Servers | JSON | [] | MCP 服务器配置（未来扩展） |
| maxIterations | Max Iterations | NUMBER | 5 | ReAct 循环最大轮次 |

**Tool Mode 说明：**

- `none`：纯对话，不调用任何工具
- `auto`：LLM 自主决定是否调用工具（Function Calling / ReAct 循环）
- `manual`：强制按配置顺序依次调用所有工具

**内置工具列表（从 UNIVERSAL_TOOLS 选择）：**

web_search, calculator, read_file, write_file, list_files, run_python, http_request, json_parse, text_transform, datetime_util, csv_parse, data_analysis, create_doc, create_spreadsheet, create_presentation, read_doc, translate

### 3.3 Tab 3: Memory（记忆/上下文）

| 参数名 | 显示名 | 类型 | 默认值 | 说明 |
|---|---|---|---|---|
| memoryType | Memory Type | OPTIONS | none | none / window / knowledge / both |
| windowSize | Window Size | NUMBER | 10 | 保留最近 N 轮对话 |
| sessionKey | Session Key | STRING | default | 会话隔离键，支持 `{{ }}` 表达式 |
| knowledgeScope | Knowledge Scope | MULTI_SELECT | [] | 关联的知识库集合 |
| ragTopK | Top K | NUMBER | 5 | 知识检索返回条数 |
| ragThreshold | Threshold | NUMBER | 0.6 | 相似度阈值 |

**Memory Type 说明：**

- `none`：无记忆，每次执行独立
- `window`：对话记忆，SQLite 存储，按 sessionKey 隔离，保留最近 N 轮
- `knowledge`：知识检索，复用 RAG 系统，每次调用前检索相关知识注入 context
- `both`：同时启用对话记忆 + 知识检索

**Display Options（条件显示）：**

- windowSize, sessionKey: 仅在 memoryType = window | both 时显示
- knowledgeScope, ragTopK, ragThreshold: 仅在 memoryType = knowledge | both 时显示

### 3.4 Tab 4: Advanced（高级配置）

| 参数名 | 显示名 | 类型 | 默认值 | 说明 |
|---|---|---|---|---|
| executionMode | Execution Mode | OPTIONS | single | single / react / plan-execute |
| outputMode | Output Mode | OPTIONS | lastMessage | lastMessage / fullHistory / toolResults |
| retryOnError | Retry on Error | BOOLEAN | true | 工具调用失败时 LLM 是否重试 |
| timeout | Timeout (s) | NUMBER | 60 | 单次执行超时 |

**Execution Mode 说明：**

- `single`：单次 prompt → response（最简单，无工具循环）
- `react`：ReAct 循环 —— Thought → Action → Observation → ... → Final Answer
- `plan-execute`：先生成执行计划，再按步骤执行

**Output Mode 说明：**

- `lastMessage`：只输出最终回答 `{ response: "..." }`
- `fullHistory`：输出完整对话历史 `[{ role, content }, ...]`
- `toolResults`：输出工具调用结果 `[{ tool, input, output }, ...]`

---

## 4. 后端执行流程

```
Agent Node Execute(node, inputs, context)
│
├── 1. 构建上下文
│   ├── 渲染 systemPrompt / userPrompt 模板（表达式替换）
│   ├── Memory (window): 从 SQLite 加载历史对话
│   └── Memory (knowledge): 调用 KnowledgeBase.query() 检索相关知识
│
├── 2. 构建工具定义（toolMode != none 时）
│   ├── builtinTools → ToolProvider.get_tools_for_llm(names)
│   ├── customTools → CustomToolManager.get_tool_definitions(ids)
│   └── workflowTools → 包装为 callable（engine.execute 嵌套调用）
│
├── 3. 执行（根据 executionMode）
│   │
│   ├── [single] 单次调用
│   │   └── LLM call(messages, tools?) → response
│   │
│   ├── [react] ReAct 循环
│   │   └── loop (max maxIterations):
│   │       ├── LLM call(messages, tools) → response
│   │       ├── if response has tool_calls:
│   │       │   ├── 执行每个 tool call
│   │       │   ├── 将结果追加到 messages
│   │       │   └── continue loop
│   │       └── else: break (final answer)
│   │
│   └── [plan-execute] 计划执行
│       ├── LLM call("生成执行计划") → plan steps
│       └── for step in plan:
│           ├── LLM call(step + tools) → execute
│           └── 收集结果
│
├── 4. 保存记忆（memoryType 含 window 时）
│   └── 写入 sessionKey 对应的对话记录
│
└── 5. 构建输出（根据 outputMode）
    ├── lastMessage → NodeOutput(items=[{ response: "..." }])
    ├── fullHistory → NodeOutput(items=[{ role, content }, ...])
    └── toolResults → NodeOutput(items=[{ tool, input, output }, ...])
```

---

## 5. 与现有系统的集成

| 现有组件 | Agent 节点如何复用 |
|---|---|
| `core/workflow/nodes/llm_node.py` 的 `_call_openai_compatible()` | Agent 的 Model 层直接复用此函数 |
| `tools/provider.py` UNIVERSAL_TOOLS | builtinTools 直接调用 |
| `tools/custom_tools.py` CustomToolManager | customTools 查询并转为 function 定义 |
| `knowledge/rag.py` KnowledgeBase | knowledge memory 调用 `kb.query()` |
| `memory/store.py` MemoryStore | window memory 存储对话历史 |
| `core/workflow/engine.py` WorkflowEngine | workflowTools 通过 `engine.execute()` 嵌套 |
| `core/workflow/expression.py` | prompt 模板中 `{{ }}` 表达式解析 |

---

## 6. 多模态支持

多模态是 LLM 的能力，不是 Agent 架构的责任。支持方式：

1. **Model 层扩展**：`_call_openai_compatible()` 的 messages 支持 `image_url` / `audio` 类型 content
2. **数据流**：上游节点（HTTP Request / 文档读取）传递素材 URL 或 base64
3. **Prompt 模板**：`{{ $input.item.imageUrl }}` 自动识别为图片类型注入

支持多模态的 Provider：Qwen-VL、GPT-4o、Gemini。Agent 节点在 provider 支持时自动启用，无需额外配置。

---

## 7. 画布视觉呈现

```
┌──────────────────────────┐
│  🤖  AI Agent            │  ← header（紫色 #8B5CF6）
│──────────────────────────│
│  DeepSeek · react        │  ← subtitle: provider + executionMode
│  3 tools · knowledge     │  ← 工具数 + 记忆类型
│──────────────────────────│
│  ✅ 1 items · 2.3s       │  ← 执行后显示
└──────────────────────────┘
```

节点图标：`Bot`（lucide-react，已有）
节点颜色：`#8B5CF6`（紫色，区别于现有 AI 节点的 `#F472B6`）
节点分组：`ai`（与现有 LLM 节点同组）

---

## 8. 典型业务场景

### 场景 1: 智能客服

```
Webhook 触发（接收用户消息）
    ↓
🤖 AI Agent
   Model: Qwen-Plus
   Tools: web_search, 工单查询API（custom tool）
   Memory: both（对话记忆 + 产品知识库）
   Mode: react
    ↓
企业微信 通知（回复消息）
```

### 场景 2: 定时数据分析

```
Schedule 触发（每日 9:00）
    ↓
SQL Database（查询昨日数据）
    ↓
🤖 AI Agent
   Model: DeepSeek
   Tools: data_analysis, create_spreadsheet
   Memory: none
   Mode: react
   Output: toolResults
    ↓
飞书 通知（发送分析报告）
```

### 场景 3: 素材内容审核

```
Webhook 触发（接收素材 URL）
    ↓
HTTP Request（获取素材内容）
    ↓
🤖 AI Agent
   Model: Qwen-VL（多模态）
   Tools: none
   Memory: knowledge（审核规则库）
   Mode: single
   Response: structured → { result, reason, category }
    ↓
IF 分支
   ├── 合规 → HTTP Request（标记通过）
   └── 违规 → Approval（人工复核）
```

### 场景 4: 智能工单分派

```
Webhook 触发（新工单创建）
    ↓
🤖 AI Agent
   Model: DeepSeek
   Tools: none
   Memory: knowledge（历史工单处理方案）
   Mode: single
   Response: structured → { priority, category, assignee, suggestion }
    ↓
HTTP Request（更新工单字段）
    ↓
钉钉 通知（通知处理人）
```

---

## 9. 不做的事情（当前阶段边界）

| 不做 | 原因 |
|---|---|
| 多 Agent 协作 | 复杂度高，场景不明确，单 Agent + 工作流编排已覆盖绝大多数需求 |
| 实时流式对话 | 工作流是批处理模式，流式对话应在 Chat 页面实现 |
| 自主无限运行 | 有 maxIterations + timeout 硬限制，避免成本失控 |
| Agent 子节点连线 | UI 复杂度过高，Tab 配置方式足够灵活 |

---

## 10. 文件结构（预计）

```
core/workflow/nodes/
  agent_node.py          — AI Agent 节点主类 + 执行引擎
  agent_memory.py        — 对话记忆管理（SQLite 读写）
  agent_tools.py         — 工具注册、定义构建、执行分发

前端无需新增文件 — Agent 节点通过现有 PropertyPanel 渲染参数，
Tab 分组通过 NodeProperty 的 group 字段实现。
```

---

## 11. 开发阶段划分

### Phase 1: 核心骨架（Model + 单次执行）
- `agent_node.py` 基础类 + NodeTypeDescription（所有参数声明）
- Model Tab: provider 选择 + LLM 调用（复用 `_call_openai_compatible`）
- executionMode=single 的完整流程
- 前端节点注册 + 参数面板渲染

### Phase 2: 工具系统（ReAct 循环）
- `agent_tools.py` 工具定义构建（builtin + custom + workflow）
- executionMode=react 的 ReAct 循环实现
- Function Calling 消息协议适配
- maxIterations + retryOnError 逻辑

### Phase 3: 记忆系统
- `agent_memory.py` 对话记忆（SQLite，按 sessionKey 隔离）
- memoryType=window 的读写流程
- memoryType=knowledge 的 RAG 集成
- memoryType=both 的组合逻辑

### Phase 4: 高级功能
- executionMode=plan-execute 实现
- responseFormat=structured（JSON Schema 约束输出）
- outputMode 的三种输出格式
- 多模态 message 构建（image_url 支持）
- workflowTools（嵌套工作流执行）
