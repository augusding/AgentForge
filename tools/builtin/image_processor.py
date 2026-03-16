"""内置工具: 图片处理"""

import json
import os
from pathlib import Path

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="image_processor",
    description="图片处理。支持 resize/crop/convert/watermark/info 操作。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["resize", "crop", "convert", "watermark", "info"],
                "description": "操作类型",
            },
            "path": {"type": "string", "description": "图片路径"},
            "output_path": {"type": "string", "description": "输出路径"},
            "width": {"type": "integer", "description": "宽度(resize时)"},
            "height": {"type": "integer", "description": "高度(resize时)"},
            "format": {"type": "string", "description": "格式如 PNG/JPEG(convert时)"},
            "text": {"type": "string", "description": "水印文字(watermark时)"},
            "box": {"type": "string", "description": "裁剪区域JSON [left,top,right,bottom]"},
        },
        "required": ["action", "path"],
    },
    level="builtin",
    risk_level="medium",
    category="image",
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
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return "错误: 需要安装 Pillow 库 (pip install Pillow)"

    action = params.get("action", "")
    raw_path = params.get("path", "")
    if not raw_path:
        return "错误: 缺少 path 参数"

    try:
        path = _safe_path(raw_path)
    except PermissionError as e:
        return str(e)

    try:
        if action == "info":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            img = Image.open(str(path))
            info = {
                "size": list(img.size),
                "mode": img.mode,
                "format": img.format,
                "size_kb": round(path.stat().st_size / 1024, 1),
            }
            img.close()
            return json.dumps(info, ensure_ascii=False, indent=2)

        # All other actions need output
        out_raw = params.get("output_path", raw_path)
        out_path = _safe_path(out_raw)

        if not path.is_file():
            return f"文件不存在: {raw_path}"
        img = Image.open(str(path))

        if action == "resize":
            w = int(params.get("width", 0)) or img.width
            h = int(params.get("height", 0)) or img.height
            img = img.resize((w, h), Image.LANCZOS)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(out_path))
            img.close()
            return f"已缩放到 {w}x{h}: {out_raw}"

        elif action == "crop":
            box_str = params.get("box", "")
            if not box_str:
                return "错误: crop 操作需要 box 参数 [left,top,right,bottom]"
            box = tuple(json.loads(box_str))
            img = img.crop(box)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(out_path))
            img.close()
            return f"已裁剪图片: {out_raw}"

        elif action == "convert":
            fmt = params.get("format", "PNG").upper()
            if img.mode == "RGBA" and fmt == "JPEG":
                img = img.convert("RGB")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(out_path), format=fmt)
            img.close()
            return f"已转换为 {fmt}: {out_raw}"

        elif action == "watermark":
            text = params.get("text", "")
            if not text:
                return "错误: watermark 操作需要 text 参数"
            draw = ImageDraw.Draw(img)
            try:
                font = ImageFont.truetype("arial.ttf", size=max(20, img.height // 20))
            except OSError:
                font = ImageFont.load_default()
            x = img.width // 2
            y = img.height - max(40, img.height // 10)
            draw.text((x, y), text, fill=(255, 255, 255, 128), font=font, anchor="mm")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(out_path))
            img.close()
            return f"已添加水印 '{text}': {out_raw}"

        else:
            img.close()
            return f"未知操作: {action}"

    except PermissionError as e:
        return str(e)
    except Exception as e:
        return f"图片操作失败: {e}"
