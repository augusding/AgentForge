"""
AgentForge V3 — ForgeEngine: 核心调度引擎

职责:
    - 持有所有共享组件（LLM, Memory, Tracer 等）的单例
    - 按需创建 AgentRuntime，执行任务后释放
    - 提供 serve() 启动所有服务（Gateway + API + Heartbeat）
    - 提供 reload() 热加载配置
    - 提供 get_agents_info() / get_stats() 供 API 回调
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from core.config_loader import ConfigLoader
from core.models import Mission, MissionResult

if TYPE_CHECKING:
    from core.models import ForgeConfig, UnifiedMessage
    from core.config_loader import ProfileBundle

logger = logging.getLogger(__name__)

# 工位管理工具名称集合（用于历史消息压缩判断）
_WORKSTATION_TOOL_NAMES = frozenset([
    "manage_schedule", "manage_priority", "manage_followup",
    "manage_work_item", "create_scheduled_task", "get_workstation_summary",
])


def _smart_truncate_history(history: list[dict], max_items: int = 20) -> list[dict]:
    """
    V7.3: 智能截断对话历史。

    对工位管理工具调用的消息对（user+assistant）进行压缩：
    保留最后一条完整对话，其余工具操作压缩为一行摘要。
    普通对话消息保持原样。

    这样 20 条配额能覆盖更多真实对话上下文。
    """
    if len(history) <= max_items:
        return history

    # 标记每条消息是否为工具操作（assistant 消息中包含工位工具调用痕迹）
    result: list[dict] = []
    tool_ops_summary: list[str] = []

    for msg in history:
        content = msg.get("content", "")
        role = msg.get("role", "")

        # 检测是否为工位工具操作结果
        is_tool_op = False
        if role == "assistant" and any(
            marker in content for marker in [
                "已添加日程", "已添加今日重点", "已记录跟进", "已创建工作项",
                "已更新工作项", "已创建定时任务", "日程已删除", "任务已删除",
                "跟进事项已删除", "工作项已删除",
            ]
        ):
            is_tool_op = True

        if is_tool_op and len(result) + (len(history) - history.index(msg)) > max_items:
            # 压缩为摘要
            summary_line = content[:60].replace("\n", " ")
            tool_ops_summary.append(summary_line)
        else:
            # 先插入累积的工具摘要
            if tool_ops_summary:
                result.append({
                    "role": "assistant",
                    "content": f"[之前的工位操作: {'; '.join(tool_ops_summary[-3:])}]",
                })
                tool_ops_summary.clear()
            result.append(msg)

    # 尾部处理
    if tool_ops_summary:
        result.insert(-1 if result else 0, {
            "role": "assistant",
            "content": f"[之前的工位操作: {'; '.join(tool_ops_summary[-3:])}]",
        })

    return result[-max_items:]


class ForgeEngine:
    """核心调度引擎 — 串联所有组件，驱动任务执行和服务生命周期。"""

    def __init__(
        self,
        root_dir: str | Path,
        profile_name: str | None = None,
    ):
        self.root_dir = Path(root_dir).resolve()
        self.loader = ConfigLoader(self.root_dir)
        self.forge_config: ForgeConfig = self.loader.load_forge_config()

        # 确定活跃 Profile
        self.profile_name: str = profile_name or self.loader.detect_active_profile() or ""
        self.bundle: ProfileBundle | None = None
        if self.profile_name:
            self.bundle = self.loader.load_profile(self.profile_name)

        # 数据目录
        self._data_dir = self.root_dir / "data"
        self._data_dir.mkdir(parents=True, exist_ok=True)

        # ── 共享组件（延迟初始化） ──
        self._tracker = None
        self._budget = None
        self._llm_client = None
        self._memory_store = None
        self._memory_retriever = None
        self._tracer = None
        self._stats_reporter = None
        self._router = None
        self._knowledge_base = None

        # ── 工具系统 ──
        self._tool_provider = None

        # ── 服务实例 ──
        self._gateway = None
        self._api_channel = None
        self._scheduler = None
        self._builder_engine = None

        # ── 组织级 Profile 加载器 ──
        self._org_profile_loader = None

        # ── V7.2: 意图路由相关 ──
        self._learned_store = None
        self._onboarding_mgr = None

        self._initialized = False

    # ── 初始化 ────────────────────────────────────────────

    async def async_init(self) -> None:
        """初始化所有需要 async 操作的组件。"""
        if self._initialized:
            return

        from observability.token_tracker import TokenTracker
        from observability.tracer import MissionTracer
        from observability.stats import StatsReporter
        from guardrails.budget import BudgetGuard
        from core.llm import ResilientLLMClient
        from memory.store import MemoryStore

        # Token & Budget
        self._tracker = TokenTracker(str(self._data_dir / "token_usage.db"))
        await self._tracker.init()

        self._budget = BudgetGuard(self.forge_config, self._tracker)

        # OutputGuard — 输出安全（PII 脱敏 + 敏感词检测）
        from guardrails.output import OutputGuard
        self._output_guard = OutputGuard(self.forge_config)

        # LLM
        self._llm_client = ResilientLLMClient(
            self.forge_config, self._tracker, self._budget
        )

        # Memory
        self._memory_store = MemoryStore(str(self._data_dir / "memories.db"))
        await self._memory_store.init()

        # 组织级 Profile 加载器
        from core.org_profile_loader import OrgProfileLoader
        self._org_profile_loader = OrgProfileLoader(self._memory_store)

        # Retriever (可选，chromadb 可能不存在)
        try:
            from memory.retriever import MemoryRetriever
            self._memory_retriever = MemoryRetriever(
                str(self._data_dir / "chroma")
            )
        except Exception:
            self._memory_retriever = None

        # Tracer
        self._tracer = MissionTracer(str(self._data_dir / "traces.db"))
        await self._tracer.init()

        # Stats
        self._stats_reporter = StatsReporter(
            token_tracker=self._tracker,
            mission_tracer=self._tracer,
        )

        # V4: Skill Tracker
        from core.skill_tracker import SkillTracker
        self._skill_tracker = SkillTracker(str(self._data_dir / "memories.db"))
        await self._skill_tracker.init()

        # Router
        if self.bundle:
            from core.router import MissionRouter
            self._router = MissionRouter(self.bundle)

        # ToolProvider
        try:
            from tools.provider import ToolProvider
            self._tool_provider = ToolProvider(self.forge_config, self._llm_client)
            self._tool_provider.init()
            tool_count = len(self._tool_provider.registry._tools)
            logger.info("ToolProvider 初始化完成: %d 个工具已注册", tool_count)
        except Exception as e:
            logger.warning("ToolProvider 初始化跳过: %s", e)
            self._tool_provider = None

        # KnowledgeBase (RAG)
        try:
            from knowledge.rag import KnowledgeBase
            self._knowledge_base = KnowledgeBase(
                profile_name=self.profile_name or "default",
                chroma_path=str(self._data_dir / "chroma"),
            )
            logger.info("KnowledgeBase 初始化完成: profile=%s", self.profile_name)
        except Exception as e:
            logger.warning("KnowledgeBase 初始化跳过: %s", e)
            self._knowledge_base = None

        # V7: 加载自定义工具到 ToolRegistry
        if self._tool_provider:
            try:
                from tools.custom_tools import CustomToolManager
                from tools.custom_executor import custom_tool_to_definition, build_custom_handler
                import asyncio

                mgr = CustomToolManager(str(self._data_dir / "memories.db"))
                await mgr.init()
                custom_tools = await mgr.list_all()
                registered = 0
                for ct in custom_tools:
                    if ct.enabled:
                        tool_def = custom_tool_to_definition(ct)
                        handler = build_custom_handler(ct, self._llm_client)
                        self._tool_provider.registry.register(tool_def, handler)
                        registered += 1
                if registered:
                    logger.info("自定义工具加载: %d 个已注册", registered)
            except Exception as e:
                logger.debug("自定义工具加载跳过: %s", e)

        # V7.2: Learned Patterns + Onboarding
        try:
            from core.learned_patterns import LearnedPatternsStore
            from core.onboarding import OnboardingManager
            self._learned_store = LearnedPatternsStore(str(self._data_dir / "memories.db"))
            await self._learned_store.init()
            self._onboarding_mgr = OnboardingManager(str(self._data_dir / "memories.db"))
            await self._onboarding_mgr.init()
            logger.info("V7.2 LearnedPatterns + Onboarding 初始化完成")
        except Exception as e:
            logger.warning("V7.2 LearnedPatterns 初始化跳过: %s", e)
            self._learned_store = None
            self._onboarding_mgr = None

        # MarketplaceService (lazy)
        self._marketplace = None

        self._initialized = True
        logger.info(
            "ForgeEngine 初始化完成: profile=%s, agents=%d",
            self.profile_name,
            len(self.bundle.agents) if self.bundle else 0,
        )

    def _register_capability_tools(self, caps, org_id: str = "",
                                     user_id: str = "") -> None:
        """
        V7.1: 按能力门控动态注册/注销工具。

        根据 Capabilities 信号，将 search_knowledge / list_workflows 等
        工具注册到 ToolProvider，让 LLM 按需调用。
        """
        registry = self._tool_provider.registry

        # ── 知识检索工具 ──
        if caps.knowledge:
            if not registry.exact_match("search_knowledge"):
                from tools.builtin.search_knowledge import tool_def, create_handler
                kb = self._knowledge_base
                if org_id:
                    from knowledge.rag import KnowledgeBase
                    kb = KnowledgeBase(
                        profile_name=f"org_{org_id}",
                        chroma_path=str(self._data_dir / "chroma"),
                    )

                # 按岗位 knowledge_scope 获取 allowed_sources
                allowed_sources = None
                if caps.knowledge_scope and kb:
                    try:
                        from knowledge.meta_store import KnowledgeMetaStore
                        meta_path = self._data_dir / "knowledge_meta.json"
                        if org_id:
                            meta_path = self._data_dir / f"knowledge_meta_{org_id}.json"
                        meta_store = KnowledgeMetaStore(meta_path)
                        file_ids = meta_store.get_file_ids_by_scope(
                            caps.knowledge_scope, caps.position_id,
                        )
                        if file_ids:
                            allowed_sources = []
                            for fid in file_ids:
                                entry = meta_store.get(fid)
                                if entry and entry.get("stored_path"):
                                    allowed_sources.append(entry["stored_path"])
                            if not allowed_sources:
                                allowed_sources = None
                    except Exception:
                        pass

                if kb:
                    handler = create_handler(kb, allowed_sources)
                    registry.register(tool_def, handler)
                    logger.info("能力门控: search_knowledge 已注册 (scope=%s)",
                                caps.knowledge_scope[:3])
        else:
            if registry.exact_match("search_knowledge"):
                registry.unregister("search_knowledge")

        # ── 工作流列表工具 ──
        # 有岗位就注册: 工作流以系统工作流列表为主, 不依赖岗位 YAML 定义
        if caps.position_id:
            if not registry.exact_match("list_workflows"):
                from tools.builtin.list_workflows import tool_def as lw_def, create_handler as lw_create
                handler = lw_create()
                registry.register(lw_def, handler)
                logger.info("能力门控: list_workflows 已注册")
        else:
            if registry.exact_match("list_workflows"):
                registry.unregister("list_workflows")

        # ── V7.3: 工位管理工具 — 并发安全，context 模式 ──
        if caps.position_id:
            from tools.builtin.workstation_tools import (
                WORKSTATION_TOOLS, get_workstation_context,
            )
            # 更新 per-request 上下文（非闭包绑定，协程安全）
            ws_ctx = get_workstation_context()
            # 获取工作流引擎引用（挂在 api_channel 上）
            _api_ch = getattr(self, '_api_channel', None)
            _wf_engine = getattr(_api_ch, '_workflow_engine', None)
            _wf_store = getattr(_api_ch, '_workflow_store', None)
            _trigger_mgr = getattr(_api_ch, '_trigger_manager', None)
            ws_ctx.update(
                position_id=caps.position_id,
                user_id=user_id,
                memory_store=self._memory_store,
                scheduler=self._scheduler,
                workflow_engine=_wf_engine,
                workflow_store=_wf_store,
                trigger_manager=_trigger_mgr,
            )
            # 只注册一次（handler 是模块级函数，无需重建）
            if not registry.exact_match("manage_schedule"):
                for tool_def, handler in WORKSTATION_TOOLS:
                    registry.register(tool_def, handler)
                logger.info("工位管理工具: %d 个已注册 (position=%s)",
                            len(WORKSTATION_TOOLS), caps.position_id)

            # V22: 注册 save_as_skill 工具
            if not registry.exact_match("save_as_skill"):
                try:
                    from tools.builtin import save_as_skill as _sas_mod
                    _sas_mod.set_context(
                        memory_store=self._memory_store,
                        llm_client=self._llm_client,
                        user_id=user_id,
                        position_id=caps.position_id,
                    )
                    registry.register(_sas_mod.tool_def, _sas_mod.handler)
                except Exception as e:
                    logger.debug("save_as_skill 注册跳过: %s", e)
        elif not caps.position_id:
            for name in ("manage_schedule", "manage_priority",
                         "manage_followup", "manage_work_item",
                         "create_scheduled_task", "get_workstation_summary",
                         "record_business_signal"):
                if registry.exact_match(name):
                    registry.unregister(name)

    def _make_dag_event_callback(self):
        """Create a callback that broadcasts DAG events via WebSocket gateway."""
        gateway = self._gateway

        async def callback(mission_id: str, event_type: str, payload: dict):
            if gateway:
                await gateway.broadcast({
                    "type": "dag_node_update",
                    "data": {"mission_id": mission_id, "event": event_type, **payload},
                })

        return callback

    # ── 任务执行 ──────────────────────────────────────────

    async def execute_mission(self, mission: Mission) -> MissionResult:
        """
        按需创建 AgentRuntime，执行任务，用完即释放。

        这是系统的核心调度入口（使用默认 bundle）。
        """
        if not self._initialized:
            await self.async_init()
        return await self._execute_mission_with_bundle(mission, self.bundle)

    async def _execute_mission_with_bundle(
        self, mission: Mission, bundle: "ProfileBundle | None",
    ) -> MissionResult:
        """
        内部执行入口，支持传入组织级 ProfileBundle。

        - chat 模式: 直接创建 AgentRuntime 执行（闲聊快速响应）
        - plan 模式: 委派给 AutonomousPlanner（统一走 Planner）
        """
        if not self._initialized:
            await self.async_init()

        # ── 闲聊：直走 AgentRuntime 快速响应 ──
        if mission.mode == "chat":
            from core.agent import AgentRuntime

            target_id = mission.target_agent or (bundle.default_agent if bundle else "assistant")
            agent_config = bundle.get_agent(target_id) if bundle else None

            if not agent_config:
                return MissionResult(
                    mission_id=mission.id,
                    status="failed",
                    content=f"Agent '{target_id}' 未找到",
                )

            runtime = AgentRuntime(
                agent_config=agent_config,
                forge_config=self.forge_config,
                llm_client=self._llm_client,
                memory_store=self._memory_store,
                memory_retriever=self._memory_retriever,
                profile_bundle=bundle,
                tool_provider=self._tool_provider,
            )

            await self._tracer.start_trace(
                mission_id=mission.id,
                instruction=mission.instruction,
                agent=target_id,
                mode="chat",
                org_id=mission.context.get("org_id", ""),
            )

            start_time = time.time()
            try:
                result = await runtime.execute(mission)
            except Exception as e:
                logger.exception("任务执行失败: mission=%s", mission.id)
                result = MissionResult(
                    mission_id=mission.id,
                    status="failed",
                    content=f"执行异常: {e}",
                )

            elapsed = time.time() - start_time
            result.duration = elapsed

            await self._tracer.end_trace(
                mission_id=mission.id,
                status=result.status,
                total_tokens=result.tokens_used,
                total_cost=result.cost,
                total_duration=elapsed,
                content_summary=result.content[:200] if result.content else "",
            )

            return result

        # ── 所有任务：统一走 Planner ──
        return await self._execute_with_planner(mission, bundle)

    async def _execute_with_planner(
        self, mission: Mission, bundle: "ProfileBundle | None" = None,
    ) -> MissionResult:
        """多 Agent 任务：通过 AutonomousPlanner 的 Plan-Act-Reflect 循环执行。"""
        from core.planner import AutonomousPlanner
        from core.models import BlackboardState

        planner = AutonomousPlanner(
            forge_config=self.forge_config,
            llm_client=self._llm_client,
            profile_bundle=bundle or self.bundle,
            memory_store=self._memory_store,
            tool_provider=self._tool_provider,
            skill_tracker=self._skill_tracker,
            dag_event_callback=self._make_dag_event_callback(),
            org_id=mission.context.get("org_id", ""),
        )

        blackboard = BlackboardState(
            mission_id=mission.id,
            goal=mission.instruction,
        )

        await self._tracer.start_trace(
            mission_id=mission.id,
            instruction=mission.instruction,
            agent="_planner",
            mode=mission.mode,
            org_id=mission.context.get("org_id", ""),
        )

        start_time = time.time()
        try:
            # V7: 工位直接指定 workflow — 跳过 Planner 匹配，直接执行 DAG
            wf_name = mission.context.get("workflow_name")
            if wf_name and bundle:
                wf = bundle.get_workflow_v2(wf_name)
                if wf:
                    wf_params = mission.context.get("workflow_params", {})
                    result = await planner.run_mission_dag(
                        goal=mission.instruction,
                        workflow=wf,
                        blackboard=blackboard,
                        params=wf_params,
                    )
                else:
                    logger.warning("工位指定的工作流 '%s' 未找到，回退到 Planner", wf_name)
                    result = await planner.run_mission(
                        goal=mission.instruction,
                        constraints=mission.constraints or None,
                        blackboard=blackboard,
                    )
            else:
                result = await planner.run_mission(
                    goal=mission.instruction,
                    constraints=mission.constraints or None,
                    blackboard=blackboard,
                )
            result.mission_id = mission.id
        except Exception as e:
            logger.exception("Planner 执行失败: mission=%s", mission.id)
            result = MissionResult(
                mission_id=mission.id,
                status="failed",
                content=f"多Agent执行异常: {e}",
            )

        elapsed = time.time() - start_time
        result.duration = elapsed

        await self._tracer.end_trace(
            mission_id=mission.id,
            status=result.status,
            total_tokens=result.tokens_used,
            total_cost=result.cost,
            total_duration=elapsed,
            content_summary=result.content[:200] if result.content else "",
        )

        return result

    # ── 统一消息入口 ──────────────────────────────────────

    async def handle_message(self, msg: UnifiedMessage) -> dict:
        """
        Gateway/API 的统一消息处理入口。

        UnifiedMessage → router.route() → execute_mission() → dict 响应
        """
        if not self._initialized:
            await self.async_init()

        # ── V14: 按组织加载 Profile ──
        org_id = getattr(msg, "org_id", "") or ""
        if not org_id and msg.user_id:
            org_id = await self._get_user_org_id(msg.user_id)

        bundle = await self.get_org_bundle(org_id) if org_id else self.bundle

        if not bundle:
            return {"error": "未配置 AI 团队，请管理员在 Profile Builder 中创建"}

        from core.router import MissionRouter
        router = MissionRouter(bundle)

        # 路由（支持预分配 mission_id 用于工位异步跟踪）
        hint_id = (msg.metadata or {}).get("mission_id_hint")
        mission = router.route(
            msg.content,
            force_agent=msg.agent_target,
            mission_id=hint_id,
        )

        # V7.1: 能力门控架构 — 所有消息默认走 chat（AgentRuntime）
        # 仅当工位页面按钮显式触发工作流时才走 plan（Planner）
        wf_name = (msg.metadata or {}).get("workflow_name")
        if wf_name:
            mission.mode = "plan"
            mission.context["workflow_name"] = wf_name
            mission.context["workflow_params"] = (msg.metadata or {}).get("params", {})
        else:
            mission.mode = "chat"

        # 注入元数据
        mission.context.update({
            "source": msg.source,
            "channel": msg.channel,
            "user_id": msg.user_id,
            "user_name": msg.user_name,
            "session_id": msg.session_id,
            "org_id": org_id,
            "web_search": getattr(msg, "web_search", False),
        })

        # 附件传递到 mission context
        if msg.attachments:
            mission.context["attachments"] = [
                {
                    "file_id": a.file_id, "filename": a.filename,
                    "file_type": a.file_type, "mime_type": a.mime_type,
                    "parsed_text": a.parsed_text,
                    "base64_data": a.base64_data, "media_type": a.media_type,
                }
                for a in msg.attachments
            ]

        # ── 加载对话历史（V5.2 多轮上下文） ──
        if msg.session_id and self._memory_store:
            try:
                history = await self._memory_store.get_conversation_history(
                    msg.session_id, limit=20,
                )
                if history:
                    mission.context["conversation_history"] = history
            except Exception as e:
                logger.warning("加载对话历史失败: %s", e)

        # 执行（传入组织 bundle）
        result = await self._execute_mission_with_bundle(mission, bundle)

        return {
            "mission_id": result.mission_id,
            "status": result.status,
            "content": result.content,
            "tokens_used": result.tokens_used,
            "cost": result.cost,
            "duration": result.duration,
            "agent": mission.target_agent,
        }

    # ── 流式消息入口 ────────────────────────────────────────

    async def handle_message_stream(self, msg: "UnifiedMessage"):
        """
        流式消息处理入口。yield SSE 事件字典。

        事件流: thinking → delta* → done | error
        - chat 模式（闲聊）: AgentRuntime.execute_stream 快速响应
        - plan 模式（任务）: 统一走 Planner（自动匹配工作流或 LLM 规划）
        """
        if not self._initialized:
            await self.async_init()

        # ── V14: 按组织加载 Profile ──
        org_id = getattr(msg, "org_id", "") or ""
        if not org_id and msg.user_id:
            org_id = await self._get_user_org_id(msg.user_id)

        bundle = await self.get_org_bundle(org_id) if org_id else self.bundle

        if not bundle:
            yield {"event": "error", "content": "未配置 AI 团队，请管理员在 Profile Builder 中创建"}
            return

        from core.agent import AgentRuntime
        from core.router import MissionRouter

        router = MissionRouter(bundle)

        hint_id = (msg.metadata or {}).get("mission_id_hint")
        mission = router.route(
            msg.content,
            force_agent=msg.agent_target,
            mission_id=hint_id,
        )

        # V7.1: 能力门控架构 — 所有消息默认走 chat（AgentRuntime）
        # 仅当工位页面按钮显式触发工作流时才走 plan（Planner）
        wf_name_stream = (msg.metadata or {}).get("workflow_name")
        if wf_name_stream:
            mission.mode = "plan"
            mission.context["workflow_name"] = wf_name_stream
            mission.context["workflow_params"] = (msg.metadata or {}).get("params", {})
        else:
            mission.mode = "chat"

        mission.context.update({
            "source": msg.source,
            "channel": msg.channel,
            "user_id": msg.user_id,
            "user_name": msg.user_name,
            "session_id": msg.session_id,
            "org_id": org_id,
            "web_search": getattr(msg, "web_search", False),
        })

        # 附件传递到 mission context
        if msg.attachments:
            mission.context["attachments"] = [
                {
                    "file_id": a.file_id, "filename": a.filename,
                    "file_type": a.file_type, "mime_type": a.mime_type,
                    "parsed_text": a.parsed_text,
                    "base64_data": a.base64_data, "media_type": a.media_type,
                }
                for a in msg.attachments
            ]

        # ── 加载对话历史（V5.2 多轮上下文） ──
        if msg.session_id and self._memory_store:
            try:
                history = await self._memory_store.get_conversation_history(
                    msg.session_id, limit=30,
                )
                if history:
                    # V7.3: 智能截断 — 压缩工具调用消息，保留对话上下文
                    mission.context["conversation_history"] = _smart_truncate_history(history, max_items=20)
            except Exception as e:
                logger.warning("加载对话历史失败: %s", e)

        start_time = time.time()
        final_content = ""
        total_tokens = 0
        target_id = mission.target_agent or (bundle.default_agent if bundle else "assistant")

        # ── V7: 岗位感知 — 当无指定 Agent 时用岗位模板构建 AgentConfig ──
        position_agent_config = None
        if not msg.agent_target and self._memory_store:
            try:
                user_pos = await self._memory_store.get_user_position(
                    msg.user_id or "", org_id,
                )
                if user_pos:
                    from core.workstation import WorkstationEngine
                    ws = WorkstationEngine(self.root_dir / "profiles")
                    pos_template = ws.get_position(
                        user_pos["industry"], user_pos["position_id"],
                    )
                    if pos_template and pos_template.effective_system_prompt:
                        # V7.2: 动态 Prompt 组装
                        dynamic_prompt = None
                        try:
                            from core.prompt_assembler import PromptAssembler
                            assembler = PromptAssembler(pos_template)
                            learned_prefs = {}
                            ob_stage = "proficient"
                            if self._learned_store:
                                learned_prefs = await self._learned_store.get_param_preferences(
                                    msg.user_id or "", pos_template.position_id, org_id,
                                )
                            if self._onboarding_mgr:
                                ob_state = await self._onboarding_mgr.get_state(
                                    msg.user_id or "", pos_template.position_id, org_id,
                                )
                                ob_stage = ob_state.get("stage", "proficient")
                            dynamic_prompt = assembler.assemble(
                                intent_result=None,  # 意图路由在后面执行，此处先传 None
                                learned_prefs=learned_prefs,
                                onboarding_stage=ob_stage,
                            )
                        except Exception as e:
                            logger.debug("V7.2 动态 Prompt 组装跳过: %s", e)

                        position_agent_config = ws.to_agent_config(pos_template, dynamic_prompt)
                        target_id = position_agent_config.agent_id
                        # V7: 传递岗位工具列表用于过滤
                        if pos_template.tools:
                            mission.context["position_tools"] = pos_template.tools
                        # V7: 传递知识作用域用于 RAG 过滤
                        if pos_template.knowledge_scope:
                            mission.context["knowledge_scope"] = pos_template.knowledge_scope
                            mission.context["position_id"] = user_pos["position_id"]
                        logger.info("V7 岗位上下文: user=%s position=%s tools=%s",
                                    msg.user_id, user_pos["position_id"],
                                    pos_template.tools[:5])
            except Exception as e:
                logger.debug("岗位上下文加载跳过: %s", e)

        # ── V7.1: 能力门控 — 按岗位信号动态注册工具 ──
        from core.capability_gate import gate_capabilities
        pos_template = None
        if not msg.agent_target and self._memory_store:
            try:
                user_pos = await self._memory_store.get_user_position(
                    msg.user_id or "", org_id,
                )
                if user_pos:
                    from core.workstation import WorkstationEngine
                    ws = WorkstationEngine(self.root_dir / "profiles")
                    pos_template = ws.get_position(
                        user_pos["industry"], user_pos["position_id"],
                    )
            except Exception:
                pass

        caps = gate_capabilities(msg, pos_template, org_id=org_id)

        # 按能力门控注册动态工具（search_knowledge, list_workflows, 工位管理）
        self._register_capability_tools(caps, org_id, user_id=msg.user_id or "")

        # ── V7.2: 意图路由 — 在 LLM 之前识别意图并匹配工作流 ──
        intent_result = None
        onboarding_state = None
        if pos_template and mission.mode == "chat":
            try:
                from core.intent_router import IntentRouter, IntentResponseBuilder
                from core.onboarding import OnboardingManager, OnboardingMessageBuilder

                # 意图路由：工作流关键词匹配
                intent_router = IntentRouter(pos_template, self._learned_store)
                intent_result = await intent_router.resolve(
                    message=msg.content,
                    user_id=msg.user_id or "",
                    org_id=org_id,
                )

                # 获取引导状态
                if self._onboarding_mgr:
                    onboarding_state = await self._onboarding_mgr.get_state(
                        msg.user_id or "", pos_template.position_id, org_id,
                    )

                    # 首次使用：发送欢迎消息
                    if self._onboarding_mgr.is_first_interaction(onboarding_state):
                        welcome = OnboardingMessageBuilder.build_welcome_message(pos_template)
                        if welcome:
                            yield {"event": "delta", "content": welcome}
                            yield {"event": "done", "content": welcome}
                            await self._onboarding_mgr.record_interaction(
                                msg.user_id or "", pos_template.position_id, org_id,
                            )
                            return

                # 根据路由结果处理
                if intent_result and intent_result.has_route:
                    strategy = intent_result.response_strategy

                    if strategy == "pick_workflow":
                        # 多个候选工作流：直接返回选择消息
                        pick_msg = IntentResponseBuilder.build_pick_message(
                            intent_result, msg.content,
                        )
                        yield {"event": "delta", "content": pick_msg}
                        yield {"event": "done", "content": pick_msg}
                        if self._onboarding_mgr:
                            await self._onboarding_mgr.record_interaction(
                                msg.user_id or "", pos_template.position_id, org_id,
                            )
                        return

                    elif strategy in ("confirm_execute", "ask_params"):
                        # 高置信匹配：注入意图到 mission context
                        mission.context["routed_intent"] = {
                            "intent_type": intent_result.intent_type,
                            "matched_workflow_id": intent_result.matched_workflow.id if intent_result.matched_workflow else "",
                            "matched_workflow_name": intent_result.matched_workflow.name if intent_result.matched_workflow else "",
                            "extracted_params": intent_result.extracted_params,
                            "confidence": intent_result.confidence,
                            "knowledge_refs": intent_result.knowledge_refs,
                        }

                        # 记录引导交互
                        if self._onboarding_mgr:
                            wf_id = intent_result.matched_workflow.id if intent_result.matched_workflow else ""
                            await self._onboarding_mgr.record_interaction(
                                msg.user_id or "", pos_template.position_id, org_id, wf_id,
                            )

                        # V7.5: 记录意图映射（越用越聪明：学习用户表达→工作流的映射）
                        if self._learned_store and intent_result.matched_workflow and intent_result.confidence > 0.7:
                            try:
                                await self._learned_store.record_mapping(
                                    user_id=msg.user_id or "",
                                    position_id=pos_template.position_id,
                                    pattern_key=msg.content[:100] if msg.content else "",
                                    mapped_workflow_id=intent_result.matched_workflow.id,
                                    org_id=org_id,
                                )
                            except Exception:
                                pass

            except Exception as e:
                logger.warning("V7.2 意图路由跳过: %s", e)
                intent_result = None

        # ── V23: 并行预处理 — Skill 匹配 + GroundingGuard + 缓存数据同时执行 ──
        matched_skills: list = []
        grounding_result = None
        _web_search_on = getattr(msg, "web_search", False)

        if pos_template and mission.mode == "chat":
            import asyncio as _aio

            # --- 定义各并行任务 ---
            async def _task_skill_match() -> list:
                if not getattr(pos_template, 'skills_enabled', True):
                    return []
                try:
                    from core.skill_matcher import SkillMatcher
                    _sm = SkillMatcher(self._memory_store)
                    return await _sm.match(
                        message=msg.content or "",
                        position_id=pos_template.position_id,
                        org_id=org_id,
                    )
                except Exception as e:
                    logger.debug("V22 Skill 匹配跳过: %s", e)
                    return []

            async def _task_grounding() -> "GroundingResult | None":
                if _web_search_on:
                    return None
                if intent_result and intent_result.has_route:
                    return None
                # V23: BM25 快筛 — 先做文档内容关键词匹配（30ms），无命中则跳过向量搜索（500ms）
                try:
                    from core.grounding_guard import GroundingGuard, GroundingResult as _GR
                    if self._knowledge_base and msg.content and msg.content.strip():
                        # BM25 对知识库实际文档内容做关键词匹配（30ms）
                        try:
                            bm25_hits = self._knowledge_base._keyword_search(msg.content, top_k=3)
                            if not bm25_hits:
                                return _GR()  # 知识库文档中无任何关键词命中，跳过向量搜索
                        except Exception:
                            pass  # BM25 失败则 fallback 到完整检索

                        # BM25 命中 → 完整 RAG 向量检索（确认语义相关性）
                        guard = GroundingGuard(
                            position=pos_template,
                            knowledge_base=self._knowledge_base,
                        )
                        return await guard.check(message=msg.content, org_id=org_id)
                except Exception as e:
                    logger.debug("V7.4 Grounding Guard 跳过: %s", e)
                return None

            async def _task_daily_context() -> str:
                """带 5 分钟 TTL 缓存的日常上下文。"""
                try:
                    from core.daily_context import get_full_context
                    import time as _time
                    _dc_cache_key = f"dc:{pos_template.position_id}:{int(_time.time()) // 300}"
                    if not hasattr(self, "_dc_cache"):
                        self._dc_cache: dict = {}
                    if _dc_cache_key in self._dc_cache:
                        dc = self._dc_cache[_dc_cache_key]
                    else:
                        dc = await get_full_context(pos_template.position_id)
                        self._dc_cache = {_dc_cache_key: dc}
                    parts_dc = []
                    if dc.get("priorities"):
                        undone = [p for p in dc["priorities"] if not p.get("done")]
                        if undone:
                            items = ", ".join(p["text"][:20] for p in undone[:3])
                            parts_dc.append(f"今日重点({len(undone)}项): {items}")
                    if dc.get("schedule"):
                        undone_s = [s for s in dc["schedule"] if not s.get("done")]
                        if undone_s:
                            items = ", ".join(f"{s['time']} {s['title'][:15]}" for s in undone_s[:3])
                            parts_dc.append(f"日程({len(undone_s)}项): {items}")
                    if dc.get("followups"):
                        undone_f = [f for f in dc["followups"] if not f.get("done")]
                        if undone_f:
                            parts_dc.append(f"跟进({len(undone_f)}项)")
                    if dc.get("work_items"):
                        active_w = [w for w in dc["work_items"] if w.get("status") in ("active", "at_risk", "blocked")]
                        if active_w:
                            parts_dc.append(f"进行中工作项({len(active_w)}项)")
                    return "\n".join(parts_dc) if parts_dc else ""
                except Exception:
                    return ""

            async def _task_risk() -> list:
                """带 5 分钟 TTL 缓存的风险推理。"""
                try:
                    import time as _time
                    _risk_cache_key = f"risk:{pos_template.position_id}:{msg.user_id or ''}:{int(_time.time()) // 300}"
                    if not hasattr(self, "_risk_cache"):
                        self._risk_cache: dict = {}
                    if _risk_cache_key in self._risk_cache:
                        return self._risk_cache[_risk_cache_key]
                    from core.risk_engine import RiskInferenceEngine
                    _risk_eng = RiskInferenceEngine(memory_store=self._memory_store)
                    _risk_items = await _risk_eng.evaluate(
                        position_id=pos_template.position_id,
                        user_id=msg.user_id or "",
                    )
                    result = [
                        r.to_dict() for r in _risk_items
                        if r.severity in ("critical", "high")
                    ][:3]
                    self._risk_cache = {_risk_cache_key: result}
                    return result
                except Exception:
                    return []

            async def _task_learned_prefs() -> dict:
                """带会话级缓存的用户偏好。"""
                try:
                    if not self._learned_store:
                        return {}
                    _lp_cache_key = f"lp:{msg.user_id or ''}:{pos_template.position_id}:{org_id}"
                    if not hasattr(self, "_lp_cache"):
                        self._lp_cache: dict = {}
                    if _lp_cache_key in self._lp_cache:
                        return self._lp_cache[_lp_cache_key]
                    result = await self._learned_store.get_param_preferences(
                        msg.user_id or "", pos_template.position_id, org_id,
                    )
                    self._lp_cache[_lp_cache_key] = result
                    return result
                except Exception:
                    return {}

            # --- 并行执行所有独立任务 ---
            (
                matched_skills,
                grounding_result,
                daily_summary,
                active_risks,
                learned_prefs,
            ) = await _aio.gather(
                _task_skill_match(),
                _task_grounding(),
                _task_daily_context(),
                _task_risk(),
                _task_learned_prefs(),
            )

            if matched_skills:
                mission.context["matched_skills"] = matched_skills
            if grounding_result and grounding_result.has_rag_results:
                mission.context["rag_results"] = grounding_result.rag_results

        else:
            daily_summary = ""
            active_risks = []
            learned_prefs = {}

        if mission.mode == "chat":
            # ── V7.2: 重新组装 prompt（用并行预处理的结果） ──
            should_reassemble = (
                (intent_result and intent_result.has_route)
                or (grounding_result and getattr(grounding_result, 'has_rag_results', False))
                or daily_summary
                or active_risks
                or matched_skills
            )
            if should_reassemble and position_agent_config and pos_template:
                try:
                    from core.prompt_assembler import PromptAssembler
                    assembler = PromptAssembler(pos_template)
                    ob_stage = onboarding_state.get("stage", "proficient") if onboarding_state else "proficient"

                    rag_text = ""
                    if grounding_result:
                        rag_text = grounding_result.rag_results or ""

                    enriched_prompt = assembler.assemble(
                        intent_result=intent_result,
                        learned_prefs=learned_prefs,
                        rag_knowledge=rag_text,
                        onboarding_stage=ob_stage,
                        daily_context_summary=daily_summary,
                        active_risks=active_risks,
                        matched_skills=matched_skills,
                    )
                    position_agent_config.soul["essence"] = enriched_prompt
                except Exception as e:
                    logger.debug("V7.2 Prompt 注入跳过: %s", e)

            # ── V7.1: 统一走 AgentRuntime（LLM 自决策调用工具） ──
            agent_config = position_agent_config or (bundle.get_agent(target_id) if bundle else None)

            if not agent_config:
                yield {"event": "error", "content": f"Agent '{target_id}' 未找到"}
                return

            runtime = AgentRuntime(
                agent_config=agent_config,
                forge_config=self.forge_config,
                llm_client=self._llm_client,
                memory_store=self._memory_store,
                memory_retriever=self._memory_retriever,
                profile_bundle=bundle,
                tool_provider=self._tool_provider,
            )

            await self._tracer.start_trace(
                mission_id=mission.id,
                instruction=mission.instruction,
                agent=target_id,
                mode="chat",
                org_id=mission.context.get("org_id", ""),
            )

            try:
                async for event in runtime.execute_stream(mission):
                    if event.get("event") == "done":
                        final_content = event.get("content", "")
                        total_tokens = event.get("tokens_used", 0)
                    yield event
            except Exception as e:
                logger.exception("流式任务执行失败: mission=%s", mission.id)
                yield {"event": "error", "content": f"执行异常: {e}"}

            # ── OutputGuard: 输出安全检查（PII 脱敏 + 敏感词） ──
            if final_content and self._output_guard:
                out_check = self._output_guard.check(final_content)
                if out_check.has_pii or out_check.has_sensitive_keywords:
                    warnings = []
                    if out_check.has_pii:
                        warnings.append(f"PII 检测: {', '.join(out_check.pii_types)}")
                    if out_check.has_sensitive_keywords:
                        kw_violations = [v for v in out_check.violations if v.startswith("敏感关键词")]
                        warnings.append("；".join(kw_violations))
                    warning_msg = "\n\n---\n⚠️ 安全提醒: " + "；".join(warnings)
                    yield {"event": "delta", "content": warning_msg}
                    logger.warning(
                        "OutputGuard 检测到风险内容: mission=%s, pii=%s, sensitive=%s",
                        mission.id, out_check.pii_types, out_check.has_sensitive_keywords,
                    )

            elapsed = time.time() - start_time

            await self._tracer.end_trace(
                mission_id=mission.id,
                status="completed" if final_content else "failed",
                total_tokens=total_tokens,
                total_cost=0,
                total_duration=elapsed,
                content_summary=final_content[:200] if final_content else "",
            )

            # V22: Skill 使用统计 + 审计
            if matched_skills and final_content:
                for _sk in matched_skills:
                    try:
                        await self._memory_store.increment_skill_usage(_sk["id"])
                        await self._memory_store.add_skill_audit(
                            _sk["id"], "executed", msg.user_id or "",
                            f"score={_sk.get('score', 0):.1f}",
                        )
                    except Exception:
                        pass

        else:
            # ── 仅按钮触发工作流时走 Planner ──
            from core.planner import AutonomousPlanner
            from core.models import BlackboardState

            if position_agent_config and bundle:
                if not bundle.get_agent(position_agent_config.agent_id):
                    bundle.agents.append(position_agent_config)

            yield {
                "event": "thinking",
                "agent_id": "_planner",
                "agent_name": "规划器",
                "model": "planner",
            }

            planner = AutonomousPlanner(
                forge_config=self.forge_config,
                llm_client=self._llm_client,
                profile_bundle=bundle,
                memory_store=self._memory_store,
                tool_provider=self._tool_provider,
                skill_tracker=self._skill_tracker,
                dag_event_callback=self._make_dag_event_callback(),
                org_id=mission.context.get("org_id", ""),
            )

            blackboard = BlackboardState(
                mission_id=mission.id,
                goal=mission.instruction,
            )

            await self._tracer.start_trace(
                mission_id=mission.id,
                instruction=mission.instruction,
                agent="_planner",
                mode="plan",
                org_id=mission.context.get("org_id", ""),
            )

            try:
                async for event in planner.run_mission_stream(
                    goal=mission.instruction,
                    constraints=mission.constraints or None,
                    blackboard=blackboard,
                ):
                    if event.get("event") == "done":
                        final_content = event.get("content", "")
                        total_tokens = event.get("tokens_used", 0)
                    yield event
            except Exception as e:
                logger.exception("Planner 流式执行失败: mission=%s", mission.id)
                yield {"event": "error", "content": f"多Agent执行异常: {e}"}

            elapsed = time.time() - start_time

            await self._tracer.end_trace(
                mission_id=mission.id,
                status="completed" if final_content else "failed",
                total_tokens=total_tokens,
                total_cost=0,
                total_duration=elapsed,
                content_summary=final_content[:200] if final_content else "",
            )

        # V7.3: 定时任务检测已迁移到 create_scheduled_task 工具
        # LLM 通过工具主动调用，不再做 post-LLM 被动检测

    # ── 服务启动 ──────────────────────────────────────────

    async def serve(
        self,
        no_ws: bool = False,
        no_api: bool = False,
        no_heartbeat: bool = False,
    ) -> None:
        """启动所有服务（Gateway + API + Heartbeat）并阻塞直到退出。"""
        await self.async_init()

        tasks = []

        # WebSocket Gateway
        if not no_ws:
            from channels.gateway import MessageGateway

            ws_cfg = self.forge_config.channels.get("gateway", {})
            self._gateway = MessageGateway(
                config=ws_cfg,
                message_handler=self.handle_message,
            )
            logger.info(
                "WebSocket 服务 ws://0.0.0.0:%d", ws_cfg.get("port", 8765)
            )
            tasks.append(asyncio.create_task(self._gateway.start_ws_server()))

        # API Server
        if not no_api:
            from channels.api import APIChannel

            api_cfg = self.forge_config.channels.get("api", {})
            self._api_channel = APIChannel(api_cfg)
            self._api_channel.set_message_handler(self.handle_message)
            self._api_channel.set_agents_provider(self.get_agents_info)
            self._api_channel.set_stats_provider(self.get_stats)
            self._api_channel.set_engine(self)

            # 如果有 builder，也绑定上
            try:
                from builder.engine import BuilderEngine

                self._builder_engine = BuilderEngine(
                    llm_client=self._llm_client,
                    forge_engine=self,
                    db_path=str(self._data_dir / "builder.db"),
                )
                self._api_channel.set_builder_engine(self._builder_engine)
            except Exception as e:
                logger.warning("BuilderEngine 初始化跳过: %s", e)

            logger.info(
                "API 服务 http://0.0.0.0:%d", api_cfg.get("port", 8080)
            )
            tasks.append(asyncio.create_task(self._api_channel.start_server()))

        # Heartbeat Scheduler
        if not no_heartbeat and self.profile_name:
            from scheduler.heartbeat import HeartbeatScheduler

            hb_cfg = (
                self.forge_config.raw.get("heartbeat", {})
                if hasattr(self.forge_config, "raw")
                else {}
            )
            self._scheduler = HeartbeatScheduler(
                check_interval=hb_cfg.get("check_interval", 60),
                mission_executor=self._heartbeat_executor,
            )
            profile_path = str(self.root_dir / "profiles" / self.profile_name)
            count = self._scheduler.load_from_profile(profile_path)
            dynamic_count = self._scheduler.load_dynamic_jobs()
            total = count + dynamic_count
            if total > 0:
                logger.info("定时调度器: %d 个任务已加载 (%d 静态 + %d 动态)", total, count, dynamic_count)
                tasks.append(asyncio.create_task(self._scheduler.run()))
            else:
                logger.info("无定时任务")
                # 即使没有任务也启动调度器，以便后续动态添加时能执行
                tasks.append(asyncio.create_task(self._scheduler.run()))

        logger.info("所有服务已启动")

        if tasks:
            try:
                await asyncio.gather(*tasks)
            except asyncio.CancelledError:
                pass

    async def _heartbeat_executor(self, mission: Mission) -> dict:
        """Heartbeat 回调适配：Mission → execute_mission → dict。"""
        result = await self.execute_mission(mission)
        return {
            "mission_id": result.mission_id,
            "status": result.status,
            "content": result.content,
        }

    # ── 信息查询 ──────────────────────────────────────────

    def get_agents_info(self, bundle: "ProfileBundle | None" = None) -> list[dict]:
        """获取 Agent 列表。支持传入组织 bundle 或使用默认 bundle。"""
        b = bundle or self.bundle
        if not b:
            return []
        return [
            {
                "agent_id": a.agent_id,
                "name": a.name,
                "squad": a.squad or "",
                "soul_core": a.soul_core or "",
                "status": "idle",
            }
            for a in b.agents
        ]

    async def get_org_bundle(self, org_id: str) -> "ProfileBundle | None":
        """
        获取组织级 ProfileBundle。

        优先级:
        1. DB 组织级 Profile（org_profile_loader 加载）
        2. 回退到全局 YAML Profile（Builder 部署或手动配置）
        3. 都没有时返回 None（前端显示引导）
        """
        if org_id and self._org_profile_loader:
            bundle = await self._org_profile_loader.get_bundle(org_id)
            if bundle:
                return bundle
        # 回退到全局 YAML Profile（deploy 后 self.bundle 是最新部署结果）
        return self.bundle

    async def _get_user_org_id(self, user_id: str) -> str:
        """从 org_members 表查找用户所属组织。"""
        if not user_id or not self._memory_store:
            return ""
        info = await self._memory_store.get_user_org(user_id)
        return info.get("org_id", "") if info else ""

    async def get_stats(self) -> dict:
        """获取统计数据。供 API 回调。"""
        if not self._stats_reporter:
            return {"message": "统计模块未初始化"}
        try:
            return await self._stats_reporter.daily_report()
        except Exception as e:
            return {"error": str(e)}

    # ── Marketplace ──────────────────────────────────────

    async def get_marketplace(self):
        """Lazy-init MarketplaceService。"""
        if self._marketplace is None:
            from tools.marketplace import MarketplaceService
            self._marketplace = MarketplaceService(
                db_path=str(self._data_dir / "memories.db"),
                llm_client=self._llm_client,
                forge_config=self.forge_config,
                root_dir=self.root_dir,
            )
            await self._marketplace.init()
        return self._marketplace

    # ── 热加载 ────────────────────────────────────────────

    def reload(self, profile_name: str | None = None) -> None:
        """
        热加载配置。

        重新读取 YAML 配置文件，重建 ProfileBundle 和 Router。
        已有连接/运行中的任务不受影响。
        """
        self.forge_config = self.loader.load_forge_config()

        if profile_name:
            self.profile_name = profile_name
        elif not self.profile_name:
            self.profile_name = self.loader.detect_active_profile() or ""

        if self.profile_name:
            self.bundle = self.loader.load_profile(self.profile_name)
            if self._initialized:
                from core.router import MissionRouter
                self._router = MissionRouter(self.bundle)
            # 持久化活跃 profile，下次启动时自动恢复
            ConfigLoader.save_active_profile(self.root_dir, self.profile_name)

        logger.info(
            "配置已重载: profile=%s, agents=%d",
            self.profile_name,
            len(self.bundle.agents) if self.bundle else 0,
        )

    # ── 生命周期 ──────────────────────────────────────────

    async def shutdown(self) -> None:
        """P1 Task 6: 优雅关闭所有服务（按依赖顺序）。"""
        # 1. 关闭 WebSocket — 停止接收新连接
        try:
            if self._gateway:
                await self._gateway.stop_ws_server()
        except Exception as e:
            logger.warning("WebSocket 关闭异常: %s", e)

        # 2. 停止定时任务调度器
        try:
            if self._scheduler:
                self._scheduler.stop()
        except Exception as e:
            logger.warning("调度器关闭异常: %s", e)

        # 3. 关闭 HTTP API 服务器
        try:
            if self._api_channel:
                await self._api_channel.stop_server()
        except Exception as e:
            logger.warning("API 服务器关闭异常: %s", e)

        # 4. 等待 in-flight 异步写入完成
        await asyncio.sleep(0.5)

        logger.info("ForgeEngine 已关闭")
