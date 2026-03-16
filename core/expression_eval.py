"""
AgentForge V4 — 安全的条件表达式求值器

用于 DAG 工作流中条件节点的 expression 求值。

设计原则:
- 只允许安全操作（比较、in、逻辑运算）
- 不允许函数调用、import、赋值等
- 变量从 Blackboard deliverables 中解析
- 支持嵌套属性访问（如 issue_classification.type）

支持的表达式语法:
- 比较: ==, !=, >, <, >=, <=
- 逻辑: and, or, not
- 包含: in, not in
- 字面量: 字符串('...' 或 "..."), 数字, True/False/None
- 列表: [a, b, c]
- 属性访问: obj.attr 或 obj['key']

示例:
  evaluate("severity == 'high'", {"severity": {"value": "high"}})  → True
  evaluate("amount > 5000", {"amount": {"value": 8000}})  → True
  evaluate("type in ['物流延迟', '货件丢失']", {"type": {"value": "物流延迟"}})  → True
"""

from __future__ import annotations

import ast
import logging
import operator
from typing import Any

logger = logging.getLogger(__name__)

# 允许的比较操作符
_SAFE_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.And: None,  # handled separately
    ast.Or: None,
}


def evaluate(expression: str, context: dict[str, Any]) -> bool:
    """
    安全地求值条件表达式。

    Args:
        expression: 条件表达式字符串
        context: Blackboard deliverables dict
                 格式: {key: {"value": ..., "author": ..., ...}} 或 {key: any_value}

    Returns:
        bool — 表达式求值结果

    Raises:
        ExpressionError — 不合法的表达式或求值失败
    """
    if not expression or not expression.strip():
        return True  # 空表达式 → 无条件通过

    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError as e:
        raise ExpressionError(f"表达式语法错误: {expression!r}") from e

    # 安全检查
    _validate_ast(tree)

    try:
        result = _eval_node(tree.body, context)
        return bool(result)
    except ExpressionError:
        raise
    except Exception as e:
        raise ExpressionError(f"表达式求值失败: {expression!r} — {e}") from e


class ExpressionError(Exception):
    """表达式求值异常。"""
    pass


# ── AST 安全校验 ──────────────────────────────────────────

_ALLOWED_NODE_TYPES = (
    ast.Expression, ast.BoolOp, ast.Compare, ast.UnaryOp,
    ast.Name, ast.Constant, ast.Attribute, ast.Subscript,
    ast.List, ast.Tuple, ast.And, ast.Or, ast.Not,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
    ast.In, ast.NotIn, ast.Index, ast.Load,
    ast.BinOp, ast.Add, ast.Sub, ast.Mult,  # 允许基本算术
)


def _validate_ast(tree: ast.AST) -> None:
    """遍历 AST 检查所有节点类型都在白名单内。"""
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODE_TYPES):
            raise ExpressionError(
                f"不允许的表达式元素: {type(node).__name__}（禁止函数调用、赋值等）"
            )


# ── AST 节点求值 ──────────────────────────────────────────


def _eval_node(node: ast.AST, ctx: dict) -> Any:
    """递归求值 AST 节点。"""

    # 常量: 42, "hello", True, None
    if isinstance(node, ast.Constant):
        return node.value

    # 变量名: severity, amount
    if isinstance(node, ast.Name):
        return _resolve_var(node.id, ctx)

    # 属性访问: issue_classification.type
    if isinstance(node, ast.Attribute):
        obj = _eval_node(node.value, ctx)
        if isinstance(obj, dict):
            return obj.get(node.attr)
        return getattr(obj, node.attr, None)

    # 下标访问: obj["key"]
    if isinstance(node, ast.Subscript):
        obj = _eval_node(node.value, ctx)
        # Python 3.9+: node.slice 直接是值节点
        slc = node.slice
        if isinstance(slc, ast.Index):  # Python 3.8 compat
            slc = slc.value
        key = _eval_node(slc, ctx)
        if isinstance(obj, dict):
            return obj.get(key)
        if isinstance(obj, (list, tuple)):
            return obj[key]
        return None

    # 列表: [a, b, c]
    if isinstance(node, ast.List):
        return [_eval_node(e, ctx) for e in node.elts]

    # 元组: (a, b)
    if isinstance(node, ast.Tuple):
        return tuple(_eval_node(e, ctx) for e in node.elts)

    # 比较: a == b, a > b, a in [x, y]
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, ctx)
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval_node(comparator, ctx)
            op_func = _SAFE_OPS.get(type(op))
            if op_func is None:
                raise ExpressionError(f"不支持的比较操作: {type(op).__name__}")
            if not op_func(left, right):
                return False
            left = right
        return True

    # 布尔运算: a and b, a or b
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_eval_node(v, ctx) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(_eval_node(v, ctx) for v in node.values)

    # 一元运算: not x
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.Not):
            return not _eval_node(node.operand, ctx)
        raise ExpressionError(f"不支持的一元操作: {type(node.op).__name__}")

    # 基本算术: a + b, a - b, a * b
    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, ctx)
        right = _eval_node(node.right, ctx)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        raise ExpressionError(f"不支持的算术操作: {type(node.op).__name__}")

    raise ExpressionError(f"无法求值的节点类型: {type(node).__name__}")


# ── 变量解析 ──────────────────────────────────────────────


def _resolve_var(name: str, ctx: dict) -> Any:
    """
    从 context 中解析变量。

    Blackboard deliverables 格式为 {key: {"value": ..., "author": ...}}
    自动展开 value 字段以简化表达式。

    示例:
      context = {"severity": {"value": "high", "author": "cs"}}
      _resolve_var("severity") → "high"  (自动取 value)

    如果 value 本身是字符串形式的 dict/JSON，尝试解析为 dict。
    """
    if name not in ctx:
        # 尝试 True/False/None 字面量
        if name == "True":
            return True
        if name == "False":
            return False
        if name == "None":
            return None
        return None  # 不存在的变量返回 None

    entry = ctx[name]

    # 如果是 Blackboard deliverable 格式，自动展开 value
    if isinstance(entry, dict) and "value" in entry:
        val = entry["value"]
        # value 可能是 JSON/dict 字符串
        if isinstance(val, str):
            val_stripped = val.strip()
            if val_stripped.startswith("{") or val_stripped.startswith("["):
                try:
                    import json
                    return json.loads(val_stripped)
                except (json.JSONDecodeError, ValueError):
                    pass
        return val

    return entry
