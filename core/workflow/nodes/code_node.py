"""
代码节点 — 执行自定义 Python 代码处理数据。

安全措施:
1. 受限 builtins — 禁止 open/exec/eval/__import__ 等危险函数
2. 代码静态检查 — 拦截 import/os/sys/subprocess 等危险模式
3. 执行超时 — 默认 30 秒，防止无限循环
4. 预注入安全模块 — json/math/re/datetime 等常用模块可直接使用
"""

from __future__ import annotations

import asyncio
import json
import math
import re as _re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, date, timedelta
from typing import Any

from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
)
from core.workflow.registry import NodeType

# 代码执行线程池（隔离主事件循环）
_code_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="code_node")

# 危险模式检测 — 拦截可能的沙箱逃逸
_DANGEROUS_PATTERNS = [
    r'\bimport\b',           # import 语句
    r'\b__import__\b',       # __import__ 调用
    r'\bopen\s*\(',          # 文件操作
    r'\bos\.\b',             # os 模块
    r'\bsys\.\b',            # sys 模块
    r'\bsubprocess\b',       # subprocess 模块
    r'\bshutil\b',           # shutil 模块
    r'\bpathlib\b',          # pathlib 模块
    r'\bglobals\s*\(',       # globals() 调用
    r'\blocals\s*\(',        # locals() 调用 — 可用于沙箱逃逸
    r'\b__\w+__\b',          # 双下划线属性（__class__, __subclasses__ 等）
    r'\beval\s*\(',          # eval 调用
    r'\bexec\s*\(',          # exec 调用
    r'\bcompile\s*\(',       # compile 调用
    r'\bbreakpoint\s*\(',    # debugger
    r'\bexit\s*\(',          # exit 调用
    r'\bquit\s*\(',          # quit 调用
]
_DANGEROUS_RE = _re.compile('|'.join(_DANGEROUS_PATTERNS))


def _check_code_safety(code: str) -> str | None:
    """静态检查代码安全性，返回错误消息或 None。"""
    # 去掉注释行再检查
    lines = []
    for line in code.splitlines():
        stripped = line.strip()
        if not stripped.startswith('#'):
            lines.append(stripped)
    clean_code = '\n'.join(lines)

    match = _DANGEROUS_RE.search(clean_code)
    if match:
        return f"Code contains forbidden pattern: '{match.group()}'"
    return None


class CodeNode(NodeType):
    description = NodeTypeDescription(
        name="code",
        display_name="Code",
        description="Run custom Python code to transform data",
        icon="Code",
        group="transform",
        color="#F56C6C",
        properties=[
            NodeProperty(
                name="mode",
                display_name="Mode",
                type=PropertyType.OPTIONS,
                default="transformItems",
                no_data_expression=True,
                options=[
                    PropertyOption("Transform Items", "transformItems",
                                   "Process each input item"),
                    PropertyOption("Run Once", "runOnce",
                                   "Run code once with all items"),
                ],
            ),
            NodeProperty(
                name="code",
                display_name="Code",
                type=PropertyType.CODE,
                default=(
                    '# Available variables:\n'
                    '#   items: list[dict] — input items\n'
                    '#   item: dict — current item (transform mode)\n'
                    '#   json, math, re, datetime — safe modules\n'
                    '#\n'
                    '# Return: list[dict] or dict\n'
                    '\n'
                    'return item\n'
                ),
                type_options=TypeOptions(
                    editor="code",
                    language="python",
                    rows=12,
                ),
            ),
            NodeProperty(
                name="timeout",
                display_name="Timeout (seconds)",
                type=PropertyType.NUMBER,
                default=30,
                type_options=TypeOptions(min_value=1, max_value=300),
                description="Maximum execution time in seconds",
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        params = node.parameters
        mode = params.get("mode", "transformItems")
        code = params.get("code", "return item")
        timeout = int(params.get("timeout", 30))

        # 1. 静态安全检查
        safety_error = _check_code_safety(code)
        if safety_error:
            raise ValueError(f"Code safety check failed: {safety_error}")

        # 2. 构建安全命名空间
        safe_builtins = {
            # 类型转换
            "len": len, "str": str, "int": int, "float": float, "bool": bool,
            "list": list, "dict": dict, "tuple": tuple, "set": set,
            "bytes": bytes, "bytearray": bytearray,
            # 迭代
            "range": range, "enumerate": enumerate, "zip": zip, "map": map, "filter": filter,
            # 排序/比较
            "sorted": sorted, "reversed": reversed,
            "min": min, "max": max, "sum": sum, "abs": abs, "round": round,
            # 类型检查
            "isinstance": isinstance, "type": type, "hasattr": hasattr, "getattr": getattr,
            # 字符串
            "chr": chr, "ord": ord,
            # 常量
            "True": True, "False": False, "None": None,
            # 静默输出
            "print": lambda *a, **k: None,
        }

        # 安全预注入模块
        safe_modules = {
            "json": json,
            "math": math,
            "re": _re,
            "datetime": datetime,
            "date": date,
            "timedelta": timedelta,
        }

        # 3. 在线程池中执行（避免阻塞事件循环）+ 超时
        try:
            if mode == "transformItems":
                result_items = await asyncio.wait_for(
                    asyncio.get_event_loop().run_in_executor(
                        _code_executor,
                        self._run_transform, code, inputs, safe_builtins, safe_modules,
                    ),
                    timeout=timeout,
                )
            else:
                result_items = await asyncio.wait_for(
                    asyncio.get_event_loop().run_in_executor(
                        _code_executor,
                        self._run_once, code, inputs, safe_builtins, safe_modules,
                    ),
                    timeout=timeout,
                )
            return NodeOutput(items=result_items)

        except asyncio.TimeoutError:
            raise TimeoutError(
                f"Code execution timed out after {timeout}s. "
                "Check for infinite loops or reduce data volume."
            )
        except Exception as e:
            raise RuntimeError(f"Code execution failed: {e}")

    @staticmethod
    def _run_transform(
        code: str,
        inputs: list[dict],
        safe_builtins: dict,
        safe_modules: dict,
    ) -> list[dict]:
        """在线程中执行 transformItems 模式。"""
        result_items: list[dict] = []
        for item in inputs:
            namespace: dict[str, Any] = {
                "__builtins__": safe_builtins,
                "item": dict(item),
                "items": inputs,
                **safe_modules,
            }
            wrapped = "def _transform():\n" + "\n".join(
                f"    {line}" for line in code.splitlines()
            ) + "\n_result = _transform()"
            exec(wrapped, namespace)  # noqa: S102
            result = namespace.get("_result", item)
            if isinstance(result, dict):
                result_items.append(result)
            elif isinstance(result, list):
                result_items.extend(r for r in result if isinstance(r, dict))
            elif result is not None:
                result_items.append({"value": result})
        return result_items

    @staticmethod
    def _run_once(
        code: str,
        inputs: list[dict],
        safe_builtins: dict,
        safe_modules: dict,
    ) -> list[dict]:
        """在线程中执行 runOnce 模式。"""
        namespace: dict[str, Any] = {
            "__builtins__": safe_builtins,
            "items": list(inputs),
            **safe_modules,
        }
        wrapped = "def _transform():\n" + "\n".join(
            f"    {line}" for line in code.splitlines()
        ) + "\n_result = _transform()"
        exec(wrapped, namespace)  # noqa: S102
        result = namespace.get("_result", inputs)
        if isinstance(result, list):
            return [r if isinstance(r, dict) else {"value": r} for r in result]
        elif isinstance(result, dict):
            return [result]
        else:
            return [{"value": result}]
