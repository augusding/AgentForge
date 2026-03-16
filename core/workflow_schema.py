"""
AgentForge V4 — WorkflowSchema: 工作流 Schema 解析器

职责:
- 解析 V2 工作流 YAML（nodes + skill + DAG）
- 兼容解析 V1 工作流 YAML（steps + agent + linear）并自动升级为 V2
- 提供 YAML ↔ WorkflowV2 双向转换
- 校验工作流合法性

V1 → V2 自动升级规则:
- steps → nodes
- agent → agent（保留，skill 优先）
- input_from → depends_on（output_key 映射为 step_id）
- type: "parallel" → 保留 depends_on 但不再额外标记
- type: "gate" → type: "approval"
- condition → 拆分为独立 condition 节点 + 后续 task 节点
"""

from __future__ import annotations

import logging
from typing import Any

from core.models import (
    WorkflowConfig,
    WorkflowNode,
    WorkflowTrigger,
    WorkflowV2,
)

logger = logging.getLogger(__name__)


def parse_workflow(raw: dict) -> WorkflowV2:
    """
    解析 YAML dict 为 WorkflowV2。

    自动检测版本:
    - 有 "nodes" key → V2 原生格式
    - 有 "steps" key → V1 格式，自动升级
    """
    if "nodes" in raw:
        return _parse_v2(raw)
    if "steps" in raw:
        return _upgrade_v1_to_v2(raw)

    # 空工作流
    return WorkflowV2(
        name=raw.get("name", "unnamed"),
        description=raw.get("description", ""),
    )


def workflow_to_dict(wf: WorkflowV2) -> dict:
    """将 WorkflowV2 序列化为可写入 YAML 的 dict。"""
    result: dict[str, Any] = {
        "name": wf.name,
        "version": wf.version,
        "description": wf.description,
    }

    # trigger
    if wf.trigger.keywords or wf.trigger.semantic:
        trigger_d: dict[str, Any] = {}
        if wf.trigger.keywords:
            trigger_d["keywords"] = wf.trigger.keywords
        if wf.trigger.semantic:
            trigger_d["semantic"] = wf.trigger.semantic
        if wf.trigger.priority:
            trigger_d["priority"] = wf.trigger.priority
        result["trigger"] = trigger_d

    # parameters
    if wf.parameters:
        result["parameters"] = wf.parameters

    # nodes
    result["nodes"] = [_node_to_dict(n) for n in wf.nodes]

    # metadata
    if wf.metadata:
        result["metadata"] = wf.metadata

    return result


def to_v1_compat(wf: WorkflowV2) -> WorkflowConfig:
    """将 WorkflowV2 降级为 V1 WorkflowConfig（用于旧代码兼容）。"""
    steps: list[dict] = []
    for node in wf.nodes:
        if node.type in ("task", "approval"):
            step: dict[str, Any] = {
                "id": node.id,
                "agent": node.agent or "unknown",
                "instruction": node.instruction,
                "output": node.output,
                "type": "gate" if node.type == "approval" else "serial",
            }
            if node.depends_on:
                step["input_from"] = node.depends_on
            steps.append(step)

    trigger_str = ""
    if wf.trigger.keywords:
        trigger_str = wf.trigger.keywords[0]
    elif wf.trigger.semantic:
        trigger_str = wf.trigger.semantic

    return WorkflowConfig(
        name=wf.name,
        trigger=trigger_str,
        steps=steps,
    )


# ── V2 原生解析 ──────────────────────────────────────────


def _parse_v2(raw: dict) -> WorkflowV2:
    """解析 V2 原生格式。"""
    # trigger
    trigger_raw = raw.get("trigger", {})
    if isinstance(trigger_raw, str):
        trigger = WorkflowTrigger(keywords=[trigger_raw])
    elif isinstance(trigger_raw, dict):
        trigger = WorkflowTrigger(
            keywords=trigger_raw.get("keywords", []),
            semantic=trigger_raw.get("semantic", ""),
            priority=trigger_raw.get("priority", 0),
        )
    else:
        trigger = WorkflowTrigger()

    # nodes
    nodes: list[WorkflowNode] = []
    for n_raw in raw.get("nodes", []):
        nodes.append(_parse_node(n_raw))

    wf = WorkflowV2(
        name=raw.get("name", "unnamed"),
        description=raw.get("description", ""),
        version=raw.get("version", "1.0"),
        trigger=trigger,
        parameters=raw.get("parameters", []),
        nodes=nodes,
        metadata=raw.get("metadata", {}),
    )

    # 校验
    errors = wf.validate()
    if errors:
        logger.warning("工作流 '%s' 校验问题: %s", wf.name, "; ".join(errors))

    return wf


def _parse_node(raw: dict) -> WorkflowNode:
    """解析单个节点。"""
    depends = raw.get("depends_on", [])
    if isinstance(depends, str):
        depends = [depends]

    on_true = raw.get("on_true", "")
    on_false = raw.get("on_false", "")

    # loop_body
    loop_body = raw.get("loop_body", [])
    if isinstance(loop_body, str):
        loop_body = [loop_body]

    return WorkflowNode(
        id=raw.get("id", ""),
        type=raw.get("type", "task"),
        skill=raw.get("skill", ""),
        agent=raw.get("agent", ""),
        instruction=raw.get("instruction", ""),
        output=raw.get("output", ""),
        depends_on=depends,
        max_retries=raw.get("max_retries", 2),
        expression=raw.get("expression", ""),
        on_true=on_true,
        on_false=on_false,
        workflow_ref=raw.get("workflow_ref", ""),
        params_map=raw.get("params_map", {}),
        input_schema=raw.get("input_schema", []),
        input_prompt=raw.get("input_prompt", ""),
        loop_body=loop_body,
        max_iterations=raw.get("max_iterations", 0),
        metadata=raw.get("metadata", {}),
    )


# ── V1 → V2 升级 ─────────────────────────────────────────


def _upgrade_v1_to_v2(raw: dict) -> WorkflowV2:
    """
    将 V1 格式自动升级为 V2。

    升级策略:
    1. steps → nodes
    2. agent → agent（保留）
    3. input_from → depends_on（output_key 映射为产出该 key 的 step_id）
    4. type: "gate" → type: "approval"
    5. type: "parallel" → 同一组 parallel 节点只依赖各自的 input_from
    6. condition 字符串 → 保留在 task 节点 metadata 中（不拆分为独立条件节点，
       因为 V1 的 condition 语义是"该步骤的执行条件"而非"分支选择"）
    """
    v1_steps = raw.get("steps", [])

    # 构建 output_key → step_id 映射
    output_to_step: dict[str, str] = {}
    for step in v1_steps:
        out = step.get("output", "")
        sid = step.get("id", "")
        if out and sid:
            output_to_step[out] = sid

    # 转换节点
    nodes: list[WorkflowNode] = []
    for i, step in enumerate(v1_steps):
        step_id = step.get("id", f"step-{i + 1:03d}")
        step_type = step.get("type", "serial")
        condition = step.get("condition", "")

        # 映射 input_from (output_key) → depends_on (step_id)
        input_from = step.get("input_from", [])
        if isinstance(input_from, str):
            input_from = [input_from]
        depends_on = []
        for ref in input_from:
            if ref in output_to_step:
                depends_on.append(output_to_step[ref])
            else:
                depends_on.append(ref)  # 可能已经是 step_id

        # 节点类型映射
        node_type = "task"
        if step_type == "gate":
            node_type = "approval"

        node = WorkflowNode(
            id=step_id,
            type=node_type,
            agent=step.get("agent", ""),
            instruction=step.get("instruction", ""),
            output=step.get("output", ""),
            depends_on=depends_on,
        )

        # V1 condition 保存在 metadata 中，DAG 引擎可用作执行前置条件
        if condition:
            node.metadata["v1_condition"] = condition

        nodes.append(node)

    # trigger
    trigger_str = raw.get("trigger", "")
    trigger = WorkflowTrigger(
        keywords=[trigger_str] if trigger_str else [],
        semantic=raw.get("description", ""),
    )

    wf = WorkflowV2(
        name=raw.get("name", "unnamed"),
        description=raw.get("description", ""),
        version="1.0",
        trigger=trigger,
        nodes=nodes,
        metadata={"upgraded_from": "v1"},
    )

    errors = wf.validate()
    if errors:
        logger.warning("V1→V2 升级后校验问题 '%s': %s", wf.name, "; ".join(errors))

    return wf


# ── 节点序列化 ────────────────────────────────────────────


def _node_to_dict(node: WorkflowNode) -> dict:
    """将 WorkflowNode 序列化为 dict。"""
    d: dict[str, Any] = {"id": node.id}

    if node.type != "task":
        d["type"] = node.type

    # task / approval 字段
    if node.type in ("task", "approval"):
        if node.skill:
            d["skill"] = node.skill
        if node.agent:
            d["agent"] = node.agent
        if node.instruction:
            d["instruction"] = node.instruction
        if node.output:
            d["output"] = node.output
        if node.depends_on:
            d["depends_on"] = node.depends_on
        if node.max_retries != 2:
            d["max_retries"] = node.max_retries

    # condition 字段
    if node.type == "condition":
        d["expression"] = node.expression
        if node.depends_on:
            d["depends_on"] = node.depends_on
        if node.on_true:
            d["on_true"] = node.on_true
        if node.on_false:
            d["on_false"] = node.on_false

    # sub_workflow 字段
    if node.type == "sub_workflow":
        d["workflow_ref"] = node.workflow_ref
        if node.depends_on:
            d["depends_on"] = node.depends_on
        if node.params_map:
            d["params_map"] = node.params_map

    # human_input 字段
    if node.type == "human_input":
        if node.input_schema:
            d["input_schema"] = node.input_schema
        if node.input_prompt:
            d["input_prompt"] = node.input_prompt
        if node.output:
            d["output"] = node.output
        if node.depends_on:
            d["depends_on"] = node.depends_on

    # loop 字段
    if node.type == "loop":
        if node.expression:
            d["expression"] = node.expression
        if node.loop_body:
            d["loop_body"] = node.loop_body
        if node.depends_on:
            d["depends_on"] = node.depends_on
        if node.output:
            d["output"] = node.output

    # 通用
    if node.max_iterations > 0:
        d["max_iterations"] = node.max_iterations
    if node.metadata:
        d["metadata"] = node.metadata

    return d
