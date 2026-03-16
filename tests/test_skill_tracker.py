"""
AgentForge V4 — Skill Tracker 单元测试

测试:
1. SkillTracker 初始化与建表
2. record_execution 记录执行
3. 升级逻辑（窗口平均 >= 8.0）
4. 降级逻辑（窗口平均 < 4.0）
5. 窗口不足不升降级
6. get_skill_stats / get_skill_history / get_all_agent_skills
7. infer_skill_id 推断
"""

import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ── 颜色输出 ────────────────────────────────────────────
def ok(msg: str):
    print(f"  [OK] {msg}")


def fail(msg: str):
    print(f"  [FAIL] {msg}")


def section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


# ── Test 1: 初始化 ─────────────────────────────────────

async def test_init():
    section("Test 1: SkillTracker 初始化")
    from core.skill_tracker import SkillTracker

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        tracker = SkillTracker(db_path)
        errors = 0

        await tracker.init()
        if tracker._initialized:
            ok("init() 成功")
        else:
            fail("init() 未标记 initialized")
            errors += 1

        # 重复 init 应该幂等
        await tracker.init()
        ok("重复 init() 幂等")

        # 检查表存在
        import aiosqlite
        async with aiosqlite.connect(db_path) as db:
            cursor = await db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='skill_records'"
            )
            row = await cursor.fetchone()
            if row:
                ok("skill_records 表已创建")
            else:
                fail("skill_records 表未创建")
                errors += 1

        return errors


# ── Test 2: record_execution ───────────────────────────

async def test_record_execution():
    section("Test 2: record_execution 记录执行")
    from core.skill_tracker import SkillTracker

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        tracker = SkillTracker(db_path)
        await tracker.init()
        errors = 0

        # 记录一次执行（窗口不足，不应升降级）
        result = await tracker.record_execution(
            agent_id="analyst",
            skill_id="data_analysis",
            quality_score=8.5,
            duration=12.3,
            token_cost=1500,
            mission_id="m_001",
            step_id="s_001",
            current_level=1,
        )
        if result is None:
            ok("窗口不足，无升降级")
        else:
            fail(f"窗口不足却返回升降级: {result}")
            errors += 1

        # 检查数据写入
        import aiosqlite
        async with aiosqlite.connect(db_path) as db:
            cursor = await db.execute("SELECT COUNT(*) FROM skill_records")
            row = await cursor.fetchone()
            if row[0] == 1:
                ok("数据成功写入 (1 条记录)")
            else:
                fail(f"记录数异常: {row[0]}")
                errors += 1

            cursor = await db.execute(
                "SELECT agent_id, skill_id, quality_score, duration, token_cost FROM skill_records"
            )
            row = await cursor.fetchone()
            if row == ("analyst", "data_analysis", 8.5, 12.3, 1500):
                ok("字段值正确")
            else:
                fail(f"字段值异常: {row}")
                errors += 1

        return errors


# ── Test 3: 升级逻辑 ──────────────────────────────────

async def test_level_up():
    section("Test 3: 升级逻辑")
    from core.skill_tracker import SkillTracker

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        tracker = SkillTracker(db_path)
        await tracker.init()
        errors = 0

        # 写入 9 次高分（不触发），第 10 次触发升级
        for i in range(9):
            result = await tracker.record_execution(
                agent_id="analyst", skill_id="data_analysis",
                quality_score=9.0, current_level=1,
            )
            if result is not None:
                fail(f"第 {i+1} 次不应触发升降级")
                errors += 1

        # 第 10 次 —— 满窗口，应升级
        result = await tracker.record_execution(
            agent_id="analyst", skill_id="data_analysis",
            quality_score=9.0, current_level=1,
        )
        if result is not None:
            if result["direction"] == "up" and result["new_level"] == 2:
                ok(f"第 10 次触发升级: lv1→lv2 (avg={result['avg_score']})")
            else:
                fail(f"升级结果异常: {result}")
                errors += 1
        else:
            fail("第 10 次应触发升级但返回 None")
            errors += 1

        # 已在 MAX_LEVEL 时不再升级
        tracker2 = SkillTracker(db_path)
        await tracker2.init()
        with tempfile.TemporaryDirectory() as tmpdir2:
            db_path2 = os.path.join(tmpdir2, "test2.db")
            t2 = SkillTracker(db_path2)
            await t2.init()
            for _ in range(10):
                result = await t2.record_execution(
                    agent_id="x", skill_id="s",
                    quality_score=10.0, current_level=5,  # MAX_LEVEL
                )
            if result is None:
                ok("MAX_LEVEL 时不再升级")
            else:
                fail(f"MAX_LEVEL 仍升级: {result}")
                errors += 1

        return errors


# ── Test 4: 降级逻辑 ──────────────────────────────────

async def test_level_down():
    section("Test 4: 降级逻辑")
    from core.skill_tracker import SkillTracker

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        tracker = SkillTracker(db_path)
        await tracker.init()
        errors = 0

        # 写入 10 次低分
        for i in range(10):
            result = await tracker.record_execution(
                agent_id="analyst", skill_id="data_analysis",
                quality_score=2.0, current_level=3,
            )

        if result is not None:
            if result["direction"] == "down" and result["new_level"] == 2:
                ok(f"降级触发: lv3→lv2 (avg={result['avg_score']})")
            else:
                fail(f"降级结果异常: {result}")
                errors += 1
        else:
            fail("应触发降级但返回 None")
            errors += 1

        # MIN_LEVEL 时不再降级
        with tempfile.TemporaryDirectory() as tmpdir2:
            db_path2 = os.path.join(tmpdir2, "test2.db")
            t2 = SkillTracker(db_path2)
            await t2.init()
            for _ in range(10):
                result = await t2.record_execution(
                    agent_id="x", skill_id="s",
                    quality_score=1.0, current_level=1,  # MIN_LEVEL
                )
            if result is None:
                ok("MIN_LEVEL 时不再降级")
            else:
                fail(f"MIN_LEVEL 仍降级: {result}")
                errors += 1

        return errors


# ── Test 5: 无升降级（中间分数） ──────────────────────

async def test_no_change():
    section("Test 5: 中间分数无升降级")
    from core.skill_tracker import SkillTracker

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        tracker = SkillTracker(db_path)
        await tracker.init()
        errors = 0

        # 10 次中等分（5.0-7.0 之间）
        for _ in range(10):
            result = await tracker.record_execution(
                agent_id="writer", skill_id="copywriting",
                quality_score=6.0, current_level=2,
            )

        if result is None:
            ok("中间分数无升降级")
        else:
            fail(f"不应升降级: {result}")
            errors += 1

        return errors


# ── Test 6: 统计查询 ──────────────────────────────────

async def test_stats():
    section("Test 6: 统计查询方法")
    from core.skill_tracker import SkillTracker

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        tracker = SkillTracker(db_path)
        await tracker.init()
        errors = 0

        # 插入多 Agent 多 Skill 数据
        for i in range(5):
            await tracker.record_execution(
                agent_id="analyst", skill_id="data_analysis",
                quality_score=7.0 + i * 0.5, duration=10.0, token_cost=1000,
                mission_id=f"m_{i}",
            )
        for i in range(3):
            await tracker.record_execution(
                agent_id="analyst", skill_id="report_writing",
                quality_score=6.0, duration=8.0, token_cost=800,
            )
        for i in range(4):
            await tracker.record_execution(
                agent_id="writer", skill_id="copywriting",
                quality_score=8.0, duration=5.0, token_cost=500,
            )

        # get_skill_stats
        stats = await tracker.get_skill_stats("analyst")
        if len(stats) == 2:
            ok(f"get_skill_stats 返回 2 个技能")
        else:
            fail(f"get_skill_stats 返回 {len(stats)} 个技能")
            errors += 1

        # 检查 data_analysis 统计
        da_stat = next((s for s in stats if s["skill_id"] == "data_analysis"), None)
        if da_stat and da_stat["executions"] == 5:
            ok(f"data_analysis 执行次数=5, avg={da_stat['avg_score']}")
        else:
            fail(f"data_analysis 统计异常: {da_stat}")
            errors += 1

        # get_skill_history
        history = await tracker.get_skill_history("analyst", "data_analysis", limit=3)
        if len(history) == 3:
            ok("get_skill_history limit=3 返回 3 条")
        else:
            fail(f"get_skill_history 返回 {len(history)} 条")
            errors += 1

        # get_all_agent_skills
        overview = await tracker.get_all_agent_skills()
        if len(overview) == 2:  # analyst + writer
            ok(f"get_all_agent_skills 返回 2 个 Agent")
        else:
            fail(f"get_all_agent_skills 返回 {len(overview)} 个 Agent")
            errors += 1

        return errors


# ── Test 7: infer_skill_id ────────────────────────────

async def test_infer_skill_id():
    section("Test 7: infer_skill_id 推断")
    from core.skill_tracker import infer_skill_id
    from core.models import AgentConfig

    errors = 0

    # 7.1 无技能 → None
    agent = AgentConfig(agent_id="test", name="Test", skills=[])
    result = infer_skill_id(agent, "analyze data")
    if result is None:
        ok("no skills -> None")
    else:
        fail(f"no skills should return None, got {result}")
        errors += 1

    # 7.2 单技能 → 直接返回
    agent = AgentConfig(
        agent_id="test", name="Test",
        skills=[{"skill": "data_analysis", "level": 2}],
    )
    result = infer_skill_id(agent, "do anything")
    if result == "data_analysis":
        ok("single skill -> data_analysis")
    else:
        fail(f"single skill should return data_analysis, got {result}")
        errors += 1

    # 7.3 多技能关键词匹配
    agent = AgentConfig(
        agent_id="test", name="Test",
        skills=[
            {"skill": "data_analysis", "level": 2},
            {"skill": "report_writing", "level": 3},
        ],
    )
    result = infer_skill_id(agent, "please analyze this data and generate analysis")
    if result == "data_analysis":
        ok("keyword match: 'data analysis' -> data_analysis")
    else:
        fail(f"keyword match should return data_analysis, got {result}")
        errors += 1

    # 7.4 无匹配 → 最高级技能
    result = infer_skill_id(agent, "do something random")
    if result == "report_writing":  # level=3 highest
        ok("no match -> highest level skill report_writing (lv3)")
    else:
        fail(f"no match should return report_writing, got {result}")
        errors += 1

    return errors


# ── 运行 ──────────────────────────────────────────────

async def main():
    print("\n[TEST] AgentForge V4 - Skill Tracker\n")

    total_errors = 0
    total_errors += await test_init()
    total_errors += await test_record_execution()
    total_errors += await test_level_up()
    total_errors += await test_level_down()
    total_errors += await test_no_change()
    total_errors += await test_stats()
    total_errors += await test_infer_skill_id()

    print(f"\n{'='*60}")
    if total_errors == 0:
        print("  ALL PASSED!")
    else:
        print(f"  {total_errors} FAILED")
    print(f"{'='*60}\n")

    return total_errors


if __name__ == "__main__":
    errors = asyncio.run(main())
    sys.exit(errors)
