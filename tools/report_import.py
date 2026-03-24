"""
汇报管理 — 历史汇报导入工具

用途:
  将历史汇报文档批量导入知识库，作为增量分析的对比基准。
  支持 .md, .docx, .pptx, .pdf, .txt 格式。

使用方式:
  python tools/report_import.py --dir ./reports --type okr --line 流量运营
  python tools/report_import.py --file report.docx --type annual --line 全部门 --period 2024
  python tools/report_import.py --list  # 查看已导入的汇报

依赖:
  - knowledge/ 模块（RAG 知识库）
  - aiosqlite
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

# 项目根目录
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

logger = logging.getLogger(__name__)


def _detect_period(filename: str) -> str:
    """从文件名中推断汇报周期。"""
    import re
    # 匹配 2024Q3, 2024-Q3, 2024年Q3
    m = re.search(r'(\d{4})\s*[-年]?\s*[Qq](\d)', filename)
    if m:
        return f"{m.group(1)}-Q{m.group(2)}"
    # 匹配 2024年度, 2024annual
    m = re.search(r'(\d{4})\s*[-年]?\s*(年度|annual)', filename, re.IGNORECASE)
    if m:
        return f"{m.group(1)}-Annual"
    # 匹配 2024-03, 2024年3月 (双月)
    m = re.search(r'(\d{4})\s*[-年]\s*(\d{1,2})', filename)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    return "unknown"


def _detect_type(filename: str, explicit_type: str) -> str:
    """检测汇报类型。"""
    if explicit_type:
        return explicit_type
    lower = filename.lower()
    if "年度" in lower or "annual" in lower:
        return "annual"
    return "okr"


async def import_single_file(
    filepath: Path,
    report_type: str,
    business_line: str,
    period: str = "",
) -> dict:
    """导入单个汇报文件到知识库。"""
    from knowledge.rag import KnowledgeBase

    if not filepath.exists():
        return {"error": f"文件不存在: {filepath}"}

    suffix = filepath.suffix.lower()
    supported = {".md", ".txt", ".docx", ".pptx", ".pdf"}
    if suffix not in supported:
        return {"error": f"不支持的文件格式: {suffix}, 支持: {supported}"}

    # 读取文件内容
    content = ""
    if suffix in (".md", ".txt"):
        content = filepath.read_text(encoding="utf-8")
    elif suffix == ".docx":
        try:
            from docx import Document
            doc = Document(str(filepath))
            content = "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
        except ImportError:
            return {"error": "需要安装 python-docx: pip install python-docx"}
    elif suffix == ".pptx":
        try:
            from pptx import Presentation
            prs = Presentation(str(filepath))
            slides_text = []
            for i, slide in enumerate(prs.slides, 1):
                texts = []
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        for para in shape.text_frame.paragraphs:
                            if para.text.strip():
                                texts.append(para.text.strip())
                if texts:
                    slides_text.append(f"## 第{i}页\n" + "\n".join(texts))
            content = "\n\n".join(slides_text)
        except ImportError:
            return {"error": "需要安装 python-pptx: pip install python-pptx"}
    elif suffix == ".pdf":
        try:
            import fitz  # PyMuPDF
            doc = fitz.open(str(filepath))
            pages = []
            for page in doc:
                pages.append(page.get_text())
            content = "\n\n".join(pages)
            doc.close()
        except ImportError:
            return {"error": "需要安装 PyMuPDF: pip install PyMuPDF"}

    if not content.strip():
        return {"error": f"文件内容为空: {filepath.name}"}

    # 自动检测周期
    if not period:
        period = _detect_period(filepath.name)

    # 构建元数据标签
    detected_type = _detect_type(filepath.name, report_type)
    tags = ["历史汇报", f"汇报类型:{detected_type}", f"业务线:{business_line}", f"周期:{period}"]

    # 构建文档标题
    doc_title = f"{detected_type.upper()}汇报 - {business_line} - {period}"

    # 在内容前添加元数据头
    enriched_content = (
        f"# {doc_title}\n\n"
        f"- 汇报类型: {detected_type}\n"
        f"- 业务线: {business_line}\n"
        f"- 汇报周期: {period}\n"
        f"- 原始文件: {filepath.name}\n"
        f"- 标签: {', '.join(tags)}\n\n"
        f"---\n\n"
        f"{content}"
    )

    # 写入本地知识库目录
    knowledge_dir = ROOT_DIR / "profiles" / "ad-monetization" / "knowledge" / "reports"
    knowledge_dir.mkdir(parents=True, exist_ok=True)

    safe_name = f"{detected_type}-{business_line}-{period}".replace("/", "-")
    output_path = knowledge_dir / f"{safe_name}.md"
    output_path.write_text(enriched_content, encoding="utf-8")

    # 尝试入库到 RAG（如果 ChromaDB 可用）
    rag_status = "skipped"
    try:
        kb = KnowledgeBase(
            profile_name="ad-monetization",
            chroma_path=str(ROOT_DIR / "data" / "chroma"),
        )
        result_rag = await kb.ingest_text(
            text=enriched_content,
            source=safe_name,
            metadata={
                "source": filepath.name,
                "type": detected_type,
                "business_line": business_line,
                "period": period,
            },
        )
        rag_status = result_rag.get("status", "unknown")
    except Exception as e:
        rag_status = f"failed: {e}"
        logger.warning("RAG 入库跳过: %s", e)

    return {
        "file": filepath.name,
        "title": doc_title,
        "type": detected_type,
        "business_line": business_line,
        "period": period,
        "content_length": len(content),
        "output_path": str(output_path),
        "rag_status": rag_status,
        "tags": tags,
    }


async def import_directory(
    dir_path: Path,
    report_type: str,
    business_line: str,
) -> list[dict]:
    """批量导入目录下所有汇报文件。"""
    supported = {".md", ".txt", ".docx", ".pptx", ".pdf"}
    files = [f for f in sorted(dir_path.iterdir()) if f.suffix.lower() in supported]

    if not files:
        print(f"目录中没有找到支持的文件: {dir_path}")
        return []

    print(f"找到 {len(files)} 个文件待导入:")
    for f in files:
        print(f"  - {f.name}")
    print()

    results = []
    for f in files:
        print(f"导入: {f.name} ...", end=" ")
        result = await import_single_file(f, report_type, business_line)
        if "error" in result:
            print(f"失败 - {result['error']}")
        else:
            print(f"成功 ({result['content_length']} 字, RAG: {result['rag_status']})")
        results.append(result)

    return results


async def list_imported() -> None:
    """列出已导入的历史汇报。"""
    knowledge_dir = ROOT_DIR / "profiles" / "ad-monetization" / "knowledge" / "reports"
    if not knowledge_dir.exists():
        print("暂无导入的历史汇报")
        return

    files = sorted(knowledge_dir.glob("*.md"))
    if not files:
        print("暂无导入的历史汇报")
        return

    print(f"已导入 {len(files)} 份历史汇报:\n")
    print(f"{'文件名':<50} {'大小':>10}")
    print("-" * 65)
    for f in files:
        size = f.stat().st_size
        size_str = f"{size / 1024:.1f} KB" if size > 1024 else f"{size} B"
        print(f"{f.stem:<50} {size_str:>10}")


def main():
    parser = argparse.ArgumentParser(
        description="汇报管理 - 历史汇报导入工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 导入单个文件
  python tools/report_import.py --file "2024Q3汇报.docx" --type okr --line 流量运营

  # 批量导入目录
  python tools/report_import.py --dir ./历史汇报/ --type okr --line 流量运营

  # 查看已导入
  python tools/report_import.py --list
        """,
    )
    parser.add_argument("--file", type=str, help="导入单个文件路径")
    parser.add_argument("--dir", type=str, help="批量导入目录路径")
    parser.add_argument("--type", type=str, choices=["okr", "annual"], default="okr",
                        help="汇报类型 (okr=OKR汇报, annual=年度汇报)")
    parser.add_argument("--line", type=str, default="",
                        help="业务线名称")
    parser.add_argument("--period", type=str, default="",
                        help="汇报周期 (如 2024-Q3, 自动检测)")
    parser.add_argument("--list", action="store_true", help="查看已导入的历史汇报")

    args = parser.parse_args()

    if args.list:
        asyncio.run(list_imported())
        return

    if not args.file and not args.dir:
        parser.print_help()
        return

    if not args.line:
        print("错误: --line 参数必填 (业务线名称)")
        sys.exit(1)

    if args.file:
        filepath = Path(args.file)
        result = asyncio.run(import_single_file(filepath, args.type, args.line, args.period))
        if "error" in result:
            print(f"导入失败: {result['error']}")
            sys.exit(1)
        else:
            print(f"导入成功:")
            print(f"  标题: {result['title']}")
            print(f"  类型: {result['type']}")
            print(f"  周期: {result['period']}")
            print(f"  内容: {result['content_length']} 字")
            print(f"  存储: {result['output_path']}")
            print(f"  RAG: {result['rag_status']}")

    elif args.dir:
        dir_path = Path(args.dir)
        if not dir_path.exists():
            print(f"目录不存在: {dir_path}")
            sys.exit(1)
        results = asyncio.run(import_directory(dir_path, args.type, args.line))
        success = sum(1 for r in results if "error" not in r)
        failed = sum(1 for r in results if "error" in r)
        print(f"\n导入完成: 成功 {success}, 失败 {failed}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    main()
