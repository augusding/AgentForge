"""
AgentForge V7 — 能力门控模块

基于客观信号决定本次对话启用哪些能力，不做意图猜测。
LLM 通过可用工具集自行决定调用什么。

信号来源:
- 消息附件 → 启用文件处理
- 岗位知识库配置 → 启用 search_knowledge 工具
- 岗位分配 → 启用工作流 / 工位管理工具
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import UnifiedMessage

logger = logging.getLogger(__name__)


@dataclass
class Capabilities:
    """本次对话启用的能力集合"""
    base: bool = True                  # 基础工具（计算器、日期、文本处理等）
    web: bool = True                   # 网络搜索/抓取（所有消息可用）
    file_processing: bool = False      # 文件处理（有附件时启用）
    knowledge: bool = False            # 知识库检索（岗位配置了知识作用域时启用）

    # 上下文信息（非能力开关，供工具使用）
    knowledge_scope: list[str] = field(default_factory=list)
    position_id: str = ""
    org_id: str = ""

    @property
    def enabled_list(self) -> list[str]:
        """返回已启用的能力名称列表（用于日志/调试）"""
        caps = []
        if self.base: caps.append("base")
        if self.web: caps.append("web")
        if self.file_processing: caps.append("file_processing")
        if self.knowledge: caps.append("knowledge")
        if self.position_id: caps.append("workstation")
        return caps


def gate_capabilities(
    msg: "UnifiedMessage",
    position_template: object | None = None,
    org_id: str = "",
) -> Capabilities:
    """
    零成本信号采集，决定本次对话启用的能力集。

    不做意图判断，只根据客观信号声明"哪些能力可用"。

    Args:
        msg: 统一消息
        position_template: 岗位模板（有 knowledge_scope 等属性）
        org_id: 组织 ID

    Returns:
        Capabilities 实例
    """
    caps = Capabilities(org_id=org_id)

    # 信号1: 有附件 → 启用文件处理
    if msg.attachments:
        caps.file_processing = True

    # 信号2: 岗位配置了知识作用域 → 启用知识检索工具
    if position_template:
        scope = getattr(position_template, "knowledge_scope", None)
        if scope:
            caps.knowledge = True
            caps.knowledge_scope = list(scope)

        pos_id = getattr(position_template, "position_id", "") or getattr(position_template, "id", "")
        if pos_id:
            caps.position_id = pos_id

    logger.info(
        "能力门控: caps=%s file=%s knowledge=%s position=%s",
        caps.enabled_list,
        bool(msg.attachments),
        caps.knowledge,
        caps.position_id,
    )

    return caps
