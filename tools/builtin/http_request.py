"""内置工具: HTTP 请求"""

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="http_request",
    description="发送 HTTP 请求（GET/POST）并返回响应。",
    parameters={
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "请求 URL"},
            "method": {
                "type": "string",
                "enum": ["GET", "POST"],
                "description": "HTTP 方法",
            },
            "headers": {"type": "object", "description": "请求头"},
            "body": {"type": "string", "description": "请求体 (POST)"},
        },
        "required": ["url"],
    },
    level="builtin",
    risk_level="medium",
    category="web",
    allowed_agents=None,  # 所有 Agent 可用，但 medium 风险
)


async def handler(params: dict) -> str:
    url = params.get("url", "")
    method = params.get("method", "GET").upper()
    headers = params.get("headers", {})
    body = params.get("body", "")

    if not url:
        return "错误: 缺少 url 参数"

    try:
        import httpx

        async with httpx.AsyncClient(timeout=30) as client:
            if method == "POST":
                resp = await client.post(url, headers=headers, content=body)
            else:
                resp = await client.get(url, headers=headers)

            # 截取响应（超长时附加截断警告）
            full_text = resp.text
            if len(full_text) > 3000:
                content = full_text[:3000] + f"\n... (截断，总长 {len(full_text)} 字符)"
            else:
                content = full_text
            return f"HTTP {resp.status_code}\n{content}"

    except ImportError:
        return "错误: httpx 未安装"
    except Exception as e:
        return f"HTTP 请求失败: {e}"
