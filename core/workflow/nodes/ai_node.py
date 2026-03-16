"""
AI 节点 — 调用系统 LLM 进行文本生成、分类、提取、路由。

增强能力:
  - autoContext: 自动将上游 AI 节点的输出注入 prompt 上下文
  - processMode: 支持逐条 AI 处理（eachItem）或批量处理（allAtOnce）
  - 零配置: 使用系统内置 LLM，无需单独配置 API Key
"""

from __future__ import annotations

import json as _json
import logging
from typing import Any

from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
    ConnectionType,
)
from core.workflow.registry import NodeType

logger = logging.getLogger(__name__)

# AI 节点类型名列表，用于 autoContext 识别上游 AI 输出
_AI_NODE_TYPES = {"ai", "aiAgent", "deepseek", "qwen", "minimax", "doubao"}


def _collect_upstream_ai_context(
    node_id: str,
    workflow: Any,
    node_outputs: dict[str, list[dict]],
) -> str:
    """
    递归收集当前节点所有上游 AI 节点的输出，构建上下文字符串。

    按拓扑顺序（从远到近）排列，避免重复。
    """
    if not workflow or not node_outputs:
        return ""

    visited: set[str] = set()
    ai_contexts: list[tuple[str, str]] = []  # [(node_name, output_text), ...]

    def _walk(nid: str) -> None:
        if nid in visited:
            return
        visited.add(nid)
        upstreams = workflow.get_upstream(nid)
        for up_node in upstreams:
            _walk(up_node.id)
            # 检查是否是 AI 节点
            if up_node.type in _AI_NODE_TYPES:
                items = node_outputs.get(up_node.id, [])
                if items:
                    # 提取 AI 输出文本
                    for item in items:
                        text = (
                            item.get("output")
                            or item.get("response")
                            or item.get("summary")
                            or item.get("category")
                            or item.get("route")
                            or ""
                        )
                        if text and (up_node.name, str(text)) not in ai_contexts:
                            ai_contexts.append((up_node.name, str(text)))

    _walk(node_id)

    if not ai_contexts:
        return ""

    parts = []
    for name, text in ai_contexts:
        # 限制每个上游输出最多 2000 字符
        truncated = text[:2000]
        if len(text) > 2000:
            truncated += "...(truncated)"
        parts.append(f"[{name}]\n{truncated}")

    return "\n\n".join(parts)


class AiNode(NodeType):
    description = NodeTypeDescription(
        name="ai",
        display_name="AI",
        description="Call AI for text generation, classification, extraction, or routing",
        icon="Bot",
        group="transform",
        color="#8B5CF6",
        subtitle="{{ $parameter.operation }}",
        properties=[
            NodeProperty(
                name="operation",
                display_name="Operation",
                type=PropertyType.OPTIONS,
                default="generate",
                no_data_expression=True,
                options=[
                    PropertyOption("Generate", "generate", "Generate text using AI"),
                    PropertyOption("Classify", "classify", "Classify text into categories"),
                    PropertyOption("Extract", "extract", "Extract structured data from text"),
                    PropertyOption("Summarize", "summarize", "Summarize long text"),
                    PropertyOption("Route", "route", "Route input based on intent"),
                ],
            ),
            # Generate
            NodeProperty(
                name="prompt",
                display_name="Prompt",
                type=PropertyType.STRING,
                default="",
                required=True,
                type_options=TypeOptions(rows=4),
                description="The prompt to send to AI. Use {{ $input.item.xxx }} to reference input data.",
                display_options=DisplayOptions(show={"operation": ["generate"]}),
            ),
            # Classify / Extract / Summarize / Route — 共用 inputText
            NodeProperty(
                name="inputText",
                display_name="Input Text",
                type=PropertyType.STRING,
                default="{{ $input.item.text }}",
                required=True,
                type_options=TypeOptions(rows=3),
                description="The text to process",
                display_options=DisplayOptions(show={"operation": ["classify", "extract", "summarize", "route"]}),
            ),
            NodeProperty(
                name="categories",
                display_name="Categories",
                type=PropertyType.STRING,
                default="",
                placeholder="positive, negative, neutral",
                description="Comma-separated list of categories",
                display_options=DisplayOptions(show={"operation": ["classify"]}),
            ),
            # Extract
            NodeProperty(
                name="extractionSchema",
                display_name="Extraction Schema",
                type=PropertyType.JSON,
                default='{\n  "name": "string",\n  "email": "string"\n}',
                description="JSON schema defining fields to extract",
                display_options=DisplayOptions(show={"operation": ["extract"]}),
            ),
            # Summarize
            NodeProperty(
                name="maxLength",
                display_name="Max Length",
                type=PropertyType.NUMBER,
                default=200,
                description="Maximum summary length in characters",
                type_options=TypeOptions(min_value=50, max_value=5000),
                display_options=DisplayOptions(show={"operation": ["summarize"]}),
            ),
            # Route
            NodeProperty(
                name="routes",
                display_name="Routes",
                type=PropertyType.STRING,
                default="",
                placeholder="inquiry, complaint, feedback, other",
                description="Comma-separated route names for intent classification",
                display_options=DisplayOptions(show={"operation": ["route"]}),
            ),

            # ── 增强功能 ────────────────────────────────
            NodeProperty(
                name="processMode",
                display_name="Process Mode",
                type=PropertyType.OPTIONS,
                default="allAtOnce",
                no_data_expression=True,
                options=[
                    PropertyOption("All at Once", "allAtOnce", "Process all items in a single AI call"),
                    PropertyOption("Each Item", "eachItem", "Call AI separately for each input item"),
                ],
                description="How to handle multiple input items",
            ),
            NodeProperty(
                name="autoContext",
                display_name="Auto Context",
                type=PropertyType.BOOLEAN,
                default=False,
                description="Automatically include upstream AI nodes' outputs as context in the prompt",
            ),
            NodeProperty(
                name="systemPrompt",
                display_name="System Prompt",
                type=PropertyType.STRING,
                default="",
                type_options=TypeOptions(rows=3),
                description="Optional system prompt to set AI behavior",
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        operation = params.get("operation", "generate")
        process_mode = params.get("processMode", "allAtOnce")
        auto_context = params.get("autoContext", False)

        # 构建自动上下文（如果开启）
        context_text = ""
        if auto_context:
            node_outputs = getattr(context, "_node_outputs", None) or {}
            context_text = _collect_upstream_ai_context(
                node.id, context.workflow, node_outputs,
            )

        if process_mode == "eachItem" and len(inputs) > 1:
            # 逐条处理模式
            all_results: list[dict] = []
            for item in inputs:
                result = await self._process_single(
                    params, operation, item, context, context_text,
                )
                all_results.append(result)
            return NodeOutput(items=all_results)
        else:
            # 批量处理（默认）— 使用第一个 item 的数据
            item = inputs[0] if inputs else {}
            result = await self._process_single(
                params, operation, item, context, context_text,
            )
            return NodeOutput(items=[result])

    async def _process_single(
        self,
        params: dict,
        operation: str,
        item: dict,
        context: ExecutionContext,
        auto_context_text: str,
    ) -> dict:
        """处理单条数据项。"""
        instruction = self._build_instruction(params, operation, item)

        # 注入自动上下文
        if auto_context_text:
            instruction = (
                f"以下是上游步骤的处理结果，请参考:\n\n"
                f"{auto_context_text}\n\n"
                f"---\n\n"
                f"{instruction}"
            )

        # 调用系统 LLM
        output_text = await self._call_ai(instruction, params, context)

        # 构建输出
        return self._build_result(operation, output_text, item)

    def _build_instruction(self, params: dict, operation: str, item: dict) -> str:
        """根据 operation 和 item 数据构建指令。"""
        if operation == "generate":
            prompt = params.get("prompt", "")
            # 如果 prompt 中没有显式引用 item 数据，追加 item 作为上下文
            if item and "{{ " not in prompt:
                # 过滤掉内部字段
                clean = {k: v for k, v in item.items() if not k.startswith("_")}
                if clean:
                    return f"{prompt}\n\nInput data:\n{_json.dumps(clean, ensure_ascii=False, indent=2)}"
            return prompt

        elif operation == "classify":
            text = params.get("inputText", "")
            if not text and item:
                text = item.get("text", "") or _json.dumps(item, ensure_ascii=False)
            categories = params.get("categories", "")
            return (
                f"Classify the following text into one of these categories: [{categories}].\n\n"
                f"Text: {text}\n\nRespond with ONLY the category name."
            )

        elif operation == "extract":
            text = params.get("inputText", "")
            if not text and item:
                text = item.get("text", "") or _json.dumps(item, ensure_ascii=False)
            schema = params.get("extractionSchema", "{}")
            return (
                f"Extract structured data from the following text according to this schema: {schema}\n\n"
                f"Text: {text}\n\nRespond with ONLY valid JSON matching the schema."
            )

        elif operation == "summarize":
            text = params.get("inputText", "")
            if not text and item:
                text = item.get("text", "") or _json.dumps(item, ensure_ascii=False)
            max_len = params.get("maxLength", 200)
            return (
                f"Summarize the following text in {max_len} characters or less.\n\n"
                f"Text: {text}"
            )

        elif operation == "route":
            text = params.get("inputText", "")
            if not text and item:
                text = item.get("text", "") or _json.dumps(item, ensure_ascii=False)
            routes = params.get("routes", "")
            return (
                f"Determine the intent of the following text. Choose exactly one from: [{routes}].\n\n"
                f"Text: {text}\n\nRespond with ONLY the route name."
            )

        return ""

    async def _call_ai(self, instruction: str, params: dict, context: ExecutionContext) -> str:
        """调用系统 LLM。"""
        if not context.ai_generate:
            return f"[AI not configured] {instruction[:100]}"

        system = params.get("systemPrompt", "")

        try:
            llm = context.ai_generate
            # 适配 ResilientLLMClient.chat() 接口
            if hasattr(llm, "chat"):
                messages = [{"role": "user", "content": instruction}]
                resp = await llm.chat(
                    model_alias="default",
                    system=system,
                    messages=messages,
                )
                # ResilientLLMClient.chat() 返回 LLMResponse
                if hasattr(resp, "content"):
                    return resp.content or ""
                return str(resp)
            # 兼容简单函数接口
            elif callable(llm):
                result = await llm(
                    instruction=instruction,
                    system_prompt=system,
                )
                return result if isinstance(result, str) else str(result)
            else:
                return f"[AI client type not supported: {type(llm).__name__}]"
        except Exception as e:
            logger.error("AI call failed: %s", e)
            raise RuntimeError(f"AI call failed: {e}")

    def _build_result(self, operation: str, output_text: str, item: dict) -> dict:
        """根据 operation 构建输出 dict。"""
        if operation == "extract":
            try:
                parsed = _json.loads(output_text)
                return {**parsed, "_operation": operation}
            except _json.JSONDecodeError:
                pass

        if operation == "classify":
            return {"category": output_text.strip(), "_operation": operation, **{k: v for k, v in item.items() if not k.startswith("_")}}
        elif operation == "route":
            return {"route": output_text.strip(), "_operation": operation, **{k: v for k, v in item.items() if not k.startswith("_")}}
        elif operation == "summarize":
            return {"summary": output_text.strip(), "_operation": operation}

        return {"output": output_text, "_operation": operation}
