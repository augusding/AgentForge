"""
AI Agent 工作流节点 — 自主推理 + 工具调用 + 记忆 + 知识检索。

配置面板分 4 个 Tab:
  Model     — LLM Provider / 模型 / Prompt / 参数
  Tools     — 内置工具 / 自定义工具 / 工作流工具
  Memory    — 对话记忆(window) + 知识检索(knowledge)
  Advanced  — 执行模式 / 输出格式 / 超时
"""

from __future__ import annotations

import json as _json
import time
from typing import Any

import aiohttp

from core.workflow.nodes.agent_tools import build_agent_tools, execute_tool_call, AgentTool
from core.workflow.nodes.agent_memory import AgentMemory
from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
)
from core.workflow.registry import NodeType


# ── Provider 配置 ────────────────────────────────────────

PROVIDER_CONFIG: dict[str, dict[str, Any]] = {
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
    },
    "qwen": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
    },
    "minimax": {
        "base_url": "https://api.minimax.chat/v1",
        "default_model": "MiniMax-Text-01",
    },
    "doubao": {
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "",
    },
    "custom": {
        "base_url": "",
        "default_model": "",
    },
}


# ── LLM 调用（支持 tool_calls）───────────────────────────

async def _call_llm(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict],
    temperature: float = 0.7,
    max_tokens: int = 2048,
    tools: list[dict] | None = None,
    response_format: dict | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    """调用 OpenAI 兼容 API，支持 function calling 和 structured output。"""
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if response_format:
        payload["response_format"] = response_format

    async with aiohttp.ClientSession() as session:
        async with session.post(
            url, json=payload, headers=headers,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            if resp.status != 200:
                text = await resp.text()
                return {"error": f"API error {resp.status}: {text}"}
            data = await resp.json()
            choice = data.get("choices", [{}])[0]
            message = choice.get("message", {})
            usage = data.get("usage", {})
            return {
                "content": message.get("content", ""),
                "role": message.get("role", "assistant"),
                "tool_calls": message.get("tool_calls"),
                "model": data.get("model", model),
                "usage": usage,
                "finish_reason": choice.get("finish_reason", ""),
            }


# ── Prompt 模板渲染 ──────────────────────────────────────

def _render_prompt(template: str, inputs: list[dict]) -> str:
    """将 {{ item.xxx }} 替换为输入数据字段。"""
    if not template or not inputs:
        return template or ""

    import re
    first = inputs[0]

    def replacer(m: re.Match) -> str:
        key = m.group(1).strip()
        if key.startswith("item."):
            return str(first.get(key[5:], ""))
        return m.group(0)

    result = re.sub(r"\{\{\s*(.+?)\s*\}\}", replacer, template)
    # 模板无变化且有数据时，追加 JSON
    if result == template and first:
        result = template + "\n\nInput data:\n" + _json.dumps(first, ensure_ascii=False, indent=2)
    return result


# ── 节点定义 ─────────────────────────────────────────────

class AgentNode(NodeType):
    """AI Agent — 自主推理、工具调用、记忆、知识检索。"""

    description = NodeTypeDescription(
        name="aiAgent",
        display_name="AI Agent",
        description="Autonomous AI agent with tools, memory and knowledge",
        icon="Bot",
        group="ai",
        color="#8B5CF6",
        properties=[
            # ── Tab: Model ────────────────────────────
            NodeProperty(
                name="_tab_model",
                display_name="Model",
                type=PropertyType.NOTICE,
                default="",
                description="── Model Configuration ──",
            ),
            NodeProperty(
                name="provider",
                display_name="Provider",
                type=PropertyType.OPTIONS,
                default="deepseek",
                no_data_expression=True,
                options=[
                    PropertyOption("DeepSeek", "deepseek"),
                    PropertyOption("Qwen (通义千问)", "qwen"),
                    PropertyOption("MiniMax", "minimax"),
                    PropertyOption("Doubao (豆包)", "doubao"),
                    PropertyOption("OpenAI Compatible", "custom"),
                ],
            ),
            NodeProperty(
                name="baseUrl",
                display_name="Base URL",
                type=PropertyType.STRING,
                default="",
                placeholder="https://api.example.com/v1",
                description="OpenAI-compatible API base URL",
                display_options=DisplayOptions(show={"provider": ["custom"]}),
            ),
            NodeProperty(
                name="apiKey",
                display_name="API Key",
                type=PropertyType.STRING,
                default="",
                required=True,
                description="Model provider API key",
            ),
            # Model — 按 provider 条件显隐不同的模型下拉
            NodeProperty(
                name="model_deepseek",
                display_name="Model",
                type=PropertyType.OPTIONS,
                default="deepseek-chat",
                no_data_expression=True,
                options=[
                    PropertyOption("DeepSeek-V3", "deepseek-chat"),
                    PropertyOption("DeepSeek-R1", "deepseek-reasoner"),
                ],
                display_options=DisplayOptions(show={"provider": ["deepseek"]}),
            ),
            NodeProperty(
                name="model_qwen",
                display_name="Model",
                type=PropertyType.OPTIONS,
                default="qwen-plus",
                no_data_expression=True,
                options=[
                    PropertyOption("Qwen-Max", "qwen-max"),
                    PropertyOption("Qwen-Plus", "qwen-plus"),
                    PropertyOption("Qwen-Turbo", "qwen-turbo"),
                    PropertyOption("Qwen-Long", "qwen-long"),
                ],
                display_options=DisplayOptions(show={"provider": ["qwen"]}),
            ),
            NodeProperty(
                name="model_minimax",
                display_name="Model",
                type=PropertyType.OPTIONS,
                default="MiniMax-Text-01",
                no_data_expression=True,
                options=[
                    PropertyOption("MiniMax-M2.5", "MiniMax-M2.5"),
                    PropertyOption("MiniMax-Text-01", "MiniMax-Text-01"),
                    PropertyOption("abab6.5s-chat", "abab6.5s-chat"),
                ],
                display_options=DisplayOptions(show={"provider": ["minimax"]}),
            ),
            NodeProperty(
                name="model_doubao",
                display_name="Endpoint ID",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="ep-20240101000000-xxxxx",
                description="Volcano Engine inference endpoint ID",
                display_options=DisplayOptions(show={"provider": ["doubao"]}),
            ),
            NodeProperty(
                name="model_custom",
                display_name="Model",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="gpt-4o / claude-sonnet-4-20250514 / ...",
                description="Model identifier for the API",
                display_options=DisplayOptions(show={"provider": ["custom"]}),
            ),
            NodeProperty(
                name="systemPrompt",
                display_name="System Prompt",
                type=PropertyType.STRING,
                default="You are a helpful AI assistant.",
                type_options=TypeOptions(rows=4),
                description="System instruction. Use {{ item.xxx }} to reference input data.",
            ),
            NodeProperty(
                name="userPrompt",
                display_name="User Prompt",
                type=PropertyType.STRING,
                default="",
                required=True,
                type_options=TypeOptions(rows=6),
                description="User message template. Use {{ item.xxx }} to reference input data.",
            ),
            NodeProperty(
                name="temperature",
                display_name="Temperature",
                type=PropertyType.NUMBER,
                default=0.7,
                type_options=TypeOptions(min_value=0, max_value=2),
            ),
            NodeProperty(
                name="maxTokens",
                display_name="Max Tokens",
                type=PropertyType.NUMBER,
                default=2048,
                type_options=TypeOptions(min_value=1, max_value=65536),
            ),
            NodeProperty(
                name="responseFormat",
                display_name="Response Format",
                type=PropertyType.OPTIONS,
                default="text",
                no_data_expression=True,
                options=[
                    PropertyOption("Text", "text", "Plain text response"),
                    PropertyOption("JSON", "json", "JSON response"),
                    PropertyOption("Structured", "structured", "JSON Schema constrained output"),
                ],
            ),
            NodeProperty(
                name="jsonSchema",
                display_name="JSON Schema",
                type=PropertyType.JSON,
                default='{\n  "type": "object",\n  "properties": {\n    "result": { "type": "string" }\n  }\n}',
                type_options=TypeOptions(rows=8),
                description="Output schema (when Response Format = Structured)",
                display_options=DisplayOptions(show={"responseFormat": ["structured"]}),
            ),

            # ── Tab: Tools ────────────────────────────
            NodeProperty(
                name="_tab_tools",
                display_name="Tools",
                type=PropertyType.NOTICE,
                default="",
                description="── Tool Configuration ──",
            ),
            NodeProperty(
                name="toolMode",
                display_name="Tool Mode",
                type=PropertyType.OPTIONS,
                default="none",
                no_data_expression=True,
                options=[
                    PropertyOption("None", "none", "No tool calling, pure conversation"),
                    PropertyOption("Auto", "auto", "LLM decides which tools to call (ReAct)"),
                    PropertyOption("Manual", "manual", "Call all configured tools in order"),
                ],
            ),
            NodeProperty(
                name="builtinTools",
                display_name="Built-in Tools",
                type=PropertyType.MULTI_OPTIONS,
                default=[],
                options=[
                    PropertyOption("Web Search", "web_search", "Search the web via DuckDuckGo"),
                    PropertyOption("Calculator", "calculator", "Mathematical expression evaluation"),
                    PropertyOption("HTTP Request", "http_request", "Make HTTP API calls"),
                    PropertyOption("Date/Time", "datetime", "Date and time operations"),
                    PropertyOption("Text Processor", "text_processor", "Text manipulation and regex"),
                    PropertyOption("JSON Parser", "json_parser", "Parse and extract JSON data"),
                    PropertyOption("Data Analysis", "data_analysis", "Aggregate, filter and analyze data"),
                ],
                description="Select tools the agent can use",
                display_options=DisplayOptions(show={"toolMode": ["auto", "manual"]}),
            ),
            NodeProperty(
                name="customToolIds",
                display_name="Custom Tools",
                type=PropertyType.MULTI_OPTIONS,
                default=[],
                description="Select custom tools from your tool library",
                display_options=DisplayOptions(show={"toolMode": ["auto", "manual"]}),
                hint="customToolSelector",
            ),
            NodeProperty(
                name="maxIterations",
                display_name="Max Iterations",
                type=PropertyType.NUMBER,
                default=5,
                type_options=TypeOptions(min_value=1, max_value=20),
                description="Maximum ReAct loop iterations",
                display_options=DisplayOptions(show={"toolMode": ["auto"]}),
            ),

            # ── Tab: Memory ───────────────────────────
            NodeProperty(
                name="_tab_memory",
                display_name="Memory",
                type=PropertyType.NOTICE,
                default="",
                description="── Memory Configuration ──",
            ),
            NodeProperty(
                name="memoryType",
                display_name="Memory Type",
                type=PropertyType.OPTIONS,
                default="none",
                no_data_expression=True,
                options=[
                    PropertyOption("None", "none", "No memory, each execution is independent"),
                    PropertyOption("Conversation Window", "window", "Keep recent N turns in context"),
                    PropertyOption("Knowledge (RAG)", "knowledge", "Retrieve relevant knowledge before each call"),
                    PropertyOption("Both", "both", "Conversation + Knowledge"),
                ],
            ),
            NodeProperty(
                name="windowSize",
                display_name="Window Size",
                type=PropertyType.NUMBER,
                default=10,
                type_options=TypeOptions(min_value=1, max_value=100),
                description="Number of recent conversation turns to keep",
                display_options=DisplayOptions(show={"memoryType": ["window", "both"]}),
            ),
            NodeProperty(
                name="sessionKey",
                display_name="Session Key",
                type=PropertyType.STRING,
                default="default",
                description="Session isolation key. Use {{ item.userId }} for per-user memory.",
                display_options=DisplayOptions(show={"memoryType": ["window", "both"]}),
            ),
            NodeProperty(
                name="knowledgeScope",
                display_name="Knowledge Scope",
                type=PropertyType.STRING,
                default="",
                description="Comma-separated knowledge base names to search",
                display_options=DisplayOptions(show={"memoryType": ["knowledge", "both"]}),
            ),
            NodeProperty(
                name="ragTopK",
                display_name="Top K",
                type=PropertyType.NUMBER,
                default=5,
                type_options=TypeOptions(min_value=1, max_value=20),
                description="Number of knowledge results to retrieve",
                display_options=DisplayOptions(show={"memoryType": ["knowledge", "both"]}),
            ),
            NodeProperty(
                name="ragThreshold",
                display_name="Threshold",
                type=PropertyType.NUMBER,
                default=0.6,
                type_options=TypeOptions(min_value=0, max_value=1),
                description="Minimum similarity score for knowledge results",
                display_options=DisplayOptions(show={"memoryType": ["knowledge", "both"]}),
            ),

            # ── Tab: Advanced ─────────────────────────
            NodeProperty(
                name="_tab_advanced",
                display_name="Advanced",
                type=PropertyType.NOTICE,
                default="",
                description="── Advanced Configuration ──",
            ),
            NodeProperty(
                name="executionMode",
                display_name="Execution Mode",
                type=PropertyType.OPTIONS,
                default="single",
                no_data_expression=True,
                options=[
                    PropertyOption("Single", "single", "One prompt → one response"),
                    PropertyOption("ReAct", "react", "Tool-using agent loop (Thought → Action → Observation)"),
                    PropertyOption("Plan & Execute", "plan-execute", "Generate plan then execute step by step"),
                ],
            ),
            NodeProperty(
                name="outputMode",
                display_name="Output Mode",
                type=PropertyType.OPTIONS,
                default="lastMessage",
                no_data_expression=True,
                options=[
                    PropertyOption("Last Message", "lastMessage", "Only the final response"),
                    PropertyOption("Full History", "fullHistory", "Complete conversation history"),
                    PropertyOption("Tool Results", "toolResults", "Tool call inputs and outputs"),
                ],
            ),
            NodeProperty(
                name="retryOnError",
                display_name="Retry on Error",
                type=PropertyType.BOOLEAN,
                default=True,
                description="Let LLM retry when a tool call fails",
            ),
            NodeProperty(
                name="timeout",
                display_name="Timeout (seconds)",
                type=PropertyType.NUMBER,
                default=120,
                type_options=TypeOptions(min_value=10, max_value=600),
            ),
        ],
    )

    # ── 执行入口 ─────────────────────────────────────

    async def execute(
        self,
        node: WorkflowNode,
        inputs: list[dict],
        context: ExecutionContext,
    ) -> NodeOutput:
        p = node.parameters
        execution_mode = p.get("executionMode", "single")

        if execution_mode == "single":
            return await self._execute_single(p, inputs, context)
        elif execution_mode == "react":
            return await self._execute_react(p, inputs, context)
        elif execution_mode == "plan-execute":
            return await self._execute_plan(p, inputs, context)
        else:
            return NodeOutput(items=[{"error": f"Unknown execution mode: {execution_mode}"}])

    # ── Phase 1: Single 模式 ─────────────────────────

    async def _execute_single(
        self,
        p: dict[str, Any],
        inputs: list[dict],
        context: ExecutionContext,
    ) -> NodeOutput:
        """单次调用：构建 messages → 调用 LLM → 返回结果。"""
        base_url, api_key, model = self._resolve_provider(p)
        if not api_key:
            return NodeOutput(items=[{"error": "API Key is required"}])

        system_prompt = _render_prompt(p.get("systemPrompt", ""), inputs)
        user_prompt = _render_prompt(p.get("userPrompt", ""), inputs)
        temperature = float(p.get("temperature", 0.7) or 0.7)
        max_tokens = int(p.get("maxTokens", 2048) or 2048)
        timeout = int(p.get("timeout", 120) or 120)

        # 构建 messages
        messages: list[dict] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        # Memory: 对话记忆
        memory_type = p.get("memoryType", "none")
        session_key = _render_prompt(p.get("sessionKey", "default"), inputs)
        if memory_type in ("window", "both"):
            window_size = int(p.get("windowSize", 10) or 10)
            memory = AgentMemory()
            history = await memory.load(session_key, window_size)
            messages.extend(history)

        # Memory: 知识检索 (RAG)
        if memory_type in ("knowledge", "both"):
            rag_context = await self._retrieve_knowledge(p, user_prompt)
            if rag_context:
                messages.append({
                    "role": "system",
                    "content": f"[Relevant Knowledge]\n{rag_context}",
                })

        messages.append({"role": "user", "content": user_prompt})

        # 构建 response_format
        response_format = self._build_response_format(p)

        # 构建 tools（single 模式也支持 function calling，仅执行一轮）
        tools = await self._build_tools(p, context)

        start = time.time()
        result = await _call_llm(
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools if tools else None,
            response_format=response_format,
            timeout=timeout,
        )
        duration = round(time.time() - start, 3)

        if "error" in result:
            return NodeOutput(items=[{"error": result["error"]}])

        # 如果有 tool_calls（single 模式下只执行一轮工具调用）
        if result.get("tool_calls") and tools:
            tool_results = await self._execute_tool_calls(result["tool_calls"], p, context)
            # 将 tool 结果追加到 messages，再做一次 LLM 调用获取最终回答
            messages.append({"role": "assistant", "content": result.get("content", ""), "tool_calls": result["tool_calls"]})
            for tr in tool_results:
                messages.append({
                    "role": "tool",
                    "tool_call_id": tr["tool_call_id"],
                    "content": _json.dumps(tr["result"], ensure_ascii=False),
                })
            final_result = await _call_llm(
                base_url=base_url, api_key=api_key, model=model,
                messages=messages, temperature=temperature,
                max_tokens=max_tokens, timeout=timeout,
            )
            if "error" not in final_result:
                result = final_result

        # 保存对话记忆
        if memory_type in ("window", "both"):
            await self._save_memory(session_key, user_prompt, result.get("content", ""))

        # 构建输出
        return self._build_output(p, result, messages, duration)

    # ── Phase 2: ReAct 模式（占位，待实现）────────────

    async def _execute_react(
        self,
        p: dict[str, Any],
        inputs: list[dict],
        context: ExecutionContext,
    ) -> NodeOutput:
        """ReAct 循环：Thought → Action → Observation → ... → Final Answer。"""
        base_url, api_key, model = self._resolve_provider(p)
        if not api_key:
            return NodeOutput(items=[{"error": "API Key is required"}])

        system_prompt = _render_prompt(p.get("systemPrompt", ""), inputs)
        user_prompt = _render_prompt(p.get("userPrompt", ""), inputs)
        temperature = float(p.get("temperature", 0.7) or 0.7)
        max_tokens = int(p.get("maxTokens", 2048) or 2048)
        timeout = int(p.get("timeout", 120) or 120)
        max_iterations = int(p.get("maxIterations", 5) or 5)
        retry_on_error = p.get("retryOnError", True)

        messages: list[dict] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        # Memory
        memory_type = p.get("memoryType", "none")
        session_key = _render_prompt(p.get("sessionKey", "default"), inputs)
        if memory_type in ("window", "both"):
            window_size = int(p.get("windowSize", 10) or 10)
            memory = AgentMemory()
            history = await memory.load(session_key, window_size)
            messages.extend(history)

        if memory_type in ("knowledge", "both"):
            rag_context = await self._retrieve_knowledge(p, user_prompt)
            if rag_context:
                messages.append({"role": "system", "content": f"[Relevant Knowledge]\n{rag_context}"})

        messages.append({"role": "user", "content": user_prompt})

        tools = await self._build_tools(p, context)
        if not tools:
            return await self._execute_single(p, inputs, context)

        all_tool_results: list[dict] = []
        start = time.time()

        for iteration in range(max_iterations):
            result = await _call_llm(
                base_url=base_url, api_key=api_key, model=model,
                messages=messages, temperature=temperature,
                max_tokens=max_tokens, tools=tools, timeout=timeout,
            )

            if "error" in result:
                return NodeOutput(items=[{"error": result["error"]}])

            # 无 tool_calls → 最终回答
            if not result.get("tool_calls"):
                duration = round(time.time() - start, 3)
                if memory_type in ("window", "both"):
                    await self._save_memory(session_key, user_prompt, result.get("content", ""))
                return self._build_output(p, result, messages, duration, all_tool_results)

            # 有 tool_calls → 执行工具并回传
            messages.append({
                "role": "assistant",
                "content": result.get("content", ""),
                "tool_calls": result["tool_calls"],
            })

            tool_results = await self._execute_tool_calls(result["tool_calls"], p, context)
            all_tool_results.extend(tool_results)

            for tr in tool_results:
                content = tr["result"]
                if tr.get("error") and retry_on_error:
                    content = {"error": tr["error"], "hint": "Please try a different approach."}
                messages.append({
                    "role": "tool",
                    "tool_call_id": tr["tool_call_id"],
                    "content": _json.dumps(content, ensure_ascii=False) if not isinstance(content, str) else content,
                })

        # 达到最大轮次，强制要求最终回答（不传 tools）
        final = await _call_llm(
            base_url=base_url, api_key=api_key, model=model,
            messages=messages, temperature=temperature,
            max_tokens=max_tokens, timeout=timeout,
        )
        duration = round(time.time() - start, 3)
        if "error" in final:
            return NodeOutput(items=[{"error": final["error"]}])
        if memory_type in ("window", "both"):
            await self._save_memory(session_key, user_prompt, final.get("content", ""))
        return self._build_output(p, final, messages, duration, all_tool_results)

    # ── Phase 4: Plan & Execute（占位）────────────────

    async def _execute_plan(
        self,
        p: dict[str, Any],
        inputs: list[dict],
        context: ExecutionContext,
    ) -> NodeOutput:
        # TODO Phase 4 实现
        return NodeOutput(items=[{"error": "plan-execute mode not yet implemented, use single or react"}])

    # ── Helper: Memory ─────────────────────────────────

    async def _save_memory(self, session_key: str, user_msg: str, assistant_msg: str) -> None:
        """保存一轮对话到记忆。"""
        memory = AgentMemory()
        messages = [
            {"role": "user", "content": user_msg},
            {"role": "assistant", "content": assistant_msg},
        ]
        await memory.save(session_key, messages)
        # 自动裁剪，防止无限增长
        await memory.trim(session_key, keep=100)

    async def _retrieve_knowledge(self, p: dict[str, Any], query: str) -> str:
        """从 RAG 知识库检索相关知识。"""
        scope_str = p.get("knowledgeScope", "")
        if not scope_str:
            return ""

        top_k = int(p.get("ragTopK", 5) or 5)
        threshold = float(p.get("ragThreshold", 0.6) or 0.6)

        try:
            from knowledge.rag import KnowledgeBase
            kb = KnowledgeBase()
            results = await kb.query(query, top_k=top_k, threshold=threshold)
            if not results:
                return ""
            # 拼接检索结果
            chunks = []
            for i, r in enumerate(results, 1):
                content = r.get("content", "") if isinstance(r, dict) else str(r)
                chunks.append(f"[{i}] {content}")
            return "\n\n".join(chunks)
        except ImportError:
            return ""
        except Exception:
            return ""

    # ── Helper: Provider 解析 ────────────────────────

    def _resolve_provider(self, p: dict[str, Any]) -> tuple[str, str, str]:
        """返回 (base_url, api_key, model)。"""
        provider = p.get("provider", "deepseek")
        api_key = p.get("apiKey", "")

        # 从 provider-specific model 字段获取模型
        model_key = f"model_{provider}"
        model = p.get(model_key, "")

        # 向后兼容: 旧工作流可能仍用 "model" 字段
        if not model:
            model = p.get("model", "")

        if provider == "custom":
            base_url = p.get("baseUrl", "")
        else:
            cfg = PROVIDER_CONFIG.get(provider, PROVIDER_CONFIG["deepseek"])
            base_url = cfg["base_url"]
            if not model:
                model = cfg["default_model"]

        return base_url, api_key, model

    # ── Helper: Response Format ──────────────────────

    def _build_response_format(self, p: dict[str, Any]) -> dict | None:
        fmt = p.get("responseFormat", "text")
        if fmt == "json":
            return {"type": "json_object"}
        elif fmt == "structured":
            schema_raw = p.get("jsonSchema", "{}")
            try:
                schema = _json.loads(schema_raw) if isinstance(schema_raw, str) else schema_raw
            except _json.JSONDecodeError:
                schema = {}
            return {"type": "json_schema", "json_schema": {"name": "output", "schema": schema}}
        return None

    # ── Helper: Tools 构建 ───────────────────────────

    def _get_agent_tools(self, p: dict[str, Any]) -> list[AgentTool]:
        """构建 AgentTool 列表（缓存在执行过程中复用）。"""
        tool_mode = p.get("toolMode", "none")
        if tool_mode == "none":
            return []

        # builtinTools 可能是 list (新格式) 或 comma-separated string (旧格式)
        raw_builtin = p.get("builtinTools", [])
        if isinstance(raw_builtin, list):
            builtin_names = [n for n in raw_builtin if n]
        else:
            builtin_names = [n.strip() for n in str(raw_builtin).split(",") if n.strip()]

        raw_custom = p.get("customToolIds", [])
        if isinstance(raw_custom, list):
            custom_ids = [n for n in raw_custom if n]
        else:
            custom_ids = [n.strip() for n in str(raw_custom).split(",") if n.strip()]

        return build_agent_tools(builtin_names, custom_ids or None)

    async def _build_tools(self, p: dict[str, Any], context: ExecutionContext) -> list[dict]:
        """构建 OpenAI function calling 格式的 tools JSON 列表。"""
        agent_tools = self._get_agent_tools(p)
        return [t.to_openai_tool() for t in agent_tools]

    # ── Helper: 执行 Tool Calls ──────────────────────

    async def _execute_tool_calls(
        self,
        tool_calls: list[dict],
        p: dict[str, Any],
        context: ExecutionContext,
    ) -> list[dict]:
        """执行一组 tool_calls 并返回结果。"""
        agent_tools = self._get_agent_tools(p)
        results = []
        for tc in tool_calls:
            result = await execute_tool_call(agent_tools, tc)
            results.append(result)
        return results

    # ── Helper: 构建输出 ─────────────────────────────

    def _build_output(
        self,
        p: dict[str, Any],
        result: dict,
        messages: list[dict],
        duration: float,
        tool_results: list[dict] | None = None,
    ) -> NodeOutput:
        """根据 outputMode 构建 NodeOutput。"""
        output_mode = p.get("outputMode", "lastMessage")

        if output_mode == "fullHistory":
            items = [{"role": m["role"], "content": m.get("content", "")} for m in messages]
            return NodeOutput(items=items)

        if output_mode == "toolResults" and tool_results:
            return NodeOutput(items=tool_results)

        # lastMessage (default)
        content = result.get("content", "")

        # 尝试解析 JSON 响应
        response_format = p.get("responseFormat", "text")
        if response_format in ("json", "structured") and content:
            try:
                parsed = _json.loads(content)
                return NodeOutput(items=[{
                    "response": content,
                    "parsed": parsed,
                    "model": result.get("model", ""),
                    "usage": result.get("usage", {}),
                    "duration": duration,
                }])
            except _json.JSONDecodeError:
                pass

        return NodeOutput(items=[{
            "response": content,
            "model": result.get("model", ""),
            "usage": result.get("usage", {}),
            "duration": duration,
        }])
