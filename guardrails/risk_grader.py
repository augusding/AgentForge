"""
AgentForge V3.2 — 操作风险分级

对每个工具调用进行实时风险评估，根据风险等级决定执行策略:
  Level 0 — 安全（自由执行，无需记录）
  Level 1 — 低风险（自由执行，记录日志）
  Level 2 — 中风险（执行前后记录，按规则可能需审批）
  Level 3 — 高风险（必须审批）
  Level 4 — 禁止（直接拒绝）
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime

import aiosqlite

logger = logging.getLogger(__name__)


@dataclass
class RiskAssessment:
    """风险评估结果"""
    level: int              # 0-4
    label: str              # "safe" / "low" / "medium" / "high" / "forbidden"
    reason: str             # 评估理由
    requires_approval: bool
    requires_logging: bool


class OperationRiskGrader:
    """
    操作风险分级评估器。

    用法:
        grader = OperationRiskGrader()
        assessment = grader.assess("shell_executor", {"command": "ls /tmp"})
        if assessment.level == 4:
            # 直接拒绝
        elif assessment.requires_approval:
            # 进入审批
    """

    # === Level 4: 禁止的操作模式 ===
    FORBIDDEN_PATTERNS = [
        r"rm\s+-rf\s+/",
        r"rm\s+-rf\s+~",
        r"mkfs\.",
        r"dd\s+if=",
        r":\(\)\{.*\|.*&\}\;",      # fork bomb
        r"chmod\s+-R\s+777\s+/",
        r"curl.*\|\s*sh",
        r"wget.*\|\s*sh",
        r"eval\s*\(",
        r"__import__\(",
    ]

    # === Level 3: 高风险操作模式 ===
    HIGH_RISK_PATTERNS: dict[str, list[str]] = {
        "shell_executor": [
            r"\brm\b",
            r"\bdrop\b",
            r"\btruncate\b",
            r"\bdelete\b.*\bfrom\b",
            r"\bgit\s+push\b",
            r"\bgit\s+force\b",
            r"\bnpm\s+publish\b",
            r"\bpip\s+uninstall\b",
        ],
        "file_ops": [
            r"delete",
            r"remove",
        ],
    }

    # === Level 2: 中风险工具 ===
    MEDIUM_RISK_TOOLS = {
        "claude_code",          # 代码修改
        "shell_executor",       # 非只读 shell（默认，可被降级为 Level 1）
        "http_request",         # 外部 API 调用
        "file_ops",             # 文件操作（非只读分支）
    }

    # === Level 1: 低风险只读 shell 命令 ===
    READONLY_SHELL_PATTERNS = [
        r"^ls\b", r"^cat\b", r"^head\b", r"^tail\b",
        r"^grep\b", r"^find\b", r"^wc\b", r"^echo\b",
        r"^pwd\b", r"^whoami\b", r"^date\b", r"^which\b",
        r"^git\s+status\b", r"^git\s+log\b", r"^git\s+diff\b",
        r"^npm\s+list\b", r"^pip\s+list\b", r"^pip\s+show\b",
        r"^python\s+-c\s+['\"]import",
    ]

    # === Level 0: 安全工具 ===
    SAFE_TOOLS = {
        "memory_read", "memory_search", "memory_write",
        "knowledge_search",
        "blackboard_read",
        "calculator", "datetime", "json_parser", "text_processor",
        "data_analysis",
    }

    def assess(
        self,
        tool_name: str,
        parameters: dict,
        agent_permission_level: int = 1,
    ) -> RiskAssessment:
        """
        评估一次工具调用的风险等级。

        Args:
            tool_name: 工具名称
            parameters: 工具参数
            agent_permission_level: Agent 权限等级 (1=基础, 2=负责人, 3=CEO)
        """
        match_text = self._extract_match_text(tool_name, parameters)

        # Level 4: 禁止
        for pattern in self.FORBIDDEN_PATTERNS:
            if re.search(pattern, match_text, re.IGNORECASE):
                return RiskAssessment(
                    level=4, label="forbidden",
                    reason=f"匹配禁止操作模式: {pattern}",
                    requires_approval=False,
                    requires_logging=True,
                )

        # Level 3: 高风险
        if tool_name in self.HIGH_RISK_PATTERNS:
            for pattern in self.HIGH_RISK_PATTERNS[tool_name]:
                if re.search(pattern, match_text, re.IGNORECASE):
                    # CEO (permission_level 3) 自动降级为 Level 2
                    if agent_permission_level >= 3:
                        return RiskAssessment(
                            level=2, label="medium",
                            reason="高风险操作，CEO权限自动降级为中风险",
                            requires_approval=False,
                            requires_logging=True,
                        )
                    return RiskAssessment(
                        level=3, label="high",
                        reason=f"匹配高风险操作模式: {pattern}",
                        requires_approval=True,
                        requires_logging=True,
                    )

        # Level 3: 外部通信类工具
        if tool_name in ("email_sender", "feishu_send_external",
                         "social_publish", "customer_reply"):
            return RiskAssessment(
                level=3, label="high",
                reason="外部通信操作需要审批",
                requires_approval=True,
                requires_logging=True,
            )

        # Level 0: 安全工具
        if tool_name in self.SAFE_TOOLS:
            return RiskAssessment(
                level=0, label="safe",
                reason="只读/安全操作",
                requires_approval=False,
                requires_logging=False,
            )

        # Level 1: 只读 shell 命令
        if tool_name == "shell_executor":
            command = parameters.get("command", "")
            for pattern in self.READONLY_SHELL_PATTERNS:
                if re.match(pattern, command.strip()):
                    return RiskAssessment(
                        level=1, label="low",
                        reason="只读shell命令",
                        requires_approval=False,
                        requires_logging=True,
                    )

        # Level 2: 中风险工具
        if tool_name in self.MEDIUM_RISK_TOOLS:
            return RiskAssessment(
                level=2, label="medium",
                reason=f"中风险工具: {tool_name}",
                requires_approval=False,
                requires_logging=True,
            )

        # 默认: Level 1
        return RiskAssessment(
            level=1, label="low",
            reason="默认低风险",
            requires_approval=False,
            requires_logging=True,
        )

    @staticmethod
    def _extract_match_text(tool_name: str, parameters: dict) -> str:
        """提取用于模式匹配的文本"""
        texts = [tool_name]
        for key, value in parameters.items():
            if isinstance(value, str):
                texts.append(value)
        return " ".join(texts)


class OperationLogger:
    """操作日志记录器"""

    def __init__(self, db_path: str = "data/memories.db"):
        self.db_path = db_path

    async def log(
        self,
        agent_id: str,
        tool_name: str,
        parameters: dict,
        assessment: RiskAssessment,
        status: str,
        mission_id: str = "",
        result: str = "",
    ) -> None:
        """记录操作日志"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute(
                    """INSERT INTO operation_logs
                       (id, agent_id, mission_id, tool_name, parameters,
                        risk_level, risk_label, risk_reason, status, result, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        uuid.uuid4().hex[:12],
                        agent_id,
                        mission_id,
                        tool_name,
                        json.dumps(parameters, ensure_ascii=False, default=str)[:500],
                        assessment.level,
                        assessment.label,
                        assessment.reason,
                        status,
                        result[:200] if result else "",
                        datetime.now().isoformat(),
                    ),
                )
                await db.commit()
        except Exception as e:
            logger.warning("操作日志写入失败: %s", e)
