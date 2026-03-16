"""
批次 4 国产大模型节点 — DeepSeek / 通义千问 / MiniMax / 豆包。
统一使用 OpenAI 兼容 API 格式，各节点预置 base_url 和模型列表。
"""

from __future__ import annotations

import json as _json
from typing import Any

from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
)
from core.workflow.registry import NodeType


async def _call_openai_compatible(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    """调用 OpenAI 兼容 API 并返回结果。"""
    import aiohttp

    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=payload, headers=headers,
                                timeout=aiohttp.ClientTimeout(total=120)) as resp:
            if resp.status != 200:
                text = await resp.text()
                return {"success": False, "error": f"API error {resp.status}: {text}"}
            data = await resp.json()
            choice = data.get("choices", [{}])[0]
            message = choice.get("message", {})
            usage = data.get("usage", {})
            return {
                "success": True,
                "content": message.get("content", ""),
                "role": message.get("role", "assistant"),
                "model": data.get("model", model),
                "usage": {
                    "prompt_tokens": usage.get("prompt_tokens", 0),
                    "completion_tokens": usage.get("completion_tokens", 0),
                    "total_tokens": usage.get("total_tokens", 0),
                },
                "finish_reason": choice.get("finish_reason", ""),
            }


def _build_user_prompt(template: str, inputs: list[dict]) -> str:
    """将输入数据注入 prompt 模板。
    如果模板中包含 {{ item.xxx }}，则替换。否则将输入 JSON 追加。
    """
    if not inputs:
        return template

    first = inputs[0]

    # 简单模板替换 {{ item.xxx }}
    import re
    def replacer(m: re.Match) -> str:
        key = m.group(1).strip()
        if key.startswith("item."):
            field = key[5:]
            return str(first.get(field, ""))
        return m.group(0)

    result = re.sub(r"\{\{\s*(.+?)\s*\}\}", replacer, template)

    # 如果模板没有变化且有数据，追加 JSON
    if result == template and first:
        result = template + "\n\n数据:\n" + _json.dumps(first, ensure_ascii=False, indent=2)

    return result


def _make_llm_properties(
    model_options: list[PropertyOption],
    default_model: str,
) -> list[NodeProperty]:
    """生成 LLM 节点的通用属性列表。"""
    return [
        NodeProperty(
            name="apiKey",
            display_name="API Key",
            type=PropertyType.STRING,
            default="",
            required=True,
            description="Model provider API key",
        ),
        NodeProperty(
            name="model",
            display_name="Model",
            type=PropertyType.OPTIONS,
            default=default_model,
            no_data_expression=True,
            options=model_options,
        ),
        NodeProperty(
            name="systemPrompt",
            display_name="System Prompt",
            type=PropertyType.STRING,
            default="",
            type_options=TypeOptions(rows=3),
            description="System instruction for the model",
        ),
        NodeProperty(
            name="userPrompt",
            display_name="User Prompt",
            type=PropertyType.STRING,
            default="",
            required=True,
            type_options=TypeOptions(rows=6),
            description="Use {{ item.fieldName }} to reference input data fields",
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
    ]


async def _llm_execute(
    node: WorkflowNode,
    inputs: list[dict],
    base_url: str,
) -> NodeOutput:
    """通用 LLM 节点执行逻辑。"""
    p = node.parameters
    api_key = p.get("apiKey", "")
    model = p.get("model", "")
    system_prompt = p.get("systemPrompt", "")
    user_template = p.get("userPrompt", "")
    temperature = float(p.get("temperature", 0.7) or 0.7)
    max_tokens = int(p.get("maxTokens", 2048) or 2048)

    if not api_key:
        return NodeOutput(items=[{"success": False, "error": "API Key is required"}])

    user_prompt = _build_user_prompt(user_template, inputs)

    result = await _call_openai_compatible(
        base_url=base_url,
        api_key=api_key,
        model=model,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return NodeOutput(items=[result])


# ── DeepSeek ──────────────────────────────────────────────────────────────────

class DeepseekNode(NodeType):
    """DeepSeek 大模型节点。"""

    description = NodeTypeDescription(
        name="deepseekAI",
        display_name="DeepSeek",
        description="Generate text using DeepSeek models",
        icon="Sparkles",
        group="ai",
        color="#4D6BFE",
        properties=_make_llm_properties(
            model_options=[
                PropertyOption("DeepSeek-V3",     "deepseek-chat"),
                PropertyOption("DeepSeek-R1",     "deepseek-reasoner"),
            ],
            default_model="deepseek-chat",
        ),
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        return await _llm_execute(node, inputs, "https://api.deepseek.com/v1")


# ── 通义千问 ──────────────────────────────────────────────────────────────────

class QwenNode(NodeType):
    """通义千问大模型节点。"""

    description = NodeTypeDescription(
        name="qwenAI",
        display_name="Qwen (通义千问)",
        description="Generate text using Alibaba Qwen models",
        icon="Sparkles",
        group="ai",
        color="#FF6A00",
        properties=_make_llm_properties(
            model_options=[
                PropertyOption("Qwen-Max",       "qwen-max"),
                PropertyOption("Qwen-Plus",      "qwen-plus"),
                PropertyOption("Qwen-Turbo",     "qwen-turbo"),
                PropertyOption("Qwen-Long",      "qwen-long"),
            ],
            default_model="qwen-plus",
        ),
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        return await _llm_execute(node, inputs, "https://dashscope.aliyuncs.com/compatible-mode/v1")


# ── MiniMax ───────────────────────────────────────────────────────────────────

class MinimaxNode(NodeType):
    """MiniMax 大模型节点。"""

    description = NodeTypeDescription(
        name="minimaxAI",
        display_name="MiniMax",
        description="Generate text using MiniMax models",
        icon="Sparkles",
        group="ai",
        color="#1D1D1F",
        properties=_make_llm_properties(
            model_options=[
                PropertyOption("MiniMax-M2.5",   "MiniMax-M2.5"),
                PropertyOption("MiniMax-Text-01", "MiniMax-Text-01"),
                PropertyOption("abab6.5s-chat",  "abab6.5s-chat"),
            ],
            default_model="MiniMax-M2.5",
        ),
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        return await _llm_execute(node, inputs, "https://api.minimax.chat/v1")


# ── 豆包 ─────────────────────────────────────────────────────────────────────

class DoubaoNode(NodeType):
    """字节跳动豆包大模型节点。"""

    description = NodeTypeDescription(
        name="doubaoAI",
        display_name="Doubao (豆包)",
        description="Generate text using ByteDance Doubao models",
        icon="Sparkles",
        group="ai",
        color="#00D084",
        properties=[
            NodeProperty(
                name="apiKey",
                display_name="API Key",
                type=PropertyType.STRING,
                default="",
                required=True,
                description="Volcano Engine API key",
            ),
            NodeProperty(
                name="endpointId",
                display_name="Endpoint ID",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="ep-20240101000000-xxxxx",
                description="Volcano Engine inference endpoint ID",
            ),
            NodeProperty(
                name="systemPrompt",
                display_name="System Prompt",
                type=PropertyType.STRING,
                default="",
                type_options=TypeOptions(rows=3),
            ),
            NodeProperty(
                name="userPrompt",
                display_name="User Prompt",
                type=PropertyType.STRING,
                default="",
                required=True,
                type_options=TypeOptions(rows=6),
                description="Use {{ item.fieldName }} to reference input data fields",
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
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        p = node.parameters
        api_key = p.get("apiKey", "")
        endpoint_id = p.get("endpointId", "")
        system_prompt = p.get("systemPrompt", "")
        user_template = p.get("userPrompt", "")
        temperature = float(p.get("temperature", 0.7) or 0.7)
        max_tokens = int(p.get("maxTokens", 2048) or 2048)

        if not api_key or not endpoint_id:
            return NodeOutput(items=[{"success": False, "error": "API Key and Endpoint ID are required"}])

        user_prompt = _build_user_prompt(user_template, inputs)

        result = await _call_openai_compatible(
            base_url="https://ark.cn-beijing.volces.com/api/v3",
            api_key=api_key,
            model=endpoint_id,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return NodeOutput(items=[result])
