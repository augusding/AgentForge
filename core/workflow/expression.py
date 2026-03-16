"""
表达式引擎 — 解析和执行 {{ }} 模板表达式。

支持:
- {{ $input.item.fieldName }} — 访问输入数据字段
- {{ $node["nodeName"].output.fieldName }} — 访问其他节点输出
- {{ $vars.myVar }} — 工作流变量
- {{ $parameter.paramName }} — 当前节点参数值
- 简单 Python 表达式: {{ len($input.items) > 0 }}
- 字符串拼接: {{ "prefix_" + $input.item.name }}
"""

from __future__ import annotations

import re
from typing import Any

_EXPR_PATTERN = re.compile(r"\{\{(.+?)\}\}", re.DOTALL)


class ExpressionContext:
    """表达式求值上下文。"""

    def __init__(
        self,
        input_items: list[dict[str, Any]] | None = None,
        current_item: dict[str, Any] | None = None,
        node_outputs: dict[str, list[dict[str, Any]]] | None = None,
        parameters: dict[str, Any] | None = None,
        variables: dict[str, Any] | None = None,
    ):
        self.input_items = input_items or []
        self.current_item = current_item or {}
        self.node_outputs = node_outputs or {}
        self.parameters = parameters or {}
        self.variables = variables or {}

    def _build_namespace(self) -> dict[str, Any]:
        """构建表达式命名空间。"""

        class InputProxy:
            def __init__(self, items, current):
                self.items = items
                self.item = _DictProxy(current)

        class NodeOutputProxy:
            def __init__(self, outputs):
                self._outputs = outputs

            def __getitem__(self, name):
                items = self._outputs.get(name, [])
                first = items[0] if items else {}
                return _DictProxy({
                    "items": items,
                    "item": first,
                    # .json 是 n8n 约定的字段访问入口，指向第一条 item 的数据
                    "json": first,
                    # .output 兼容旧写法
                    "output": first,
                })

        return {
            "$input": InputProxy(self.input_items, self.current_item),
            "$node": NodeOutputProxy(self.node_outputs),
            "$vars": _DictProxy(self.variables),
            "$parameter": _DictProxy(self.parameters),
            # 内置函数
            "len": len,
            "str": str,
            "int": int,
            "float": float,
            "bool": bool,
            "abs": abs,
            "min": min,
            "max": max,
            "round": round,
        }


class _DictProxy:
    """让 dict 支持 .key 访问语法。"""

    def __init__(self, data: dict):
        self._data = data

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            return super().__getattribute__(name)
        value = self._data.get(name)
        if isinstance(value, dict):
            return _DictProxy(value)
        return value

    def __getitem__(self, key: str) -> Any:
        value = self._data.get(key)
        if isinstance(value, dict):
            return _DictProxy(value)
        return value

    def __repr__(self) -> str:
        return repr(self._data)

    def __str__(self) -> str:
        return str(self._data)

    def __bool__(self) -> bool:
        return bool(self._data)


def resolve_expression(template: str, ctx: ExpressionContext) -> Any:
    """
    解析模板字符串中的 {{ }} 表达式。

    如果整个字符串就是一个表达式（如 "{{ $input.item.name }}"），返回原始类型。
    如果包含多个表达式混合文本，返回拼接后的字符串。
    """
    if not isinstance(template, str):
        return template

    matches = list(_EXPR_PATTERN.finditer(template))
    if not matches:
        return template

    # 单一完整表达式 → 返回原始类型
    if len(matches) == 1 and matches[0].group(0) == template.strip():
        return _eval_single(matches[0].group(1).strip(), ctx)

    # 混合文本 → 字符串替换
    def replacer(m: re.Match) -> str:
        result = _eval_single(m.group(1).strip(), ctx)
        return str(result) if result is not None else ""

    return _EXPR_PATTERN.sub(replacer, template)


def resolve_parameters(params: dict[str, Any], ctx: ExpressionContext) -> dict[str, Any]:
    """递归解析参数字典中所有 {{ }} 表达式。"""
    resolved = {}
    for key, value in params.items():
        if isinstance(value, str):
            resolved[key] = resolve_expression(value, ctx)
        elif isinstance(value, dict):
            resolved[key] = resolve_parameters(value, ctx)
        elif isinstance(value, list):
            resolved[key] = [
                resolve_expression(v, ctx) if isinstance(v, str)
                else resolve_parameters(v, ctx) if isinstance(v, dict)
                else v
                for v in value
            ]
        else:
            resolved[key] = value
    return resolved


def _eval_single(expr: str, ctx: ExpressionContext) -> Any:
    """安全求值单个表达式。"""
    namespace = ctx._build_namespace()
    try:
        return eval(expr, {"__builtins__": {}}, namespace)
    except Exception:
        # 求值失败返回原始表达式文本
        return f"{{{{{expr}}}}}"
