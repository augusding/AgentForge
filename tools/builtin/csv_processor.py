"""内置工具: CSV 数据处理"""

import csv
import io
import json
import os
import time
from pathlib import Path

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="csv_processor",
    description="CSV 数据处理。支持 read/write/stats/filter/to_excel 操作。to_excel 可将 CSV 转为 Excel。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["read", "write", "stats", "filter", "to_excel"],
                "description": "操作类型。to_excel: 将 CSV 导出为 Excel",
            },
            "path": {"type": "string", "description": "CSV 文件路径"},
            "data": {"type": "string", "description": "JSON数组(write时), 如 [{\"name\":\"A\"}]"},
            "column": {"type": "string", "description": "列名(filter时)"},
            "operator": {
                "type": "string",
                "enum": ["==", "!=", ">", "<", "contains"],
                "description": "比较运算符(filter时)",
            },
            "value": {"type": "string", "description": "比较值(filter时)"},
            "output_path": {"type": "string", "description": "输出路径(to_excel时, 不指定则自动生成)"},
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


def _read_csv(path: Path) -> list[dict]:
    with open(str(path), "r", encoding="utf-8-sig", errors="replace") as f:
        reader = csv.DictReader(f)
        return list(reader)


async def handler(params: dict) -> str:
    action = params.get("action", "")
    raw_path = params.get("path", "")
    if not raw_path:
        return "错误: 缺少 path 参数"

    try:
        path = _safe_path(raw_path)
    except PermissionError as e:
        return str(e)

    try:
        if action == "read":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            rows = _read_csv(path)
            output = json.dumps(rows[:200], ensure_ascii=False)
            if len(output) > 5000:
                output = output[:5000] + "... (截断)"
            return output

        elif action == "write":
            data_str = params.get("data", "")
            if not data_str:
                return "错误: write 操作需要 data 参数"
            rows = json.loads(data_str)
            if not isinstance(rows, list) or not rows:
                return "错误: data 必须是非空数组"
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(rows[0], dict):
                fieldnames = list(rows[0].keys())
                with open(str(path), "w", encoding="utf-8", newline="") as f:
                    writer = csv.DictWriter(f, fieldnames=fieldnames)
                    writer.writeheader()
                    writer.writerows(rows)
            else:
                with open(str(path), "w", encoding="utf-8", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerows(rows)
            return f"已写入 CSV: {raw_path} ({len(rows)} 行)"

        elif action == "stats":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            rows = _read_csv(path)
            columns = list(rows[0].keys()) if rows else []
            sample = rows[:3] if rows else []
            info = {
                "rows": len(rows),
                "columns": columns,
                "column_count": len(columns),
                "sample": sample,
            }
            return json.dumps(info, ensure_ascii=False, indent=2)

        elif action == "filter":
            column = params.get("column", "")
            operator = params.get("operator", "==")
            value = params.get("value", "")
            if not column:
                return "错误: filter 操作需要 column 参数"
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            rows = _read_csv(path)
            filtered = []
            for row in rows:
                cell = row.get(column, "")
                if _match(cell, operator, value):
                    filtered.append(row)
            output = json.dumps(filtered[:200], ensure_ascii=False)
            if len(output) > 5000:
                output = output[:5000] + "... (截断)"
            return f"过滤结果 ({len(filtered)} 行):\n{output}"

        elif action == "to_excel":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            try:
                import openpyxl
            except ImportError:
                return "错误: 需要安装 openpyxl (pip install openpyxl)"

            output_raw = params.get("output_path", "")
            if not output_raw:
                stem = path.stem
                ts = int(time.time())
                output_raw = f"data/outputs/{stem}-{ts}.xlsx"
            output_path = _safe_path(output_raw)
            output_path.parent.mkdir(parents=True, exist_ok=True)

            rows = _read_csv(path)
            if not rows:
                return "CSV 文件为空"

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Sheet1"
            # 写入表头
            headers = list(rows[0].keys())
            ws.append(headers)
            # 写入数据
            for row in rows:
                ws.append([row.get(h, "") for h in headers])
            wb.save(str(output_path))
            return f"已将CSV转为Excel: {output_raw} ({len(rows)} 行数据)"

        else:
            return f"未知操作: {action}"

    except Exception as e:
        return f"CSV 操作失败: {e}"


def _match(cell: str, operator: str, value: str) -> bool:
    if operator == "contains":
        return value in cell
    if operator == "==":
        return cell == value
    if operator == "!=":
        return cell != value
    try:
        cell_f, val_f = float(cell), float(value)
        if operator == ">":
            return cell_f > val_f
        if operator == "<":
            return cell_f < val_f
    except ValueError:
        pass
    return False
