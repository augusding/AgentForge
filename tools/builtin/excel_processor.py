"""内置工具: Excel 表格处理"""

import json
import os
import time
from pathlib import Path

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="excel_processor",
    description="Excel 表格处理。支持 create/read/add_sheet/stats/to_csv 操作。to_csv 可将 Excel 转为 CSV。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "read", "add_sheet", "stats", "to_csv"],
                "description": "操作类型。to_csv: 将 Excel 导出为 CSV",
            },
            "path": {"type": "string", "description": "文件路径(.xlsx)"},
            "data": {"type": "string", "description": "JSON数组, 如 [[\"A\",\"B\"],[1,2]]"},
            "sheet_name": {"type": "string", "description": "工作表名称"},
            "output_path": {"type": "string", "description": "输出路径(to_csv时, 不指定则自动生成)"},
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
        import openpyxl
    except ImportError:
        return "错误: 需要安装 openpyxl 库 (pip install openpyxl)"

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
            data_str = params.get("data", "")
            if not data_str:
                return "错误: create 操作需要 data 参数"
            rows = json.loads(data_str)
            if not isinstance(rows, list):
                return "错误: data 必须是二维数组"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = params.get("sheet_name", "Sheet1")
            for row in rows:
                ws.append(row if isinstance(row, list) else [row])
            path.parent.mkdir(parents=True, exist_ok=True)
            wb.save(str(path))
            return f"已创建 Excel: {raw_path} ({len(rows)} 行)"

        elif action == "read":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            wb = openpyxl.load_workbook(str(path), read_only=True)
            sheet_name = params.get("sheet_name", "")
            ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else wb.active
            result = []
            for row in ws.iter_rows(max_row=500, values_only=True):
                result.append([str(c) if c is not None else "" for c in row])
            wb.close()
            output = json.dumps(result, ensure_ascii=False)
            if len(output) > 5000:
                output = output[:5000] + "... (截断)"
            return output

        elif action == "add_sheet":
            data_str = params.get("data", "")
            sheet_name = params.get("sheet_name", "NewSheet")
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            wb = openpyxl.load_workbook(str(path))
            ws = wb.create_sheet(title=sheet_name)
            if data_str:
                rows = json.loads(data_str)
                for row in rows:
                    ws.append(row if isinstance(row, list) else [row])
            wb.save(str(path))
            return f"已添加工作表 '{sheet_name}' 到 {raw_path}"

        elif action == "stats":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            wb = openpyxl.load_workbook(str(path), read_only=True)
            info = {"sheets": wb.sheetnames, "details": []}
            for name in wb.sheetnames:
                ws = wb[name]
                info["details"].append({
                    "name": name,
                    "rows": ws.max_row or 0,
                    "columns": ws.max_column or 0,
                })
            wb.close()
            return json.dumps(info, ensure_ascii=False, indent=2)

        elif action == "to_csv":
            if not path.is_file():
                return f"文件不存在: {raw_path}"
            import csv
            output_raw = params.get("output_path", "")
            if not output_raw:
                stem = path.stem
                ts = int(time.time())
                output_raw = f"data/outputs/{stem}-{ts}.csv"
            output_path = _safe_path(output_raw)
            output_path.parent.mkdir(parents=True, exist_ok=True)

            wb = openpyxl.load_workbook(str(path), read_only=True)
            sheet_name = params.get("sheet_name", "")
            ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else wb.active
            total_rows = 0
            with open(str(output_path), "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                for row in ws.iter_rows(values_only=True):
                    writer.writerow([str(c) if c is not None else "" for c in row])
                    total_rows += 1
            wb.close()
            return f"已将Excel转为CSV: {output_raw} ({total_rows} 行)"

        else:
            return f"未知操作: {action}"

    except Exception as e:
        return f"Excel 操作失败: {e}"
