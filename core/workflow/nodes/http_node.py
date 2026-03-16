"""
HTTP 请求节点 — 发送 HTTP 请求并返回响应。
"""

import json as _json
from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
)
from core.workflow.registry import NodeType


class HttpRequestNode(NodeType):
    description = NodeTypeDescription(
        name="httpRequest",
        display_name="HTTP Request",
        description="Make HTTP requests to any URL",
        icon="Globe",
        group="transform",
        color="#4FC3F7",
        subtitle="{{ $parameter.method + \" \" + $parameter.url }}",
        properties=[
            NodeProperty(
                name="method",
                display_name="Method",
                type=PropertyType.OPTIONS,
                default="GET",
                no_data_expression=True,
                options=[
                    PropertyOption("GET", "GET"),
                    PropertyOption("POST", "POST"),
                    PropertyOption("PUT", "PUT"),
                    PropertyOption("PATCH", "PATCH"),
                    PropertyOption("DELETE", "DELETE"),
                ],
            ),
            NodeProperty(
                name="url",
                display_name="URL",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="https://api.example.com/data",
            ),
            NodeProperty(
                name="headers",
                display_name="Headers",
                type=PropertyType.JSON,
                default="{}",
                description="Request headers as JSON object",
            ),
            NodeProperty(
                name="body",
                display_name="Request Body",
                type=PropertyType.JSON,
                default="{}",
                description="Request body (for POST/PUT/PATCH)",
                display_options=DisplayOptions(show={"method": ["POST", "PUT", "PATCH"]}),
            ),
            NodeProperty(
                name="responseType",
                display_name="Response Type",
                type=PropertyType.OPTIONS,
                default="json",
                options=[
                    PropertyOption("JSON", "json"),
                    PropertyOption("Text", "text"),
                ],
            ),
            NodeProperty(
                name="timeout",
                display_name="Timeout (seconds)",
                type=PropertyType.NUMBER,
                default=30,
                type_options=TypeOptions(min_value=1, max_value=300),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        import aiohttp

        params = node.parameters
        method = params.get("method", "GET")
        url = params.get("url", "")
        timeout_sec = params.get("timeout", 30)

        if not url:
            return NodeOutput(items=[{"error": "URL is required"}])

        # 解析 headers
        headers_raw = params.get("headers", "{}")
        headers = _json.loads(headers_raw) if isinstance(headers_raw, str) else headers_raw

        # 解析 body
        body = None
        if method in ("POST", "PUT", "PATCH"):
            body_raw = params.get("body", "{}")
            body = _json.loads(body_raw) if isinstance(body_raw, str) else body_raw

        response_type = params.get("responseType", "json")

        try:
            timeout = aiohttp.ClientTimeout(total=timeout_sec)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                kwargs: dict = {"headers": headers}
                if body is not None:
                    kwargs["json"] = body

                async with session.request(method, url, **kwargs) as resp:
                    status = resp.status
                    if response_type == "json":
                        try:
                            data = await resp.json()
                        except Exception:
                            data = await resp.text()
                    else:
                        data = await resp.text()

                    return NodeOutput(items=[{
                        "statusCode": status,
                        "data": data,
                        "headers": dict(resp.headers),
                    }])

        except Exception as e:
            return NodeOutput(items=[{"error": str(e), "statusCode": 0}])
