"""
AgentForge V3 — IntakeCollector: 业务信息采集器

两种采集模式：
- 模式A：交互式对话采集（推荐），通过 interviewer Agent 引导5轮对话
- 模式B：文档批量导入，自动从 SOP/岗位说明书中提取结构化信息

所有采集数据实时持久化到 SQLite，防止中途断开丢失。
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import aiosqlite
import yaml

from builder.models import BuildPhase, BuildSession, CalibrationCase, GeneratedProfile, IntakeData
from builder.template_loader import TemplateLoader

logger = logging.getLogger(__name__)

# ── 选择式 UI 类型常量 ──────────────────────────────────

UI_TEXT = "text"
UI_INDUSTRY_SELECT = "industry_select"
UI_ROLE_SELECT = "role_select"
UI_WORKFLOW_SELECT = "workflow_select"
UI_CHIPS = "chips"

# ── SQLite 持久化 ────────────────────────────────────────

CREATE_SESSIONS_SQL = """
CREATE TABLE IF NOT EXISTS builder_sessions (
    session_id TEXT PRIMARY KEY,
    phase TEXT NOT NULL DEFAULT 'intake',
    intake_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    conversation_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

# ── 采集状态 ─────────────────────────────────────────────

DEFAULT_STATE: dict[str, Any] = {
    "current_round": 1,
    "current_question_idx": 0,
    "completed": False,
}

# ── Interviewer Agent 的 soul（直接嵌入，避免运行时依赖 config_loader）

INTERVIEWER_SYSTEM = """你是一名资深业务分析师，正在帮助客户将业务知识转化为 AI Agent 配置。

采集策略（3 轮快速采集）：
- 第1轮：了解公司概况、行业、团队规模、AI 需求
- 第2轮：了解核心岗位和主要业务流程
- 第3轮：了解知识资产、业务规则和沟通偏好

采集原则：
1. 高效采集：每轮只问一个综合性问题，让客户自由描述
2. 不追问细节：缺失的细节交给 AI 行业情报来补充，不要反复追问
3. 鼓励客户多说：问题要开放，让客户一次性描述尽量多的信息
4. 语气亲切专业，用中文交流
5. 控制在 2-3 句话以内，不要长篇大论"""

# ── 数据提取 Prompt ─────────────────────────────────────

EXTRACT_PROMPT = """根据以下对话，提取结构化业务信息。只输出 JSON，不要有其他内容。

当前采集维度：{dimension}
用户回答：{user_input}

请从用户的回答中提取信息，输出 JSON 格式：
{schema}

如果某个字段用户没有提到，设为 null。只输出 JSON。"""

PARSE_ROLES_PROMPT = """从以下用户描述中提取岗位列表。只输出 JSON 数组。

用户描述：{user_input}

输出格式：[{{"name": "岗位名称", "responsibilities": "主要职责描述"}}]
如果描述了多个岗位，全部列出。只输出 JSON 数组。"""

PARSE_WORKFLOWS_PROMPT = """从以下用户描述中提取业务流程列表。只输出 JSON 数组。

用户描述：{user_input}

输出格式：[{{"name": "流程名称", "description": "流程描述"}}]
如果描述了多个流程，全部列出。只输出 JSON 数组。"""

# ── 批量提取 Prompt（V2：3 轮批量采集）──────────────────

BATCH_BASIC_PROMPT = """从以下用户描述中提取公司和业务基本信息。只输出合法 JSON。

用户描述：{user_input}

输出格式：
{{
    "company_name": "公司名称（如无法确定输出空字符串）",
    "industry": "所属行业（如：跨境电商、教育培训、SaaS）",
    "industry_description": "业务描述（用1-3句话概括用户的业务内容）",
    "team_size": 0,
    "priority_focus": "用户最希望AI帮助解决的问题"
}}

team_size 为数字，如果无法确定输出 0。
从用户的自然描述中尽量提取信息，未提及的字段设为空字符串或 0。只输出 JSON。"""

BATCH_ROLES_WORKFLOWS_PROMPT = """从以下用户描述中一次性提取所有岗位和业务流程信息。只输出合法 JSON。

用户描述：{user_input}

输出格式：
{{
    "roles": [
        {{
            "name": "岗位名称",
            "responsibilities": "主要职责",
            "daily_tasks": "日常工作（最花时间的事）",
            "skills_required": "需要的专业技能",
            "collaborates_with": ["需要配合的其他岗位"],
            "decision_authority": "决策权限"
        }}
    ],
    "workflows": [
        {{
            "name": "流程名称",
            "description": "流程概述",
            "trigger": "触发条件",
            "steps": [{{"order": 1, "responsible": "负责人", "action": "动作", "output": "产出"}}],
            "exceptions": "异常处理",
            "success_criteria": "成功标准"
        }}
    ]
}}

提取原则：
1. 如果用户只提到岗位名称没有详细描述，roles 中只填 name 和 responsibilities，其他留空字符串
2. 如果用户只提到流程名称，workflows 中只填 name 和 description
3. 尽量从用户的自然描述中推断信息，但不要编造用户没有提到的内容
4. 未提及的字段设为空字符串或空数组
只输出 JSON。"""

BATCH_KNOWLEDGE_RULES_PREFS_PROMPT = """从以下用户描述中提取知识资产、业务规则和偏好信息。只输出合法 JSON。

用户描述：{user_input}

输出格式：
{{
    "knowledge_sources": [
        {{"type": "document", "name": "文档名称", "description": "文档描述"}}
    ],
    "glossary": {{"术语": "解释"}},
    "approval_rules": [
        {{"scenario": "什么场景需要审批", "approver": "谁审批"}}
    ],
    "sensitive_info": ["敏感信息类型"],
    "communication_style": "沟通风格偏好（专业正式/轻松友好/简洁高效/空字符串）",
    "priority_focus": "优先关注什么（效率/质量/成本/安全/空字符串）"
}}

提取原则：
1. 只提取用户明确提到的内容，不要编造
2. 如果用户说"暂时跳过"或"没有"，对应字段留空
3. 未提及的字段设为空字符串、空数组或空对象
只输出 JSON。"""

DOCUMENT_EXTRACT_PROMPT = """你是一名业务分析师。请从以下文档内容中提取结构化的业务信息。

文档内容：
{content}

请提取以下信息（JSON 格式）：
{{
    "company_name": "公司名称（如果能识别）",
    "industry": "所属行业",
    "industry_description": "业务描述",
    "roles": [
        {{
            "name": "岗位名称",
            "responsibilities": "主要职责",
            "daily_tasks": "日常工作",
            "skills_required": "需要技能",
            "experience_tips": "业务经验/窍门",
            "tools_used": "使用工具",
            "collaborates_with": ["协作岗位"],
            "reports_to": "汇报对象",
            "decision_authority": "决策权限"
        }}
    ],
    "core_workflows": [
        {{
            "name": "流程名称",
            "trigger": "触发条件",
            "description": "流程描述",
            "steps": [{{"order": 1, "responsible": "负责人", "action": "动作", "output": "产出"}}],
            "exceptions": "异常处理",
            "success_criteria": "成功标准"
        }}
    ],
    "glossary": {{"术语": "解释"}},
    "approval_rules": [{{"scenario": "场景", "approver": "审批人"}}],
    "sensitive_info": ["敏感信息类型"],
    "communication_style": "沟通风格偏好",
    "priority_focus": "优先关注什么"
}}

尽可能多地提取信息。未提及的字段设为 null 或空数组。只输出 JSON。"""


class IntakeCollector:
    """业务信息采集器。"""

    def __init__(
        self,
        llm_client,
        db_path: str = "data/builder.db",
        questionnaire_path: str = "builder/templates/intake_questionnaire.yaml",
    ):
        self._llm = llm_client
        self._db_path = db_path
        self._questionnaire = self._load_questionnaire(questionnaire_path)
        self._initialized = False
        self._template_loader = TemplateLoader()

    # ── 初始化 ───────────────────────────────────────────

    @staticmethod
    def _load_questionnaire(path: str) -> dict:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f)
        except FileNotFoundError:
            logger.warning("问卷模板不存在: %s，使用内置问题", path)
            return {"rounds": []}

    async def _ensure_db(self) -> None:
        if self._initialized:
            return
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(CREATE_SESSIONS_SQL)
            # V14: 多租户隔离 — 加 org_id + user_id 列
            for col_name in ("org_id", "user_id"):
                try:
                    await db.execute(
                        f"ALTER TABLE builder_sessions ADD COLUMN {col_name} TEXT DEFAULT ''"
                    )
                except Exception:
                    pass
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_bs_org ON builder_sessions(org_id)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_bs_user ON builder_sessions(user_id)"
            )
            await db.commit()
        self._initialized = True

    # ── 模式A：交互式对话采集 ─────────────────────────────

    async def start_interactive_session(
        self, org_id: str = "", user_id: str = "",
    ) -> tuple[BuildSession, str, dict]:
        """
        启动交互式采集会话。

        返回: (session, first_question, ui_meta)
            ui_meta: {"ui_type": ..., "ui_data": ...}
        """
        await self._ensure_db()

        session = BuildSession(
            session_id=uuid.uuid4().hex[:12],
            phase=BuildPhase.INTAKE,
            intake_data=IntakeData(),
            created_at=datetime.now().isoformat(),
            updated_at=datetime.now().isoformat(),
            org_id=org_id,
            user_id=user_id,
        )

        state = dict(DEFAULT_STATE)
        conversation: list[dict] = []

        # Round 1 — 一次性采集业务概览
        state["current_round"] = 1
        state["current_question_idx"] = 0
        first_question = (
            "欢迎使用 AgentForge Profile Builder！\n\n"
            "请简单介绍您的公司和业务：所在行业、具体做什么、"
            "团队大概多少人、最希望 AI 帮您解决什么问题？"
        )
        ui_meta = {"ui_type": UI_TEXT, "ui_data": {}}

        conversation.append({"role": "assistant", "content": first_question})

        await self._save_session(session, state, conversation)
        return session, first_question, ui_meta

    async def process_user_response(
        self, session_id: str, user_input: str
    ) -> tuple[BuildSession, str]:
        """
        处理用户输入，返回下一个问题或确认摘要。

        返回: (updated_session, next_question_or_summary)
        """
        await self._ensure_db()

        session, state, conversation = await self._load_session(session_id)

        # ★ 摘要已展示 — 处理用户确认或修改
        if state.get("summary_shown"):
            return await self._handle_summary_response(
                session, state, conversation, user_input
            )

        if state["completed"]:
            # 边界情况：completed 但 summary 未展示 — 展示摘要
            conversation.append({"role": "user", "content": user_input})
            summary = self.generate_summary(session.intake_data)
            state["summary_shown"] = True
            response = (
                f"以下是采集摘要：\n\n{summary}\n\n"
                "请检查以上信息。如需修改请直接告诉我，确认无误后我将为您生成 AI 团队配置。"
            )
            conversation.append({"role": "assistant", "content": response})
            session.updated_at = datetime.now().isoformat()
            await self._save_session(session, state, conversation)
            return session, response

        # 添加用户消息
        conversation.append({"role": "user", "content": user_input})

        # 从用户回答中提取结构化数据
        await self._extract_and_store(state, session.intake_data, user_input)

        # 推进状态机
        self._advance_state(state, session.intake_data)

        # 生成下一个问题或结束摘要
        if state["completed"]:
            summary = self.generate_summary(session.intake_data)
            response = (
                f"感谢您的耐心配合！以下是我整理的业务信息摘要：\n\n{summary}\n\n"
                "请检查以上信息。如需修改请直接告诉我，确认无误后我将为您生成 AI 团队配置。"
            )
            state["summary_shown"] = True
            # ★ 不设置 session.phase = BuildPhase.GENERATION
            #   保持 INTAKE 直到用户明确确认
        else:
            response = await self._generate_question(
                state, session.intake_data, conversation
            )

        conversation.append({"role": "assistant", "content": response})
        session.updated_at = datetime.now().isoformat()
        await self._save_session(session, state, conversation)

        return session, response

    async def process_selection_response(
        self, session_id: str, selection_type: str, selection_data: dict
    ) -> tuple[BuildSession, str, dict]:
        """
        处理结构化选择输入（行业选择、角色勾选、流程勾选）。

        Args:
            session_id: 会话 ID
            selection_type: "industry_select" | "role_select" | "workflow_select"
            selection_data: 选择数据

        返回: (updated_session, response_text, ui_meta)
        """
        await self._ensure_db()

        session, state, conversation = await self._load_session(session_id)
        if state["completed"]:
            return session, "采集已完成。", {"ui_type": UI_TEXT, "ui_data": {}}

        if selection_type == UI_INDUSTRY_SELECT:
            return await self._handle_industry_select(
                session, state, conversation, selection_data
            )
        elif selection_type == UI_ROLE_SELECT:
            return await self._handle_role_select(
                session, state, conversation, selection_data
            )
        elif selection_type == UI_WORKFLOW_SELECT:
            return await self._handle_workflow_select(
                session, state, conversation, selection_data
            )
        else:
            # 不认识的 selection_type，降级为文本处理
            text = selection_data.get("text", "")
            session, response = await self.process_user_response(session_id, text)
            return session, response, self._get_round_ui_meta(state, session.intake_data)

    async def _handle_industry_select(
        self, session: BuildSession, state: dict,
        conversation: list[dict], data: dict,
    ) -> tuple[BuildSession, str, dict]:
        """处理行业选择（Round 1）。"""
        industry_id = data.get("industry_id", "")
        custom_description = data.get("custom_description", "")

        conversation.append({
            "role": "user",
            "content": f"[选择行业: {industry_id}]" + (f" {custom_description}" if custom_description else ""),
        })

        # 加载行业模板
        template = self._template_loader.get_template(industry_id) if industry_id else None
        if template:
            self._template_loader.apply_to_intake(template, session.intake_data)
            session.intake_data.industry = template.name
            session.intake_data.industry_description = template.description

            # 跳过 Round 1 的常规问题，直接推进到 Round 2
            state["current_round"] = 2
            state["current_question_idx"] = 0
            state["template_path"] = True  # 标记为模板路径

            response = f"已加载「{template.name}」行业模板！为您预设了 {len(template.roles)} 个角色和 {len(template.workflows)} 条工作流。\n\n请确认以下角色列表，您可以勾选需要的角色、取消不需要的，也可以添加新角色。"

            # 返回角色选择 UI
            ui_meta = {
                "ui_type": UI_ROLE_SELECT,
                "ui_data": {
                    "roles": [
                        {
                            "id": r.get("_template_id", r.get("name", "")),
                            "name": r.get("name", ""),
                            "description": r.get("responsibilities", ""),
                            "avatar_emoji": r.get("_avatar_emoji", ""),
                            "checked": True,
                        }
                        for r in session.intake_data.roles
                    ],
                },
            }
        else:
            # 无模板 / 自定义行业
            if custom_description:
                session.intake_data.industry_description = custom_description
            state["current_round"] = 2
            state["current_question_idx"] = 0

            response = "好的！接下来请告诉我您团队有哪些核心岗位？每个岗位主要负责什么？"
            ui_meta = {"ui_type": UI_TEXT, "ui_data": {}}

        conversation.append({"role": "assistant", "content": response})
        session.updated_at = datetime.now().isoformat()
        await self._save_session(session, state, conversation)
        return session, response, ui_meta

    async def _handle_role_select(
        self, session: BuildSession, state: dict,
        conversation: list[dict], data: dict,
    ) -> tuple[BuildSession, str, dict]:
        """处理角色勾选确认（Round 2）。"""
        selected_roles: list[dict] = data.get("selected_roles", [])
        new_roles: list[dict] = data.get("new_roles", [])

        # 构建用户消息摘要
        selected_names = [r.get("name", "") for r in selected_roles if r.get("checked", True)]
        removed_names = [r.get("name", "") for r in selected_roles if not r.get("checked", True)]
        msg_parts = []
        if selected_names:
            msg_parts.append(f"选择角色: {', '.join(selected_names)}")
        if removed_names:
            msg_parts.append(f"移除角色: {', '.join(removed_names)}")
        if new_roles:
            msg_parts.append(f"新增角色: {', '.join(r.get('name','') for r in new_roles)}")

        conversation.append({
            "role": "user",
            "content": f"[{'; '.join(msg_parts)}]" if msg_parts else "[确认角色]",
        })

        # 更新 intake_data.roles
        # 先过滤掉取消勾选的
        checked_ids = {r.get("id") or r.get("name") for r in selected_roles if r.get("checked", True)}
        session.intake_data.roles = [
            r for r in session.intake_data.roles
            if (r.get("_template_id") or r.get("name")) in checked_ids
        ]
        # 添加新角色
        for nr in new_roles:
            if nr.get("name"):
                session.intake_data.roles.append({
                    "name": nr["name"],
                    "responsibilities": nr.get("description", nr.get("responsibilities", "")),
                })

        # 模板路径：role + workflow 都在 Round 2 语境内
        state["current_round"] = 2
        state["current_question_idx"] = 0

        role_count = len(session.intake_data.roles)
        response = f"已确认 {role_count} 个角色。接下来请确认工作流列表，您可以勾选、删除或新增。"

        # 返回工作流选择 UI
        ui_meta = {
            "ui_type": UI_WORKFLOW_SELECT,
            "ui_data": {
                "workflows": [
                    {
                        "id": w.get("_template_id", w.get("name", "")),
                        "name": w.get("name", ""),
                        "description": w.get("description", ""),
                        "steps": w.get("steps", 0) if isinstance(w.get("steps"), int)
                                 else len(w.get("steps", [])),
                        "agents_involved": w.get("agents_involved", []),
                        "checked": True,
                    }
                    for w in session.intake_data.core_workflows
                ],
            },
        }

        conversation.append({"role": "assistant", "content": response})
        session.updated_at = datetime.now().isoformat()
        await self._save_session(session, state, conversation)
        return session, response, ui_meta

    async def _handle_workflow_select(
        self, session: BuildSession, state: dict,
        conversation: list[dict], data: dict,
    ) -> tuple[BuildSession, str, dict]:
        """处理工作流勾选确认（Round 3）。"""
        selected_workflows: list[dict] = data.get("selected_workflows", [])
        new_workflows: list[dict] = data.get("new_workflows", [])

        # 用户消息摘要
        selected_names = [w.get("name", "") for w in selected_workflows if w.get("checked", True)]
        removed_names = [w.get("name", "") for w in selected_workflows if not w.get("checked", True)]
        msg_parts = []
        if selected_names:
            msg_parts.append(f"选择流程: {', '.join(selected_names)}")
        if removed_names:
            msg_parts.append(f"移除流程: {', '.join(removed_names)}")
        if new_workflows:
            msg_parts.append(f"新增流程: {', '.join(w.get('name','') for w in new_workflows)}")

        conversation.append({
            "role": "user",
            "content": f"[{'; '.join(msg_parts)}]" if msg_parts else "[确认工作流]",
        })

        # 更新 intake_data.core_workflows
        checked_ids = {w.get("id") or w.get("name") for w in selected_workflows if w.get("checked", True)}
        session.intake_data.core_workflows = [
            w for w in session.intake_data.core_workflows
            if (w.get("_template_id") or w.get("name")) in checked_ids
        ]
        for nw in new_workflows:
            if nw.get("name"):
                session.intake_data.core_workflows.append({
                    "name": nw["name"],
                    "description": nw.get("description", ""),
                })

        # 推进到 Round 3 (规则与偏好)
        state["current_round"] = 3
        state["current_question_idx"] = 0

        wf_count = len(session.intake_data.core_workflows)

        # Round 3 的引导提问
        response = (
            f"已确认 {wf_count} 条工作流。最后几个问题：\n\n"
            "你们有没有内部SOP或培训资料？有没有行业特有术语？"
            "哪些事情需要审批？有什么信息不能外泄？"
            "AI助手的沟通风格您偏好哪种（专业正式/轻松友好/简洁高效）？"
        )
        ui_meta = {
            "ui_type": UI_CHIPS,
            "ui_data": {
                "chips": ["有内部SOP文档", "有行业术语需要理解", "有审批规则", "暂时跳过"],
            },
        }

        conversation.append({"role": "assistant", "content": response})
        session.updated_at = datetime.now().isoformat()
        await self._save_session(session, state, conversation)
        return session, response, ui_meta

    # ── 摘要确认交互 ─────────────────────────────────────

    async def _handle_summary_response(
        self,
        session: BuildSession,
        state: dict,
        conversation: list[dict],
        user_input: str,
    ) -> tuple[BuildSession, str]:
        """
        处理摘要展示后的用户回复（确认 / 修改意图 / 具体修改内容）。
        """
        conversation.append({"role": "user", "content": user_input})

        if self._is_confirmation(user_input):
            # 用户确认 → 跳转到 GENERATION 阶段
            session.phase = BuildPhase.GENERATION
            response = "好的，信息已确认！请点击下方按钮开始生成 AI 团队配置。"
        elif self._is_modify_intent(user_input):
            # 仅表达修改意图，请求具体内容
            response = "好的，请告诉我需要修改或补充什么内容？"
        else:
            # 具体修改内容 — 用 LLM 提取变更并更新 IntakeData
            await self._apply_modification(session.intake_data, user_input)
            summary = self.generate_summary(session.intake_data)
            response = (
                f"已更新。以下是最新的采集摘要：\n\n{summary}\n\n"
                "还有需要修改的吗？确认无误后请告诉我。"
            )

        conversation.append({"role": "assistant", "content": response})
        session.updated_at = datetime.now().isoformat()
        await self._save_session(session, state, conversation)
        return session, response

    @staticmethod
    def _is_confirmation(text: str) -> bool:
        """判断用户输入是否为确认意图。"""
        confirm_keywords = (
            "确认", "无误", "没问题", "可以", "没错", "正确",
            "开始生成", "确定", "ok", "OK", "好的", "对的",
            "confirm", "yes", "sure", "go", "生成",
        )
        text_lower = text.strip().lower()
        return any(kw.lower() in text_lower for kw in confirm_keywords)

    @staticmethod
    def _is_modify_intent(text: str) -> bool:
        """判断用户输入是否仅表达修改意图（不含具体修改内容）。"""
        modify_keywords = ("修改", "补充", "更改", "调整", "改一下", "有误", "不对")
        text_stripped = text.strip()
        # 短文本 + 包含修改关键词 → 仅表达意图
        if len(text_stripped) <= 20 and any(kw in text_stripped for kw in modify_keywords):
            return True
        return False

    async def _apply_modification(self, data: IntakeData, user_input: str) -> None:
        """
        用 LLM 理解用户的修改意图并更新 IntakeData。
        """
        current_summary = self.generate_summary(data)
        prompt = f"""当前已采集的业务信息摘要如下：

{current_summary}

用户要求修改或补充的内容：
{user_input}

请分析用户的修改意图，输出需要修改的字段。只输出合法 JSON，格式如下：
{{
  "company_name": "（如需修改公司名）",
  "industry": "（如需修改行业）",
  "industry_description": "（如需修改业务描述）",
  "team_size": "（如需修改团队规模）",
  "add_roles": [{{"name": "角色名", "responsibilities": "职责"}}],
  "remove_roles": ["要删除的角色名"],
  "add_workflows": [{{"name": "流程名", "description": "描述"}}],
  "remove_workflows": ["要删除的流程名"],
  "communication_style": "（如需修改沟通风格）",
  "priority_focus": "（如需修改优先关注）"
}}

只包含需要修改的字段，不需要修改的字段不要出现在输出中。"""

        try:
            response = await self._llm.chat(
                model_alias="haiku",
                system="你是业务信息提取专家。只输出合法 JSON，不要有其他内容。",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=1000,
                agent_id="interviewer",
            )
            changes = self._parse_json(response.content)
            if not changes:
                return

            # 应用变更
            if "company_name" in changes:
                data.company_name = changes["company_name"]
            if "industry" in changes:
                data.industry = changes["industry"]
            if "industry_description" in changes:
                data.industry_description = changes["industry_description"]
            if "team_size" in changes:
                data.team_size = changes["team_size"]
            if "communication_style" in changes:
                data.communication_style = changes["communication_style"]
            if "priority_focus" in changes:
                data.priority_focus = changes["priority_focus"]

            # 删除角色
            remove_names = set(changes.get("remove_roles", []))
            if remove_names:
                data.roles = [
                    r for r in data.roles
                    if r.get("name", "") not in remove_names
                ]

            # 添加角色
            for new_role in changes.get("add_roles", []):
                if new_role.get("name"):
                    data.roles.append({
                        "name": new_role["name"],
                        "responsibilities": new_role.get("responsibilities", ""),
                    })

            # 删除流程
            remove_wfs = set(changes.get("remove_workflows", []))
            if remove_wfs:
                data.core_workflows = [
                    w for w in data.core_workflows
                    if w.get("name", "") not in remove_wfs
                ]

            # 添加流程
            for new_wf in changes.get("add_workflows", []):
                if new_wf.get("name"):
                    data.core_workflows.append({
                        "name": new_wf["name"],
                        "description": new_wf.get("description", ""),
                    })

            logger.info("已应用用户修改: %s", list(changes.keys()))
        except Exception as e:
            logger.warning("应用用户修改失败: %s", e)

    def _get_round_ui_meta(self, state: dict, data: IntakeData) -> dict:
        """根据当前轮次返回 UI 元数据。"""
        # ★ 摘要确认状态 → 显示确认 chips
        if state.get("summary_shown"):
            return {
                "ui_type": UI_CHIPS,
                "ui_data": {"chips": ["确认无误，开始生成", "我需要修改"]},
            }

        # 兼容旧会话：如果仍在 followup 模式，显示文本输入
        if state.get("in_followup"):
            return {"ui_type": UI_TEXT, "ui_data": {}}

        rnd = state.get("current_round", 1)
        is_template = state.get("template_path", False)

        if rnd == 1:
            return {"ui_type": UI_TEXT, "ui_data": {}}
        elif rnd == 2:
            # 仅模板路径 + 有角色数据时显示角色选择器
            if is_template and data.roles and state.get("current_question_idx", 0) == 0:
                return {
                    "ui_type": UI_ROLE_SELECT,
                    "ui_data": {
                        "roles": [
                            {
                                "id": r.get("_template_id", r.get("name", "")),
                                "name": r.get("name", ""),
                                "description": r.get("responsibilities", ""),
                                "avatar_emoji": r.get("_avatar_emoji", ""),
                                "checked": True,
                            }
                            for r in data.roles
                        ],
                    },
                }
            return {"ui_type": UI_TEXT, "ui_data": {}}
        elif rnd == 3:
            # 仅模板路径 + 有工作流数据时显示工作流选择器
            if is_template and data.core_workflows and state.get("current_question_idx", 0) == 0:
                return {
                    "ui_type": UI_WORKFLOW_SELECT,
                    "ui_data": {
                        "workflows": [
                            {
                                "id": w.get("_template_id", w.get("name", "")),
                                "name": w.get("name", ""),
                                "description": w.get("description", ""),
                                "checked": True,
                            }
                            for w in data.core_workflows
                        ],
                    },
                }
            # 文本路径 Round 3：chips 引导
            return {
                "ui_type": UI_CHIPS,
                "ui_data": {
                    "chips": ["有内部SOP文档", "有审批规则", "有行业术语", "暂时跳过"],
                },
            }
        return {"ui_type": UI_TEXT, "ui_data": {}}

    # ── 模式B：文档批量导入 ──────────────────────────────

    async def import_from_documents(self, file_paths: list[str]) -> IntakeData:
        """从文档批量导入，提取结构化信息。"""
        all_text = []
        for fp in file_paths:
            text = self._read_document(fp)
            if text:
                all_text.append(f"=== 文件: {Path(fp).name} ===\n{text}")

        if not all_text:
            logger.warning("没有成功读取任何文档")
            return IntakeData()

        combined = "\n\n".join(all_text)
        # 截断到约 8000 字符以控制 Token
        if len(combined) > 8000:
            combined = combined[:8000] + "\n...(文档内容已截断)"

        prompt = DOCUMENT_EXTRACT_PROMPT.format(content=combined)
        response = await self._llm.chat(
            model_alias="sonnet",
            system="你是业务信息提取专家。只输出合法 JSON。",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=4096,
            agent_id="interviewer",
        )

        data = self._parse_json(response.content)
        return self._dict_to_intake(data) if data else IntakeData()

    async def import_from_filled_form(self, form_data: dict) -> IntakeData:
        """从已填写的表单数据直接导入。"""
        return self._dict_to_intake(form_data)

    def apply_industry_template(self, intake: IntakeData, template_id: str) -> IntakeData:
        """
        将行业模板应用到 IntakeData，作为初始值。

        已有值优先，模板仅填充空白字段。

        Args:
            intake: 当前 IntakeData
            template_id: 行业模板 ID（如 "ecommerce", "saas"）

        Returns:
            修改后的 IntakeData
        """
        from builder.template_loader import TemplateLoader
        loader = TemplateLoader()
        template = loader.get_template(template_id)
        if not template:
            logger.warning("行业模板未找到: %s", template_id)
            return intake

        return loader.apply_to_intake(template, intake)

    # ── 完成度与摘要 ─────────────────────────────────────

    def get_completion_status(self, data: IntakeData) -> dict:
        """获取采集完成度。返回各维度完成百分比。"""
        dimensions = {
            "基本信息": self._check_basic(data),
            "组织维度": self._check_roles(data),
            "流程维度": self._check_workflows(data),
            "知识维度": self._check_knowledge(data),
            "规则维度": self._check_rules(data),
            "偏好设置": self._check_preferences(data),
        }
        filled = sum(dimensions.values())
        total = len(dimensions)
        return {
            "dimensions": dimensions,
            "overall": round(filled / total * 100, 1),
            "filled": filled,
            "total": total,
        }

    def generate_summary(self, data: IntakeData) -> str:
        """生成采集数据摘要，供客户确认。"""
        parts = []

        # 基本信息
        parts.append("## 基本信息")
        parts.append(f"- 公司: {data.company_name or '(未提供)'}")
        parts.append(f"- 行业: {data.industry or '(未提供)'}")
        parts.append(f"- 业务描述: {data.industry_description or '(未提供)'}")
        parts.append(f"- 团队规模: {data.team_size or '(未提供)'}人")

        # 组织维度
        parts.append("\n## 核心岗位")
        if data.roles:
            for i, role in enumerate(data.roles, 1):
                name = role.get("name", "未命名")
                resp = role.get("responsibilities", "")
                parts.append(f"{i}. **{name}**{f': {resp}' if resp else ''}")
                if role.get("daily_tasks"):
                    parts.append(f"   - 日常工作: {role['daily_tasks']}")
                if role.get("experience_tips"):
                    parts.append(f"   - 业务经验: {role['experience_tips']}")
        else:
            parts.append("(未采集)")

        # 流程维度
        parts.append("\n## 核心流程")
        if data.core_workflows:
            for i, wf in enumerate(data.core_workflows, 1):
                name = wf.get("name", "未命名")
                desc = wf.get("description", "")
                parts.append(f"{i}. **{name}**{f': {desc}' if desc else ''}")
                if wf.get("steps"):
                    for step in wf["steps"]:
                        order = step.get("order", "?")
                        action = step.get("action", step.get("responsible", ""))
                        parts.append(f"   - 步骤{order}: {action}")
        else:
            parts.append("(未采集)")

        # 知识维度
        parts.append("\n## 知识与术语")
        if data.glossary:
            for term, desc in data.glossary.items():
                parts.append(f"- **{term}**: {desc}")
        if data.knowledge_sources:
            parts.append(f"- 文档资料: {len(data.knowledge_sources)} 份")
        if not data.glossary and not data.knowledge_sources:
            parts.append("(未采集)")

        # 规则维度
        parts.append("\n## 业务规则")
        if data.approval_rules:
            for rule in data.approval_rules:
                parts.append(f"- 审批: {rule.get('scenario', '未知场景')}")
        if data.sensitive_info:
            parts.append(f"- 敏感信息: {', '.join(data.sensitive_info)}")
        if not data.approval_rules and not data.sensitive_info:
            parts.append("(未采集)")

        # 偏好
        parts.append("\n## 偏好设置")
        parts.append(f"- 沟通风格: {data.communication_style or '(未设置)'}")
        parts.append(f"- 优先关注: {data.priority_focus or '(未设置)'}")

        # 完成度
        status = self.get_completion_status(data)
        parts.append(f"\n## 采集完成度: {status['overall']}%")
        for dim, ok in status["dimensions"].items():
            mark = "OK" if ok else "待补充"
            parts.append(f"- {dim}: {mark}")

        return "\n".join(parts)

    # ── 状态机 ───────────────────────────────────────────

    def _advance_state(self, state: dict, data: IntakeData) -> None:
        """推进采集状态机到下一个问题。"""
        # 兼容旧会话：如果仍在 followup 模式，强制完成
        if state.get("in_followup"):
            state["completed"] = True
            return

        rnd = state["current_round"]
        rounds = self._questionnaire.get("rounds", [])

        if rnd > len(rounds):
            state["completed"] = True
            return

        round_def = rounds[rnd - 1]
        questions = round_def.get("questions", [])
        state["current_question_idx"] += 1

        if state["current_question_idx"] >= len(questions):
            # 本轮问题完毕，进入下一轮
            state["current_round"] += 1
            state["current_question_idx"] = 0

        # 检查是否全部完成
        if state["current_round"] > len(rounds):
            state["completed"] = True

    async def _generate_question(
        self,
        state: dict,
        data: IntakeData,
        conversation: list[dict],
    ) -> str:
        """使用 LLM 生成下一个上下文感知的问题。"""
        rnd = state["current_round"]
        rounds = self._questionnaire.get("rounds", [])

        if rnd > len(rounds):
            return self.generate_summary(data)

        round_def = rounds[rnd - 1]
        questions = round_def.get("questions", [])
        idx = state["current_question_idx"]
        if idx < len(questions):
            base_question = questions[idx]["question"]
        else:
            base_question = "还有什么需要补充的吗？"

        # 用 LLM 使问题更自然、有上下文
        recent_msgs = conversation[-6:] if len(conversation) > 6 else conversation
        context_str = "\n".join(
            f"{'助手' if m['role'] == 'assistant' else '客户'}: {m['content'][:200]}"
            for m in recent_msgs
        )

        prompt = f"""你正在进行第{rnd}轮采集（{round_def['name']}）。
当前需要问的问题模板：{base_question}

最近对话上下文：
{context_str}

请基于以上上下文，用自然亲切的口吻提出这个问题。
如果上下文中客户已经部分回答了，可以适当调整问题。
不要重复问已经回答过的内容。
直接输出问题，不要有"好的""接下来"等过渡词作为开头。控制在2-3句话以内。"""

        try:
            response = await self._llm.chat(
                model_alias="haiku",
                system=INTERVIEWER_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.5,
                max_tokens=300,
                agent_id="interviewer",
            )
            return response.content.strip()
        except Exception as e:
            logger.warning("LLM 生成问题失败: %s，使用模板问题", e)
            return base_question

    # ── 数据提取 ─────────────────────────────────────────

    async def _extract_and_store(
        self, state: dict, data: IntakeData, user_input: str
    ) -> None:
        """从用户回答中提取结构化数据并更新 IntakeData（V2 批量提取）。"""
        rnd = state["current_round"]
        rounds = self._questionnaire.get("rounds", [])

        if rnd > len(rounds):
            return

        round_def = rounds[rnd - 1]
        questions = round_def.get("questions", [])
        idx = state.get("current_question_idx", 0)
        if idx >= len(questions):
            return

        question_def = questions[idx]
        mode = question_def.get("extraction_mode", "")

        if mode == "batch_basic":
            await self._extract_batch_basic(data, user_input)
        elif mode == "batch_roles_workflows":
            await self._extract_batch_roles_workflows(data, user_input)
        elif mode == "batch_knowledge_rules_prefs":
            await self._extract_batch_knowledge_rules_prefs(data, user_input)
        else:
            logger.warning("未知的 extraction_mode: %s", mode)

    async def _extract_batch_basic(self, data: IntakeData, user_input: str) -> None:
        """批量提取基本信息（Round 1）— 一次 LLM 调用提取全部基本字段。"""
        prompt = BATCH_BASIC_PROMPT.format(user_input=user_input)
        try:
            resp = await self._llm.chat(
                model_alias="haiku",
                system="你是业务信息提取专家。只输出合法 JSON，不要有其他内容。",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=500,
                agent_id="interviewer",
            )
            result = self._parse_json(resp.content)
            if not result or not isinstance(result, dict):
                # Fallback：至少保存原始描述
                data.industry_description = user_input.strip()
                return

            if result.get("company_name"):
                data.company_name = result["company_name"]
            if result.get("industry"):
                data.industry = result["industry"]
            if result.get("industry_description"):
                data.industry_description = result["industry_description"]
            if result.get("team_size"):
                raw_ts = str(result["team_size"])
                # 提取数字部分，如 "4人" → "4"，"约10" → "10"
                digits = re.sub(r"[^\d]", "", raw_ts)
                if digits:
                    data.team_size = int(digits)
                else:
                    data.team_size = raw_ts  # 保留原始值，_check_basic 会容错
            if result.get("priority_focus"):
                data.priority_focus = result["priority_focus"]

            logger.info("Round 1 批量提取完成: industry=%s, team=%s",
                        data.industry, data.team_size)
        except Exception as e:
            logger.warning("Round 1 批量提取失败: %s，保存原始描述", e)
            data.industry_description = user_input.strip()

    async def _extract_batch_roles_workflows(
        self, data: IntakeData, user_input: str
    ) -> None:
        """批量提取岗位和流程（Round 2）— 一次 LLM 调用同时提取全部。"""
        prompt = BATCH_ROLES_WORKFLOWS_PROMPT.format(user_input=user_input)
        try:
            # 使用 sonnet（标准模型）— 多实体多字段提取需要更强的理解能力
            resp = await self._llm.chat(
                model_alias="standard",
                system="你是业务信息提取专家。只输出合法 JSON，不要有其他内容。",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=3000,
                agent_id="interviewer",
            )
            result = self._parse_json(resp.content)
            if not result or not isinstance(result, dict):
                # Fallback：尝试用简单 prompt 提取角色列表
                await self._fallback_extract_roles(data, user_input)
                return

            # 提取角色
            roles = result.get("roles", [])
            if isinstance(roles, list) and roles:
                data.roles = []
                for r in roles:
                    if not r.get("name"):
                        continue
                    role = {"name": r["name"]}
                    for field in ("responsibilities", "daily_tasks", "skills_required",
                                  "decision_authority"):
                        if r.get(field):
                            role[field] = r[field]
                    if r.get("collaborates_with"):
                        collab = r["collaborates_with"]
                        role["collaborates_with"] = collab if isinstance(collab, list) else [collab]
                    data.roles.append(role)

            # 提取流程
            workflows = result.get("workflows", [])
            if isinstance(workflows, list) and workflows:
                data.core_workflows = []
                for w in workflows:
                    if not w.get("name"):
                        continue
                    wf = {"name": w["name"]}
                    for field in ("description", "trigger", "exceptions", "success_criteria"):
                        if w.get(field):
                            wf[field] = w[field]
                    if w.get("steps") and isinstance(w["steps"], list):
                        wf["steps"] = w["steps"]
                    data.core_workflows.append(wf)

            logger.info("Round 2 批量提取完成: %d 角色, %d 流程",
                        len(data.roles), len(data.core_workflows))
        except Exception as e:
            logger.warning("Round 2 批量提取失败: %s，尝试 fallback", e)
            await self._fallback_extract_roles(data, user_input)

    async def _fallback_extract_roles(self, data: IntakeData, user_input: str) -> None:
        """Fallback：用简单 prompt 仅提取角色名称列表。"""
        prompt = PARSE_ROLES_PROMPT.format(user_input=user_input)
        try:
            resp = await self._llm.chat(
                model_alias="haiku",
                system="只输出合法 JSON 数组。",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=1000,
                agent_id="interviewer",
            )
            roles = self._parse_json(resp.content)
            if isinstance(roles, list):
                data.roles = [
                    {"name": r.get("name", ""), "responsibilities": r.get("responsibilities", "")}
                    for r in roles
                    if r.get("name")
                ]
        except Exception as e:
            logger.warning("Fallback 岗位提取也失败: %s", e)

    async def _extract_batch_knowledge_rules_prefs(
        self, data: IntakeData, user_input: str
    ) -> None:
        """批量提取知识/规则/偏好（Round 3）— 一次 LLM 调用。"""
        # 跳过类信号（暂时跳过、没有、无等）
        skip_signals = ("暂时跳过", "跳过", "没有", "无", "暂无", "先不", "不需要")
        if user_input.strip() in skip_signals:
            logger.info("Round 3 用户选择跳过")
            return

        prompt = BATCH_KNOWLEDGE_RULES_PREFS_PROMPT.format(user_input=user_input)
        try:
            resp = await self._llm.chat(
                model_alias="haiku",
                system="你是业务信息提取专家。只输出合法 JSON，不要有其他内容。",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=1500,
                agent_id="interviewer",
            )
            result = self._parse_json(resp.content)
            if not result or not isinstance(result, dict):
                return

            # 知识来源
            sources = result.get("knowledge_sources", [])
            if isinstance(sources, list) and sources:
                data.knowledge_sources.extend(sources)

            # 术语表
            glossary = result.get("glossary", {})
            if isinstance(glossary, dict) and glossary:
                data.glossary.update(glossary)

            # 审批规则
            rules = result.get("approval_rules", [])
            if isinstance(rules, list) and rules:
                data.approval_rules.extend(rules)

            # 敏感信息
            sensitive = result.get("sensitive_info", [])
            if isinstance(sensitive, list) and sensitive:
                data.sensitive_info.extend(sensitive)

            # 沟通风格
            style = result.get("communication_style", "")
            if style:
                data.communication_style = style

            # 优先关注
            focus = result.get("priority_focus", "")
            if focus:
                data.priority_focus = focus

            logger.info("Round 3 批量提取完成: glossary=%d, rules=%d",
                        len(data.glossary), len(data.approval_rules))
        except Exception as e:
            logger.warning("Round 3 批量提取失败: %s", e)

    # ── 文档读取 ─────────────────────────────────────────

    @staticmethod
    def _read_document(file_path: str) -> str:
        """读取文档内容（支持 PDF、DOCX、MD、TXT）。"""
        path = Path(file_path)
        suffix = path.suffix.lower()

        try:
            if suffix == ".pdf":
                from pypdf import PdfReader
                reader = PdfReader(str(path))
                return "\n".join(page.extract_text() or "" for page in reader.pages)
            elif suffix == ".docx":
                from docx import Document
                doc = Document(str(path))
                return "\n".join(p.text for p in doc.paragraphs)
            elif suffix in (".md", ".txt", ".text"):
                return path.read_text(encoding="utf-8")
            elif suffix == ".yaml" or suffix == ".yml":
                return path.read_text(encoding="utf-8")
            else:
                logger.warning("不支持的文件格式: %s", suffix)
                return ""
        except Exception as e:
            logger.error("读取文档失败 %s: %s", file_path, e)
            return ""

    # ── 持久化 ───────────────────────────────────────────

    async def _save_session(
        self,
        session: BuildSession,
        state: dict,
        conversation: list[dict],
    ) -> None:
        """持久化会话到 SQLite。"""
        intake_json = json.dumps(self._intake_to_dict(session.intake_data), ensure_ascii=False)
        state_json = json.dumps(state, ensure_ascii=False)
        conv_json = json.dumps(conversation, ensure_ascii=False)

        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO builder_sessions
                   (session_id, phase, intake_json, state_json, conversation_json,
                    created_at, updated_at, org_id, user_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session.session_id,
                    session.phase.value,
                    intake_json,
                    state_json,
                    conv_json,
                    session.created_at,
                    session.updated_at,
                    session.org_id,
                    session.user_id,
                ),
            )
            await db.commit()

    async def _load_session(
        self, session_id: str
    ) -> tuple[BuildSession, dict, list[dict]]:
        """从 SQLite 加载会话。"""
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM builder_sessions WHERE session_id = ?",
                (session_id,),
            )
            row = await cursor.fetchone()

        if not row:
            raise ValueError(f"会话不存在: {session_id}")

        intake_data = self._dict_to_intake(json.loads(row["intake_json"]))
        state = json.loads(row["state_json"])
        conversation = json.loads(row["conversation_json"])

        session = BuildSession(
            session_id=row["session_id"],
            phase=BuildPhase(row["phase"]),
            intake_data=intake_data,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            org_id=row["org_id"] if "org_id" in row.keys() else "",
            user_id=row["user_id"] if "user_id" in row.keys() else "",
        )

        # ── 恢复 generated_profile ──
        gp_data = state.get("generated_profile")
        if gp_data and isinstance(gp_data, dict):
            session.generated_profile = GeneratedProfile(
                profile_yaml=gp_data.get("profile_yaml", ""),
                squads_yaml=gp_data.get("squads_yaml", ""),
                agents=gp_data.get("agents", {}),
                workflows=gp_data.get("workflows", {}),
                heartbeats_yaml=gp_data.get("heartbeats_yaml", ""),
                guardrails_yaml=gp_data.get("guardrails_yaml", ""),
                knowledge_docs=gp_data.get("knowledge_docs", []),
                industry_intelligence=gp_data.get("industry_intelligence", ""),
            )

        # ── 恢复 calibration_cases ──
        cal_data = state.get("calibration_cases")
        if cal_data and isinstance(cal_data, list):
            session.calibration_cases = [
                CalibrationCase(**c) for c in cal_data
                if isinstance(c, dict)
            ]

        # ── 恢复 review_notes ──
        session.review_notes = state.get("review_notes", [])

        return session, state, conversation

    # ── 完成度检查 ───────────────────────────────────────

    @staticmethod
    def _check_basic(data: IntakeData) -> bool:
        try:
            ts = int(data.team_size) if data.team_size else 0
        except (ValueError, TypeError):
            ts = 1 if data.team_size else 0  # 有值但非数字，视为已填
        return bool(data.industry_description and ts > 0)

    @staticmethod
    def _check_roles(data: IntakeData) -> bool:
        return len(data.roles) > 0 and all(r.get("name") for r in data.roles)

    @staticmethod
    def _check_workflows(data: IntakeData) -> bool:
        return len(data.core_workflows) > 0

    @staticmethod
    def _check_knowledge(data: IntakeData) -> bool:
        return bool(data.glossary or data.knowledge_sources)

    @staticmethod
    def _check_rules(data: IntakeData) -> bool:
        return bool(data.approval_rules or data.sensitive_info)

    @staticmethod
    def _check_preferences(data: IntakeData) -> bool:
        return bool(data.communication_style or data.priority_focus)

    # ── 工具方法 ─────────────────────────────────────────

    @staticmethod
    def _intake_to_dict(data: IntakeData) -> dict:
        """IntakeData → dict（用于 JSON 序列化）。"""
        return {
            "company_name": data.company_name,
            "industry": data.industry,
            "industry_description": data.industry_description,
            "team_size": data.team_size,
            "roles": data.roles,
            "core_workflows": data.core_workflows,
            "knowledge_sources": data.knowledge_sources,
            "glossary": data.glossary,
            "approval_rules": data.approval_rules,
            "sensitive_info": data.sensitive_info,
            "compliance_requirements": data.compliance_requirements,
            "budget_constraints": data.budget_constraints,
            "communication_style": data.communication_style,
            "language_preference": data.language_preference,
            "priority_focus": data.priority_focus,
        }

    @staticmethod
    def _dict_to_intake(d: dict) -> IntakeData:
        """dict → IntakeData。"""
        if not d:
            return IntakeData()
        return IntakeData(
            company_name=d.get("company_name", ""),
            industry=d.get("industry", ""),
            industry_description=d.get("industry_description", ""),
            team_size=d.get("team_size", 0) or 0,
            roles=d.get("roles") or [],
            core_workflows=d.get("core_workflows") or [],
            knowledge_sources=d.get("knowledge_sources") or [],
            glossary=d.get("glossary") or {},
            approval_rules=d.get("approval_rules") or [],
            sensitive_info=d.get("sensitive_info") or [],
            compliance_requirements=d.get("compliance_requirements") or [],
            budget_constraints=d.get("budget_constraints") or {},
            communication_style=d.get("communication_style", ""),
            language_preference=d.get("language_preference", "zh-CN"),
            priority_focus=d.get("priority_focus", ""),
        )

    @staticmethod
    def _parse_json(text: str) -> Any:
        """安全解析 JSON，处理 LLM 输出中的常见格式问题。"""
        text = text.strip()
        # 去掉 markdown 代码块
        if text.startswith("```"):
            lines = text.split("\n")
            # 去掉首行 ```json 和末行 ```
            lines = [l for l in lines if not l.strip().startswith("```")]
            text = "\n".join(lines)

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # 尝试找到第一个 { 或 [
            for i, c in enumerate(text):
                if c in ("{", "["):
                    # 从这里开始找匹配的结尾
                    bracket = "}" if c == "{" else "]"
                    for j in range(len(text) - 1, i, -1):
                        if text[j] == bracket:
                            try:
                                return json.loads(text[i : j + 1])
                            except json.JSONDecodeError:
                                break
                    break
            logger.warning("JSON 解析失败: %s", text[:200])
            return None
