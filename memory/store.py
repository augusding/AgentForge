"""
AgentForge V3 — 记忆存储

基于 aiosqlite 的 Agent 私有记忆存储。
支持短期/长期记忆、重要度评分、按 Agent 隔离。
"""

from __future__ import annotations

import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

import aiosqlite

from core.models import MemoryEntry

logger = logging.getLogger(__name__)

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    content TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'short_term',
    importance REAL NOT NULL DEFAULT 0.5,
    mission_id TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    decay_weight REAL NOT NULL DEFAULT 1.0,
    embedding_id TEXT DEFAULT '',
    category TEXT DEFAULT 'insight',
    source TEXT DEFAULT 'auto_extract',
    importance_label TEXT DEFAULT 'medium',
    scope TEXT DEFAULT 'private',
    related_to TEXT,
    is_distilled INTEGER DEFAULT 0,
    distilled_into TEXT,
    access_count INTEGER DEFAULT 0,
    last_accessed_at TEXT
)
"""

CREATE_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_mem_agent ON memories(agent_id)",
    "CREATE INDEX IF NOT EXISTS idx_mem_type ON memories(agent_id, type)",
    "CREATE INDEX IF NOT EXISTS idx_mem_importance ON memories(agent_id, importance DESC)",
    "CREATE INDEX IF NOT EXISTS idx_mem_created ON memories(created_at DESC)",
]

# V3.2: 新列索引（迁移后创建）
CREATE_INDEX_V32_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_mem_source ON memories(agent_id, source)",
    "CREATE INDEX IF NOT EXISTS idx_mem_distilled ON memories(agent_id, is_distilled)",
]

# V3.2: 操作日志表
CREATE_OPERATION_LOGS_SQL = """
CREATE TABLE IF NOT EXISTS operation_logs (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    mission_id TEXT,
    tool_name TEXT NOT NULL,
    parameters TEXT,
    risk_level INTEGER,
    risk_label TEXT,
    risk_reason TEXT,
    status TEXT,
    result TEXT,
    created_at TEXT DEFAULT (datetime('now'))
)
"""

CREATE_OPERATION_LOGS_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_op_logs_agent ON operation_logs(agent_id)",
    "CREATE INDEX IF NOT EXISTS idx_op_logs_risk ON operation_logs(risk_level)",
    "CREATE INDEX IF NOT EXISTS idx_op_logs_time ON operation_logs(created_at)",
]

# V3.2: Playbook 经验规则表
CREATE_PLAYBOOK_SQL = """
CREATE TABLE IF NOT EXISTS playbook (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    rule TEXT NOT NULL,
    context TEXT DEFAULT '',
    evidence TEXT DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    confidence REAL DEFAULT 0.5,
    applied_count INTEGER DEFAULT 0,
    success_count INTEGER DEFAULT 0,
    status TEXT DEFAULT 'active'
)
"""

CREATE_PLAYBOOK_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_pb_agent ON playbook(agent_id)",
    "CREATE INDEX IF NOT EXISTS idx_pb_status ON playbook(agent_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_pb_confidence ON playbook(agent_id, confidence DESC)",
]

# V3.2: 新增字段迁移（ALTER TABLE，兼容已有数据库）
MIGRATION_COLUMNS = [
    ("category", "TEXT DEFAULT 'insight'"),
    ("source", "TEXT DEFAULT 'auto_extract'"),
    ("importance_label", "TEXT DEFAULT 'medium'"),
    ("scope", "TEXT DEFAULT 'private'"),
    ("related_to", "TEXT"),
    ("is_distilled", "INTEGER DEFAULT 0"),
    ("distilled_into", "TEXT"),
    ("access_count", "INTEGER DEFAULT 0"),
    ("last_accessed_at", "TEXT"),
    # V7.8: 用户级隔离
    ("org_id", "TEXT DEFAULT ''"),
    ("user_id", "TEXT DEFAULT ''"),
]

# V7.8: playbook 表迁移列
PLAYBOOK_MIGRATION_COLUMNS = [
    ("org_id", "TEXT DEFAULT ''"),
    ("user_id", "TEXT DEFAULT ''"),
]


class MemoryStore:
    """
    Agent 私有记忆存储。

    用法:
        store = MemoryStore("data/memories.db")
        await store.init()
        await store.store("ceo", "今日销售额12345 USD", importance=0.8)
        memories = await store.get_short_term("ceo", limit=10)
    """

    def __init__(self, db_path: str = "data/memories.db"):
        self.db_path = db_path
        self._initialized = False

    @asynccontextmanager
    async def _connect(self):
        """P2 Task 1: 返回配置好 PRAGMA 的 aiosqlite 连接。"""
        db = await aiosqlite.connect(self.db_path)
        try:
            await db.execute("PRAGMA busy_timeout=5000")
            yield db
        finally:
            await db.close()

    async def init(self) -> None:
        """初始化数据库表（含 V3.2 迁移）。"""
        if self._initialized:
            return
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        async with self._connect() as db:
            # P2 Task 1: 数据库性能优化
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA synchronous=NORMAL")
            await db.execute("PRAGMA cache_size=-8000")   # 8MB cache
            await db.execute("PRAGMA foreign_keys=ON")
            # 核心 memories 表
            await db.execute(CREATE_TABLE_SQL)
            for sql in CREATE_INDEX_SQL:
                await db.execute(sql)

            # V3.2: 对已有数据库做字段迁移（ALTER TABLE 如果列不存在）
            try:
                cursor = await db.execute("PRAGMA table_info(memories)")
                existing_cols = {row[1] for row in await cursor.fetchall()}
                for col_name, col_def in MIGRATION_COLUMNS:
                    if col_name not in existing_cols:
                        await db.execute(f"ALTER TABLE memories ADD COLUMN {col_name} {col_def}")
                        logger.info("迁移: memories 表新增列 %s", col_name)
            except Exception as e:
                logger.warning("memories 表迁移跳过: %s", e)

            # V3.2: 新列索引（迁移后创建）
            for sql in CREATE_INDEX_V32_SQL:
                await db.execute(sql)

            # V3.2: 操作日志表
            await db.execute(CREATE_OPERATION_LOGS_SQL)
            for sql in CREATE_OPERATION_LOGS_INDEX_SQL:
                await db.execute(sql)

            # V3.2: Playbook 表
            await db.execute(CREATE_PLAYBOOK_SQL)
            for sql in CREATE_PLAYBOOK_INDEX_SQL:
                await db.execute(sql)

            # V7.8: Playbook 用户隔离迁移
            try:
                cursor = await db.execute("PRAGMA table_info(playbook)")
                pb_cols = {row[1] for row in await cursor.fetchall()}
                for col_name, col_def in PLAYBOOK_MIGRATION_COLUMNS:
                    if col_name not in pb_cols:
                        await db.execute(f"ALTER TABLE playbook ADD COLUMN {col_name} {col_def}")
                        logger.info("迁移: playbook 表新增列 %s", col_name)
            except Exception as e:
                logger.warning("playbook 表迁移跳过: %s", e)

            # V4: Skill Records 表（技能熟练度追踪）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS skill_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent_id TEXT NOT NULL,
                    skill_id TEXT NOT NULL,
                    quality_score REAL NOT NULL,
                    duration REAL NOT NULL DEFAULT 0.0,
                    token_cost INTEGER NOT NULL DEFAULT 0,
                    mission_id TEXT NOT NULL DEFAULT '',
                    step_id TEXT NOT NULL DEFAULT '',
                    level_at_time INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
            """)
            for sql in [
                "CREATE INDEX IF NOT EXISTS idx_sr_agent_skill ON skill_records(agent_id, skill_id)",
                "CREATE INDEX IF NOT EXISTS idx_sr_created ON skill_records(created_at DESC)",
                "CREATE INDEX IF NOT EXISTS idx_sr_mission ON skill_records(mission_id)",
            ]:
                await db.execute(sql)

            # V4: Soul Suggestions 表（Soul 演化建议）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS soul_suggestions (
                    id TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    suggestion_type TEXT NOT NULL,
                    target_field TEXT NOT NULL,
                    current_value TEXT DEFAULT '',
                    suggested_value TEXT NOT NULL,
                    reasoning TEXT NOT NULL,
                    evidence TEXT DEFAULT '[]',
                    confidence REAL DEFAULT 0.5,
                    status TEXT DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                )
            """)
            for sql in [
                "CREATE INDEX IF NOT EXISTS idx_ss_agent ON soul_suggestions(agent_id)",
                "CREATE INDEX IF NOT EXISTS idx_ss_status ON soul_suggestions(status)",
                "CREATE INDEX IF NOT EXISTS idx_ss_created ON soul_suggestions(created_at DESC)",
            ]:
                await db.execute(sql)

            # V4: Skill Suggestions 表（技能自动发现）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS skill_suggestions (
                    id TEXT PRIMARY KEY,
                    suggested_name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    required_tools TEXT DEFAULT '[]',
                    methodology TEXT DEFAULT '',
                    evidence_missions TEXT DEFAULT '[]',
                    occurrences INTEGER DEFAULT 0,
                    confidence REAL DEFAULT 0.5,
                    status TEXT DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                )
            """)
            for sql in [
                "CREATE INDEX IF NOT EXISTS idx_sks_status ON skill_suggestions(status)",
                "CREATE INDEX IF NOT EXISTS idx_sks_created ON skill_suggestions(created_at DESC)",
            ]:
                await db.execute(sql)

            # V5: Tool Marketplace 表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS tool_translations (
                    registry_name TEXT PRIMARY KEY,
                    name_zh TEXT NOT NULL,
                    description_zh TEXT NOT NULL,
                    original_description TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS installed_mcp_servers (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    registry_name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    name_zh TEXT DEFAULT '',
                    description_zh TEXT DEFAULT '',
                    package_identifier TEXT NOT NULL,
                    registry_type TEXT NOT NULL DEFAULT 'npm',
                    command TEXT NOT NULL,
                    args TEXT NOT NULL DEFAULT '[]',
                    env TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'installed',
                    installed_at TEXT NOT NULL DEFAULT (datetime('now')),
                    security_report TEXT DEFAULT '{}'
                )
            """)
            for sql in [
                "CREATE INDEX IF NOT EXISTS idx_mcp_srv_name ON installed_mcp_servers(name)",
                "CREATE INDEX IF NOT EXISTS idx_mcp_srv_status ON installed_mcp_servers(status)",
            ]:
                await db.execute(sql)

            # V5.1: Agent-Tool 亲和关系表（智能工具注入）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS agent_tool_affinity (
                    agent_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    tool_source TEXT NOT NULL DEFAULT 'mcp',
                    usage_count INTEGER NOT NULL DEFAULT 0,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    fail_count INTEGER NOT NULL DEFAULT 0,
                    last_used_at TEXT,
                    first_used_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (agent_id, tool_name)
                )
            """)
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_affinity_agent "
                "ON agent_tool_affinity(agent_id)"
            )

            # V5.2: 对话消息表（多轮会话上下文）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS conversation_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    agent_id TEXT DEFAULT '',
                    agent_name TEXT DEFAULT '',
                    model_used TEXT DEFAULT '',
                    tokens_used INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    org_id TEXT DEFAULT ''
                )
            """)
            for sql in [
                "CREATE INDEX IF NOT EXISTS idx_conv_session ON conversation_messages(session_id, created_at)",
                "CREATE INDEX IF NOT EXISTS idx_conv_created ON conversation_messages(created_at DESC)",
            ]:
                await db.execute(sql)

            # V6.4: 用户表（登录系统）
            await db.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    display_name TEXT DEFAULT '',
                    role TEXT DEFAULT 'user',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    last_login_at TEXT
                )
            """)
            await db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username)"
            )

            # V8: 安全迁移 — 添加 must_change_password 列
            try:
                await db.execute(
                    "ALTER TABLE users ADD COLUMN must_change_password INTEGER DEFAULT 0"
                )
            except Exception:
                pass  # 列已存在

            # V7: 会话标题表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS chat_sessions (
                    session_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    user_id TEXT DEFAULT '',
                    org_id TEXT DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
            """)

            # V7: 通知表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT DEFAULT '',
                    type TEXT NOT NULL DEFAULT 'info',
                    title TEXT NOT NULL DEFAULT '',
                    message TEXT DEFAULT '',
                    read INTEGER DEFAULT 0,
                    related_id TEXT DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
            """)
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, read, created_at DESC)"
            )

            # V7: 审计日志表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT DEFAULT '',
                    username TEXT DEFAULT '',
                    action TEXT NOT NULL,
                    target TEXT DEFAULT '',
                    details TEXT DEFAULT '',
                    ip_address TEXT DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
            """)
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at DESC)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_logs(action)"
            )

            # ── V9: Leads 表（商业化线索收集） ──────────────
            await db.execute("""
                CREATE TABLE IF NOT EXISTS leads (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    company TEXT DEFAULT '',
                    source TEXT DEFAULT 'landing_page',
                    status TEXT DEFAULT 'new',
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
            """)
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_leads_created ON leads(created_at DESC)"
            )

            # V10: 试用体系迁移 — users 表新列
            try:
                cursor = await db.execute("PRAGMA table_info(users)")
                user_cols = {row[1] for row in await cursor.fetchall()}
                for col_name, col_def in [
                    ("phone", "TEXT DEFAULT ''"),
                    ("plan", "TEXT DEFAULT 'free'"),
                    ("trial_expires_at", "TEXT DEFAULT ''"),
                ]:
                    if col_name not in user_cols:
                        await db.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")
                        logger.info("V10 迁移: users 表新增列 %s", col_name)
            except Exception as e:
                logger.warning("V10 users 迁移跳过: %s", e)

            # V10: 短信验证码表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS sms_verification_codes (
                    id TEXT PRIMARY KEY,
                    phone TEXT NOT NULL,
                    code TEXT NOT NULL,
                    purpose TEXT DEFAULT 'register',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    expires_at TEXT NOT NULL,
                    used INTEGER DEFAULT 0
                )
            """)
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_sms_phone ON sms_verification_codes(phone, purpose)"
            )

            # V11: leads 表行业列
            try:
                cursor = await db.execute("PRAGMA table_info(leads)")
                lead_cols = {row[1] for row in await cursor.fetchall()}
                for col_name, col_def in [
                    ("industry", "TEXT DEFAULT ''"),
                    ("sub_industry", "TEXT DEFAULT ''"),
                ]:
                    if col_name not in lead_cols:
                        await db.execute(f"ALTER TABLE leads ADD COLUMN {col_name} {col_def}")
                        logger.info("V11 迁移: leads 表新增列 %s", col_name)
            except Exception as e:
                logger.warning("V11 leads 迁移跳过: %s", e)

            # ── V12: users 表增加行业字段 ──────────────────────
            try:
                await db.execute("ALTER TABLE users ADD COLUMN industry TEXT DEFAULT ''")
            except Exception:
                pass
            try:
                await db.execute("ALTER TABLE users ADD COLUMN sub_industry TEXT DEFAULT ''")
            except Exception:
                pass

            # V12: 行业管理表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS industries (
                    id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    sort_order INTEGER DEFAULT 0,
                    is_system INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS sub_industries (
                    id TEXT PRIMARY KEY,
                    industry_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    sort_order INTEGER DEFAULT 0,
                    is_system INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    FOREIGN KEY (industry_id) REFERENCES industries(id) ON DELETE CASCADE
                )
            """)

            # V12: Seed industries if empty
            INDUSTRY_SEED = [
                ("ecommerce", "电商零售", [("cross_border", "跨境电商"), ("social_commerce", "社交电商"), ("b2b_trade", "B2B 批发"), ("new_retail", "新零售"), ("brand_direct", "品牌直营")]),
                ("fintech", "金融科技", [("banking", "银行服务"), ("insurtech", "保险科技"), ("payment", "支付结算"), ("investment", "投资理财"), ("risk_compliance", "风控合规")]),
                ("education", "教育培训", [("k12", "K12 教育"), ("vocational", "职业培训"), ("online_course", "在线课程"), ("corporate_training", "企业内训"), ("language", "语言教育")]),
                ("healthcare", "医疗健康", [("internet_medical", "互联网医疗"), ("pharma_ecommerce", "医药电商"), ("health_management", "健康管理"), ("medical_device", "医疗器械"), ("biotech", "生物科技")]),
                ("manufacturing", "制造业", [("smart_manufacturing", "智能制造"), ("automotive", "汽车制造"), ("electronics", "电子元器件"), ("new_energy", "新能源"), ("food_processing", "食品加工")]),
                ("logistics", "物流供应链", [("warehouse", "仓储物流"), ("cross_border_logistics", "跨境物流"), ("cold_chain", "冷链运输"), ("supply_chain_finance", "供应链金融"), ("instant_delivery", "即时配送")]),
                ("enterprise_service", "企业服务", [("saas", "SaaS 软件"), ("hr", "人力资源"), ("legal_tax", "法律财税"), ("marketing_service", "营销服务"), ("it_outsourcing", "IT 外包")]),
                ("entertainment", "文化娱乐", [("gaming", "游戏"), ("short_video", "短视频"), ("live_commerce", "直播电商"), ("digital_publishing", "数字出版"), ("cultural_tourism", "文旅")]),
            ]
            cursor = await db.execute("SELECT COUNT(*) FROM industries")
            count = (await cursor.fetchone())[0]
            if count == 0:
                for idx, (ind_id, ind_label, children) in enumerate(INDUSTRY_SEED):
                    await db.execute(
                        "INSERT INTO industries (id, label, sort_order, is_system) VALUES (?, ?, ?, 1)",
                        (ind_id, ind_label, idx)
                    )
                    for cidx, (sub_id, sub_label) in enumerate(children):
                        await db.execute(
                            "INSERT INTO sub_industries (id, industry_id, label, sort_order, is_system) VALUES (?, ?, ?, ?, 1)",
                            (sub_id, ind_id, sub_label, cidx)
                        )

            # V12: 技能包管理表
            await db.execute("""
                CREATE TABLE IF NOT EXISTS skill_packs (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    category TEXT DEFAULT 'general',
                    tier TEXT DEFAULT 'free',
                    icon TEXT DEFAULT 'Sparkles',
                    color TEXT DEFAULT '#4ECDC4',
                    required_tools TEXT DEFAULT '[]',
                    capabilities TEXT DEFAULT '[]',
                    knowledge_template TEXT DEFAULT '',
                    target_industries TEXT DEFAULT '[]',
                    is_system INTEGER DEFAULT 0,
                    enabled INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS skill_assignments (
                    id TEXT PRIMARY KEY,
                    skill_pack_id TEXT NOT NULL,
                    target_type TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    custom_config TEXT DEFAULT '{}',
                    assigned_by TEXT DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    FOREIGN KEY (skill_pack_id) REFERENCES skill_packs(id) ON DELETE CASCADE,
                    UNIQUE(skill_pack_id, target_type, target_id)
                )
            """)
            await db.execute("CREATE INDEX IF NOT EXISTS idx_assignments_target ON skill_assignments(target_type, target_id)")
            await db.execute("CREATE INDEX IF NOT EXISTS idx_assignments_pack ON skill_assignments(skill_pack_id)")

            # V12: Seed skill packs if empty
            SKILL_PACK_SEED = [
                ("sp_data_analysis", "高级数据分析", "深度数据挖掘、预测分析、自动化报表", "analysis", "pro", "BarChart3", "#3B82F6", '["data_analysis","excel_processor","csv_processor"]', '["高级报表","预测分析","数据可视化"]', "[]"),
                ("sp_smart_cs", "智能客服增强", "多语言支持、情感分析、自动工单分配", "service", "pro", "Headphones", "#10B981", '["text_processor","email_sender"]', '["情感分析","智能路由","多语言"]', '["ecommerce","enterprise_service"]'),
                ("sp_marketing", "营销自动化", "A/B 测试、用户分群、个性化推送", "marketing", "enterprise", "Megaphone", "#F59E0B", '["web_search","email_sender","web_scraper"]', '["A/B测试","用户分群","自动推送"]', "[]"),
                ("sp_security", "安全合规套件", "数据脱敏、审计追踪、合规检查", "security", "enterprise", "Shield", "#EF4444", '["file_ops","json_parser"]', '["数据脱敏","审计追踪","合规检查"]', '["fintech","healthcare"]'),
                ("sp_custom_agent", "自定义 Agent", "自主创建 Agent 角色、定义行为逻辑", "custom", "enterprise", "Bot", "#8B5CF6", '["code_executor","shell_executor"]', '["自定义角色","行为编排","高级配置"]', "[]"),
            ]
            cursor = await db.execute("SELECT COUNT(*) FROM skill_packs")
            count = (await cursor.fetchone())[0]
            if count == 0:
                for sp_id, name, desc, cat, tier, icon, color, tools, caps, industries in SKILL_PACK_SEED:
                    await db.execute(
                        "INSERT INTO skill_packs (id, name, description, category, tier, icon, color, required_tools, capabilities, target_industries, is_system) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
                        (sp_id, name, desc, cat, tier, icon, color, tools, caps, industries)
                    )

            # V13: 用户 onboarded 状态
            try:
                await db.execute("ALTER TABLE users ADD COLUMN onboarded INTEGER DEFAULT 0")
                # 已有登录过的用户自动标记为已引导，避免老用户被迫重新引导
                await db.execute("UPDATE users SET onboarded = 1 WHERE last_login_at IS NOT NULL")
            except Exception:
                pass  # 列已存在

            # ── V14: 多租户（组织级）数据隔离 ──────────────────────
            await self._migrate_v14(db)

            # ── V15: org_settings + notifications.org_id ─────────
            await self._migrate_v15(db)

            # ── V16: 组织联系人字段 ───────────────────────────────
            await self._migrate_v16(db)
            await self._migrate_v17(db)

            # ── V18: 智能工位 — 用户岗位关联 ─────────────────────
            await self._migrate_v18_workstation(db)

            # ── V19: 用户学习 & 工位事件 ──────────────────────
            await self._migrate_v19_user_learning(db)

            # ── V20: 消息反馈（投票）表 ─────────────────────
            await db.execute("""
                CREATE TABLE IF NOT EXISTS message_feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    rating TEXT NOT NULL CHECK(rating IN ('up', 'down')),
                    reason TEXT DEFAULT '',
                    user_id TEXT DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    UNIQUE(session_id, message_id)
                )
            """)
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_feedback_session ON message_feedback(session_id)"
            )

            # ── V21: AI 效能分析 ────────────────────────────
            # 每条 AI 回复的能力分类和用量
            await db.execute("""
                CREATE TABLE IF NOT EXISTS usage_analytics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    capability TEXT NOT NULL DEFAULT 'chat',
                    tokens_used INTEGER DEFAULT 0,
                    tools_used TEXT DEFAULT '[]',
                    rag_hit_count INTEGER DEFAULT 0,
                    rag_avg_score REAL DEFAULT 0,
                    user_id TEXT DEFAULT '',
                    position_id TEXT DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    UNIQUE(session_id, message_id)
                )
            """)
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_usage_session ON usage_analytics(session_id)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_usage_date ON usage_analytics(created_at DESC)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_usage_user ON usage_analytics(user_id, created_at DESC)"
            )

            # user_signals 表由 V19 迁移创建（schema: id, user_id, signal_type, context_type, context_id, position_id, detail, created_at）
            # V21 复用该表，context_type='session', context_id=session_id, detail 存 message_id 等信息

            await db.commit()
        self._initialized = True
        logger.debug("MemoryStore 初始化完成 (V21): %s", self.db_path)

    async def _migrate_v14(self, db) -> None:
        """V14: 组织级多租户数据隔离迁移。"""

        # ── 1. 组织表 ──
        await db.execute("""
            CREATE TABLE IF NOT EXISTS organizations (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                industry TEXT DEFAULT '',
                sub_industry TEXT DEFAULT '',
                plan TEXT DEFAULT 'free',
                max_seats INTEGER DEFAULT 5,
                status TEXT DEFAULT 'active',
                created_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)

        # ── 2. 组织成员表 ──
        await db.execute("""
            CREATE TABLE IF NOT EXISTS org_members (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                joined_at TEXT NOT NULL DEFAULT (datetime('now')),
                invited_by TEXT DEFAULT '',
                FOREIGN KEY (org_id) REFERENCES organizations(id) ON DELETE CASCADE,
                UNIQUE(org_id, user_id)
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_om_org ON org_members(org_id)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_om_user ON org_members(user_id)")

        # ── 3. users 表加 org_id 列 + admin → superadmin ──
        try:
            await db.execute("ALTER TABLE users ADD COLUMN org_id TEXT DEFAULT ''")
        except Exception:
            pass
        # 现有 admin → superadmin（幂等）
        await db.execute("UPDATE users SET role = 'superadmin' WHERE role = 'admin'")

        # ── 4. 默认组织创建 + 用户归属 ──
        cursor = await db.execute("SELECT COUNT(*) FROM organizations")
        org_count = (await cursor.fetchone())[0]
        if org_count == 0:
            # 找第一个 superadmin
            cursor = await db.execute(
                "SELECT id FROM users WHERE role = 'superadmin' ORDER BY created_at ASC LIMIT 1"
            )
            sa_row = await cursor.fetchone()
            default_org_id = uuid.uuid4().hex[:12]
            creator_id = sa_row[0] if sa_row else ""

            await db.execute(
                "INSERT INTO organizations (id, name, plan, max_seats, created_by) "
                "VALUES (?, ?, 'pro', 50, ?)",
                (default_org_id, "Default", creator_id),
            )

            # 所有现有用户加入默认组织
            user_cursor = await db.execute("SELECT id, role FROM users")
            users_rows = await user_cursor.fetchall()
            for u_row in users_rows:
                uid, urole = u_row[0], u_row[1]
                org_role = "owner" if urole == "superadmin" else "member"
                member_id = uuid.uuid4().hex[:12]
                try:
                    await db.execute(
                        "INSERT INTO org_members (id, org_id, user_id, role) VALUES (?, ?, ?, ?)",
                        (member_id, default_org_id, uid, org_role),
                    )
                except Exception:
                    pass  # 已存在
                await db.execute(
                    "UPDATE users SET org_id = ? WHERE id = ?",
                    (default_org_id, uid),
                )

            logger.info("V14 迁移: 创建默认组织 %s, %d 用户已加入", default_org_id, len(users_rows))

        # ── 5. 组织级配置表 ──
        await db.execute("""
            CREATE TABLE IF NOT EXISTS org_profiles (
                org_id TEXT PRIMARY KEY,
                profile_name TEXT NOT NULL DEFAULT '',
                industry TEXT DEFAULT '',
                sub_industry TEXT DEFAULT '',
                company_name TEXT DEFAULT '',
                team_size TEXT DEFAULT '',
                profile_config TEXT DEFAULT '{}',
                squad_config TEXT DEFAULT '{}',
                guardrails TEXT DEFAULT '{}',
                status TEXT DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS org_agents (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                name TEXT NOT NULL,
                role TEXT DEFAULT '',
                persona TEXT DEFAULT '',
                soul_snippet TEXT DEFAULT '',
                rules TEXT DEFAULT '[]',
                identity TEXT DEFAULT '{}',
                config TEXT DEFAULT '{}',
                skill_ids TEXT DEFAULT '[]',
                sort_order INTEGER DEFAULT 0,
                enabled INTEGER DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(org_id, agent_id)
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_oa_org ON org_agents(org_id)")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS org_workflows (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                workflow_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                version TEXT DEFAULT '1.0',
                trigger_config TEXT DEFAULT '{}',
                nodes TEXT DEFAULT '[]',
                metadata TEXT DEFAULT '{}',
                enabled INTEGER DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(org_id, workflow_id)
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_ow_org ON org_workflows(org_id)")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS org_skills (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                skill_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                agent_id TEXT DEFAULT '',
                steps TEXT DEFAULT '[]',
                enabled INTEGER DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(org_id, skill_id)
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_os_org ON org_skills(org_id)")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS org_heartbeats (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                heartbeat_id TEXT NOT NULL,
                name TEXT NOT NULL,
                cron TEXT NOT NULL DEFAULT '',
                agent_id TEXT NOT NULL DEFAULT '',
                instruction TEXT NOT NULL DEFAULT '',
                enabled INTEGER DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(org_id, heartbeat_id)
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_oh_org ON org_heartbeats(org_id)")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS org_scenarios (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                scenario_id TEXT NOT NULL,
                name TEXT NOT NULL,
                tagline TEXT DEFAULT '',
                icon TEXT DEFAULT 'package',
                color TEXT DEFAULT '#4ECDC4',
                agents_involved TEXT DEFAULT '[]',
                suggested_prompt TEXT DEFAULT '',
                expected_outputs TEXT DEFAULT '[]',
                estimated_minutes INTEGER DEFAULT 5,
                enabled INTEGER DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(org_id, scenario_id)
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_osc_org ON org_scenarios(org_id)")

        # ── 6. 现有表加 org_id 列（组织共享数据） ──
        org_id_tables = [
            "memories", "operation_logs", "playbook", "skill_records",
            "soul_suggestions", "skill_suggestions", "agent_tool_affinity",
            "skill_assignments", "installed_mcp_servers",
        ]
        for table in org_id_tables:
            try:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN org_id TEXT DEFAULT ''")
            except Exception:
                pass
            await db.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{table[:8]}_org ON {table}(org_id)"
            )

        # ── 7. 现有表加 user_id 列（坐席私有数据） ──
        try:
            await db.execute("ALTER TABLE conversation_messages ADD COLUMN user_id TEXT DEFAULT ''")
        except Exception:
            pass
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_conv_user ON conversation_messages(user_id)"
        )

        # ── 8. 将现有数据归属到默认组织 ──
        cursor = await db.execute("SELECT id FROM organizations LIMIT 1")
        org_row = await cursor.fetchone()
        if org_row:
            default_oid = org_row[0]
            for table in org_id_tables:
                await db.execute(
                    f"UPDATE {table} SET org_id = ? WHERE org_id = '' OR org_id IS NULL",
                    (default_oid,),
                )

        logger.info("V14 迁移完成: 组织级多租户数据隔离")

    async def _migrate_v15(self, db) -> None:
        """V15: org_settings 表 + notifications.org_id。"""

        # ── 1. 组织级设置表 ──
        await db.execute("""
            CREATE TABLE IF NOT EXISTS org_settings (
                org_id TEXT NOT NULL,
                setting_key TEXT NOT NULL,
                setting_value TEXT,
                updated_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (org_id, setting_key)
            )
        """)

        # ── 2. notifications 加 org_id 列 ──
        try:
            await db.execute("ALTER TABLE notifications ADD COLUMN org_id TEXT DEFAULT ''")
        except Exception:
            pass  # 列已存在

        # 将现有通知归属到默认组织
        cursor = await db.execute("SELECT id FROM organizations LIMIT 1")
        org_row = await cursor.fetchone()
        if org_row:
            default_oid = org_row[0]
            await db.execute(
                "UPDATE notifications SET org_id = ? WHERE org_id = '' OR org_id IS NULL",
                (default_oid,),
            )

        logger.info("V15 迁移完成: org_settings + notifications.org_id")

    async def _migrate_v16(self, db) -> None:
        """V16: 组织联系人字段（contact_name / contact_phone / contact_email）。"""
        try:
            cursor = await db.execute("PRAGMA table_info(organizations)")
            cols = {row[1] for row in await cursor.fetchall()}
            for col_name, col_def in [
                ("contact_name", "TEXT DEFAULT ''"),
                ("contact_phone", "TEXT DEFAULT ''"),
                ("contact_email", "TEXT DEFAULT ''"),
            ]:
                if col_name not in cols:
                    await db.execute(f"ALTER TABLE organizations ADD COLUMN {col_name} {col_def}")
                    logger.info("V16 迁移: organizations 表新增列 %s", col_name)
        except Exception as e:
            logger.warning("V16 organizations 迁移跳过: %s", e)

    async def _migrate_v17(self, db) -> None:
        """V17: chat_sessions + conversation_messages 加 org_id 列。"""
        for table in ("chat_sessions", "conversation_messages"):
            try:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN org_id TEXT DEFAULT ''")
            except Exception:
                pass  # 列已存在
            await db.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{table[:8]}_org ON {table}(org_id)"
            )
        # 回填现有数据到默认组织
        cursor = await db.execute("SELECT id FROM organizations LIMIT 1")
        org_row = await cursor.fetchone()
        if org_row:
            default_oid = org_row[0]
            for table in ("chat_sessions", "conversation_messages"):
                await db.execute(
                    f"UPDATE {table} SET org_id = ? WHERE org_id = '' OR org_id IS NULL",
                    (default_oid,),
                )
        logger.info("V17 迁移完成: chat 表 org_id 隔离")

    async def _migrate_v18_workstation(self, db) -> None:
        """V18: 智能工位 — 用户岗位关联和工位指标。"""

        # 用户-岗位关联表
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_positions (
                user_id TEXT NOT NULL,
                position_id TEXT NOT NULL,
                org_id TEXT NOT NULL DEFAULT '',
                industry TEXT NOT NULL DEFAULT '',
                custom_preferences TEXT DEFAULT '{}',
                assigned_at TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (user_id, org_id)
            )
        """)
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_upos_org ON user_positions(org_id)"
        )

        # 工位指标数据表
        await db.execute("""
            CREATE TABLE IF NOT EXISTS workstation_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                org_id TEXT NOT NULL DEFAULT '',
                position_id TEXT NOT NULL DEFAULT '',
                metric_key TEXT NOT NULL,
                metric_value REAL,
                previous_value REAL,
                recorded_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_wm_user ON workstation_metrics(user_id, metric_key, recorded_at DESC)"
        )

        # users 表添加 position_id 列（快捷查询）
        try:
            await db.execute("ALTER TABLE users ADD COLUMN position_id TEXT DEFAULT ''")
        except Exception:
            pass  # 列已存在

        logger.info("V18 迁移完成: 智能工位表")

    async def _migrate_v19_user_learning(self, db) -> None:
        """V19: 用户学习(信号/模式) & 工位事件。"""

        # 1. 用户行为信号表（隐式反馈）
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_signals (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                signal_type TEXT NOT NULL,
                context_type TEXT DEFAULT '',
                context_id TEXT DEFAULT '',
                position_id TEXT DEFAULT '',
                detail TEXT DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_us_user ON user_signals(user_id, created_at DESC)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_us_type ON user_signals(user_id, signal_type)"
        )

        # 2. 用户模式表（从信号凝练）
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_patterns (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                pattern_type TEXT NOT NULL,
                pattern_key TEXT NOT NULL,
                pattern_value TEXT NOT NULL DEFAULT '{}',
                confidence REAL DEFAULT 0.5,
                hit_count INTEGER DEFAULT 1,
                miss_count INTEGER DEFAULT 0,
                position_id TEXT DEFAULT '',
                last_hit_at TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_up_user ON user_patterns(user_id)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_up_type ON user_patterns(user_id, pattern_type)"
        )

        # 3. 知识使用追踪表
        await db.execute("""
            CREATE TABLE IF NOT EXISTS knowledge_usage (
                user_id TEXT NOT NULL,
                chunk_id TEXT NOT NULL,
                reference_count INTEGER DEFAULT 0,
                last_referenced_at TEXT,
                boost_weight REAL DEFAULT 1.0,
                PRIMARY KEY (user_id, chunk_id)
            )
        """)

        # 4. 工位事件表（活水流）
        await db.execute("""
            CREATE TABLE IF NOT EXISTS workstation_events (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                summary TEXT DEFAULT '',
                status TEXT DEFAULT 'active',
                context_id TEXT DEFAULT '',
                context_data TEXT DEFAULT '{}',
                position_id TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_we_user ON workstation_events(user_id, created_at DESC)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_we_status ON workstation_events(user_id, status)"
        )

        logger.info("V19 迁移完成: 用户学习 & 工位事件表")

        # ── V22: Skill 市场扩展 ──
        _v22_columns = {
            "trigger_patterns": "TEXT DEFAULT '[]'",
            "guidance": "TEXT DEFAULT ''",
            "tools_required": "TEXT DEFAULT '[]'",
            "recommended_positions": "TEXT DEFAULT '[]'",
            "status": "TEXT DEFAULT 'active'",
            "author_id": "TEXT DEFAULT ''",
            "reviewed_by": "TEXT DEFAULT ''",
            "reviewed_at": "TEXT DEFAULT ''",
            "review_notes": "TEXT DEFAULT ''",
            "security_level": "TEXT DEFAULT 'standard'",
            "source": "TEXT DEFAULT 'preset'",
            "version": "TEXT DEFAULT '1.0.0'",
            "used_count": "INTEGER DEFAULT 0",
            "avg_satisfaction": "REAL DEFAULT 0",
            "org_id": "TEXT DEFAULT ''",
            "display_name": "TEXT DEFAULT ''",
        }
        cursor = await db.execute("PRAGMA table_info(skill_packs)")
        existing_cols = {row[1] for row in await cursor.fetchall()}
        for col, col_def in _v22_columns.items():
            if col not in existing_cols:
                await db.execute(f"ALTER TABLE skill_packs ADD COLUMN {col} {col_def}")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS skill_audit_logs (
                id TEXT PRIMARY KEY,
                skill_id TEXT NOT NULL,
                action TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                detail TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_skill_audit_skill ON skill_audit_logs(skill_id, created_at DESC)")

        # V22: Seed 项目经理预制 Skill
        _v22_skills = [
            {
                "id": "sk_weekly_report", "name": "weekly-report", "display_name": "项目周报生成",
                "description": "根据本周工作数据自动生成结构化周报",
                "category": "报告", "icon": "FileText", "color": "#3B82F6",
                "trigger_patterns": '["周报","weekly report","本周总结","工作汇报"]',
                "guidance": "生成周报时按以下策略执行:\\n1. 用 search_knowledge 查找周报模板和历史周报参考\\n2. 用 datetime 获取本周日期范围\\n3. 内容必须包含: 本周完成、下周计划、风险与阻塞、需要协调事项\\n4. 用 excel_processor 或 word_processor 生成文件\\n5. 格式简洁专业，数据用表格呈现",
                "tools_required": '["search_knowledge","datetime","excel_processor","word_processor"]',
                "recommended_positions": '["project-manager","product-ops"]',
                "status": "active", "source": "preset", "is_system": 1, "security_level": "safe",
            },
            {
                "id": "sk_risk_assessment", "name": "risk-assessment", "display_name": "风险评估分析",
                "description": "多维度评估项目风险并给出应对建议",
                "category": "分析", "icon": "ShieldAlert", "color": "#EF4444",
                "trigger_patterns": '["风险评估","风险分析","risk assessment","项目风险"]',
                "guidance": "风险评估时按以下策略执行:\\n1. 从 search_knowledge 查找风险评估框架和历史案例\\n2. 评估维度: 交付风险、技术风险、资源风险、外部依赖风险\\n3. 每个风险标注: 严重程度(高/中/低)、发生概率、影响范围\\n4. 给出具体的应对措施和责任人建议\\n5. 输出结构化报告",
                "tools_required": '["search_knowledge","data_analysis"]',
                "recommended_positions": '["project-manager","strategy-pm"]',
                "status": "active", "source": "preset", "is_system": 1, "security_level": "safe",
            },
            {
                "id": "sk_meeting_notes", "name": "meeting-notes", "display_name": "会议纪要整理",
                "description": "提取会议要点、决议和行动项",
                "category": "文档", "icon": "BookOpen", "color": "#10B981",
                "trigger_patterns": '["会议纪要","meeting notes","会议总结","会议记录"]',
                "guidance": "整理会议纪要时按以下策略执行:\\n1. 提取结构: 会议主题、参会人、时间、议题\\n2. 每个议题记录: 讨论要点、结论/决议、行动项\\n3. 行动项格式: 内容 + 负责人 + 截止日期\\n4. 用 word_processor 生成正式文档\\n5. 语言简洁客观，避免主观评价",
                "tools_required": '["search_knowledge","word_processor","datetime"]',
                "recommended_positions": '["project-manager","product-ops","platform-pm"]',
                "status": "active", "source": "preset", "is_system": 1, "security_level": "safe",
            },
            {
                "id": "sk_task_breakdown", "name": "task-breakdown", "display_name": "任务拆解排期",
                "description": "将目标拆解为可执行任务并排定优先级",
                "category": "规划", "icon": "ListChecks", "color": "#8B5CF6",
                "trigger_patterns": '["任务拆解","拆解任务","task breakdown","排期","工作拆解"]',
                "guidance": "任务拆解时按以下策略执行:\\n1. 明确目标和交付物\\n2. 用 WBS 方法拆解为可执行子任务(每个任务 1-3 天工作量)\\n3. 标注: 优先级、预估工时、前置依赖、负责人建议\\n4. 用 datetime 获取当前日期计算排期\\n5. 用 excel_processor 生成甘特图式排期表",
                "tools_required": '["datetime","excel_processor","search_knowledge"]',
                "recommended_positions": '["project-manager","platform-pm"]',
                "status": "active", "source": "preset", "is_system": 1, "security_level": "safe",
            },
            {
                "id": "sk_competitive_analysis", "name": "competitive-analysis", "display_name": "竞品分析报告",
                "description": "多维度竞品对比分析，生成结构化报告",
                "category": "分析", "icon": "BarChart3", "color": "#F59E0B",
                "trigger_patterns": '["竞品分析","竞品对比","competitor","竞争分析"]',
                "guidance": "竞品分析时按以下策略执行:\\n1. 用 search_knowledge 查找已有竞品资料和分析框架\\n2. 分析维度: 产品功能、定价策略、市场定位、用户评价、技术架构\\n3. 用对比矩阵呈现差异(表格形式)\\n4. 总结: 竞品优势、我方差异化、可借鉴点、威胁点\\n5. 用 excel_processor 生成报告，按维度分 sheet",
                "tools_required": '["search_knowledge","data_analysis","excel_processor"]',
                "recommended_positions": '["product-ops","strategy-pm","traffic-pm"]',
                "status": "active", "source": "preset", "is_system": 1, "security_level": "safe",
            },
        ]
        for sk in _v22_skills:
            try:
                existing = await db.execute("SELECT id FROM skill_packs WHERE id = ?", (sk["id"],))
                if not await existing.fetchone():
                    cols = ", ".join(sk.keys())
                    placeholders = ", ".join(["?"] * len(sk))
                    await db.execute(f"INSERT INTO skill_packs ({cols}) VALUES ({placeholders})", tuple(sk.values()))
            except Exception:
                pass

        # V22: Backfill old V12 skill seeds with guidance + triggers
        _v22_backfill = {
            "sp_data_analysis": {
                "display_name": "高级数据分析",
                "trigger_patterns": '["数据分析","数据挖掘","预测分析","报表生成"]',
                "guidance": "数据分析时按以下策略执行:\\n1. 明确分析目标和关键指标\\n2. 用 data_analysis 工具进行多维度分析\\n3. 用 excel_processor 生成可视化报表\\n4. 总结关键发现和行动建议",
                "tools_required": '["data_analysis","excel_processor","csv_processor"]',
                "recommended_positions": '["bigdata-engineer","strategy-pm","product-ops"]',
            },
            "sp_smart_cs": {
                "display_name": "智能客服增强",
                "trigger_patterns": '["客服","客户服务","工单","用户反馈"]',
                "guidance": "处理客服相关任务时:\\n1. 分析用户反馈的情感倾向和紧急程度\\n2. 分类归纳高频问题\\n3. 生成标准回复模板\\n4. 对重复问题建议自动化处理",
                "tools_required": '["text_processor","search_knowledge"]',
                "recommended_positions": '["customer-ops","product-ops"]',
            },
            "sp_marketing": {
                "display_name": "营销自动化",
                "trigger_patterns": '["营销","推广","投放","A/B测试","用户增长"]',
                "guidance": "营销分析时:\\n1. 明确目标用户和投放渠道\\n2. 设计 A/B 测试方案（对照组/实验组/指标/置信度）\\n3. 用 data_analysis 分析投放效果\\n4. 输出优化建议和预算分配方案",
                "tools_required": '["data_analysis","web_search","excel_processor"]',
                "recommended_positions": '["traffic-ops","traffic-pm","product-ops"]',
            },
            "sp_security": {
                "display_name": "安全合规套件",
                "trigger_patterns": '["安全","合规","审计","脱敏","隐私"]',
                "guidance": "安全合规检查时:\\n1. 识别数据中的敏感信息（PII、密钥、凭证）\\n2. 建议脱敏策略\\n3. 检查操作日志中的异常行为\\n4. 输出合规检查报告",
                "tools_required": '["search_knowledge","data_analysis"]',
                "recommended_positions": '["devops-engineer","backend-engineer"]',
            },
            "sp_custom_agent": {
                "display_name": "自定义 Agent",
                "trigger_patterns": '["创建Agent","自定义角色","Agent配置"]',
                "guidance": "创建自定义 Agent 时:\\n1. 明确 Agent 的角色和职责范围\\n2. 定义可用的工具和知识范围\\n3. 设置行为准则和输出格式\\n4. 配置安全边界和审批规则",
                "tools_required": '["search_knowledge"]',
                "recommended_positions": '[]',
            },
        }
        for sp_id, updates in _v22_backfill.items():
            try:
                fields = ", ".join(f"{k} = ?" for k in updates.keys())
                values = list(updates.values()) + [sp_id]
                await db.execute(f"UPDATE skill_packs SET {fields} WHERE id = ?", values)
            except Exception:
                pass

        await db.commit()
        logger.info("V22 迁移完成: Skill 市场扩展")

    # ── 工位数据操作 ───────────────────────────────────────

    async def get_user_position(self, user_id: str, org_id: str = "") -> dict | None:
        """获取用户的岗位配置。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT position_id, industry, custom_preferences, assigned_at "
                "FROM user_positions WHERE user_id = ? AND org_id = ?",
                (user_id, org_id),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            return {
                "position_id": row[0],
                "industry": row[1],
                "custom_preferences": json.loads(row[2] or "{}"),
                "assigned_at": row[3],
            }

    async def get_active_users_today(self) -> list[dict]:
        """获取今天有活动的用户列表（用于定时模式凝练）。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT DISTINCT up.user_id, up.position_id "
                "FROM user_positions up "
                "WHERE EXISTS ("
                "  SELECT 1 FROM workstation_events we "
                "  WHERE we.user_id = up.user_id "
                "  AND we.created_at >= datetime('now', '-1 day')"
                ") OR EXISTS ("
                "  SELECT 1 FROM conversation_messages cm "
                "  WHERE cm.user_id = up.user_id "
                "  AND cm.created_at >= datetime('now', '-1 day')"
                ")"
            )
            rows = await cursor.fetchall()
            return [{"user_id": r[0], "position_id": r[1]} for r in rows]

    async def set_user_position(
        self, user_id: str, position_id: str, industry: str, org_id: str = ""
    ) -> None:
        """设置用户的岗位。"""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                "INSERT OR REPLACE INTO user_positions "
                "(user_id, position_id, org_id, industry, assigned_at) "
                "VALUES (?, ?, ?, ?, datetime('now'))",
                (user_id, position_id, org_id, industry),
            )
            # 同步更新 users 表
            await db.execute(
                "UPDATE users SET position_id = ? WHERE id = ?",
                (position_id, user_id),
            )
            await db.commit()

    async def save_workstation_metrics(
        self, user_id: str, position_id: str, metrics: list[dict], org_id: str = ""
    ) -> None:
        """保存工位指标快照。"""
        await self.init()
        async with self._connect() as db:
            for m in metrics:
                await db.execute(
                    "INSERT INTO workstation_metrics "
                    "(user_id, org_id, position_id, metric_key, metric_value, previous_value) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (user_id, org_id, position_id,
                     m.get("key", ""), m.get("value"), m.get("previous_value")),
                )
            await db.commit()

    async def get_latest_metrics(self, user_id: str, org_id: str = "") -> list[dict]:
        """获取用户最新的工位指标。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT metric_key, metric_value, previous_value, recorded_at "
                "FROM workstation_metrics "
                "WHERE user_id = ? AND org_id = ? "
                "ORDER BY recorded_at DESC LIMIT 20",
                (user_id, org_id),
            )
            rows = await cursor.fetchall()
            # Deduplicate by metric_key (keep latest)
            seen = set()
            result = []
            for row in rows:
                if row[0] not in seen:
                    seen.add(row[0])
                    result.append({
                        "key": row[0],
                        "value": row[1],
                        "previous_value": row[2],
                        "recorded_at": row[3],
                    })
            return result

    # ── V19: 用户学习 & 工位事件 ─────────────────────────────

    async def record_user_signal(
        self, user_id: str, signal_type: str, context_type: str = "",
        context_id: str = "", position_id: str = "", detail: dict | None = None,
    ) -> str:
        """Record an implicit user behavior signal."""
        await self.init()
        sig_id = str(uuid.uuid4())
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO user_signals (id, user_id, signal_type, context_type, context_id, position_id, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sig_id, user_id, signal_type, context_type, context_id, position_id,
                 json.dumps(detail or {}, ensure_ascii=False)),
            )
            await db.commit()
        return sig_id

    async def get_user_patterns(self, user_id: str, position_id: str = "") -> list[dict]:
        """Get all active patterns for a user. Returns universal + position-specific patterns."""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id, pattern_type, pattern_key, pattern_value, confidence, "
                "hit_count, position_id, last_hit_at "
                "FROM user_patterns "
                "WHERE user_id = ? AND (position_id = '' OR position_id = ?) "
                "AND confidence >= 0.3 "
                "ORDER BY confidence DESC",
                (user_id, position_id),
            )
            rows = await cursor.fetchall()
            return [
                {
                    "id": r[0], "pattern_type": r[1], "pattern_key": r[2],
                    "pattern_value": json.loads(r[3] or "{}"),
                    "confidence": r[4], "hit_count": r[5],
                    "position_id": r[6], "last_hit_at": r[7],
                }
                for r in rows
            ]

    async def upsert_user_pattern(
        self, user_id: str, pattern_type: str, pattern_key: str,
        pattern_value: dict, position_id: str = "",
    ) -> None:
        """Create or update a user pattern. Increments hit_count if exists."""
        await self.init()
        now = datetime.utcnow().isoformat()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id, hit_count FROM user_patterns "
                "WHERE user_id = ? AND pattern_type = ? AND pattern_key = ? AND position_id = ?",
                (user_id, pattern_type, pattern_key, position_id),
            )
            row = await cursor.fetchone()
            if row:
                new_count = row[1] + 1
                new_conf = min(0.5 + 0.1 * new_count, 0.98)
                await db.execute(
                    "UPDATE user_patterns SET pattern_value = ?, hit_count = ?, "
                    "confidence = ?, last_hit_at = ? WHERE id = ?",
                    (json.dumps(pattern_value, ensure_ascii=False), new_count, new_conf, now, row[0]),
                )
            else:
                await db.execute(
                    "INSERT INTO user_patterns (id, user_id, pattern_type, pattern_key, "
                    "pattern_value, confidence, hit_count, position_id, last_hit_at, created_at) "
                    "VALUES (?, ?, ?, ?, ?, 0.6, 1, ?, ?, ?)",
                    (str(uuid.uuid4()), user_id, pattern_type, pattern_key,
                     json.dumps(pattern_value, ensure_ascii=False), position_id, now, now),
                )
            await db.commit()

    async def record_knowledge_usage(self, user_id: str, chunk_id: str) -> None:
        """Track that a user referenced a knowledge chunk."""
        await self.init()
        now = datetime.utcnow().isoformat()
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO knowledge_usage (user_id, chunk_id, reference_count, last_referenced_at, boost_weight) "
                "VALUES (?, ?, 1, ?, 1.1) "
                "ON CONFLICT(user_id, chunk_id) DO UPDATE SET "
                "reference_count = reference_count + 1, "
                "last_referenced_at = ?, "
                "boost_weight = MIN(boost_weight + 0.1, 3.0)",
                (user_id, chunk_id, now, now),
            )
            await db.commit()

    async def get_knowledge_boosts(self, user_id: str) -> dict[str, float]:
        """Get knowledge chunk boost weights for a user."""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT chunk_id, boost_weight FROM knowledge_usage "
                "WHERE user_id = ? AND boost_weight > 1.0",
                (user_id,),
            )
            return {r[0]: r[1] for r in await cursor.fetchall()}

    async def add_workstation_event(
        self, user_id: str, event_type: str, title: str,
        summary: str = "", context_id: str = "", context_data: dict | None = None,
        position_id: str = "",
    ) -> str:
        """Add a live feed event to the workstation."""
        await self.init()
        evt_id = str(uuid.uuid4())
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO workstation_events (id, user_id, event_type, title, summary, "
                "context_id, context_data, position_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (evt_id, user_id, event_type, title, summary, context_id,
                 json.dumps(context_data or {}, ensure_ascii=False), position_id),
            )
            await db.commit()
        return evt_id

    async def get_workstation_events(
        self, user_id: str, limit: int = 30, status: str | None = None,
    ) -> list[dict]:
        """Get recent workstation events for live feed."""
        await self.init()
        async with self._connect() as db:
            if status:
                cursor = await db.execute(
                    "SELECT id, event_type, title, summary, status, context_id, "
                    "context_data, position_id, created_at "
                    "FROM workstation_events "
                    "WHERE user_id = ? AND status = ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (user_id, status, limit),
                )
            else:
                cursor = await db.execute(
                    "SELECT id, event_type, title, summary, status, context_id, "
                    "context_data, position_id, created_at "
                    "FROM workstation_events "
                    "WHERE user_id = ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (user_id, limit),
                )
            rows = await cursor.fetchall()
            return [
                {
                    "id": r[0], "event_type": r[1], "title": r[2], "summary": r[3],
                    "status": r[4], "context_id": r[5],
                    "context_data": json.loads(r[6] or "{}"),
                    "position_id": r[7], "created_at": r[8],
                }
                for r in rows
            ]

    async def get_workstation_events_aggregated(
        self, user_id: str, time_range: str = "week",
    ) -> dict:
        """
        聚合工位事件统计。

        time_range:
          'week'  → 按天分组 (本周 Mon-Sun)
          'month' → 按周分组 (本月 W1-W5)
        """
        await self.init()
        from datetime import date, timedelta

        today = date.today()

        if time_range == "week":
            # 本周一 ~ 今天
            start = today - timedelta(days=today.weekday())
            start_str = start.isoformat()
            group_expr = "date(created_at)"
            label_key = "date"
        else:
            # 本月1号 ~ 今天（不含明天）
            import calendar
            start = today.replace(day=1)
            start_str = start.isoformat()
            end_str = (today + timedelta(days=1)).isoformat()
            label_key = "week"
            _, days_in_month = calendar.monthrange(today.year, today.month)

            # 按日期所在的7天区间分组: 1-7→0, 8-14→1, 15-21→2, 22-28→3, 29-31→4
            group_expr = "CAST((CAST(strftime('%d', created_at) AS INTEGER) - 1) / 7 AS INTEGER)"

            # 预计算各区间 label + 日期范围
            # (slot_key, label, date_from, date_to)
            week_slots: list[tuple[str, str, str, str]] = []
            for slot in range(5):
                d_start = slot * 7 + 1
                d_end = min(d_start + 6, days_in_month)
                if d_start > days_in_month:
                    break
                df = today.replace(day=d_start).isoformat()
                dt = today.replace(day=d_end).isoformat()
                week_slots.append(
                    (str(slot), f"{today.month}/{d_start}-{d_end}", df, dt)
                )

        async with self._connect() as db:
            # 分组统计（月视图加 end 限制，不查未来数据）
            if time_range == "month":
                end_clause = " AND created_at < ?"
                params: tuple = (user_id, start_str, end_str)
            else:
                end_clause = ""
                params = (user_id, start_str)

            cursor = await db.execute(
                f"SELECT {group_expr} AS grp, event_type, COUNT(*) as cnt "
                f"FROM workstation_events "
                f"WHERE user_id = ? AND created_at >= ?{end_clause} "
                f"GROUP BY grp, event_type ORDER BY grp",
                params,
            )
            rows = await cursor.fetchall()

            # 总计统计
            cursor2 = await db.execute(
                "SELECT event_type, COUNT(*) FROM workstation_events "
                f"WHERE user_id = ? AND created_at >= ?{end_clause} GROUP BY event_type",
                params,
            )
            totals_rows = await cursor2.fetchall()
            totals = {r[0]: r[1] for r in totals_rows}

            # 组装按组分组的数据
            groups: dict[str, dict] = {}
            for grp, event_type, cnt in rows:
                # month slot 是数字需要归一化，week date 是字符串直接用
                grp_str = str(int(grp)) if time_range == "month" else str(grp)
                if grp_str not in groups:
                    groups[grp_str] = {label_key: grp_str, "total": 0, "by_type": {}}
                groups[grp_str]["by_type"][event_type] = cnt
                groups[grp_str]["total"] += cnt

            # 填充缺失的日期/周，只到今天
            if time_range == "week":
                for i in range(7):
                    d = start + timedelta(days=i)
                    if d > today:
                        break
                    ds = d.isoformat()
                    if ds not in groups:
                        groups[ds] = {"date": ds, "total": 0, "by_type": {}}
            else:
                today_slot = (today.day - 1) // 7  # 今天属于哪个区间
                for slot_key, label, df, dt in week_slots:
                    if int(slot_key) > today_slot:
                        break  # 不显示未来的周区间
                    if slot_key not in groups:
                        groups[slot_key] = {"week": slot_key, "total": 0, "by_type": {},
                                            "label": label, "date_from": df, "date_to": dt}
                    else:
                        groups[slot_key]["label"] = label
                        groups[slot_key]["date_from"] = df
                        groups[slot_key]["date_to"] = dt

            # 排序
            sorted_groups = sorted(groups.values(), key=lambda g: g.get(label_key, ""))

            # 最近事件（周/月视图也需要少量具体事件供展开）
            cursor3 = await db.execute(
                "SELECT id, event_type, title, summary, status, context_id, "
                "context_data, position_id, created_at "
                f"FROM workstation_events WHERE user_id = ? AND created_at >= ?{end_clause} "
                "ORDER BY created_at DESC LIMIT 50",
                params,
            )
            recent_rows = await cursor3.fetchall()
            recent = [
                {
                    "id": r[0], "event_type": r[1], "title": r[2], "summary": r[3],
                    "status": r[4], "context_id": r[5],
                    "context_data": json.loads(r[6] or "{}"),
                    "position_id": r[7], "created_at": r[8],
                }
                for r in recent_rows
            ]

        return {
            "time_range": time_range,
            "start_date": start_str,
            "totals": totals,
            "groups": sorted_groups,
            "events": recent,
        }

    async def dismiss_workstation_event(self, event_id: str) -> None:
        """Dismiss/collapse a workstation event."""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                "UPDATE workstation_events SET status = 'dismissed' WHERE id = ?",
                (event_id,),
            )
            await db.commit()

    # ── 写入 ──────────────────────────────────────────────

    async def store(
        self,
        agent_id: str,
        content: str,
        type: str = "short_term",
        importance: float = 0.5,
        mission_id: str = "",
        embedding_id: str = "",
        # V3.2 新增参数
        category: str = "insight",
        source: str = "auto_extract",
        importance_label: str = "medium",
        scope: str = "private",
        related_to: str | None = None,
        # V14: 组织隔离 / V7.8: 用户隔离
        org_id: str = "",
        user_id: str = "",
    ) -> MemoryEntry:
        """
        存储一条记忆。

        Returns:
            创建的 MemoryEntry
        """
        await self.init()

        entry = MemoryEntry(
            id=uuid.uuid4().hex[:12],
            agent_id=agent_id,
            content=content,
            type=type,
            importance=importance,
            mission_id=mission_id,
            created_at=datetime.now().isoformat(),
            decay_weight=1.0,
            category=category,
            source=source,
            importance_label=importance_label,
            scope=scope,
            related_to=related_to,
        )

        async with self._connect() as db:
            await db.execute(
                """INSERT INTO memories
                   (id, agent_id, content, type, importance, mission_id, created_at,
                    decay_weight, embedding_id, category, source, importance_label,
                    scope, related_to, is_distilled, access_count, org_id, user_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)""",
                (entry.id, entry.agent_id, entry.content, entry.type,
                 entry.importance, entry.mission_id or "", entry.created_at,
                 entry.decay_weight, embedding_id, entry.category, entry.source,
                 entry.importance_label, entry.scope, entry.related_to or "", org_id, user_id),
            )
            await db.commit()

        logger.debug("记忆存储: agent=%s type=%s source=%s id=%s", agent_id, type, source, entry.id)
        return entry

    # ── 查询 ──────────────────────────────────────────────

    async def get_short_term(self, agent_id: str, limit: int = 20, org_id: str = "", user_id: str = "") -> list[MemoryEntry]:
        """获取 Agent 的短期记忆（按时间倒序）。"""
        return await self._query(agent_id, "short_term", limit, org_id=org_id, user_id=user_id)

    async def get_long_term(self, agent_id: str, limit: int = 10, org_id: str = "", user_id: str = "") -> list[MemoryEntry]:
        """获取 Agent 的长期记忆（按重要度倒序）。"""
        await self.init()
        async with self._connect() as db:
            sql = """SELECT id, agent_id, content, type, importance, mission_id,
                          created_at, decay_weight
                   FROM memories
                   WHERE agent_id = ? AND type = 'long_term'"""
            params: list = [agent_id]
            if org_id:
                sql += " AND org_id = ?"
                params.append(org_id)
            if user_id:
                sql += " AND user_id = ?"
                params.append(user_id)
            sql += " ORDER BY importance DESC, created_at DESC LIMIT ?"
            params.append(limit)
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    async def get_by_mission(self, agent_id: str, mission_id: str, org_id: str = "", user_id: str = "") -> list[MemoryEntry]:
        """获取某次任务相关的记忆。"""
        await self.init()
        async with self._connect() as db:
            sql = """SELECT id, agent_id, content, type, importance, mission_id,
                          created_at, decay_weight
                   FROM memories
                   WHERE agent_id = ? AND mission_id = ?"""
            params: list = [agent_id, mission_id]
            if org_id:
                sql += " AND org_id = ?"
                params.append(org_id)
            if user_id:
                sql += " AND user_id = ?"
                params.append(user_id)
            sql += " ORDER BY created_at ASC"
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    async def get_all(self, agent_id: str, limit: int = 50, org_id: str = "", user_id: str = "") -> list[MemoryEntry]:
        """获取 Agent 的所有记忆。"""
        await self.init()
        async with self._connect() as db:
            sql = """SELECT id, agent_id, content, type, importance, mission_id,
                          created_at, decay_weight
                   FROM memories
                   WHERE agent_id = ?"""
            params: list = [agent_id]
            if org_id:
                sql += " AND org_id = ?"
                params.append(org_id)
            if user_id:
                sql += " AND user_id = ?"
                params.append(user_id)
            sql += " ORDER BY created_at DESC LIMIT ?"
            params.append(limit)
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    async def count(self, agent_id: str, type: str | None = None, org_id: str = "", user_id: str = "") -> int:
        """统计记忆数量。"""
        await self.init()
        async with self._connect() as db:
            sql = "SELECT COUNT(*) FROM memories WHERE agent_id = ?"
            params: list = [agent_id]
            if type:
                sql += " AND type = ?"
                params.append(type)
            if org_id:
                sql += " AND org_id = ?"
                params.append(org_id)
            if user_id:
                sql += " AND user_id = ?"
                params.append(user_id)
            cursor = await db.execute(sql, params)
            row = await cursor.fetchone()
            return row[0] if row else 0

    # ── 修改 ──────────────────────────────────────────────

    async def promote_to_long_term(self, memory_id: str, importance: float | None = None) -> bool:
        """将短期记忆提升为长期记忆。"""
        await self.init()
        async with self._connect() as db:
            if importance is not None:
                await db.execute(
                    "UPDATE memories SET type = 'long_term', importance = ? WHERE id = ?",
                    (importance, memory_id),
                )
            else:
                await db.execute(
                    "UPDATE memories SET type = 'long_term' WHERE id = ?",
                    (memory_id,),
                )
            await db.commit()
            return db.total_changes > 0

    async def update_importance(self, memory_id: str, importance: float) -> bool:
        """更新记忆重要度。"""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                "UPDATE memories SET importance = ? WHERE id = ?",
                (importance, memory_id),
            )
            await db.commit()
            return db.total_changes > 0

    async def delete(self, memory_id: str) -> bool:
        """删除单条记忆。"""
        await self.init()
        async with self._connect() as db:
            await db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            await db.commit()
            return db.total_changes > 0

    async def delete_old_short_term(self, agent_id: str, keep: int = 20, user_id: str = "") -> int:
        """清理旧的短期记忆，仅保留最近 keep 条。"""
        await self.init()
        async with self._connect() as db:
            sql = """SELECT id FROM memories
                   WHERE agent_id = ? AND type = 'short_term'"""
            params: list = [agent_id]
            if user_id:
                sql += " AND user_id = ?"
                params.append(user_id)
            sql += " ORDER BY created_at DESC LIMIT -1 OFFSET ?"
            params.append(keep)
            cursor = await db.execute(sql, params)
            old_ids = [row[0] for row in await cursor.fetchall()]
            if not old_ids:
                return 0
            placeholders = ",".join("?" for _ in old_ids)
            await db.execute(
                f"DELETE FROM memories WHERE id IN ({placeholders})",
                old_ids,
            )
            await db.commit()
            deleted = db.total_changes
            logger.info("清理短期记忆: agent=%s deleted=%d", agent_id, deleted)
            return deleted

    async def clear(self, agent_id: str, user_id: str = "", org_id: str = "") -> int:
        """清空 Agent 的全部记忆（按用户隔离）。"""
        await self.init()
        async with self._connect() as db:
            sql = "DELETE FROM memories WHERE agent_id = ?"
            params: list = [agent_id]
            if user_id:
                sql += " AND user_id = ?"
                params.append(user_id)
            if org_id:
                sql += " AND org_id = ?"
                params.append(org_id)
            await db.execute(sql, params)
            await db.commit()
            deleted = db.total_changes
            logger.info("清空记忆: agent=%s user=%s deleted=%d", agent_id, user_id, deleted)
            return deleted

    # ── 内部 ──────────────────────────────────────────────

    async def _query(self, agent_id: str, type: str, limit: int, org_id: str = "", user_id: str = "") -> list[MemoryEntry]:
        await self.init()
        async with self._connect() as db:
            sql = """SELECT id, agent_id, content, type, importance, mission_id,
                          created_at, decay_weight
                   FROM memories
                   WHERE agent_id = ? AND type = ?"""
            params: list = [agent_id, type]
            if org_id:
                sql += " AND org_id = ?"
                params.append(org_id)
            if user_id:
                sql += " AND user_id = ?"
                params.append(user_id)
            sql += " ORDER BY created_at DESC LIMIT ?"
            params.append(limit)
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            return [self._row_to_entry(r) for r in rows]

    async def update(self, memory_id: str, updates: dict) -> bool:
        """通用字段更新（V3.2 记忆提炼等场景使用）。"""
        await self.init()
        if not updates:
            return False
        set_parts = []
        values = []
        for k, v in updates.items():
            set_parts.append(f"{k} = ?")
            values.append(v)
        values.append(memory_id)
        async with self._connect() as db:
            await db.execute(
                f"UPDATE memories SET {', '.join(set_parts)} WHERE id = ?",
                values,
            )
            await db.commit()
            return db.total_changes > 0

    async def get_undistilled(
        self, agent_id: str, since: str | None = None, limit: int = 100
    ) -> list[MemoryEntry]:
        """获取未提炼的记忆（V3.2 记忆提炼使用）。"""
        await self.init()
        sql = """SELECT id, agent_id, content, type, importance, mission_id,
                        created_at, decay_weight, category, source,
                        importance_label, scope, related_to, is_distilled,
                        distilled_into, access_count, last_accessed_at
                 FROM memories
                 WHERE agent_id = ? AND is_distilled = 0"""
        params: list = [agent_id]
        if since:
            sql += " AND created_at >= ?"
            params.append(since)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        async with self._connect() as db:
            cursor = await db.execute(sql, params)
            rows = await cursor.fetchall()
            return [self._row_to_entry_v2(r) for r in rows]

    @staticmethod
    def _row_to_entry(row: tuple) -> MemoryEntry:
        return MemoryEntry(
            id=row[0],
            agent_id=row[1],
            content=row[2],
            type=row[3],
            importance=row[4],
            mission_id=row[5] or None,
            created_at=row[6],
            decay_weight=row[7],
        )

    @staticmethod
    def _row_to_entry_v2(row: tuple) -> MemoryEntry:
        """V3.2: 解析包含新字段的完整行。"""
        return MemoryEntry(
            id=row[0],
            agent_id=row[1],
            content=row[2],
            type=row[3],
            importance=row[4],
            mission_id=row[5] or None,
            created_at=row[6],
            decay_weight=row[7],
            category=row[8] if len(row) > 8 else "insight",
            source=row[9] if len(row) > 9 else "auto_extract",
            importance_label=row[10] if len(row) > 10 else "medium",
            scope=row[11] if len(row) > 11 else "private",
            related_to=row[12] if len(row) > 12 and row[12] else None,
            is_distilled=bool(row[13]) if len(row) > 13 else False,
            distilled_into=row[14] if len(row) > 14 and row[14] else None,
            access_count=row[15] if len(row) > 15 else 0,
            last_accessed_at=row[16] if len(row) > 16 and row[16] else None,
        )

    # ── 对话历史 (V5.2) ─────────────────────────────────────

    async def save_conversation_message(
        self,
        session_id: str,
        role: str,
        content: str,
        agent_id: str = "",
        agent_name: str = "",
        model_used: str = "",
        tokens_used: int = 0,
        user_id: str = "",
        org_id: str = "",
    ) -> None:
        """保存一条对话消息到 conversation_messages 表。"""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO conversation_messages
                   (session_id, role, content, agent_id, agent_name, model_used, tokens_used, user_id, org_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
                (session_id, role, content, agent_id, agent_name, model_used, tokens_used, user_id, org_id),
            )
            await db.commit()

    async def get_message_before(self, session_id: str, message_id: str) -> str | None:
        """获取指定消息之前的最后一条用户消息内容（用于反馈关联）。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                """SELECT content FROM conversation_messages
                   WHERE session_id = ? AND role = 'user'
                   ORDER BY created_at DESC LIMIT 1""",
                (session_id,),
            )
            row = await cursor.fetchone()
            return row[0] if row else None

    async def get_conversation_history(
        self,
        session_id: str,
        limit: int = 20,
        org_id: str = "",
        user_id: str = "",
    ) -> list[dict]:
        """
        获取指定 session 的最近 N 条对话消息。

        Returns:
            [{"role": "user"|"assistant", "content": "...", "agent_id": "...", "created_at": "..."}]
        """
        await self.init()
        async with self._connect() as db:
            # 构建 WHERE 条件：session_id 必选，org_id/user_id 可选
            where_parts = ["session_id = ?"]
            params: list = [session_id]
            if org_id:
                where_parts.append("org_id = ?")
                params.append(org_id)
            if user_id:
                where_parts.append("user_id = ?")
                params.append(user_id)
            where_clause = " AND ".join(where_parts)
            params.append(limit)
            cursor = await db.execute(
                f"""SELECT role, content, agent_id, agent_name, created_at
                    FROM (
                        SELECT id, role, content, agent_id, agent_name, created_at
                        FROM conversation_messages
                        WHERE {where_clause}
                        ORDER BY id DESC
                        LIMIT ?
                    ) sub
                    ORDER BY id ASC""",
                tuple(params),
            )
            rows = await cursor.fetchall()
        return [
            {
                "role": r[0],
                "content": r[1],
                "agent_id": r[2],
                "agent_name": r[3],
                "created_at": r[4],
            }
            for r in rows
        ]

    async def cleanup_old_conversations(self, days: int = 7) -> int:
        """清理 N 天前的对话记录。返回删除行数。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM conversation_messages WHERE created_at < datetime('now', ?)",
                (f"-{days} days",),
            )
            await db.commit()
            return cursor.rowcount

    # ── V6.4: 用户管理 ──────────────────────────────────────

    async def create_user(
        self,
        user_id: str,
        username: str,
        password_hash: str,
        salt: str,
        display_name: str = "",
        role: str = "user",
        industry: str = "",
        sub_industry: str = "",
    ) -> bool:
        """创建用户。返回 True 成功，False 表示用户名已存在。"""
        await self.init()
        async with self._connect() as db:
            try:
                await db.execute(
                    "INSERT INTO users (id, username, password_hash, salt, display_name, role, industry, sub_industry) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (user_id, username, password_hash, salt, display_name, role, industry, sub_industry),
                )
                await db.commit()
                return True
            except Exception:
                return False

    async def get_user_by_username(self, username: str) -> dict | None:
        """按用户名查询用户。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT id, username, password_hash, salt, display_name, role, "
                "created_at, last_login_at, must_change_password, phone, plan, trial_expires_at, "
                "industry, sub_industry, onboarded, org_id FROM users WHERE username = ?",
                (username,),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            return dict(row)

    async def update_last_login(self, user_id: str) -> None:
        """更新用户最后登录时间。"""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                "UPDATE users SET last_login_at = datetime('now') WHERE id = ?",
                (user_id,),
            )
            await db.commit()

    # ── V7: 多用户管理 ──────────────────────────────────────

    async def list_users(self, org_id: str = "") -> list[dict]:
        """列出用户（排除 password_hash 和 salt）。org_id 非空时仅返回该组织成员。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            if org_id:
                cursor = await db.execute(
                    "SELECT id, username, display_name, role, created_at, last_login_at, "
                    "phone, plan, trial_expires_at, industry, sub_industry, org_id "
                    "FROM users WHERE org_id = ? ORDER BY created_at ASC",
                    (org_id,),
                )
            else:
                cursor = await db.execute(
                    "SELECT id, username, display_name, role, created_at, last_login_at, "
                    "phone, plan, trial_expires_at, industry, sub_industry, org_id "
                    "FROM users ORDER BY created_at ASC"
                )
            return [dict(row) for row in await cursor.fetchall()]

    async def get_user_by_id(self, user_id: str) -> dict | None:
        """按 ID 查询用户（排除 password_hash 和 salt）。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT id, username, display_name, role, created_at, last_login_at, "
                "must_change_password, phone, plan, trial_expires_at, "
                "industry, sub_industry, onboarded, org_id FROM users WHERE id = ?",
                (user_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def update_user(
        self, user_id: str, *, display_name: str | None = None,
        role: str | None = None, password_hash: str | None = None,
        salt: str | None = None, industry: str | None = None,
        sub_industry: str | None = None, onboarded: int | None = None,
        org_id: str | None = None,
    ) -> bool:
        """更新用户信息。返回是否有行被更新。"""
        await self.init()
        fields, values = [], []
        if display_name is not None:
            fields.append("display_name = ?")
            values.append(display_name)
        if role is not None:
            fields.append("role = ?")
            values.append(role)
        if password_hash is not None and salt is not None:
            fields.append("password_hash = ?")
            values.append(password_hash)
            fields.append("salt = ?")
            values.append(salt)
        if industry is not None:
            fields.append("industry = ?")
            values.append(industry)
        if sub_industry is not None:
            fields.append("sub_industry = ?")
            values.append(sub_industry)
        if onboarded is not None:
            fields.append("onboarded = ?")
            values.append(onboarded)
        if org_id is not None:
            fields.append("org_id = ?")
            values.append(org_id)
        if not fields:
            return False
        values.append(user_id)
        async with self._connect() as db:
            cursor = await db.execute(
                f"UPDATE users SET {', '.join(fields)} WHERE id = ?", values
            )
            await db.commit()
            return cursor.rowcount > 0

    async def delete_user(self, user_id: str) -> tuple[bool, str]:
        """
        删除用户。禁止删除最后一个 superadmin。
        返回 (success, message)。
        """
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT role, org_id FROM users WHERE id = ?", (user_id,)
            )
            row = await cursor.fetchone()
            if not row:
                return False, "用户不存在"
            if row["role"] == "superadmin":
                cursor2 = await db.execute(
                    "SELECT COUNT(*) as cnt FROM users WHERE role = 'superadmin'"
                )
                cnt_row = await cursor2.fetchone()
                if cnt_row and cnt_row["cnt"] <= 1:
                    return False, "不能删除最后一个超级管理员"
            # 同时清理 org_members
            await db.execute(
                "DELETE FROM org_members WHERE user_id = ?", (user_id,)
            )
            await db.execute("DELETE FROM users WHERE id = ?", (user_id,))
            await db.commit()
            return True, "已删除"

    # ── V8: 密码管理 ──────────────────────────────────────

    async def change_user_password(
        self, user_id: str, password_hash: str, salt: str
    ) -> bool:
        """修改用户密码并清除 must_change_password 标记。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "UPDATE users SET password_hash = ?, salt = ?, must_change_password = 0 "
                "WHERE id = ?",
                (password_hash, salt, user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    # ── V7: 会话标题 & 搜索 ──────────────────────────────────

    async def upsert_session_title(
        self, session_id: str, title: str, user_id: str = "", org_id: str = "",
    ) -> None:
        """插入或更新会话标题。"""
        await self.init()
        async with self._connect() as db:
            await db.execute("""
                INSERT INTO chat_sessions (session_id, title, user_id, org_id, updated_at)
                VALUES (?, ?, ?, ?, datetime('now'))
                ON CONFLICT(session_id) DO UPDATE SET
                    title = excluded.title,
                    org_id = CASE WHEN excluded.org_id != '' THEN excluded.org_id ELSE chat_sessions.org_id END,
                    updated_at = datetime('now')
            """, (session_id, title, user_id, org_id))
            await db.commit()

    async def get_session_title(self, session_id: str) -> str | None:
        """获取会话自定义标题。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT title FROM chat_sessions WHERE session_id = ?",
                (session_id,),
            )
            row = await cursor.fetchone()
            return row[0] if row else None

    async def search_messages(
        self, keyword: str, limit: int = 50, user_id: str = "", org_id: str = "",
    ) -> list[dict]:
        """全文搜索消息内容。org_id 非空时按组织过滤，user_id 非空时进一步按用户过滤。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            where_parts = ["cm.content LIKE ?"]
            params: list = [f"%{keyword}%"]
            if org_id:
                where_parts.append("cm.org_id = ?")
                params.append(org_id)
            if user_id:
                where_parts.append("(cm.user_id = ? OR cs.user_id = ?)")
                params.extend([user_id, user_id])
            params.append(limit)
            cursor = await db.execute(f"""
                SELECT cm.session_id, cm.role, cm.content, cm.created_at,
                       cs.title as session_title
                FROM conversation_messages cm
                LEFT JOIN chat_sessions cs ON cm.session_id = cs.session_id
                WHERE {' AND '.join(where_parts)}
                ORDER BY cm.created_at DESC
                LIMIT ?
            """, tuple(params))
            return [dict(row) for row in await cursor.fetchall()]

    async def list_chat_sessions(
        self, limit: int = 30, user_id: str = "", org_id: str = "",
    ) -> list[dict]:
        """
        列出聊天会话（按最后消息时间降序）。
        org_id 非空时按组织过滤（主隔离边界），user_id 可进一步细分。
        """
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            where_parts: list[str] = []
            params: list = []
            if org_id:
                where_parts.append("(cs.org_id = ? OR cm.org_id = ?)")
                params.extend([org_id, org_id])
            if user_id:
                where_parts.append("(cs.user_id = ? OR cm.user_id = ?)")
                params.extend([user_id, user_id])
            where_clause = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
            params.append(limit)
            cursor = await db.execute(f"""
                SELECT
                    cm.session_id,
                    COUNT(*) as message_count,
                    MAX(cm.created_at) as last_message_at,
                    MIN(CASE WHEN cm.role = 'user' THEN cm.content END) as first_user_message,
                    cs.title as custom_title
                FROM conversation_messages cm
                LEFT JOIN chat_sessions cs ON cm.session_id = cs.session_id
                {where_clause}
                GROUP BY cm.session_id
                ORDER BY last_message_at DESC
                LIMIT ?
            """, tuple(params))
            rows = await cursor.fetchall()
            sessions = []
            for row in rows:
                custom = row["custom_title"]
                if custom:
                    title = custom
                else:
                    first_msg = row["first_user_message"] or ""
                    title = first_msg[:40].strip() or "新对话"
                sessions.append({
                    "session_id": row["session_id"],
                    "title": title,
                    "message_count": row["message_count"],
                    "last_message_at": row["last_message_at"],
                })
            return sessions

    async def delete_chat_session(self, session_id: str, org_id: str = "") -> int:
        """删除指定会话的所有消息及会话记录。返回删除消息行数。"""
        await self.init()
        async with self._connect() as db:
            if org_id:
                cursor = await db.execute(
                    "DELETE FROM conversation_messages WHERE session_id = ? AND org_id = ?",
                    (session_id, org_id),
                )
                await db.execute(
                    "DELETE FROM chat_sessions WHERE session_id = ? AND org_id = ?",
                    (session_id, org_id),
                )
            else:
                cursor = await db.execute(
                    "DELETE FROM conversation_messages WHERE session_id = ?",
                    (session_id,),
                )
                await db.execute(
                    "DELETE FROM chat_sessions WHERE session_id = ?",
                    (session_id,),
                )
            await db.commit()
            return cursor.rowcount

    # ── V20: 消息反馈 ─────────────────────────────────────

    async def upsert_message_feedback(
        self, session_id: str, message_id: str, rating: str,
        reason: str = "", user_id: str = "",
    ) -> None:
        """保存或更新消息反馈（同一消息只保留一条）。"""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO message_feedback (session_id, message_id, rating, reason, user_id)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(session_id, message_id) DO UPDATE SET
                     rating = excluded.rating,
                     reason = excluded.reason,
                     created_at = datetime('now')""",
                (session_id, message_id, rating, reason, user_id),
            )
            await db.commit()

    async def delete_message_feedback(
        self, session_id: str, message_id: str,
    ) -> None:
        """删除消息反馈（取消投票）。"""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                "DELETE FROM message_feedback WHERE session_id = ? AND message_id = ?",
                (session_id, message_id),
            )
            await db.commit()

    async def get_session_feedbacks(self, session_id: str, user_id: str = "") -> list[dict]:
        """获取指定会话的所有反馈。"""
        await self.init()
        async with self._connect() as db:
            if user_id:
                cursor = await db.execute(
                    "SELECT message_id, rating, reason, created_at FROM message_feedback WHERE session_id = ? AND user_id = ?",
                    (session_id, user_id),
                )
            else:
                cursor = await db.execute(
                    "SELECT message_id, rating, reason, created_at FROM message_feedback WHERE session_id = ?",
                    (session_id,),
                )
            rows = await cursor.fetchall()
            return [
                {"message_id": r[0], "rating": r[1], "reason": r[2], "created_at": r[3]}
                for r in rows
            ]

    # ── V21: AI 效能分析 ─────────────────────────────────

    async def save_usage_analytics(
        self, session_id: str, message_id: str, capability: str,
        tokens_used: int = 0, tools_used: str = "[]",
        rag_hit_count: int = 0, rag_avg_score: float = 0,
        user_id: str = "", position_id: str = "",
    ) -> None:
        await self.init()
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO usage_analytics
                   (session_id, message_id, capability, tokens_used, tools_used,
                    rag_hit_count, rag_avg_score, user_id, position_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id, message_id) DO UPDATE SET
                     capability=excluded.capability, tokens_used=excluded.tokens_used,
                     tools_used=excluded.tools_used, rag_hit_count=excluded.rag_hit_count,
                     rag_avg_score=excluded.rag_avg_score""",
                (session_id, message_id, capability, tokens_used, tools_used,
                 rag_hit_count, rag_avg_score, user_id, position_id),
            )
            await db.commit()

    async def get_session_usage(self, session_id: str) -> list[dict]:
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT message_id, capability, tokens_used, tools_used, rag_hit_count, rag_avg_score, created_at "
                "FROM usage_analytics WHERE session_id = ? ORDER BY created_at",
                (session_id,),
            )
            rows = await cursor.fetchall()
            return [
                {"message_id": r[0], "capability": r[1], "tokens_used": r[2],
                 "tools_used": r[3], "rag_hit_count": r[4], "rag_avg_score": r[5],
                 "created_at": r[6]}
                for r in rows
            ]

    async def get_daily_usage(self, user_id: str, date: str = "") -> dict:
        """获取用户某天的用量汇总。date 格式 YYYY-MM-DD，默认今天。"""
        await self.init()
        if not date:
            from datetime import date as _date
            date = _date.today().isoformat()
        async with self._connect() as db:
            # 按能力分类汇总
            cursor = await db.execute(
                """SELECT capability, SUM(tokens_used) as total_tokens, COUNT(*) as count
                   FROM usage_analytics
                   WHERE user_id = ? AND created_at LIKE ?
                   GROUP BY capability""",
                (user_id, f"{date}%"),
            )
            rows = await cursor.fetchall()
            by_capability = {r[0]: {"tokens": r[1], "count": r[2]} for r in rows}

            # 总计
            cursor2 = await db.execute(
                """SELECT COUNT(DISTINCT session_id), SUM(tokens_used), COUNT(*)
                   FROM usage_analytics
                   WHERE user_id = ? AND created_at LIKE ?""",
                (user_id, f"{date}%"),
            )
            summary = await cursor2.fetchone()

            return {
                "date": date,
                "total_sessions": summary[0] or 0,
                "total_tokens": summary[1] or 0,
                "total_messages": summary[2] or 0,
                "by_capability": by_capability,
            }

    async def get_weekly_usage(self, user_id: str) -> list[dict]:
        """获取用户最近7天的每日用量趋势。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                """SELECT DATE(created_at) as day, SUM(tokens_used), COUNT(*)
                   FROM usage_analytics
                   WHERE user_id = ? AND created_at >= datetime('now', '-7 days')
                   GROUP BY DATE(created_at) ORDER BY day""",
                (user_id,),
            )
            rows = await cursor.fetchall()
            return [{"date": r[0], "tokens": r[1], "count": r[2]} for r in rows]

    async def get_period_stats(self, user_id: str, time_range: str = "week") -> dict:
        """
        获取指定时间段的综合统计（用于周/月洞察面板）。

        返回: {
          period, start_date,
          usage: {total_sessions, total_tokens, total_messages, by_capability, daily_trend},
          events: {total, by_type},
          feedback: {up, down},
          patterns: {new_count, total_count},
          playbook: {active_rules, new_rules},
        }
        """
        await self.init()
        from datetime import date, timedelta

        today = date.today()
        if time_range == "week":
            start = today - timedelta(days=today.weekday())
        else:
            start = today.replace(day=1)
        start_str = start.isoformat()

        result: dict = {"period": time_range, "start_date": start_str}

        async with self._connect() as db:
            # ── 用量统计 ──
            cursor = await db.execute(
                """SELECT COUNT(DISTINCT session_id), SUM(tokens_used), COUNT(*),
                          capability
                   FROM usage_analytics
                   WHERE user_id = ? AND created_at >= ?
                   GROUP BY capability""",
                (user_id, start_str),
            )
            rows = await cursor.fetchall()
            total_sessions = set()
            total_tokens = 0
            total_messages = 0
            by_capability: dict = {}
            for r in rows:
                total_sessions.add(r[0])
                total_tokens += r[1] or 0
                total_messages += r[2] or 0
                by_capability[r[3]] = {"tokens": r[1] or 0, "count": r[2] or 0}

            # 每日趋势
            cursor2 = await db.execute(
                """SELECT DATE(created_at) as day, COUNT(*), SUM(tokens_used)
                   FROM usage_analytics
                   WHERE user_id = ? AND created_at >= ?
                   GROUP BY day ORDER BY day""",
                (user_id, start_str),
            )
            daily_trend = [{"date": r[0], "count": r[1], "tokens": r[2] or 0}
                           for r in await cursor2.fetchall()]

            result["usage"] = {
                "total_sessions": len(total_sessions),
                "total_tokens": total_tokens,
                "total_messages": total_messages,
                "by_capability": by_capability,
                "daily_trend": daily_trend,
            }

            # ── 事件统计 ──
            cursor3 = await db.execute(
                """SELECT event_type, COUNT(*) FROM workstation_events
                   WHERE user_id = ? AND created_at >= ?
                   GROUP BY event_type""",
                (user_id, start_str),
            )
            evt_rows = await cursor3.fetchall()
            events_by_type = {r[0]: r[1] for r in evt_rows}
            result["events"] = {
                "total": sum(events_by_type.values()),
                "by_type": events_by_type,
            }

            # ── 反馈统计 ──
            cursor4 = await db.execute(
                """SELECT rating, COUNT(*) FROM message_feedback
                   WHERE created_at >= ? AND user_id = ?
                   GROUP BY rating""",
                (start_str, user_id),
            )
            fb_rows = await cursor4.fetchall()
            feedback = {r[0]: r[1] for r in fb_rows}
            result["feedback"] = {
                "up": feedback.get("up", 0),
                "down": feedback.get("down", 0),
            }

            # ── 学习模式统计 ──
            try:
                cursor5 = await db.execute(
                    """SELECT COUNT(*) FROM user_patterns
                       WHERE user_id = ? AND created_at >= ?""",
                    (user_id, start_str),
                )
                new_patterns = (await cursor5.fetchone())[0] or 0
                cursor6 = await db.execute(
                    "SELECT COUNT(*) FROM user_patterns WHERE user_id = ?",
                    (user_id,),
                )
                total_patterns = (await cursor6.fetchone())[0] or 0
            except Exception:
                new_patterns = 0
                total_patterns = 0
            result["patterns"] = {"new_count": new_patterns, "total_count": total_patterns}

            # ── Playbook 统计 ──
            try:
                cursor7 = await db.execute(
                    """SELECT COUNT(*), SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END)
                       FROM playbook WHERE status = 'active'""",
                    (start_str,),
                )
                pb_row = await cursor7.fetchone()
                result["playbook"] = {
                    "active_rules": pb_row[0] or 0,
                    "new_rules": pb_row[1] or 0,
                }
            except Exception:
                result["playbook"] = {"active_rules": 0, "new_rules": 0}

            # ── 最忙时段（按小时）──
            cursor8 = await db.execute(
                """SELECT CAST(strftime('%%H', created_at) AS INTEGER) as hour, COUNT(*)
                   FROM usage_analytics
                   WHERE user_id = ? AND created_at >= ?
                   GROUP BY hour ORDER BY COUNT(*) DESC LIMIT 3""",
                (user_id, start_str),
            )
            peak_hours = [{"hour": r[0], "count": r[1]} for r in await cursor8.fetchall()]
            result["peak_hours"] = peak_hours

        return result

    async def save_user_signal(
        self, session_id: str, message_id: str, signal_type: str,
        user_id: str = "",
    ) -> None:
        """保存用户行为信号（复用 V19 user_signals 表）。"""
        import uuid
        await self.init()
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO user_signals (id, user_id, signal_type, context_type, context_id, detail) "
                "VALUES (?, ?, ?, 'session', ?, ?)",
                (str(uuid.uuid4()), user_id, signal_type, session_id,
                 f'{{"message_id": "{message_id}"}}'),
            )
            await db.commit()

    async def get_quality_stats(self, user_id: str, days: int = 7) -> dict:
        """计算用户最近 N 天的质量指标。"""
        await self.init()
        async with self._connect() as db:
            date_filter = f"datetime('now', '-{days} days')"

            # 反馈统计
            cursor = await db.execute(
                f"SELECT rating, COUNT(*) FROM message_feedback "
                f"WHERE user_id = ? AND created_at >= {date_filter} GROUP BY rating",
                (user_id,),
            )
            fb = {r[0]: r[1] for r in await cursor.fetchall()}
            feedback_up = fb.get("up", 0)
            feedback_down = fb.get("down", 0)
            feedback_total = feedback_up + feedback_down

            # 信号统计 (V19 schema: context_type='session' for analytics signals)
            cursor2 = await db.execute(
                f"SELECT signal_type, COUNT(*) FROM user_signals "
                f"WHERE user_id = ? AND context_type = 'session' AND created_at >= {date_filter} GROUP BY signal_type",
                (user_id,),
            )
            signals = {r[0]: r[1] for r in await cursor2.fetchall()}

            # 总 AI 回复数
            cursor3 = await db.execute(
                f"SELECT COUNT(*) FROM usage_analytics "
                f"WHERE user_id = ? AND created_at >= {date_filter}",
                (user_id,),
            )
            total_completions = (await cursor3.fetchone())[0] or 0

            # RAG 命中率
            cursor4 = await db.execute(
                f"SELECT COUNT(*), AVG(rag_avg_score) FROM usage_analytics "
                f"WHERE user_id = ? AND rag_hit_count > 0 AND created_at >= {date_filter}",
                (user_id,),
            )
            rag_row = await cursor4.fetchone()
            rag_queries = rag_row[0] or 0
            rag_avg = rag_row[1] or 0

            # 复制率 = copy 次数 / 总回复数
            copy_count = signals.get("copy", 0)
            adoption_rate = round(copy_count / total_completions, 2) if total_completions else 0

            # 反馈正面率
            positive_rate = round(feedback_up / feedback_total, 2) if feedback_total else 0

            # 知识命中率（有 RAG 的回复占比）
            knowledge_hit_rate = round(rag_queries / total_completions, 2) if total_completions else 0

            # 综合质量分 (0-100)
            score = min(100, int(
                positive_rate * 40 +
                adoption_rate * 30 +
                knowledge_hit_rate * 20 +
                min(1, total_completions / 20) * 10  # 使用活跃度
            ))

            return {
                "days": days,
                "total_completions": total_completions,
                "feedback_up": feedback_up,
                "feedback_down": feedback_down,
                "positive_rate": positive_rate,
                "copy_count": copy_count,
                "download_count": signals.get("download", 0),
                "regenerate_count": signals.get("regenerate", 0),
                "adoption_rate": adoption_rate,
                "rag_queries": rag_queries,
                "rag_avg_score": round(rag_avg, 3),
                "knowledge_hit_rate": knowledge_hit_rate,
                "quality_score": score,
            }

    async def get_quality_trend(self, user_id: str, weeks: int = 4) -> list[dict]:
        """按周计算质量分趋势。"""
        await self.init()
        result = []
        async with self._connect() as db:
            for i in range(weeks - 1, -1, -1):
                start = f"datetime('now', '-{(i + 1) * 7} days')"
                end = f"datetime('now', '-{i * 7} days')"

                cursor = await db.execute(
                    f"SELECT COUNT(*) FROM usage_analytics "
                    f"WHERE user_id = ? AND created_at >= {start} AND created_at < {end}",
                    (user_id,),
                )
                total = (await cursor.fetchone())[0] or 0

                cursor2 = await db.execute(
                    f"SELECT COUNT(*) FROM message_feedback "
                    f"WHERE user_id = ? AND rating = 'up' AND created_at >= {start} AND created_at < {end}",
                    (user_id,),
                )
                ups = (await cursor2.fetchone())[0] or 0

                cursor3 = await db.execute(
                    f"SELECT COUNT(*) FROM user_signals "
                    f"WHERE user_id = ? AND signal_type = 'copy' AND context_type = 'session' "
                    f"AND created_at >= {start} AND created_at < {end}",
                    (user_id,),
                )
                copies = (await cursor3.fetchone())[0] or 0

                fb_rate = round(ups / total, 2) if total else 0
                adopt_rate = round(copies / total, 2) if total else 0
                score = min(100, int(fb_rate * 40 + adopt_rate * 30 + min(1, total / 20) * 30))

                result.append({
                    "week": weeks - i,
                    "total": total,
                    "feedback_up": ups,
                    "copy_count": copies,
                    "score": score,
                })
        return result

    # ── V7: 审计日志 ──────────────────────────────────────

    async def insert_audit_log(
        self, action: str, *,
        user_id: str = "", username: str = "",
        target: str = "", details: str = "", ip_address: str = "",
    ) -> None:
        """插入审计日志。"""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO audit_logs (user_id, username, action, target, details, ip_address) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, username, action, target, details, ip_address),
            )
            await db.commit()

    async def list_audit_logs(
        self, *, page: int = 1, limit: int = 50,
        action: str | None = None, user_id: str | None = None,
    ) -> dict:
        """分页查询审计日志。返回 {items, total, page, limit}。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            where, params = [], []
            if action:
                where.append("action = ?")
                params.append(action)
            if user_id:
                where.append("user_id = ?")
                params.append(user_id)
            where_sql = (" WHERE " + " AND ".join(where)) if where else ""

            # Total count
            cursor = await db.execute(
                f"SELECT COUNT(*) FROM audit_logs{where_sql}", params
            )
            total = (await cursor.fetchone())[0]

            # Paged results
            offset = (page - 1) * limit
            cursor2 = await db.execute(
                f"SELECT * FROM audit_logs{where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            )
            items = [dict(row) for row in await cursor2.fetchall()]
            return {"items": items, "total": total, "page": page, "limit": limit}

    # ── V8: 数据导出 ──────────────────────────────────────

    async def export_conversations(
        self, *, session_id: str | None = None, limit: int = 5000
    ) -> list[dict]:
        """导出会话消息。可按 session_id 过滤。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            if session_id:
                cursor = await db.execute(
                    "SELECT * FROM conversation_messages WHERE session_id = ? "
                    "ORDER BY created_at ASC LIMIT ?",
                    (session_id, limit),
                )
            else:
                cursor = await db.execute(
                    "SELECT * FROM conversation_messages ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                )
            return [dict(row) for row in await cursor.fetchall()]

    async def export_audit_logs(self, limit: int = 1000) -> list[dict]:
        """导出审计日志。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            )
            return [dict(row) for row in await cursor.fetchall()]

    # ── V7: 通知系统 ──────────────────────────────────────

    async def create_notification(
        self, *, user_id: str = "", org_id: str = "", type: str = "info",
        title: str = "", message: str = "", related_id: str = "",
    ) -> int:
        """创建通知。返回新通知 ID。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "INSERT INTO notifications (user_id, org_id, type, title, message, related_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, org_id, type, title, message, related_id),
            )
            await db.commit()
            return cursor.lastrowid or 0

    async def list_notifications(self, user_id: str = "", org_id: str = "", limit: int = 30) -> list[dict]:
        """列出用户的通知（最近 limit 条），按 org_id 隔离。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            if user_id and org_id:
                cursor = await db.execute(
                    "SELECT * FROM notifications WHERE (user_id = ? OR user_id = '') "
                    "AND org_id = ? ORDER BY created_at DESC LIMIT ?",
                    (user_id, org_id, limit),
                )
            elif user_id:
                cursor = await db.execute(
                    "SELECT * FROM notifications WHERE user_id = ? OR user_id = '' "
                    "ORDER BY created_at DESC LIMIT ?",
                    (user_id, limit),
                )
            else:
                cursor = await db.execute(
                    "SELECT * FROM notifications ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                )
            return [dict(row) for row in await cursor.fetchall()]

    async def mark_notification_read(self, notif_id: int) -> bool:
        """标记单条通知为已读。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "UPDATE notifications SET read = 1 WHERE id = ?", (notif_id,)
            )
            await db.commit()
            return cursor.rowcount > 0

    async def mark_all_notifications_read(self, user_id: str = "", org_id: str = "") -> int:
        """标记所有通知为已读。返回更新行数。"""
        await self.init()
        async with self._connect() as db:
            if user_id and org_id:
                cursor = await db.execute(
                    "UPDATE notifications SET read = 1 WHERE (user_id = ? OR user_id = '') "
                    "AND org_id = ? AND read = 0",
                    (user_id, org_id),
                )
            elif user_id:
                cursor = await db.execute(
                    "UPDATE notifications SET read = 1 WHERE (user_id = ? OR user_id = '') AND read = 0",
                    (user_id,),
                )
            else:
                cursor = await db.execute("UPDATE notifications SET read = 1 WHERE read = 0")
            await db.commit()
            return cursor.rowcount

    async def count_unread_notifications(self, user_id: str = "", org_id: str = "") -> int:
        """统计未读通知数。"""
        await self.init()
        async with self._connect() as db:
            if user_id and org_id:
                cursor = await db.execute(
                    "SELECT COUNT(*) FROM notifications WHERE (user_id = ? OR user_id = '') "
                    "AND org_id = ? AND read = 0",
                    (user_id, org_id),
                )
            elif user_id:
                cursor = await db.execute(
                    "SELECT COUNT(*) FROM notifications WHERE (user_id = ? OR user_id = '') AND read = 0",
                    (user_id,),
                )
            else:
                cursor = await db.execute("SELECT COUNT(*) FROM notifications WHERE read = 0")
            return (await cursor.fetchone())[0]

    # ── V15: 组织级设置 ──────────────────────────────────

    async def get_org_settings(self, org_id: str) -> dict[str, str]:
        """获取组织的所有设置项。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT setting_key, setting_value FROM org_settings WHERE org_id = ?",
                (org_id,),
            )
            return {row[0]: row[1] for row in await cursor.fetchall()}

    async def set_org_setting(self, org_id: str, key: str, value: str) -> None:
        """设置组织的某个配置项（upsert）。"""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO org_settings (org_id, setting_key, setting_value, updated_at) "
                "VALUES (?, ?, ?, datetime('now')) "
                "ON CONFLICT(org_id, setting_key) DO UPDATE SET "
                "setting_value = excluded.setting_value, updated_at = excluded.updated_at",
                (org_id, key, value),
            )
            await db.commit()

    async def set_org_settings_batch(self, org_id: str, settings: dict[str, str]) -> None:
        """批量设置组织配置项。"""
        await self.init()
        async with self._connect() as db:
            for key, value in settings.items():
                await db.execute(
                    "INSERT INTO org_settings (org_id, setting_key, setting_value, updated_at) "
                    "VALUES (?, ?, ?, datetime('now')) "
                    "ON CONFLICT(org_id, setting_key) DO UPDATE SET "
                    "setting_value = excluded.setting_value, updated_at = excluded.updated_at",
                    (org_id, key, value),
                )
            await db.commit()

    # ── V10: 短信验证码 + 试用体系 ────────────────────────────

    async def save_sms_code(
        self, phone: str, code: str, purpose: str = "register", ttl_minutes: int = 5
    ) -> str:
        """保存短信验证码，返回 id。"""
        await self.init()
        code_id = uuid.uuid4().hex[:12]
        expires_at = (datetime.utcnow() + timedelta(minutes=ttl_minutes)).isoformat()
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO sms_verification_codes (id, phone, code, purpose, expires_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (code_id, phone, code, purpose, expires_at),
            )
            await db.commit()
        return code_id

    async def verify_sms_code(self, phone: str, code: str, purpose: str = "register") -> bool:
        """验证短信码：匹配 + 未过期 + 未使用。验证成功后标记为已用。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM sms_verification_codes "
                "WHERE phone = ? AND code = ? AND purpose = ? AND used = 0 "
                "AND expires_at > datetime('now') "
                "ORDER BY created_at DESC LIMIT 1",
                (phone, code, purpose),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute(
                "UPDATE sms_verification_codes SET used = 1 WHERE id = ?",
                (row[0],),
            )
            await db.commit()
            return True

    async def get_user_by_phone(self, phone: str) -> dict | None:
        """按手机号查询用户。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT id, username, phone, plan, trial_expires_at, role, "
                "created_at, last_login_at FROM users WHERE phone = ?",
                (phone,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def create_user_with_trial(
        self,
        user_id: str,
        username: str,
        phone: str,
        password_hash: str,
        salt: str,
        trial_days: int = 3,
    ) -> bool:
        """创建带试用期的用户。返回 True 成功，False 用户名/手机号冲突。"""
        await self.init()
        trial_expires = (datetime.utcnow() + timedelta(days=trial_days)).isoformat()
        async with self._connect() as db:
            try:
                await db.execute(
                    "INSERT INTO users (id, username, phone, password_hash, salt, role, plan, trial_expires_at, onboarded) "
                    "VALUES (?, ?, ?, ?, ?, 'member', 'trial', ?, 1)",
                    (user_id, username, phone, password_hash, salt, trial_expires),
                )
                await db.commit()
                return True
            except Exception:
                return False

    async def get_expiring_trials(self, within_hours: int = 24) -> list[dict]:
        """查询即将过期的试用用户（在指定小时数内到期）。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT id, username, phone, plan, trial_expires_at, created_at, last_login_at "
                "FROM users WHERE plan = 'trial' "
                "AND trial_expires_at != '' "
                "AND trial_expires_at <= datetime('now', '+' || ? || ' hours') "
                "AND trial_expires_at > datetime('now') "
                "ORDER BY trial_expires_at ASC",
                (str(within_hours),),
            )
            return [dict(row) for row in await cursor.fetchall()]

    # ── V11: Admin 查询方法 ──────────────────────────────────

    async def count_users_by_role(self) -> dict:
        """统计各角色用户数。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT role, COUNT(*) as cnt FROM users GROUP BY role"
            )
            return {row[0]: row[1] for row in await cursor.fetchall()}

    async def count_leads_by_status(self) -> dict:
        """统计各状态线索数。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT status, COUNT(*) as cnt FROM leads GROUP BY status"
            )
            return {row[0]: row[1] for row in await cursor.fetchall()}

    async def count_active_trials(self) -> int:
        """统计活跃试用用户数。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT COUNT(*) FROM users WHERE plan = 'trial' "
                "AND trial_expires_at > datetime('now')"
            )
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def count_leads_period(self, period: str = 'today') -> int:
        """统计指定时间段线索数。period: 'today' | 'week'"""
        await self.init()
        async with self._connect() as db:
            if period == 'today':
                where = "created_at >= date('now')"
            else:  # week
                where = "created_at >= date('now', '-7 days')"
            cursor = await db.execute(f"SELECT COUNT(*) FROM leads WHERE {where}")
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def query_leads(
        self,
        page: int = 1,
        limit: int = 20,
        status: str = "",
        industry: str = "",
        search: str = "",
        date_from: str = "",
        date_to: str = "",
    ) -> tuple[list[dict], int]:
        """分页查询线索，返回 (items, total)。"""
        await self.init()
        conditions = []
        params: list = []

        if status:
            conditions.append("status = ?")
            params.append(status)
        if industry:
            conditions.append("industry = ?")
            params.append(industry)
        if search:
            conditions.append("(name LIKE ? OR phone LIKE ? OR company LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like, like])
        if date_from:
            conditions.append("created_at >= ?")
            params.append(date_from)
        if date_to:
            conditions.append("created_at <= ?")
            params.append(date_to + " 23:59:59")

        where = " AND ".join(conditions) if conditions else "1=1"

        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            # Total count
            cursor = await db.execute(
                f"SELECT COUNT(*) FROM leads WHERE {where}", params
            )
            total_row = await cursor.fetchone()
            total = total_row[0] if total_row else 0

            # Paginated items
            offset = (page - 1) * limit
            cursor = await db.execute(
                f"SELECT * FROM leads WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            )
            items = [dict(row) for row in await cursor.fetchall()]

        return items, total

    async def update_lead_status(self, lead_id: str, status: str) -> bool:
        """更新线索状态。"""
        await self.init()
        valid_statuses = {'new', 'contacted', 'converted', 'lost'}
        if status not in valid_statuses:
            return False
        async with self._connect() as db:
            cursor = await db.execute(
                "UPDATE leads SET status = ? WHERE id = ?",
                (status, lead_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    # ── V12: 行业管理方法 ──────────────────────────────────

    async def list_industries(self) -> list[dict]:
        """获取完整行业树（含子行业）。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            industries = [dict(r) for r in await (await db.execute(
                "SELECT * FROM industries ORDER BY sort_order, created_at"
            )).fetchall()]
            subs = [dict(r) for r in await (await db.execute(
                "SELECT * FROM sub_industries ORDER BY sort_order, created_at"
            )).fetchall()]
            # Group children
            sub_map: dict[str, list[dict]] = {}
            for s in subs:
                sub_map.setdefault(s["industry_id"], []).append(s)
            for ind in industries:
                ind["children"] = sub_map.get(ind["id"], [])
            return industries

    async def create_industry(self, ind_id: str, label: str) -> bool:
        """创建新行业。"""
        await self.init()
        async with self._connect() as db:
            try:
                max_order = (await (await db.execute("SELECT MAX(sort_order) FROM industries")).fetchone())[0] or 0
                await db.execute(
                    "INSERT INTO industries (id, label, sort_order) VALUES (?, ?, ?)",
                    (ind_id, label, max_order + 1)
                )
                await db.commit()
                return True
            except Exception:
                return False

    async def update_industry(self, ind_id: str, label: str) -> bool:
        """更新行业名称。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute("UPDATE industries SET label = ? WHERE id = ?", (label, ind_id))
            await db.commit()
            return cursor.rowcount > 0

    async def delete_industry(self, ind_id: str) -> tuple[bool, str]:
        """删除行业（系统预置不可删）。"""
        await self.init()
        async with self._connect() as db:
            row = await (await db.execute("SELECT is_system FROM industries WHERE id = ?", (ind_id,))).fetchone()
            if not row:
                return False, "行业不存在"
            if row[0]:
                return False, "系统预置行业不可删除"
            await db.execute("DELETE FROM sub_industries WHERE industry_id = ?", (ind_id,))
            await db.execute("DELETE FROM industries WHERE id = ?", (ind_id,))
            await db.commit()
            return True, "已删除"

    async def create_sub_industry(self, sub_id: str, industry_id: str, label: str) -> bool:
        """创建子行业。"""
        await self.init()
        async with self._connect() as db:
            try:
                max_order = (await (await db.execute(
                    "SELECT MAX(sort_order) FROM sub_industries WHERE industry_id = ?", (industry_id,)
                )).fetchone())[0] or 0
                await db.execute(
                    "INSERT INTO sub_industries (id, industry_id, label, sort_order) VALUES (?, ?, ?, ?)",
                    (sub_id, industry_id, label, max_order + 1)
                )
                await db.commit()
                return True
            except Exception:
                return False

    async def update_sub_industry(self, sub_id: str, label: str) -> bool:
        """更新子行业名称。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute("UPDATE sub_industries SET label = ? WHERE id = ?", (label, sub_id))
            await db.commit()
            return cursor.rowcount > 0

    async def delete_sub_industry(self, sub_id: str) -> tuple[bool, str]:
        """删除子行业（系统预置不可删）。"""
        await self.init()
        async with self._connect() as db:
            row = await (await db.execute("SELECT is_system FROM sub_industries WHERE id = ?", (sub_id,))).fetchone()
            if not row:
                return False, "子行业不存在"
            if row[0]:
                return False, "系统预置子行业不可删除"
            await db.execute("DELETE FROM sub_industries WHERE id = ?", (sub_id,))
            await db.commit()
            return True, "已删除"

    # ── V12: 技能包管理方法 ──────────────────────────────────

    async def list_skill_packs(self) -> list[dict]:
        """获取所有技能包"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM skill_packs ORDER BY is_system DESC, created_at"
            )).fetchall()
            return [dict(r) for r in rows]

    async def get_skill_pack(self, pack_id: str) -> dict | None:
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM skill_packs WHERE id = ?", (pack_id,))).fetchone()
            return dict(row) if row else None

    async def create_skill_pack(self, pack_id: str, data: dict) -> bool:
        """创建技能包（V22: 支持全部字段）。"""
        await self.init()
        async with self._connect() as db:
            try:
                fields = [
                    "id", "name", "description", "category", "tier", "icon", "color",
                    "required_tools", "capabilities", "knowledge_template", "target_industries",
                    "display_name", "guidance", "trigger_patterns", "tools_required",
                    "recommended_positions", "status", "source", "author_id",
                    "reviewed_by", "reviewed_at", "review_notes", "security_level",
                    "version", "org_id",
                ]
                values = [
                    pack_id,
                    data.get("name", ""),
                    data.get("description", ""),
                    data.get("category", "general"),
                    data.get("tier", "free"),
                    data.get("icon", "Sparkles"),
                    data.get("color", "#4ECDC4"),
                    data.get("required_tools", "[]"),
                    data.get("capabilities", "[]"),
                    data.get("knowledge_template", ""),
                    data.get("target_industries", "[]"),
                    data.get("display_name", data.get("name", "")),
                    data.get("guidance", ""),
                    data.get("trigger_patterns", "[]"),
                    data.get("tools_required", data.get("required_tools", "[]")),
                    data.get("recommended_positions", "[]"),
                    data.get("status", "draft"),
                    data.get("source", "user_created"),
                    data.get("author_id", ""),
                    data.get("reviewed_by", ""),
                    data.get("reviewed_at", ""),
                    data.get("review_notes", ""),
                    data.get("security_level", "standard"),
                    data.get("version", "1.0.0"),
                    data.get("org_id", ""),
                ]
                placeholders = ", ".join(["?"] * len(fields))
                cols = ", ".join(fields)
                await db.execute(f"INSERT INTO skill_packs ({cols}) VALUES ({placeholders})", values)
                await db.commit()
                return True
            except Exception as e:
                logger.warning("create_skill_pack 失败: %s", e)
                return False

    async def update_skill_pack(self, pack_id: str, data: dict) -> bool:
        """更新技能包。data 可包含任意可更新字段"""
        await self.init()
        allowed = {"name", "description", "category", "tier", "icon", "color",
                   "required_tools", "capabilities", "knowledge_template",
                   "target_industries", "enabled",
                   "display_name", "guidance", "trigger_patterns", "tools_required",
                   "recommended_positions", "status", "source", "author_id",
                   "reviewed_by", "reviewed_at", "review_notes", "security_level",
                   "version", "org_id", "used_count", "avg_satisfaction"}
        fields, values = [], []
        for key in allowed:
            if key in data:
                val = data[key]
                if isinstance(val, (list, dict)):
                    val = json.dumps(val, ensure_ascii=False)
                fields.append(f"{key} = ?")
                values.append(val)
        if not fields:
            return False
        fields.append("updated_at = datetime('now')")
        values.append(pack_id)
        async with self._connect() as db:
            cursor = await db.execute(
                f"UPDATE skill_packs SET {', '.join(fields)} WHERE id = ?", values
            )
            await db.commit()
            return cursor.rowcount > 0

    async def delete_skill_pack(self, pack_id: str) -> tuple[bool, str]:
        await self.init()
        async with self._connect() as db:
            row = await (await db.execute("SELECT is_system FROM skill_packs WHERE id = ?", (pack_id,))).fetchone()
            if not row:
                return False, "技能包不存在"
            if row[0]:
                return False, "系统预置技能包不可删除"
            await db.execute("DELETE FROM skill_assignments WHERE skill_pack_id = ?", (pack_id,))
            await db.execute("DELETE FROM skill_packs WHERE id = ?", (pack_id,))
            await db.commit()
            return True, "已删除"

    async def list_skill_assignments(self, skill_pack_id: str = "", target_type: str = "", target_id: str = "") -> list[dict]:
        """查询技能包分配。支持按 pack_id、target_type、target_id 筛选"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            conditions, params = [], []
            if skill_pack_id:
                conditions.append("sa.skill_pack_id = ?")
                params.append(skill_pack_id)
            if target_type:
                conditions.append("sa.target_type = ?")
                params.append(target_type)
            if target_id:
                conditions.append("sa.target_id = ?")
                params.append(target_id)
            where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
            rows = await (await db.execute(
                f"SELECT sa.*, sp.name as skill_pack_name FROM skill_assignments sa "
                f"LEFT JOIN skill_packs sp ON sa.skill_pack_id = sp.id "
                f"{where} ORDER BY sa.created_at DESC", params
            )).fetchall()
            return [dict(r) for r in rows]

    async def create_skill_assignment(self, assign_id: str, skill_pack_id: str, target_type: str, target_id: str, assigned_by: str = "") -> tuple[bool, str]:
        """分配技能包到行业或用户"""
        await self.init()
        if target_type not in ("industry", "user", "position"):
            return False, "target_type 必须是 industry, user 或 position"
        async with self._connect() as db:
            try:
                await db.execute(
                    "INSERT INTO skill_assignments (id, skill_pack_id, target_type, target_id, assigned_by) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (assign_id, skill_pack_id, target_type, target_id, assigned_by)
                )
                await db.commit()
                return True, "分配成功"
            except Exception as e:
                if "UNIQUE" in str(e):
                    return False, "该分配已存在"
                return False, str(e)

    async def delete_skill_assignment(self, assign_id: str) -> bool:
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute("DELETE FROM skill_assignments WHERE id = ?", (assign_id,))
            await db.commit()
            return cursor.rowcount > 0

    async def get_skill_pack_stats(self) -> dict:
        """获取技能包概览统计"""
        await self.init()
        async with self._connect() as db:
            total = (await (await db.execute("SELECT COUNT(*) FROM skill_packs")).fetchone())[0]
            enabled = (await (await db.execute("SELECT COUNT(*) FROM skill_packs WHERE enabled = 1")).fetchone())[0]

            # Assignments by type
            rows = await (await db.execute(
                "SELECT target_type, COUNT(*) as cnt FROM skill_assignments GROUP BY target_type"
            )).fetchall()
            by_type = {r[0]: r[1] for r in rows}

            # By tier
            rows = await (await db.execute(
                "SELECT tier, COUNT(*) as cnt FROM skill_packs GROUP BY tier"
            )).fetchall()
            by_tier = {r[0]: r[1] for r in rows}

            # By category
            rows = await (await db.execute(
                "SELECT category, COUNT(*) as cnt FROM skill_packs GROUP BY category"
            )).fetchall()
            by_category = {r[0]: r[1] for r in rows}

            # Assignments by pack
            rows = await (await db.execute(
                """SELECT sa.skill_pack_id, sp.name, COUNT(*) as cnt
                   FROM skill_assignments sa
                   JOIN skill_packs sp ON sa.skill_pack_id = sp.id
                   GROUP BY sa.skill_pack_id"""
            )).fetchall()
            by_pack = [{"skill_pack_id": r[0], "name": r[1], "count": r[2]} for r in rows]

            return {
                "total_packs": total,
                "enabled_packs": enabled,
                "by_category": by_category,
                "by_tier": by_tier,
                "total_assignments": sum(by_type.values()) if by_type else 0,
                "assignments_by_type": by_type,
                "assignments_by_pack": by_pack,
            }

    # ── V22: Skill 市场扩展方法 ────────────────────────────────

    async def get_skills_for_position(self, position_id: str, org_id: str = "") -> list[dict]:
        """获取岗位可用的所有 Skill（预制 + 已安装），仅 active 状态。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            # 1. 通过 skill_assignments 分配到该岗位的
            assigned = await (await db.execute(
                """SELECT sp.* FROM skill_packs sp
                   JOIN skill_assignments sa ON sp.id = sa.skill_pack_id
                   WHERE sa.target_type = 'position' AND sa.target_id = ?
                   AND sa.enabled = 1 AND sp.status = 'active'""",
                (position_id,),
            )).fetchall()
            # 2. 推荐给该岗位的系统 Skill
            recommended = await (await db.execute(
                """SELECT * FROM skill_packs
                   WHERE status = 'active' AND is_system = 1
                   AND recommended_positions LIKE ?""",
                (f'%"{position_id}"%',),
            )).fetchall()
            # 合并去重
            seen = set()
            result = []
            for row in list(assigned) + list(recommended):
                d = dict(row)
                if d["id"] not in seen:
                    seen.add(d["id"])
                    result.append(d)
            return result

    async def add_skill_audit(self, skill_id: str, action: str, actor_id: str, detail: str = "") -> None:
        """记录 Skill 审计日志。"""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO skill_audit_logs (id, skill_id, action, actor_id, detail) VALUES (?, ?, ?, ?, ?)",
                (uuid.uuid4().hex[:12], skill_id, action, actor_id, detail),
            )
            await db.commit()

    async def get_skill_audits(self, skill_id: str, limit: int = 20) -> list[dict]:
        """获取 Skill 审计日志。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM skill_audit_logs WHERE skill_id = ? ORDER BY created_at DESC LIMIT ?",
                (skill_id, limit),
            )).fetchall()
            return [dict(r) for r in rows]

    async def increment_skill_usage(self, skill_id: str) -> None:
        """递增 Skill 使用次数。"""
        await self.init()
        async with self._connect() as db:
            await db.execute(
                "UPDATE skill_packs SET used_count = used_count + 1, updated_at = datetime('now') WHERE id = ?",
                (skill_id,),
            )
            await db.commit()

    # ── V14: 组织管理 ──────────────────────────────────────────

    async def create_organization(
        self, org_id: str, name: str, created_by: str,
        industry: str = "", sub_industry: str = "",
        plan: str = "free", max_seats: int = 5,
        contact_name: str = "", contact_phone: str = "", contact_email: str = "",
    ) -> bool:
        """创建组织。返回 True 成功。"""
        await self.init()
        async with self._connect() as db:
            try:
                await db.execute(
                    "INSERT INTO organizations "
                    "(id, name, industry, sub_industry, plan, max_seats, created_by, "
                    " contact_name, contact_phone, contact_email) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (org_id, name, industry, sub_industry, plan, max_seats, created_by,
                     contact_name, contact_phone, contact_email),
                )
                await db.commit()
                return True
            except Exception:
                return False

    async def get_organization(self, org_id: str) -> dict | None:
        """获取组织信息。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM organizations WHERE id = ?", (org_id,))
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def update_organization(self, org_id: str, **kwargs) -> bool:
        """更新组织信息。"""
        await self.init()
        allowed = {"name", "industry", "sub_industry", "plan", "max_seats", "status",
                    "contact_name", "contact_phone", "contact_email", "created_by"}
        fields, values = [], []
        for k, v in kwargs.items():
            if k in allowed and v is not None:
                fields.append(f"{k} = ?")
                values.append(v)
        if not fields:
            return False
        fields.append("updated_at = datetime('now')")
        values.append(org_id)
        async with self._connect() as db:
            cursor = await db.execute(
                f"UPDATE organizations SET {', '.join(fields)} WHERE id = ?", values
            )
            await db.commit()
            return cursor.rowcount > 0

    async def list_organizations(
        self, search: str = "", page: int = 1, limit: int = 50,
    ) -> dict:
        """列出所有组织（superadmin 用），支持搜索、分页、成员数。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            where_clause = ""
            params: list = []
            if search:
                where_clause = (
                    " WHERE o.name LIKE ? OR o.contact_name LIKE ? OR o.contact_phone LIKE ?"
                )
                like = f"%{search}%"
                params = [like, like, like]

            # 总数
            count_row = await (await db.execute(
                f"SELECT COUNT(*) FROM organizations o{where_clause}", params
            )).fetchone()
            total = count_row[0]

            # 带成员数的分页查询
            offset = (page - 1) * limit
            cursor = await db.execute(f"""
                SELECT o.*, COUNT(om.id) AS member_count
                FROM organizations o
                LEFT JOIN org_members om ON o.id = om.org_id
                {where_clause}
                GROUP BY o.id
                ORDER BY o.created_at DESC
                LIMIT ? OFFSET ?
            """, (*params, limit, offset))
            items = [dict(row) for row in await cursor.fetchall()]
            return {"items": items, "total": total, "page": page, "limit": limit}

    # ── V14: 组织成员管理 ──────────────────────────────────────

    async def add_org_member(
        self, org_id: str, user_id: str, role: str = "member", invited_by: str = ""
    ) -> tuple[bool, str]:
        """添加组织成员。检查坐席上限。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            # 检查坐席上限
            org = await (await db.execute(
                "SELECT max_seats FROM organizations WHERE id = ?", (org_id,)
            )).fetchone()
            if not org:
                return False, "组织不存在"
            count = (await (await db.execute(
                "SELECT COUNT(*) FROM org_members WHERE org_id = ?", (org_id,)
            )).fetchone())[0]
            if count >= org["max_seats"]:
                return False, f"坐席已满（上限 {org['max_seats']}）"
            member_id = uuid.uuid4().hex[:12]
            try:
                await db.execute(
                    "INSERT INTO org_members (id, org_id, user_id, role, invited_by) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (member_id, org_id, user_id, role, invited_by),
                )
                await db.execute(
                    "UPDATE users SET org_id = ? WHERE id = ?", (org_id, user_id)
                )
                await db.commit()
                return True, "已添加"
            except Exception:
                return False, "用户已在组织中"

    async def remove_org_member(self, org_id: str, user_id: str) -> tuple[bool, str]:
        """移除组织成员。不允许移除 owner。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                "SELECT role FROM org_members WHERE org_id = ? AND user_id = ?",
                (org_id, user_id),
            )).fetchone()
            if not row:
                return False, "成员不存在"
            if row["role"] == "owner":
                return False, "不能移除组织所有者"
            await db.execute(
                "DELETE FROM org_members WHERE org_id = ? AND user_id = ?",
                (org_id, user_id),
            )
            await db.execute(
                "UPDATE users SET org_id = '' WHERE id = ?", (user_id,)
            )
            await db.commit()
            return True, "已移除"

    async def update_org_member_role(
        self, org_id: str, user_id: str, new_role: str
    ) -> tuple[bool, str]:
        """更新成员角色。"""
        await self.init()
        if new_role not in ("owner", "admin", "member"):
            return False, "无效角色"
        async with self._connect() as db:
            cursor = await db.execute(
                "UPDATE org_members SET role = ? WHERE org_id = ? AND user_id = ?",
                (new_role, org_id, user_id),
            )
            await db.commit()
            return cursor.rowcount > 0, "已更新" if cursor.rowcount > 0 else "成员不存在"

    async def list_org_members(self, org_id: str) -> list[dict]:
        """列出组织所有成员（含用户信息）。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("""
                SELECT om.id, om.org_id, om.user_id, om.role as org_role, om.joined_at,
                       u.username, u.display_name, u.last_login_at
                FROM org_members om
                JOIN users u ON om.user_id = u.id
                WHERE om.org_id = ?
                ORDER BY om.joined_at ASC
            """, (org_id,))
            return [dict(row) for row in await cursor.fetchall()]

    async def get_user_org(self, user_id: str) -> dict | None:
        """获取用户所属组织及其组织内角色。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("""
                SELECT o.id as org_id, o.name as org_name, o.industry, o.sub_industry,
                       o.plan, o.status, om.role as org_role
                FROM org_members om
                JOIN organizations o ON om.org_id = o.id
                WHERE om.user_id = ?
                LIMIT 1
            """, (user_id,))
            row = await cursor.fetchone()
            return dict(row) if row else None

    # ── V14: 组织 Profile CRUD ─────────────────────────────────

    async def get_org_profile(self, org_id: str) -> dict | None:
        """获取组织 Profile 配置。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM org_profiles WHERE org_id = ?", (org_id,)
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def upsert_org_profile(self, org_id: str, **kwargs) -> bool:
        """创建或更新组织 Profile。"""
        await self.init()
        async with self._connect() as db:
            existing = await (await db.execute(
                "SELECT org_id FROM org_profiles WHERE org_id = ?", (org_id,)
            )).fetchone()
            if existing:
                allowed = {
                    "profile_name", "industry", "sub_industry", "company_name",
                    "team_size", "profile_config", "squad_config", "guardrails", "status",
                }
                fields, values = [], []
                for k, v in kwargs.items():
                    if k in allowed and v is not None:
                        fields.append(f"{k} = ?")
                        values.append(v if not isinstance(v, dict) else json.dumps(v, ensure_ascii=False))
                if not fields:
                    return False
                fields.append("updated_at = datetime('now')")
                values.append(org_id)
                await db.execute(
                    f"UPDATE org_profiles SET {', '.join(fields)} WHERE org_id = ?", values
                )
            else:
                profile_name = kwargs.get("profile_name", "")
                industry = kwargs.get("industry", "")
                sub_industry = kwargs.get("sub_industry", "")
                company_name = kwargs.get("company_name", "")
                team_size = kwargs.get("team_size", "")
                pc = kwargs.get("profile_config", {})
                sc = kwargs.get("squad_config", {})
                gr = kwargs.get("guardrails", {})
                await db.execute(
                    "INSERT INTO org_profiles "
                    "(org_id, profile_name, industry, sub_industry, company_name, team_size, "
                    "profile_config, squad_config, guardrails) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (org_id, profile_name, industry, sub_industry, company_name, team_size,
                     json.dumps(pc, ensure_ascii=False) if isinstance(pc, dict) else pc,
                     json.dumps(sc, ensure_ascii=False) if isinstance(sc, dict) else sc,
                     json.dumps(gr, ensure_ascii=False) if isinstance(gr, dict) else gr),
                )
            await db.commit()
            return True

    async def list_org_agents(self, org_id: str) -> list[dict]:
        """获取组织的所有 Agent。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM org_agents WHERE org_id = ? AND enabled = 1 "
                "ORDER BY sort_order, created_at",
                (org_id,),
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def upsert_org_agent(self, org_id: str, agent_id: str, data: dict) -> bool:
        """创建或更新组织 Agent。"""
        await self.init()
        async with self._connect() as db:
            existing = await (await db.execute(
                "SELECT id FROM org_agents WHERE org_id = ? AND agent_id = ?",
                (org_id, agent_id),
            )).fetchone()
            _json = lambda v: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else (v or "")
            if existing:
                fields, values = [], []
                for k in ("name", "role", "persona", "soul_snippet", "sort_order", "enabled"):
                    if k in data:
                        fields.append(f"{k} = ?")
                        values.append(data[k])
                for k in ("rules", "identity", "config", "skill_ids"):
                    if k in data:
                        fields.append(f"{k} = ?")
                        values.append(_json(data[k]))
                if not fields:
                    return False
                fields.append("updated_at = datetime('now')")
                values.extend([org_id, agent_id])
                await db.execute(
                    f"UPDATE org_agents SET {', '.join(fields)} WHERE org_id = ? AND agent_id = ?",
                    values,
                )
            else:
                row_id = uuid.uuid4().hex[:12]
                await db.execute(
                    "INSERT INTO org_agents "
                    "(id, org_id, agent_id, name, role, persona, soul_snippet, rules, identity, config, skill_ids, sort_order) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (row_id, org_id, agent_id,
                     data.get("name", agent_id),
                     data.get("role", ""),
                     data.get("persona", ""),
                     data.get("soul_snippet", ""),
                     _json(data.get("rules", [])),
                     _json(data.get("identity", {})),
                     _json(data.get("config", {})),
                     _json(data.get("skill_ids", [])),
                     data.get("sort_order", 0)),
                )
            await db.commit()
            return True

    async def delete_org_agent(self, org_id: str, agent_id: str) -> bool:
        """删除组织 Agent。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM org_agents WHERE org_id = ? AND agent_id = ?",
                (org_id, agent_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def list_org_scenarios(self, org_id: str) -> list[dict]:
        """获取组织的场景列表。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM org_scenarios WHERE org_id = ? AND enabled = 1 "
                "ORDER BY created_at",
                (org_id,),
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def upsert_org_scenario(self, org_id: str, scenario_id: str, data: dict) -> bool:
        """创建或更新组织场景。"""
        await self.init()
        _json = lambda v: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else (v or "")
        async with self._connect() as db:
            row_id = uuid.uuid4().hex[:12]
            await db.execute("""
                INSERT INTO org_scenarios
                (id, org_id, scenario_id, name, tagline, icon, color,
                 agents_involved, suggested_prompt, expected_outputs, estimated_minutes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(org_id, scenario_id) DO UPDATE SET
                    name = excluded.name,
                    tagline = excluded.tagline,
                    icon = excluded.icon,
                    color = excluded.color,
                    agents_involved = excluded.agents_involved,
                    suggested_prompt = excluded.suggested_prompt,
                    expected_outputs = excluded.expected_outputs,
                    estimated_minutes = excluded.estimated_minutes
            """, (row_id, org_id, scenario_id,
                  data.get("name", ""),
                  data.get("tagline", ""),
                  data.get("icon", "package"),
                  data.get("color", "#4ECDC4"),
                  _json(data.get("agents_involved", [])),
                  data.get("suggested_prompt", ""),
                  _json(data.get("expected_outputs", [])),
                  data.get("estimated_minutes", 5)))
            await db.commit()
            return True

    async def list_org_workflows(self, org_id: str) -> list[dict]:
        """获取组织的工作流列表。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM org_workflows WHERE org_id = ? AND enabled = 1 "
                "ORDER BY created_at",
                (org_id,),
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def upsert_org_workflow(self, org_id: str, workflow_id: str, data: dict) -> bool:
        """创建或更新组织工作流。"""
        await self.init()
        import json
        from uuid import uuid4
        now = datetime.now().isoformat()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM org_workflows WHERE org_id = ? AND workflow_id = ?",
                (org_id, workflow_id),
            )
            row = await cursor.fetchone()
            trigger_json = json.dumps(data.get("trigger_config", {}), ensure_ascii=False)
            nodes_json = json.dumps(data.get("nodes", []), ensure_ascii=False)
            metadata_json = json.dumps(data.get("metadata", {}), ensure_ascii=False)
            if row:
                await db.execute(
                    """UPDATE org_workflows SET name=?, description=?, trigger_config=?,
                       nodes=?, metadata=?, enabled=1, updated_at=?
                       WHERE org_id=? AND workflow_id=?""",
                    (data.get("name", workflow_id), data.get("description", ""),
                     trigger_json, nodes_json, metadata_json, now, org_id, workflow_id),
                )
            else:
                await db.execute(
                    """INSERT INTO org_workflows
                       (id, org_id, workflow_id, name, description, trigger_config, nodes, metadata, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (uuid4().hex[:16], org_id, workflow_id,
                     data.get("name", workflow_id), data.get("description", ""),
                     trigger_json, nodes_json, metadata_json, now, now),
                )
            await db.commit()
        return True

    async def list_org_skills(self, org_id: str) -> list[dict]:
        """获取组织的技能列表。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM org_skills WHERE org_id = ? AND enabled = 1 "
                "ORDER BY created_at",
                (org_id,),
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def list_org_heartbeats(self, org_id: str) -> list[dict]:
        """获取组织的定时任务列表。"""
        await self.init()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM org_heartbeats WHERE org_id = ? AND enabled = 1 "
                "ORDER BY created_at",
                (org_id,),
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def upsert_org_heartbeat(self, org_id: str, heartbeat_id: str, data: dict) -> bool:
        """创建或更新组织定时任务。"""
        await self.init()
        from uuid import uuid4
        now = datetime.now().isoformat()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM org_heartbeats WHERE org_id = ? AND heartbeat_id = ?",
                (org_id, heartbeat_id),
            )
            row = await cursor.fetchone()
            if row:
                await db.execute(
                    """UPDATE org_heartbeats SET name=?, cron=?, agent_id=?,
                       instruction=?, enabled=1
                       WHERE org_id=? AND heartbeat_id=?""",
                    (data.get("name", heartbeat_id), data.get("cron", ""),
                     data.get("agent_id", ""), data.get("instruction", ""),
                     org_id, heartbeat_id),
                )
            else:
                await db.execute(
                    """INSERT INTO org_heartbeats
                       (id, org_id, heartbeat_id, name, cron, agent_id, instruction, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (uuid4().hex[:16], org_id, heartbeat_id,
                     data.get("name", heartbeat_id), data.get("cron", ""),
                     data.get("agent_id", ""), data.get("instruction", ""), now),
                )
            await db.commit()
        return True

    async def has_org_profile(self, org_id: str) -> bool:
        """检查组织是否已配置 AI 团队（有 Agent 即视为已配置）。"""
        await self.init()
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT COUNT(*) FROM org_agents WHERE org_id = ? AND enabled = 1",
                (org_id,),
            )
            count = (await cursor.fetchone())[0]
            return count > 0
