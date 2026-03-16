"""
AgentForge V4 — Skill 自动发现

从执行模式（tool_call 组合）中聚类发现新技能，
与现有 Skill 库对比过滤后生成技能建议。

触发: 半月 Heartbeat 或手动调用
"""

from __future__ import annotations

import json
import logging
import uuid
from collections import Counter
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import aiosqlite

if TYPE_CHECKING:
    from core.llm import ResilientLLMClient
    from core.skill_loader import SkillLoader

logger = logging.getLogger(__name__)

# ── 建表 SQL ────────────────────────────────────────────

CREATE_SKILL_SUGGESTIONS_SQL = """
CREATE TABLE IF NOT EXISTS skill_suggestions (
    id TEXT PRIMARY KEY,
    suggested_name TEXT NOT NULL,
    description TEXT DEFAULT '',
    required_tools TEXT DEFAULT '[]',
    methodology TEXT DEFAULT '',
    evidence_missions TEXT DEFAULT '[]',
    occurrences INTEGER DEFAULT 0,
    confidence REAL DEFAULT 0.5,
    status TEXT DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT
)
"""

CREATE_SKILL_SUGGESTIONS_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_sks_status ON skill_suggestions(status)",
    "CREATE INDEX IF NOT EXISTS idx_sks_created ON skill_suggestions(created_at DESC)",
]


class SkillDiscovery:
    """
    技能自动发现引擎。

    用法:
        discovery = SkillDiscovery(llm_client, "data/memories.db")
        await discovery.init()
        suggestions = await discovery.discover(days=30, min_occurrences=3)
    """

    def __init__(
        self,
        llm_client: "ResilientLLMClient",
        db_path: str = "data/memories.db",
        org_id: str = "",
    ):
        self.llm = llm_client
        self.db_path = db_path
        self.org_id = org_id
        self._initialized = False

    async def init(self) -> None:
        """建表。"""
        if self._initialized:
            return
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(CREATE_SKILL_SUGGESTIONS_SQL)
            for sql in CREATE_SKILL_SUGGESTIONS_INDEX_SQL:
                await db.execute(sql)
            await db.commit()
        self._initialized = True

    # ── 发现流程 ──────────────────────────────────────────

    async def discover(
        self,
        skill_loader: "SkillLoader | None" = None,
        days: int = 30,
        min_occurrences: int = 3,
    ) -> list[dict]:
        """
        从执行历史中发现新技能模式。

        流程:
        1. 提取 tool_call 模式（按 mission 聚合工具组合）
        2. 按工具集聚类，过滤出现 >= min_occurrences 的
        3. 去除已匹配现有 Skill 的（工具重叠 > 80%）
        4. LLM 生成技能建议

        Returns:
            list of skill suggestion dicts
        """
        await self.init()

        # 1. 提取 tool_call 模式
        patterns = await self._fetch_tool_patterns(days)
        if not patterns:
            logger.info("Skill 发现: 无工具调用模式")
            return []

        # 2. 聚类
        clusters = self._cluster_patterns(patterns, min_occurrences)
        if not clusters:
            logger.info("Skill 发现: 无满足阈值的聚类")
            return []

        # 3. 过滤已知技能
        if skill_loader:
            clusters = self._filter_known_skills(clusters, skill_loader)

        if not clusters:
            logger.info("Skill 发现: 所有聚类已被现有 Skill 覆盖")
            return []

        # 4. LLM 生成建议
        suggestions = await self._generate_skill_suggestions(clusters)

        # 5. 持久化
        now = datetime.now().isoformat()
        saved = []
        async with aiosqlite.connect(self.db_path) as db:
            for s in suggestions:
                sid = uuid.uuid4().hex[:12]
                await db.execute(
                    """INSERT INTO skill_suggestions
                       (id, suggested_name, description, required_tools,
                        methodology, evidence_missions, occurrences,
                        confidence, status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
                    (
                        sid,
                        s.get("name", ""),
                        s.get("description", ""),
                        json.dumps(s.get("required_tools", []), ensure_ascii=False),
                        s.get("methodology", ""),
                        json.dumps(s.get("evidence_missions", []), ensure_ascii=False),
                        s.get("occurrences", 0),
                        s.get("confidence", 0.5),
                        now,
                    ),
                )
                s["id"] = sid
                s["status"] = "pending"
                s["created_at"] = now
                saved.append(s)
            await db.commit()

        logger.info("Skill 发现: 生成 %d 条技能建议", len(saved))
        return saved

    # ── 模式提取 ──────────────────────────────────────────

    async def _fetch_tool_patterns(self, days: int) -> list[dict]:
        """从 mission_traces 提取每个 mission 的工具使用模式。"""
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()
        patterns = []

        try:
            async with aiosqlite.connect(self.db_path) as db:
                # 检查表存在
                cursor = await db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='mission_traces'"
                )
                if not await cursor.fetchone():
                    return patterns

                # 按 mission 聚合 tool_call
                cursor = await db.execute(
                    """SELECT mission_id, GROUP_CONCAT(content, '|') as tools
                       FROM mission_traces
                       WHERE event_type = 'tool_call' AND timestamp >= ?
                       GROUP BY mission_id
                       HAVING COUNT(*) >= 2""",
                    (cutoff,),
                )
                for row in await cursor.fetchall():
                    mission_id = row[0]
                    tool_names = list(set(row[1].split("|")))
                    if len(tool_names) >= 2:
                        patterns.append({
                            "mission_id": mission_id,
                            "tools": sorted(tool_names),
                        })
        except Exception as e:
            logger.warning("工具模式提取失败: %s", e)

        return patterns

    def _cluster_patterns(
        self, patterns: list[dict], min_occurrences: int,
    ) -> list[dict]:
        """按工具集合聚类，返回出现次数 >= min_occurrences 的簇。"""
        # frozenset 作为 key 来聚合相同工具组合
        tool_clusters: dict[frozenset, list] = {}
        for p in patterns:
            key = frozenset(p["tools"])
            if key not in tool_clusters:
                tool_clusters[key] = []
            tool_clusters[key].append(p["mission_id"])

        clusters = []
        for tool_set, mission_ids in tool_clusters.items():
            if len(mission_ids) >= min_occurrences:
                clusters.append({
                    "tools": sorted(tool_set),
                    "occurrences": len(mission_ids),
                    "evidence_missions": mission_ids[:10],  # 最多保留10个
                })

        # 按出现次数降序
        clusters.sort(key=lambda c: c["occurrences"], reverse=True)
        return clusters

    @staticmethod
    def _filter_known_skills(
        clusters: list[dict],
        skill_loader: "SkillLoader",
    ) -> list[dict]:
        """过滤已被现有 Skill 覆盖的聚类（工具重叠 > 80%）。"""
        existing_skill_tools = []
        for skill in skill_loader.get_all():
            existing_skill_tools.append(set(skill.required_tools))

        filtered = []
        for cluster in clusters:
            cluster_tools = set(cluster["tools"])
            is_known = False
            for skill_tools in existing_skill_tools:
                if not skill_tools:
                    continue
                overlap = len(cluster_tools & skill_tools) / len(cluster_tools | skill_tools)
                if overlap > 0.8:
                    is_known = True
                    break
            if not is_known:
                filtered.append(cluster)

        return filtered

    # ── LLM 生成建议 ──────────────────────────────────────

    async def _generate_skill_suggestions(self, clusters: list[dict]) -> list[dict]:
        """调用 LLM 为每个工具聚类生成技能定义建议。"""
        clusters_text = json.dumps(clusters, ensure_ascii=False, indent=2)

        prompt = f"""你是一个技能体系设计专家。以下是从执行日志中发现的工具使用模式聚类。
每个聚类代表一种重复出现的工具组合，可能对应一个尚未定义的技能。

## 工具模式聚类
{clusters_text}

## 任务
为每个有意义的聚类设计一个新技能定义：
- skill_id: 英文下划线命名（如 competitor_monitoring）
- name: 中文技能名称
- description: 技能描述（1-2句话）
- required_tools: 从聚类工具中选核心工具
- methodology: 简短的方法论描述

## 输出格式（严格JSON数组）
[
  {{
    "name": "competitor_monitoring",
    "display_name": "竞品监控",
    "description": "定期监控竞品动态",
    "required_tools": ["web_search", "data_analysis"],
    "methodology": "1. 搜索竞品信息 2. 分析对比 3. 输出报告",
    "occurrences": 5,
    "evidence_missions": ["m1", "m2"],
    "confidence": 0.7
  }}
]

- 如果某个聚类看起来是随机噪音而非有意义的技能，跳过它
- confidence 范围 0.4-0.9
- 只输出JSON，不要其他文字"""

        try:
            response = await self.llm.chat(
                model_alias="haiku",
                system="你是技能体系设计专家。严格输出JSON格式。",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=1500,
                temperature=0.3,
                agent_id="_skill_discovery",
            )

            text = response.content.strip()
            start = text.find("[")
            end = text.rfind("]")
            if start >= 0 and end > start:
                text = text[start:end + 1]
            suggestions = json.loads(text)

            # 回填 occurrences 和 evidence_missions
            for i, s in enumerate(suggestions):
                if i < len(clusters):
                    s.setdefault("occurrences", clusters[i]["occurrences"])
                    s.setdefault("evidence_missions", clusters[i]["evidence_missions"])

            return suggestions
        except Exception as e:
            logger.warning("Skill 发现 LLM 生成失败: %s", e)
            return []

    # ── 建议管理 ──────────────────────────────────────────

    async def accept_suggestion(
        self,
        suggestion_id: str,
        skills_dir: str | None = None,
    ) -> bool:
        """采纳一条技能建议，可选写入 Skill YAML。"""
        await self.init()
        now = datetime.now().isoformat()

        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM skill_suggestions WHERE id = ?",
                (suggestion_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False

            await db.execute(
                "UPDATE skill_suggestions SET status = 'accepted', resolved_at = ? WHERE id = ?",
                (now, suggestion_id),
            )
            await db.commit()

            # 可选：生成 Skill YAML 文件
            if skills_dir:
                self._write_skill_yaml(skills_dir, dict(row))

        return True

    async def ignore_suggestion(self, suggestion_id: str) -> bool:
        """忽略一条建议。"""
        await self.init()
        now = datetime.now().isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE skill_suggestions SET status = 'ignored', resolved_at = ? WHERE id = ?",
                (now, suggestion_id),
            )
            await db.commit()
        return True

    async def get_pending_suggestions(self) -> list[dict]:
        """获取待处理的技能建议。"""
        await self.init()
        org_and = "AND org_id = ?" if self.org_id else ""
        org_params = (self.org_id,) if self.org_id else ()
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                f"""SELECT * FROM skill_suggestions
                   WHERE status = 'pending' {org_and}
                   ORDER BY occurrences DESC, confidence DESC""",
                org_params,
            )
            return [dict(r) for r in await cursor.fetchall()]

    @staticmethod
    def _write_skill_yaml(skills_dir: str, suggestion: dict) -> bool:
        """将采纳的建议写入 Skill YAML 文件。"""
        import yaml
        from pathlib import Path

        name = suggestion.get("suggested_name", "")
        if not name:
            return False

        # 生成 skill_id
        skill_id = name.lower().replace(" ", "_").replace("-", "_")
        skill_path = Path(skills_dir) / f"{skill_id}.yaml"

        if skill_path.exists():
            logger.warning("Skill YAML 已存在: %s", skill_path)
            return False

        try:
            tools = suggestion.get("required_tools", "[]")
            if isinstance(tools, str):
                tools = json.loads(tools)

            data = {
                "skill_id": skill_id,
                "name": name,
                "version": "1.0",
                "description": suggestion.get("description", ""),
                "required_tools": tools,
                "optional_tools": [],
                "knowledge": {
                    "methodology": suggestion.get("methodology", ""),
                },
                "quality_criteria": {
                    "must_have": [],
                    "nice_to_have": [],
                },
                "complexity_levels": {
                    "basic": "",
                    "intermediate": "",
                    "advanced": "",
                },
            }

            with open(skill_path, "w", encoding="utf-8") as f:
                yaml.dump(data, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

            logger.info("生成 Skill YAML: %s", skill_path)
            return True
        except Exception as e:
            logger.warning("写入 Skill YAML 失败: %s", e)
            return False
