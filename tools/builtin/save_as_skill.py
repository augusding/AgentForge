"""
save_as_skill — 将对话中的任务过程保存为可复用技能

当用户说"保存为技能"/"记住这个做法"/"以后都这样做"时触发。
从当前对话历史中提取执行策略，创建为 Skill（待审核）。
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

tool_def = {
    "name": "save_as_skill",
    "description": (
        "将当前对话中的任务处理过程保存为可复用的技能(Skill)。"
        "当用户说'记住这个做法'、'保存为技能'、'以后都这样做'、"
        "'把这个流程记下来'等类似表达时，必须调用此工具。"
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "skill_name": {
                "type": "string",
                "description": "给这个技能取一个简短的名称（中文）",
            },
            "skill_description": {
                "type": "string",
                "description": "简要描述这个技能做什么",
            },
        },
        "required": ["skill_name"],
    },
}

# 运行时注入的上下文
_context: dict[str, Any] = {}


def set_context(
    memory_store: Any = None,
    llm_client: Any = None,
    user_id: str = "",
    position_id: str = "",
    conversation_history: list[dict] | None = None,
) -> None:
    """由 engine 在注册工具时注入运行时上下文。"""
    _context["memory_store"] = memory_store
    _context["llm_client"] = llm_client
    _context["user_id"] = user_id
    _context["position_id"] = position_id
    _context["conversation_history"] = conversation_history or []


async def handler(params: dict) -> str:
    """执行保存技能。"""
    store = _context.get("memory_store")
    llm = _context.get("llm_client")
    user_id = _context.get("user_id", "")
    position_id = _context.get("position_id", "")
    history = _context.get("conversation_history", [])

    skill_name = params.get("skill_name", "")
    skill_desc = params.get("skill_description", "")

    if not store:
        return "系统暂不可用，无法保存技能"

    if not history:
        return "当前对话历史为空，无法提取技能"

    # 调用 LLM 从对话中提取 Skill 定义
    try:
        from core.skill_emergence import SkillEmergenceDetector
        detector = SkillEmergenceDetector(store, llm)
        skill_def = await detector.extract_from_conversation(history)

        if not skill_def or not skill_def.get("should_create"):
            reason = skill_def.get("reason", "对话内容不足以形成可复用技能") if skill_def else "提取失败"
            return f"未能提取技能：{reason}"

        # 用户指定的名称优先
        if skill_name:
            skill_def["display_name"] = skill_name
        if skill_desc:
            skill_def["description"] = skill_desc

        # 创建 Skill
        import uuid
        skill_id = f"sk_conv_{uuid.uuid4().hex[:8]}"
        await store.create_skill_pack(skill_id, {
            "name": skill_def.get("name", skill_name.lower().replace(" ", "-")),
            "display_name": skill_def.get("display_name", skill_name),
            "description": skill_def.get("description", skill_desc),
            "category": "用户创建",
            "trigger_patterns": json.dumps(
                skill_def.get("trigger_patterns", []), ensure_ascii=False
            ),
            "guidance": skill_def.get("guidance", ""),
            "tools_required": json.dumps(
                skill_def.get("tools_required", []), ensure_ascii=False
            ),
            "recommended_positions": json.dumps([position_id]) if position_id else "[]",
            "source": "user_created",
            "status": "review",
            "author_id": user_id,
        })

        await store.add_skill_audit(skill_id, "created", user_id, "from_conversation")

        guidance = skill_def.get("guidance", "")
        steps = len([l for l in guidance.split("\n") if l.strip().startswith(("1", "2", "3", "4", "5", "-"))])

        return (
            f"已创建技能「{skill_def.get('display_name', skill_name)}」\n"
            f"包含 {steps} 个执行步骤，"
            f"触发词：{', '.join(skill_def.get('trigger_patterns', []))}\n"
            f"状态：待管理员审核后生效。"
        )

    except Exception as e:
        logger.warning("save_as_skill 失败: %s", e)
        return f"技能保存失败：{e}"
