"""
AgentForge V3 — 文档导入器

支持多格式文档（TXT/MD/PDF/DOCX）的文本提取。
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# 支持的文件扩展名
SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf", ".docx"}


class DocumentIngester:
    """
    文档导入器。

    用法:
        ingester = DocumentIngester()
        texts = await ingester.ingest_file("doc.pdf")
        all_texts = await ingester.ingest_directory("knowledge/")
    """

    async def ingest_file(self, file_path: str) -> list[str]:
        """
        导入单个文件，返回提取的文本列表。

        Args:
            file_path: 文件路径

        Returns:
            文本内容列表（每个元素代表一个文档单元，如一个 PDF 页面）
        """
        path = Path(file_path)
        if not path.exists():
            logger.warning("文件不存在: %s", file_path)
            return []

        ext = path.suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            logger.warning("不支持的文件类型: %s", ext)
            return []

        try:
            if ext in (".txt", ".md"):
                return await self._extract_text_file(path)
            elif ext == ".pdf":
                return await self._extract_pdf(path)
            elif ext == ".docx":
                return await self._extract_docx(path)
        except Exception as e:
            logger.error("文件导入失败: %s — %s", file_path, e)
            return []

        return []

    async def ingest_directory(self, dir_path: str) -> list[str]:
        """
        递归导入目录中所有支持的文档。

        Args:
            dir_path: 目录路径

        Returns:
            所有文档的文本内容列表
        """
        path = Path(dir_path)
        if not path.exists() or not path.is_dir():
            logger.warning("目录不存在: %s", dir_path)
            return []

        all_texts: list[str] = []
        files = sorted(path.rglob("*"))

        for f in files:
            if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS:
                texts = await self.ingest_file(str(f))
                all_texts.extend(texts)
                logger.debug("导入文件: %s (%d段)", f.name, len(texts))

        logger.info("目录导入完成: %s → %d段文本", dir_path, len(all_texts))
        return all_texts

    # ── 提取方法 ────────────────────────────────────────────

    async def _extract_text_file(self, path: Path) -> list[str]:
        """提取 .txt / .md 文件。"""
        def _read():
            return path.read_text(encoding="utf-8", errors="replace")

        content = await asyncio.to_thread(_read)
        content = content.strip()
        return [content] if content else []

    async def _extract_pdf(self, path: Path) -> list[str]:
        """
        提取 PDF 文件。

        优先使用 pdfplumber，降级到 pypdf，再降级到 PyMuPDF。
        """
        # 1. pdfplumber
        try:
            import pdfplumber

            def _read_pdfplumber():
                pages = []
                with pdfplumber.open(str(path)) as pdf:
                    for page in pdf.pages:
                        text = page.extract_text()
                        if text and text.strip():
                            pages.append(text.strip())
                return pages

            result = await asyncio.to_thread(_read_pdfplumber)
            if result:
                logger.debug("PDF 提取(pdfplumber): %s → %d页", path.name, len(result))
                return result
        except ImportError:
            pass
        except Exception as e:
            logger.warning("pdfplumber 提取失败: %s — %s", path.name, e)

        # 2. pypdf
        try:
            from pypdf import PdfReader

            def _read_pypdf():
                pages = []
                reader = PdfReader(str(path))
                for page in reader.pages:
                    text = page.extract_text()
                    if text and text.strip():
                        pages.append(text.strip())
                return pages

            result = await asyncio.to_thread(_read_pypdf)
            if result:
                logger.debug("PDF 提取(pypdf): %s → %d页", path.name, len(result))
                return result
        except ImportError:
            pass
        except Exception as e:
            logger.warning("pypdf 提取失败: %s — %s", path.name, e)

        # 3. PyMuPDF (fitz) — 对中文合同、扫描件兼容性更好
        try:
            import fitz  # PyMuPDF

            def _read_pymupdf():
                pages = []
                doc = fitz.open(str(path))
                for page in doc:
                    text = page.get_text("text")
                    if text and text.strip():
                        pages.append(text.strip())
                doc.close()
                return pages

            result = await asyncio.to_thread(_read_pymupdf)
            if result:
                logger.debug("PDF 提取(PyMuPDF): %s → %d页", path.name, len(result))
                return result
        except ImportError:
            pass
        except Exception as e:
            logger.warning("PyMuPDF 提取失败: %s — %s", path.name, e)

        logger.warning("PDF 无法提取文本（可能是扫描图片 PDF）: %s", path.name)
        return []

    async def _extract_docx(self, path: Path) -> list[str]:
        """提取 .docx 文件。"""
        try:
            from docx import Document

            def _read_docx():
                doc = Document(str(path))
                paragraphs = []
                current: list[str] = []

                for para in doc.paragraphs:
                    text = para.text.strip()
                    if text:
                        current.append(text)
                    elif current:
                        # 空段落作为分隔
                        paragraphs.append("\n".join(current))
                        current = []

                if current:
                    paragraphs.append("\n".join(current))

                return paragraphs if paragraphs else []

            return await asyncio.to_thread(_read_docx)

        except ImportError:
            logger.warning("DOCX 提取需要 python-docx: %s", path.name)
            return []
