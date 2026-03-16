"""
本地文件夹连接器 — 扫描本地目录中的文档文件。

支持功能：
- 路径扫描（递归/非递归）
- 文件类型过滤（glob 模式）
- 增量检测（基于 mtime）
- 实时监控模式（watchdog，Phase 2）
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from knowledge.connectors.base import (
    BaseConnector,
    ConfigFieldDef,
    Document,
    FetchResult,
    SchemaField,
    SourceSchema,
    TestResult,
    registry,
)

logger = logging.getLogger(__name__)

# 支持的文件扩展名
SUPPORTED_EXTENSIONS = {
    ".txt", ".md", ".pdf", ".docx", ".doc",
    ".csv", ".json", ".yaml", ".yml",
    ".html", ".htm", ".xml",
    ".rst", ".log",
}


class FolderConnector(BaseConnector):
    """本地文件夹连接器。"""

    connector_type = "folder"
    display_name = "本地文件夹"
    icon = "📁"
    description = "扫描本地文件夹中的文档，支持 PDF/Word/Markdown/TXT 等格式，可定时自动同步"

    @classmethod
    def get_config_fields(cls) -> list[ConfigFieldDef]:
        return [
            ConfigFieldDef(
                key="path",
                field_type="path",
                title="文件夹路径",
                placeholder="C:\\企业文档\\知识库",
                required=True,
                group="基本设置",
                help_text="选择要同步的本地文件夹路径",
            ),
            ConfigFieldDef(
                key="recursive",
                field_type="boolean",
                title="包含子文件夹",
                default=True,
                group="基本设置",
                help_text="是否递归扫描子文件夹中的文件",
            ),
            ConfigFieldDef(
                key="file_patterns",
                field_type="array",
                title="文件过滤模式",
                default=["*.pdf", "*.docx", "*.md", "*.txt"],
                group="过滤规则",
                help_text="使用 glob 模式匹配文件，如 *.pdf, *.docx",
            ),
            ConfigFieldDef(
                key="exclude_patterns",
                field_type="array",
                title="排除模式",
                default=[".*", "__*", "node_modules", ".git"],
                group="过滤规则",
                help_text="排除匹配的文件夹或文件",
            ),
            ConfigFieldDef(
                key="max_file_size_mb",
                field_type="number",
                title="最大文件大小(MB)",
                default=50,
                group="高级设置",
                help_text="超过此大小的文件将被跳过",
            ),
        ]

    async def test_connection(self, config: dict) -> TestResult:
        """验证文件夹路径是否可访问。"""
        folder_path = config.get("path", "")
        if not folder_path:
            return TestResult(success=False, message="未提供文件夹路径")

        path = Path(folder_path)
        if not path.exists():
            return TestResult(success=False, message=f"路径不存在: {folder_path}")
        if not path.is_dir():
            return TestResult(success=False, message=f"不是文件夹: {folder_path}")

        # 统计文件信息
        try:
            stats = await asyncio.to_thread(self._scan_stats, path, config)
            return TestResult(
                success=True,
                message=f"连接成功: {stats['file_count']} 个文件, {stats['total_size_mb']:.1f} MB",
                details=stats,
            )
        except PermissionError:
            return TestResult(success=False, message=f"无访问权限: {folder_path}")
        except Exception as e:
            return TestResult(success=False, message=f"扫描出错: {e}")

    async def fetch_schema(self, config: dict) -> SourceSchema:
        """获取文件夹结构信息。"""
        folder_path = config.get("path", "")
        path = Path(folder_path)
        if not path.exists():
            return SourceSchema()

        schema = await asyncio.to_thread(self._build_schema, path, config)
        return schema

    async def fetch_data(
        self,
        config: dict,
        field_mapping: dict,
        last_cursor: str = "",
    ) -> FetchResult:
        """
        扫描文件夹并返回文档列表。

        增量策略：基于文件 mtime，只返回上次同步后修改的文件。
        cursor 格式：{"last_mtime": "2024-01-01T00:00:00", "known_files": {"path": "hash"}}
        """
        folder_path = config.get("path", "")
        path = Path(folder_path)
        if not path.exists():
            return FetchResult(errors=[f"路径不存在: {folder_path}"])

        # 解析上次同步游标
        cursor_data = {}
        if last_cursor:
            try:
                cursor_data = json.loads(last_cursor)
            except json.JSONDecodeError:
                pass

        last_mtime = cursor_data.get("last_mtime", "")
        known_files: dict[str, str] = cursor_data.get("known_files", {})

        result = await asyncio.to_thread(
            self._scan_and_extract,
            path, config, field_mapping, last_mtime, known_files,
        )
        return result

    # ── 内部方法 ──────────────────────────────────

    def _scan_stats(self, path: Path, config: dict) -> dict:
        """扫描文件夹统计信息。"""
        recursive = config.get("recursive", True)
        patterns = config.get("file_patterns", ["*.pdf", "*.docx", "*.md", "*.txt"])
        excludes = set(config.get("exclude_patterns", []))

        file_count = 0
        total_size = 0
        type_counts: dict[str, int] = {}

        files = self._list_files(path, recursive, patterns, excludes)
        for fp in files:
            file_count += 1
            size = fp.stat().st_size
            total_size += size
            ext = fp.suffix.lower()
            type_counts[ext] = type_counts.get(ext, 0) + 1

        return {
            "file_count": file_count,
            "total_size_mb": total_size / (1024 * 1024),
            "type_counts": type_counts,
            "path": str(path),
        }

    def _build_schema(self, path: Path, config: dict) -> SourceSchema:
        """构建文件夹结构 Schema。"""
        recursive = config.get("recursive", True)
        patterns = config.get("file_patterns", ["*.pdf", "*.docx", "*.md", "*.txt"])
        excludes = set(config.get("exclude_patterns", []))

        # 统计子文件夹
        folders = []
        if recursive:
            for item in sorted(path.iterdir()):
                if item.is_dir() and item.name not in excludes:
                    sub_files = list(self._list_files(item, True, patterns, excludes))
                    if sub_files:
                        type_set = set(f.suffix.lower() for f in sub_files)
                        folders.append({
                            "path": str(item.relative_to(path)),
                            "file_count": len(sub_files),
                            "file_types": sorted(type_set),
                        })

        # 统计根目录文件
        root_files = [f for f in path.iterdir() if f.is_file() and self._match_patterns(f, patterns)]
        if root_files:
            type_set = set(f.suffix.lower() for f in root_files)
            folders.insert(0, {
                "path": ".",
                "file_count": len(root_files),
                "file_types": sorted(type_set),
            })

        return SourceSchema(folders=folders)

    def _scan_and_extract(
        self,
        path: Path,
        config: dict,
        field_mapping: dict,
        last_mtime: str,
        known_files: dict[str, str],
    ) -> FetchResult:
        """扫描文件并提取文本内容。"""
        recursive = config.get("recursive", True)
        patterns = config.get("file_patterns", ["*.pdf", "*.docx", "*.md", "*.txt"])
        excludes = set(config.get("exclude_patterns", []))
        max_size = config.get("max_file_size_mb", 50) * 1024 * 1024

        documents: list[Document] = []
        errors: list[str] = []
        new_known: dict[str, str] = {}
        deleted_ids: list[str] = []
        max_mtime_seen = last_mtime

        all_files = list(self._list_files(path, recursive, patterns, excludes))

        # 当前文件路径集合（用于检测删除）
        current_paths = set()

        for fp in all_files:
            rel_path = str(fp.relative_to(path))
            current_paths.add(rel_path)

            try:
                stat = fp.stat()

                # 文件大小检查
                if stat.st_size > max_size:
                    logger.debug("跳过大文件: %s (%.1f MB)", rel_path, stat.st_size / 1024 / 1024)
                    continue

                mtime_str = datetime.fromtimestamp(stat.st_mtime).isoformat()
                file_hash = self._file_hash(fp)
                new_known[rel_path] = file_hash

                # 增量检测：文件未变更则跳过
                if known_files.get(rel_path) == file_hash:
                    continue

                # 更新最大 mtime
                if mtime_str > max_mtime_seen:
                    max_mtime_seen = mtime_str

                # 提取文本内容
                content = self._extract_text(fp)
                if not content or not content.strip():
                    continue

                documents.append(Document(
                    source_id=rel_path,
                    title=fp.stem,
                    content=content,
                    source_type="file",
                    metadata={
                        "file_path": str(fp),
                        "file_type": fp.suffix.lower(),
                        "file_size": stat.st_size,
                        "relative_path": rel_path,
                    },
                    updated_at=mtime_str,
                ))

            except Exception as e:
                errors.append(f"{rel_path}: {e}")
                logger.warning("文件处理失败: %s — %s", rel_path, e)

        # 检测已删除的文件
        for old_path in known_files:
            if old_path not in current_paths:
                deleted_ids.append(old_path)

        # 构建新游标
        new_cursor = json.dumps({
            "last_mtime": max_mtime_seen,
            "known_files": new_known,
        }, ensure_ascii=False)

        return FetchResult(
            documents=documents,
            deleted_ids=deleted_ids,
            new_cursor=new_cursor,
            has_more=False,
            errors=errors,
        )

    def _list_files(
        self,
        path: Path,
        recursive: bool,
        patterns: list[str],
        excludes: set[str],
    ) -> list[Path]:
        """列出匹配的文件。"""
        results = []
        try:
            items = sorted(path.iterdir())
        except PermissionError:
            return results

        for item in items:
            # 排除匹配
            if item.name in excludes:
                continue
            if any(item.name.startswith(ex.rstrip("*")) for ex in excludes if ex.endswith("*")):
                continue

            if item.is_file() and self._match_patterns(item, patterns):
                if item.suffix.lower() in SUPPORTED_EXTENSIONS:
                    results.append(item)

            elif item.is_dir() and recursive:
                results.extend(self._list_files(item, True, patterns, excludes))

        return results

    @staticmethod
    def _match_patterns(fp: Path, patterns: list[str]) -> bool:
        """检查文件是否匹配任一 glob 模式。"""
        if not patterns:
            return True
        for pat in patterns:
            if fp.match(pat):
                return True
        return False

    @staticmethod
    def _file_hash(fp: Path) -> str:
        """计算文件内容的 MD5（前 64KB，用于变更检测，非安全用途）。"""
        h = hashlib.md5()
        try:
            with open(fp, "rb") as f:
                chunk = f.read(65536)
                h.update(chunk)
                # 补充文件大小，避免仅前 64KB 相同的误判
                h.update(str(fp.stat().st_size).encode())
        except Exception:
            return ""
        return h.hexdigest()[:16]

    @staticmethod
    def _extract_text(fp: Path) -> str:
        """提取文件文本内容。"""
        ext = fp.suffix.lower()

        try:
            # 纯文本类
            if ext in (".txt", ".md", ".csv", ".log", ".rst", ".yaml", ".yml",
                        ".json", ".xml", ".html", ".htm"):
                return fp.read_text(encoding="utf-8", errors="replace")

            # PDF
            if ext == ".pdf":
                return _extract_pdf(fp)

            # Word
            if ext in (".docx", ".doc"):
                return _extract_docx(fp)

        except Exception as e:
            logger.warning("文本提取失败 %s: %s", fp.name, e)

        return ""


# ── 文件格式提取器（独立函数，方便扩展）─────────────

def _extract_pdf(fp: Path) -> str:
    """提取 PDF 文本。"""
    try:
        import pdfplumber
        texts = []
        with pdfplumber.open(fp) as pdf:
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    texts.append(text)
        return "\n\n".join(texts)
    except ImportError:
        pass

    try:
        from PyPDF2 import PdfReader
        reader = PdfReader(str(fp))
        texts = []
        for page in reader.pages:
            text = page.extract_text()
            if text:
                texts.append(text)
        return "\n\n".join(texts)
    except ImportError:
        logger.warning("PDF 支持需要安装 pdfplumber 或 PyPDF2")
        return ""


def _extract_docx(fp: Path) -> str:
    """提取 Word 文档文本。"""
    try:
        from docx import Document as DocxDocument
        doc = DocxDocument(str(fp))
        return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
    except ImportError:
        logger.warning("DOCX 支持需要安装 python-docx")
        return ""


# ── 自动注册 ──

registry.register(FolderConnector())
