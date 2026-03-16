"""内置工具: PDF 处理"""

import json
import os
import time
from pathlib import Path

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="pdf_processor",
    description="PDF 文件处理。支持 read/info/merge/split/to_excel 操作。to_excel 可将 PDF 中的表格数据转为 Excel 文件。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["read", "info", "merge", "split", "to_excel"],
                "description": "操作类型。to_excel: 提取PDF中的表格并转为Excel",
            },
            "path": {"type": "string", "description": "PDF 文件路径"},
            "paths": {"type": "string", "description": "JSON数组, 多个PDF路径(merge时)"},
            "pages": {"type": "string", "description": "页码范围如 '1-5'(split/to_excel时)"},
            "output_path": {"type": "string", "description": "输出路径(merge/split/to_excel时, 不指定则自动生成)"},
        },
        "required": ["action"],
    },
    level="builtin",
    risk_level="medium",
    category="document",
    allowed_agents=None,
)

_ALLOWED_ROOT = Path(os.environ.get("AGENTFORGE_ROOT", ".")).resolve()


def _safe_path(raw: str) -> Path:
    p = (_ALLOWED_ROOT / raw).resolve()
    if not str(p).startswith(str(_ALLOWED_ROOT)):
        raise PermissionError(f"路径越界: {raw}")
    return p


async def handler(params: dict) -> str:
    action = params.get("action", "")

    try:
        if action == "read":
            raw_path = params.get("path", "")
            if not raw_path:
                return "错误: 缺少 path 参数"
            path = _safe_path(raw_path)
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            try:
                import pdfplumber
                texts = []
                with pdfplumber.open(str(path)) as pdf:
                    for i, page in enumerate(pdf.pages[:50], 1):
                        t = page.extract_text() or ""
                        if t.strip():
                            texts.append(f"[Page {i}]\n{t}")
                result = "\n\n".join(texts)
            except ImportError:
                try:
                    from PyPDF2 import PdfReader
                    reader = PdfReader(str(path))
                    texts = []
                    for i, page in enumerate(reader.pages[:50], 1):
                        t = page.extract_text() or ""
                        if t.strip():
                            texts.append(f"[Page {i}]\n{t}")
                    result = "\n\n".join(texts)
                except ImportError:
                    return "错误: 需要安装 pdfplumber 或 PyPDF2 (pip install pdfplumber PyPDF2)"
            if len(result) > 5000:
                result = result[:5000] + "\n... (截断)"
            return result or "(PDF 无可提取文本)"

        elif action == "info":
            raw_path = params.get("path", "")
            if not raw_path:
                return "错误: 缺少 path 参数"
            path = _safe_path(raw_path)
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            try:
                from PyPDF2 import PdfReader
            except ImportError:
                return "错误: 需要安装 PyPDF2 (pip install PyPDF2)"
            reader = PdfReader(str(path))
            meta = reader.metadata
            info = {
                "pages": len(reader.pages),
                "title": str(meta.title) if meta and meta.title else "",
                "author": str(meta.author) if meta and meta.author else "",
                "size_kb": round(path.stat().st_size / 1024, 1),
            }
            return json.dumps(info, ensure_ascii=False, indent=2)

        elif action == "merge":
            paths_str = params.get("paths", "")
            output_raw = params.get("output_path", "")
            if not paths_str or not output_raw:
                return "错误: merge 需要 paths 和 output_path 参数"
            try:
                from PyPDF2 import PdfMerger
            except ImportError:
                return "错误: 需要安装 PyPDF2 (pip install PyPDF2)"
            file_list = json.loads(paths_str)
            output_path = _safe_path(output_raw)
            merger = PdfMerger()
            for fp in file_list:
                p = _safe_path(fp)
                if not p.is_file():
                    return f"文件不存在: {fp}"
                merger.append(str(p))
            output_path.parent.mkdir(parents=True, exist_ok=True)
            merger.write(str(output_path))
            merger.close()
            return f"已合并 {len(file_list)} 个PDF到 {output_raw}"

        elif action == "split":
            raw_path = params.get("path", "")
            pages_str = params.get("pages", "")
            output_raw = params.get("output_path", "")
            if not raw_path or not pages_str or not output_raw:
                return "错误: split 需要 path, pages, output_path 参数"
            try:
                from PyPDF2 import PdfReader, PdfWriter
            except ImportError:
                return "错误: 需要安装 PyPDF2 (pip install PyPDF2)"
            path = _safe_path(raw_path)
            output_path = _safe_path(output_raw)
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            parts = pages_str.split("-")
            start = int(parts[0]) - 1
            end = int(parts[1]) if len(parts) > 1 else start + 1
            reader = PdfReader(str(path))
            writer = PdfWriter()
            for i in range(start, min(end, len(reader.pages))):
                writer.add_page(reader.pages[i])
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with open(str(output_path), "wb") as f:
                writer.write(f)
            return f"已提取第 {pages_str} 页到 {output_raw}"

        elif action == "to_excel":
            raw_path = params.get("path", "")
            if not raw_path:
                return "错误: 缺少 path 参数"
            path = _safe_path(raw_path)
            if not path.is_file():
                return f"文件不存在: {raw_path}"

            try:
                import pdfplumber
            except ImportError:
                return "错误: 需要安装 pdfplumber (pip install pdfplumber)"
            try:
                import openpyxl
            except ImportError:
                return "错误: 需要安装 openpyxl (pip install openpyxl)"

            # 解析页码范围
            pages_str = params.get("pages", "")
            page_start, page_end = 0, None
            if pages_str:
                pp = pages_str.split("-")
                page_start = int(pp[0]) - 1
                page_end = int(pp[1]) if len(pp) > 1 else page_start + 1

            # 输出路径（默认写入 data/outputs/ 以触发 file_card）
            output_raw = params.get("output_path", "")
            if not output_raw:
                stem = path.stem
                ts = int(time.time())
                output_raw = f"data/outputs/{stem}-{ts}.xlsx"
            output_path = _safe_path(output_raw)
            output_path.parent.mkdir(parents=True, exist_ok=True)

            wb = openpyxl.Workbook()
            wb.remove(wb.active)  # 移除默认 sheet
            total_rows = 0

            with pdfplumber.open(str(path)) as pdf:
                pages = pdf.pages[page_start:page_end] if page_end else pdf.pages[page_start:]

                for i, page in enumerate(pages, page_start + 1):
                    tables = page.extract_tables()

                    if tables:
                        # 每页的表格写入单独或合并的 sheet
                        for t_idx, table in enumerate(tables):
                            sheet_name = f"Page{i}" if len(tables) == 1 else f"Page{i}_T{t_idx+1}"
                            sheet_name = sheet_name[:31]  # Excel sheet name limit
                            ws = wb.create_sheet(title=sheet_name)
                            for row in table:
                                ws.append([cell or "" for cell in row])
                                total_rows += 1
                    else:
                        # 该页无表格，提取文本按行写入
                        text = page.extract_text() or ""
                        if text.strip():
                            ws = wb.create_sheet(title=f"Page{i}_Text"[:31])
                            for line in text.strip().split("\n"):
                                ws.append([line.strip()])
                                total_rows += 1

            if len(wb.sheetnames) == 0:
                return "PDF 中未检测到可提取的表格或文本内容"

            wb.save(str(output_path))
            return (
                f"已将PDF转为Excel: {output_raw}\n"
                f"共 {len(wb.sheetnames)} 个工作表, {total_rows} 行数据"
            )

        else:
            return f"未知操作: {action}"

    except PermissionError as e:
        return str(e)
    except Exception as e:
        return f"PDF 操作失败: {e}"
