"""
AgentForge V4 — 工作流版本管理

支持:
- 多版本共存: 同名工作流多个版本并行
- 版本选择: 指定版本执行（默认最新）
- 版本归档: 旧版本自动存入 workflow_versions/ 目录
- 变更记录: 每次版本变更记录 changelog
- 版本回滚: 快速回退到指定版本

目录结构:
    profiles/<profile>/workflows/
        ad-campaign.yaml          ← 当前活跃版本
    profiles/<profile>/workflow_versions/
        ad-campaign/
            2.0.yaml              ← 历史版本
            1.0.yaml
            changelog.yaml        ← 变更记录
"""

from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from core.models import WorkflowV2
from core.workflow_schema import parse_workflow, workflow_to_dict

logger = logging.getLogger(__name__)


# ── 数据结构 ────────────────────────────────────────────

@dataclass
class VersionInfo:
    """工作流版本信息。"""
    name: str
    version: str
    description: str = ""
    is_active: bool = False
    file_path: str = ""
    created_at: str = ""


@dataclass
class ChangelogEntry:
    """版本变更记录。"""
    version: str
    timestamp: str
    action: str     # "create" | "update" | "rollback" | "archive"
    description: str = ""
    changes: list[str] = field(default_factory=list)


# ── 版本管理器 ──────────────────────────────────────────

class WorkflowVersionManager:
    """
    工作流版本管理器。

    用法:
        mgr = WorkflowVersionManager(profile_path)
        versions = mgr.list_versions("ad-campaign")
        wf = mgr.get_version("ad-campaign", "1.0")
        mgr.save_new_version(workflow_v2, description="Added new node")
        mgr.rollback("ad-campaign", "1.0")
    """

    def __init__(self, profile_path: str | Path):
        self.profile_path = Path(profile_path)
        self.workflows_dir = self.profile_path / "workflows"
        self.versions_dir = self.profile_path / "workflow_versions"

    # ── 查询 ──────────────────────────────────────────────

    def list_versions(self, workflow_name: str) -> list[VersionInfo]:
        """列出指定工作流的所有版本（含当前活跃版本）。"""
        versions: list[VersionInfo] = []

        # 1. 当前活跃版本（workflows/ 目录下）
        active_path = self.workflows_dir / f"{workflow_name}.yaml"
        if active_path.is_file():
            try:
                raw = self._load_yaml(active_path)
                versions.append(VersionInfo(
                    name=workflow_name,
                    version=raw.get("version", "unknown"),
                    description=raw.get("description", ""),
                    is_active=True,
                    file_path=str(active_path),
                ))
            except Exception as e:
                logger.warning("读取活跃版本失败: %s — %s", active_path, e)

        # 2. 历史版本（workflow_versions/<name>/ 目录下）
        version_dir = self.versions_dir / workflow_name
        if version_dir.is_dir():
            for f in sorted(version_dir.glob("*.yaml"), reverse=True):
                if f.stem == "changelog":
                    continue
                try:
                    raw = self._load_yaml(f)
                    ver = raw.get("version", f.stem)
                    versions.append(VersionInfo(
                        name=workflow_name,
                        version=ver,
                        description=raw.get("description", ""),
                        is_active=False,
                        file_path=str(f),
                    ))
                except Exception:
                    pass

        return versions

    def get_version(
        self,
        workflow_name: str,
        version: str | None = None,
    ) -> WorkflowV2 | None:
        """
        获取指定版本的工作流。

        Args:
            workflow_name: 工作流名称
            version: 版本号（None = 当前活跃版本）

        Returns:
            WorkflowV2 对象或 None
        """
        if version is None:
            # 返回当前活跃版本
            path = self.workflows_dir / f"{workflow_name}.yaml"
        else:
            # 先检查版本目录
            path = self.versions_dir / workflow_name / f"{version}.yaml"
            if not path.is_file():
                # 可能活跃版本就是请求的版本
                active_path = self.workflows_dir / f"{workflow_name}.yaml"
                if active_path.is_file():
                    raw = self._load_yaml(active_path)
                    if raw.get("version") == version:
                        path = active_path
                    else:
                        return None
                else:
                    return None

        if not path.is_file():
            return None

        try:
            raw = self._load_yaml(path)
            return parse_workflow(raw)
        except Exception as e:
            logger.error("解析版本文件失败: %s — %s", path, e)
            return None

    def get_changelog(self, workflow_name: str) -> list[ChangelogEntry]:
        """获取工作流的变更记录。"""
        changelog_path = self.versions_dir / workflow_name / "changelog.yaml"
        if not changelog_path.is_file():
            return []

        try:
            raw = self._load_yaml(changelog_path)
            entries = []
            for item in raw.get("entries", []):
                entries.append(ChangelogEntry(
                    version=item.get("version", ""),
                    timestamp=item.get("timestamp", ""),
                    action=item.get("action", ""),
                    description=item.get("description", ""),
                    changes=item.get("changes", []),
                ))
            return entries
        except Exception as e:
            logger.warning("读取 changelog 失败: %s", e)
            return []

    # ── 写入 ──────────────────────────────────────────────

    def save_new_version(
        self,
        workflow: WorkflowV2,
        description: str = "",
        changes: list[str] | None = None,
    ) -> str:
        """
        保存新版本工作流。

        逻辑:
        1. 如果 workflows/ 下已有同名文件 → 归档到 workflow_versions/
        2. 将新版本写入 workflows/ 下
        3. 记录 changelog

        Args:
            workflow: 新版本工作流
            description: 变更描述
            changes: 具体变更列表

        Returns:
            新版本号
        """
        name = workflow.name
        new_version = workflow.version or "1.0"

        # 确保目录存在
        self.workflows_dir.mkdir(parents=True, exist_ok=True)
        version_dir = self.versions_dir / name
        version_dir.mkdir(parents=True, exist_ok=True)

        # 1. 归档当前版本
        active_path = self.workflows_dir / f"{name}.yaml"
        if active_path.is_file():
            try:
                old_raw = self._load_yaml(active_path)
                old_version = old_raw.get("version", "0.0")
                archive_path = version_dir / f"{old_version}.yaml"
                if not archive_path.exists():
                    shutil.copy2(active_path, archive_path)
                    logger.info("已归档旧版本: %s v%s", name, old_version)
            except Exception as e:
                logger.warning("归档旧版本失败: %s", e)

        # 2. 写入新版本
        wf_dict = workflow_to_dict(workflow)
        self._save_yaml(active_path, wf_dict)
        logger.info("新版本已保存: %s v%s", name, new_version)

        # 3. 记录 changelog
        self._append_changelog(name, ChangelogEntry(
            version=new_version,
            timestamp=time.strftime("%Y-%m-%d %H:%M:%S"),
            action="update",
            description=description,
            changes=changes or [],
        ))

        return new_version

    def rollback(
        self,
        workflow_name: str,
        target_version: str,
    ) -> bool:
        """
        回滚到指定版本。

        Args:
            workflow_name: 工作流名称
            target_version: 目标版本号

        Returns:
            是否成功
        """
        # 找到目标版本文件
        target_path = self.versions_dir / workflow_name / f"{target_version}.yaml"
        if not target_path.is_file():
            logger.error("目标版本文件不存在: %s", target_path)
            return False

        active_path = self.workflows_dir / f"{workflow_name}.yaml"

        # 归档当前版本
        if active_path.is_file():
            try:
                old_raw = self._load_yaml(active_path)
                old_version = old_raw.get("version", "current")
                archive_path = self.versions_dir / workflow_name / f"{old_version}.yaml"
                if not archive_path.exists():
                    shutil.copy2(active_path, archive_path)
            except Exception:
                pass

        # 用目标版本替换当前文件
        shutil.copy2(target_path, active_path)
        logger.info("已回滚: %s → v%s", workflow_name, target_version)

        # 记录 changelog
        self._append_changelog(workflow_name, ChangelogEntry(
            version=target_version,
            timestamp=time.strftime("%Y-%m-%d %H:%M:%S"),
            action="rollback",
            description=f"Rolled back to version {target_version}",
        ))

        return True

    def archive_version(
        self,
        workflow_name: str,
        version: str | None = None,
    ) -> bool:
        """
        手动归档当前活跃版本到 versions 目录。

        Args:
            workflow_name: 工作流名称
            version: 覆盖版本号（默认从文件中读取）
        """
        active_path = self.workflows_dir / f"{workflow_name}.yaml"
        if not active_path.is_file():
            return False

        raw = self._load_yaml(active_path)
        ver = version or raw.get("version", "unknown")

        version_dir = self.versions_dir / workflow_name
        version_dir.mkdir(parents=True, exist_ok=True)

        archive_path = version_dir / f"{ver}.yaml"
        shutil.copy2(active_path, archive_path)

        self._append_changelog(workflow_name, ChangelogEntry(
            version=ver,
            timestamp=time.strftime("%Y-%m-%d %H:%M:%S"),
            action="archive",
            description=f"Archived version {ver}",
        ))

        logger.info("已手动归档: %s v%s", workflow_name, ver)
        return True

    # ── 内部方法 ──────────────────────────────────────────

    def _append_changelog(self, workflow_name: str, entry: ChangelogEntry) -> None:
        """追加 changelog 条目。"""
        changelog_path = self.versions_dir / workflow_name / "changelog.yaml"
        changelog_path.parent.mkdir(parents=True, exist_ok=True)

        if changelog_path.is_file():
            data = self._load_yaml(changelog_path)
        else:
            data = {"workflow": workflow_name, "entries": []}

        data["entries"].insert(0, {
            "version": entry.version,
            "timestamp": entry.timestamp,
            "action": entry.action,
            "description": entry.description,
            "changes": entry.changes,
        })

        self._save_yaml(changelog_path, data)

    @staticmethod
    def _load_yaml(path: Path) -> dict:
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    @staticmethod
    def _save_yaml(path: Path, data: dict) -> None:
        with open(path, "w", encoding="utf-8") as f:
            yaml.dump(data, f, allow_unicode=True, default_flow_style=False, sort_keys=False)
