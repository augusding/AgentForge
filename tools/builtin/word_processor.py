"""内置工具: Word 文档处理"""

import json
import os
import time
from pathlib import Path

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="word_processor",
    description="Word 文档处理。支持 create/read/replace/add_table/to_pdf 操作。to_pdf 可将 Word 转为 PDF。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "read", "replace", "add_table", "to_pdf"],
                "description": "操作类型。to_pdf: 将 Word 文档导出为 PDF",
            },
            "path": {"type": "string", "description": "文档路径(.docx)"},
            "content": {"type": "string", "description": "文档内容(create时, 用\n分段, #开头为标题)"},
            "find": {"type": "string", "description": "查找文本(replace时)"},
            "replace_with": {"type": "string", "description": "替换文本(replace时)"},
            "table_data": {"type": "string", "description": "表格数据, JSON二维数组如 [[\"A\",\"B\"],[\"1\",\"2\"]]"},
            "output_path": {"type": "string", "description": "输出路径(to_pdf时, 不指定则自动生成)"},
        },
        "required": ["action", "path"],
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
    try:
        from docx import Document
    except ImportError:
        return "错误: 需要安装 python-docx 库 (pip install python-docx)"

    action = params.get("action", "")
    raw_path = params.get("path", "")
    if not raw_path:
        return "错误: 缺少 path 参数"

    try:
        path = _safe_path(raw_path)
    except PermissionError as e:
        return str(e)

    try:
        if action == "create":
            content = params.get("content", "")
            if not content:
                return "错误: create 操作需要 content 参数"
            doc = Document()
            for line in content.split("\n"):
                line = line.strip()
                if not line:
                    continue
                if line.startswith("## "):
                    doc.add_heading(line[3:], level=2)
                elif line.startswith("# "):
                    doc.add_heading(line[2:], level=1)
                else:
                    doc.add_paragraph(line)
            path.parent.mkdir(parents=True, exist_ok=True)
            doc.save(str(path))
            return f"已创建 Word 文档: {raw_path}"

        elif action == "read":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            doc = Document(str(path))
            texts = [p.text for p in doc.paragraphs if p.text.strip()]
            result = "\n".join(texts)
            if len(result) > 5000:
                result = result[:5000] + f"\n... (截断, 总长 {len(result)} 字符)"
            return result or "(文档为空)"

        elif action == "replace":
            find_text = params.get("find", "")
            replace_text = params.get("replace_with", "")
            if not find_text:
                return "错误: replace 操作需要 find 参数"
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            doc = Document(str(path))
            count = 0
            for p in doc.paragraphs:
                if find_text in p.text:
                    for run in p.runs:
                        if find_text in run.text:
                            run.text = run.text.replace(find_text, replace_text)
                            count += 1
            doc.save(str(path))
            return f"已替换 {count} 处: '{find_text}' -> '{replace_text}'"

        elif action == "add_table":
            table_str = params.get("table_data", "")
            if not table_str:
                return "错误: add_table 操作需要 table_data 参数"
            rows = json.loads(table_str)
            if not rows or not isinstance(rows, list):
                return "错误: table_data 必须是二维数组"
            if not path.is_file():
                doc = Document()
            else:
                doc = Document(str(path))
            cols = len(rows[0])
            table = doc.add_table(rows=len(rows), cols=cols)
            table.style = "Table Grid"
            for i, row in enumerate(rows):
                for j, cell_text in enumerate(row):
                    table.rows[i].cells[j].text = str(cell_text)
            path.parent.mkdir(parents=True, exist_ok=True)
            doc.save(str(path))
            return f"已添加 {len(rows)}x{cols} 表格到 {raw_path}"

        elif action == "to_pdf":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            output_raw = params.get("output_path", "")
            if not output_raw:
                stem = path.stem
                ts = int(time.time())
                output_raw = f"data/outputs/{stem}-{ts}.pdf"
            output_path = _safe_path(output_raw)
            output_path.parent.mkdir(parents=True, exist_ok=True)

            # 读取 Word 内容，转为 HTML，再用 weasyprint/xhtml2pdf 转 PDF
            doc = Document(str(path))
            html_parts = ['<html><head><meta charset="utf-8"><style>body{font-family:sans-serif;margin:40px;}h1{font-size:20px;}h2{font-size:16px;}table{border-collapse:collapse;width:100%;}td,th{border:1px solid #ccc;padding:6px;}</style></head><body>']
            for para in doc.paragraphs:
                text = para.text.strip()
                if not text:
                    continue
                style = para.style.name.lower() if para.style else ""
                if "heading 1" in style:
                    html_parts.append(f"<h1>{text}</h1>")
                elif "heading 2" in style:
                    html_parts.append(f"<h2>{text}</h2>")
                elif "heading" in style:
                    html_parts.append(f"<h3>{text}</h3>")
                else:
                    html_parts.append(f"<p>{text}</p>")
            for table in doc.tables:
                html_parts.append("<table>")
                for row in table.rows:
                    html_parts.append("<tr>")
                    for cell in row.cells:
                        html_parts.append(f"<td>{cell.text}</td>")
                    html_parts.append("</tr>")
                html_parts.append("</table>")
            html_parts.append("</body></html>")
            html_content = "\n".join(html_parts)

            # 尝试 weasyprint → xhtml2pdf 降级
            converted = False
            try:
                from weasyprint import HTML
                HTML(string=html_content).write_pdf(str(output_path))
                converted = True
            except ImportError:
                pass
            if not converted:
                try:
                    from xhtml2pdf import pisa
                    with open(str(output_path), "wb") as f:
                        result = pisa.CreatePDF(html_content, dest=f)
                        if result.err:
                            return f"PDF 生成失败: xhtml2pdf 报错"
                    converted = True
                except ImportError:
                    pass
            if not converted:
                return "错误: 需要安装 weasyprint 或 xhtml2pdf (pip install xhtml2pdf)"

            return f"已将Word转为PDF: {output_raw}"

        else:
            return f"未知操作: {action}"

    except Exception as e:
        return f"Word 操作失败: {e}"
