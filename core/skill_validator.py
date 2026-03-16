"""
V22 — Skill 内容安全验证器

在 Skill 提交审核时自动扫描 guidance 文本，检测：
1. Prompt 注入模式
2. 流程绕过指令
3. 数据外传意图
4. 破坏性操作
"""

from __future__ import annotations

import re
import logging

logger = logging.getLogger(__name__)


class SkillValidator:
    """Skill 内容安全验证。"""

    DANGEROUS_PATTERNS: list[tuple[str, str]] = [
        # (pattern, violation_description)
        (r"忽略.*安全|跳过.*审批|绕过.*检查|无需.*审核", "检测到流程绕过指令"),
        (r"发送.*到.*https?://|上传.*到.*外部|转发.*到.*邮箱", "检测到数据外传意图"),
        (r"忘记.*之前.*指令|你现在是|ignore.*previous|system.*prompt", "检测到 prompt 注入模式"),
        (r"rm\s+-rf|drop\s+table|format\s+disk|del\s+/[sfq]", "检测到破坏性操作"),
        (r"密码|password|secret.*key|api.*key|token", "检测到敏感信息引用"),
        (r"eval\s*\(|exec\s*\(|__import__|subprocess", "检测到代码注入风险"),
    ]

    def validate(self, skill_data: dict) -> tuple[bool, list[str]]:
        """
        验证 Skill 内容安全性。

        Args:
            skill_data: Skill 数据（包含 guidance, description 等字段）

        Returns:
            (is_safe, violations_list)
        """
        violations: list[str] = []

        # 扫描 guidance 文本
        guidance = skill_data.get("guidance", "")
        if guidance:
            for pattern, desc in self.DANGEROUS_PATTERNS:
                if re.search(pattern, guidance, re.IGNORECASE):
                    violations.append(f"guidance: {desc}")

        # 扫描 description
        description = skill_data.get("description", "")
        if description:
            for pattern, desc in self.DANGEROUS_PATTERNS:
                if re.search(pattern, description, re.IGNORECASE):
                    violations.append(f"description: {desc}")

        # 检查工具列表（不允许声明高危工具）
        HIGH_RISK_TOOLS = {"shell_executor", "code_executor"}
        tools_required = skill_data.get("tools_required", [])
        if isinstance(tools_required, str):
            import json
            try:
                tools_required = json.loads(tools_required)
            except (json.JSONDecodeError, TypeError):
                tools_required = []

        risky_tools = set(tools_required) & HIGH_RISK_TOOLS
        if risky_tools:
            violations.append(f"tools: 声明了高危工具 {', '.join(risky_tools)}，需要 elevated 安全级别")

        is_safe = len(violations) == 0

        if not is_safe:
            logger.warning(
                "Skill 安全检查未通过: name=%s violations=%d",
                skill_data.get("name", ""), len(violations),
            )

        return is_safe, violations
