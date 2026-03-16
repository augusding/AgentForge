"""
步骤13 测试: Heartbeat 定时调度 — CronParser、HeartbeatScheduler
"""

import asyncio
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scheduler.cron import CronParser
from scheduler.heartbeat import HeartbeatScheduler, HeartbeatJob
from core.models import HeartbeatJobConfig, Mission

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
# A. CronParser — Cron 解析器
# ============================================================
print("\n=== A. CronParser ===")

# A1: 基本合法性检查
check("A1", "合法 cron", CronParser.is_valid("0 9 * * *"))
check("A2", "合法 cron (每分钟)", CronParser.is_valid("* * * * *"))
check("A3", "非法 cron", not CronParser.is_valid("invalid cron"))
check("A4", "非法 cron (字母)", not CronParser.is_valid("abc def"))

# A5: next_run
next_time = CronParser.next_run("0 9 * * *")
check("A5", "next_run 返回 datetime", isinstance(next_time, datetime))
check("A6", "next_run 在未来", next_time > datetime.now())

# A7: prev_run
prev_time = CronParser.prev_run("0 9 * * *")
check("A7", "prev_run 返回 datetime", isinstance(prev_time, datetime))
check("A8", "prev_run 在过去", prev_time < datetime.now())

# A9: is_due — 固定时间测试
# 创建一个恰好"刚过去"的 cron
base = datetime(2025, 1, 1, 9, 0, 30)  # 9:00:30
check("A9", "刚过30秒 is_due=True",
      CronParser.is_due("0 9 * * *", base_time=base, tolerance_seconds=60))

base2 = datetime(2025, 1, 1, 9, 2, 0)  # 9:02:00
check("A10", "过了2分钟 is_due=False (tolerance=60)",
      not CronParser.is_due("0 9 * * *", base_time=base2, tolerance_seconds=60))

# A11: describe
check("A11", "describe 每天", "每天" in CronParser.describe("0 9 * * *"))
check("A12", "describe 每分钟", "每分钟" in CronParser.describe("* * * * *"))
check("A13", "describe 每N分钟", "分钟" in CronParser.describe("*/5 * * * *"))
check("A14", "describe 每周一", "周一" in CronParser.describe("0 10 * * 1"))

# A15: next_n_runs
runs = CronParser.next_n_runs("0 9 * * *", n=3)
check("A15", "next_n_runs 返回3个", len(runs) == 3)
check("A16", "next_n_runs 递增", runs[0] < runs[1] < runs[2])

# A17: parse_interval
delta = CronParser.parse_interval("30m")
check("A17", "30m → 30分钟", delta == timedelta(minutes=30))

delta2 = CronParser.parse_interval("2h")
check("A18", "2h → 2小时", delta2 == timedelta(hours=2))

delta3 = CronParser.parse_interval("1d")
check("A19", "1d → 1天", delta3 == timedelta(days=1))

delta4 = CronParser.parse_interval("invalid")
check("A20", "无效 interval → None", delta4 is None)

delta5 = CronParser.parse_interval("")
check("A21", "空字符串 → None", delta5 is None)


# ============================================================
# B. HeartbeatJob — 单个定时任务
# ============================================================
print("\n=== B. HeartbeatJob ===")

config_cron = HeartbeatJobConfig(
    name="test-daily",
    schedule="0 9 * * *",
    trigger_type="cron",
    agent="analyst",
    instruction="生成日报",
    notify=["log"],
    enabled=True,
)

job = HeartbeatJob(config_cron)
check("B1", "任务名称", job.name == "test-daily")
check("B2", "任务启用", job.enabled is True)
check("B3", "next_run 已计算", job.next_run is not None)
check("B4", "run_count=0", job.run_count == 0)
check("B5", "初始 is_due=False (next_run在未来)", not job.is_due())

# B6: advance 推进
job.advance()
check("B6", "advance 后 run_count=1", job.run_count == 1)
check("B7", "advance 后 last_run 非空", job.last_run is not None)
check("B8", "advance 后 next_run 更新", job.next_run is not None and job.next_run > datetime.now())

# B9: interval 类型任务
config_interval = HeartbeatJobConfig(
    name="test-interval",
    schedule="30m",
    trigger_type="interval",
    agent="cs",
    instruction="检查消息",
    notify=["log"],
)
job_int = HeartbeatJob(config_interval)
check("B9", "interval 任务 next_run 已计算", job_int.next_run is not None)
expected_delta = timedelta(minutes=30)
actual_delta = job_int.next_run - datetime.now()
check("B10", "interval ~30分钟后",
      timedelta(minutes=29) < actual_delta < timedelta(minutes=31))

# B11: 禁用任务
config_disabled = HeartbeatJobConfig(
    name="disabled-job",
    schedule="0 9 * * *",
    trigger_type="cron",
    agent="ceo",
    instruction="test",
    enabled=False,
)
job_dis = HeartbeatJob(config_disabled)
check("B11", "禁用任务 is_due=False", not job_dis.is_due())

# B12: 无效 cron 自动禁用
config_bad = HeartbeatJobConfig(
    name="bad-cron",
    schedule="not a cron",
    trigger_type="cron",
    agent="ceo",
    instruction="test",
)
job_bad = HeartbeatJob(config_bad)
check("B12", "无效 cron 自动禁用", not job_bad.enabled)


# ============================================================
# C. HeartbeatScheduler — 调度器
# ============================================================
print("\n=== C. HeartbeatScheduler ===")

# C1: 初始化
scheduler = HeartbeatScheduler(check_interval=60)
check("C1", "调度器初始化", scheduler.check_interval == 60)
check("C2", "初始无任务", scheduler.total_jobs == 0)

# C3: 添加任务
scheduler.add_job(config_cron)
check("C3", "添加1个任务", scheduler.total_jobs == 1)
check("C4", "启用任务数=1", scheduler.enabled_jobs == 1)

# C5: 添加更多任务
config2 = HeartbeatJobConfig(
    name="test-hourly",
    schedule="0 * * * *",
    trigger_type="cron",
    agent="cs",
    instruction="检查消息",
    notify=["feishu"],
)
scheduler.add_job(config2)
check("C5", "总任务数=2", scheduler.total_jobs == 2)

# C6: list_jobs
jobs_list = scheduler.list_jobs()
check("C6", "list_jobs 返回2条", len(jobs_list) == 2)
check("C7", "list_jobs 包含名称",
      any(j["name"] == "test-daily" for j in jobs_list))

# C8: get_job_status
status = scheduler.get_job_status("test-daily")
check("C8", "get_job_status 返回 dict",
      status is not None and status["name"] == "test-daily")
check("C9", "get_job_status 包含 config",
      "config" in status and status["config"]["agent"] == "analyst")

# C10: 不存在的任务
check("C10", "不存在任务返回 None",
      scheduler.get_job_status("nonexistent") is None)

# C11: 移除任务
removed = scheduler.remove_job("test-hourly")
check("C11", "移除成功", removed is True)
check("C12", "移除后总数=1", scheduler.total_jobs == 1)

# C13: 移除不存在任务
check("C13", "移除不存在任务返回 False",
      scheduler.remove_job("nonexistent") is False)

# C14: enable/disable
scheduler.add_job(config2)
scheduler.disable_job("test-hourly")
check("C14", "禁用后 enabled_jobs=1", scheduler.enabled_jobs == 1)
scheduler.enable_job("test-hourly")
check("C15", "启用后 enabled_jobs=2", scheduler.enabled_jobs == 2)

# C16: 从 Profile 加载
scheduler2 = HeartbeatScheduler()
profile_path = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "profiles", "ecommerce",
)
if os.path.exists(os.path.join(profile_path, "heartbeats.yaml")):
    count = scheduler2.load_from_profile(profile_path)
    check("C16", f"从 ecommerce 加载 {count} 个任务", count > 0)
    check("C17", "加载的任务数匹配", scheduler2.total_jobs == count)

    # 检查任务内容
    status = scheduler2.get_job_status("daily-sales-report")
    check("C18", "daily-sales-report 存在",
          status is not None and status["config"]["agent"] == "analyst")
else:
    print("  [SKIP] C16-C18: ecommerce heartbeats.yaml 不存在")


# ============================================================
# D. 调度器执行测试
# ============================================================
print("\n=== D. 调度器执行测试 ===")

# 用一个记录调用的模拟执行器
executed_missions = []
notified_channels = []


async def mock_executor(mission: Mission) -> dict:
    executed_missions.append(mission)
    return {"content": f"执行完成: {mission.instruction}", "tokens_used": 50}


async def mock_notifier(channels: list[str], title: str, content: str) -> None:
    notified_channels.append({"channels": channels, "title": title, "content": content})


scheduler3 = HeartbeatScheduler(
    check_interval=1,
    mission_executor=mock_executor,
    notifier=mock_notifier,
)

# 创建一个"立即到期"的任务
config_immediate = HeartbeatJobConfig(
    name="immediate-task",
    schedule="1m",
    trigger_type="interval",
    agent="analyst",
    instruction="立即执行的测试任务",
    notify=["feishu", "log"],
)
scheduler3.add_job(config_immediate)

# 手动让任务立即到期
scheduler3.jobs["immediate-task"].next_run = datetime.now() - timedelta(seconds=1)

# 执行一次 tick
run(scheduler3._tick())

check("D1", "任务被执行", len(executed_missions) == 1)
check("D2", "Mission 指令正确",
      executed_missions[0].instruction == "立即执行的测试任务" if executed_missions else False)
check("D3", "Mission agent 正确",
      executed_missions[0].target_agent == "analyst" if executed_missions else False)
check("D4", "Mission 模式=solo",
      executed_missions[0].mode == "solo" if executed_missions else False)
check("D5", "通知已发送", len(notified_channels) >= 1)
check("D6", "通知渠道包含 feishu",
      "feishu" in notified_channels[0]["channels"] if notified_channels else False)

# D7: 执行后任务自动推进
job_status = scheduler3.get_job_status("immediate-task")
check("D7", "执行后 run_count=1", job_status["run_count"] == 1)
check("D8", "执行后 last_run 非空", job_status["last_run"] is not None)
check("D9", "执行后 next_run 在未来",
      datetime.fromisoformat(job_status["next_run"]) > datetime.now())

# D10: 未到期任务不执行
executed_missions.clear()
run(scheduler3._tick())
check("D10", "未到期任务不执行", len(executed_missions) == 0)

# D11: 执行器异常处理
async def error_executor(mission: Mission) -> dict:
    raise RuntimeError("模拟执行失败")

scheduler4 = HeartbeatScheduler(
    check_interval=1,
    mission_executor=error_executor,
)
config_error = HeartbeatJobConfig(
    name="error-task",
    schedule="1m",
    trigger_type="interval",
    agent="ceo",
    instruction="会失败的任务",
    notify=["log"],
)
scheduler4.add_job(config_error)
scheduler4.jobs["error-task"].next_run = datetime.now() - timedelta(seconds=1)

# 不应抛异常
run(scheduler4._tick())
error_status = scheduler4.get_job_status("error-task")
check("D11", "失败后 fail_count=1", error_status["fail_count"] == 1)
check("D12", "失败后有 last_error", len(error_status["last_error"]) > 0)

# D13: 无执行器时模拟执行
scheduler5 = HeartbeatScheduler(check_interval=1)
config_noexec = HeartbeatJobConfig(
    name="no-exec-task",
    schedule="1m",
    trigger_type="interval",
    agent="ceo",
    instruction="无执行器",
    notify=["log"],
)
scheduler5.add_job(config_noexec)
scheduler5.jobs["no-exec-task"].next_run = datetime.now() - timedelta(seconds=1)
run(scheduler5._tick())
check("D13", "无执行器不崩溃",
      scheduler5.get_job_status("no-exec-task")["run_count"] == 1)

# D14: start/stop 测试
async def test_start_stop():
    s = HeartbeatScheduler(check_interval=1)
    s.add_job(HeartbeatJobConfig(
        name="bg-task", schedule="0 9 * * *",
        trigger_type="cron", agent="ceo", instruction="test",
    ))
    await s.start()
    # 让 event loop 有机会启动 task
    await asyncio.sleep(0.2)
    running = s.is_running
    await s.stop()
    await asyncio.sleep(0.1)
    stopped = not s.is_running
    return running and stopped

check("D14", "start/stop 正常", run(test_start_stop()))


# ============================================================
# 总结
# ============================================================
print(f"\n{'='*50}")
print(f"步骤13 测试结果: {passed} passed, {failed} failed / {passed + failed} total")
if failed == 0:
    print("ALL TESTS PASSED!")
else:
    print(f"有 {failed} 个测试失败，请检查!")
    sys.exit(1)
