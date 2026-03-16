# AgentForge V7 — Smart Workstation Platform

流程驱动、AI辅助的智能工位平台。让每个岗位都有专属AI助手，在确定性工作流中嵌入概率性AI能力。

## Quick Start

### Prerequisites

- Python 3.11+
- Node.js 18+
- Anthropic API Key (Claude)

### 1. Clone & Install

```bash
git clone https://github.com/augusding/AgentForge.git
cd AgentForge

# Backend
pip install -r requirements.txt

# Frontend
cd frontend
npm install
cd ..
```

### 2. Configure

```bash
cp .env.example .env
```

Edit `.env` and fill in your API key:

```env
ANTHROPIC_API_KEY=sk-ant-xxxxx      # Required
ADMIN_USERNAME=admin                 # Login username
ADMIN_PASSWORD=admin123              # Login password
```

### 3. Initialize Data Directories

```bash
mkdir -p data/chroma data/knowledge_files data/uploads
```

### 4. Start Services

```bash
# Terminal 1: Backend (port 8080 + WebSocket 8765)
python forge.py serve

# Terminal 2: Frontend (port 3001)
cd frontend
npm run dev
```

### 5. Open Browser

Visit **http://localhost:3001**, login with admin/admin123.

First time: go to Settings > Industry Template, select `ad-monetization`, then assign a position.

## Architecture

```
Frontend (React/TS/Vite :3001)
    |
    v
Backend (Python/aiohttp :8080)
    |
    +-- Core Pipeline: CapabilityGate -> IntentRouter -> RAG -> PromptAssembler -> LLM -> SignalTracker
    +-- Workflow Engine: 14 node types, DAG scheduling, triggers (cron/webhook/chat)
    +-- Knowledge: Structured chunking -> Chinese Embedding -> ChromaDB -> Hybrid search
    +-- Evolution: SignalTracker -> PatternEngine -> InsightEngine -> RiskEngine
    |
    v
Storage: SQLite (data/) + ChromaDB (data/chroma/) + YAML Profiles (profiles/)
```

## Key Features

- **Position-based AI**: Each position = role definition + tools + knowledge scope + workflows + permissions
- **Visual Workflow Editor**: 14 node types, drag-and-drop, approval nodes, parallel execution
- **Unified Triggers**: Cron / Webhook / Natural language ("every day 9am") — one system
- **RAG Pipeline**: Chinese embedding (bge-base-zh) + BM25 hybrid search + auto boost
- **Self-evolution**: Signal collection -> Pattern condensation -> Insight generation -> Prompt injection
- **8-layer Dynamic Prompt**: Identity / Intent / Knowledge / Preferences / Guidance / Context / Risk / Strategy
- **26 Built-in Tools**: Office docs, data analysis, web search, SQL, charts, etc.

## Project Structure

```
AgentForge/
├── forge.py                    # CLI entry (typer)
├── config/forge.yaml           # Global config (LLM keys, ports, features)
├── core/
│   ├── engine.py               # ForgeEngine: message pipeline orchestrator
│   ├── agent.py                # AgentRuntime: ReAct loop + tool execution
│   ├── capability_gate.py      # Signal-based capability gating
│   ├── intent_router.py        # 3-level intent routing
│   ├── prompt_assembler.py     # 8-layer dynamic prompt assembly
│   ├── workstation.py          # Position template model
│   ├── insight_engine.py       # 6-type insight generation
│   ├── risk_engine.py          # 9-type risk inference
│   ├── pattern_engine.py       # Behavior pattern condensation
│   └── workflow/
│       ├── engine.py           # DAG workflow execution
│       ├── trigger.py          # Unified TriggerManager
│       ├── store.py            # Workflow + trigger SQLite storage
│       └── nodes/              # 14 node type implementations
├── knowledge/
│   ├── rag.py                  # KnowledgeBase orchestrator
│   ├── embedding.py            # Chinese embedding (bge-base-zh-v1.5)
│   ├── chunker.py              # Structure-aware document chunking
│   ├── bm25.py                 # BM25 keyword index (jieba)
│   └── reranker.py             # Hybrid reranker (vector + BM25)
├── tools/
│   ├── provider.py             # Tool provider (19 universal + position tools)
│   ├── builtin/                # 26 built-in tools
│   └── registry.py             # Tool registry
├── channels/
│   ├── api.py                  # aiohttp REST API + trigger CRUD
│   └── gateway.py              # WebSocket server
├── memory/store.py             # SQLite: sessions, signals, patterns, events
├── scheduler/
│   └── parse_schedule.py       # Chinese NL -> cron ("every day 9am" -> "0 9 * * *")
├── profiles/ad-monetization/   # Industry profile
│   └── positions/*.yaml        # 14 position templates
├── frontend/                   # React + TypeScript + Vite + Tailwind
│   └── src/
│       ├── pages/Workstation/  # Home dashboard
│       ├── pages/Chat/         # AI chat with tool visualization
│       ├── pages/Workflows/    # Visual editor + TriggerPanel
│       └── pages/Settings/     # Config + AboutSystem showcase
└── data/                       # Runtime data (SQLite, ChromaDB, uploads)
```

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `ANTHROPIC_API_KEY` | Yes | Claude API key |
| `DEEPSEEK_API_KEY` | No | DeepSeek fallback |
| `DASHSCOPE_API_KEY` | No | Qwen fallback |
| `ADMIN_USERNAME` | No | Login username (default: admin) |
| `ADMIN_PASSWORD` | No | Login password (default: admin123) |
| `JWT_SECRET` | No | Auto-generated if not set |

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.11, aiohttp, aiosqlite, websockets |
| Frontend | React 18, TypeScript, Vite, Tailwind CSS v4, ReactFlow |
| AI/ML | Claude/GPT/DeepSeek, bge-base-zh-v1.5 (768d), ChromaDB, jieba |
| Storage | SQLite (sessions/signals/patterns/triggers), ChromaDB (vectors) |

## License

MIT
