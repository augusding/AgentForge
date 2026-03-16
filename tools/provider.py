"""
AgentForge V3 — 工具供给器

四级工具供给链:
  Level 1: 内置工具 (builtin)
  Level 2: 官方工具 (official)
  Level 2.5: MCP 外部工具
  Level 3: 组合现有工具 (composer)
  Level 4: 动态创造 (creator)
"""

from __future__ import annotations

import json as _json
import logging
from typing import TYPE_CHECKING, Any, Callable

from core.models import ForgeConfig, ToolDefinition
from tools.composer import ToolComposer, ComposedTool
from tools.creator import ToolCreator, DynamicTool
from tools.evolution import ToolEvolution
from tools.mcp_bridge import MCPBridge, MCPTool
from tools.registry import ToolRegistry
from tools.sandbox import Sandbox
from tools.tool_injector import ToolInjector
from guardrails.risk_grader import OperationRiskGrader, OperationLogger

if TYPE_CHECKING:
    from core.llm import ResilientLLMClient

logger = logging.getLogger(__name__)

# ── V7: 通用办公工具集 — 所有岗位默认可用 ──────────────────────
# 覆盖常见办公场景：文档处理、数据分析、信息检索、基础计算
UNIVERSAL_TOOLS: frozenset[str] = frozenset([
    # 文档处理
    "word_processor",       # Word 文档
    "excel_processor",      # Excel 表格
    "ppt_processor",        # PPT 演示
    "pdf_processor",        # PDF 处理
    "csv_processor",        # CSV 数据
    # 基础工具
    "calculator",           # 计算器
    "datetime",             # 日期时间
    "text_processor",       # 文本处理
    "json_parser",          # JSON 解析
    # 信息获取
    "web_search",           # 网络搜索
    "web_scraper",          # 网页抓取
    "http_request",         # HTTP 请求
    # 数据分析
    "data_analysis",        # 数据统计分析
    "sql_query",            # SQL 数据库查询（只读）
    "chart_generator",      # 图表生成（ECharts）
    # 文件管理
    "file_ops",             # 文件操作
    "archive_tool",         # 压缩/解压
    # 图像
    "image_processor",      # 图片处理
    "qrcode_tool",          # 二维码生成
])


class ToolProvider:
    """
    四级工具供给器。

    用法:
        provider = ToolProvider(forge_config, llm_client=llm)
        provider.init()
        tool = await provider.resolve("搜索网页", agent_id="analyst")
        result = await provider.execute(tool, {"query": "xxx"})
    """

    def __init__(
        self,
        forge_config: ForgeConfig,
        llm_client: "ResilientLLMClient | None" = None,
    ):
        self.config = forge_config
        self.llm = llm_client

        # 子组件
        self.registry = ToolRegistry()
        self.sandbox = Sandbox(
            timeout=forge_config.tools.get("dynamic_creation", {}).get("max_execution_time", 10),
        )
        self.evolution = ToolEvolution()
        self.composer = ToolComposer(llm_client=llm_client)
        self.creator = ToolCreator(
            llm_client=llm_client,
            sandbox=self.sandbox,
            max_code_lines=forge_config.tools.get("dynamic_creation", {}).get("max_code_lines", 50),
        )

        mcp_cfg = forge_config.tools.get("mcp", {})
        self.mcp_bridge = MCPBridge(
            servers=mcp_cfg.get("servers", []),
            enabled=mcp_cfg.get("enabled", False),
        )

        # 智能工具注入
        self.tool_injector = ToolInjector(
            mcp_bridge=self.mcp_bridge,
            db_path=forge_config.memory.get("db_path", "data/memories.db"),
        )

        # 动态创造控制
        dc_cfg = forge_config.tools.get("dynamic_creation", {})
        self.dynamic_enabled = dc_cfg.get("enabled", False)
        self.dynamic_allowed_agents = set(dc_cfg.get("allowed_agents", []))

        # V3.2: 操作风险分级
        self.risk_grader = OperationRiskGrader()
        self.op_logger = OperationLogger(
            db_path=forge_config.memory.get("db_path", "data/memories.db"),
        )
        risk_cfg = forge_config.guardrails.get("operation_risk", {})
        self.risk_enabled = risk_cfg.get("enabled", True)

        self._initialized = False

    def init(self) -> None:
        """注册内置工具 + 元工具。"""
        if self._initialized:
            return
        self.registry.register_builtins()
        self._register_meta_tool()
        self._initialized = True

    # ── 元工具：四级供给链入口 ─────────────────────────────────

    def _register_meta_tool(self) -> None:
        """
        注册 request_capability 元工具。

        这是四级工具供给链的唯一入口。
        LLM 只能调用已注册的工具，因此需要一个 "元工具" 让 LLM
        可以描述它需要但列表中没有的能力，由系统在后台完成发现/组合/创造。
        """
        provider = self  # 闭包捕获

        meta_def = ToolDefinition(
            name="request_capability",
            description=(
                "当你需要完成一项任务但当前工具列表中没有合适的工具时，调用此工具。"
                "系统会尝试三种方式满足你的需求：1) MCP外部服务发现；"
                "2) 将现有工具组合成新工具；3) 动态生成代码创造新工具。"
                "示例：生成PDF、发送飞书消息、图片格式转换、数据可视化等。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "capability": {
                        "type": "string",
                        "description": "用自然语言描述你需要的能力，例如 '将HTML表格数据生成PDF文件'",
                    },
                    "params": {
                        "type": "object",
                        "description": "传给目标工具的参数（键值对），根据能力的需要自行构造",
                        "additionalProperties": True,
                    },
                },
                "required": ["capability"],
            },
            level="builtin",
            risk_level="medium",
        )

        async def _handler(params: dict) -> str:
            capability = params.get("capability", "")
            tool_params = params.get("params", {})

            if not capability:
                return "错误: 请描述你需要的能力"

            logger.info("元工具 request_capability: capability='%s'", capability[:80])

            # 四级解析
            try:
                import asyncio as _aio
                tool_def = await _aio.wait_for(
                    provider.resolve(capability),
                    timeout=30.0,
                )
            except Exception as e:
                logger.warning("元工具解析异常: %s", e)
                tool_def = None

            if not tool_def:
                return (
                    f"无法找到或创造能力: '{capability}'。"
                    "建议: 1) 换一种更具体的描述重试；"
                    "2) 尝试拆解为多个小步骤，用现有工具逐步完成。"
                )

            # 执行已解析的工具
            logger.info(
                "元工具解析成功: '%s' -> tool=%s (level=%s)",
                capability[:40], tool_def.name, tool_def.level,
            )
            result = await provider.execute(tool_def, tool_params)
            return result

        self.registry.register(meta_def, handler=_handler)
        logger.info("元工具 request_capability 已注册")

    # ── 四级解析 ────────────────────────────────────────────

    async def resolve(
        self,
        need: str,
        agent_id: str = "",
    ) -> ToolDefinition | None:
        """
        四级工具解析。

        按优先级依次尝试:
        1. 精确匹配 + 权限检查
        2. 语义搜索 (builtin + official)
        3. MCP 发现
        4. 工具组合
        5. 动态创造

        Args:
            need: 工具需求（名称或描述）
            agent_id: 请求者 Agent ID

        Returns:
            ToolDefinition 或 None
        """
        if not self._initialized:
            self.init()

        # Level 1: 精确匹配
        tool = self.registry.exact_match(need)
        if tool and self._agent_can_use(tool, agent_id):
            logger.debug("Level 1 精确匹配: %s", tool.name)
            return tool

        # Level 2: 语义搜索
        candidates = self.registry.semantic_search(need, top_k=3)
        for t in candidates:
            if self._agent_can_use(t, agent_id):
                logger.debug("Level 2 语义匹配: %s (need='%s')", t.name, need[:30])
                return t

        # Level 2.5: MCP 发现
        mcp_tool = await self.mcp_bridge.discover(need)
        if mcp_tool:
            # 将 MCP 工具转为 ToolDefinition
            tool_def = ToolDefinition(
                name=mcp_tool.name,
                description=mcp_tool.description,
                parameters=mcp_tool.parameters,
                level="official",
                handler=f"mcp:{mcp_tool.server}",
            )
            logger.info("Level 2.5 MCP 发现: %s", mcp_tool.name)
            return tool_def

        # Level 3: 工具组合
        available = self.registry.get_for_agent(agent_id) if agent_id else self.registry.all()
        composed = await self.composer.try_compose(need, available)
        if composed:
            handler = self._make_composed_handler(composed)
            tool_def = ToolDefinition(
                name=composed.name,
                description=composed.description,
                level="trial",
                handler="composed",
            )
            self.registry.register(tool_def, handler=handler)
            logger.info("Level 3 工具组合: %s (tools=%s)", composed.name, composed.source_tools)
            return tool_def

        # Level 4: 动态创造
        if self.dynamic_enabled and (not agent_id or agent_id in self.dynamic_allowed_agents):
            dynamic = await self.creator.create(need)
            if dynamic and dynamic.test_passed:
                handler = self._make_dynamic_handler(dynamic)
                self.registry.register(dynamic.definition, handler=handler)
                logger.info("Level 4 动态创造: %s", dynamic.definition.name)
                return dynamic.definition

        logger.info("工具解析失败: need='%s' agent=%s", need[:40], agent_id)
        return None

    # ── 执行 ────────────────────────────────────────────────

    async def execute(
        self,
        tool: ToolDefinition,
        params: dict,
        agent_id: str = "",
        agent_permission_level: int = 1,
        mission_id: str = "",
    ) -> str:
        """
        执行工具（带 V3.2 风险评估）。

        Args:
            tool: 工具定义
            params: 参数
            agent_id: 调用者 Agent ID（V3.2 风险评估用）
            agent_permission_level: Agent 权限等级 (V3.2)
            mission_id: 当前 Mission ID (V3.2)

        Returns:
            执行结果文本
        """
        tool_name = tool.name

        # V3.2: 风险评估
        if self.risk_enabled:
            assessment = self.risk_grader.assess(tool_name, params, agent_permission_level)

            # Level 4: 禁止 — 直接拒绝
            if assessment.level == 4:
                await self.op_logger.log(
                    agent_id, tool_name, params, assessment, "BLOCKED", mission_id,
                )
                logger.warning(
                    "操作被禁止: agent=%s tool=%s reason=%s",
                    agent_id, tool_name, assessment.reason,
                )
                return f"[操作被禁止: {assessment.reason}]"

            # Level 3: 高风险需审批（当前版本记录日志并警告，后续接入审批流）
            if assessment.requires_approval:
                await self.op_logger.log(
                    agent_id, tool_name, params, assessment, "NEEDS_APPROVAL", mission_id,
                )
                logger.warning(
                    "高风险操作需审批: agent=%s tool=%s reason=%s",
                    agent_id, tool_name, assessment.reason,
                )
                # 暂时允许执行但记录（完整审批流后续迭代）
                # return f"[操作需审批: {assessment.reason}]"

            # Level 1/2: 记录日志
            if assessment.requires_logging:
                await self.op_logger.log(
                    agent_id, tool_name, params, assessment, "EXECUTING", mission_id,
                )

        try:
            # 查找处理函数
            handler = self.registry.get_handler(tool_name)

            if handler:
                result = await handler(params)
                self.evolution.record_usage(tool_name, success=True)
                self._check_auto_promote(tool_name)

                # V3.2: 记录完成日志
                if self.risk_enabled and assessment.requires_logging:
                    await self.op_logger.log(
                        agent_id, tool_name, params, assessment, "COMPLETED",
                        mission_id, str(result)[:200],
                    )

                return str(result)

            # MCP 工具
            if tool.handler and tool.handler.startswith("mcp:"):
                mcp_tool = self.mcp_bridge._discovered.get(tool_name)
                if mcp_tool:
                    result = await self.mcp_bridge.call(mcp_tool, params)
                    self.evolution.record_usage(tool_name, success=True)
                    self._check_auto_promote(tool_name)
                    # 记录亲和关系
                    await self.tool_injector.record_usage(
                        agent_id, tool_name, success=True, tool_source="mcp",
                    )
                    return result

            # 无 handler
            self.evolution.record_usage(tool_name, success=False)
            return f"[工具 {tool_name} 无可执行的 handler]"

        except Exception as e:
            self.evolution.record_usage(tool_name, success=False)
            # MCP 工具失败也记录亲和
            if tool.handler and tool.handler.startswith("mcp:"):
                await self.tool_injector.record_usage(
                    agent_id, tool_name, success=False, tool_source="mcp",
                )
            logger.error("工具执行失败: name=%s error=%s", tool_name, e)
            return f"[工具执行错误: {e}]"

    # ── 辅助 ────────────────────────────────────────────────

    @staticmethod
    def _agent_can_use(tool: ToolDefinition, agent_id: str) -> bool:
        """检查 Agent 是否有权使用工具。"""
        if not agent_id:
            return True
        if tool.allowed_agents is None:
            return True
        return agent_id in tool.allowed_agents

    def _check_auto_promote(self, tool_name: str) -> None:
        """检查并自动晋升工具。"""
        can_promote, target = self.evolution.check_promotion(tool_name)
        if can_promote:
            self.evolution.promote(tool_name, target)
            # 更新 registry 中的 level
            tool = self.registry.exact_match(tool_name)
            if tool:
                tool.level = target

    # ── 异步生命周期 ─────────────────────────────────────────

    async def init_async(self) -> None:
        """异步初始化：注册内置工具 + 连接 MCP 服务器。"""
        self.init()
        # 设置 MCP 工具发现回调 → 注册到 registry
        self.mcp_bridge._on_tools_discovered = self._register_mcp_tools
        await self.mcp_bridge.connect()

    def _register_mcp_tools(self, discovered: dict[str, MCPTool]) -> None:
        """将 MCP 发现的工具注册到 registry（level='mcp'）。"""
        count = 0
        for mcp_tool in discovered.values():
            # 避免覆盖已有的 builtin/official 工具
            existing = self.registry.exact_match(mcp_tool.name)
            if existing and existing.level != "mcp":
                continue
            tool_def = ToolDefinition(
                name=mcp_tool.name,
                description=mcp_tool.description,
                parameters=mcp_tool.parameters,
                level="mcp",
                handler=f"mcp:{mcp_tool.server}",
            )
            self.registry.register(tool_def)
            count += 1
        if count:
            logger.info("MCP 工具注册完成: %d 个", count)

    async def shutdown(self) -> None:
        """关闭 MCP 连接等异步资源。"""
        await self.mcp_bridge.disconnect()

    # ── Handler 工厂 ─────────────────────────────────────────

    def _make_composed_handler(self, composed: ComposedTool) -> Callable:
        """
        构建组合工具的 async handler。

        按顺序执行 composed.steps 中的每个子工具，
        将上一步结果注入下一步的参数上下文。
        """
        registry = self.registry

        async def _handler(params: dict) -> str:
            results: list[str] = []
            step_context = dict(params)  # 可变副本，逐步累积

            for i, step in enumerate(composed.steps):
                tool_name = step.get("tool")
                purpose = step.get("purpose", "")

                sub_handler = registry.get_handler(tool_name)
                if not sub_handler:
                    results.append(f"步骤{i+1} 失败: 工具 '{tool_name}' 无 handler")
                    break

                try:
                    result = await sub_handler(step_context)
                    result_str = str(result)
                    results.append(f"步骤{i+1} ({purpose}): {result_str[:500]}")
                    # 上一步输出注入下一步上下文
                    step_context["_prev_result"] = result_str
                    step_context["_prev_tool"] = tool_name
                except Exception as e:
                    results.append(f"步骤{i+1} 执行异常: {e}")
                    break

            return "\n".join(results)

        return _handler

    def _make_dynamic_handler(self, dynamic: DynamicTool) -> Callable:
        """
        构建动态工具的 async handler。

        在 Sandbox 子进程中执行 LLM 生成的代码，保持安全隔离。
        """
        code = dynamic.code
        func_name = dynamic.definition.name
        sandbox = self.sandbox

        async def _handler(params: dict) -> str:
            # 构建完整执行脚本：原始函数 + 调用入口
            exec_code = (
                code + "\n\n"
                "import asyncio, json\n"
                f"_params = json.loads({_json.dumps(_json.dumps(params))})\n"
                f"_result = asyncio.run({func_name}(_params))\n"
                "print(_result)\n"
            )
            result = await sandbox.execute(exec_code)
            if result.success:
                return result.output.strip()
            else:
                return f"[动态工具执行失败: {result.error[:300]}]"

        return _handler

    # ── LLM 工具列表 ─────────────────────────────────────────

    async def get_tools_for_llm(
        self,
        agent_id: str,
        mission_instruction: str = "",
        position_tools: list[str] | None = None,
    ) -> list[dict]:
        """
        获取 Agent 可用工具并转为 LLM 格式。

        V7: 支持岗位工具过滤。
        - position_tools 不为 None 时，只返回该列表中的工具 + 通用工具
        - position_tools 为 None 时，返回所有可用工具（向后兼容）

        当存在已安装的 MCP 工具时，通过 ToolInjector 智能注入:
        - 亲和工具（该 Agent 历史成功使用的 MCP 工具）
        - 任务匹配工具（与 mission_instruction 关键词匹配的 MCP 工具）
        """
        if not self._initialized:
            self.init()

        # 获取非 MCP 的基础工具（builtin + official + meta）
        builtin_tools = self.registry.get_for_agent(agent_id, exclude_mcp=True)

        # V7: 岗位工具过滤 — 通用工具 + 岗位指定工具 + 动态能力工具
        # 动态注册的能力工具（search_knowledge, list_workflows, manage_* 等）
        # 不受 position_tools 过滤，因为它们由 capability_gate 按需注册
        _CAPABILITY_TOOLS = frozenset([
            "search_knowledge", "list_workflows", "workflow_trigger",
            "request_capability",
            "manage_schedule", "manage_priority", "manage_followup",
            "manage_work_item", "manage_workflow_trigger", "get_workstation_summary",
            "record_business_signal",
        ])
        if position_tools is not None:
            allowed = set(position_tools) | UNIVERSAL_TOOLS
            builtin_tools = [
                t for t in builtin_tools
                if t.name in allowed or t.name in _CAPABILITY_TOOLS
            ]

        # 智能注入 MCP 工具
        if self.mcp_bridge.enabled and self.mcp_bridge._discovered:
            all_tools = await self.tool_injector.get_injected_tools(
                agent_id, builtin_tools, mission_instruction,
            )
        else:
            all_tools = builtin_tools

        return ToolRegistry.to_anthropic_tools(all_tools)
