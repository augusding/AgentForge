"""
AgentForge V3 — ProfileOptimizer: 持续优化器

基于已部署 Profile 的运行数据持续优化：
- Quality Gate 数据：哪些任务评分低？哪些频繁重试？
- Token 消耗数据：哪些 Agent 消耗异常高？
- 审批数据：哪些任务被频繁拒绝或修改？
- 用户反馈：满意/不满意标记
"""

from __future__ import annotations

import json
import logging
from typing import Any

import yaml

logger = logging.getLogger(__name__)


class ProfileOptimizer:
    """Profile 持续优化器。"""

    def __init__(self, llm_client, stats_provider=None):
        self._llm = llm_client
        self._stats = stats_provider

    async def analyze_feedback(self, profile_name: str, days: int = 30) -> dict:
        """
        分析已部署 Profile 的运行反馈数据。

        返回: {
            quality_issues: [...],    # 质量问题
            token_anomalies: [...],   # Token 异常
            approval_patterns: [...], # 审批模式
            user_feedback: {...},     # 用户反馈统计
        }
        """
        if not self._stats:
            return self._generate_placeholder_analysis(profile_name, days)

        # 从 stats_provider 收集数据
        raw_data = await self._collect_stats(profile_name, days)
        analysis = await self._analyze_with_llm(profile_name, raw_data)
        return analysis

    async def suggest_improvements(self, profile_name: str) -> list[dict]:
        """
        生成优化建议。

        每个建议: {
            target: str,          # 修改目标（agent_id 或 workflow name）
            change_type: str,     # "soul_update" | "workflow_update" | "model_change" | "guardrail_update"
            description: str,     # 修改描述
            before: str,          # 修改前
            after: str,           # 修改后
            confidence: float,    # 置信度 0-1
        }
        """
        # 先获取分析结果
        analysis = await self.analyze_feedback(profile_name)

        prompt = f"""基于以下 Profile "{profile_name}" 的运行分析数据，生成优化建议。

## 分析数据
{json.dumps(analysis, ensure_ascii=False, indent=2)}

## 输出要求
输出 JSON 数组，每个建议包含：
- target: 修改目标（agent_id 或 workflow name）
- change_type: "soul_update" | "workflow_update" | "model_change" | "guardrail_update"
- description: 修改描述
- before: 修改前的关键内容
- after: 修改后的建议内容
- confidence: 置信度 0-1

优化优先级：
1. 修复频繁失败的 Agent（soul 不够具体）
2. 降低 Token 消耗（切换更小模型或优化 prompt）
3. 改善用户满意度低的环节
4. 减少不必要的审批（降低 false positive）

最多输出 5 条建议。只输出 JSON 数组。"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="你是 AgentForge Profile 优化专家。分析运行数据并给出精准优化建议。只输出 JSON。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=3000,
            agent_id="profile-optimizer",
        )

        suggestions = self._parse_json(response.content)
        if isinstance(suggestions, list):
            return suggestions
        return []

    async def apply_improvement(
        self,
        profile_name: str,
        suggestion: dict,
        profile_dir: str = "",
    ) -> dict:
        """
        应用一条优化建议。

        返回: {applied: bool, target: str, changes: str}
        """
        target = suggestion.get("target", "")
        change_type = suggestion.get("change_type", "")
        after_content = suggestion.get("after", "")

        if not target or not change_type or not after_content:
            return {"applied": False, "target": target, "changes": "建议内容不完整"}

        if not profile_dir:
            profile_dir = f"profiles/{profile_name}"

        result = {"applied": False, "target": target, "changes": ""}

        if change_type == "soul_update":
            result = await self._apply_soul_update(profile_dir, target, suggestion)
        elif change_type == "workflow_update":
            result = await self._apply_workflow_update(profile_dir, target, suggestion)
        elif change_type == "model_change":
            result = await self._apply_model_change(profile_dir, target, suggestion)
        elif change_type == "guardrail_update":
            result = await self._apply_guardrail_update(profile_dir, suggestion)

        return result

    # ── 内部方法 ─────────────────────────────────────────

    async def _collect_stats(self, profile_name: str, days: int) -> dict:
        """从 stats_provider 收集运行数据。"""
        data: dict[str, Any] = {}
        if self._stats:
            try:
                if hasattr(self._stats, "get_quality_stats"):
                    data["quality"] = await self._stats.get_quality_stats(profile_name, days)
                if hasattr(self._stats, "get_token_stats"):
                    data["tokens"] = await self._stats.get_token_stats(profile_name, days)
                if hasattr(self._stats, "get_approval_stats"):
                    data["approvals"] = await self._stats.get_approval_stats(profile_name, days)
                if hasattr(self._stats, "get_feedback_stats"):
                    data["feedback"] = await self._stats.get_feedback_stats(profile_name, days)
            except Exception as e:
                logger.warning("收集统计数据失败: %s", e)
        return data

    async def _analyze_with_llm(self, profile_name: str, raw_data: dict) -> dict:
        """用 LLM 分析原始运行数据。"""
        prompt = f"""分析以下 Profile "{profile_name}" 的运行数据，识别问题和优化机会。

数据:
{json.dumps(raw_data, ensure_ascii=False, indent=2, default=str)}

输出 JSON:
{{
    "quality_issues": [{{"agent_id": "", "issue": "", "frequency": 0, "severity": "high|medium|low"}}],
    "token_anomalies": [{{"agent_id": "", "avg_tokens": 0, "expected": 0, "suggestion": ""}}],
    "approval_patterns": [{{"workflow": "", "rejection_rate": 0.0, "common_reason": ""}}],
    "user_feedback": {{"satisfaction_rate": 0.0, "top_complaints": [], "top_praises": []}}
}}"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="分析 Profile 运行数据。只输出 JSON。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=2000,
            agent_id="profile-optimizer",
        )

        return self._parse_json(response.content) or self._generate_placeholder_analysis(profile_name, 30)

    def _generate_placeholder_analysis(self, profile_name: str, days: int) -> dict:
        """当没有 stats_provider 时，返回占位分析结果。"""
        return {
            "quality_issues": [],
            "token_anomalies": [],
            "approval_patterns": [],
            "user_feedback": {
                "satisfaction_rate": 0.0,
                "top_complaints": [],
                "top_praises": [],
            },
            "note": f"Profile '{profile_name}' 暂无 {days} 天内的运行数据",
        }

    async def _apply_soul_update(
        self, profile_dir: str, agent_id: str, suggestion: dict
    ) -> dict:
        """应用 soul 更新。"""
        from pathlib import Path
        agent_path = Path(profile_dir) / "agents" / f"{agent_id}.yaml"
        if not agent_path.exists():
            return {"applied": False, "target": agent_id, "changes": f"Agent 文件不存在: {agent_path}"}

        content = agent_path.read_text(encoding="utf-8")
        after = suggestion.get("after", "")

        # 用 LLM 生成修改后的完整 YAML
        prompt = f"""修改以下 Agent 配置的 soul 部分：

原始配置：
{content}

修改建议：{suggestion.get('description', '')}
修改内容：{after}

输出完整的修改后 YAML。只修改 soul 相关字段。不要用 ```yaml 包裹。"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="只输出修改后的完整 YAML。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=2000,
            agent_id="profile-optimizer",
        )

        new_yaml = self._extract_yaml(response.content)
        try:
            yaml.safe_load(new_yaml)  # 验证语法
            agent_path.write_text(new_yaml.strip() + "\n", encoding="utf-8")
            return {"applied": True, "target": agent_id, "changes": suggestion.get("description", "")}
        except yaml.YAMLError as e:
            return {"applied": False, "target": agent_id, "changes": f"YAML 语法错误: {e}"}

    async def _apply_workflow_update(
        self, profile_dir: str, workflow_name: str, suggestion: dict
    ) -> dict:
        """应用 workflow 更新。"""
        from pathlib import Path
        wf_path = Path(profile_dir) / "workflows" / f"{workflow_name}.yaml"
        if not wf_path.exists():
            return {"applied": False, "target": workflow_name, "changes": f"Workflow 文件不存在: {wf_path}"}

        content = wf_path.read_text(encoding="utf-8")
        prompt = f"""修改以下 Workflow 配置：

原始配置：
{content}

修改建议：{suggestion.get('description', '')}
修改内容：{suggestion.get('after', '')}

输出完整的修改后 YAML。不要用 ```yaml 包裹。"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="只输出修改后的完整 YAML。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=2000,
            agent_id="profile-optimizer",
        )

        new_yaml = self._extract_yaml(response.content)
        try:
            yaml.safe_load(new_yaml)
            wf_path.write_text(new_yaml.strip() + "\n", encoding="utf-8")
            return {"applied": True, "target": workflow_name, "changes": suggestion.get("description", "")}
        except yaml.YAMLError as e:
            return {"applied": False, "target": workflow_name, "changes": f"YAML 语法错误: {e}"}

    async def _apply_model_change(
        self, profile_dir: str, agent_id: str, suggestion: dict
    ) -> dict:
        """应用模型切换。"""
        from pathlib import Path
        agent_path = Path(profile_dir) / "agents" / f"{agent_id}.yaml"
        if not agent_path.exists():
            return {"applied": False, "target": agent_id, "changes": f"Agent 文件不存在"}

        content = agent_path.read_text(encoding="utf-8")
        try:
            data = yaml.safe_load(content)
            if not isinstance(data, dict):
                return {"applied": False, "target": agent_id, "changes": "无效的 YAML"}

            # 更新 llm 配置
            new_model = suggestion.get("after", "").strip()
            if new_model:
                if "llm" not in data:
                    data["llm"] = {}
                data["llm"]["default_model"] = new_model

            new_yaml = yaml.dump(data, allow_unicode=True, default_flow_style=False, sort_keys=False)
            agent_path.write_text(new_yaml, encoding="utf-8")
            return {
                "applied": True,
                "target": agent_id,
                "changes": f"模型切换为 {new_model}",
            }
        except yaml.YAMLError as e:
            return {"applied": False, "target": agent_id, "changes": f"YAML 错误: {e}"}

    async def _apply_guardrail_update(
        self, profile_dir: str, suggestion: dict
    ) -> dict:
        """应用护栏更新。"""
        from pathlib import Path
        gr_path = Path(profile_dir) / "guardrails_override.yaml"
        if not gr_path.exists():
            return {"applied": False, "target": "guardrails", "changes": "文件不存在"}

        content = gr_path.read_text(encoding="utf-8")
        prompt = f"""修改以下护栏配置：

原始配置：
{content}

修改建议：{suggestion.get('description', '')}
修改内容：{suggestion.get('after', '')}

输出完整的修改后 YAML。不要用 ```yaml 包裹。"""

        response = await self._llm.chat(
            model_alias="sonnet",
            system="只输出修改后的完整 YAML。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=1500,
            agent_id="profile-optimizer",
        )

        new_yaml = self._extract_yaml(response.content)
        try:
            yaml.safe_load(new_yaml)
            gr_path.write_text(new_yaml.strip() + "\n", encoding="utf-8")
            return {"applied": True, "target": "guardrails", "changes": suggestion.get("description", "")}
        except yaml.YAMLError as e:
            return {"applied": False, "target": "guardrails", "changes": f"YAML 语法错误: {e}"}

    # ── 工具方法 ─────────────────────────────────────────

    @staticmethod
    def _extract_yaml(text: str) -> str:
        """从 LLM 输出中提取 YAML。"""
        import re
        text = text.strip()
        if "```yaml" in text or "```yml" in text:
            match = re.search(r"```(?:yaml|yml)\s*\n(.*?)```", text, re.DOTALL)
            if match:
                return match.group(1).strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            return "\n".join(lines).strip()
        return text

    @staticmethod
    def _parse_json(text: str) -> Any:
        """安全解析 JSON。"""
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            text = "\n".join(lines)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            for i, c in enumerate(text):
                if c in ("{", "["):
                    bracket = "}" if c == "{" else "]"
                    for j in range(len(text) - 1, i, -1):
                        if text[j] == bracket:
                            try:
                                return json.loads(text[i : j + 1])
                            except json.JSONDecodeError:
                                break
                    break
            return None
