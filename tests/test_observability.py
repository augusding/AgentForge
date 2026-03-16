"""
步骤14 测试: 可观测性 — TokenTracker (增强), MissionTracer, StatsReporter
"""

import asyncio
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from observability.token_tracker import TokenTracker
from observability.tracer import MissionTracer
from observability.stats import StatsReporter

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


# 使用临时数据库
_tmpdir = tempfile.mkdtemp()
TRACKER_DB = os.path.join(_tmpdir, "tracker.db")
TRACER_DB = os.path.join(_tmpdir, "tracer.db")


# ============================================================
# A. TokenTracker — 基础功能 + 增强
# ============================================================
print("\n=== A. TokenTracker ===")

tracker = TokenTracker(TRACKER_DB)

# A1: 初始化
run(tracker.init())
check("A1", "初始化成功", tracker._initialized)

# A2: 记录 Token
run(tracker.record("ceo", "claude-sonnet-4-5-20250929", "anthropic", 500, 200, "m_001", 1.5))
run(tracker.record("analyst", "claude-haiku-4-5-20251001", "anthropic", 300, 100, "m_001", 0.8))
run(tracker.record("ceo", "deepseek-chat", "deepseek", 1000, 500, "m_002", 2.0))

# A3: 日总量
daily = run(tracker.get_daily_total())
check("A3", "日总量 > 0", daily > 0, f"daily={daily}")
check("A4", "日总量正确", daily == (500+200+300+100+1000+500), f"expected=2600, got={daily}")

# A5: 日成本
cost = run(tracker.get_daily_cost())
check("A5", "日成本 > 0", cost > 0, f"cost={cost}")

# A6: 按 Agent 聚合
by_agent = run(tracker.get_daily_by_agent())
check("A6", "按 Agent 有2个", len(by_agent) == 2)
check("A7", "ceo token数最高", by_agent.get("ceo", 0) > by_agent.get("analyst", 0))

# A8: 按 Model 聚合 (sonnet + haiku + deepseek = 3)
by_model = run(tracker.get_daily_by_model())
check("A8", "按 Model 有3个", len(by_model) == 3)

# A9: 调用次数
count = run(tracker.get_daily_call_count())
check("A9", "调用次数=3", count == 3)

# A10: 最近记录
records = run(tracker.get_recent_records(limit=5))
check("A10", "最近记录=3条", len(records) == 3)
check("A11", "记录包含 agent_id", "agent_id" in records[0])

# ── 增强: 周/月聚合 ──
print("\n--- A-ext: 周/月聚合 ---")

# A12: 周报
weekly = run(tracker.get_weekly_total())
check("A12", "周报 total_tokens > 0", weekly["total_tokens"] > 0)
check("A13", "周报 daily 有7条", len(weekly["daily"]) == 7)
check("A14", "周报 today 有数据",
      any(d["tokens"] > 0 for d in weekly["daily"]))

# A15: 月报
monthly = run(tracker.get_monthly_total())
check("A15", "月报 total_tokens > 0", monthly["total_tokens"] > 0)
check("A16", "月报 by_agent 有数据", len(monthly["by_agent"]) > 0)
check("A17", "月报 by_model 有数据", len(monthly["by_model"]) > 0)

# A18: Agent 详情
detail = run(tracker.get_agent_detail("ceo"))
check("A18", "Agent 详情 tokens > 0", detail["tokens"] > 0)
check("A19", "Agent 详情 calls=2", detail["calls"] == 2)
check("A20", "Agent 详情 by_model 有数据", len(detail["by_model"]) > 0)

# A21: 节省估算
savings = run(tracker.get_savings_estimate())
check("A21", "节省估算有数据", "ratio" in savings)
check("A22", "节省率 0~1", 0 <= savings["ratio"] <= 1)

# A23: 成本估算准确性
cost_sonnet = TokenTracker._estimate_cost("claude-sonnet-4-5-20250929", 1000, 1000)
check("A23", "Sonnet 成本估算 > 0", cost_sonnet > 0)
cost_unknown = TokenTracker._estimate_cost("unknown-model", 1000, 1000)
check("A24", "未知模型成本=0", cost_unknown == 0.0)


# ============================================================
# B. MissionTracer — 追踪器
# ============================================================
print("\n=== B. MissionTracer ===")

tracer = MissionTracer(TRACER_DB)

# B1: 初始化
run(tracer.init())
check("B1", "Tracer 初始化成功", tracer._initialized)

# B2: start_trace
run(tracer.start_trace("m_001", "分析销售数据", agent="ceo", mode="solo"))

# B3: log_step
run(tracer.log_step(
    "m_001", "s_001", "analyst", "claude-sonnet-4-5-20250929",
    500, 200, 1.5, quality_score=8.0, quality_decision="pass",
    content_summary="销售数据分析完成",
))

# B4: log_step (retry)
run(tracer.log_step(
    "m_001", "s_002", "analyst", "claude-sonnet-4-5-20250929",
    300, 150, 0.8, quality_score=5.0, quality_decision="retry",
    content_summary="结果不够详细",
))

# B5: log_replan
run(tracer.log_replan("m_001", "结果不满意", "改为先获取详细数据再分析"))

# B6: log_step (after replan)
run(tracer.log_step(
    "m_001", "s_003", "analyst", "claude-sonnet-4-5-20250929",
    800, 400, 2.0, quality_score=9.0, quality_decision="pass",
    content_summary="详细分析完成",
))

# B7: log_tool_call
run(tracer.log_tool_call("m_001", "s_003", "data_analysis", True, 0.5, "Excel文件处理"))

# B8: log_error (另一个 mission)
run(tracer.log_error("m_002", "API 超时", step_id="s_001", agent_id="ceo"))

# B9: end_trace
run(tracer.end_trace(
    "m_001", "completed",
    total_tokens=2350, total_cost=0.035, total_duration=4.8,
    content_summary="销售数据分析完成",
))

# B10: 完整另一个 mission
run(tracer.start_trace("m_002", "库存检查", agent="logistics"))
run(tracer.log_step("m_002", "s_001", "logistics", "claude-haiku-4-5-20251001", 200, 100, 0.5, 7.5, "pass"))
run(tracer.end_trace("m_002", "completed", total_tokens=300, total_cost=0.002, total_duration=0.5))

# 查询测试
print("\n--- B: 查询 ---")

# B11: get_trace
trace = run(tracer.get_trace("m_001"))
check("B11", "追踪链非空", len(trace) > 0, f"len={len(trace)}")
check("B12", "追踪链包含 start", any(e["event_type"] == "start" for e in trace))
check("B13", "追踪链包含 step", any(e["event_type"] == "step" for e in trace))
check("B14", "追踪链包含 replan", any(e["event_type"] == "replan" for e in trace))
check("B15", "追踪链包含 tool_call", any(e["event_type"] == "tool_call" for e in trace))
check("B16", "追踪链包含 end", any(e["event_type"] == "end" for e in trace))

# B17: event 顺序
event_types = [e["event_type"] for e in trace]
check("B17", "start 在最前", event_types[0] == "start")
check("B18", "end 在最后", event_types[-1] == "end")

# B19: step 数据完整性
steps = [e for e in trace if e["event_type"] == "step"]
check("B19", "3个 step", len(steps) == 3)
check("B20", "step 有 quality_score", steps[0]["quality_score"] == 8.0)
check("B21", "step 有 quality_decision", steps[0]["quality_decision"] == "pass")
check("B22", "retry step decision", steps[1]["quality_decision"] == "retry")

# B23: end 数据
end_event = next(e for e in trace if e["event_type"] == "end")
check("B23", "end total_tokens", end_event["total_tokens"] == 2350)
check("B24", "end metadata.status", end_event["metadata"].get("status") == "completed")
check("B25", "end metadata.total_cost", end_event["metadata"].get("total_cost") == 0.035)

# B26: get_recent_missions
missions = run(tracer.get_recent_missions(limit=10))
check("B26", "最近 missions >= 2", len(missions) >= 2)
check("B27", "mission 包含 instruction", missions[0].get("instruction") != "")
check("B28", "mission 包含 status", missions[0].get("status") in ("completed", "failed", "running", "unknown"))

# B29: 不存在的 mission
empty = run(tracer.get_trace("nonexistent"))
check("B29", "不存在 mission 返回空", len(empty) == 0)

# B30: get_mission_stats
stats = run(tracer.get_mission_stats(days=1))
check("B30", "mission_stats total >= 2", stats["total_missions"] >= 2)
check("B31", "mission_stats 有 quality_distribution", "quality_distribution" in stats)
check("B32", "mission_stats 有 agent_usage", "agent_usage" in stats)


# ============================================================
# C. StatsReporter — 统计报告
# ============================================================
print("\n=== C. StatsReporter ===")

reporter = StatsReporter(tracker, tracer)

# C1: 日报
report = run(reporter.daily_report())
check("C1", "日报有 date", "date" in report)
check("C2", "日报有 tokens", report["tokens"]["total"] > 0)
check("C3", "日报有 cost", report["cost"] > 0)
check("C4", "日报有 missions", "missions" in report)
check("C5", "日报有 savings", "savings" in report)

# C6: 周报
weekly = run(reporter.weekly_report())
check("C6", "周报有 period", "period" in weekly)
check("C7", "周报有 daily_breakdown", len(weekly["daily_breakdown"]) == 7)
check("C8", "周报有 totals", weekly["totals"]["tokens"] > 0)
check("C9", "周报有 trends", "token_trend" in weekly["trends"])

# C10: Agent 排行 (day)
ranking = run(reporter.agent_ranking(period="day"))
check("C10", "排行有数据", len(ranking) > 0)
check("C11", "排行有 rank", ranking[0].get("rank") == 1)
check("C12", "排行有 tokens", ranking[0].get("tokens", 0) > 0)

# C13: Agent 排行 (week)
ranking_w = run(reporter.agent_ranking(period="week"))
check("C13", "周排行有数据", len(ranking_w) > 0)

# C14: 质量统计
quality = run(reporter.quality_stats(days=1))
check("C14", "质量统计有 quality_distribution", "quality_distribution" in quality)
check("C15", "质量统计有 pass_rate", "pass_rate" in quality)
check("C16", "pass_rate 0~1", 0 <= quality["pass_rate"] <= 1)

# C17: 工具统计
tool_st = run(reporter.tool_stats(days=1))
check("C17", "工具统计有 total_calls", "total_calls" in tool_st)
check("C18", "工具统计 total_calls >= 1", tool_st["total_calls"] >= 1)
check("C19", "工具统计 by_tool 有 data_analysis",
      "data_analysis" in tool_st.get("by_tool", {}))

# C20: 格式化输出
formatted = reporter.format_daily_report(report)
check("C20", "格式化日报非空", len(formatted) > 0)
check("C21", "格式化包含日期", report["date"] in formatted)

formatted_rank = reporter.format_agent_ranking(ranking)
check("C22", "格式化排行非空", len(formatted_rank) > 0)

# C23: 无数据场景
empty_reporter = StatsReporter()
empty_report = run(empty_reporter.daily_report())
check("C23", "无组件日报不崩溃", empty_report["tokens"]["total"] == 0)

empty_ranking = run(empty_reporter.agent_ranking())
check("C24", "无组件排行不崩溃", empty_ranking == [])

empty_quality = run(empty_reporter.quality_stats())
check("C25", "无组件质量统计不崩溃", "period_days" in empty_quality)


# ============================================================
# D. 集成测试 — 追踪器 + 统计完整流程
# ============================================================
print("\n=== D. 集成测试 ===")

# 模拟完整 Mission 流并验证统计

run(tracker.record("pm", "claude-sonnet-4-5-20250929", "anthropic", 600, 300, "m_int_001", 1.0))
run(tracer.start_trace("m_int_001", "制定产品路线图", agent="pm"))
run(tracer.log_step(
    "m_int_001", "s_001", "pm", "claude-sonnet-4-5-20250929",
    600, 300, 1.0, 8.5, "pass", "路线图初稿",
))
run(tracer.end_trace("m_int_001", "completed", total_tokens=900, total_cost=0.006, total_duration=1.0))

# D1: 日报更新
report2 = run(reporter.daily_report())
check("D1", "日报 tokens 更新",
      report2["tokens"]["total"] > report["tokens"]["total"])

# D2: Agent 排行更新
ranking2 = run(reporter.agent_ranking(period="day"))
agents_in_ranking = {r["agent_id"] for r in ranking2}
check("D2", "排行包含 pm", "pm" in agents_in_ranking)

# D3: Mission 列表更新
missions2 = run(tracer.get_recent_missions(limit=10))
mission_ids = {m["mission_id"] for m in missions2}
check("D3", "最近 missions 包含 m_int_001", "m_int_001" in mission_ids)

# D4: 质量统计更新
quality2 = run(reporter.quality_stats(days=1))
check("D4", "质量统计 pass 数增加",
      quality2["quality_distribution"].get("pass", 0) > quality["quality_distribution"].get("pass", 0))


# ============================================================
# 清理 & 总结
# ============================================================
import shutil
shutil.rmtree(_tmpdir, ignore_errors=True)

print(f"\n{'='*50}")
print(f"步骤14 测试结果: {passed} passed, {failed} failed / {passed + failed} total")
if failed == 0:
    print("ALL TESTS PASSED!")
else:
    print(f"有 {failed} 个测试失败，请检查!")
    sys.exit(1)
