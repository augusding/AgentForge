"""内置工具: Web 搜索"""

import logging
from core.models import ToolDefinition

logger = logging.getLogger(__name__)

tool_def = ToolDefinition(
    name="web_search",
    description="搜索互联网获取最新信息。返回搜索结果摘要。",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "搜索关键词"},
            "max_results": {
                "type": "integer",
                "description": "最大返回结果数",
                "default": 5,
            },
        },
        "required": ["query"],
    },
    level="builtin",
    risk_level="low",
    category="web",
    allowed_agents=None,
)


async def handler(params: dict) -> str:
    query = params.get("query", "").strip()
    max_results = params.get("max_results", 5)

    if not query:
        return "错误: 缺少 query 参数"

    errors = []
    # 依次尝试多个搜索源
    for search_fn in [_search_duckduckgo_html, _search_duckduckgo_api]:
        try:
            result = await search_fn(query, max_results)
            if result:
                return result
        except Exception as e:
            errors.append(f"{search_fn.__name__}: {e}")
            continue

    if errors:
        logger.warning("Web搜索全部失败: %s", "; ".join(errors))
    return f"搜索 '{query}' 暂时无法获取结果（已尝试多个搜索源），请基于已有知识回答"


async def _search_duckduckgo_html(query: str, max_results: int) -> str | None:
    """
    DuckDuckGo Lite HTML 搜索。

    DDG Lite 的结果结构为表格行:
    - 编号行: "1.&nbsp;"
    - 标题行: <a href="//duckduckgo.com/l/?uddg=REAL_URL">Title</a>
    - 摘要行: 纯文本描述
    - URL 行: 显示原始网址
    """
    import re
    from urllib.parse import unquote
    import httpx

    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
        resp = await client.get(
            "https://lite.duckduckgo.com/lite/",
            params={"q": query},
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/120.0.0.0 Safari/537.36",
            },
        )

        if resp.status_code != 200:
            return None

        text = resp.text
        results = []

        # DDG Lite 的结果在编号块中:
        # 数字. 后面跟 <a> 标签（通过 duckduckgo.com/l/?uddg= 重定向）
        result_blocks = re.findall(
            r'(\d+)\.\s*&nbsp;.*?<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            text, re.DOTALL,
        )

        for num, raw_url, raw_title in result_blocks[:max_results]:
            title = re.sub(r'<[^>]+>', '', raw_title).strip()
            if not title or len(title) < 3:
                continue

            # 从重定向链接中提取真实 URL
            url = raw_url
            uddg_match = re.search(r'uddg=([^&]+)', raw_url)
            if uddg_match:
                url = unquote(uddg_match.group(1))

            results.append(f"{len(results) + 1}. {title}\n   {url}")

        # 提取摘要（在标题行之后、URL 行之前的文本）
        snippet_blocks = re.findall(
            r'<td>\s*\n\s*((?:(?!<).)+?)\s*\n\s*</td>',
            text, re.DOTALL,
        )
        # 过滤掉太短的和导航文本
        snippets = [
            s.strip() for s in snippet_blocks
            if len(s.strip()) > 20 and '&nbsp;' not in s
        ]

        # 将摘要附加到结果中
        final_results = []
        for i, r in enumerate(results):
            snippet = snippets[i].strip() if i < len(snippets) else ""
            if snippet:
                final_results.append(f"{r}\n   {snippet}")
            else:
                final_results.append(r)

        if final_results:
            return f"搜索 '{query}' 结果:\n\n" + "\n\n".join(final_results)
        return None


async def _search_duckduckgo_api(query: str, max_results: int) -> str | None:
    """DuckDuckGo Instant Answer API — 可获取摘要信息。"""
    import httpx

    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(
            "https://api.duckduckgo.com/",
            params={"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"},
            headers={"User-Agent": "AgentForge/3.0"},
        )

        # DDG API 返回 200 或 202 均为成功
        if resp.status_code not in (200, 202):
            return None

        data = resp.json()
        results = []

        # Abstract（主要摘要）
        if data.get("AbstractText"):
            results.append(f"摘要: {data['AbstractText']}")
            if data.get("AbstractURL"):
                results.append(f"来源: {data['AbstractURL']}")

        # RelatedTopics（相关主题）
        for topic in data.get("RelatedTopics", [])[:max_results]:
            if isinstance(topic, dict) and topic.get("Text"):
                url = topic.get("FirstURL", "")
                results.append(f"- {topic['Text']}\n  {url}")

        if results:
            return f"搜索 '{query}' 结果:\n\n" + "\n".join(results)
        return None
