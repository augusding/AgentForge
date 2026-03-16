"""
AgentForge V3 — BuilderEngine: 构建流程主控

串联所有 Builder 子模块，管理构建会话生命周期：
    create_session → intake → generate → review → calibrate → finalize → deploy

所有会话数据持久化到 SQLite。
Builder 自身的 Token 消耗也通过 TokenTracker 追踪。
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import TYPE_CHECKING

import aiosqlite

from builder.calibrator import ProfileCalibrator
from builder.exporter import ProfileExporter
from builder.generator import ProfileGenerator
from builder.intake import IntakeCollector
from builder.models import BuildPhase, BuildSession, GeneratedProfile
from builder.optimizer import ProfileOptimizer
from builder.validator import ProfileValidator

if TYPE_CHECKING:
    from builder.models import CalibrationCase, IntakeData

logger = logging.getLogger(__name__)


class BuilderEngine:
    """Profile 构建流程主控引擎。"""

    # 内存级生成任务状态追踪
    _generation_tasks: dict[str, dict] = {}

    def __init__(self, llm_client, forge_engine=None, db_path: str = "data/builder.db"):
        self._llm = llm_client
        self._forge_engine = forge_engine
        self._db_path = db_path

        # 初始化子模块
        self._intake = IntakeCollector(llm_client, db_path=db_path)
        self._generator = ProfileGenerator(llm_client)
        self._validator = ProfileValidator()
        self._calibrator = ProfileCalibrator(llm_client, forge_engine=forge_engine)
        self._exporter = ProfileExporter()
        self._optimizer = ProfileOptimizer(llm_client)

    # ── 会话管理 ─────────────────────────────────────────

    async def create_session(self, user_id: str = "api_client") -> dict:
        """
        创建新的构建会话。

        返回 dict: {session: dict, first_question, ui_type, ui_data}
        """
        session, first_question, ui_meta = await self._intake.start_interactive_session()
        logger.info("新建构建会话: %s (user=%s)", session.session_id, user_id)
        return {
            "session": self._session_to_dict(session),
            "first_question": first_question,
            "ui_type": ui_meta.get("ui_type", "text"),
            "ui_data": ui_meta.get("ui_data", {}),
        }

    async def get_session(self, session_id: str) -> BuildSession | None:
        """获取现有会话。"""
        try:
            session, _, _ = await self._intake._load_session(session_id)
            return session
        except (ValueError, Exception):
            return None

    async def list_sessions(self) -> list[dict]:
        """列出所有构建会话。"""
        await self._intake._ensure_db()
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT session_id, phase, created_at, updated_at FROM builder_sessions ORDER BY updated_at DESC"
            )
            rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    # ── 采集阶段 ─────────────────────────────────────────

    async def intake_interactive(self, session_id: str, user_input: str) -> tuple[BuildSession, str]:
        """
        交互式采集：处理用户输入，返回下一个问题。

        返回: (updated_session, next_question_or_summary)
        """
        session, response = await self._intake.process_user_response(session_id, user_input)
        return session, response

    async def intake_chat(self, session_id: str, user_input: str = "",
                          selection_type: str = "", selection_data: dict | None = None) -> dict:
        """
        统一采集入口 — 同时支持文本输入和结构化选择。

        前端发送:
          - 文本: {"message": "xxx"}
          - 选择: {"selection_type": "role_select", "selection_data": {...}}

        返回: {"session": dict, "response": str, "completed": bool,
                "ui_type": str, "ui_data": dict}
        """
        if selection_type and selection_data is not None:
            # 结构化选择（行业 / 角色 / 工作流）
            session, response, ui_meta = await self._intake.process_selection_response(
                session_id, selection_type, selection_data
            )
        else:
            # 传统文本输入
            session, response = await self._intake.process_user_response(session_id, user_input)
            # 加载 state 以获取当前 round 的 UI 信息
            _, state, _ = await self._intake._load_session(session_id)
            ui_meta = self._intake._get_round_ui_meta(state, session.intake_data)

            # ★ 防御：如果 ui_meta 为结构化选择但 response 是文本追问，
            #   调整 response 使其与 UI 类型一致
            ui_type = ui_meta.get("ui_type", "text")
            if ui_type == "role_select" and "角色" not in response:
                response = "请确认以下角色列表，您可以勾选需要的角色、取消不需要的，也可以添加新角色。"
                # 更新已保存的对话记录
                _, _s, conv = await self._intake._load_session(session_id)
                if conv and conv[-1]["role"] == "assistant":
                    conv[-1]["content"] = response
                    await self._intake._save_session(session, _s, conv)
            elif ui_type == "workflow_select" and "工作流" not in response:
                response = "请确认以下工作流列表，您可以勾选、删除或新增工作流。"
                _, _s, conv = await self._intake._load_session(session_id)
                if conv and conv[-1]["role"] == "assistant":
                    conv[-1]["content"] = response
                    await self._intake._save_session(session, _s, conv)

        completed = session.phase != BuildPhase.INTAKE
        return {
            "session": self._session_to_dict(session),
            "response": response,
            "completed": completed,
            "ui_type": ui_meta.get("ui_type", "text"),
            "ui_data": ui_meta.get("ui_data", {}),
        }

    def _session_to_dict(self, session: BuildSession) -> dict:
        """将 BuildSession 转为前端友好的 dict。"""
        status = self._intake.get_completion_status(session.intake_data)
        return {
            "session_id": session.session_id,
            "phase": session.phase.value,
            "created_at": session.created_at,
            "updated_at": session.updated_at,
            "intake_completion": status["overall"],
            "agent_count": len(session.intake_data.roles),
            "workflow_count": len(session.intake_data.core_workflows),
        }

    async def intake_from_docs(self, session_id: str, file_paths: list[str]) -> "IntakeData":
        """
        文档导入式采集。

        导入文档后合并到现有会话的 IntakeData 中。
        """
        imported_data = await self._intake.import_from_documents(file_paths)

        # 加载现有会话并合并数据
        session, state, conversation = await self._intake._load_session(session_id)
        self._merge_intake_data(session.intake_data, imported_data)
        session.updated_at = datetime.now().isoformat()
        await self._intake._save_session(session, state, conversation)

        return session.intake_data

    def get_intake_status(self, session: BuildSession) -> dict:
        """获取采集完成度。"""
        return self._intake.get_completion_status(session.intake_data)

    async def intake_status(self, session_id: str) -> dict:
        """获取采集状态（通过 session_id 加载）。"""
        session, state, _ = await self._intake._load_session(session_id)
        status = self._intake.get_completion_status(session.intake_data)
        ui_meta = self._intake._get_round_ui_meta(state, session.intake_data)
        return {
            "session_id": session_id,
            "phase": session.phase.value,
            "overall": status["overall"],
            "dimensions": status["dimensions"],
            "current_round": state.get("current_round", 1),
            "ui_type": ui_meta.get("ui_type", "text"),
            "ui_data": ui_meta.get("ui_data", {}),
        }

    def get_intake_summary(self, session: BuildSession) -> str:
        """获取采集数据摘要。"""
        return self._intake.generate_summary(session.intake_data)

    # ── 生成阶段 ─────────────────────────────────────────

    async def generate_profile(self, session_id: str) -> tuple[BuildSession, list[dict]]:
        """
        生成 Profile 配置。

        返回: (session, validation_issues)
        """
        session, state, conversation = await self._intake._load_session(session_id)

        if session.phase not in (BuildPhase.INTAKE, BuildPhase.GENERATION):
            logger.warning("会话 %s 不在采集/生成阶段: %s", session_id, session.phase)

        # 生成
        logger.info("开始生成 Profile: session=%s", session_id)
        profile = await self._generator.generate(session.intake_data)
        session.generated_profile = profile
        session.phase = BuildPhase.REVIEW

        # 校验
        issues = self._validator.validate(profile)
        errors = [i for i in issues if i["level"] == "error"]

        if errors:
            logger.warning("Profile 校验发现 %d 个错误", len(errors))
            # 尝试自动修复严重问题
            profile = await self._auto_fix_errors(profile, errors)
            session.generated_profile = profile
            # 重新校验
            issues = self._validator.validate(profile)

        # 保存
        await self._save_profile_to_session(session, state, conversation)

        logger.info(
            "Profile 生成完成: %d agents, %d workflows, %d issues",
            len(profile.agents),
            len(profile.workflows),
            len(issues),
        )

        return session, issues

    # ── 异步生成 + 进度追踪 ───────────────────────────────

    async def start_generation(self, session_id: str) -> dict:
        """启动异步生成，立即返回状态。"""
        existing = self._generation_tasks.get(session_id)
        if existing and existing["status"] == "running":
            return existing

        status = {
            "status": "running",
            "step": "初始化",
            "progress": 0,
            "steps_detail": [],
            "error": None,
        }
        self._generation_tasks[session_id] = status
        asyncio.create_task(self._run_generation(session_id))
        return status

    async def _run_generation(self, session_id: str) -> None:
        """后台执行生成流程，更新进度状态。"""
        status = self._generation_tasks[session_id]
        try:
            session, state, conversation = await self._intake._load_session(session_id)

            if session.phase not in (BuildPhase.INTAKE, BuildPhase.GENERATION):
                logger.warning("会话 %s 不在采集/生成阶段: %s", session_id, session.phase)

            def on_progress(step: str, progress: int, detail: str = ""):
                status["step"] = step
                status["progress"] = progress
                if detail:
                    status["steps_detail"].append(detail)

            on_progress("开始生成", 5)

            profile = await self._generator.generate(
                session.intake_data, on_progress=on_progress
            )
            session.generated_profile = profile
            session.phase = BuildPhase.REVIEW

            on_progress("验证配置", 90)
            issues = self._validator.validate(profile)
            errors = [i for i in issues if i["level"] == "error"]

            if errors:
                logger.warning("Profile 校验发现 %d 个错误，尝试自动修复", len(errors))
                profile = await self._auto_fix_errors(profile, errors)
                session.generated_profile = profile
                issues = self._validator.validate(profile)

            await self._save_profile_to_session(session, state, conversation)

            on_progress("完成", 100,
                        f"生成 {len(profile.agents)} 个 Agent, "
                        f"{len(profile.workflows)} 条工作流")

            status["status"] = "completed"
            status["issues"] = issues

            logger.info(
                "异步生成完成: session=%s, %d agents, %d workflows, %d issues",
                session_id, len(profile.agents), len(profile.workflows), len(issues),
            )
        except Exception as e:
            logger.exception("异步生成失败: session=%s", session_id)
            status["status"] = "failed"
            status["error"] = str(e)

    def get_generation_status(self, session_id: str) -> dict | None:
        """查询生成进度。"""
        return self._generation_tasks.get(session_id)

    async def update_agent(
        self, session_id: str, agent_id: str, yaml_content: str,
    ) -> dict:
        """
        更新指定 Agent 的 YAML 配置。

        Returns:
            {"success": True, "agent_id": agent_id}
        Raises:
            ValueError: 会话或 Agent 不存在
        """
        session, state, conversation = await self._intake._load_session(session_id)

        if not session.generated_profile:
            raise ValueError(f"会话 {session_id} 尚未生成 Profile")

        if agent_id not in session.generated_profile.agents:
            raise ValueError(f"Agent {agent_id} 不存在于会话 {session_id}")

        session.generated_profile.agents[agent_id] = yaml_content
        await self._save_profile_to_session(session, state, conversation)
        logger.info("Agent %s 已更新 (session=%s)", agent_id, session_id)
        return {"success": True, "agent_id": agent_id}

    async def regenerate_agent(
        self, session_id: str, agent_id: str, instruction: str = "",
    ) -> dict:
        """
        重新生成指定 Agent 的 YAML 配置（可附带自然语言修改指令）。

        Returns:
            {"success": True, "agent_id": agent_id, "yaml": new_yaml}
        Raises:
            ValueError: 会话或 Agent 不存在
        """
        session, state, conversation = await self._intake._load_session(session_id)

        if not session.generated_profile:
            raise ValueError(f"会话 {session_id} 尚未生成 Profile")

        if agent_id not in session.generated_profile.agents:
            raise ValueError(f"Agent {agent_id} 不存在于会话 {session_id}")

        current_yaml = session.generated_profile.agents[agent_id]

        if instruction:
            # 使用 LLM 根据指令修改 Agent YAML
            prompt = (
                "你是 AI Agent 配置工程师。请根据用户的修改指令，修改以下 Agent YAML 配置。\n"
                "只返回修改后的完整 YAML，不要添加任何解释。\n\n"
                f"## 用户修改指令\n{instruction}\n\n"
                f"## 当前 Agent YAML\n```yaml\n{current_yaml}\n```\n\n"
                "## 修改后的 YAML（直接输出，不要 ```yaml 包裹）"
            )
            try:
                response = await self._llm.chat(
                    messages=[{"role": "user", "content": prompt}],
                    model="standard",
                )
                new_yaml = response.get("content", "").strip()
                # 去掉可能的 markdown 包裹
                if new_yaml.startswith("```"):
                    lines = new_yaml.split("\n")
                    lines = [l for l in lines if not l.strip().startswith("```")]
                    new_yaml = "\n".join(lines).strip()
                if not new_yaml:
                    new_yaml = current_yaml
            except Exception as e:
                logger.error("LLM 修改 Agent 失败: %s", e)
                new_yaml = current_yaml
        else:
            # 无指令时重新生成
            new_yaml = await self._generator.regenerate_single_agent(
                session.intake_data, agent_id, current_yaml,
            ) if hasattr(self._generator, 'regenerate_single_agent') else current_yaml

        session.generated_profile.agents[agent_id] = new_yaml
        await self._save_profile_to_session(session, state, conversation)
        logger.info("Agent %s 已重新生成 (session=%s)", agent_id, session_id)
        return {"success": True, "agent_id": agent_id, "yaml": new_yaml}

    async def _auto_fix_errors(
        self, profile: GeneratedProfile, errors: list[dict]
    ) -> GeneratedProfile:
        """尝试自动修复校验错误。"""
        for error in errors:
            field = error.get("field", "")
            msg = error.get("message", "")

            # soul_core 过长：用 LLM 压缩
            if "soul_core" in field and "超过" in msg:
                agent_id = field.split("/")[1] if "/" in field else ""
                if agent_id and agent_id in profile.agents:
                    profile.agents[agent_id] = await self._fix_soul_core(
                        agent_id, profile.agents[agent_id]
                    )

        return profile

    async def _fix_soul_core(self, agent_id: str, agent_yaml: str) -> str:
        """用 LLM 压缩过长的 soul_core。"""
        import yaml as _yaml
        try:
            data = _yaml.safe_load(agent_yaml)
            soul_core = data.get("soul_core", "")
            if len(soul_core) <= 50:
                return agent_yaml

            response = await self._llm.chat(
                model_alias="haiku",
                system="将以下 soul_core 压缩到50字以内，保留核心含义。只输出压缩后的文本。",
                messages=[{"role": "user", "content": soul_core}],
                temperature=0.2,
                max_tokens=80,
                agent_id="profile-builder",
            )

            new_core = response.content.strip().strip('"').strip("'")
            if len(new_core) <= 50:
                data["soul_core"] = new_core
                return _yaml.dump(data, allow_unicode=True, default_flow_style=False, sort_keys=False)
        except Exception as e:
            logger.warning("修复 soul_core 失败(%s): %s", agent_id, e)

        return agent_yaml

    # ── 校准阶段 ─────────────────────────────────────────

    async def get_suggested_cases(self, session_id: str) -> list[dict]:
        """
        基于采集数据生成推荐的校准用例。

        从 intake_data 的 workflows 和 roles 中提取真实业务场景，
        返回适合当前行业和业务的校准用例建议。
        """
        session, _state, _conv = await self._intake._load_session(session_id)
        intake = session.intake_data
        cases: list[dict] = []

        industry = intake.industry or "通用"
        company = intake.company_name or "企业"

        # ── 从工作流中提取用例 ──
        for wf in intake.core_workflows:
            name = wf.get("name", "")
            if not name:
                continue
            trigger = wf.get("trigger", "")
            description = wf.get("description", "")
            success_criteria = wf.get("success_criteria", "")
            steps = wf.get("steps", [])

            # 构建测试指令
            instruction = f"执行「{name}」流程"
            if trigger:
                instruction += f"（触发条件：{trigger}）"

            # 构建期望行为
            expected_parts = []
            if description:
                expected_parts.append(description)
            if steps:
                step_names = [s.get("action", "") for s in steps if isinstance(s, dict) and s.get("action")]
                if step_names:
                    expected_parts.append(f"应依次完成：{'、'.join(step_names[:5])}")
            if success_criteria:
                expected_parts.append(f"成功标准：{success_criteria}")
            expected = "。".join(expected_parts) if expected_parts else f"按照{name}流程标准执行"

            # 构建关键词
            keywords = [name]
            for s in steps:
                if isinstance(s, dict):
                    if s.get("action"):
                        keywords.append(s["action"])
                    if s.get("output"):
                        keywords.append(s["output"])

            cases.append({
                "instruction": instruction,
                "expected_behavior": expected,
                "expected_output_keywords": ",".join(keywords[:6]),
                "source": "workflow",
            })

        # ── 从角色中提取用例 ──
        for role in intake.roles:
            name = role.get("name", "")
            if not name:
                continue
            responsibilities = role.get("responsibilities", "")
            daily_tasks = role.get("daily_tasks", "")
            tools = role.get("tools_used", "")
            experience = role.get("experience_tips", "")

            if daily_tasks:
                instruction = f"作为{company}的{name}，请{daily_tasks.split('。')[0].split('，')[0]}"
            elif responsibilities:
                instruction = f"作为{company}的{name}，请{responsibilities.split('。')[0].split('，')[0]}"
            else:
                continue

            expected = responsibilities or daily_tasks
            keywords = [name]
            if tools:
                keywords.extend(t.strip() for t in tools.replace("，", ",").split(",") if t.strip())

            cases.append({
                "instruction": instruction,
                "expected_behavior": expected,
                "expected_output_keywords": ",".join(keywords[:6]),
                "source": "role",
            })

        # ── 如果采集数据不足，添加行业通用用例 ──
        if len(cases) < 2:
            cases.append({
                "instruction": f"分析{industry}行业的当前市场趋势和{company}的竞争优势",
                "expected_behavior": f"应从行业规模、增长趋势、主要竞争者、{company}的差异化优势等维度进行分析",
                "expected_output_keywords": f"{industry},市场趋势,竞争优势,{company}",
                "source": "industry",
            })
            cases.append({
                "instruction": f"为{company}制定一份{industry}行业的客户服务改进方案",
                "expected_behavior": f"应结合{industry}行业特点，从服务流程、客户体验、效率提升等方面提出具体改进建议",
                "expected_output_keywords": f"客户服务,改进方案,{industry},{company}",
                "source": "industry",
            })

        return cases[:5]

    async def calibrate(
        self, session_id: str, cases: list["CalibrationCase"]
    ) -> tuple[BuildSession, dict]:
        """
        用真实场景校准 Profile。

        返回: (session, calibration_report)
        """
        session, state, conversation = await self._intake._load_session(session_id)

        if not session.generated_profile:
            raise ValueError("必须先生成 Profile 才能校准")

        session.phase = BuildPhase.CALIBRATION
        session = await self._calibrator.run_calibration(session, cases)

        # 生成校准报告
        report = await self._calibrator.generate_calibration_report(session)

        # 保存
        await self._save_profile_to_session(session, state, conversation)

        return session, report

    # ── 定稿与导出 ───────────────────────────────────────

    async def finalize(self, session_id: str, output_dir: str = "") -> tuple[str, dict]:
        """
        定稿并导出 Profile。

        返回: (output_path, export_summary)
        """
        session, state, conversation = await self._intake._load_session(session_id)

        if not session.generated_profile:
            raise ValueError("必须先生成 Profile 才能定稿")

        session.phase = BuildPhase.FINALIZED
        session.updated_at = datetime.now().isoformat()

        # 确定输出目录
        if not output_dir:
            output_dir = f"profiles/_builder_output/{session.session_id}"

        # 导出
        output_path = self._exporter.export(session, output_dir)
        summary = self._exporter.get_export_summary(session)

        # 保存
        await self._save_profile_to_session(session, state, conversation)

        logger.info("Profile 定稿导出: %s", output_path)
        return output_path, summary

    async def export_zip(self, session_id: str) -> bytes:
        """导出为 ZIP。"""
        session, _, _ = await self._intake._load_session(session_id)
        if not session.generated_profile:
            raise ValueError("必须先生成 Profile 才能导出")
        return self._exporter.export_as_zip(session)

    # ── 部署 ─────────────────────────────────────────────

    async def deploy(self, session_id: str, profile_dir: str = "", org_id: str = "") -> dict:
        """
        部署 Profile 到 ForgeEngine。

        两条独立部署路径（任一成功即标记为 DEPLOYED）：
        1. DB 部署：写入 org_agents / org_workflows 等表（org 用户主路径）
        2. YAML 部署：导出到 profiles/{name}/ + ForgeEngine.reload（全局路径）

        返回: {deployed: bool, profile_name: str, message: str}
        """
        session, state, conversation = await self._intake._load_session(session_id)

        if not session.generated_profile:
            raise ValueError("必须先生成 Profile 才能部署")

        # 预处理: 规范化所有 YAML 字符串中的智能引号（LLM 常见输出问题）
        from builder.exporter import ProfileExporter
        gp = session.generated_profile
        if gp.profile_yaml:
            gp.profile_yaml = ProfileExporter._normalize_smart_quotes(gp.profile_yaml)
        if gp.squads_yaml:
            gp.squads_yaml = ProfileExporter._normalize_smart_quotes(gp.squads_yaml)
        if gp.heartbeats_yaml:
            gp.heartbeats_yaml = ProfileExporter._normalize_smart_quotes(gp.heartbeats_yaml)
        if gp.guardrails_yaml:
            gp.guardrails_yaml = ProfileExporter._normalize_smart_quotes(gp.guardrails_yaml)
        gp.agents = {k: ProfileExporter._normalize_smart_quotes(v) for k, v in gp.agents.items()}
        gp.workflows = {k: ProfileExporter._normalize_smart_quotes(v) for k, v in gp.workflows.items()}

        # 从 profile.yaml 提取 profile_name（行业名）
        profile_name = self._exporter._extract_profile_name(gp.profile_yaml)

        if not self._forge_engine:
            session.phase = BuildPhase.FINALIZED
            await self._save_profile_to_session(session, state, conversation)
            return {
                "deployed": False,
                "profile_name": profile_name,
                "profile_dir": "",
                "message": "ForgeEngine 不可用，无法部署",
            }

        db_ok = False
        yaml_ok = False
        errors: list[str] = []

        # ── 路径 1: DB 部署（org 用户主路径） ──
        org_id = org_id or session.org_id or ""
        if org_id and hasattr(self._forge_engine, "_memory_store") and self._forge_engine._memory_store:
            try:
                db_stats = await self._exporter.deploy_to_db(
                    session, org_id, self._forge_engine._memory_store
                )
                db_ok = True
                logger.info("Profile DB 部署成功: org=%s, %s", org_id, db_stats)

                # 清除 OrgProfileLoader 缓存
                if hasattr(self._forge_engine, "_org_profile_loader") and self._forge_engine._org_profile_loader:
                    self._forge_engine._org_profile_loader.invalidate(org_id)
            except Exception as e:
                logger.exception("DB deploy failed for org %s", org_id)
                errors.append(f"DB 部署失败: {e}")

        # ── 路径 2: YAML 文件导出 + ForgeEngine 热加载 ──
        if not profile_dir:
            profile_dir = f"profiles/{profile_name}"

        try:
            self._exporter.export(session, profile_dir)
            self._forge_engine.reload(profile_name)
            yaml_ok = True
            logger.info("Profile YAML 热加载成功: %s", profile_name)
        except Exception as e:
            logger.warning("YAML deploy/reload failed for %s: %s", profile_name, e)
            errors.append(f"YAML 加载失败: {e}")
            # 仍然导出文件（供下载），但不算部署成功
            try:
                self._exporter.export(session, profile_dir)
            except Exception:
                pass

        # ── 判定部署结果 ──
        deployed = db_ok or yaml_ok

        if deployed:
            session.phase = BuildPhase.DEPLOYED
            await self._save_profile_to_session(session, state, conversation)

            detail_parts = []
            if db_ok:
                detail_parts.append("DB")
            if yaml_ok:
                detail_parts.append("YAML")
            detail = " + ".join(detail_parts)

            logger.info(
                "Profile 已部署 [%s]: profile_name=%s, agents=%d, workflows=%d",
                detail, profile_name,
                len(session.generated_profile.agents),
                len(session.generated_profile.workflows),
            )

            msg = f"Profile '{profile_name}' 已部署（{detail}）"
            if errors:
                msg += f"，部分警告: {'; '.join(errors)}"

            return {
                "deployed": True,
                "profile_name": profile_name,
                "profile_dir": profile_dir,
                "message": msg,
            }
        else:
            return {
                "deployed": False,
                "profile_name": profile_name,
                "profile_dir": profile_dir,
                "message": f"部署失败: {'; '.join(errors)}",
            }

    # ── 优化 ─────────────────────────────────────────────

    async def analyze_deployed_profile(self, profile_name: str, days: int = 30) -> dict:
        """分析已部署 Profile 的运行数据。"""
        return await self._optimizer.analyze_feedback(profile_name, days)

    async def suggest_improvements(self, profile_name: str) -> list[dict]:
        """获取优化建议。"""
        return await self._optimizer.suggest_improvements(profile_name)

    async def apply_improvement(self, profile_name: str, suggestion: dict) -> dict:
        """应用优化建议。"""
        return await self._optimizer.apply_improvement(profile_name, suggestion)

    # ── 持久化 ───────────────────────────────────────────

    async def _save_profile_to_session(
        self,
        session: BuildSession,
        state: dict,
        conversation: list[dict],
    ) -> None:
        """将含 GeneratedProfile 的会话保存到 SQLite。"""
        import yaml as _yaml

        intake_json = json.dumps(
            self._intake._intake_to_dict(session.intake_data), ensure_ascii=False
        )

        # 将 GeneratedProfile 序列化到 state 中
        if session.generated_profile:
            state["generated_profile"] = {
                "profile_yaml": session.generated_profile.profile_yaml,
                "squads_yaml": session.generated_profile.squads_yaml,
                "agents": session.generated_profile.agents,
                "workflows": session.generated_profile.workflows,
                "heartbeats_yaml": session.generated_profile.heartbeats_yaml,
                "guardrails_yaml": session.generated_profile.guardrails_yaml,
                "knowledge_docs": session.generated_profile.knowledge_docs,
            }

        # 序列化 calibration_cases
        if session.calibration_cases:
            state["calibration_cases"] = [
                {
                    "instruction": c.instruction,
                    "expected_behavior": c.expected_behavior,
                    "expected_output_keywords": c.expected_output_keywords,
                    "actual_result": c.actual_result,
                    "score": c.score,
                    "feedback": c.feedback,
                    "adjustments": c.adjustments,
                }
                for c in session.calibration_cases
            ]
        state["calibration_rounds"] = session.calibration_rounds
        state["review_notes"] = session.review_notes

        state_json = json.dumps(state, ensure_ascii=False)
        conv_json = json.dumps(conversation, ensure_ascii=False)

        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO builder_sessions
                   (session_id, phase, intake_json, state_json, conversation_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    session.session_id,
                    session.phase.value,
                    intake_json,
                    state_json,
                    conv_json,
                    session.created_at,
                    session.updated_at or datetime.now().isoformat(),
                ),
            )
            await db.commit()

    @staticmethod
    def _merge_intake_data(existing: "IntakeData", imported: "IntakeData") -> None:
        """合并两个 IntakeData（imported 的非空字段覆盖 existing）。"""
        if imported.company_name and not existing.company_name:
            existing.company_name = imported.company_name
        if imported.industry and not existing.industry:
            existing.industry = imported.industry
        if imported.industry_description and not existing.industry_description:
            existing.industry_description = imported.industry_description
        if imported.team_size and not existing.team_size:
            existing.team_size = imported.team_size

        # 追加不重复的角色
        existing_role_names = {r.get("name") for r in existing.roles}
        for role in imported.roles:
            if role.get("name") not in existing_role_names:
                existing.roles.append(role)

        # 追加不重复的流程
        existing_wf_names = {w.get("name") for w in existing.core_workflows}
        for wf in imported.core_workflows:
            if wf.get("name") not in existing_wf_names:
                existing.core_workflows.append(wf)

        # 合并知识
        existing.knowledge_sources.extend(imported.knowledge_sources)
        existing.glossary.update(imported.glossary)

        # 合并规则
        existing.approval_rules.extend(imported.approval_rules)
        for s in imported.sensitive_info:
            if s not in existing.sensitive_info:
                existing.sensitive_info.append(s)
        for c in imported.compliance_requirements:
            if c not in existing.compliance_requirements:
                existing.compliance_requirements.append(c)

        # 偏好
        if imported.communication_style and not existing.communication_style:
            existing.communication_style = imported.communication_style
        if imported.priority_focus and not existing.priority_focus:
            existing.priority_focus = imported.priority_focus
