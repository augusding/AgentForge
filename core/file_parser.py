"""
AgentForge — 文件解析器注册中心

可扩展的注册制解析器，新增文件类型只需实现 BaseFileParser 并调用 registry.register()。

内置支持:
  图片  (.png, .jpg, .jpeg, .gif, .webp)  → base64 编码，送 Claude vision
  PDF   (.pdf)                              → pdfplumber / pypdf 文本提取
  Word  (.docx)                             → python-docx 段落提取
  Excel (.xlsx, .xls)                       → openpyxl 逐 sheet 转文本表格
  文本  (.md, .txt, .csv, .json, .yaml …)   → 直接读取
  音频  (.mp3, .wav, .m4a)                  → 占位（预留扩展）
"""

from __future__ import annotations

import asyncio
import base64
import logging
import mimetypes
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# ── 解析结果 ───────────────────────────────────────────────

@dataclass
class ParsedFile:
    """文件解析结果。"""
    file_id: str
    filename: str
    file_type: str        # "image" | "document" | "audio"
    mime_type: str
    size_bytes: int
    parsed_text: str = ""       # 文档提取的纯文本（图片为空）
    base64_data: str = ""       # 图片 base64 编码（文档为空）
    media_type: str = ""        # 图片 MIME，如 "image/png"


# ── 文本截断限制 ──────────────────────────────────────────

MAX_PARSED_TEXT_CHARS = 32_000


def _truncate(text: str, limit: int = MAX_PARSED_TEXT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n...[内容已截断，共 {len(text)} 字符，仅显示前 {limit} 字符]"


# ── 抽象基类 ──────────────────────────────────────────────

class BaseFileParser(ABC):
    """文件解析器基类。子类需实现 parse() 并声明 extensions 和 max_size。"""

    extensions: list[str] = []         # 支持的扩展名（含点号）如 [".pdf"]
    max_size: int = 50 * 1024 * 1024   # 默认 50MB
    file_type: str = "document"        # "image" | "document" | "audio"

    @abstractmethod
    async def parse(self, file_path: Path, filename: str) -> ParsedFile:
        """解析文件，返回 ParsedFile。"""
        ...

    def _make_file_id(self) -> str:
        return uuid.uuid4().hex[:12]

    def _detect_mime(self, filename: str) -> str:
        mime, _ = mimetypes.guess_type(filename)
        return mime or "application/octet-stream"


# ── 图片解析器 ────────────────────────────────────────────

class ImageParser(BaseFileParser):
    extensions = [".png", ".jpg", ".jpeg", ".gif", ".webp"]
    max_size = 20 * 1024 * 1024   # Claude vision 限制 20MB
    file_type = "image"

    async def parse(self, file_path: Path, filename: str) -> ParsedFile:
        data = await asyncio.to_thread(file_path.read_bytes)
        b64 = base64.standard_b64encode(data).decode("ascii")
        mime = self._detect_mime(filename)
        return ParsedFile(
            file_id=self._make_file_id(),
            filename=filename,
            file_type="image",
            mime_type=mime,
            size_bytes=len(data),
            base64_data=b64,
            media_type=mime,
        )


# ── PDF 解析器 ────────────────────────────────────────────

class PDFParser(BaseFileParser):
    extensions = [".pdf"]
    max_size = 50 * 1024 * 1024
    file_type = "document"

    async def parse(self, file_path: Path, filename: str) -> ParsedFile:
        text = await asyncio.to_thread(self._extract, file_path)
        size = file_path.stat().st_size
        return ParsedFile(
            file_id=self._make_file_id(),
            filename=filename,
            file_type="document",
            mime_type="application/pdf",
            size_bytes=size,
            parsed_text=_truncate(text),
        )

    @staticmethod
    def _extract(path: Path) -> str:
        pages: list[str] = []
        # 优先 pdfplumber（表格更好）
        try:
            import pdfplumber
            with pdfplumber.open(str(path)) as pdf:
                for page in pdf.pages:
                    t = page.extract_text() or ""
                    if t.strip():
                        pages.append(t)
            if pages:
                return "\n\n".join(pages)
        except Exception:
            pass
        # 回退 pypdf
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            for page in reader.pages:
                t = page.extract_text() or ""
                if t.strip():
                    pages.append(t)
        except Exception as e:
            logger.warning("PDF 解析失败: %s", e)
        return "\n\n".join(pages) if pages else "[PDF 文本提取失败]"


# ── Word 解析器 ───────────────────────────────────────────

class DocxParser(BaseFileParser):
    extensions = [".docx"]
    max_size = 50 * 1024 * 1024
    file_type = "document"

    async def parse(self, file_path: Path, filename: str) -> ParsedFile:
        text = await asyncio.to_thread(self._extract, file_path)
        size = file_path.stat().st_size
        return ParsedFile(
            file_id=self._make_file_id(),
            filename=filename,
            file_type="document",
            mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            size_bytes=size,
            parsed_text=_truncate(text),
        )

    @staticmethod
    def _extract(path: Path) -> str:
        try:
            from docx import Document
            doc = Document(str(path))
            paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
            return "\n\n".join(paragraphs)
        except Exception as e:
            logger.warning("DOCX 解析失败: %s", e)
            return "[Word 文档解析失败]"


# ── Excel 解析器 ──────────────────────────────────────────

class ExcelParser(BaseFileParser):
    extensions = [".xlsx", ".xls"]
    max_size = 50 * 1024 * 1024
    file_type = "document"

    async def parse(self, file_path: Path, filename: str) -> ParsedFile:
        text = await asyncio.to_thread(self._extract, file_path)
        size = file_path.stat().st_size
        return ParsedFile(
            file_id=self._make_file_id(),
            filename=filename,
            file_type="document",
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            size_bytes=size,
            parsed_text=_truncate(text),
        )

    @staticmethod
    def _extract(path: Path) -> str:
        try:
            from openpyxl import load_workbook
            wb = load_workbook(str(path), read_only=True, data_only=True)
            sheets_text: list[str] = []
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                rows: list[str] = []
                for row in ws.iter_rows(values_only=True):
                    cells = [str(c) if c is not None else "" for c in row]
                    if any(c.strip() for c in cells):
                        rows.append("\t".join(cells))
                if rows:
                    header = f"## Sheet: {sheet_name}\n"
                    # 截断单个 sheet 到 8000 字符
                    sheet_content = "\n".join(rows)
                    if len(sheet_content) > 8000:
                        sheet_content = sheet_content[:8000] + "\n...[sheet 内容截断]"
                    sheets_text.append(header + sheet_content)
            wb.close()
            return "\n\n".join(sheets_text) if sheets_text else "[Excel 无数据]"
        except Exception as e:
            logger.warning("Excel 解析失败: %s", e)
            return "[Excel 解析失败]"


# ── 文本文件解析器 ────────────────────────────────────────

class TextParser(BaseFileParser):
    extensions = [".md", ".txt", ".text", ".csv", ".json", ".yaml", ".yml"]
    max_size = 10 * 1024 * 1024   # 10MB
    file_type = "document"

    async def parse(self, file_path: Path, filename: str) -> ParsedFile:
        text = await asyncio.to_thread(self._read, file_path)
        size = file_path.stat().st_size
        mime = self._detect_mime(filename)
        return ParsedFile(
            file_id=self._make_file_id(),
            filename=filename,
            file_type="document",
            mime_type=mime,
            size_bytes=size,
            parsed_text=_truncate(text),
        )

    @staticmethod
    def _read(path: Path) -> str:
        for enc in ("utf-8", "gbk", "gb2312", "latin-1"):
            try:
                return path.read_text(encoding=enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return "[文件编码无法识别]"


# ── 音频解析器（占位） ───────────────────────────────────

class AudioParser(BaseFileParser):
    extensions = [".mp3", ".wav", ".m4a", ".ogg", ".webm"]
    max_size = 25 * 1024 * 1024
    file_type = "audio"

    async def parse(self, file_path: Path, filename: str) -> ParsedFile:
        size = file_path.stat().st_size
        mime = self._detect_mime(filename)
        return ParsedFile(
            file_id=self._make_file_id(),
            filename=filename,
            file_type="audio",
            mime_type=mime,
            size_bytes=size,
            parsed_text="[语音转写功能即将上线，当前版本暂不支持音频文件的自动转写。]",
        )


# ── 解析器注册中心 ────────────────────────────────────────

class FileParserRegistry:
    """
    文件解析器注册中心。

    用法:
        registry = create_default_registry()
        parser = registry.get_parser("report.pdf")
        if parser:
            result = await parser.parse(Path("report.pdf"), "report.pdf")
    """

    def __init__(self):
        self._parsers: dict[str, BaseFileParser] = {}

    def register(self, parser: BaseFileParser) -> None:
        """注册一个解析器（自动注册所有声明的扩展名）。"""
        for ext in parser.extensions:
            ext_lower = ext.lower()
            self._parsers[ext_lower] = parser
            logger.debug("FileParser 注册: %s → %s", ext_lower, parser.__class__.__name__)

    def get_parser(self, filename: str) -> BaseFileParser | None:
        """根据文件名获取对应解析器。"""
        suffix = Path(filename).suffix.lower()
        return self._parsers.get(suffix)

    def supported_extensions(self) -> list[str]:
        """返回所有支持的扩展名列表。"""
        return sorted(self._parsers.keys())

    def is_supported(self, filename: str) -> bool:
        """检查文件是否受支持。"""
        return self.get_parser(filename) is not None

    def max_size_for(self, filename: str) -> int:
        """获取文件的大小限制。"""
        parser = self.get_parser(filename)
        return parser.max_size if parser else 0


def create_default_registry() -> FileParserRegistry:
    """创建包含所有内置解析器的注册中心。"""
    registry = FileParserRegistry()
    registry.register(ImageParser())
    registry.register(PDFParser())
    registry.register(DocxParser())
    registry.register(ExcelParser())
    registry.register(TextParser())
    registry.register(AudioParser())
    return registry
