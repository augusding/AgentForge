"""内置工具: 网页抓取"""

import json

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="web_scraper",
    description="网页内容抓取。支持 extract_text/extract_links/extract_tables/extract_selector 操作。",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["extract_text", "extract_links", "extract_tables", "extract_selector"],
                "description": "操作类型",
            },
            "url": {"type": "string", "description": "目标网页URL"},
            "selector": {"type": "string", "description": "CSS选择器(extract_selector时)"},
            "max_length": {"type": "integer", "description": "最大返回长度(默认5000)"},
        },
        "required": ["action", "url"],
    },
    level="builtin",
    risk_level="medium",
    category="web",
    allowed_agents=None,
)


async def _fetch_html(url: str) -> str:
    try:
        import httpx
    except ImportError:
        raise ImportError("需要安装 httpx 库 (pip install httpx)")
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
        resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0 AgentForge/1.0"})
        resp.raise_for_status()
        return resp.text


def _get_soup(html: str):
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        raise ImportError("需要安装 beautifulsoup4 库 (pip install beautifulsoup4)")
    return BeautifulSoup(html, "html.parser")


async def handler(params: dict) -> str:
    action = params.get("action", "")
    url = params.get("url", "")
    max_len = int(params.get("max_length", 5000))

    if not url:
        return "错误: 缺少 url 参数"

    try:
        html = await _fetch_html(url)
        soup = _get_soup(html)

        if action == "extract_text":
            for tag in soup(["script", "style", "nav", "footer", "header"]):
                tag.decompose()
            text = soup.get_text(separator="\n", strip=True)
            # Collapse blank lines
            lines = [l for l in text.splitlines() if l.strip()]
            result = "\n".join(lines)
            if len(result) > max_len:
                result = result[:max_len] + f"\n... (截断, 总长 {len(result)} 字符)"
            return result or "(页面无文本内容)"

        elif action == "extract_links":
            links = []
            for a in soup.find_all("a", href=True):
                href = a["href"]
                text = a.get_text(strip=True)[:80]
                links.append({"text": text, "href": href})
                if len(links) >= 100:
                    break
            return json.dumps(links, ensure_ascii=False, indent=2)

        elif action == "extract_tables":
            tables = []
            for table in soup.find_all("table")[:10]:
                rows = []
                for tr in table.find_all("tr"):
                    cells = [td.get_text(strip=True) for td in tr.find_all(["td", "th"])]
                    if cells:
                        rows.append(cells)
                if rows:
                    tables.append(rows)
            if not tables:
                return "(页面无表格)"
            result = json.dumps(tables, ensure_ascii=False)
            if len(result) > max_len:
                result = result[:max_len] + "... (截断)"
            return result

        elif action == "extract_selector":
            selector = params.get("selector", "")
            if not selector:
                return "错误: extract_selector 操作需要 selector 参数"
            elements = soup.select(selector)
            if not elements:
                return f"未找到匹配 '{selector}' 的元素"
            texts = [el.get_text(strip=True) for el in elements[:50]]
            result = "\n".join(f"[{i+1}] {t}" for i, t in enumerate(texts) if t)
            if len(result) > max_len:
                result = result[:max_len] + "\n... (截断)"
            return result

        else:
            return f"未知操作: {action}"

    except ImportError as e:
        return f"错误: {e}"
    except Exception as e:
        return f"网页抓取失败: {e}"
