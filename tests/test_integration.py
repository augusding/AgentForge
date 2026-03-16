"""
步骤16 集成测试: 端到端流程验证
"""

import asyncio
import os
import sys
import tempfile
import shutil
from unittest.mock import AsyncMock, MagicMock, patch
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

passed = 0
failed = 0


def check(test_id: str, desc: str, condition: bool, detail: str = ""):
    global passed, failed
    if condition:
        passed += 1
        print(f"  [PASS] {test_id}: {desc}")
    else:
        failed += 1
        print(f"  [FAIL] {test_id}: {desc} — {detail}")


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


# ============================================================
# A. Solo 任务端到端
# ============================================================
print("\n=== A. Solo 任务端到端 ===")

from core.config_loader import ConfigLoader
from core.models import Mission, MissionResult, StepResult
from core.router import MissionRouter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# A1: ConfigLoader 加载 Profile
loader = ConfigLoader(ROOT)
profiles = loader.list_profiles()
check("A1", "发现 Profile >= 4", len(profiles) >= 4, f"found: {profiles}")

# A2: 加载 ecommerce profile
bundle = loader.load_profile("ecommerce")
check("A2", "ecommerce 加载成功", bundle is not None)
check("A3", "ecommerce agents >= 7", len(bundle.agents) >= 7, f"agents={len(bundle.agents)}")
check("A4", "ecommerce squads >= 3", len(bundle.squads) >= 3, f"squads={len(bundle.squads)}")
check("A5", "ecommerce workflows >= 3", len(bundle.workflows) >= 3, f"wf={len(bundle.workflows)}")

# A6: MissionRouter 路由
router = MissionRouter(bundle, default_agent="ceo")
mission = router.route("分析本月销售数据")
check("A6", "Mission 路由成功", mission is not None)
check("A7", "Mission 有 ID", mission.id != "")
check("A8", "Mission 有指令", mission.instruction == "分析本月销售数据")

# A9: 路由描述
desc = router.describe_route(mission)
check("A9", "路由描述非空", len(desc) > 0)

# A10: @agent 路由
mission_analyst = router.route("@analyst 生成周报")
check("A10", "@analyst 路由正确", mission_analyst.target_agent == "analyst")

# A11: AgentRuntime 端到端 (mock LLM)
from core.agent import AgentRuntime
from memory.store import MemoryStore

_tmpdir = tempfile.mkdtemp()
_mem_db = os.path.join(_tmpdir, "mem.db")

# 创建 mock LLM 客户端
mock_llm = MagicMock()
mock_llm_response = MagicMock()
mock_llm_response.content = "根据数据分析，本月销售额同比增长15%，主要增长来自欧美市场。"
mock_llm_response.model = "claude-sonnet-4-5-20250929"
mock_llm_response.provider = "anthropic"
mock_llm_response.input_tokens = 500
mock_llm_response.output_tokens = 200
mock_llm_response.total_tokens = 700
mock_llm_response.finish_reason = "end_turn"
mock_llm_response.duration = 1.5
mock_llm_response.tool_calls = []
mock_llm.chat = AsyncMock(return_value=mock_llm_response)
mock_llm.route_model = MagicMock(return_value="sonnet")

agent_cfg = bundle.get_agent("ceo")
forge_cfg = loader.load_forge_config()
mem_store = MemoryStore(_mem_db)

runtime = AgentRuntime(
    agent_config=agent_cfg,
    forge_config=forge_cfg,
    llm_client=mock_llm,
    memory_store=mem_store,
    profile_bundle=bundle,
)

check("A11", "AgentRuntime 创建成功", runtime is not None)

# A12: 执行 Mission
async def _exec_solo():
    await mem_store.init()
    return await runtime.execute(mission)

result = run(_exec_solo())
check("A12", "Mission 执行完成", result.status == "completed", f"status={result.status}")
check("A13", "结果有内容", len(result.content) > 0, f"content_len={len(result.content)}")
check("A14", "结果有 tokens", result.tokens_used > 0, f"tokens={result.tokens_used}")
check("A15", "结果有 model", result.model_used != "", f"model={result.model_used}")
check("A16", "LLM 被调用", mock_llm.chat.called)


# ============================================================
# B. Squad 协作端到端
# ============================================================
print("\n=== B. Squad 协作端到端 ===")

# B1: Squad 路由（通过 squad 指定）
mission_squad = Mission(
    id="test-squad-001",
    instruction="执行选品调研",
    mode="squad",
    target_squad="product-team",
)
check("B1", "Squad mission 创建成功", mission_squad.mode == "squad")

# B2: 获取 squad 成员
product_squad = bundle.get_squad("product-team")
check("B2", "product-team squad 存在", product_squad is not None)

if product_squad:
    check("B3", "squad 有成员", len(product_squad.members) >= 2, f"members={product_squad.members}")
    check("B4", "squad 有 lead", product_squad.lead != "")

    # B5: 获取 squad 内各 Agent
    squad_agents = bundle.get_squad_agents("product-team")
    check("B5", "squad agents 可获取", len(squad_agents) >= 2)

    # B6: 每个 squad agent 可创建 runtime
    for ag in squad_agents[:2]:
        rt = AgentRuntime(
            agent_config=ag,
            forge_config=forge_cfg,
            llm_client=mock_llm,
            memory_store=mem_store,
            profile_bundle=bundle,
        )
        check(f"B6-{ag.agent_id}", f"Agent '{ag.agent_id}' runtime 可创建", rt is not None)

# B7: Squad 多 Agent 顺序执行 (模拟 CEO 委派)
async def _exec_squad_sim():
    results = []
    squad_agents_list = bundle.get_squad_agents("product-team")
    for ag in squad_agents_list[:2]:
        rt = AgentRuntime(
            agent_config=ag,
            forge_config=forge_cfg,
            llm_client=mock_llm,
            memory_store=mem_store,
            profile_bundle=bundle,
        )
        m = Mission(id=f"squad-{ag.agent_id}", instruction=f"{ag.name}处理子任务")
        r = await rt.execute(m)
        results.append(r)
    return results

squad_results = run(_exec_squad_sim())
check("B7", "Squad 多 Agent 执行成功", len(squad_results) >= 2)
check("B8", "所有 Agent 返回 completed",
      all(r.status == "completed" for r in squad_results))


# ============================================================
# C. Heartbeat 定时任务
# ============================================================
print("\n=== C. Heartbeat 定时任务 ===")

from scheduler.heartbeat import HeartbeatScheduler
from scheduler.cron import CronParser

# C1: 加载 Profile 心跳任务
scheduler = HeartbeatScheduler(check_interval=5)
ecom_profile_path = os.path.join(ROOT, "profiles", "ecommerce")
count = scheduler.load_from_profile(ecom_profile_path)
check("C1", "ecommerce 心跳任务加载 > 0", count > 0, f"count={count}")

# C2: 列出任务
jobs = scheduler.list_jobs()
check("C2", "任务列表 > 0", len(jobs) > 0)
check("C3", "任务有 name", all("name" in j for j in jobs))
check("C4", "任务有 enabled", all("enabled" in j for j in jobs))

# C5: 每个行业 Profile 都有心跳
for pname in ["ecommerce", "internet-product", "real-estate", "education"]:
    pp = os.path.join(ROOT, "profiles", pname)
    hb_file = os.path.join(pp, "heartbeats.yaml")
    check(f"C5-{pname}", f"{pname} 有 heartbeats.yaml", os.path.exists(hb_file))

# C6: Cron 解析准确
next_run = CronParser.next_run("0 9 * * *")
check("C6", "Cron 解析有效", next_run is not None)

# C7: 加载所有 Profile 心跳不报错
for pname in ["internet-product", "real-estate", "education"]:
    pp = os.path.join(ROOT, "profiles", pname)
    s = HeartbeatScheduler()
    c = s.load_from_profile(pp)
    check(f"C7-{pname}", f"{pname} 心跳加载成功 ({c})", c >= 0)


# ============================================================
# D. 故障切换
# ============================================================
print("\n=== D. 故障切换 ===")

from core.llm import ResilientLLMClient
from guardrails.budget import BudgetGuard
from observability.token_tracker import TokenTracker

_tracker_db = os.path.join(_tmpdir, "tracker.db")
tracker = TokenTracker(_tracker_db)
budget = BudgetGuard(forge_cfg, tracker)

# D1: ResilientLLMClient 创建
llm_client = ResilientLLMClient(forge_cfg, tracker, budget)
check("D1", "ResilientLLMClient 创建成功", llm_client is not None)

# D2: 模型解析
provider, model_id = llm_client.resolve_model("sonnet")
check("D2", "sonnet 解析成功", provider == "anthropic" and "sonnet" in model_id,
      f"provider={provider}, model={model_id}")

# D3: fallback chain 存在
fallback = forge_cfg.llm.get("fallback_chain", [])
check("D3", "fallback chain 配置存在", len(fallback) >= 2, f"chain={fallback}")

# D4: 路由模型
simple = llm_client.route_model("simple")
standard = llm_client.route_model("standard")
complex_ = llm_client.route_model("complex")
check("D4", "简单任务路由 haiku", "haiku" in simple)
check("D5", "标准任务路由 sonnet", "sonnet" in standard)
check("D6", "复杂任务路由 opus", "opus" in complex_)

# D7: 预算守卫
check("D7", "BudgetGuard 创建成功", budget is not None)

async def _check_budget():
    await tracker.init()
    result = await budget.check()
    return result

budget_result = run(_check_budget())
check("D8", "初始预算充足", budget_result.allowed)
check("D8b", "预算级别 normal", budget_result.level == "normal", f"level={budget_result.level}")

# D9: 模拟超预算后降级
async def _sim_budget_stress():
    await tracker.init()
    daily_limit = forge_cfg.llm.get("budget", {}).get("daily_limit", 500000)
    # 记录 85% 的预算
    tokens_to_record = int(daily_limit * 0.85)
    await tracker.record("stress-test", "claude-sonnet-4-5-20250929", "anthropic",
                         tokens_to_record, 0, "stress-test", 1.0)
    return await budget.check()

budget_after = run(_sim_budget_stress())
check("D9", "高消耗后预算检查不崩溃", budget_after is not None)
check("D10", "高消耗后 usage_ratio > 0.5", budget_after.usage_ratio > 0.5,
      f"ratio={budget_after.usage_ratio}")


# ============================================================
# E. Token 精算与节省验证
# ============================================================
print("\n=== E. Token 精算与节省验证 ===")

from observability.tracer import MissionTracer
from observability.stats import StatsReporter

_tracker_db2 = os.path.join(_tmpdir, "tracker2.db")
_trace_db = os.path.join(_tmpdir, "trace.db")
tracker2 = TokenTracker(_tracker_db2)
tracer = MissionTracer(_trace_db)
reporter = StatsReporter(tracker2, tracer)

# E1: 记录模拟数据
async def _setup_observability():
    await tracker2.init()
    await tracer.init()

    # 模拟几次调用（不同模型不同 Agent）
    await tracker2.record("ceo", "claude-sonnet-4-5-20250929", "anthropic", 800, 400, "m-e2e-001", 2.0)
    await tracker2.record("analyst", "claude-haiku-4-5-20251001", "anthropic", 300, 100, "m-e2e-001", 0.5)
    await tracker2.record("ceo", "deepseek-chat", "deepseek", 1000, 500, "m-e2e-002", 1.5)

    # 模拟 Mission 追踪
    await tracer.start_trace("m-e2e-001", "分析销售数据", agent="ceo")
    await tracer.log_step("m-e2e-001", "s1", "ceo", "claude-sonnet-4-5-20250929",
                          800, 400, 2.0, 8.5, "pass", "初步分析完成")
    await tracer.log_step("m-e2e-001", "s2", "analyst", "claude-haiku-4-5-20251001",
                          300, 100, 0.5, 9.0, "pass", "数据汇总完成")
    await tracer.end_trace("m-e2e-001", "completed", total_tokens=1600, total_cost=0.01, total_duration=2.5)

    await tracer.start_trace("m-e2e-002", "库存预警", agent="ceo")
    await tracer.log_step("m-e2e-002", "s1", "ceo", "deepseek-chat",
                          1000, 500, 1.5, 7.0, "pass", "预警生成完成")
    await tracer.end_trace("m-e2e-002", "completed", total_tokens=1500, total_cost=0.002, total_duration=1.5)

run(_setup_observability())
check("E1", "观测数据写入成功", True)

# E2: 日报
async def _daily():
    return await reporter.daily_report()

report = run(_daily())
check("E2", "日报有 tokens", report["tokens"]["total"] > 0, f"total={report['tokens']['total']}")
check("E3", "日报有 cost", report["cost"] > 0)
check("E4", "日报有 missions", report["missions"]["total"] >= 2)

# E5: 节省估算
async def _savings():
    return await tracker2.get_savings_estimate()

savings = run(_savings())
check("E5", "节省估算有 ratio", "ratio" in savings)
check("E6", "节省率 > 0", savings.get("ratio", 0) > 0, f"ratio={savings.get('ratio')}")

# E7: 成本计算准确性
cost_sonnet = TokenTracker._estimate_cost("claude-sonnet-4-5-20250929", 1000, 1000)
cost_haiku = TokenTracker._estimate_cost("claude-haiku-4-5-20251001", 1000, 1000)
cost_deepseek = TokenTracker._estimate_cost("deepseek-chat", 1000, 1000)
check("E7", "Sonnet 成本 > Haiku", cost_sonnet > cost_haiku)
check("E8", "Haiku 成本 > DeepSeek", cost_haiku > cost_deepseek)
check("E9", "DeepSeek 成本 > 0", cost_deepseek > 0)

# E10: 周报
async def _weekly():
    return await reporter.weekly_report()

weekly = run(_weekly())
check("E10", "周报有 daily_breakdown", len(weekly["daily_breakdown"]) == 7)
check("E11", "周报 totals > 0", weekly["totals"]["tokens"] > 0)

# E12: Agent 排行
async def _ranking():
    return await reporter.agent_ranking(period="day")

ranking = run(_ranking())
check("E12", "排行有数据", len(ranking) > 0)
check("E13", "排行首位 tokens 最高",
      ranking[0]["tokens"] >= ranking[-1]["tokens"] if len(ranking) >= 2 else True)

# E14: 质量统计
async def _quality():
    return await reporter.quality_stats(days=1)

quality = run(_quality())
check("E14", "质量统计有 pass_rate", "pass_rate" in quality)
check("E15", "pass_rate > 0", quality.get("pass_rate", 0) > 0)


# ============================================================
# F. 全 Profile 配置完整性验证
# ============================================================
print("\n=== F. Profile 配置完整性 ===")

required_files = ["profile.yaml", "squads.yaml", "heartbeats.yaml"]
required_dirs = ["agents", "workflows"]

for pname in profiles:
    profile_dir = os.path.join(ROOT, "profiles", pname)
    if pname.startswith("_"):
        continue

    # 必需文件
    for fname in required_files:
        fpath = os.path.join(profile_dir, fname)
        check(f"F-{pname}-{fname}", f"{pname}/{fname} 存在", os.path.exists(fpath))

    # 必需目录
    for dname in required_dirs:
        dpath = os.path.join(profile_dir, dname)
        check(f"F-{pname}-{dname}", f"{pname}/{dname}/ 存在", os.path.isdir(dpath))

    # 加载验证
    try:
        b = loader.load_profile(pname)
        check(f"F-{pname}-load", f"{pname} 加载成功", True)
        check(f"F-{pname}-agents", f"{pname} 有 agents", len(b.agents) > 0)
        check(f"F-{pname}-squads", f"{pname} 有 squads", len(b.squads) > 0)

        # 每个 Agent 都有必需字段
        for ag in b.agents:
            ok = bool(ag.agent_id and ag.name and ag.soul_core)
            if not ok:
                check(f"F-{pname}-agent-{ag.agent_id}", f"Agent '{ag.agent_id}' 字段完整", False,
                      f"id={ag.agent_id} name={ag.name}")
        check(f"F-{pname}-agent-fields", f"{pname} 所有 Agent 字段完整",
              all(ag.agent_id and ag.name and ag.soul_core for ag in b.agents))

        # CEO agent 存在
        ceo = b.get_agent("ceo")
        check(f"F-{pname}-ceo", f"{pname} 有 CEO agent", ceo is not None)

    except Exception as e:
        check(f"F-{pname}-load", f"{pname} 加载成功", False, str(e))


# ============================================================
# G. CLI 命令注册验证
# ============================================================
print("\n=== G. CLI 命令注册 ===")

# 通过检查 forge.py 的 app 对象来验证命令已注册
from forge import app as forge_app

# 收集所有注册的命令
commands = {}
for info in forge_app.registered_groups:
    commands[info.name] = "group"
for info in forge_app.registered_commands:
    # typer commands
    if hasattr(info, "name") and info.name:
        commands[info.name] = "command"
    elif hasattr(info, "callback") and info.callback:
        commands[info.callback.__name__] = "command"

# 通过帮助文本间接验证
expected_groups = ["config", "agents", "squads", "stats", "memory", "knowledge", "heartbeat", "profile"]
expected_commands = ["version", "doctor", "chat", "mission", "trace", "init", "reload", "serve"]

for grp in expected_groups:
    found = any(grp in str(g.name) for g in forge_app.registered_groups)
    check(f"G-grp-{grp}", f"命令组 '{grp}' 已注册", found)

for cmd in expected_commands:
    found = any(cmd in str(getattr(c, "name", "") or getattr(c.callback, "__name__", ""))
                for c in forge_app.registered_commands)
    check(f"G-cmd-{cmd}", f"命令 '{cmd}' 已注册", found)


# ============================================================
# H. 部署文件完整性
# ============================================================
print("\n=== H. 部署文件 ===")

deploy_files = {
    "Dockerfile": ROOT,
    "docker-compose.yml": ROOT,
    "install.sh": ROOT,
    "README.md": ROOT,
    ".env.example": ROOT,
    "requirements.txt": ROOT,
}

for fname, base in deploy_files.items():
    fpath = os.path.join(base, fname)
    exists = os.path.exists(fpath)
    check(f"H-{fname}", f"{fname} 存在", exists)
    if exists:
        size = os.path.getsize(fpath)
        check(f"H-{fname}-size", f"{fname} 非空 ({size}B)", size > 0)


# ============================================================
# 清理 & 总结
# ============================================================
shutil.rmtree(_tmpdir, ignore_errors=True)

print(f"\n{'='*50}")
print(f"步骤16 集成测试结果: {passed} passed, {failed} failed / {passed + failed} total")
if failed == 0:
    print("ALL TESTS PASSED!")
else:
    print(f"有 {failed} 个测试失败，请检查!")
    sys.exit(1)
