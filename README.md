# AgentForge V3

自托管 AI 多智能体协作引擎。基于 YAML 驱动的行业 Profile，构建可定制的 Agent 团队。

## 核心特性

- **多 Agent 协作**：CEO → Squad → Agent 的层级委派，自动路由任务到最合适的 Agent
- **Plan-Act-Reflect 循环**：质量门控 + 自动重试 + 重规划，确保输出质量
- **三级上下文加载**：Soul Core → Soul Interface → Soul Full，按任务复杂度动态加载，节省 Token
- **行业 Profile**：YAML 配置驱动，一套引擎适配多个行业（电商/互联网/地产/教育）
- **弹性 LLM 路由**：多模型 + 多供应商容灾切换（Anthropic/DeepSeek/Qwen）
- **完整可观测性**：Token 追踪、Mission 追踪、成本分析、质量统计
- **多通道接入**：CLI / API / WebSocket / 飞书 / 企业微信 / Webhook

## 快速开始

### 安装

```bash
# 克隆项目
git clone <repo-url> AgentForge
cd AgentForge

# 方式一：使用安装脚本
bash install.sh

# 方式二：手动安装
pip install -r requirements.txt
mkdir -p data/logs data/chroma
cp .env.example .env
```

### 配置

编辑 `.env` 文件，填入 API Key：

```env
ANTHROPIC_API_KEY=sk-ant-xxxxx    # 必需
DEEPSEEK_API_KEY=sk-xxxxx          # 可选
DASHSCOPE_API_KEY=sk-xxxxx         # 可选
```

### 初始化并验证

```bash
python forge.py init --profile ecommerce
python forge.py doctor
```

### 使用

```bash
# 交互式对话
python forge.py chat

# 执行任务
python forge.py mission "分析本月销售数据"

# 指定 Agent 执行
python forge.py mission "优化广告投放方案" --agent ad-optimizer
```

### Docker 部署

```bash
docker-compose up -d
```

## CLI 命令参考

### 基础命令

| 命令 | 说明 |
|------|------|
| `forge version` | 显示版本信息 |
| `forge doctor` | 健康检查 |
| `forge init --profile <name>` | 初始化项目环境 |
| `forge reload` | 热加载配置 |
| `forge serve` | 启动所有服务 |

### 任务与对话

| 命令 | 说明 |
|------|------|
| `forge chat [--agent <id>]` | 交互式对话 |
| `forge mission "<text>" [--agent <id>]` | 执行一次性任务 |
| `forge trace [<mission_id>]` | 查看 Mission 追踪链 |

### 配置管理

| 命令 | 说明 |
|------|------|
| `forge config show` | 显示全局配置 |
| `forge agents list [--profile <name>]` | 列出 Agent |
| `forge agents show <agent_id>` | Agent 详情 |
| `forge squads list` | 列出小队 |
| `forge squads show <squad_id>` | 小队详情 |

### Profile 管理

| 命令 | 说明 |
|------|------|
| `forge profile list` | 列出所有 Profile |
| `forge profile switch <name>` | 切换活跃 Profile |
| `forge profile merge <base> <overlay>` | 合并两个 Profile |

### 统计与可观测性

| 命令 | 说明 |
|------|------|
| `forge stats today` | 今日统计 |
| `forge stats week` | 本周统计 |
| `forge stats agent <id>` | Agent 统计 |
| `forge stats ranking [--period day\|week]` | Agent 排行 |

### 记忆管理

| 命令 | 说明 |
|------|------|
| `forge memory show --agent <id>` | 查看 Agent 记忆 |
| `forge memory count --agent <id>` | 统计记忆数量 |
| `forge memory clear --agent <id>` | 清除记忆 |

### 知识库

| 命令 | 说明 |
|------|------|
| `forge knowledge add <path>` | 导入文档 |
| `forge knowledge list` | 查看知识库信息 |
| `forge knowledge clear` | 清空知识库 |

### 定时任务

| 命令 | 说明 |
|------|------|
| `forge heartbeat list` | 列出定时任务 |
| `forge heartbeat run` | 启动调度器 |

## 项目结构

```
AgentForge/
├── forge.py                 # CLI 入口
├── config/
│   └── forge.yaml           # 全局配置
├── core/
│   ├── agent.py             # AgentRuntime 执行引擎
│   ├── config_loader.py     # 配置加载器
│   ├── context.py           # 三级上下文管理
│   ├── llm.py               # LLM 客户端 (弹性路由)
│   ├── models.py            # 数据模型定义
│   ├── quality.py           # 质量门控 & 评分
│   ├── planner.py           # 任务规划器
│   └── router.py            # Mission 路由器
├── memory/
│   ├── store.py             # 短期/长期记忆存储
│   ├── retriever.py         # 向量检索
│   ├── shared.py            # 共享黑板 (Blackboard)
│   ├── cache.py             # 上下文缓存
│   └── compressor.py        # 对话压缩
├── knowledge/
│   ├── ingester.py          # 文档解析
│   ├── chunker.py           # 文本切分
│   └── rag.py               # RAG 检索增强
├── guardrails/
│   ├── budget.py            # 预算守卫
│   └── output.py            # 输出安全过滤
├── channels/
│   ├── base.py              # 通道基类
│   ├── gateway.py           # 消息网关 + WebSocket
│   ├── api.py               # HTTP API 服务
│   ├── feishu.py            # 飞书通道
│   ├── wecom.py             # 企业微信通道
│   └── webhook.py           # Webhook 通道
├── scheduler/
│   ├── cron.py              # Cron 解析器
│   └── heartbeat.py         # 定时调度器
├── observability/
│   ├── token_tracker.py     # Token 消耗追踪
│   ├── tracer.py            # Mission 追踪器
│   └── stats.py             # 统计报告生成
├── tools/
│   ├── registry.py          # 工具注册中心
│   ├── builtin.py           # 内置工具
│   ├── dynamic.py           # 动态工具创建
│   └── mcp_bridge.py        # MCP 协议桥接
├── profiles/                # 行业 Profile 配置
│   ├── _base.yaml           # 基础 Agent 模板
│   ├── ecommerce/           # 跨境电商
│   ├── internet-product/    # 互联网产品
│   ├── real-estate/         # 房产租赁
│   └── education/           # 教育培训
├── tests/                   # 测试用例
├── Dockerfile
├── docker-compose.yml
└── install.sh
```

## 行业 Profile

每个 Profile 是一个完整的行业配置目录：

| Profile | 说明 | Agent 数 | Workflow 数 |
|---------|------|----------|-------------|
| `ecommerce` | 跨境电商 | 8 | 4 |
| `internet-product` | 互联网产品 | 10 | 5 |
| `real-estate` | 房产租赁 | 6 | 3 |
| `education` | 教育培训 | 6 | 2 |

Profile 目录结构：

```
profiles/<industry>/
├── profile.yaml             # 行业配置 (术语/原则/SOP)
├── squads.yaml              # 小队定义
├── heartbeats.yaml          # 定时任务
├── guardrails_override.yaml # 行业特定限制
├── agents/                  # Agent 配置
│   ├── ceo.yaml
│   └── ...
├── workflows/               # 工作流
│   └── ...
└── knowledge/               # 行业知识文档
```

## API 接口

启动服务后 (`forge serve`)，API 可用端点：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/health` | 健康检查 |
| GET | `/api/v1/agents` | 获取 Agent 列表 |
| GET | `/api/v1/stats` | 获取统计信息 |
| POST | `/api/v1/agent/invoke` | 调用 Agent 执行任务 |
| POST | `/api/v1/mission/create` | 创建 Mission |

认证方式：在请求头中添加 `Authorization: Bearer <AGENTFORGE_API_KEY>`

### WebSocket

连接 `ws://localhost:8765`，发送 JSON：

```json
{
  "content": "分析本月销售数据",
  "user_id": "user-001",
  "agent_id": "analyst"
}
```

## 配置说明

全局配置位于 `config/forge.yaml`，主要配置项：

- **llm**: LLM 提供商、模型路由、预算限制
- **memory**: 记忆存储后端配置
- **knowledge**: 知识库参数
- **channels**: 通信通道开关
- **guardrails**: 安全护栏配置
- **heartbeat**: 定时任务开关

## 技术栈

- Python 3.11+
- Anthropic Claude / DeepSeek / Qwen (LLM)
- aiosqlite (异步存储)
- ChromaDB (向量检索)
- aiohttp (HTTP 服务)
- websockets (WebSocket 服务)
- typer + rich (CLI)

## License

MIT
