"""
AgentForge — LLM Provider Registry

9 个支持的 LLM Provider 静态注册表。
单一数据源，供后端 dispatch 和前端 UI 使用。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ModelInfo:
    """Provider 提供的具体模型。"""
    id: str                    # 实际 model ID (如 "gpt-4o")
    name: str                  # 英文显示名
    name_zh: str               # 中文显示名
    context_window: int = 0    # 最大上下文 token
    is_default: bool = False   # 是否为该 Provider 推荐默认模型
    supports_reasoning: bool = False  # 是否支持深度推理 (Extended Thinking / R1)


@dataclass(frozen=True)
class ProviderInfo:
    """一个受支持的 LLM Provider。"""
    id: str                    # 内部 key (如 "openai", "anthropic")
    name: str                  # 英文显示名
    name_zh: str               # 中文显示名
    sdk: str                   # "anthropic" | "openai_compat"
    api_base: str              # Base URL (Anthropic 原生 SDK 为空)
    env_key: str               # 默认 API Key 环境变量名
    models: tuple[ModelInfo, ...] = ()
    supports_vision: bool = False  # 是否支持图片/多模态输入


# ── 9 个 Provider 定义 ──────────────────────────────────────

PROVIDERS: dict[str, ProviderInfo] = {
    "openai": ProviderInfo(
        id="openai",
        name="ChatGPT (OpenAI)",
        name_zh="ChatGPT",
        sdk="openai_compat",
        api_base="https://api.openai.com/v1",
        env_key="OPENAI_API_KEY",
        models=(
            ModelInfo("gpt-4o", "GPT-4o", "GPT-4o", 128000, is_default=True),
            ModelInfo("gpt-4o-mini", "GPT-4o Mini", "GPT-4o Mini", 128000),
            ModelInfo("gpt-4.1", "GPT-4.1", "GPT-4.1", 1047576),
            ModelInfo("gpt-4.1-mini", "GPT-4.1 Mini", "GPT-4.1 Mini", 1047576),
        ),
        supports_vision=True,
    ),
    "anthropic": ProviderInfo(
        id="anthropic",
        name="Claude (Anthropic)",
        name_zh="Claude",
        sdk="anthropic",
        api_base="",
        env_key="ANTHROPIC_API_KEY",
        models=(
            ModelInfo("claude-sonnet-4-5-20250929", "Claude Sonnet 4.5", "Claude Sonnet 4.5", 200000, is_default=True, supports_reasoning=True),
            ModelInfo("claude-haiku-4-5-20251001", "Claude Haiku 4.5", "Claude Haiku 4.5", 200000),
            ModelInfo("claude-opus-4-6", "Claude Opus 4.6", "Claude Opus 4.6", 200000, supports_reasoning=True),
        ),
        supports_vision=True,
    ),
    "gemini": ProviderInfo(
        id="gemini",
        name="Gemini (Google)",
        name_zh="Gemini",
        sdk="openai_compat",
        api_base="https://generativelanguage.googleapis.com/v1beta/openai",
        env_key="GEMINI_API_KEY",
        models=(
            ModelInfo("gemini-2.0-flash", "Gemini 2.0 Flash", "Gemini 2.0 Flash", 1048576, is_default=True),
            ModelInfo("gemini-2.5-pro-preview-05-06", "Gemini 2.5 Pro", "Gemini 2.5 Pro", 1048576),
        ),
        supports_vision=True,
    ),
    "deepseek": ProviderInfo(
        id="deepseek",
        name="DeepSeek",
        name_zh="DeepSeek (深度求索)",
        sdk="openai_compat",
        api_base="https://api.deepseek.com/v1",
        env_key="DEEPSEEK_API_KEY",
        models=(
            ModelInfo("deepseek-chat", "DeepSeek V3", "DeepSeek V3", 65536, is_default=True),
            ModelInfo("deepseek-reasoner", "DeepSeek R1", "DeepSeek R1", 65536, supports_reasoning=True),
        ),
    ),
    "doubao": ProviderInfo(
        id="doubao",
        name="Doubao (ByteDance)",
        name_zh="豆包 (字节跳动)",
        sdk="openai_compat",
        api_base="https://ark.cn-beijing.volces.com/api/v3",
        env_key="DOUBAO_API_KEY",
        models=(
            ModelInfo("doubao-1.5-pro-256k", "Doubao 1.5 Pro", "豆包 1.5 Pro", 256000, is_default=True),
            ModelInfo("doubao-1.5-lite-32k", "Doubao 1.5 Lite", "豆包 1.5 Lite", 32768),
        ),
    ),
    "qwen": ProviderInfo(
        id="qwen",
        name="Qwen (Alibaba)",
        name_zh="通义千问 (阿里)",
        sdk="openai_compat",
        api_base="https://dashscope.aliyuncs.com/compatible-mode/v1",
        env_key="DASHSCOPE_API_KEY",
        models=(
            ModelInfo("qwen-max", "Qwen Max", "千问 Max", 32768, is_default=True),
            ModelInfo("qwen-plus", "Qwen Plus", "千问 Plus", 131072),
            ModelInfo("qwen-turbo", "Qwen Turbo", "千问 Turbo", 131072),
        ),
    ),
    "kimi": ProviderInfo(
        id="kimi",
        name="Kimi (Moonshot)",
        name_zh="Kimi (月之暗面)",
        sdk="openai_compat",
        api_base="https://api.moonshot.cn/v1",
        env_key="KIMI_API_KEY",
        models=(
            ModelInfo("moonshot-v1-128k", "Moonshot V1 128K", "Kimi 128K", 128000, is_default=True),
            ModelInfo("moonshot-v1-32k", "Moonshot V1 32K", "Kimi 32K", 32768),
        ),
    ),
    "zhipu": ProviderInfo(
        id="zhipu",
        name="Zhipu (GLM)",
        name_zh="智谱 (GLM)",
        sdk="openai_compat",
        api_base="https://open.bigmodel.cn/api/paas/v4",
        env_key="ZHIPU_API_KEY",
        models=(
            ModelInfo("glm-4-plus", "GLM-4 Plus", "GLM-4 Plus", 128000, is_default=True),
            ModelInfo("glm-4-flash", "GLM-4 Flash", "GLM-4 Flash", 128000),
        ),
    ),
    "minimax": ProviderInfo(
        id="minimax",
        name="MiniMax",
        name_zh="MiniMax (稀宇)",
        sdk="openai_compat",
        api_base="https://api.minimax.io/v1",
        env_key="MINIMAX_API_KEY",
        models=(
            ModelInfo("MiniMax-M2.5", "MiniMax M2.5", "MiniMax M2.5", 1000000, is_default=True),
            ModelInfo("MiniMax-M2.5-Lightning", "MiniMax M2.5 Lightning", "MiniMax M2.5 快速版", 200000),
            ModelInfo("MiniMax-M2.1", "MiniMax M2.1", "MiniMax M2.1", 196608),
            ModelInfo("MiniMax-Text-01", "MiniMax Text 01", "MiniMax Text 01", 1000000),
        ),
    ),
}


# ── 查询函数 ────────────────────────────────────────────────

def get_provider(provider_id: str) -> ProviderInfo | None:
    """按 ID 查找 Provider。"""
    return PROVIDERS.get(provider_id)


def get_all_providers() -> list[ProviderInfo]:
    """返回所有 Provider（按 ID 排序）。"""
    return sorted(PROVIDERS.values(), key=lambda p: p.id)


def get_provider_models(provider_id: str) -> list[ModelInfo]:
    """获取指定 Provider 的模型列表。"""
    p = PROVIDERS.get(provider_id)
    return list(p.models) if p else []


def get_default_model(provider_id: str) -> ModelInfo | None:
    """获取指定 Provider 的默认模型。"""
    for m in get_provider_models(provider_id):
        if m.is_default:
            return m
    models = get_provider_models(provider_id)
    return models[0] if models else None


def provider_registry_to_dict() -> list[dict]:
    """序列化 Provider Registry 供 API 返回给前端。"""
    result = []
    for p in PROVIDERS.values():
        result.append({
            "id": p.id,
            "name": p.name,
            "name_zh": p.name_zh,
            "env_key": p.env_key,
            "models": [
                {
                    "id": m.id,
                    "name": m.name,
                    "name_zh": m.name_zh,
                    "is_default": m.is_default,
                    "supports_reasoning": m.supports_reasoning,
                }
                for m in p.models
            ],
        })
    return result
