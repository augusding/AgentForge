"""
V22 — Skill 智能涌现检测器

从 5 个数据源中发现可提炼的 Skill，调用 LLM 蒸馏为结构化定义。
支持三条路径：
  A. 自动涌现（后台定时检测）
  B. 对话中主动创建（用户说"保存为技能"）
  C. 从内容生成（管理员粘贴 SOP/方案）
"""

from __future__ import annotations

import json
import logging
import uuid
from collections import Counter
from typing import Any

logger = logging.getLogger(__name__)

# LLM 蒸馏用的 Prompt 模板
DISTILL_PROMPT = """你是技能提取专家。根据以下用户使用数据，判断是否存在可提炼为"技能(Skill)"的重复工作模式。

技能(Skill)是一套结构化的任务执行策略，告诉 AI 在遇到某类任务时该怎么做。

如果发现可提炼的模式，输出以下 JSON（不要输出其他内容）：
```json
{{
  "should_create": true,
  "name": "简短英文ID（lowercase-hyphenated，如 weekly-report）",
  "display_name": "中文技能名（如 项目周报生成）",
  "description": "一句话描述这个技能做什么",
  "trigger_patterns": ["触发关键词1", "关键词2", "关键词3"],
  "guidance": "详细的执行策略，包含：\\n1. 具体执行步骤\\n2. 每步该用什么工具\\n3. 需要注意的事项\\n4. 输出格式要求",
  "tools_required": ["工具1", "工具2"]
}}
```

如果数据不足以形成有价值的技能，输出：
```json
{{"should_create": false, "reason": "原因"}}
```

要求：
- guidance 必须是自然语言，步骤清晰具体，不是机器格式
- trigger_patterns 要覆盖用户可能的多种表达方式（至少 3 个）
- tools_required 只从这些工具中选：search_knowledge, data_analysis, excel_processor, word_processor, datetime, http_request, calculator, csv_processor, pdf_processor, ppt_processor

--- 用户数据 ---

高频任务模式（用户反复做的事）：
{task_patterns}

常用工具组合（经常一起使用的工具）：
{tool_combos}

已验证的经验规则（从执行反馈中学到的）：
{playbook_rules}

用户偏好（积累的习惯）：
{user_preferences}
"""

EXTRACT_PROMPT = """你是技能提取专家。从以下内容中提取一个可复用的工作技能。

内容可能是：SOP 文档、操作指南、方案模板、会议纪要中的流程描述等。
请从中提炼出一个结构化的技能定义。

输出以下 JSON（不要输出其他内容）：
```json
{{
  "should_create": true,
  "name": "简短英文ID（lowercase-hyphenated）",
  "display_name": "中文技能名",
  "description": "一句话描述",
  "trigger_patterns": ["触发关键词1", "关键词2", "关键词3"],
  "guidance": "详细的执行策略步骤",
  "tools_required": ["工具1", "工具2"]
}}
```

--- 内容 ---

{content}
"""

CONVERSATION_EXTRACT_PROMPT = """你是技能提取专家。根据以下对话历史，提取 AI 成功完成任务的过程作为一个可复用的技能。

重点提取：
1. 用户的需求是什么
2. AI 用了什么工具、按什么顺序
3. 有哪些关键步骤和注意事项
4. 最终输出了什么

输出以下 JSON（不要输出其他内容）：
```json
{{
  "should_create": true,
  "name": "简短英文ID",
  "display_name": "中文技能名",
  "description": "一句话描述",
  "trigger_patterns": ["触发关键词1", "关键词2", "关键词3"],
  "guidance": "详细执行策略",
  "tools_required": ["工具1", "工具2"]
}}
```

--- 对话历史 ---

{conversation}
"""

# 高频动作关键词（中文）
ACTION_KEYWORDS = [
    "生成", "分析", "创建", "整理", "制作", "写", "做", "查",
    "帮我", "帮忙", "请", "汇总", "统计", "对比", "计算",
    "报告", "报表", "模板", "方案", "总结", "规划",
]


class SkillEmergenceDetector:
    """Skill 智能涌现检测器。"""

    def __init__(self, memory_store: Any, llm_client: Any):
        self._store = memory_store
        self._llm = llm_client

    # ── 路径 A：自动涌现 ──────────────────────────

    async def detect_and_create(
        self, user_id: str, position_id: str
    ) -> list[dict]:
        """
        完整自动涌现流程。
        Returns: 新创建的 Skill 列表。
        """
        if not self._llm:
            return []

        # 1. 收集数据
        signals = await self.collect_signals(user_id, position_id)
        if not signals.get("messages"):
            return []

        # 2. 检测模式
        candidates = self.detect_patterns(signals)
        if not candidates:
            return []

        # 3. 检查已有 Skill（避免重复创建）
        try:
            existing = await self._store.get_skills_for_position(position_id)
            existing_names = {s.get("name", "") for s in existing}
        except Exception:
            existing_names = set()

        # 4. LLM 蒸馏
        created = []
        for candidate in candidates[:3]:  # 最多处理 3 个候选
            try:
                skill_def = await self.distill_with_llm(candidate, signals)
                if not skill_def or not skill_def.get("should_create"):
                    continue

                name = skill_def.get("name", "")
                if name in existing_names:
                    continue

                # 5. 创建 Skill
                skill_id = f"sk_learned_{uuid.uuid4().hex[:8]}"
                await self._store.create_skill_pack(skill_id, {
                    "name": name,
                    "display_name": skill_def.get("display_name", name),
                    "description": skill_def.get("description", ""),
                    "category": "涌现",
                    "trigger_patterns": json.dumps(
                        skill_def.get("trigger_patterns", []), ensure_ascii=False
                    ),
                    "guidance": skill_def.get("guidance", ""),
                    "tools_required": json.dumps(
                        skill_def.get("tools_required", []), ensure_ascii=False
                    ),
                    "recommended_positions": json.dumps([position_id]),
                    "source": "learned",
                    "status": "review",
                    "author_id": user_id,
                })

                await self._store.add_skill_audit(
                    skill_id, "created", "system",
                    f"auto_emergence from {candidate.get('type', '')}:{candidate.get('phrase', candidate.get('tools', ''))}"
                )

                created.append({"id": skill_id, **skill_def})
                existing_names.add(name)

            except Exception as e:
                logger.debug("Skill 蒸馏失败: %s", e)

        return created

    async def collect_signals(
        self, user_id: str, position_id: str
    ) -> dict:
        """收集 5 大数据源。"""
        import aiosqlite

        db_path = self._store.db_path
        result: dict[str, Any] = {
            "messages": [],
            "tool_combos": Counter(),
            "playbook_rules": [],
            "user_preferences": [],
            "workflow_events": [],
        }

        try:
            async with aiosqlite.connect(db_path) as db:
                db.row_factory = aiosqlite.Row

                # 1. 最近 30 天用户消息
                cursor = await db.execute(
                    "SELECT content, created_at FROM conversation_messages "
                    "WHERE user_id = ? AND role = 'user' "
                    "AND created_at >= datetime('now', '-30 days') "
                    "ORDER BY created_at DESC LIMIT 200",
                    (user_id,),
                )
                result["messages"] = [
                    {"content": r["content"], "created_at": r["created_at"]}
                    for r in await cursor.fetchall()
                ]

                # 2. 工具使用频率
                cursor = await db.execute(
                    "SELECT tools_used, COUNT(*) as cnt FROM usage_analytics "
                    "WHERE user_id = ? AND created_at >= datetime('now', '-30 days') "
                    "AND tools_used != '[]' "
                    "GROUP BY tools_used ORDER BY cnt DESC LIMIT 20",
                    (user_id,),
                )
                for r in await cursor.fetchall():
                    try:
                        tools = json.loads(r["tools_used"])
                        if tools:
                            combo_key = ",".join(sorted(tools))
                            result["tool_combos"][combo_key] += r["cnt"]
                    except (json.JSONDecodeError, TypeError):
                        pass

                # 3. 工作流事件
                cursor = await db.execute(
                    "SELECT event_type, title, context_data FROM workstation_events "
                    "WHERE user_id = ? AND event_type LIKE 'workflow_%' "
                    "AND created_at >= datetime('now', '-30 days') "
                    "ORDER BY created_at DESC LIMIT 50",
                    (user_id,),
                )
                result["workflow_events"] = [dict(r) for r in await cursor.fetchall()]

        except Exception as e:
            logger.debug("collect_signals DB 查询异常: %s", e)

        # 4. Playbook 规则
        try:
            from memory.playbook import PersonalPlaybook
            pb = PersonalPlaybook("_workstation", db_path)
            rules = await pb.get_active_rules()
            result["playbook_rules"] = [
                {"rule": r.rule, "context": r.context, "confidence": r.confidence}
                for r in rules if r.confidence >= 0.7 and r.applied_count >= 3
            ]
        except Exception:
            pass

        # 5. 用户行为模式
        try:
            patterns = await self._store.get_user_patterns(user_id, position_id)
            result["user_preferences"] = [
                {"key": p.get("pattern_key", ""), "value": p.get("pattern_value", ""),
                 "confidence": p.get("confidence", 0)}
                for p in patterns if p.get("confidence", 0) >= 0.6
            ]
        except Exception:
            pass

        return result

    def detect_patterns(self, signals: dict) -> list[dict]:
        """从原始数据中检测重复任务模式。"""
        candidates: list[dict] = []

        # 1. 高频动作短语
        messages = signals.get("messages", [])
        phrase_counter: Counter = Counter()

        for msg in messages:
            content = msg.get("content", "")
            for kw in ACTION_KEYWORDS:
                if kw in content:
                    idx = content.index(kw)
                    phrase = content[idx:idx + 10].strip()
                    if len(phrase) >= 3:
                        phrase_counter[phrase] += 1

        for phrase, count in phrase_counter.most_common(10):
            if count >= 3:
                candidates.append({
                    "phrase": phrase,
                    "count": count,
                    "type": "repeated_task",
                })

        # 2. 工具共现模式
        tool_combos = signals.get("tool_combos", Counter())
        for combo, count in tool_combos.most_common(5):
            if count >= 3:
                candidates.append({
                    "tools": combo,
                    "count": count,
                    "type": "tool_pattern",
                })

        return candidates

    async def distill_with_llm(
        self, candidate: dict, signals: dict
    ) -> dict | None:
        """调用 LLM 蒸馏候选模式为 Skill 定义。"""
        # 格式化输入数据
        task_patterns = ""
        if candidate.get("type") == "repeated_task":
            task_patterns = f"用户反复说过类似的话（{candidate['count']}次）：\"{candidate['phrase']}\""
        elif candidate.get("type") == "tool_pattern":
            task_patterns = f"用户经常一起使用这组工具（{candidate['count']}次）：{candidate['tools']}"

        tool_combos = "\n".join(
            f"- {combo}: {count}次"
            for combo, count in signals.get("tool_combos", Counter()).most_common(5)
        ) or "无数据"

        playbook_rules = "\n".join(
            f"- {r['rule']}（置信度 {r['confidence']:.0%}）"
            for r in signals.get("playbook_rules", [])[:5]
        ) or "无数据"

        user_preferences = "\n".join(
            f"- {p['key']}: {p['value']}"
            for p in signals.get("user_preferences", [])[:5]
        ) or "无数据"

        prompt = DISTILL_PROMPT.format(
            task_patterns=task_patterns,
            tool_combos=tool_combos,
            playbook_rules=playbook_rules,
            user_preferences=user_preferences,
        )

        return await self._call_llm(prompt)

    # ── 路径 B：对话中主动创建 ──────────────────────

    async def extract_from_conversation(
        self, conversation_history: list[dict]
    ) -> dict | None:
        """从当前对话历史中提取 Skill。"""
        # 格式化对话
        conv_text = ""
        for msg in conversation_history[-20:]:
            role = "用户" if msg.get("role") == "user" else "AI"
            conv_text += f"{role}: {msg.get('content', '')[:200]}\n"

        if not conv_text.strip():
            return None

        prompt = CONVERSATION_EXTRACT_PROMPT.format(conversation=conv_text[:3000])
        return await self._call_llm(prompt)

    # ── 路径 C：从内容生成 ──────────────────────────

    async def extract_from_content(self, content: str) -> dict | None:
        """从任意文本内容提取 Skill 定义。"""
        if not content or not content.strip():
            return None

        prompt = EXTRACT_PROMPT.format(content=content[:3000])
        return await self._call_llm(prompt)

    # ── LLM 调用 ──────────────────────────────────

    async def _call_llm(self, prompt: str) -> dict | None:
        """调用 LLM 并解析 JSON 输出。"""
        if not self._llm:
            return None

        try:
            response = await self._llm.chat(
                model_alias="standard",
                system="你是技能提取专家。严格只输出 JSON，不要输出其他内容。",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=1500,
                agent_id="_skill_distiller",
            )

            text = response.content.strip()

            # 尝试提取 JSON
            # 先找 ```json ... ``` 块
            import re
            json_match = re.search(r'```json\s*\n?(.*?)\n?```', text, re.DOTALL)
            if json_match:
                text = json_match.group(1).strip()
            else:
                # 找第一个 { 和最后一个 }
                start = text.find("{")
                end = text.rfind("}")
                if start >= 0 and end > start:
                    text = text[start:end + 1]

            return json.loads(text)

        except Exception as e:
            logger.debug("LLM Skill 蒸馏失败: %s", e)
            return None
