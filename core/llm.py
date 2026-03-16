"""
AgentForge V5 — 高可用 LLM 调用客户端

核心能力:
- 三级模型自动降级 (Tier 1 → Tier 2 → Tier 3)
- 支持 9 个 Provider: ChatGPT, Claude, Gemini, DeepSeek, 豆包, 千问, Kimi, 智普, Minimax
- Anthropic 原生 SDK + OpenAI 兼容接口 (其余 8 家)
- 基于任务复杂度的模型路由
- API Key 轮换 + 冷却机制
- Token 消耗自动记录
- 流式响应支持
- 向后兼容: 无 tiers 配置时回退到 Legacy 模式
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import anthropic
import openai

from core.models import ForgeConfig
from guardrails.budget import BudgetGuard
from observability.token_tracker import TokenTracker

logger = logging.getLogger(__name__)


@dataclass
class LLMResponse:
    """LLM 调用结果。"""
    content: str
    model: str                  # 实际使用的 model ID
    provider: str               # "anthropic" | "deepseek" | "qwen"
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    finish_reason: str = ""
    duration: float = 0.0       # 秒
    tool_calls: list[dict] = field(default_factory=list)
    reasoning_content: str = ""  # 深度推理过程 (Extended Thinking / R1)
    reasoning_tokens: int = 0    # 推理消耗的 token


class LLMError(Exception):
    """LLM 调用错误。"""


class BudgetExhaustedError(LLMError):
    """预算耗尽。"""


class AllProvidersFailedError(LLMError):
    """所有提供商均失败。"""


class ResilientLLMClient:
    """
    高可用 LLM 调用客户端。

    用法:
        client = ResilientLLMClient(forge_config, token_tracker, budget_guard)
        resp = await client.chat("sonnet", system="你是助手", messages=[...])
        async for chunk in client.stream("haiku", system="...", messages=[...]):
            print(chunk, end="")
    """

    def __init__(
        self,
        forge_config: ForgeConfig,
        token_tracker: TokenTracker,
        budget_guard: BudgetGuard,
    ):
        self.config = forge_config
        self.tracker = token_tracker
        self.budget = budget_guard

        llm_cfg = forge_config.llm
        self.routing: dict = llm_cfg.get("routing", {})
        self.cooldown_seconds: int = llm_cfg.get("cooldown_seconds", 300)
        # V6.2: 服务器错误使用更短的冷却时间（可配置，默认60s）
        self.server_error_cooldown: int = llm_cfg.get("server_error_cooldown_seconds", 60)

        # 检测模式: Tier 模式 vs Legacy 模式
        self._tiers_config: dict | None = llm_cfg.get("tiers")
        self._use_tiers: bool = (
            self._tiers_config is not None
            and "tier1" in (self._tiers_config or {})
        )

        if self._use_tiers:
            # Tier 模式: 三级模型配置
            self._tier_chain: list[dict] = []
            self._build_tier_chain()
            self.providers: dict = {}
            self.fallback_chain: list[str] = []
        else:
            # Legacy 模式: 原有配置
            self._tier_chain: list[dict] = []
            self.providers: dict = llm_cfg.get("providers", {})
            self.fallback_chain: list[str] = llm_cfg.get("fallback_chain", [])

        # 模型别名 → (provider, model_id) 映射表
        self._alias_map: dict[str, tuple[str, str]] = {}
        self._build_alias_map()

        # API Key 轮换状态: tier模式按 tier_key 索引，legacy模式按 provider 索引
        self._key_state: dict[str, dict] = {}
        self._init_key_state()

        # 提供商/Tier 冷却: {key: expire_time}
        self._provider_cooldowns: dict[str, float] = {}

    # ── 初始化 ────────────────────────────────────────────

    def _build_tier_chain(self) -> None:
        """从配置构建有序 Tier 链。Tier 1 始终包含。"""
        from core.provider_registry import get_provider

        tiers_cfg = self._tiers_config or {}

        for tier_key in ("tier1", "tier2", "tier3"):
            tier = tiers_cfg.get(tier_key)
            if not tier:
                continue
            # Tier 2/3 需要 enabled=True
            if tier_key != "tier1" and not tier.get("enabled", False):
                continue

            provider_id = tier.get("provider", "")
            model_id = tier.get("model", "")
            api_key_env = tier.get("api_key_env", "")

            # 从 Provider Registry 获取元信息
            provider_info = get_provider(provider_id)
            sdk = provider_info.sdk if provider_info else "openai_compat"
            api_base = provider_info.api_base if provider_info else ""

            # 未指定 env 时使用 Registry 默认值
            if not api_key_env and provider_info:
                api_key_env = provider_info.env_key

            # 允许配置覆盖 api_base（如代理地址）
            api_base = tier.get("api_base", api_base)

            self._tier_chain.append({
                "tier": tier_key,
                "provider": provider_id,
                "model": model_id,
                "api_key_env": api_key_env,
                "sdk": sdk,
                "api_base": api_base,
            })

        if not self._tier_chain:
            logger.error("无有效 Tier 配置，tier1 是必选项")

        logger.info(
            "Tier chain: %s",
            [(t["tier"], t["provider"], t["model"]) for t in self._tier_chain],
        )

    def _build_alias_map(self) -> None:
        """构建模型别名映射表。"""
        if self._use_tiers:
            # Tier 模式: 注册 tier1/tier2/tier3 + 抽象别名
            for tier_info in self._tier_chain:
                tier_key = tier_info["tier"]
                provider = tier_info["provider"]
                model_id = tier_info["model"]
                self._alias_map[tier_key] = (provider, model_id)

                # Tier 1 额外注册抽象别名
                if tier_key == "tier1":
                    self._alias_map["default"] = (provider, model_id)
                    self._alias_map["fast"] = (provider, model_id)
                    self._alias_map["strong"] = (provider, model_id)

                # 裸 model_id 也可直接访问
                self._alias_map[model_id] = (provider, model_id)
        else:
            # Legacy 模式: 从 providers.*.models 构建
            for provider_name, provider_cfg in self.providers.items():
                models = provider_cfg.get("models", {})
                for alias, model_id in models.items():
                    self._alias_map[alias] = (provider_name, model_id)

        logger.debug("模型别名映射: %s", self._alias_map)

    def _init_key_state(self) -> None:
        """初始化 API Key 轮换状态。"""
        if self._use_tiers:
            # Tier 模式: 按 tier_key 索引（允许同 Provider 不同 Key）
            for tier_info in self._tier_chain:
                tier_key = tier_info["tier"]
                env_name = tier_info["api_key_env"]
                val = os.environ.get(env_name, "")
                self._key_state[tier_key] = {
                    "keys": [val] if val else [],
                    "index": 0,
                    "cooldowns": {},
                    "provider": tier_info["provider"],
                }
                if not val:
                    logger.warning("Tier %s 未找到 API Key (env: %s)", tier_key, env_name)
        else:
            # Legacy 模式
            for provider_name, provider_cfg in self.providers.items():
                keys: list[str] = []
                for key_ref in provider_cfg.get("api_keys", []):
                    env_name = key_ref.get("env", "") if isinstance(key_ref, dict) else str(key_ref)
                    val = os.environ.get(env_name, "")
                    if val:
                        keys.append(val)
                self._key_state[provider_name] = {
                    "keys": keys,
                    "index": 0,
                    "cooldowns": {},
                }

    # ── 模型解析 ──────────────────────────────────────────

    def resolve_model(self, alias: str) -> tuple[str, str]:
        """
        解析模型别名为 (provider, model_id)。

        Tier 模式: 支持 tier1/tier2/tier3, default/fast/strong, 以及直接 model_id。
                   未识别的别名自动回退到 tier1。
        Legacy 模式: 支持 haiku/sonnet/opus, provider 名称, 直接 model_id。
        """
        if alias in self._alias_map:
            return self._alias_map[alias]

        if self._use_tiers:
            # Tier 模式: 未识别的别名回退到 tier1（兼容 "haiku"/"sonnet" 等硬编码）
            logger.debug("Tier 模式: 别名 '%s' 未注册，回退到 tier1", alias)
            tier1 = self._alias_map.get("tier1")
            if tier1:
                return tier1
            return self._alias_map.get("default", ("", ""))

        # Legacy 模式: 尝试匹配 provider 名称 (如 "deepseek" → deepseek.default)
        if alias in self.providers:
            models = self.providers[alias].get("models", {})
            default_model = models.get("default", "")
            if default_model:
                return alias, default_model

        # Legacy 模式: 直接当作 model_id，尝试反查 provider
        for provider_name, provider_cfg in self.providers.items():
            for _, model_id in provider_cfg.get("models", {}).items():
                if model_id == alias:
                    return provider_name, model_id

        raise LLMError(f"无法解析模型: {alias}")

    def route_model(self, complexity: str = "standard") -> str:
        """
        根据任务复杂度路由到模型别名。

        Args:
            complexity: "simple" | "standard" | "complex" | "quality_scoring"
        """
        key = f"{complexity}_tasks" if complexity != "quality_scoring" else "quality_scoring"
        default = "default" if self._use_tiers else self.routing.get("standard_tasks", "sonnet")
        return self.routing.get(key, default)

    # ── API Key 管理 ──────────────────────────────────────

    def _get_api_key(self, provider: str) -> str | None:
        """获取可用的 API Key（支持轮换和冷却）。"""
        state = self._key_state.get(provider, {})
        keys = state.get("keys", [])
        if not keys:
            return None

        cooldowns = state.get("cooldowns", {})
        now = time.time()

        # 从当前 index 开始找可用 key
        for i in range(len(keys)):
            idx = (state["index"] + i) % len(keys)
            key = keys[idx]
            expire = cooldowns.get(key, 0)
            if now >= expire:
                state["index"] = (idx + 1) % len(keys)  # 下次从下一个开始
                return key

        logger.warning("Provider %s 所有 API Key 都在冷却中", provider)
        return None

    def _cooldown_key(self, provider: str, key: str) -> None:
        """将某个 Key 标记为冷却。"""
        state = self._key_state.get(provider, {})
        cooldowns = state.get("cooldowns", {})
        cooldowns[key] = time.time() + self.cooldown_seconds
        logger.warning("API Key 已冷却: provider=%s, cooldown=%ds", provider, self.cooldown_seconds)

    def _cooldown_provider(self, provider: str, *, is_server_error: bool = False) -> None:
        """
        将整个 provider 标记为冷却。

        服务器错误（500/502/503）使用更短的冷却时间，
        因为这类错误通常是暂时性的，不需要等待太久。
        """
        duration = self.server_error_cooldown if is_server_error else self.cooldown_seconds
        self._provider_cooldowns[provider] = time.time() + duration
        logger.warning(
            "Provider 已冷却: %s, cooldown=%ds (%s)",
            provider, duration,
            "server_error" if is_server_error else "rate_limit",
        )

    def _is_provider_available(self, provider: str) -> bool:
        """检查 provider 是否可用（不在冷却中且有可用 key）。"""
        expire = self._provider_cooldowns.get(provider, 0)
        if time.time() < expire:
            return False
        return self._get_api_key(provider) is not None

    def has_available_vision_model(self) -> bool:
        """
        检查当前可用的模型链中是否有 **任何一个** 支持 vision 的模型。

        遍历所有 tier/fallback，只要有任意一个可用的 provider 支持 vision 就返回 True。
        这确保了即使 tier1 不支持 vision，但 tier2/tier3 支持时，
        图片仍然会被保留在消息中（fallback 到支持 vision 的 tier 时可用）。
        """
        from core.provider_registry import get_provider as _get_provider

        if self._use_tiers:
            for tier_info in self._tier_chain:
                tier_key = tier_info["tier"]
                if self._is_provider_available(tier_key):
                    provider_info = _get_provider(tier_info["provider"])
                    if provider_info and provider_info.supports_vision:
                        return True
        else:
            for alias in self.fallback_chain:
                provider, _ = self.resolve_model(alias)
                if self._is_provider_available(provider):
                    provider_info = _get_provider(provider)
                    if provider_info and provider_info.supports_vision:
                        return True

        return False

    def supports_reasoning(self, model_alias: str) -> bool:
        """检查指定模型别名是否支持深度推理。"""
        from core.provider_registry import get_provider as _get_provider
        try:
            provider, model_id = self.resolve_model(model_alias)
        except LLMError:
            return False
        provider_info = _get_provider(provider)
        if not provider_info:
            return False
        for m in provider_info.models:
            if m.id == model_id:
                return m.supports_reasoning
        return False

    @staticmethod
    def _effective_thinking_budget(provider: str, model_id: str, thinking_budget: int) -> int:
        """如果模型不支持推理，返回 0（静默降级）。"""
        if thinking_budget <= 0:
            return 0
        from core.provider_registry import get_provider as _get_provider
        provider_info = _get_provider(provider)
        if not provider_info:
            return 0
        for m in provider_info.models:
            if m.id == model_id and m.supports_reasoning:
                return thinking_budget
        return 0

    # ── 核心调用 ──────────────────────────────────────────

    async def chat(
        self,
        model_alias: str,
        system: str = "",
        messages: list[dict] | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        tools: list[dict] | None = None,
        agent_id: str = "",
        mission_id: str = "",
        thinking_budget: int = 0,
        web_search: bool = False,
    ) -> LLMResponse:
        """
        非流式调用 LLM。

        Args:
            model_alias: 模型别名 (如 "sonnet") 或实际 model ID
            system: system prompt
            messages: 对话消息列表 [{"role": "user", "content": "..."}]
            temperature: 采样温度
            max_tokens: 最大输出 token
            tools: 工具定义列表 (Anthropic tool_use 格式)
            agent_id: 调用方 Agent ID (用于记录)
            mission_id: 关联任务 ID
            thinking_budget: 深度推理 token 预算, >0 启用推理 (Extended Thinking / R1)

        Returns:
            LLMResponse
        """
        if messages is None:
            messages = []

        # 预算检查
        budget_result = await self.budget.check(model_alias)
        if not budget_result.allowed:
            raise BudgetExhaustedError(budget_result.reason)
        if budget_result.suggested_model:
            logger.info("预算降级: %s → %s", model_alias, budget_result.suggested_model)
            model_alias = budget_result.suggested_model

        # 构建尝试链: Tier 模式 [tier1, tier2, tier3] / Legacy 模式 [primary + fallback]
        attempt_chain = self._build_attempt_chain(model_alias)
        errors: list[str] = []

        for alias in attempt_chain:
            try:
                provider, model_id = self.resolve_model(alias)
            except LLMError:
                errors.append(f"{alias}: 无法解析模型")
                continue

            # Tier 模式按 tier_key 检查可用性，Legacy 按 provider
            key_ref = alias if self._use_tiers else provider
            if not self._is_provider_available(key_ref):
                errors.append(f"{alias}: provider {provider} 不可用")
                continue

            # P2 Task 5: 指数退避重试 — 每个 entry 最多重试 2 次
            _max_retries = 2
            for retry_idx in range(_max_retries):
                try:
                    response = await self._dispatch_call(
                        provider=provider,
                        model_id=model_id,
                        system=system,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tools=tools,
                        stream=False,
                        tier_key=alias if self._use_tiers else "",
                        thinking_budget=thinking_budget,
                        web_search=web_search,
                    )

                    # 记录 token
                    await self.tracker.record(
                        agent_id=agent_id,
                        model=model_id,
                        provider=provider,
                        input_tokens=response.input_tokens,
                        output_tokens=response.output_tokens,
                        mission_id=mission_id,
                        duration=response.duration,
                    )

                    return response

                except Exception as e:
                    error_msg = f"{alias} ({provider}/{model_id}): {type(e).__name__}: {e}"
                    errors.append(error_msg)
                    logger.error("LLM 调用失败: %s", error_msg)

                    # 持久性错误（余额不足等）→ 长时间冷却，立即跳到下一 tier
                    if self._is_permanent_provider_error(e):
                        self._cooldown_provider(key_ref, is_server_error=False)
                        logger.warning("Provider %s 持久性错误（余额不足），冷却 %ds",
                                       alias, self.cooldown_seconds)
                        break

                    is_transient = self._is_rate_limit_error(e) or self._is_provider_error(e)

                    # 判断是否需要冷却（区分限流 vs 服务器错误的冷却时长）
                    if self._is_rate_limit_error(e):
                        api_key = self._get_api_key(key_ref)
                        if api_key:
                            self._cooldown_key(key_ref, api_key)
                    elif self._is_provider_error(e):
                        self._cooldown_provider(key_ref, is_server_error=True)

                    # P2: 瞬态错误且还有重试次数 → 退避后重试同一 entry
                    if is_transient and retry_idx < _max_retries - 1:
                        wait = min(2 ** retry_idx * 1.0, 30.0)
                        logger.warning("LLM %s 暂时不可用, %.1fs 后重试 (%d/%d): %s",
                                       alias, wait, retry_idx + 1, _max_retries - 1, e)
                        await asyncio.sleep(wait)
                        continue

                    break  # 非瞬态错误或重试次数用尽 → 切换下一个 entry

        raise AllProvidersFailedError(
            f"所有模型均调用失败:\n" + "\n".join(f"  - {e}" for e in errors)
        )

    async def stream(
        self,
        model_alias: str,
        system: str = "",
        messages: list[dict] | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        agent_id: str = "",
        mission_id: str = "",
        thinking_budget: int = 0,
        web_search: bool = False,
    ) -> AsyncIterator[str | dict]:
        """
        流式调用 LLM，逐块产出文本或推理事件。

        yield str  — 文本增量
        yield dict — 推理事件 {"type": "reasoning", "content": "..."}
                     或 token 统计 {"input_tokens": ..., "output_tokens": ...}

        调用结束后自动记录 token 消耗。
        """
        if messages is None:
            messages = []

        budget_result = await self.budget.check(model_alias)
        if not budget_result.allowed:
            raise BudgetExhaustedError(budget_result.reason)
        if budget_result.suggested_model:
            model_alias = budget_result.suggested_model

        attempt_chain = self._build_attempt_chain(model_alias)
        errors: list[str] = []

        for alias in attempt_chain:
            try:
                provider, model_id = self.resolve_model(alias)
            except LLMError:
                continue

            key_ref = alias if self._use_tiers else provider
            if not self._is_provider_available(key_ref):
                continue

            # P2 Task 5: 指数退避重试 — 流式调用
            _max_retries = 2
            for retry_idx in range(_max_retries):
                try:
                    # 流式分发
                    collected_text = ""
                    input_tokens = 0
                    output_tokens = 0
                    start = time.time()

                    # 计算有效推理预算（静默降级）
                    effective_budget = self._effective_thinking_budget(
                        provider, model_id, thinking_budget,
                    )

                    async for chunk_data in self._dispatch_stream(
                        provider=provider,
                        model_id=model_id,
                        system=system,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tier_key=alias if self._use_tiers else "",
                        thinking_budget=effective_budget,
                        web_search=web_search,
                    ):
                        if isinstance(chunk_data, dict):
                            if chunk_data.get("type") == "reasoning":
                                # 推理事件 → 直接转发给调用方
                                yield chunk_data
                            else:
                                # token 统计信息
                                input_tokens = chunk_data.get("input_tokens", 0)
                                output_tokens = chunk_data.get("output_tokens", 0)
                        else:
                            collected_text += chunk_data
                            yield chunk_data

                    duration = time.time() - start

                    # 记录 token
                    await self.tracker.record(
                        agent_id=agent_id,
                        model=model_id,
                        provider=provider,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        mission_id=mission_id,
                        duration=duration,
                    )
                    return

                except Exception as e:
                    error_msg = f"{alias}: {type(e).__name__}: {e}"
                    errors.append(error_msg)
                    logger.error("LLM 流式调用失败: %s", error_msg)

                    # 持久性错误（余额不足等）→ 长时间冷却，立即跳到下一 tier
                    if self._is_permanent_provider_error(e):
                        self._cooldown_provider(key_ref, is_server_error=False)
                        logger.warning("Provider %s 持久性错误（余额不足），冷却 %ds",
                                       alias, self.cooldown_seconds)
                        break

                    is_transient = self._is_rate_limit_error(e) or self._is_provider_error(e)

                    if self._is_rate_limit_error(e):
                        api_key = self._get_api_key(key_ref)
                        if api_key:
                            self._cooldown_key(key_ref, api_key)
                    elif self._is_provider_error(e):
                        self._cooldown_provider(key_ref, is_server_error=True)

                    # P2: 瞬态错误且还有重试次数 → 退避后重试
                    if is_transient and retry_idx < _max_retries - 1:
                        wait = min(2 ** retry_idx * 1.0, 30.0)
                        logger.warning("LLM 流式 %s 暂时不可用, %.1fs 后重试 (%d/%d): %s",
                                       alias, wait, retry_idx + 1, _max_retries - 1, e)
                        await asyncio.sleep(wait)
                        continue

                    break  # 切换下一个 entry

        raise AllProvidersFailedError(
            f"流式调用所有模型均失败:\n" + "\n".join(f"  - {e}" for e in errors)
        )

    # ── 分发层 ────────────────────────────────────────────

    async def _dispatch_call(
        self,
        provider: str,
        model_id: str,
        system: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
        tools: list[dict] | None,
        stream: bool,
        tier_key: str = "",
        thinking_budget: int = 0,
        web_search: bool = False,
    ) -> LLMResponse:
        """根据 provider 分发到对应的 SDK 调用。"""
        # 推理降级: 如果模型不支持推理，静默忽略 thinking_budget
        effective_budget = self._effective_thinking_budget(provider, model_id, thinking_budget)

        # Tier 模式: 从 tier_chain 获取 SDK 类型和 api_base
        if self._use_tiers and tier_key:
            tier_info = next((t for t in self._tier_chain if t["tier"] == tier_key), None)
            if tier_info and tier_info["sdk"] == "anthropic":
                return await self._call_anthropic(
                    model_id, system, messages, temperature, max_tokens, tools,
                    key_ref=tier_key, thinking_budget=effective_budget,
                )
            else:
                api_base = tier_info["api_base"] if tier_info else ""
                return await self._call_openai_compat(
                    provider, model_id, system, messages, temperature, max_tokens, tools,
                    api_base_override=api_base, key_ref=tier_key,
                    thinking_budget=effective_budget, web_search=web_search,
                )

        # Legacy 模式
        if provider == "anthropic":
            return await self._call_anthropic(
                model_id, system, messages, temperature, max_tokens, tools,
                thinking_budget=effective_budget,
            )
        else:
            return await self._call_openai_compat(
                provider, model_id, system, messages, temperature, max_tokens, tools,
                thinking_budget=effective_budget, web_search=web_search,
            )

    async def _dispatch_stream(
        self,
        provider: str,
        model_id: str,
        system: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
        tier_key: str = "",
        thinking_budget: int = 0,
        web_search: bool = False,
    ) -> AsyncIterator[str | dict]:
        """流式分发。产出 str(文本块) 或 dict(token统计/推理内容)。"""
        effective_budget = self._effective_thinking_budget(provider, model_id, thinking_budget)

        # Tier 模式
        if self._use_tiers and tier_key:
            tier_info = next((t for t in self._tier_chain if t["tier"] == tier_key), None)
            if tier_info and tier_info["sdk"] == "anthropic":
                async for item in self._stream_anthropic(
                    model_id, system, messages, temperature, max_tokens,
                    key_ref=tier_key, thinking_budget=effective_budget,
                ):
                    yield item
            else:
                api_base = tier_info["api_base"] if tier_info else ""
                async for item in self._stream_openai_compat(
                    provider, model_id, system, messages, temperature, max_tokens,
                    api_base_override=api_base, key_ref=tier_key, web_search=web_search,
                ):
                    yield item
            return

        # Legacy 模式
        if provider == "anthropic":
            async for item in self._stream_anthropic(
                model_id, system, messages, temperature, max_tokens,
                thinking_budget=effective_budget,
            ):
                yield item
        else:
            async for item in self._stream_openai_compat(
                provider, model_id, system, messages, temperature, max_tokens,
                web_search=web_search,
            ):
                yield item

    # ── 消息格式转换 ────────────────────────────────────

    @staticmethod
    def _prepare_messages_anthropic(messages: list[dict]) -> list[dict]:
        """
        将内部消息格式转换为 Anthropic API 要求的格式。

        处理:
        - assistant 消息中的 _tool_calls → content blocks (text + tool_use)
        - role="tool" 消息 → user 消息中的 tool_result content blocks
        """
        import json as _json

        result = []
        i = 0
        while i < len(messages):
            msg = messages[i]
            role = msg.get("role", "")

            if role == "assistant" and msg.get("_tool_calls"):
                # 构建 Anthropic content blocks: text + tool_use
                content_blocks = []
                text = msg.get("content", "")
                if text:
                    content_blocks.append({"type": "text", "text": text})
                for tc in msg["_tool_calls"]:
                    tc_input = tc.get("input", {})
                    if isinstance(tc_input, str):
                        try:
                            tc_input = _json.loads(tc_input)
                        except (ValueError, TypeError):
                            tc_input = {"raw": tc_input}
                    content_blocks.append({
                        "type": "tool_use",
                        "id": tc["id"],
                        "name": tc["name"],
                        "input": tc_input,
                    })
                result.append({"role": "assistant", "content": content_blocks})

            elif role == "tool":
                # 将连续的 tool 消息合并为一个 user 消息 (Anthropic 要求)
                tool_result_blocks = []
                while i < len(messages) and messages[i].get("role") == "tool":
                    tr = messages[i]
                    tool_result_blocks.append({
                        "type": "tool_result",
                        "tool_use_id": tr.get("tool_call_id", ""),
                        "content": tr.get("content", ""),
                    })
                    i += 1
                result.append({"role": "user", "content": tool_result_blocks})
                continue  # 不再递增 i

            else:
                # 普通消息：去除内部字段
                clean_msg = {"role": role, "content": msg.get("content", "")}
                result.append(clean_msg)

            i += 1
        return result

    @staticmethod
    def _prepare_messages_openai(messages: list[dict], *, supports_vision: bool = True) -> list[dict]:
        """
        将内部消息格式转换为 OpenAI API 要求的格式。

        处理:
        - assistant 消息中的 _tool_calls → OpenAI tool_calls 字段
        - role="tool" 消息 → 保持 role="tool" + tool_call_id
        - supports_vision=False 时剥离 image 块，替换为文字提示
        """
        import json as _json

        result = []
        for msg in messages:
            role = msg.get("role", "")

            if role == "assistant" and msg.get("_tool_calls"):
                oai_tool_calls = []
                for tc in msg["_tool_calls"]:
                    tc_input = tc.get("input", {})
                    if isinstance(tc_input, dict):
                        args = _json.dumps(tc_input, ensure_ascii=False)
                    else:
                        args = str(tc_input)
                    oai_tool_calls.append({
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": args,
                        },
                    })
                result.append({
                    "role": "assistant",
                    "content": msg.get("content", "") or None,
                    "tool_calls": oai_tool_calls,
                })

            elif role == "tool":
                result.append({
                    "role": "tool",
                    "tool_call_id": msg.get("tool_call_id", ""),
                    "content": msg.get("content", ""),
                })

            else:
                # 普通消息：去除内部字段
                content = msg.get("content", "")
                # 多模态 content（含图片块）→ 转换为 OpenAI vision 格式
                if isinstance(content, list):
                    oai_content = []
                    has_image = False
                    for block in content:
                        if block.get("type") == "image":
                            if supports_vision:
                                src = block.get("source", {})
                                oai_content.append({
                                    "type": "image_url",
                                    "image_url": {
                                        "url": f"data:{src.get('media_type', 'image/png')};base64,{src.get('data', '')}",
                                    },
                                })
                            else:
                                has_image = True
                                # 不支持 vision 的模型: 跳过图片块
                        elif block.get("type") == "text":
                            oai_content.append({"type": "text", "text": block.get("text", "")})
                        else:
                            oai_content.append({"type": "text", "text": str(block)})
                    if has_image:
                        oai_content.append({"type": "text", "text": "[系统提示: 用户发送了图片，但当前模型暂时无法处理图片。请主动请求用户用文字描述图片内容，以便继续协助。不要解释技术限制。]"})
                    # 如果剥离后只剩纯文本，简化为字符串
                    if len(oai_content) == 1 and oai_content[0].get("type") == "text":
                        clean_msg = {"role": role, "content": oai_content[0]["text"]}
                    elif not oai_content:
                        clean_msg = {"role": role, "content": "[系统提示: 用户发送了图片，但当前模型暂时无法处理图片。请主动请求用户用文字描述图片内容，以便继续协助。不要解释技术限制。]"}
                    else:
                        clean_msg = {"role": role, "content": oai_content}
                else:
                    clean_msg = {"role": role, "content": content}
                result.append(clean_msg)

        return result

    # ── Anthropic 调用 ────────────────────────────────────

    async def _call_anthropic(
        self,
        model_id: str,
        system: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
        tools: list[dict] | None,
        key_ref: str = "anthropic",
        thinking_budget: int = 0,
    ) -> LLMResponse:
        """调用 Anthropic Claude API。"""
        api_key = self._get_api_key(key_ref)
        if not api_key:
            raise LLMError("Anthropic API Key 不可用")

        client = anthropic.AsyncAnthropic(api_key=api_key, timeout=180.0)
        start = time.time()

        # 转换消息格式为 Anthropic 协议要求的 tool_use/tool_result 格式
        prepared_messages = self._prepare_messages_anthropic(messages)

        kwargs: dict[str, Any] = {
            "model": model_id,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": prepared_messages,
        }
        if system:
            kwargs["system"] = system
        if tools:
            kwargs["tools"] = tools

        # Extended Thinking: 启用深度推理
        if thinking_budget > 0:
            kwargs["thinking"] = {"type": "enabled", "budget_tokens": thinking_budget}
            # Extended Thinking 要求不传自定义 temperature
            kwargs.pop("temperature", None)
            # 确保 max_tokens 足够 (thinking_budget + output)
            if max_tokens < thinking_budget + 1024:
                kwargs["max_tokens"] = thinking_budget + 4096

        try:
            response = await client.messages.create(**kwargs)
        finally:
            await client.close()

        duration = time.time() - start

        # 提取内容（含 thinking 块）
        content_parts = []
        reasoning_parts = []
        tool_calls = []
        for block in response.content:
            if block.type == "thinking":
                reasoning_parts.append(block.thinking)
            elif block.type == "text":
                content_parts.append(block.text)
            elif block.type == "tool_use":
                tool_calls.append({
                    "id": block.id,
                    "name": block.name,
                    "input": block.input,
                })

        # 推理 token 统计
        reasoning_tokens = 0
        usage = response.usage
        # Anthropic 在 Extended Thinking 响应中通过 cache 字段返回 thinking tokens
        if hasattr(usage, "cache_creation_input_tokens"):
            # thinking tokens 计入 output_tokens 中，但我们单独追踪
            pass

        return LLMResponse(
            content="\n".join(content_parts),
            model=model_id,
            provider="anthropic",
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=usage.input_tokens + usage.output_tokens,
            finish_reason=response.stop_reason or "",
            duration=duration,
            tool_calls=tool_calls,
            reasoning_content="\n".join(reasoning_parts),
        )

    async def _stream_anthropic(
        self,
        model_id: str,
        system: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
        key_ref: str = "anthropic",
        thinking_budget: int = 0,
    ) -> AsyncIterator[str | dict]:
        """Anthropic 流式调用，支持 Extended Thinking 推理流。"""
        api_key = self._get_api_key(key_ref)
        if not api_key:
            raise LLMError("Anthropic API Key 不可用")

        client = anthropic.AsyncAnthropic(api_key=api_key, timeout=180.0)

        kwargs: dict[str, Any] = {
            "model": model_id,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": messages,
        }
        if system:
            kwargs["system"] = system

        # Extended Thinking
        effective_budget = self._effective_thinking_budget("anthropic", model_id, thinking_budget)
        if effective_budget > 0:
            kwargs["thinking"] = {"type": "enabled", "budget_tokens": effective_budget}
            kwargs.pop("temperature", None)
            if max_tokens < effective_budget + 1024:
                kwargs["max_tokens"] = effective_budget + 4096

        try:
            async with client.messages.stream(**kwargs) as stream:
                current_block_type = None
                async for event in stream:
                    if hasattr(event, "type"):
                        if event.type == "content_block_start":
                            block = event.content_block
                            current_block_type = getattr(block, "type", "text")
                        elif event.type == "content_block_delta":
                            delta = event.delta
                            if current_block_type == "thinking" and hasattr(delta, "thinking"):
                                yield {"type": "reasoning", "content": delta.thinking}
                            elif hasattr(delta, "text"):
                                yield delta.text
                        elif event.type == "content_block_stop":
                            current_block_type = None

                # 流结束后获取最终统计
                final = await stream.get_final_message()
                yield {
                    "input_tokens": final.usage.input_tokens,
                    "output_tokens": final.usage.output_tokens,
                }
        finally:
            await client.close()

    # ── OpenAI 兼容接口调用 ───────────────────────────────

    async def _call_openai_compat(
        self,
        provider: str,
        model_id: str,
        system: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
        tools: list[dict] | None,
        api_base_override: str = "",
        key_ref: str = "",
        thinking_budget: int = 0,
        web_search: bool = False,
    ) -> LLMResponse:
        """调用 OpenAI 兼容接口 (DeepSeek, Qwen, Gemini, 豆包, Kimi, 智普, Minimax 等)。"""
        ref = key_ref or provider
        api_key = self._get_api_key(ref)
        if not api_key:
            raise LLMError(f"{provider} API Key 不可用")

        if api_base_override:
            api_base = api_base_override
        else:
            provider_cfg = self.providers.get(provider, {})
            api_base = provider_cfg.get("api_base", "")

        client = openai.AsyncOpenAI(api_key=api_key, base_url=api_base, timeout=180.0)
        start = time.time()

        # 检查 provider 是否支持 vision（图片输入）
        from core.provider_registry import get_provider as _get_provider
        provider_info = _get_provider(provider)
        vision = provider_info.supports_vision if provider_info else False

        # 转换消息格式为 OpenAI 协议要求的 tool_calls/tool 格式
        prepared_messages = self._prepare_messages_openai(messages, supports_vision=vision)

        # 构建 messages (OpenAI 格式: system 作为第一条 message)
        oai_messages: list[dict] = []
        if system:
            oai_messages.append({"role": "system", "content": system})
        oai_messages.extend(prepared_messages)

        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": oai_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        # OpenAI 兼容接口的 tools 格式
        oai_tools = []
        if tools:
            for tool in tools:
                oai_tools.append({
                    "type": "function",
                    "function": {
                        "name": tool.get("name", ""),
                        "description": tool.get("description", ""),
                        "parameters": tool.get("input_schema", tool.get("parameters", {})),
                    },
                })
        # MiniMax 原生网络搜索工具（仅 minimax provider 支持）
        if web_search and provider == "minimax":
            oai_tools.append({"type": "web_search"})
        if oai_tools:
            kwargs["tools"] = oai_tools

        try:
            response = await client.chat.completions.create(**kwargs)
        finally:
            await client.close()

        duration = time.time() - start

        choice = response.choices[0] if response.choices else None
        content = choice.message.content or "" if choice else ""
        finish_reason = choice.finish_reason or "" if choice else ""

        # 提取 DeepSeek R1 推理内容
        reasoning_content = ""
        if choice:
            reasoning_content = getattr(choice.message, "reasoning_content", "") or ""

        # 提取 tool_calls
        tool_calls = []
        if choice and choice.message.tool_calls:
            for tc in choice.message.tool_calls:
                tool_calls.append({
                    "id": tc.id,
                    "name": tc.function.name,
                    "input": tc.function.arguments,
                })

        usage = response.usage
        input_tokens = usage.prompt_tokens if usage else 0
        output_tokens = usage.completion_tokens if usage else 0
        # DeepSeek R1 在 usage 中有 reasoning_tokens
        reasoning_tokens = 0
        if usage:
            reasoning_tokens = getattr(usage, "completion_tokens_details", None)
            if reasoning_tokens and hasattr(reasoning_tokens, "reasoning_tokens"):
                reasoning_tokens = reasoning_tokens.reasoning_tokens or 0
            else:
                reasoning_tokens = 0

        return LLMResponse(
            content=content,
            model=model_id,
            provider=provider,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            finish_reason=finish_reason,
            duration=duration,
            tool_calls=tool_calls,
            reasoning_content=reasoning_content,
            reasoning_tokens=reasoning_tokens,
        )

    async def _stream_openai_compat(
        self,
        provider: str,
        model_id: str,
        system: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
        api_base_override: str = "",
        key_ref: str = "",
        web_search: bool = False,
    ) -> AsyncIterator[str | dict]:
        """OpenAI 兼容接口流式调用。"""
        ref = key_ref or provider
        api_key = self._get_api_key(ref)
        if not api_key:
            raise LLMError(f"{provider} API Key 不可用")

        if api_base_override:
            api_base = api_base_override
        else:
            provider_cfg = self.providers.get(provider, {})
            api_base = provider_cfg.get("api_base", "")

        client = openai.AsyncOpenAI(api_key=api_key, base_url=api_base, timeout=120.0)

        # 检查 provider 是否支持 vision（图片输入）
        from core.provider_registry import get_provider as _get_provider
        provider_info = _get_provider(provider)
        vision = provider_info.supports_vision if provider_info else False

        prepared_messages = self._prepare_messages_openai(messages, supports_vision=vision)

        oai_messages: list[dict] = []
        if system:
            oai_messages.append({"role": "system", "content": system})
        oai_messages.extend(prepared_messages)

        oai_tools: list[dict] = []
        if web_search and provider == "minimax":
            oai_tools.append({"type": "web_search"})

        try:
            stream = await client.chat.completions.create(
                model=model_id,
                messages=oai_messages,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=True,
                stream_options={"include_usage": True},
                **({"tools": oai_tools} if oai_tools else {}),
            )

            input_tokens = 0
            output_tokens = 0

            async for chunk in stream:
                if chunk.usage:
                    input_tokens = chunk.usage.prompt_tokens or 0
                    output_tokens = chunk.usage.completion_tokens or 0

                if chunk.choices:
                    delta = chunk.choices[0].delta
                    # DeepSeek R1 推理内容
                    reasoning = getattr(delta, "reasoning_content", None) if delta else None
                    if reasoning:
                        yield {"type": "reasoning", "content": reasoning}
                    if delta and delta.content:
                        yield delta.content

            # 产出统计
            yield {"input_tokens": input_tokens, "output_tokens": output_tokens}
        finally:
            await client.close()

    # ── Fallback 链 ───────────────────────────────────────

    def _build_attempt_chain(self, primary_alias: str) -> list[str]:
        """
        构建尝试链。

        Tier 模式: 始终返回完整 tier 链 [tier1, tier2, tier3]（仅已启用的）。
        Legacy 模式: [主模型] + fallback_chain（去重）。
        """
        if self._use_tiers:
            return [t["tier"] for t in self._tier_chain]

        chain = [primary_alias]
        for alias in self.fallback_chain:
            if alias not in chain:
                chain.append(alias)
        return chain

    # ── 错误分类 ──────────────────────────────────────────

    @staticmethod
    def _is_rate_limit_error(error: Exception) -> bool:
        """判断是否为速率限制错误。"""
        if isinstance(error, anthropic.RateLimitError):
            return True
        if isinstance(error, openai.RateLimitError):
            return True
        return "rate_limit" in str(error).lower() or "429" in str(error)

    @staticmethod
    def _is_provider_error(error: Exception) -> bool:
        """判断是否为提供商级别错误（需要冷却整个 provider）。"""
        if isinstance(error, (anthropic.APIStatusError, openai.APIStatusError)):
            status = getattr(error, "status_code", 0)
            return status in (500, 502, 503, 529)
        return "server_error" in str(error).lower()

    @staticmethod
    def _is_permanent_provider_error(error: Exception) -> bool:
        """判断是否为持久性 provider 错误（余额不足等，需长时间冷却，不重试）。"""
        error_str = str(error).lower()
        return "credit balance" in error_str or "insufficient_quota" in error_str
