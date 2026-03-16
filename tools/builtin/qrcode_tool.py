"""内置工具: 二维码生成"""

import os
from pathlib import Path

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="qrcode_tool",
    description="二维码生成工具。将文本或URL生成为二维码图片。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["generate"],
                "description": "操作类型",
            },
            "data": {"type": "string", "description": "要编码的文本或URL"},
            "output_path": {"type": "string", "description": "输出图片路径(.png)"},
            "size": {"type": "integer", "description": "二维码尺寸(1-40, 默认10)"},
        },
        "required": ["action", "data", "output_path"],
    },
    level="builtin",
    risk_level="low",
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
        import qrcode
    except ImportError:
        return "错误: 需要安装 qrcode 库 (pip install qrcode[pil])"

    action = params.get("action", "generate")
    data = params.get("data", "")
    out_raw = params.get("output_path", "")

    if not data:
        return "错误: 缺少 data 参数"
    if not out_raw:
        return "错误: 缺少 output_path 参数"

    try:
        out_path = _safe_path(out_raw)
    except PermissionError as e:
        return str(e)

    try:
        if action == "generate":
            size = int(params.get("size", 10))
            size = max(1, min(40, size))
            qr = qrcode.QRCode(
                version=size,
                error_correction=qrcode.constants.ERROR_CORRECT_M,
                box_size=10,
                border=4,
            )
            qr.add_data(data)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(out_path))
            return f"已生成二维码: {out_raw} (内容: {data[:50]}{'...' if len(data) > 50 else ''})"

        else:
            return f"未知操作: {action}"

    except Exception as e:
        return f"二维码生成失败: {e}"
