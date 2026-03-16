"""
AgentForge V4 — 内置工具集

每个工具是一个 async 函数，通过 get_builtin_tools() 统一注册。
包含 13 个基础工具 + 10 个办公场景工具 + 1 个浏览器工具 = 24 个。
"""

from __future__ import annotations

from typing import Callable

from core.models import ToolDefinition


def get_builtin_tools() -> list[tuple[ToolDefinition, Callable]]:
    """
    返回所有内置工具的 (定义, handler) 列表。
    """
    # ── 基础工具 (13) ──────────────────────────────────
    from tools.builtin.calculator import tool_def as calc_def, handler as calc_handler
    from tools.builtin.datetime_tool import tool_def as dt_def, handler as dt_handler
    from tools.builtin.json_parser import tool_def as json_def, handler as json_handler
    from tools.builtin.text_processor import tool_def as text_def, handler as text_handler
    from tools.builtin.http_request import tool_def as http_def, handler as http_handler
    from tools.builtin.data_analysis import tool_def as data_def, handler as data_handler
    from tools.builtin.web_search import tool_def as ws_def, handler as ws_handler
    from tools.builtin.file_ops import tool_def as fo_def, handler as fo_handler
    from tools.builtin.code_executor import tool_def as ce_def, handler as ce_handler
    from tools.builtin.shell_executor import tool_def as sh_def, handler as sh_handler
    from tools.builtin.email_sender import tool_def as em_def, handler as em_handler
    from tools.builtin.workflow_trigger import tool_def as wt_def, handler as wt_handler
    from tools.builtin.memory_write import tool_def as mw_def, handler as mw_handler

    # ── 办公场景工具 (10) ──────────────────────────────
    from tools.builtin.word_processor import tool_def as word_def, handler as word_handler
    from tools.builtin.excel_processor import tool_def as excel_def, handler as excel_handler
    from tools.builtin.ppt_processor import tool_def as ppt_def, handler as ppt_handler
    from tools.builtin.pdf_processor import tool_def as pdf_def, handler as pdf_handler
    from tools.builtin.csv_processor import tool_def as csv_def, handler as csv_handler
    from tools.builtin.image_processor import tool_def as img_def, handler as img_handler
    from tools.builtin.qrcode_tool import tool_def as qr_def, handler as qr_handler
    from tools.builtin.audio_processor import tool_def as audio_def, handler as audio_handler
    from tools.builtin.web_scraper import tool_def as scraper_def, handler as scraper_handler
    from tools.builtin.archive_tool import tool_def as archive_def, handler as archive_handler

    # ── 浏览器自动化 (1) ──────────────────────────────
    from tools.builtin.browser_tool import tool_def as browser_def, handler as browser_handler

    # ── 数据增强工具 (2) ──────────────────────────────
    from tools.builtin.sql_query import tool_def as sql_def, handler as sql_handler
    from tools.builtin.chart_generator import tool_def as chart_def, handler as chart_handler

    return [
        # 基础工具
        (calc_def, calc_handler),
        (dt_def, dt_handler),
        (json_def, json_handler),
        (text_def, text_handler),
        (http_def, http_handler),
        (data_def, data_handler),
        (ws_def, ws_handler),
        (fo_def, fo_handler),
        (ce_def, ce_handler),
        (sh_def, sh_handler),
        (em_def, em_handler),
        (wt_def, wt_handler),
        (mw_def, mw_handler),
        # 办公场景工具
        (word_def, word_handler),
        (excel_def, excel_handler),
        (ppt_def, ppt_handler),
        (pdf_def, pdf_handler),
        (csv_def, csv_handler),
        (img_def, img_handler),
        (qr_def, qr_handler),
        (audio_def, audio_handler),
        (scraper_def, scraper_handler),
        (archive_def, archive_handler),
        # 浏览器自动化
        (browser_def, browser_handler),
        # 数据增强
        (sql_def, sql_handler),
        (chart_def, chart_handler),
    ]
