"""
AgentForge V7 — 自定义工具执行器

将 CustomTool 转为 ToolDefinition + handler，注册到 ToolRegistry。
每种模板类型有对应的执行逻辑。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Coroutine

from core.models import ToolDefinition
from tools.custom_tools import CustomTool, TOOL_TEMPLATES

logger = logging.getLogger(__name__)


def custom_tool_to_definition(tool: CustomTool) -> ToolDefinition:
    """将 CustomTool 转为 ToolRegistry 可注册的 ToolDefinition。"""
    # 根据模板类型生成参数 schema
    params = _build_params_schema(tool)

    return ToolDefinition(
        name=tool.tool_name,
        description=tool.description or tool.name,
        parameters=params,
        handler=f"custom:{tool.id}",
        allowed_agents=None,  # 通过岗位过滤控制权限
        level="official",
        risk_level="medium",
        category="custom",
        visible=True,
    )


def build_custom_handler(
    tool: CustomTool,
    llm_client: Any = None,
) -> Callable[[dict], Coroutine[Any, Any, str]]:
    """
    根据模板类型构建异步执行 handler。

    Args:
        tool: 自定义工具定义
        llm_client: LLM 客户端（prompt_tool 类型需要）

    Returns:
        async handler(params) -> str
    """
    template_type = tool.template_type
    config = tool.config

    if template_type == "api_call":
        return _build_api_handler(config)
    elif template_type == "text_template":
        return _build_template_handler(config)
    elif template_type == "data_lookup":
        return _build_lookup_handler(config)
    elif template_type == "prompt_tool":
        return _build_prompt_handler(config, llm_client)
    elif template_type == "workflow_shortcut":
        return _build_workflow_handler(config)
    else:
        async def _fallback(params: dict) -> str:
            return f"[未知工具类型: {template_type}]"
        return _fallback


# ── 各模板类型的执行器 ────────────────────────────────────

def _build_api_handler(config: dict) -> Callable:
    """API 调用工具执行器。"""
    url = config.get("url", "")
    method = config.get("method", "GET").upper()
    headers_str = config.get("headers", "")
    body_template = config.get("body_template", "")
    response_path = config.get("response_path", "")

    async def handler(params: dict) -> str:
        import httpx

        # 解析 headers
        headers = {}
        if headers_str:
            try:
                headers = json.loads(headers_str) if isinstance(headers_str, str) else headers_str
            except Exception:
                pass

        # 渲染 body 模板
        body = None
        if body_template:
            body_str = body_template
            for k, v in params.items():
                body_str = body_str.replace(f"{{{{{k}}}}}", str(v))
            try:
                body = json.loads(body_str)
            except Exception:
                body = body_str

        # 执行请求
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                if method == "POST":
                    resp = await client.post(url, json=body, headers=headers)
                else:
                    resp = await client.get(url, params=params, headers=headers)

                resp.raise_for_status()
                data = resp.json()

                # 按路径提取
                if response_path:
                    for key in response_path.split("."):
                        if isinstance(data, dict):
                            data = data.get(key, data)
                        elif isinstance(data, list) and key.isdigit():
                            data = data[int(key)]

                return json.dumps(data, ensure_ascii=False, indent=2) if not isinstance(data, str) else data

        except Exception as e:
            return f"[API 调用失败: {e}]"

    return handler


def _build_template_handler(config: dict) -> Callable:
    """文本模板工具执行器。"""
    template = config.get("template", "")

    async def handler(params: dict) -> str:
        result = template
        for k, v in params.items():
            result = result.replace(f"{{{{{k}}}}}", str(v))
        # 检查是否有未替换的变量
        remaining = re.findall(r'\{\{(\w+)\}\}', result)
        if remaining:
            result += f"\n\n[注意: 以下变量未提供值: {', '.join(remaining)}]"
        return result

    return handler


def _build_lookup_handler(config: dict) -> Callable:
    """数据查询工具执行器。"""
    data_source = config.get("data_source", "knowledge_base")
    file_path = config.get("file_path", "")
    description = config.get("description", "")

    async def handler(params: dict) -> str:
        query = params.get("query", params.get("input", ""))
        if not query:
            return "[请提供查询关键词]"

        if data_source == "csv_file" and file_path:
            return await _query_csv(file_path, query)
        elif data_source == "json_file" and file_path:
            return await _query_json(file_path, query)
        else:
            # 默认走知识库检索
            return f"[数据查询: {query}] (请通过知识库 RAG 检索)"

    return handler


def _build_prompt_handler(config: dict, llm_client: Any = None) -> Callable:
    """AI Prompt 工具执行器 — 调用 LLM 按指令执行。"""
    system_prompt = config.get("system_prompt", "")
    output_format = config.get("output_format", "")

    async def handler(params: dict) -> str:
        input_text = params.get("input", params.get("query", ""))
        if not input_text:
            return "[请提供输入内容]"

        if not llm_client:
            return "[LLM 客户端不可用，无法执行 Prompt 工具]"

        full_prompt = system_prompt
        if output_format:
            full_prompt += f"\n\n输出格式要求: {output_format}"

        try:
            response = await llm_client.chat(
                system=full_prompt,
                messages=[{"role": "user", "content": input_text}],
                max_tokens=2000,
            )
            return response.get("content", "") if isinstance(response, dict) else str(response)
        except Exception as e:
            return f"[Prompt 工具执行失败: {e}]"

    return handler


def _build_workflow_handler(config: dict) -> Callable:
    """工作流快捷工具执行器。"""
    workflow_id = config.get("workflow_id", "")
    default_params = config.get("default_params", {})

    async def handler(params: dict) -> str:
        if not workflow_id:
            return "[未配置关联工作流]"
        merged = {**default_params, **params}
        return json.dumps({
            "action": "trigger_workflow",
            "workflow_id": workflow_id,
            "params": merged,
        }, ensure_ascii=False)

    return handler


# ── 辅助函数 ──────────────────────────────────────────────

async def _query_csv(file_path: str, query: str) -> str:
    """简单 CSV 全文搜索。"""
    import csv
    from pathlib import Path

    path = Path(file_path)
    if not path.exists():
        return f"[CSV 文件不存在: {file_path}]"

    try:
        with open(path, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            matches = []
            for row in reader:
                row_text = " ".join(str(v) for v in row.values())
                if query.lower() in row_text.lower():
                    matches.append(dict(row))
                    if len(matches) >= 10:
                        break

            if not matches:
                return f"[未找到匹配 '{query}' 的记录]"
            return json.dumps(matches, ensure_ascii=False, indent=2)

    except Exception as e:
        return f"[CSV 查询失败: {e}]"


async def _query_json(file_path: str, query: str) -> str:
    """简单 JSON 全文搜索。"""
    from pathlib import Path

    path = Path(file_path)
    if not path.exists():
        return f"[JSON 文件不存在: {file_path}]"

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            matches = [
                item for item in data
                if query.lower() in json.dumps(item, ensure_ascii=False).lower()
            ][:10]
            return json.dumps(matches, ensure_ascii=False, indent=2) if matches else f"[未找到匹配 '{query}' 的记录]"
        else:
            return json.dumps(data, ensure_ascii=False, indent=2)

    except Exception as e:
        return f"[JSON 查询失败: {e}]"


def _build_params_schema(tool: CustomTool) -> dict:
    """根据模板类型生成 JSON Schema。"""
    t = tool.template_type

    if t == "api_call":
        return {
            "type": "object",
            "properties": {
                "input": {"type": "string", "description": "查询或请求内容"},
            },
            "required": ["input"],
        }
    elif t == "text_template":
        # 从 variables 字段解析参数
        variables = [v.strip() for v in tool.config.get("variables", "").split(",") if v.strip()]
        props = {}
        for var in variables:
            props[var] = {"type": "string", "description": f"模板变量: {var}"}
        return {
            "type": "object",
            "properties": props,
            "required": variables,
        }
    elif t == "data_lookup":
        return {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "查询关键词或条件"},
            },
            "required": ["query"],
        }
    elif t == "prompt_tool":
        return {
            "type": "object",
            "properties": {
                "input": {"type": "string", "description": "输入内容"},
            },
            "required": ["input"],
        }
    elif t == "workflow_shortcut":
        return {
            "type": "object",
            "properties": {
                "params": {"type": "object", "description": "工作流参数（可选）"},
            },
        }
    else:
        return {"type": "object", "properties": {"input": {"type": "string"}}}
