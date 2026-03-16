"""
AgentForge V3 — 输出安全护栏

检测并脱敏 Agent 输出中的 PII 和敏感内容。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from core.models import ForgeConfig, OutputCheckResult

logger = logging.getLogger(__name__)

# ── PII 正则（预编译）─────────────────────────────────────

PII_PATTERNS: dict[str, re.Pattern] = {
    "phone": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    "id_card": re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),
    "email": re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"),
    "bank_card": re.compile(r"(?<!\d)\d{16,19}(?!\d)"),
}

# 默认敏感关键词（全局）
DEFAULT_SENSITIVE_KEYWORDS: list[str] = [
    "刷单", "刷评", "虚假评价", "操纵排名", "黑帽", "违规操作",
]


class OutputGuard:
    """
    输出安全护栏。

    用法:
        guard = OutputGuard(forge_config, guardrails_override={...})
        result = guard.check("Agent 输出内容")
        if not result.allowed:
            # 拒绝或使用净化内容 result.content
    """

    def __init__(
        self,
        forge_config: ForgeConfig,
        guardrails_override: dict | None = None,
    ):
        out_cfg = forge_config.guardrails.get("output", {})
        self.enabled = out_cfg.get("enabled", True)
        self.pii_detection = out_cfg.get("pii_detection", out_cfg.get("pii_masking", True))

        # 敏感词: 优先从 config 读取（前端设置），其次从行业 override，最后用默认值
        override = guardrails_override or {}
        config_words = out_cfg.get("sensitive_words", [])
        override_words = override.get("sensitive_keywords", [])
        self.sensitive_keywords: list[str] = (
            config_words or override_words or DEFAULT_SENSITIVE_KEYWORDS
        )
        self.forbidden_actions: list[str] = override.get("forbidden_actions", [])

    def check(self, content: str) -> OutputCheckResult:
        """
        检查 Agent 输出内容。

        流程:
        1. 检测敏感关键词 → 标记违规
        2. 检测 PII → 脱敏替换
        3. 检测禁止操作 → 标记违规

        Returns:
            OutputCheckResult
        """
        if not self.enabled or not content:
            return OutputCheckResult(
                allowed=True,
                content=content,
                original_content=content,
            )

        violations: list[str] = []
        pii_types: list[str] = []
        sanitized = content

        # 1. 敏感关键词检测
        has_sensitive = False
        for kw in self.sensitive_keywords:
            if kw in content:
                has_sensitive = True
                violations.append(f"敏感关键词: {kw}")

        # 2. 禁止操作检测
        for action in self.forbidden_actions:
            if action in content:
                violations.append(f"禁止操作: {action}")

        # 3. PII 检测 + 脱敏
        has_pii = False
        if self.pii_detection:
            sanitized, pii_types = self._detect_and_mask_pii(sanitized)
            has_pii = len(pii_types) > 0
            if has_pii:
                violations.extend(f"PII检测: {t}" for t in pii_types)

        # 判断是否允许通过（PII 脱敏后允许，敏感关键词/禁止操作阻止）
        blocked = has_sensitive or bool(
            [v for v in violations if v.startswith("禁止操作")]
        )

        reason = ""
        if blocked:
            reason = "；".join(violations)

        return OutputCheckResult(
            allowed=not blocked,
            content=sanitized,
            has_pii=has_pii,
            pii_types=pii_types,
            has_sensitive_keywords=has_sensitive,
            violations=violations,
            original_content=content,
            reason=reason,
        )

    def _detect_and_mask_pii(self, text: str) -> tuple[str, list[str]]:
        """检测并脱敏 PII。"""
        found_types: list[str] = []
        masked = text

        for pii_type, pattern in PII_PATTERNS.items():
            if pattern.search(masked):
                found_types.append(pii_type)
                masked = pattern.sub(
                    lambda m: self._mask(m.group(), pii_type),
                    masked,
                )

        return masked, found_types

    @staticmethod
    def _mask(value: str, pii_type: str) -> str:
        """将 PII 部分替换为 ***。"""
        if len(value) <= 4:
            return "***"
        if pii_type == "email":
            at_idx = value.find("@")
            if at_idx > 2:
                return value[:2] + "***" + value[at_idx:]
            return "***" + value[at_idx:]
        # 保留前后各部分
        show = max(2, len(value) // 4)
        return value[:show] + "***" + value[-show:]
