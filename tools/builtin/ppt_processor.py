"""内置工具: PPT 演示文稿处理"""

import json
import os
from pathlib import Path

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="ppt_processor",
    description="PPT 演示文稿处理。支持 create/read/add_slide 操作。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "read", "add_slide"],
                "description": "操作类型",
            },
            "path": {"type": "string", "description": "文件路径(.pptx)"},
            "slides": {
                "type": "string",
                "description": "幻灯片JSON数组, 如 [{\"title\":\"标题\",\"content\":\"内容\"}]",
            },
            "title": {"type": "string", "description": "幻灯片标题(add_slide时)"},
            "content": {"type": "string", "description": "幻灯片内容(add_slide时)"},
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


def _add_slide_to_prs(prs, title: str, content: str):
    """向演示文稿添加一张幻灯片。"""
    from pptx.util import Inches, Pt

    layout = prs.slide_layouts[1]  # Title and Content
    slide = prs.slides.add_slide(layout)
    if title:
        slide.shapes.title.text = title
    if content and len(slide.placeholders) > 1:
        slide.placeholders[1].text = content


async def handler(params: dict) -> str:
    try:
        from pptx import Presentation
    except ImportError:
        return "错误: 需要安装 python-pptx 库 (pip install python-pptx)"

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
            slides_str = params.get("slides", "")
            if not slides_str:
                return "错误: create 操作需要 slides 参数"
            slides_data = json.loads(slides_str)
            if not isinstance(slides_data, list):
                return "错误: slides 必须是数组"
            prs = Presentation()
            for s in slides_data:
                _add_slide_to_prs(prs, s.get("title", ""), s.get("content", ""))
            path.parent.mkdir(parents=True, exist_ok=True)
            prs.save(str(path))
            return f"已创建 PPT: {raw_path} ({len(slides_data)} 张幻灯片)"

        elif action == "read":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            prs = Presentation(str(path))
            texts = []
            for i, slide in enumerate(prs.slides, 1):
                slide_texts = []
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        slide_texts.append(shape.text_frame.text)
                texts.append(f"[Slide {i}] {' | '.join(slide_texts)}")
            result = "\n".join(texts)
            if len(result) > 5000:
                result = result[:5000] + "\n... (截断)"
            return result or "(PPT 为空)"

        elif action == "add_slide":
            title = params.get("title", "")
            content = params.get("content", "")
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            prs = Presentation(str(path))
            _add_slide_to_prs(prs, title, content)
            prs.save(str(path))
            count = len(prs.slides)
            return f"已添加幻灯片到 {raw_path} (共 {count} 张)"

        else:
            return f"未知操作: {action}"

    except Exception as e:
        return f"PPT 操作失败: {e}"
