"""
AgentForge V3.2 — 记忆提炼器

定期回顾短期记忆，提炼有价值的内容到长期记忆，
合并重复模式到 Playbook，标记过时和矛盾信息。

触发方式: Heartbeat 定时任务（每天凌晨 2 点）
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from memory.store import MemoryStore
from memory.playbook import PersonalPlaybook

if TYPE_CHECKING:
    from core.llm import ResilientLLMClient
    from core.skill_loader import SkillLoader

logger = logging.getLogger(__name__)


class MemoryDistiller:
    """
    记忆提炼器。

    用法:
        distiller = MemoryDistiller(llm_client, "data/memories.db")
        result = await distiller.distill_agent_memories("analyst", days=7)
        print(result["report"])
    """

    def __init__(
        self,
        llm_client: "ResilientLLMClient",
        db_path: str = "data/memories.db",
    ):
        self.llm = llm_client
        self.db_path = db_path
        self.store = MemoryStore(db_path)
        self._batch_size = 20  # 每批最多分析 20 条

    async def distill_agent_memories(
        self, agent_id: str, days: int = 7,
    ) -> dict:
        """
        对一个 Agent 的最近 N 天记忆进行提炼。

        Returns:
            {
                "promoted": int,
                "merged_to_playbook": int,
                "marked_expired": int,
                "conflicts_found": int,
                "report": str,
            }
        """
        cutoff = (datetime.utcnow() - timedelta(days=days)).isoformat()

        recent_memories = await self.store.get_undistilled(
            agent_id=agent_id,
            since=cutoff,
            limit=100,
        )

        if not recent_memories:
            return {
                "promoted": 0, "merged_to_playbook": 0,
                "marked_expired": 0, "conflicts_found": 0,
                "report": f"[{agent_id}] 没有需要提炼的记忆。",
            }

        logger.info(
            "记忆提炼开始: agent=%s memories=%d days=%d",
            agent_id, len(recent_memories), days,
        )

        # 分批分析
        all_actions = []
        for i in range(0, len(recent_memories), self._batch_size):
            batch = recent_memories[i:i + self._batch_size]
            actions = await self._analyze_batch(agent_id, batch)
            all_actions.extend(actions)

        # 执行提炼操作
        stats = {
            "promoted": 0, "merged_to_playbook": 0,
            "marked_expired": 0, "conflicts_found": 0,
        }

        for action in all_actions:
            action_type = action.get("type", "keep")

            if action_type == "promote":
                ok = await self._promote_to_longterm(agent_id, action)
                if ok:
                    stats["promoted"] += 1

            elif action_type == "merge_to_playbook":
                ok = await self._merge_to_playbook(agent_id, action)
                if ok:
                    stats["merged_to_playbook"] += 1

            elif action_type == "expire":
                ok = await self._mark_expired(action)
                if ok:
                    stats["marked_expired"] += 1

            elif action_type == "conflict":
                stats["conflicts_found"] += 1
                logger.warning(
                    "记忆矛盾: agent=%s memory=%s conflicts_with=%s",
                    agent_id, action.get("memory_id"),
                    action.get("conflicts_with"),
                )

        # 生成报告
        stats["report"] = self._generate_report(agent_id, stats)

        logger.info(
            "记忆提炼完成: agent=%s promoted=%d playbook=%d expired=%d conflicts=%d",
            agent_id, stats["promoted"], stats["merged_to_playbook"],
            stats["marked_expired"], stats["conflicts_found"],
        )

        return stats

    async def _analyze_batch(self, agent_id: str, memories: list) -> list[dict]:
        """调用 LLM 分析一批记忆。"""
        memory_text = "\n".join([
            f"[{m.id}] ({m.category}, {m.created_at[:10]}) {m.content}"
            for m in memories
        ])

        prompt = f"""你是一个记忆管理专家。请分析以下Agent的近期记忆条目，对每一条做出判断。

## 记忆条目
{memory_text}

## 判断规则
对每条记忆，选择一个操作：

1. **promote** — 有长期参考价值的洞察或决策依据。提炼为一句精简的长期记忆。
2. **merge_to_playbook** — 是可复用的经验规则或工作方法。提炼为一条规则。
3. **expire** — 已过时、一次性的上下文信息、或无参考价值的内容。
4. **conflict** — 与其他记忆矛盾，需要人工判断。
5. **keep** — 保持原样，暂不处理（信息还太新，需要更多数据验证）。

## 输出格式（严格JSON数组）
[
  {{"memory_id": "xxx", "type": "promote", "distilled": "提炼后的精简表述"}},
  {{"memory_id": "yyy", "type": "merge_to_playbook", "rule": "经验规则表述", "context": "适用场景"}},
  {{"memory_id": "zzz", "type": "expire", "reason": "过期原因"}},
  {{"memory_id": "aaa", "type": "conflict", "conflicts_with": "bbb", "description": "矛盾描述"}},
  {{"memory_id": "ccc", "type": "keep"}}
]

只输出JSON，不要其他文字。"""

        try:
            response = await self.llm.chat(
                model_alias="haiku",
                system="你是记忆管理专家。严格输出JSON格式。",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=1000,
                temperature=0.2,
                agent_id="_memory_distiller",
            )

            # 解析 JSON
            text = response.content.strip()
            # 尝试提取 JSON 数组
            start = text.find("[")
            end = text.rfind("]")
            if start >= 0 and end > start:
                text = text[start:end + 1]

            actions = json.loads(text)
            # 过滤掉 keep
            return [a for a in actions if a.get("type") != "keep"]

        except (json.JSONDecodeError, Exception) as e:
            logger.warning("记忆分析解析失败: %s", e)
            return []

    async def _promote_to_longterm(self, agent_id: str, action: dict) -> bool:
        """提升为长期记忆。"""
        memory_id = action.get("memory_id", "")
        distilled_content = action.get("distilled", "")
        if not distilled_content:
            return False

        try:
            # 创建长期记忆
            lt_entry = await self.store.store(
                agent_id=agent_id,
                content=distilled_content,
                type="long_term",
                importance=0.8,
                category="distilled",
                source="distillation",
                importance_label="high",
            )

            # 标记原记忆为已提炼
            await self.store.update(memory_id, {
                "is_distilled": 1,
                "distilled_into": lt_entry.id,
            })
            return True
        except Exception as e:
            logger.warning("记忆提升失败: %s", e)
            return False

    async def _merge_to_playbook(self, agent_id: str, action: dict) -> bool:
        """合并为经验规则。"""
        rule = action.get("rule", "")
        context = action.get("context", "")
        memory_id = action.get("memory_id", "")
        if not rule:
            return False

        try:
            playbook = PersonalPlaybook(agent_id, self.db_path)
            await playbook.add_rule(rule=rule, context=context)

            # 标记原记忆
            await self.store.update(memory_id, {"is_distilled": 1})
            return True
        except Exception as e:
            logger.warning("Playbook 合并失败: %s", e)
            return False

    async def _mark_expired(self, action: dict) -> bool:
        """标记过期。"""
        memory_id = action.get("memory_id", "")
        try:
            await self.store.update(memory_id, {
                "importance": 0.1,
                "importance_label": "low",
                "is_distilled": 1,
            })
            return True
        except Exception as e:
            logger.warning("标记过期失败: %s", e)
            return False

    @staticmethod
    def _generate_report(agent_id: str, stats: dict) -> str:
        """生成提炼报告。"""
        return (
            f"## {agent_id} 记忆提炼报告\n\n"
            f"- 提升为长期记忆: {stats['promoted']} 条\n"
            f"- 合并为经验规则: {stats['merged_to_playbook']} 条\n"
            f"- 标记过期: {stats['marked_expired']} 条\n"
            f"- 发现矛盾: {stats['conflicts_found']} 条\n"
        )

    # ── V24: 对话级语义蒸馏（实时） ────────────────────────

    async def distill_conversation(
        self,
        user_message: str,
        assistant_response: str,
        tools_used: list[str],
        agent_id: str = "_workstation",
        user_id: str = "",
        position_id: str = "",
        org_id: str = "",
        existing_prefs: dict | None = None,
        existing_patterns: list | None = None,
    ) -> list[dict]:
        """
        对话结束后的实时语义蒸馏。

        从对话中提取值得长期记住的用户特征，避免与信号蒸馏重复。
        使用 Tier1 小模型，成本极低（~500 token prompt）。

        Returns:
            list[dict]: 蒸馏结果，每项 {"content": str, "importance": float}
        """
        # 跳过条件：对话太短、纯闲聊
        if not user_message or len(user_message) < 10:
            return []
        if not assistant_response or len(assistant_response) < 50:
            return []

        # 构建已知信息列表（避免与信号蒸馏重复）
        already_known = []
        if existing_prefs:
            for k, v in existing_prefs.items():
                already_known.append(f"参数偏好: {k}={v}")
        if existing_patterns:
            for p in existing_patterns[:10]:
                pk = p.get("pattern_key", "") if isinstance(p, dict) else str(p)
                already_known.append(f"行为模式: {pk}")

        known_text = "\n".join(already_known) if already_known else "无"
        tools_text = ", ".join(tools_used[:5]) if tools_used else "无"

        prompt = f"""从以下对话中提取值得长期记住的用户特征。

## 已知信息（不要重复提取）
{known_text}

## 只提取以下类型的新信息
- 工作风格和沟通偏好（不是具体参数值）
- 业务关注重点和决策倾向
- 关键事实（人名、项目、截止日期）
- 经验教训（什么方法有效/无效）

## 对话内容
用户: {user_message[:500]}
AI: {assistant_response[:500]}
使用工具: {tools_text}

## 输出格式（严格 JSON 数组）
[{{"content": "一句话描述", "importance": 0.7}}]

如果没有新信息值得记住，返回空数组 []。
只输出JSON，不要其他文字。"""

        try:
            response = await self.llm.chat(
                model_alias="tier1",
                system="你是用户画像分析专家。从对话中提取用户的持久特征。严格输出JSON。",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=300,
                temperature=0.2,
                agent_id="_conversation_distiller",
            )

            text = response.content.strip()
            start = text.find("[")
            end = text.rfind("]")
            if start >= 0 and end > start:
                text = text[start:end + 1]

            items = json.loads(text)
            if not isinstance(items, list):
                return []

            # 过滤和存储
            stored = []
            for item in items[:3]:  # 最多 3 条
                content = item.get("content", "").strip()
                importance = min(max(float(item.get("importance", 0.7)), 0.5), 0.9)
                if not content or len(content) < 4:
                    continue

                await self.store.store(
                    agent_id=agent_id,
                    content=content,
                    type="long_term",
                    importance=importance,
                    category="distilled",
                    source="conversation_distillation",
                    importance_label="high" if importance >= 0.8 else "medium",
                    org_id=org_id,
                )
                stored.append({"content": content, "importance": importance})
                logger.info("对话蒸馏: '%s' (importance=%.1f)", content[:60], importance)

            return stored

        except json.JSONDecodeError as e:
            logger.debug("对话蒸馏JSON解析失败: %s", e)
            return []
        except Exception as e:
            logger.warning("对话蒸馏异常: %s", e)
            return []

    # ── V4: Skill Knowledge 蒸馏 ────────────────────────

    async def distill_to_skill(
        self,
        skill_loader: "SkillLoader",
        skills_dir: str,
        agent_ids: list[str] | None = None,
        min_confidence: float = 0.7,
        min_applied: int = 5,
    ) -> dict:
        """
        从高置信度 Playbook 规则中蒸馏通用知识到 Skill YAML。

        流程:
        1. 遍历所有(或指定) Agent 的 Playbook，查高置信规则
        2. LLM 评估每条规则: "仅对该 Agent 有用" vs "通用"
        3. 通用规则写入对应 Skill YAML 的 knowledge.learned_patterns

        Returns:
            {"total_rules_evaluated": N, "patterns_added": N, "skills_updated": []}
        """
        import aiosqlite

        # 收集所有 Agent 的高置信规则
        all_rules: list[tuple[str, "PlaybookEntry"]] = []

        if agent_ids:
            agents_to_check = agent_ids
        else:
            # 从数据库查所有有 playbook 的 Agent
            async with aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    "SELECT DISTINCT agent_id FROM playbook WHERE status = 'active'"
                )
                agents_to_check = [r[0] for r in await cursor.fetchall()]

        for aid in agents_to_check:
            pb = PersonalPlaybook(aid, self.db_path)
            rules = await pb.get_high_confidence_rules(min_confidence, min_applied)
            for r in rules:
                all_rules.append((aid, r))

        if not all_rules:
            return {"total_rules_evaluated": 0, "patterns_added": 0, "skills_updated": []}

        logger.info("Skill 蒸馏: 评估 %d 条高置信规则", len(all_rules))

        # 批量 LLM 评估通用性
        rules_text = "\n".join([
            f"[{agent_id}:{entry.id}] (confidence={entry.confidence:.2f}, applied={entry.applied_count}) {entry.rule}"
            for agent_id, entry in all_rules
        ])

        skill_ids = skill_loader.get_ids()
        skills_text = ", ".join(skill_ids)

        prompt = f"""你是一个知识管理专家。请评估以下 Agent 经验规则是否具有通用性。

## 规则列表
{rules_text}

## 可用 Skill 列表
{skills_text}

## 评估标准
对每条规则判断:
1. **universal** — 对所有使用相同 Skill 的 Agent 都有价值（通用经验）
2. **agent_specific** — 仅对该特定 Agent 有用（个人习惯/偏好）

对 universal 的规则，指定它属于哪个 skill_id，并提炼为通用表述。

## 输出格式（严格JSON数组）
[
  {{"rule_id": "xxx", "verdict": "universal", "skill_id": "data_analysis", "pattern": "通用表述"}},
  {{"rule_id": "yyy", "verdict": "agent_specific"}}
]

只输出JSON，不要其他文字。"""

        try:
            response = await self.llm.chat(
                model_alias="haiku",
                system="你是知识管理专家。严格输出JSON格式。",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=1500,
                temperature=0.2,
                agent_id="_skill_distiller",
            )

            text = response.content.strip()
            start = text.find("[")
            end = text.rfind("]")
            if start >= 0 and end > start:
                text = text[start:end + 1]
            evaluations = json.loads(text)
        except Exception as e:
            logger.warning("Skill 蒸馏 LLM 评估失败: %s", e)
            return {"total_rules_evaluated": len(all_rules), "patterns_added": 0, "skills_updated": [], "error": str(e)}

        # 写入 Skill YAML
        patterns_added = 0
        skills_updated = set()

        for ev in evaluations:
            if ev.get("verdict") != "universal":
                continue
            skill_id = ev.get("skill_id", "")
            pattern = ev.get("pattern", "")
            if not skill_id or not pattern or not skill_loader.has(skill_id):
                continue

            written = self._write_learned_pattern(skills_dir, skill_id, pattern)
            if written:
                patterns_added += 1
                skills_updated.add(skill_id)

        result = {
            "total_rules_evaluated": len(all_rules),
            "patterns_added": patterns_added,
            "skills_updated": list(skills_updated),
        }
        logger.info(
            "Skill 蒸馏完成: evaluated=%d added=%d skills=%s",
            len(all_rules), patterns_added, list(skills_updated),
        )
        return result

    @staticmethod
    def _write_learned_pattern(skills_dir: str, skill_id: str, pattern: str) -> bool:
        """将一条 learned_pattern 写入 Skill YAML 文件。"""
        skill_path = Path(skills_dir) / f"{skill_id}.yaml"
        if not skill_path.exists():
            logger.warning("Skill YAML 不存在: %s", skill_path)
            return False

        try:
            with open(skill_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}

            knowledge = data.get("knowledge", {})
            if not isinstance(knowledge, dict):
                knowledge = {}

            learned = knowledge.get("learned_patterns", [])
            if not isinstance(learned, list):
                learned = []

            # 去重：简单检查是否已存在相似内容
            for existing in learned:
                if isinstance(existing, str) and existing.strip() == pattern.strip():
                    return False

            learned.append(pattern)
            knowledge["learned_patterns"] = learned
            data["knowledge"] = knowledge

            with open(skill_path, "w", encoding="utf-8") as f:
                yaml.dump(data, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

            logger.info("Skill %s: 新增 learned_pattern", skill_id)
            return True
        except Exception as e:
            logger.warning("写入 learned_pattern 失败: %s %s", skill_id, e)
            return False
