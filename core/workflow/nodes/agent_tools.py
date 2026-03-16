"""
AI Agent 工具系统 — 构建 OpenAI function calling 格式的工具定义并执行调用。

支持三类工具:
  1. builtin  — 内置工具（web_search, calculator, http_request 等）
  2. custom   — 用户自定义工具（从 CustomToolManager 加载）
  3. workflow — 其他工作流作为工具（嵌套执行）

每个工具需要:
  - definition: OpenAI function calling 格式的 JSON schema
  - executor: async (args) -> str 的可调用对象
"""

from __future__ import annotations

import json as _json
import math
import re
from datetime import datetime, timedelta
from typing import Any, Callable, Awaitable

import aiohttp


# ── Tool Definition 类型 ─────────────────────────────────

ToolExecutor = Callable[[dict[str, Any]], Awaitable[str]]


class AgentTool:
    """一个 Agent 可用工具的定义 + 执行器。"""

    def __init__(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any],
        executor: ToolExecutor,
    ):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.executor = executor

    def to_openai_tool(self) -> dict:
        """转为 OpenAI function calling 格式。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


# ── 内置工具注册表 ───────────────────────────────────────

BUILTIN_TOOLS: dict[str, Callable[[], AgentTool]] = {}


def _register(name: str):
    """装饰器: 注册内置工具工厂。"""
    def wrapper(fn: Callable[[], AgentTool]):
        BUILTIN_TOOLS[name] = fn
        return fn
    return wrapper


# ── web_search ───────────────────────────────────────────

@_register("web_search")
def _tool_web_search() -> AgentTool:
    async def execute(args: dict) -> str:
        query = args.get("query", "")
        if not query:
            return "Error: query is required"
        # 使用 DuckDuckGo Instant Answer API (无需 API key)
        url = "https://api.duckduckgo.com/"
        params = {"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    data = await resp.json(content_type=None)
                    abstract = data.get("AbstractText", "")
                    results = []
                    if abstract:
                        results.append(f"Summary: {abstract}")
                    for topic in data.get("RelatedTopics", [])[:5]:
                        if "Text" in topic:
                            results.append(topic["Text"])
                    return "\n".join(results) if results else f"No results found for: {query}"
        except Exception as e:
            return f"Search error: {e}"

    return AgentTool(
        name="web_search",
        description="Search the web for information. Returns text summaries.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
            },
            "required": ["query"],
        },
        executor=execute,
    )


# ── calculator ───────────────────────────────────────────

@_register("calculator")
def _tool_calculator() -> AgentTool:
    async def execute(args: dict) -> str:
        expression = args.get("expression", "")
        if not expression:
            return "Error: expression is required"
        # 安全数学求值
        allowed = {
            "abs": abs, "round": round, "min": min, "max": max,
            "sum": sum, "len": len, "pow": pow, "int": int, "float": float,
            "sqrt": math.sqrt, "log": math.log, "log10": math.log10,
            "sin": math.sin, "cos": math.cos, "tan": math.tan,
            "pi": math.pi, "e": math.e, "inf": math.inf,
        }
        try:
            result = eval(expression, {"__builtins__": {}}, allowed)
            return str(result)
        except Exception as e:
            return f"Calculation error: {e}"

    return AgentTool(
        name="calculator",
        description="Evaluate mathematical expressions. Supports basic arithmetic, sqrt, log, sin, cos, etc.",
        parameters={
            "type": "object",
            "properties": {
                "expression": {"type": "string", "description": "Math expression, e.g. 'sqrt(144) + 3 * 2'"},
            },
            "required": ["expression"],
        },
        executor=execute,
    )


# ── http_request ─────────────────────────────────────────

@_register("http_request")
def _tool_http_request() -> AgentTool:
    async def execute(args: dict) -> str:
        url = args.get("url", "")
        method = args.get("method", "GET").upper()
        headers = args.get("headers", {})
        body = args.get("body", None)

        if not url:
            return "Error: url is required"

        try:
            async with aiohttp.ClientSession() as session:
                kwargs: dict[str, Any] = {
                    "headers": headers,
                    "timeout": aiohttp.ClientTimeout(total=30),
                }
                if body and method in ("POST", "PUT", "PATCH"):
                    if isinstance(body, str):
                        kwargs["data"] = body
                    else:
                        kwargs["json"] = body

                async with session.request(method, url, **kwargs) as resp:
                    text = await resp.text()
                    if len(text) > 5000:
                        text = text[:5000] + "... (truncated)"
                    return f"Status: {resp.status}\n{text}"
        except Exception as e:
            return f"HTTP error: {e}"

    return AgentTool(
        name="http_request",
        description="Make HTTP requests to APIs or web pages. Supports GET, POST, PUT, DELETE.",
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Request URL"},
                "method": {"type": "string", "enum": ["GET", "POST", "PUT", "DELETE", "PATCH"], "description": "HTTP method"},
                "headers": {"type": "object", "description": "Request headers"},
                "body": {"description": "Request body (for POST/PUT)"},
            },
            "required": ["url"],
        },
        executor=execute,
    )


# ── datetime ─────────────────────────────────────────────

@_register("datetime")
def _tool_datetime() -> AgentTool:
    async def execute(args: dict) -> str:
        operation = args.get("operation", "now")
        if operation == "now":
            return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        elif operation == "format":
            dt_str = args.get("datetime", "")
            fmt = args.get("format", "%Y-%m-%d")
            try:
                dt = datetime.fromisoformat(dt_str)
                return dt.strftime(fmt)
            except Exception as e:
                return f"Format error: {e}"
        elif operation == "add":
            dt_str = args.get("datetime", datetime.now().isoformat())
            days = int(args.get("days", 0))
            hours = int(args.get("hours", 0))
            try:
                dt = datetime.fromisoformat(dt_str)
                result = dt + timedelta(days=days, hours=hours)
                return result.isoformat()
            except Exception as e:
                return f"Add error: {e}"
        return f"Unknown operation: {operation}"

    return AgentTool(
        name="datetime",
        description="Date/time operations: get current time, format dates, add/subtract time.",
        parameters={
            "type": "object",
            "properties": {
                "operation": {"type": "string", "enum": ["now", "format", "add"], "description": "Operation to perform"},
                "datetime": {"type": "string", "description": "ISO format datetime string"},
                "format": {"type": "string", "description": "Output format (e.g. %Y-%m-%d)"},
                "days": {"type": "integer", "description": "Days to add"},
                "hours": {"type": "integer", "description": "Hours to add"},
            },
            "required": ["operation"],
        },
        executor=execute,
    )


# ── text_processor ───────────────────────────────────────

@_register("text_processor")
def _tool_text_processor() -> AgentTool:
    async def execute(args: dict) -> str:
        text = args.get("text", "")
        operation = args.get("operation", "length")

        if operation == "length":
            return str(len(text))
        elif operation == "word_count":
            return str(len(text.split()))
        elif operation == "uppercase":
            return text.upper()
        elif operation == "lowercase":
            return text.lower()
        elif operation == "replace":
            old = args.get("find", "")
            new = args.get("replace_with", "")
            return text.replace(old, new)
        elif operation == "extract_regex":
            pattern = args.get("pattern", "")
            matches = re.findall(pattern, text)
            return _json.dumps(matches, ensure_ascii=False)
        return f"Unknown operation: {operation}"

    return AgentTool(
        name="text_processor",
        description="Text processing: length, word count, case conversion, replace, regex extract.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Input text"},
                "operation": {"type": "string", "enum": ["length", "word_count", "uppercase", "lowercase", "replace", "extract_regex"]},
                "find": {"type": "string", "description": "Text to find (for replace)"},
                "replace_with": {"type": "string", "description": "Replacement text (for replace)"},
                "pattern": {"type": "string", "description": "Regex pattern (for extract_regex)"},
            },
            "required": ["text", "operation"],
        },
        executor=execute,
    )


# ── json_parser ──────────────────────────────────────────

@_register("json_parser")
def _tool_json_parser() -> AgentTool:
    async def execute(args: dict) -> str:
        data = args.get("data", "")
        path = args.get("path", "")

        try:
            obj = _json.loads(data) if isinstance(data, str) else data
        except _json.JSONDecodeError as e:
            return f"JSON parse error: {e}"

        if not path:
            return _json.dumps(obj, ensure_ascii=False, indent=2)

        # Simple dot-path extraction: "a.b.0.c"
        current = obj
        for key in path.split("."):
            if isinstance(current, list):
                try:
                    current = current[int(key)]
                except (IndexError, ValueError):
                    return f"Invalid index: {key}"
            elif isinstance(current, dict):
                current = current.get(key)
                if current is None:
                    return f"Key not found: {key}"
            else:
                return f"Cannot traverse into: {type(current).__name__}"

        return _json.dumps(current, ensure_ascii=False) if not isinstance(current, str) else current

    return AgentTool(
        name="json_parser",
        description="Parse JSON data and extract values using dot-path notation (e.g. 'data.items.0.name').",
        parameters={
            "type": "object",
            "properties": {
                "data": {"type": "string", "description": "JSON string to parse"},
                "path": {"type": "string", "description": "Dot-notation path to extract (e.g. 'result.items.0')"},
            },
            "required": ["data"],
        },
        executor=execute,
    )


# ── data_analysis ────────────────────────────────────────

@_register("data_analysis")
def _tool_data_analysis() -> AgentTool:
    async def execute(args: dict) -> str:
        data_str = args.get("data", "[]")
        operation = args.get("operation", "summary")

        try:
            data = _json.loads(data_str) if isinstance(data_str, str) else data_str
        except _json.JSONDecodeError:
            return "Error: invalid JSON data"

        if not isinstance(data, list):
            return "Error: data must be a JSON array"

        if operation == "summary":
            if not data:
                return "Empty dataset"
            info = {
                "count": len(data),
                "fields": list(data[0].keys()) if data and isinstance(data[0], dict) else [],
                "sample": data[0] if data else None,
            }
            return _json.dumps(info, ensure_ascii=False, indent=2)

        elif operation == "aggregate":
            field = args.get("field", "")
            if not field:
                return "Error: field is required"
            values = [item.get(field) for item in data if isinstance(item, dict) and field in item]
            numbers = [float(v) for v in values if v is not None and str(v).replace(".", "").replace("-", "").isdigit()]
            if not numbers:
                return f"No numeric values found for field: {field}"
            result = {
                "field": field,
                "count": len(numbers),
                "sum": sum(numbers),
                "avg": sum(numbers) / len(numbers),
                "min": min(numbers),
                "max": max(numbers),
            }
            return _json.dumps(result, ensure_ascii=False, indent=2)

        elif operation == "filter":
            field = args.get("field", "")
            value = args.get("value", "")
            filtered = [item for item in data if isinstance(item, dict) and str(item.get(field, "")) == str(value)]
            return _json.dumps(filtered, ensure_ascii=False, indent=2)

        return f"Unknown operation: {operation}"

    return AgentTool(
        name="data_analysis",
        description="Analyze JSON array data: summary, aggregate (sum/avg/min/max), filter.",
        parameters={
            "type": "object",
            "properties": {
                "data": {"type": "string", "description": "JSON array string"},
                "operation": {"type": "string", "enum": ["summary", "aggregate", "filter"]},
                "field": {"type": "string", "description": "Field name for aggregate/filter"},
                "value": {"type": "string", "description": "Value for filter"},
            },
            "required": ["data", "operation"],
        },
        executor=execute,
    )


# ── 工具集构建 API ───────────────────────────────────────

def build_agent_tools(
    builtin_names: list[str],
    custom_tool_ids: list[str] | None = None,
) -> list[AgentTool]:
    """
    根据配置构建 Agent 可用的工具列表。

    Args:
        builtin_names: 内置工具名称列表
        custom_tool_ids: 自定义工具 ID 列表（Phase 2 后续实现）

    Returns:
        AgentTool 列表
    """
    tools: list[AgentTool] = []

    for name in builtin_names:
        factory = BUILTIN_TOOLS.get(name)
        if factory:
            tools.append(factory())

    # TODO Phase 2: 加载 custom tools
    # TODO Phase 2: 加载 workflow tools

    return tools


async def execute_tool_call(
    tools: list[AgentTool],
    tool_call: dict,
) -> dict[str, Any]:
    """
    执行单个 tool_call 并返回结果。

    Args:
        tools: 可用工具列表
        tool_call: OpenAI 格式的 tool_call 对象

    Returns:
        { tool_call_id, tool, input, result, error? }
    """
    func = tool_call.get("function", {})
    name = func.get("name", "")
    args_str = func.get("arguments", "{}")
    tool_call_id = tool_call.get("id", "")

    try:
        args = _json.loads(args_str) if isinstance(args_str, str) else args_str
    except _json.JSONDecodeError:
        args = {"raw": args_str}

    # 查找工具
    tool = next((t for t in tools if t.name == name), None)
    if not tool:
        return {
            "tool_call_id": tool_call_id,
            "tool": name,
            "input": args,
            "result": f"Error: tool '{name}' not found",
            "error": f"Tool '{name}' not available",
        }

    try:
        result = await tool.executor(args)
        return {
            "tool_call_id": tool_call_id,
            "tool": name,
            "input": args,
            "result": result,
        }
    except Exception as e:
        return {
            "tool_call_id": tool_call_id,
            "tool": name,
            "input": args,
            "result": f"Error: {e}",
            "error": str(e),
        }
