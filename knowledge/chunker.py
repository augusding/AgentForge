"""
AgentForge V7 — 结构感知文本分块器

借鉴 RAGFlow 的模板化分块设计思想：
- Markdown: 按标题层级切分，chunk 保留标题上下文前缀
- 表格: 每行转为 "字段: 值" 的自然语言描述
- 通用文本: 按段落 + 句子边界切分，带重叠

设计原则：
1. 保留文档结构信息（标题层级传递到每个 chunk）
2. 句子完整性优先（不在句子中间截断）
3. 适度重叠防止边界信息丢失
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class Chunk:
    """带元数据的文本块。"""
    text: str
    title_context: str = ""   # 所属标题链（如 "第三章 > 3.1 投放规范"）
    chunk_type: str = "text"  # text / table / heading / code
    source_section: str = ""  # 来源章节

    @property
    def enriched_text(self) -> str:
        """带标题上下文的完整文本（用于向量化）。"""
        if self.title_context:
            return f"[{self.title_context}]\n{self.text}"
        return self.text


class TextChunker:
    """
    结构感知文本分块器。

    用法:
        chunker = TextChunker(chunk_size=500, overlap=100)
        chunks = chunker.chunk(long_text)  # 返回 list[str]，向后兼容
        rich_chunks = chunker.chunk_rich(long_text)  # 返回 list[Chunk]，带元数据
    """

    def __init__(self, chunk_size: int = 500, overlap: int = 100):
        self.chunk_size = max(chunk_size, 50)
        self.overlap = min(overlap, chunk_size // 2)

    # ── 公开接口 ──────────────────────────────────────────

    def chunk(self, text: str) -> list[str]:
        """向后兼容接口：返回纯字符串列表。"""
        rich = self.chunk_rich(text)
        return [c.enriched_text for c in rich]

    def chunk_rich(self, text: str) -> list[Chunk]:
        """
        结构感知分块：返回带元数据的 Chunk 列表。

        自动检测文档类型：
        - Markdown（包含 # 标题） → 按标题层级切分
        - 含表格（| 分隔行）→ 表格单独处理
        - 通用文本 → 按段落 + 句子边界切分
        """
        if not text or not text.strip():
            return []

        text = text.strip()

        # 短文本无需分块
        if len(text) <= self.chunk_size:
            return [Chunk(text=text)]

        # 检测文档类型
        if self._is_markdown(text):
            return self._chunk_markdown(text)

        return self._chunk_plain(text)

    # ── Markdown 结构化分块 ───────────────────────────────

    _HEADING_RE = re.compile(r'^(#{1,6})\s+(.+)$', re.MULTILINE)

    def _is_markdown(self, text: str) -> bool:
        """检测是否为 Markdown 格式。"""
        headings = self._HEADING_RE.findall(text)
        return len(headings) >= 2

    def _chunk_markdown(self, text: str) -> list[Chunk]:
        """
        按 Markdown 标题层级切分。

        策略：
        1. 按标题分割为 sections
        2. 每个 section 保留完整的标题链上下文
        3. 超长 section 进一步按段落/句子切分
        4. 表格块单独提取
        """
        sections = self._split_by_headings(text)
        chunks: list[Chunk] = []

        for section in sections:
            title_ctx = section["title_chain"]
            body = section["body"].strip()
            if not body:
                continue

            # 检测并分离表格
            table_parts, text_parts = self._separate_tables(body)

            # 处理表格
            for table_text in table_parts:
                table_chunks = self._chunk_table(table_text, title_ctx)
                chunks.extend(table_chunks)

            # 处理文本部分
            combined_text = "\n".join(text_parts).strip()
            if combined_text:
                if len(combined_text) <= self.chunk_size:
                    chunks.append(Chunk(
                        text=combined_text,
                        title_context=title_ctx,
                        chunk_type="text",
                        source_section=section.get("heading", ""),
                    ))
                else:
                    sub_chunks = self._chunk_plain_text(combined_text)
                    for sc in sub_chunks:
                        chunks.append(Chunk(
                            text=sc,
                            title_context=title_ctx,
                            chunk_type="text",
                            source_section=section.get("heading", ""),
                        ))

        return chunks if chunks else [Chunk(text=text)]

    def _split_by_headings(self, text: str) -> list[dict]:
        """
        按标题分割 Markdown，维护标题层级链。

        返回: [{"heading": "...", "level": N, "title_chain": "A > B > C", "body": "..."}]
        """
        lines = text.split("\n")
        sections: list[dict] = []
        heading_stack: list[tuple[int, str]] = []  # [(level, title), ...]
        current_body: list[str] = []
        current_heading = ""
        current_level = 0

        def _flush():
            if current_body or current_heading:
                chain = " > ".join(t for _, t in heading_stack) if heading_stack else ""
                sections.append({
                    "heading": current_heading,
                    "level": current_level,
                    "title_chain": chain,
                    "body": "\n".join(current_body),
                })

        for line in lines:
            m = self._HEADING_RE.match(line)
            if m:
                _flush()
                level = len(m.group(1))
                title = m.group(2).strip()

                # 维护标题栈：弹出同级或更低级的标题
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, title))

                current_heading = title
                current_level = level
                current_body = []
            else:
                current_body.append(line)

        _flush()

        # 如果第一段没有标题（文档开头的内容）
        if sections and not sections[0]["heading"] and not sections[0]["body"].strip():
            sections.pop(0)

        return sections

    # ── 表格处理 ──────────────────────────────────────────

    _TABLE_LINE_RE = re.compile(r'^\|.+\|$')
    _TABLE_SEP_RE = re.compile(r'^\|[\s\-:]+\|$')

    def _separate_tables(self, text: str) -> tuple[list[str], list[str]]:
        """
        从文本中分离表格块和普通文本。

        Returns:
            (table_blocks, text_blocks)
        """
        lines = text.split("\n")
        tables: list[str] = []
        text_parts: list[str] = []
        current_table: list[str] = []
        current_text: list[str] = []

        for line in lines:
            if self._TABLE_LINE_RE.match(line.strip()):
                if current_text:
                    text_parts.append("\n".join(current_text))
                    current_text = []
                current_table.append(line)
            else:
                if current_table:
                    tables.append("\n".join(current_table))
                    current_table = []
                current_text.append(line)

        if current_table:
            tables.append("\n".join(current_table))
        if current_text:
            text_parts.append("\n".join(current_text))

        return tables, text_parts

    def _chunk_table(self, table_text: str, title_context: str = "") -> list[Chunk]:
        """
        将表格转为自然语言描述。

        借鉴 RAGFlow 的表格处理：每行转为 "字段: 值" 格式。
        """
        lines = [l.strip() for l in table_text.strip().split("\n") if l.strip()]
        if len(lines) < 2:
            return [Chunk(text=table_text, title_context=title_context, chunk_type="table")]

        # 解析表头
        header_line = lines[0]
        headers = [h.strip() for h in header_line.strip("|").split("|")]

        # 跳过分隔行
        data_start = 1
        if data_start < len(lines) and self._TABLE_SEP_RE.match(lines[data_start]):
            data_start = 2

        # 每行转自然语言
        row_descriptions: list[str] = []
        for line in lines[data_start:]:
            if not self._TABLE_LINE_RE.match(line):
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            parts = []
            for i, cell in enumerate(cells):
                if cell and i < len(headers):
                    parts.append(f"{headers[i]}: {cell}")
            if parts:
                row_descriptions.append("; ".join(parts))

        if not row_descriptions:
            return [Chunk(text=table_text, title_context=title_context, chunk_type="table")]

        # 按 chunk_size 分组行
        chunks: list[Chunk] = []
        current_rows: list[str] = []
        current_len = 0

        for row_desc in row_descriptions:
            if current_len + len(row_desc) + 1 > self.chunk_size and current_rows:
                chunks.append(Chunk(
                    text="\n".join(current_rows),
                    title_context=title_context,
                    chunk_type="table",
                ))
                current_rows = []
                current_len = 0
            current_rows.append(row_desc)
            current_len += len(row_desc) + 1

        if current_rows:
            chunks.append(Chunk(
                text="\n".join(current_rows),
                title_context=title_context,
                chunk_type="table",
            ))

        return chunks

    # ── 通用文本分块 ──────────────────────────────────────

    def _chunk_plain(self, text: str) -> list[Chunk]:
        """通用文本分块，返回 Chunk 列表。"""
        parts = self._chunk_plain_text(text)
        return [Chunk(text=p) for p in parts]

    def _chunk_plain_text(self, text: str) -> list[str]:
        """
        按段落 + 句子边界切分。

        策略:
        1. 先按双换行（段落）分割
        2. 段落内按句子边界累加
        3. 超长句子硬切
        """
        if len(text) <= self.chunk_size:
            return [text]

        # 按段落分割
        paragraphs = re.split(r'\n\s*\n', text)
        if len(paragraphs) <= 1:
            # 没有段落结构，按句子切分
            return self._chunk_by_sentences(text)

        chunks: list[str] = []
        current_parts: list[str] = []
        current_len = 0

        for para in paragraphs:
            para = para.strip()
            if not para:
                continue

            para_len = len(para)

            # 单段落超长，内部按句子切分
            if para_len > self.chunk_size:
                if current_parts:
                    chunks.append("\n\n".join(current_parts))
                    current_parts = []
                    current_len = 0
                sub_chunks = self._chunk_by_sentences(para)
                chunks.extend(sub_chunks)
                continue

            if current_len + para_len + 2 > self.chunk_size and current_parts:
                chunks.append("\n\n".join(current_parts))
                # 重叠：保留最后一段作为上下文
                overlap_text = current_parts[-1] if current_parts else ""
                current_parts = []
                current_len = 0
                if overlap_text and len(overlap_text) <= self.overlap:
                    current_parts.append(overlap_text)
                    current_len = len(overlap_text) + 2

            current_parts.append(para)
            current_len += para_len + 2

        if current_parts:
            chunks.append("\n\n".join(current_parts))

        return chunks if chunks else [text]

    def _chunk_by_sentences(self, text: str) -> list[str]:
        """按句子边界累加分块。"""
        sentences = self._split_sentences(text)
        if not sentences:
            return [text]

        chunks: list[str] = []
        current_parts: list[str] = []
        current_len = 0

        for sent in sentences:
            sent_len = len(sent)

            if sent_len > self.chunk_size and not current_parts:
                hard_chunks = self._hard_split(sent)
                chunks.extend(hard_chunks)
                continue

            if current_len + sent_len > self.chunk_size and current_parts:
                chunk_text = "".join(current_parts)
                chunks.append(chunk_text)

                overlap_text = self._get_overlap(current_parts)
                current_parts = []
                current_len = 0

                if overlap_text:
                    current_parts.append(overlap_text)
                    current_len = len(overlap_text)

            current_parts.append(sent)
            current_len += sent_len

        if current_parts:
            chunk_text = "".join(current_parts)
            if chunk_text.strip():
                chunks.append(chunk_text)

        return chunks if chunks else [text]

    def _split_sentences(self, text: str) -> list[str]:
        """按句子边界分割，保留分隔符。支持中英文标点和换行。"""
        parts = re.split(r'(?<=[。！？；\n.!?;])', text)
        return [p for p in parts if p]

    def _get_overlap(self, parts: list[str]) -> str:
        """从 parts 末尾取 overlap 字符。"""
        if not parts or self.overlap <= 0:
            return ""
        full = "".join(parts)
        if len(full) <= self.overlap:
            return full
        return full[-self.overlap:]

    def _hard_split(self, text: str) -> list[str]:
        """硬切超长文本。"""
        chunks = []
        step = self.chunk_size - self.overlap
        if step <= 0:
            step = self.chunk_size
        i = 0
        while i < len(text):
            end = min(i + self.chunk_size, len(text))
            chunks.append(text[i:end])
            i += step
        return chunks
