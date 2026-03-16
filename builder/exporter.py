"""
AgentForge V3 — ProfileExporter: 导出器

将 BuildSession 中的 GeneratedProfile 导出为完整的 Profile 目录结构，
使其可以被 ForgeEngine 直接加载。

支持两种导出格式：
- 目录结构：直接写入 profiles/{name}/
- ZIP 压缩包：用于 Web 下载或交付客户
"""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from builder.models import BuildSession
    from memory.store import MemoryStore

logger = logging.getLogger(__name__)


class ProfileExporter:
    """Profile 导出器。"""

    def export(self, session: "BuildSession", output_dir: str) -> str:
        """
        导出完整的 Profile 目录结构。

        输出目录结构：
            {output_dir}/
            ├── profile.yaml
            ├── squads.yaml
            ├── heartbeats.yaml
            ├── guardrails_override.yaml
            ├── agents/
            │   ├── {agent_id}.yaml
            │   └── ...
            ├── workflows/
            │   ├── {workflow_name}.yaml
            │   └── ...
            └── knowledge/
                ├── {doc_name}
                └── ...

        返回: 输出目录路径
        """
        if not session.generated_profile:
            raise ValueError("会话中没有生成的 Profile")

        profile = session.generated_profile
        out = Path(output_dir)

        # 创建目录结构
        out.mkdir(parents=True, exist_ok=True)
        (out / "agents").mkdir(exist_ok=True)
        (out / "workflows").mkdir(exist_ok=True)
        (out / "knowledge").mkdir(exist_ok=True)

        files_written = 0

        # profile.yaml
        if profile.profile_yaml:
            self._write_file(out / "profile.yaml", profile.profile_yaml)
            files_written += 1

        # squads.yaml
        if profile.squads_yaml:
            self._write_file(out / "squads.yaml", profile.squads_yaml)
            files_written += 1

        # heartbeats.yaml
        if profile.heartbeats_yaml:
            self._write_file(out / "heartbeats.yaml", profile.heartbeats_yaml)
            files_written += 1

        # guardrails_override.yaml
        if profile.guardrails_yaml:
            self._write_file(out / "guardrails_override.yaml", profile.guardrails_yaml)
            files_written += 1

        # agents/*.yaml
        for agent_id, agent_yaml in profile.agents.items():
            self._write_file(out / "agents" / f"{agent_id}.yaml", agent_yaml)
            files_written += 1

        # workflows/*.yaml
        for wf_name, wf_yaml in profile.workflows.items():
            self._write_file(out / "workflows" / f"{wf_name}.yaml", wf_yaml)
            files_written += 1

        # knowledge/*
        for doc in profile.knowledge_docs:
            doc_name = doc.get("name", "unknown.md")
            doc_content = doc.get("content", "")
            if doc_content:
                self._write_file(out / "knowledge" / doc_name, doc_content)
                files_written += 1

        logger.info(
            "Profile 导出完成: %s（%d 个文件）",
            output_dir, files_written,
        )

        return str(out)

    def export_as_zip(self, session: "BuildSession") -> bytes:
        """导出为 ZIP 压缩包。"""
        if not session.generated_profile:
            raise ValueError("会话中没有生成的 Profile")

        profile = session.generated_profile
        buf = io.BytesIO()

        # 从 profile.yaml 提取 industry 作为 profile name
        profile_name = self._extract_profile_name(profile.profile_yaml)

        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            prefix = f"{profile_name}/"

            if profile.profile_yaml:
                zf.writestr(f"{prefix}profile.yaml", profile.profile_yaml)

            if profile.squads_yaml:
                zf.writestr(f"{prefix}squads.yaml", profile.squads_yaml)

            if profile.heartbeats_yaml:
                zf.writestr(f"{prefix}heartbeats.yaml", profile.heartbeats_yaml)

            if profile.guardrails_yaml:
                zf.writestr(f"{prefix}guardrails_override.yaml", profile.guardrails_yaml)

            for agent_id, agent_yaml in profile.agents.items():
                zf.writestr(f"{prefix}agents/{agent_id}.yaml", agent_yaml)

            for wf_name, wf_yaml in profile.workflows.items():
                zf.writestr(f"{prefix}workflows/{wf_name}.yaml", wf_yaml)

            for doc in profile.knowledge_docs:
                doc_name = doc.get("name", "unknown.md")
                doc_content = doc.get("content", "")
                if doc_content:
                    zf.writestr(f"{prefix}knowledge/{doc_name}", doc_content)

        logger.info("Profile ZIP 导出完成: %s", profile_name)
        return buf.getvalue()

    def get_export_summary(self, session: "BuildSession") -> dict:
        """获取导出摘要（文件清单、大小等）。"""
        if not session.generated_profile:
            return {"error": "无 Profile"}

        profile = session.generated_profile
        files = []

        if profile.profile_yaml:
            files.append({"path": "profile.yaml", "size": len(profile.profile_yaml)})
        if profile.squads_yaml:
            files.append({"path": "squads.yaml", "size": len(profile.squads_yaml)})
        if profile.heartbeats_yaml:
            files.append({"path": "heartbeats.yaml", "size": len(profile.heartbeats_yaml)})
        if profile.guardrails_yaml:
            files.append({"path": "guardrails_override.yaml", "size": len(profile.guardrails_yaml)})

        for aid, aml in profile.agents.items():
            files.append({"path": f"agents/{aid}.yaml", "size": len(aml)})
        for wf, wml in profile.workflows.items():
            files.append({"path": f"workflows/{wf}.yaml", "size": len(wml)})
        for doc in profile.knowledge_docs:
            files.append({"path": f"knowledge/{doc.get('name', '')}", "size": len(doc.get("content", ""))})

        return {
            "file_count": len(files),
            "total_size": sum(f["size"] for f in files),
            "files": files,
            "agents_count": len(profile.agents),
            "workflows_count": len(profile.workflows),
        }

    # ── 部署到 DB（组织级） ─────────────────────────────────

    async def deploy_to_db(
        self,
        session: "BuildSession",
        org_id: str,
        memory_store: "MemoryStore",
    ) -> dict:
        """
        将 Builder 生成的 Profile 部署到组织的 DB 表。

        写入: org_profiles, org_agents, org_workflows, org_scenarios, org_heartbeats
        返回: {"agents": N, "workflows": N, ...} 部署统计
        """
        if not session.generated_profile:
            raise ValueError("会话中没有生成的 Profile")

        profile = session.generated_profile
        stats = {"agents": 0, "workflows": 0, "heartbeats": 0, "scenarios": 0}

        # 1. 解析 profile.yaml → UPSERT org_profiles
        profile_data = {}
        if profile.profile_yaml:
            try:
                profile_data = yaml.safe_load(profile.profile_yaml) or {}
            except yaml.YAMLError:
                profile_data = {}

        await memory_store.upsert_org_profile(
            org_id=org_id,
            profile_name=profile_data.get("industry", "custom"),
            industry=profile_data.get("industry", ""),
            company_name=session.intake_data.company_name if session.intake_data else "",
            team_size=str(session.intake_data.team_size) if session.intake_data else "",
            profile_config={
                "glossary": profile_data.get("glossary", {}),
                "principles": profile_data.get("principles", []),
                "sop_triggers": profile_data.get("sop_triggers", []),
                "llm_preference": profile_data.get("llm_preference", {}),
                "kpi_definitions": profile_data.get("kpi_definitions", {}),
            },
            guardrails=yaml.safe_load(profile.guardrails_yaml) if profile.guardrails_yaml else {},
            squad_config=yaml.safe_load(profile.squads_yaml) if profile.squads_yaml else {},
        )

        # 2. 批量 UPSERT org_agents
        for agent_id, agent_yaml in profile.agents.items():
            try:
                agent_data = yaml.safe_load(agent_yaml) or {}
            except yaml.YAMLError:
                continue

            await memory_store.upsert_org_agent(org_id, agent_id, {
                "name": agent_data.get("name", agent_id),
                "role": agent_data.get("squad", ""),
                "persona": agent_data.get("soul_core", agent_data.get("soul", {}).get("essence", "")),
                "soul_snippet": agent_data.get("soul", {}).get("snippet", ""),
                "rules": agent_data.get("rules", {}),
                "identity": agent_data.get("identity", {}),
                "config": {
                    "llm": agent_data.get("llm", {}),
                    "memory": agent_data.get("memory", {}),
                    "capabilities": agent_data.get("capabilities", {}),
                },
                "skill_ids": [s.get("skill", "") for s in agent_data.get("skills", [])],
            })
            stats["agents"] += 1

        # 3. 批量 UPSERT org_workflows
        for wf_name, wf_yaml in profile.workflows.items():
            try:
                wf_data = yaml.safe_load(wf_yaml) or {}
            except yaml.YAMLError:
                continue

            wf_id = wf_name.replace(" ", "_").lower()
            await memory_store.upsert_org_workflow(org_id, wf_id, {
                "name": wf_data.get("name", wf_name),
                "description": wf_data.get("description", ""),
                "trigger_config": {"trigger": wf_data.get("trigger", "")},
                "nodes": wf_data.get("steps", []),
            })
            stats["workflows"] += 1

        # 4. UPSERT org_heartbeats
        if profile.heartbeats_yaml:
            try:
                hb_data = yaml.safe_load(profile.heartbeats_yaml) or {}
            except yaml.YAMLError:
                hb_data = {}

            jobs = hb_data.get("jobs", [])
            if isinstance(hb_data, list):
                jobs = hb_data

            for job in jobs:
                if not isinstance(job, dict):
                    continue
                hb_id = job.get("name", "").replace(" ", "_").lower()
                if not hb_id:
                    continue
                await memory_store.upsert_org_heartbeat(org_id, hb_id, {
                    "name": job.get("name", ""),
                    "cron": job.get("schedule", job.get("cron", "")),
                    "agent_id": job.get("agent", ""),
                    "instruction": job.get("instruction", ""),
                })
                stats["heartbeats"] += 1

        # 5. 清除组织 ProfileBundle 缓存
        # 由调用方（engine）负责 invalidate

        logger.info(
            "Profile 部署到 DB 完成: org=%s agents=%d workflows=%d heartbeats=%d",
            org_id, stats["agents"], stats["workflows"], stats["heartbeats"],
        )
        return stats

    # ── 工具方法 ─────────────────────────────────────────

    @staticmethod
    def _write_file(path: Path, content: str) -> None:
        """写入文件，确保末尾有换行。先验证 YAML，无效则自动修复。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        text = content.strip() + "\n"

        # 对 YAML 文件进行验证和修复
        if path.suffix in (".yaml", ".yml"):
            text = ProfileExporter._validate_and_repair_yaml(text, str(path))

        path.write_text(text, encoding="utf-8")

    @staticmethod
    def _normalize_smart_quotes(content: str) -> str:
        """
        将 Unicode 智能引号（LLM 常见输出）规范化为 ASCII 引号。

        常见替换：
        - U+201C/201D (\u201c\u201d) → " (ASCII 0x22)
        - U+2018/2019 (\u2018\u2019) → ' (ASCII 0x27)
        - U+FF02 (\uff02) fullwidth " → " (ASCII 0x22)
        - U+FF07 (\uff07) fullwidth ' → ' (ASCII 0x27)
        """
        replacements = {
            "\u201c": '"',   # LEFT DOUBLE QUOTATION MARK
            "\u201d": '"',   # RIGHT DOUBLE QUOTATION MARK
            "\u2018": "'",   # LEFT SINGLE QUOTATION MARK
            "\u2019": "'",   # RIGHT SINGLE QUOTATION MARK
            "\uff02": '"',   # FULLWIDTH QUOTATION MARK
            "\uff07": "'",   # FULLWIDTH APOSTROPHE
        }
        for old, new in replacements.items():
            content = content.replace(old, new)
        return content

    @staticmethod
    def _convert_dq_to_block_scalar(content: str) -> str:
        """
        将含有 \\n 转义和内嵌未转义双引号的双引号字符串转换为 block scalar (|)。

        LLM 常见错误模式：
          methodology: "1. 标题：\\n   - 关注"指标名"的变化...\\n"
        内嵌的 "指标名" 在 YAML 中是非法的（双引号字符串内的双引号需要转义）。
        解决方案：将这类字符串转为 block scalar 格式，避免引号转义问题。
        """
        lines = content.split("\n")
        result = []
        i = 0
        while i < len(lines):
            line = lines[i]
            stripped = line.lstrip()
            line_indent = len(line) - len(stripped)

            # 检测 key: "...含有\n..." 模式
            # 匹配: 可选缩进 + key + : + 空格 + " + 含\n的内容
            if '\\n' in line and ': "' in stripped and not stripped.startswith("-"):
                colon_pos = stripped.index(": ")
                key_part = stripped[:colon_pos]
                value_start = stripped[colon_pos + 2:]

                if value_start.startswith('"'):
                    # 收集完整的双引号字符串（可能跨多行）
                    full_value = value_start[1:]  # 去掉开头的 "
                    # 检查是否在本行闭合
                    closed = full_value.rstrip().endswith('"') and not full_value.rstrip().endswith('\\"')
                    if closed and '\\n' in full_value:
                        # 单行闭合但含\n
                        inner = full_value.rstrip()[:-1]  # 去掉结尾的 "
                    elif not closed:
                        # 多行：收集后续的续行
                        while i + 1 < len(lines):
                            next_l = lines[i + 1]
                            next_s = next_l.lstrip()
                            # 续行特征：上一行以 \ 结尾，或下一行以 \ 开头
                            if full_value.rstrip().endswith("\\") or next_s.startswith("\\"):
                                i += 1
                                full_value += " " + next_s
                            else:
                                break
                        # 去掉结尾的 "
                        if full_value.rstrip().endswith('"'):
                            inner = full_value.rstrip()[:-1]
                        else:
                            inner = full_value
                    else:
                        # 单行闭合且不含\n，不处理
                        result.append(line)
                        i += 1
                        continue

                    # 转换为 block scalar
                    # 清理续行标记
                    inner = inner.replace("\\\n", " ").replace("\\ ", " ")
                    # 移除多余的续行反斜杠（行尾的 \）
                    import re as _re
                    inner = _re.sub(r'\\\s*$', '', inner)
                    inner = _re.sub(r'\\\s+\\', ' ', inner)
                    # 替换 \n 为真实换行
                    inner = inner.replace("\\n", "\n")
                    # 替换 \t 为真实 tab
                    inner = inner.replace("\\t", "\t")

                    # 构建 block scalar
                    block_indent = " " * (line_indent + 2)
                    block_lines = inner.split("\n")
                    result.append(f'{" " * line_indent}{key_part}: |')
                    for bl in block_lines:
                        bl_clean = bl.strip()
                        if bl_clean:
                            result.append(f"{block_indent}{bl_clean}")
                        else:
                            result.append("")
                    i += 1
                    continue

            result.append(line)
            i += 1
        return "\n".join(result)

    @staticmethod
    def _fix_list_indentation(content: str) -> str:
        """
        修复列表项与父键同缩进的问题。

        LLM 常见错误：
          authority:     (indent=2)
          - "item"       (indent=2, 应该是 indent=4)
            sub: val     (indent=4, 列表项的子内容，也应增加2空格)

        同时处理：
          skills:        (indent=0)
          - skill: xxx   (indent=0, 应该是 indent=2)
            level: 5     (indent=2, 应该是 indent=4)
        """
        lines = content.split("\n")
        fixed = []
        i = 0
        while i < len(lines):
            line = lines[i]
            stripped = line.lstrip()
            indent = len(line) - len(stripped)

            # 检测 "key:" 格式（键后无值，下一行是列表项且同缩进）
            if (
                stripped.endswith(":")
                and not stripped.startswith("-")
                and not stripped.startswith("#")
                and i + 1 < len(lines)
            ):
                next_line = lines[i + 1]
                next_stripped = next_line.lstrip()
                next_indent = len(next_line) - len(next_stripped)

                # 下一行是列表项且与当前键同缩进 -> 需要缩进修复
                if next_stripped.startswith("- ") and next_indent == indent:
                    fixed.append(line)
                    i += 1
                    # 缩进所有属于这个列表的行（列表项 + 列表项的子内容）
                    while i < len(lines):
                        li = lines[i]
                        li_stripped = li.lstrip()
                        li_indent = len(li) - len(li_stripped)

                        if not li_stripped:
                            # 空行保留
                            fixed.append(li)
                            i += 1
                            continue

                        if li_stripped.startswith("- ") and li_indent == indent:
                            # 列表项：增加2空格
                            fixed.append("  " + li)
                            i += 1
                        elif li_indent > indent:
                            # 列表项的子内容（缩进比列表项深）：也增加2空格
                            fixed.append("  " + li)
                            i += 1
                        else:
                            # 回到父级或更高级别，停止
                            break
                    continue

            fixed.append(line)
            i += 1
        return "\n".join(fixed)

    @staticmethod
    def _fix_unclosed_quotes(content: str) -> str:
        """修复文件末尾未闭合的引号。"""
        lines = content.rstrip().split("\n")
        if lines:
            last = lines[-1].rstrip()
            # 检查最后一行是否有未闭合的引号
            if last.count('"') % 2 != 0:
                lines[-1] = lines[-1].rstrip() + '"'
            elif last.count("'") % 2 != 0:
                lines[-1] = lines[-1].rstrip() + "'"
        return "\n".join(lines)

    @staticmethod
    def _validate_and_repair_yaml(content: str, filepath: str = "") -> str:
        """
        验证 YAML 字符串是否合法，不合法则尝试自动修复。

        修复流水线（按顺序执行）：
        1. 智能引号规范化
        2. 空键行移除
        3. 未闭合引号修复
        4. 双引号内嵌\\n字符串 -> block scalar
        5. 列表缩进修复（含子内容）
        6. 冒号值加引号
        7. 激进全值加引号
        """
        import re

        # ── 预处理 1: 智能引号规范化 ──
        content = ProfileExporter._normalize_smart_quotes(content)

        # ── 预处理 2: 修复空键 ──
        fixed_lines = []
        for line in content.split("\n"):
            if re.match(r"^\s+:\s+\S", line):
                logger.warning("YAML 空键行已跳过 [%s]: %s", filepath, line.strip()[:60])
                continue
            fixed_lines.append(line)
        content = "\n".join(fixed_lines)

        # ── 预处理 3: 修复未闭合引号 ──
        content = ProfileExporter._fix_unclosed_quotes(content)

        # ── 预处理 4: 双引号+\\n 字符串转 block scalar ──
        content = ProfileExporter._convert_dq_to_block_scalar(content)

        # ── 预处理 5: 列表缩进修复 ──
        content = ProfileExporter._fix_list_indentation(content)

        # 验证
        try:
            yaml.safe_load(content)
            return content
        except yaml.YAMLError as orig_err:
            logger.warning("YAML 预处理后仍失败 [%s]: %s — 尝试策略修复", filepath, orig_err)

        # ── 策略 1: 对含冒号的值加引号 ──
        repaired_lines = []
        for line in content.split("\n"):
            stripped = line.lstrip()
            if not stripped or stripped.startswith("#") or stripped.startswith("---"):
                repaired_lines.append(line)
                continue
            if ":" in stripped and not stripped.startswith("-"):
                indent_str = line[: len(line) - len(stripped)]
                colon_idx = stripped.index(":")
                key_part = stripped[:colon_idx]
                rest = stripped[colon_idx + 1:]
                if rest and rest[0] == " ":
                    value = rest[1:]
                    if (
                        ":" in value
                        and not value.startswith('"')
                        and not value.startswith("'")
                        and not value.startswith("|")
                        and not value.startswith(">")
                        and not value.startswith("[")
                        and not value.startswith("{")
                    ):
                        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
                        repaired_lines.append(f'{indent_str}{key_part}: "{escaped}"')
                        continue
            repaired_lines.append(line)

        repaired = "\n".join(repaired_lines)
        try:
            yaml.safe_load(repaired)
            logger.info("YAML 策略1修复成功 [%s]", filepath)
            return repaired
        except yaml.YAMLError:
            pass

        # ── 策略 2: 激进 — 所有非引号值都加引号 ──
        try:
            aggressive_lines = []
            for line in content.split("\n"):
                stripped = line.lstrip()
                if not stripped or stripped.startswith("#") or stripped.startswith("---"):
                    aggressive_lines.append(line)
                    continue
                if ":" in stripped and not stripped.startswith("-"):
                    indent_str = line[: len(line) - len(stripped)]
                    colon_idx = stripped.index(":")
                    key_part = stripped[:colon_idx]
                    rest = stripped[colon_idx + 1:]
                    if rest and rest[0] == " ":
                        value = rest[1:]
                        if (
                            value
                            and not value.startswith('"')
                            and not value.startswith("'")
                            and not value.startswith("|")
                            and not value.startswith(">")
                            and not value.startswith("[")
                            and not value.startswith("{")
                            and not value.startswith("&")
                            and not value.startswith("*")
                        ):
                            escaped = value.replace("\\", "\\\\").replace('"', '\\"')
                            aggressive_lines.append(f'{indent_str}{key_part}: "{escaped}"')
                            continue
                aggressive_lines.append(line)

            aggressive = "\n".join(aggressive_lines)
            yaml.safe_load(aggressive)
            logger.info("YAML 策略2修复成功 [%s]", filepath)
            return aggressive
        except yaml.YAMLError:
            pass

        logger.warning("YAML 自动修复失败 [%s]，使用原始内容", filepath)
        return content

    @staticmethod
    def _extract_profile_name(profile_yaml: str) -> str:
        """从 profile.yaml 中提取 industry 作为目录名。"""
        try:
            data = yaml.safe_load(profile_yaml)
            if isinstance(data, dict):
                return data.get("industry", "custom") or "custom"
        except yaml.YAMLError:
            pass
        return "custom"
