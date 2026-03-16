"""内置工具: 压缩解压"""

import json
import os
import tarfile
import zipfile
from pathlib import Path

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="archive_tool",
    description="文件压缩与解压。支持 compress/extract/list/info 操作(zip/tar.gz)。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["compress", "extract", "list", "info"],
                "description": "操作类型",
            },
            "path": {"type": "string", "description": "压缩包路径"},
            "output_path": {"type": "string", "description": "输出路径(extract时为目录, compress时为压缩包)"},
            "files": {"type": "string", "description": "JSON数组, 要压缩的文件路径列表"},
            "format": {
                "type": "string",
                "enum": ["zip", "tar.gz"],
                "description": "压缩格式(默认zip)",
            },
        },
        "required": ["action"],
    },
    level="builtin",
    risk_level="medium",
    category="system",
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
    fmt = params.get("format", "zip")

    try:
        if action == "compress":
            files_str = params.get("files", "")
            out_raw = params.get("output_path", "")
            if not files_str or not out_raw:
                return "错误: compress 需要 files 和 output_path 参数"
            file_list = json.loads(files_str)
            out_path = _safe_path(out_raw)
            out_path.parent.mkdir(parents=True, exist_ok=True)

            if fmt == "tar.gz":
                with tarfile.open(str(out_path), "w:gz") as tar:
                    for fp in file_list:
                        p = _safe_path(fp)
                        if not p.exists():
                            return f"文件不存在: {fp}"
                        tar.add(str(p), arcname=p.name)
            else:
                with zipfile.ZipFile(str(out_path), "w", zipfile.ZIP_DEFLATED) as zf:
                    for fp in file_list:
                        p = _safe_path(fp)
                        if not p.exists():
                            return f"文件不存在: {fp}"
                        if p.is_dir():
                            for child in p.rglob("*"):
                                if child.is_file():
                                    arcname = str(child.relative_to(p.parent))
                                    zf.write(str(child), arcname)
                        else:
                            zf.write(str(p), p.name)
            return f"已压缩 {len(file_list)} 个文件到 {out_raw} ({fmt})"

        elif action == "extract":
            raw_path = params.get("path", "")
            out_raw = params.get("output_path", "")
            if not raw_path or not out_raw:
                return "错误: extract 需要 path 和 output_path 参数"
            path = _safe_path(raw_path)
            out_path = _safe_path(out_raw)
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            out_path.mkdir(parents=True, exist_ok=True)

            if tarfile.is_tarfile(str(path)):
                with tarfile.open(str(path), "r:*") as tar:
                    # Security: prevent path traversal
                    for member in tar.getmembers():
                        member_path = (out_path / member.name).resolve()
                        if not str(member_path).startswith(str(out_path)):
                            return f"安全错误: 压缩包含路径越界条目 {member.name}"
                    tar.extractall(str(out_path))
                    count = len(tar.getmembers())
            elif zipfile.is_zipfile(str(path)):
                with zipfile.ZipFile(str(path), "r") as zf:
                    for info in zf.infolist():
                        member_path = (out_path / info.filename).resolve()
                        if not str(member_path).startswith(str(out_path)):
                            return f"安全错误: 压缩包含路径越界条目 {info.filename}"
                    zf.extractall(str(out_path))
                    count = len(zf.infolist())
            else:
                return "错误: 不支持的压缩格式(仅支持 zip/tar.gz)"
            return f"已解压 {count} 个条目到 {out_raw}"

        elif action == "list":
            raw_path = params.get("path", "")
            if not raw_path:
                return "错误: 缺少 path 参数"
            path = _safe_path(raw_path)
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            entries = []
            if zipfile.is_zipfile(str(path)):
                with zipfile.ZipFile(str(path), "r") as zf:
                    for info in zf.infolist()[:200]:
                        entries.append({
                            "name": info.filename,
                            "size": info.file_size,
                            "compressed": info.compress_size,
                        })
            elif tarfile.is_tarfile(str(path)):
                with tarfile.open(str(path), "r:*") as tar:
                    for member in tar.getmembers()[:200]:
                        entries.append({
                            "name": member.name,
                            "size": member.size,
                            "type": "dir" if member.isdir() else "file",
                        })
            else:
                return "错误: 不支持的压缩格式"
            return json.dumps(entries, ensure_ascii=False, indent=2)

        elif action == "info":
            raw_path = params.get("path", "")
            if not raw_path:
                return "错误: 缺少 path 参数"
            path = _safe_path(raw_path)
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            info = {"file": raw_path, "size_kb": round(path.stat().st_size / 1024, 1)}
            if zipfile.is_zipfile(str(path)):
                with zipfile.ZipFile(str(path), "r") as zf:
                    info["format"] = "zip"
                    info["entries"] = len(zf.infolist())
                    info["total_uncompressed"] = sum(i.file_size for i in zf.infolist())
            elif tarfile.is_tarfile(str(path)):
                with tarfile.open(str(path), "r:*") as tar:
                    info["format"] = "tar.gz"
                    info["entries"] = len(tar.getmembers())
                    info["total_uncompressed"] = sum(m.size for m in tar.getmembers())
            else:
                info["format"] = "unknown"
            return json.dumps(info, ensure_ascii=False, indent=2)

        else:
            return f"未知操作: {action}"

    except PermissionError as e:
        return str(e)
    except Exception as e:
        return f"压缩操作失败: {e}"
