"""内置工具: 音频处理"""

import json
import os
from pathlib import Path

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="audio_processor",
    description="音频处理。支持 convert/trim/merge/info 操作(需要 pydub 和 ffmpeg)。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["convert", "trim", "merge", "info"],
                "description": "操作类型",
            },
            "path": {"type": "string", "description": "音频文件路径"},
            "output_path": {"type": "string", "description": "输出路径"},
            "paths": {"type": "string", "description": "JSON数组, 多个音频路径(merge时)"},
            "start": {"type": "number", "description": "开始时间/秒(trim时)"},
            "end": {"type": "number", "description": "结束时间/秒(trim时)"},
            "format": {"type": "string", "description": "输出格式如 mp3/wav/ogg"},
        },
        "required": ["action"],
    },
    level="builtin",
    risk_level="medium",
    category="audio",
    allowed_agents=None,
)

_ALLOWED_ROOT = Path(os.environ.get("AGENTFORGE_ROOT", ".")).resolve()


def _safe_path(raw: str) -> Path:
    p = (_ALLOWED_ROOT / raw).resolve()
    if not str(p).startswith(str(_ALLOWED_ROOT)):
        raise PermissionError(f"路径越界: {raw}")
    return p


def _load_audio(path: Path):
    from pydub import AudioSegment
    suffix = path.suffix.lower().lstrip(".")
    fmt_map = {"mp3": "mp3", "wav": "wav", "ogg": "ogg", "flac": "flac", "m4a": "m4a"}
    fmt = fmt_map.get(suffix, suffix)
    return AudioSegment.from_file(str(path), format=fmt)


async def handler(params: dict) -> str:
    try:
        from pydub import AudioSegment
    except ImportError:
        return "错误: 需要安装 pydub 库 (pip install pydub), 同时需要 ffmpeg 可执行文件"

    action = params.get("action", "")

    try:
        if action == "info":
            raw_path = params.get("path", "")
            if not raw_path:
                return "错误: 缺少 path 参数"
            path = _safe_path(raw_path)
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            audio = _load_audio(path)
            info = {
                "duration_seconds": round(len(audio) / 1000.0, 2),
                "channels": audio.channels,
                "sample_width": audio.sample_width,
                "frame_rate": audio.frame_rate,
                "size_kb": round(path.stat().st_size / 1024, 1),
            }
            return json.dumps(info, ensure_ascii=False, indent=2)

        elif action == "convert":
            raw_path = params.get("path", "")
            out_raw = params.get("output_path", "")
            fmt = params.get("format", "mp3")
            if not raw_path or not out_raw:
                return "错误: convert 需要 path 和 output_path 参数"
            path = _safe_path(raw_path)
            out_path = _safe_path(out_raw)
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            audio = _load_audio(path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            audio.export(str(out_path), format=fmt)
            return f"已转换为 {fmt}: {out_raw}"

        elif action == "trim":
            raw_path = params.get("path", "")
            out_raw = params.get("output_path", "")
            if not raw_path or not out_raw:
                return "错误: trim 需要 path 和 output_path 参数"
            start_s = float(params.get("start", 0))
            end_s = float(params.get("end", 0))
            path = _safe_path(raw_path)
            out_path = _safe_path(out_raw)
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            audio = _load_audio(path)
            start_ms = int(start_s * 1000)
            end_ms = int(end_s * 1000) if end_s > 0 else len(audio)
            trimmed = audio[start_ms:end_ms]
            fmt = out_path.suffix.lower().lstrip(".") or "mp3"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            trimmed.export(str(out_path), format=fmt)
            duration = round(len(trimmed) / 1000.0, 2)
            return f"已裁剪音频 ({start_s}s-{end_s}s), 时长 {duration}s: {out_raw}"

        elif action == "merge":
            paths_str = params.get("paths", "")
            out_raw = params.get("output_path", "")
            if not paths_str or not out_raw:
                return "错误: merge 需要 paths 和 output_path 参数"
            file_list = json.loads(paths_str)
            out_path = _safe_path(out_raw)
            combined = AudioSegment.empty()
            for fp in file_list:
                p = _safe_path(fp)
                if not p.is_file():
                    return f"文件不存在: {fp}"
                combined += _load_audio(p)
            fmt = out_path.suffix.lower().lstrip(".") or "mp3"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            combined.export(str(out_path), format=fmt)
            duration = round(len(combined) / 1000.0, 2)
            return f"已合并 {len(file_list)} 个音频, 总时长 {duration}s: {out_raw}"

        else:
            return f"未知操作: {action}"

    except PermissionError as e:
        return str(e)
    except Exception as e:
        err = str(e)
        if "ffmpeg" in err.lower() or "ffprobe" in err.lower():
            return f"音频操作失败: {err}\n提示: 请确保 ffmpeg 已安装并在 PATH 中"
        return f"音频操作失败: {err}"
