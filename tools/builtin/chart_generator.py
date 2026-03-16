"""
内置工具: 图表生成器

将 ECharts 配置 JSON 渲染为图片（PNG），或生成前端可直接使用的 ECharts JSON。
两种模式：
  1. json — 返回 ECharts option JSON（前端 EChartsRenderer 组件直接渲染）
  2. image — 使用 snapshot-selenium 或 node canvas 渲染为 PNG 文件

实际场景中 mode=json 更实用（前端直接渲染），mode=image 用于需要静态图片的场景。
"""

import json
import logging
import os
import uuid
from pathlib import Path

from core.models import ToolDefinition

logger = logging.getLogger(__name__)

tool_def = ToolDefinition(
    name="chart_generator",
    description=(
        "生成数据可视化图表。支持柱状图、折线图、饼图、散点图、雷达图等。"
        "输入数据和图表类型，输出 ECharts JSON 配置（可直接在前端渲染）或 PNG 图片文件。"
        "重要：当用户需要数据可视化、生成图表、展示趋势时，必须调用此工具。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "chart_type": {
                "type": "string",
                "enum": ["bar", "line", "pie", "scatter", "radar", "heatmap", "custom"],
                "description": "图表类型: bar(柱状图), line(折线图), pie(饼图), scatter(散点图), radar(雷达图), heatmap(热力图), custom(自定义ECharts配置)",
            },
            "title": {
                "type": "string",
                "description": "图表标题",
            },
            "data": {
                "type": "string",
                "description": "JSON 格式数据。柱状图/折线图: {\"categories\":[\"A\",\"B\"],\"series\":[{\"name\":\"系列1\",\"values\":[10,20]}]}。饼图: [{\"name\":\"A\",\"value\":10}]。custom 时传完整 ECharts option JSON。",
            },
            "mode": {
                "type": "string",
                "enum": ["json", "image"],
                "description": "输出模式: json(返回ECharts配置，前端渲染) 或 image(生成PNG文件)。默认 json。",
            },
        },
        "required": ["chart_type", "data"],
    },
    level="builtin",
    risk_level="low",
    category="data",
    allowed_agents=None,
)

# 输出目录
_OUTPUT_DIR = Path(os.environ.get("AGENTFORGE_ROOT", ".")) / "data" / "outputs" / "charts"


def _build_echarts_option(chart_type: str, title: str, data: dict | list) -> dict:
    """根据图表类型和数据构建 ECharts option。"""

    option: dict = {
        "title": {"text": title, "left": "center"} if title else {},
        "tooltip": {"trigger": "axis" if chart_type in ("bar", "line") else "item"},
    }

    if chart_type == "bar":
        categories = data.get("categories", [])
        series_data = data.get("series", [])
        option["xAxis"] = {"type": "category", "data": categories}
        option["yAxis"] = {"type": "value"}
        option["series"] = [
            {"name": s.get("name", f"系列{i+1}"), "type": "bar", "data": s.get("values", [])}
            for i, s in enumerate(series_data)
        ]
        if len(series_data) > 1:
            option["legend"] = {"top": "bottom"}

    elif chart_type == "line":
        categories = data.get("categories", [])
        series_data = data.get("series", [])
        option["xAxis"] = {"type": "category", "data": categories}
        option["yAxis"] = {"type": "value"}
        option["series"] = [
            {"name": s.get("name", f"系列{i+1}"), "type": "line", "data": s.get("values", []),
             "smooth": True}
            for i, s in enumerate(series_data)
        ]
        if len(series_data) > 1:
            option["legend"] = {"top": "bottom"}

    elif chart_type == "pie":
        items = data if isinstance(data, list) else data.get("items", data.get("series", []))
        option["series"] = [{
            "type": "pie",
            "radius": ["40%", "70%"],
            "data": items,
            "label": {"formatter": "{b}: {d}%"},
        }]
        option["legend"] = {"orient": "vertical", "left": "left"}

    elif chart_type == "scatter":
        series_data = data.get("series", [data])
        option["xAxis"] = {"type": "value", "name": data.get("xLabel", "")}
        option["yAxis"] = {"type": "value", "name": data.get("yLabel", "")}
        option["series"] = [
            {"name": s.get("name", f"系列{i+1}"), "type": "scatter",
             "data": s.get("data", s.get("values", []))}
            for i, s in enumerate(series_data)
        ]

    elif chart_type == "radar":
        indicators = data.get("indicators", [])
        series_data = data.get("series", [])
        option["radar"] = {
            "indicator": [{"name": ind.get("name", ind), "max": ind.get("max", 100)}
                          for ind in indicators]
        }
        option["series"] = [{
            "type": "radar",
            "data": [{"name": s.get("name", ""), "value": s.get("values", [])}
                     for s in series_data]
        }]

    elif chart_type == "heatmap":
        option["xAxis"] = {"type": "category", "data": data.get("xCategories", [])}
        option["yAxis"] = {"type": "category", "data": data.get("yCategories", [])}
        option["visualMap"] = {"min": data.get("min", 0), "max": data.get("max", 100), "calculable": True}
        option["series"] = [{"type": "heatmap", "data": data.get("data", [])}]

    elif chart_type == "custom":
        # data 本身就是完整 ECharts option
        return data if isinstance(data, dict) else {}

    return option


async def handler(params: dict) -> str:
    chart_type = params.get("chart_type", "bar")
    title = params.get("title", "")
    data_str = params.get("data", "")
    mode = params.get("mode", "json")

    if not data_str:
        return "错误: 缺少 data 参数"

    try:
        data = json.loads(data_str) if isinstance(data_str, str) else data_str
    except json.JSONDecodeError as e:
        return f"数据 JSON 解析失败: {e}"

    # 构建 ECharts option
    try:
        option = _build_echarts_option(chart_type, title, data)
    except Exception as e:
        return f"图表配置生成失败: {e}"

    if mode == "json":
        # 返回 ECharts JSON — 前端 EChartsRenderer 组件可直接渲染
        option_json = json.dumps(option, ensure_ascii=False, indent=2)
        return f"```echarts\n{option_json}\n```"

    elif mode == "image":
        # 尝试用 pyecharts 生成 PNG
        try:
            return await _render_to_image(option, title)
        except ImportError:
            # 降级为返回 JSON + 提示
            option_json = json.dumps(option, ensure_ascii=False, indent=2)
            return (
                f"图片渲染依赖未安装（需要 pyecharts + snapshot-selenium），已返回 ECharts JSON 配置：\n"
                f"```echarts\n{option_json}\n```"
            )
        except Exception as e:
            option_json = json.dumps(option, ensure_ascii=False, indent=2)
            return f"图片渲染失败（{e}），已返回 ECharts JSON：\n```echarts\n{option_json}\n```"

    return "未知模式，支持: json, image"


async def _render_to_image(option: dict, title: str) -> str:
    """使用 pyecharts 渲染为 HTML，再截图为 PNG。"""
    from pyecharts.charts import Bar, Line, Pie
    from pyecharts import options as opts
    import asyncio

    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    file_id = uuid.uuid4().hex[:8]
    html_path = _OUTPUT_DIR / f"chart_{file_id}.html"
    png_path = _OUTPUT_DIR / f"chart_{file_id}.png"

    # 简化：直接写原生 ECharts HTML
    option_json = json.dumps(option, ensure_ascii=False)
    html_content = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<script src="https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js"></script>
</head><body>
<div id="chart" style="width:800px;height:500px;"></div>
<script>
var chart = echarts.init(document.getElementById('chart'));
chart.setOption({option_json});
</script></body></html>"""

    html_path.write_text(html_content, encoding="utf-8")

    # 尝试用 playwright 截图
    try:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page(viewport={"width": 850, "height": 550})
            await page.goto(f"file:///{html_path.resolve()}")
            await page.wait_for_timeout(1500)
            await page.locator("#chart").screenshot(path=str(png_path))
            await browser.close()

        rel_path = f"data/outputs/charts/chart_{file_id}.png"
        size_kb = png_path.stat().st_size / 1024
        return f"已生成图表图片: {rel_path} ({size_kb:.1f} KB)"
    except ImportError:
        rel_path = f"data/outputs/charts/chart_{file_id}.html"
        return f"截图工具未安装（需要 playwright），已生成 HTML: {rel_path}"
