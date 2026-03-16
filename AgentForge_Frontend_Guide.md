# AgentForge V3 — 前端开发指南（Claude Code 版）

## 给 Claude Code 的前端总纲

> 这是 AgentForge 多智能体协作引擎的 Web 前端，技术栈为 React 18 + TypeScript + Tailwind CSS + Vite。
> 后端 API 已经就绪，前端通过 REST API + WebSocket 与 AgentForge Engine 通信。
> 设计原则：业务人员友好、开箱即用、操作直觉化、信息密度适中。

---

# 一、设计哲学：与 OpenClaw 的核心差异

OpenClaw 的前端问题（我们必须避免）：
1. **极客导向**：Terminal UI 为主，Web UI 是附属品，非技术用户无法使用
2. **配置地狱**：JSON 配置文件、CLI 命令、环境变量，上手门槛极高
3. **缺乏业务引导**：用户不知道"接下来该做什么"，只有一个空白聊天框
4. **信息不透明**：Token 消耗不可见、任务状态不清楚、Agent 在做什么不知道
5. **单 Agent 视角**：没有多 Agent 协作的可视化，无法看到团队协作全貌

AgentForge 前端设计原则：
1. **业务人员能直接用** — 零 CLI，所有操作在 Web 完成
2. **行业模板即开箱** — 选择行业后，Agent 团队自动就位，不需要配置
3. **对话为核心，配置为辅助** — 80% 场景通过对话完成，高级配置藏在设置里
4. **全程透明可控** — Token 消耗实时可见、任务进度实时追踪、关键决策人工审批
5. **多 Agent 可视化** — 能看到谁在做什么、谁在等谁、整体进度如何

---

# 二、技术选型

```
框架: React 18 + TypeScript
构建: Vite 5
样式: Tailwind CSS 4
状态管理: Zustand（轻量，比 Redux 简单）
路由: React Router v6
HTTP 请求: Axios
WebSocket: 原生 WebSocket + 自动重连封装
图表: Recharts（轻量图表库）
图标: Lucide React
通知: React Hot Toast
Markdown 渲染: react-markdown + remark-gfm
代码高亮: Prism.js
日期: dayjs
动画: Framer Motion
```

---

# 三、设计风格

## 视觉定调：「商务智能感」

不走 OpenClaw 的极客/终端风格，也不走花哨的渐变泡泡风。
走**沉稳专业 + 精致细节**的路线，让企业客户觉得"这是一个正经的商业工具"。

## 色彩体系

```css
/* 主色调：深蓝灰——专业、可信赖 */
--color-primary: #1E3A5F;       /* 主色：深海蓝 */
--color-primary-light: #2D5F8A; /* 主色浅 */
--color-primary-dark: #0F2440;  /* 主色深 */

/* 功能色 */
--color-accent: #4ECDC4;        /* 强调色：科技青——活力、智能感 */
--color-accent-light: #7EDDD6;
--color-success: #2ECC71;       /* 成功绿 */
--color-warning: #F39C12;       /* 警告橙 */
--color-danger: #E74C3C;        /* 危险红 */
--color-info: #3498DB;          /* 信息蓝 */

/* 中性色 */
--color-bg: #F8FAFB;            /* 页面背景：极淡灰蓝 */
--color-surface: #FFFFFF;       /* 卡片/面板背景 */
--color-surface-hover: #F1F5F9;
--color-border: #E2E8F0;        /* 边框 */
--color-text: #1A202C;          /* 主文字 */
--color-text-secondary: #64748B;/* 次要文字 */
--color-text-muted: #94A3B8;    /* 弱化文字 */

/* Agent 身份色（每个 Agent 有独特颜色标识） */
--agent-ceo: #8B5CF6;           /* 紫色 */
--agent-analyst: #3B82F6;       /* 蓝色 */
--agent-content: #EC4899;       /* 粉色 */
--agent-developer: #10B981;     /* 绿色 */
--agent-cs: #F59E0B;            /* 橙色 */
--agent-pm: #6366F1;            /* 靛蓝 */
--agent-ops: #14B8A6;           /* 青色 */
--agent-marketing: #F43F5E;     /* 玫红 */
```

## 字体

```css
/* 标题字体：思源黑体（中文专业）+ DM Sans（英文现代） */
--font-heading: 'DM Sans', 'Noto Sans SC', system-ui, sans-serif;
/* 正文字体 */
--font-body: 'DM Sans', 'Noto Sans SC', system-ui, sans-serif;
/* 代码字体 */
--font-mono: 'JetBrains Mono', 'Fira Code', monospace;
```

Google Fonts CDN:
```html
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Noto+Sans+SC:wght@400;500;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
```

## 圆角与阴影

```css
--radius-sm: 6px;
--radius-md: 10px;
--radius-lg: 16px;
--radius-full: 9999px;

/* 微妙的阴影层次 */
--shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.05);
--shadow-md: 0 4px 12px rgba(0, 0, 0, 0.08);
--shadow-lg: 0 12px 32px rgba(0, 0, 0, 0.12);
--shadow-glow: 0 0 20px rgba(78, 205, 196, 0.15); /* 强调色辉光 */
```

---

# 四、页面结构与路由

```
/                          → 重定向到 /chat
/onboarding                → 首次使用引导（选行业、配置 API Key）
/chat                      → 主对话界面（核心页面）
/chat/:mission_id          → 特定任务的对话上下文
/team                      → Agent 团队总览
/team/:agent_id            → 单个 Agent 详情与配置
/missions                  → 任务历史列表
/missions/:mission_id      → 任务详情与追踪链
/dashboard                 → 数据仪表盘（Token/成本/效率）
/knowledge                 → 知识库管理
/workflows                 → 工作流模板管理
/heartbeats                → 定时任务管理
/approvals                 → 待审批队列
/settings                  → 系统设置
/settings/profile          → 行业 Profile 管理
/settings/llm              → 模型配置
/settings/channels         → 通讯渠道配置（飞书/企微）
/settings/guardrails       → 护栏规则配置
```

---

# 五、整体布局

```
┌──────────────────────────────────────────────────────────────┐
│  顶部栏 (56px)                                                │
│  [Logo] AgentForge    [行业:跨境电商▾]  [🔔2] [Token:$0.12] [⚙️] │
├────────────┬─────────────────────────────────────────────────┤
│            │                                                  │
│  侧边导航   │              主内容区                              │
│  (220px)   │                                                  │
│            │                                                  │
│  💬 对话    │                                                  │
│  👥 团队    │                                                  │
│  📋 任务    │                                                  │
│  📊 仪表盘  │                                                  │
│  📚 知识库  │                                                  │
│  ⚡ 工作流  │                                                  │
│  ⏰ 定时任务 │                                                  │
│  ✅ 待审批  │         （各页面内容）                               │
│            │                                                  │
│  ─────── │                                                  │
│  ⚙️ 设置   │                                                  │
│            │                                                  │
├────────────┴─────────────────────────────────────────────────┤
│  状态栏: ● Engine Running  │  Agents: 8/8 Ready  │  WS: Connected │
└──────────────────────────────────────────────────────────────┘
```

侧边导航：
- 可折叠（折叠后只显示图标，宽度 64px）
- 移动端默认收起，汉堡菜单呼出
- 待审批项有红色角标数字
- 当前页面高亮

顶部栏：
- 左：Logo + 产品名
- 中：当前行业 Profile 下拉切换
- 右：通知铃铛（有未读红点）+ 今日 Token 消耗 + 设置齿轮

状态栏（底部，可选显示）：
- Engine 运行状态
- Agent 就绪数量
- WebSocket 连接状态

---

# 六、核心页面详细设计

## 页面1：首次引导 /onboarding

三步引导，每步一屏，大字少选项：

**Step 1/3：选择你的行业**
四个大卡片：互联网产品 / 跨境电商 / 房产租赁 / 教育培训
每个卡片包含：行业图标 + 名称 + "包含X个Agent，Y个工作流" + 简短描述
点击选中后高亮

**Step 2/3：配置 AI 模型**
简化为两种模式：
- 🟢 快速模式：只填一个 Anthropic API Key，系统自动配好所有模型路由
- 🔧 高级模式：分别配置 Anthropic / DeepSeek / Qwen 的 Key

输入框即时验证（调 API 检查 Key 是否有效，显示 ✓ 或 ✗）

**Step 3/3：认识你的团队**
显示所选行业的 Agent 团队阵容：
每个 Agent 一个头像卡片（彩色圆形首字母 + 名称 + 一句话描述）
底部："你的AI团队已就绪！" + [开始使用] 大按钮

完成后跳转到 /chat

---

## 页面2：主对话界面 /chat（最核心的页面）

这是用户 80% 时间停留的页面，必须极致好用。

### 布局：三栏

```
┌──────────────────────────────────────────────────────────────┐
│  对话列表(260px)  │     对话主区域          │  上下文面板(320px)  │
│                  │                        │   (可折叠)         │
│  🔍 搜索         │  ┌────────────────┐   │                   │
│                  │  │ Agent消息气泡    │   │  当前参与Agent     │
│  📌 进行中       │  │ (带Agent头像)   │   │  ├ CEO ● 空闲     │
│  ├ 新品文案任务   │  │                │   │  ├ Analyst ◉ 执行中│
│  ├ 竞品分析      │  │ 用户消息气泡    │   │  └ Content ● 空闲  │
│                  │  │                │   │                   │
│  📁 历史        │  │ [任务进度条]    │   │  任务进度          │
│  ├ 昨天(3)      │  │ Step 2/4       │   │  ██████░░ 2/4     │
│  ├ 本周(12)     │  │ Token: 1,234   │   │                   │
│  └ 更早         │  │                │   │  Token消耗         │
│                  │  └────────────────┘   │  本次: 1,234      │
│                  │                        │  今日: 12,456     │
│                  │  ┌────────────────┐   │                   │
│                  │  │ 输入区域        │   │  [Blackboard]     │
│                  │  │ [@Agent ▾]     │   │  市场分析: ✅完成   │
│                  │  │ [输入框.......] │   │  竞品报告: ◉进行中 │
│                  │  │ [📎] [🎯] [➤] │   │  文案草稿: ○待开始  │
│                  │  └────────────────┘   │                   │
└──────────────────────────────────────────────────────────────┘
```

### 对话列表（左栏）

- 按状态分组：进行中（置顶）/ 今天 / 本周 / 更早
- 每个对话条目：任务标题 + 最后消息预览 + 时间 + 状态标签（执行中/已完成/待审批）
- 搜索框支持模糊搜索任务内容
- 新建对话按钮 [+ 新对话] 在顶部

### 对话主区域（中间）

**消息气泡设计**：

用户消息：
- 靠右对齐，浅蓝背景 (#EFF6FF)，圆角
- 用户头像（右侧）

Agent消息：
- 靠左对齐，白色背景，左侧带 Agent 身份色条（4px 竖线）
- Agent 头像（左侧，彩色圆形 + 首字母）
- Agent 名称 + 角色标签
- 消息内容（支持 Markdown 渲染）
- 底部小字：模型名 + Token数 + 耗时

系统消息（任务路由、状态变更等）：
- 居中，灰色小字，带分割线
- 例如："── 任务已分配给 Analyst 和 Content 协作完成 ──"

**审批卡片**（关键差异化）：
当 Agent 需要人工审批时，对话流中插入审批卡片：
```
┌─────────────────────────────────────────┐
│ ⚠️ 需要你的确认                          │
│                                          │
│ Content 建议将产品定价调整为 $29.99       │
│                                          │
│ 理由：竞品平均价格 $34.99，定价 $29.99    │
│ 可以获得价格优势同时保持 35% 毛利率        │
│                                          │
│ [✅ 同意]  [✏️ 修改后同意]  [❌ 拒绝]     │
└─────────────────────────────────────────┘
```

**任务进度条**（对话区顶部固定）：
当有多步骤任务在执行时，顶部显示：
- 任务名称
- 步骤进度条（Step 2/4: Analyst 分析竞品数据）
- 当前 Token 消耗
- [查看详情] 链接到任务追踪

**输入区域**：

- 左侧 [@] 按钮：点击弹出 Agent 选择器（带搜索），可以指定和某个 Agent 对话
- 中间：多行输入框，支持 Shift+Enter 换行，Enter 发送
- 右侧按钮：📎 附件（上传文件给知识库）/ 🎯 快捷指令 / ➤ 发送

**快捷指令面板**（点击 🎯 弹出）：
根据当前行业 Profile 显示常用操作：
- 写产品文案
- 分析竞品
- 生成数据日报
- 处理客诉
- 新品选品
- 自定义...

点击后自动填入对应的任务指令模板，用户补充具体信息后发送。

### 上下文面板（右栏，可折叠）

**折叠按钮**：在分割线上，点击收起/展开右栏

**内容分 Tab**：
- 📋 任务：当前任务的 Agent 参与情况、进度、Blackboard 状态
- 💰 消耗：本次/今日 Token 消耗明细
- 🧠 记忆：当前 Agent 的相关记忆条目
- 📎 文件：对话中涉及的文件/输出物

---

## 页面3：Agent 团队总览 /team

### 团队阵容视图

```
┌──────────────────────────────────────────────────────────────┐
│  跨境电商 AI 团队                              [编辑团队] [+添加] │
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │ 🏢 管理组                                           │    │
│  │ ┌──────────┐                                        │    │
│  │ │ 🟣 CEO   │  战略决策、审核确认、跨组协调              │    │
│  │ │ ● 空闲   │  今日任务: 3  Token: 456                │    │
│  │ └──────────┘                                        │    │
│  └─────────────────────────────────────────────────────┘    │
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │ 📦 运营组                                           │    │
│  │ ┌──────────┐  ┌──────────┐  ┌──────────┐           │    │
│  │ │ 🔵 选品   │  │ 🟢 Listing│  │ 🟡 客服  │           │    │
│  │ │ ◉ 执行中  │  │ ● 空闲   │  │ ● 空闲   │           │    │
│  │ │ 任务:5    │  │ 任务:8   │  │ 任务:12  │           │    │
│  │ └──────────┘  └──────────┘  └──────────┘           │    │
│  └─────────────────────────────────────────────────────┘    │
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │ 📈 增长组                                           │    │
│  │ ┌──────────┐  ┌──────────┐  ┌──────────┐           │    │
│  │ │ 🔴 广告   │  │ 🩷 文案  │  │ 🔵 分析  │           │    │
│  │ │ ● 空闲   │  │ ◉ 执行中 │  │ ● 空闲   │           │    │
│  │ └──────────┘  └──────────┘  └──────────┘           │    │
│  └─────────────────────────────────────────────────────┘    │
└──────────────────────────────────────────────────────────────┘
```

每个 Agent 卡片：
- 彩色头像（圆形，首字母）
- Agent 名称 + 状态指示灯（空闲/执行中/等待审批）
- 今日任务数 + Token 消耗
- 点击进入 Agent 详情页

按小队（Squad）分组显示，小队名称作为分组标题。

### Agent 详情页 /team/:agent_id

Tab 式布局：

**Tab 1 - 概览**：
- Agent 头像大图 + 名称 + 角色描述（soul_core）
- 状态：当前是否在执行任务
- 能力标签：可使用的工具列表
- 所属小队 + 可协作的 Agent 列表
- 今日/本周统计：任务完成数、Token消耗、平均质量评分

**Tab 2 - 任务历史**：
- 按时间倒序列出该 Agent 参与的所有任务
- 每条：任务名称 + 完成状态 + 质量评分 + Token消耗 + 时间

**Tab 3 - 记忆**：
- 显示该 Agent 的长期记忆条目
- 支持搜索、手动删除
- 显示重要度和衰减权重

**Tab 4 - 配置**（高级，折叠显示）：
- Soul 编辑（分三层：core / interface / full）
- 模型偏好
- 记忆参数
- 工具权限

---

## 页面4：数据仪表盘 /dashboard

四行布局：

**第一行：关键指标卡片**（4个）
- 今日 Token 消耗（数字 + 与昨日对比百分比）
- 今日成本（美元 + 与昨日对比）
- 今日任务完成数
- 平均质量评分

**第二行：图表**（2个并排）
- 左：Token 消耗趋势（折线图，最近 7/30 天切换）
- 右：模型使用分布（饼图/环形图：Haiku / Sonnet / Opus / DeepSeek 占比）

**第三行：图表**（2个并排）
- 左：Agent 消耗排行（横向柱状图，按 Token 消耗排序）
- 右：Quality Gate 统计（通过 / 重试 / 重规划 / 终止 的比例）

**第四行：省钱统计**（高亮卡片）
- 标题："AgentForge 为你节省了..."
- 对比数据：全量加载方式预估消耗 vs 实际消耗
- 节省百分比（大字，醒目的绿色）
- 节省金额

---

## 页面5：任务历史与追踪 /missions

### 任务列表

表格视图：
| 任务 | 模式 | Agent | 状态 | 质量分 | Token | 成本 | 耗时 | 时间 |
|------|------|-------|------|--------|-------|------|------|------|
| 新品文案-蓝牙耳机 | Squad | Content+Analyst | ✅完成 | 8.2 | 2,345 | $0.03 | 45s | 10:23 |

支持筛选：日期范围 / 状态 / Agent / 模式
支持搜索任务内容

### 任务详情 /missions/:mission_id

**Mission Trace 可视化**（核心差异化功能）：

时间线视图，每一步展示：
```
● Step 1: Router 解析任务           0.2s   120 tok   Haiku
│
● Step 2: Planner 制定计划          1.8s   890 tok   Sonnet
│  ├ 计划：4步完成，分配 Analyst → Content → CEO
│
● Step 3: Analyst 市场分析          3.2s   1,200 tok  Sonnet
│  ├ Quality Gate: 7.5分 ✅通过
│  ├ 输出：市场分析报告（点击展开）
│
● Step 4: Content 文案撰写          2.8s   980 tok   Sonnet
│  ├ Quality Gate: 5.2分 ❌未通过
│  ├ 反馈：缺少SEO关键词
│
● Step 4 (重试): Content 修改文案    2.1s   750 tok   Sonnet
│  ├ Quality Gate: 8.1分 ✅通过
│  ├ 输出：产品文案最终版（点击展开）
│
● Step 5: CEO 审核确认              1.5s   450 tok   Haiku
│  ├ 输出：已确认，建议微调标题
│
✅ 任务完成  总计: 11.6s  4,390 tok  $0.06
```

每个节点可展开查看：完整输入、完整输出、模型选择原因、上下文级别。

---

## 页面6：知识库管理 /knowledge

```
┌──────────────────────────────────────────────────────────────┐
│  📚 知识库                                    [上传文档] [刷新] │
│                                                              │
│  行业知识（Profile自带）                                      │
│  ├ 📄 跨境电商运营指南.md          12KB   128 chunks   ✅已索引 │
│  ├ 📄 Amazon Listing最佳实践.pdf   45KB   234 chunks   ✅已索引 │
│  └ 📄 SEO关键词策略.txt           8KB    67 chunks    ✅已索引 │
│                                                              │
│  自定义知识                                                   │
│  ├ 📄 我的产品目录.xlsx           23KB   89 chunks    ✅已索引 │
│  ├ 📄 竞品分析报告-Q4.pdf        120KB   456 chunks   ✅已索引 │
│  └ 📄 客服话术模板.docx           15KB   45 chunks    ◉索引中 │
│                                                              │
│  总计：6 个文档 / 1,019 个知识片段 / 最后更新：2分钟前         │
└──────────────────────────────────────────────────────────────┘
```

上传支持：拖拽上传 + 点击选择，支持 PDF/DOCX/TXT/MD/CSV
每个文档显示：文件名、大小、分块数、索引状态
操作：删除、重新索引

---

## 页面7：工作流管理 /workflows

卡片式展示所有预定义工作流：

```
┌──────────────┐  ┌──────────────┐  ┌──────────────┐
│ 📦 新品上架   │  │ 📢 广告投放   │  │ 🛠 客诉处理  │
│              │  │              │  │              │
│ 触发词:       │  │ 触发词:       │  │ 触发词:       │
│ 上架/新品/上新 │  │ 广告/投放/推广 │  │ 投诉/退款/差评 │
│              │  │              │  │              │
│ 步骤: 4步     │  │ 步骤: 3步     │  │ 步骤: 3步    │
│ Agent: 3个    │  │ Agent: 2个    │  │ Agent: 2个   │
│ 执行: 23次    │  │ 执行: 15次    │  │ 执行: 45次   │
│              │  │              │  │              │
│ [查看] [编辑] │  │ [查看] [编辑] │  │ [查看] [编辑] │
└──────────────┘  └──────────────┘  └──────────────┘
```

点击[查看]展开流程图（简单的步骤流可视化）：
Step1(选品) → Step2(分析) → Step3(文案) → Step4(CEO审核)

---

## 页面8：定时任务 /heartbeats

表格 + 开关：

| 任务名 | 触发方式 | 频率 | Agent | 上次执行 | 下次执行 | 状态 |
|-------|---------|------|-------|---------|---------|------|
| 🕐 竞品价格监控 | Cron | 每2小时 | Analyst | 14:00 ✅ | 16:00 | 🟢开启 |
| 📊 数据日报 | Cron | 每天17:00 | Analyst+Content | 昨天17:00 ✅ | 今天17:00 | 🟢开启 |
| 📦 库存预警 | 条件 | 库存<50时 | Logistics | 今天09:23 ⚠️ | -- | 🟢开启 |

每行右侧有开关（启用/禁用）和 [立即执行] 按钮。

---

## 页面9：待审批队列 /approvals

时间倒序，每条审批是一个卡片：

```
┌─────────────────────────────────────────────────────────────┐
│ ⚠️ Content 请求确认定价调整                    2分钟前  待审批  │
│                                                             │
│ 任务：新品上架 - 蓝牙耳机 Pro Max                             │
│ 建议：将定价从 $39.99 调整为 $29.99                           │
│ 理由：竞品均价 $34.99，低价策略可快速获取前期评价...             │
│                                                             │
│ [查看完整分析]    [✅ 同意]  [✏️ 修改]  [❌ 拒绝]              │
└─────────────────────────────────────────────────────────────┘
```

已处理的审批灰色显示，可筛选：全部/待审批/已通过/已拒绝

---

## 页面10：设置 /settings

左侧 Tab 导航，右侧设置面板。

**Tab: 行业 Profile**
- 当前 Profile 信息
- 切换 Profile 按钮
- 导入/导出 Profile

**Tab: 模型配置**
- API Key 管理（显示为 ****，可编辑）
- 模型路由规则（简单/标准/复杂任务分别用什么模型）
- 预算限制（日上限、告警阈值）
- 降级策略

**Tab: 通讯渠道**
- 飞书：App ID / App Secret + 连接状态 + 测试按钮
- 企业微信：Corp ID / Agent ID / Secret + 连接状态 + 测试按钮
- API：API Key + 端口

**Tab: 护栏规则**
- 预算护栏：日限额、阈值
- 输出护栏：敏感词列表（可编辑）
- 审批触发词：关键词列表（可编辑）
- PII 脱敏：开关

---

# 七、WebSocket 实时通信设计

前端通过 WebSocket 连接到 AgentForge Gateway，接收实时事件：

```typescript
// WebSocket 消息类型
type WSMessage =
  | { type: 'agent_message'; data: { agent_id: string; content: string; model: string; tokens: number } }
  | { type: 'mission_progress'; data: { mission_id: string; step: number; total: number; current_agent: string } }
  | { type: 'approval_required'; data: { id: string; agent_id: string; summary: string; options: string[] } }
  | { type: 'token_update'; data: { daily_total: number; mission_total: number } }
  | { type: 'agent_status'; data: { agent_id: string; status: 'idle' | 'executing' | 'waiting' } }
  | { type: 'mission_complete'; data: { mission_id: string; result: MissionResult } }
  | { type: 'heartbeat_result'; data: { name: string; status: string; summary: string } }
  | { type: 'quality_gate'; data: { step_id: string; score: number; decision: string } }
  | { type: 'blackboard_update'; data: { mission_id: string; key: string; value: string; author: string } }
  | { type: 'error'; data: { message: string; code: string } }
```

---

# 八、REST API 接口

前端调用后端的 REST API：

```
# 对话与任务
POST   /api/v1/chat                    发送消息（自动路由）
POST   /api/v1/mission                 创建任务
GET    /api/v1/missions                获取任务列表（分页）
GET    /api/v1/missions/:id            获取任务详情 + trace
POST   /api/v1/missions/:id/abort      终止任务

# Agent
GET    /api/v1/agents                  获取所有 Agent 列表
GET    /api/v1/agents/:id              获取 Agent 详情
PUT    /api/v1/agents/:id              更新 Agent 配置
GET    /api/v1/agents/:id/memories     获取 Agent 记忆
DELETE /api/v1/agents/:id/memories     清除 Agent 记忆

# 团队
GET    /api/v1/squads                  获取小队列表
GET    /api/v1/squads/:id              获取小队详情

# 知识库
GET    /api/v1/knowledge               获取知识库文件列表
POST   /api/v1/knowledge/upload        上传文档
DELETE /api/v1/knowledge/:id           删除文档
POST   /api/v1/knowledge/:id/reindex   重新索引

# 工作流
GET    /api/v1/workflows               获取工作流列表
GET    /api/v1/workflows/:id           获取工作流详情

# 定时任务
GET    /api/v1/heartbeats              获取定时任务列表
PUT    /api/v1/heartbeats/:id          更新（启用/禁用）
POST   /api/v1/heartbeats/:id/run      立即执行

# 审批
GET    /api/v1/approvals               获取审批列表（筛选：pending/approved/rejected）
POST   /api/v1/approvals/:id           处理审批（approve/reject/modify）

# 统计
GET    /api/v1/stats/today             今日统计
GET    /api/v1/stats/trend             趋势数据（参数：days=7/30）
GET    /api/v1/stats/agents            Agent 消耗排行
GET    /api/v1/stats/models            模型分布
GET    /api/v1/stats/quality           质量门控统计
GET    /api/v1/stats/savings           节省统计

# 设置
GET    /api/v1/config                  获取当前配置
PUT    /api/v1/config                  更新配置
GET    /api/v1/config/profiles         获取可用 Profile 列表
POST   /api/v1/config/profile/switch   切换 Profile
POST   /api/v1/config/test-key         测试 API Key 有效性
GET    /api/v1/health                  健康检查
```

---

# 九、前端目录结构

```
frontend/
├── index.html
├── package.json
├── tsconfig.json
├── vite.config.ts
├── tailwind.config.ts
├── postcss.config.js
│
├── public/
│   ├── favicon.svg
│   └── logo.svg
│
├── src/
│   ├── main.tsx                      # 入口
│   ├── App.tsx                       # 根组件 + 路由
│   ├── index.css                     # Tailwind + 全局样式 + CSS变量
│   │
│   ├── api/                          # API 层
│   │   ├── client.ts                 # Axios 实例配置
│   │   ├── ws.ts                     # WebSocket 客户端（自动重连）
│   │   ├── agents.ts                 # Agent API
│   │   ├── missions.ts               # Mission API
│   │   ├── chat.ts                   # Chat API
│   │   ├── knowledge.ts              # 知识库 API
│   │   ├── stats.ts                  # 统计 API
│   │   ├── approvals.ts              # 审批 API
│   │   ├── heartbeats.ts             # 定时任务 API
│   │   └── config.ts                 # 配置 API
│   │
│   ├── stores/                       # Zustand 状态管理
│   │   ├── useAuthStore.ts
│   │   ├── useChatStore.ts           # 对话状态
│   │   ├── useAgentStore.ts          # Agent 状态
│   │   ├── useMissionStore.ts        # 任务状态
│   │   ├── useApprovalStore.ts       # 审批状态
│   │   ├── useStatsStore.ts          # 统计数据
│   │   └── useConfigStore.ts         # 配置状态
│   │
│   ├── hooks/                        # 自定义 Hooks
│   │   ├── useWebSocket.ts           # WebSocket 连接管理
│   │   ├── useTokenTracker.ts        # Token 实时追踪
│   │   └── useApprovalNotify.ts      # 审批通知
│   │
│   ├── layouts/                      # 布局
│   │   ├── MainLayout.tsx            # 主布局（侧边栏+顶栏+内容区）
│   │   ├── Sidebar.tsx
│   │   ├── TopBar.tsx
│   │   └── StatusBar.tsx
│   │
│   ├── pages/                        # 页面
│   │   ├── Onboarding/
│   │   │   ├── index.tsx
│   │   │   ├── StepIndustry.tsx
│   │   │   ├── StepApiKeys.tsx
│   │   │   └── StepTeamIntro.tsx
│   │   │
│   │   ├── Chat/
│   │   │   ├── index.tsx             # 三栏布局主页面
│   │   │   ├── ChatList.tsx          # 对话列表（左栏）
│   │   │   ├── ChatMain.tsx          # 对话主区域（中间）
│   │   │   ├── ChatContext.tsx        # 上下文面板（右栏）
│   │   │   ├── MessageBubble.tsx     # 消息气泡
│   │   │   ├── ApprovalCard.tsx      # 审批卡片
│   │   │   ├── MissionProgress.tsx   # 任务进度条
│   │   │   ├── ChatInput.tsx         # 输入区域
│   │   │   ├── AgentPicker.tsx       # @Agent 选择器
│   │   │   └── QuickCommands.tsx     # 快捷指令面板
│   │   │
│   │   ├── Team/
│   │   │   ├── index.tsx             # 团队总览
│   │   │   ├── AgentCard.tsx         # Agent 卡片
│   │   │   ├── SquadGroup.tsx        # 小队分组
│   │   │   └── AgentDetail.tsx       # Agent 详情页
│   │   │
│   │   ├── Dashboard/
│   │   │   ├── index.tsx
│   │   │   ├── StatCard.tsx          # 指标卡片
│   │   │   ├── TokenTrend.tsx        # Token 趋势图
│   │   │   ├── ModelDistribution.tsx # 模型分布图
│   │   │   ├── AgentRanking.tsx      # Agent 排行
│   │   │   ├── QualityStats.tsx      # 质量统计
│   │   │   └── SavingsCard.tsx       # 节省统计
│   │   │
│   │   ├── Missions/
│   │   │   ├── index.tsx             # 任务列表
│   │   │   ├── MissionTable.tsx
│   │   │   ├── MissionDetail.tsx     # 任务详情
│   │   │   └── MissionTrace.tsx      # Mission Trace 可视化
│   │   │
│   │   ├── Knowledge/
│   │   │   ├── index.tsx
│   │   │   ├── FileList.tsx
│   │   │   └── UploadZone.tsx
│   │   │
│   │   ├── Workflows/
│   │   │   ├── index.tsx
│   │   │   ├── WorkflowCard.tsx
│   │   │   └── WorkflowDetail.tsx
│   │   │
│   │   ├── Heartbeats/
│   │   │   ├── index.tsx
│   │   │   └── HeartbeatTable.tsx
│   │   │
│   │   ├── Approvals/
│   │   │   ├── index.tsx
│   │   │   └── ApprovalItem.tsx
│   │   │
│   │   └── Settings/
│   │       ├── index.tsx
│   │       ├── ProfileSettings.tsx
│   │       ├── LLMSettings.tsx
│   │       ├── ChannelSettings.tsx
│   │       └── GuardrailSettings.tsx
│   │
│   ├── components/                   # 通用组件
│   │   ├── AgentAvatar.tsx           # Agent 头像（彩色圆形+首字母）
│   │   ├── StatusBadge.tsx           # 状态标签
│   │   ├── TokenDisplay.tsx          # Token 显示组件
│   │   ├── MarkdownRenderer.tsx      # Markdown 渲染
│   │   ├── EmptyState.tsx            # 空状态占位
│   │   ├── LoadingSpinner.tsx        # 加载动画
│   │   ├── ConfirmDialog.tsx         # 确认对话框
│   │   ├── SearchInput.tsx           # 搜索输入框
│   │   ├── DataTable.tsx             # 通用数据表格
│   │   └── PageHeader.tsx            # 页面标题
│   │
│   ├── types/                        # TypeScript 类型定义
│   │   ├── agent.ts
│   │   ├── mission.ts
│   │   ├── chat.ts
│   │   ├── knowledge.ts
│   │   ├── stats.ts
│   │   └── config.ts
│   │
│   └── utils/                        # 工具函数
│       ├── formatToken.ts            # Token数格式化
│       ├── formatCost.ts             # 成本格式化
│       ├── formatTime.ts             # 时间格式化
│       └── agentColors.ts            # Agent 颜色映射
```

---

# 十、开发顺序

请严格按以下顺序开发：

## 步骤1：项目初始化
```
创建 Vite + React + TypeScript 项目
安装所有依赖包
配置 Tailwind CSS（含自定义色彩、字体、阴影）
配置 index.css（CSS 变量）
配置 vite.config.ts（API 代理到后端）
创建基础路由结构（所有页面占位）
验证：npm run dev 能启动
```

## 步骤2：布局框架
```
MainLayout + Sidebar + TopBar + StatusBar
侧边栏导航（含路由切换、折叠功能、角标）
顶部栏（Profile下拉、Token显示、通知铃铛）
响应式适配（移动端侧边栏收起）
验证：所有页面路由可切换，布局正确
```

## 步骤3：API 层 + WebSocket + Store
```
Axios 实例（baseURL、interceptor、错误处理）
WebSocket 客户端（自动重连、心跳、消息分发）
所有 Zustand Store（初始状态 + actions）
TypeScript 类型定义
注意：此阶段 API 尚未完全就绪时，先用 Mock 数据
验证：Store 状态管理正常，WebSocket 连接/断开/重连工作
```

## 步骤4：对话页面（核心）
```
Chat 三栏布局
ChatList（对话列表）
ChatMain（消息流 + Agent消息气泡 + 系统消息）
ChatInput（输入框 + @Agent选择器 + 快捷指令 + 文件上传）
ApprovalCard（内嵌审批卡片）
MissionProgress（任务进度条）
ChatContext（右栏：参与Agent状态 + Token消耗 + Blackboard）
Markdown 渲染支持
WebSocket 实时消息推送
验证：能发送消息、看到 Agent 回复流、进度实时更新、审批卡片可操作
```

## 步骤5：团队页面
```
Team 总览（按 Squad 分组的 Agent 卡片网格）
AgentCard（头像 + 状态 + 简要统计）
AgentDetail（概览 / 任务历史 / 记忆 / 配置四个Tab）
Agent 实时状态（WebSocket 推送）
验证：能看到所有Agent、点击进入详情、状态实时变化
```

## 步骤6：仪表盘
```
Dashboard 四行布局
StatCard（关键指标 + 同比变化）
TokenTrend（Recharts 折线图）
ModelDistribution（环形图）
AgentRanking（横向柱状图）
QualityStats（堆叠柱状图或饼图）
SavingsCard（节省统计高亮卡片）
数据从 /api/v1/stats/* 获取
验证：图表正确渲染、数据与后端一致
```

## 步骤7：其他页面
```
Missions 列表 + MissionDetail + MissionTrace 可视化
Knowledge 文件管理 + 上传 + 删除
Workflows 卡片展示 + 流程图
Heartbeats 表格 + 开关 + 立即执行
Approvals 审批队列
Settings 所有设置面板
验证：所有页面功能完整
```

## 步骤8：首次引导
```
Onboarding 三步引导
行业选择卡片
API Key 配置（即时验证）
团队介绍动画
完成后跳转到 Chat
首次访问检测（无配置时自动跳转 Onboarding）
验证：全流程走通
```

## 步骤9：打磨与优化
```
加载状态（Skeleton/Spinner）
空状态设计（EmptyState 组件）
错误处理（API 报错 toast 提示）
键盘快捷键（Enter 发送、Cmd+K 搜索等）
深色模式支持（可选）
动画效果（Framer Motion：页面切换、卡片出现、消息滑入）
移动端适配完善
```

---

# 十一、关键开发约束

1. **所有颜色使用 CSS 变量** — 方便后续主题切换和深色模式
2. **Agent 颜色始终一致** — 同一个 Agent 在所有页面用同一个颜色
3. **Token 数据实时更新** — 通过 WebSocket，不能等用户刷新
4. **审批必须醒目** — 红色角标 + 对话流内卡片 + 通知铃铛，三重提醒
5. **Markdown 渲染安全** — 对 Agent 输出做 XSS 过滤
6. **API 错误友好提示** — 不显示技术错误码，翻译为用户能理解的语言
7. **响应式设计** — 桌面优先，但平板和手机也能基本使用
8. **性能** — 长对话虚拟滚动（react-window），避免DOM节点过多

---

# 十二、后端 API 对接说明

前端需要后端提供以下 API。如果后端尚未实现某些接口，
前端应先用 Mock 数据跑通 UI，后续再对接。

后端 API 基础信息：
- Base URL: http://localhost:8080（可配置）
- WebSocket: ws://localhost:8765
- 认证: Bearer Token（从 /api/v1/config 获取或首次配置时生成）
- 响应格式: JSON
- 错误格式: { "error": { "code": "xxx", "message": "xxx" } }

Vite 代理配置（vite.config.ts）：
```typescript
export default defineConfig({
  server: {
    proxy: {
      '/api': 'http://localhost:8080',
      '/ws': {
        target: 'ws://localhost:8765',
        ws: true,
      },
    },
  },
})
```

---

*本文档是 AgentForge V3 前端的完整设计规格，Claude Code 应严格按此执行。*
*设计参考了 OpenClaw 的架构优势，同时彻底规避了其面向极客、配置繁琐、缺乏业务引导的缺陷。*
