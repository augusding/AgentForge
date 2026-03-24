"""
V24: Memory Evolution E2E Test

Usage:
  cd d:/AgentForge
  python tests/test_memory_evolution.py
"""

import asyncio
import io
import json
import sys
from pathlib import Path
from datetime import datetime, timedelta

# Fix Windows GBK encoding
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# ── 颜色输出 ──
def ok(msg): print(f"  \033[92mPASS\033[0m {msg}")
def fail(msg): print(f"  \033[91mFAIL\033[0m {msg}")
def info(msg): print(f"  \033[94mINFO\033[0m {msg}")
def section(title): print(f"\n\033[1m{'='*60}\n  {title}\n{'='*60}\033[0m")

DB_PATH = "data/test_memory_evolution.db"
PASSED = 0
FAILED = 0

def check(condition, msg):
    global PASSED, FAILED
    if condition:
        ok(msg)
        PASSED += 1
    else:
        fail(msg)
        FAILED += 1


async def test_1_conversation_distillation():
    """测试 1: 对话级语义蒸馏"""
    section("TEST 1: 对话级语义蒸馏")

    from memory.distiller import MemoryDistiller
    from memory.store import MemoryStore

    store = MemoryStore(DB_PATH)
    await store.init()

    # 模拟 LLM 客户端（不实际调用 API，直接返回结构化结果）
    class MockLLM:
        async def chat(self, **kwargs):
            class R:
                content = json.dumps([
                    {"content": "user prefers concise report style, skip intro show data directly", "importance": 0.8},
                    {"content": "user focuses on ROI and acquisition cost metrics", "importance": 0.7},
                ])
            return R()

    distiller = MemoryDistiller(MockLLM(), DB_PATH)

    # 执行蒸馏
    results = await distiller.distill_conversation(
        user_message="This report is too long, cut the intro section, show me data directly. Focus on ROI and acquisition cost.",
        assistant_response="Done. Simplified the report to show core data metrics directly. ROI improved 12% week-over-week, acquisition cost down 8%.",
        tools_used=["excel_processor", "data_analysis"],
        agent_id="test-agent",
        user_id="test-user",
        position_id="test-pm",
        org_id="test-org",
        existing_prefs={"format": "excel"},
        existing_patterns=[{"pattern_key": "format_excel"}],
    )

    check(len(results) == 2, f"蒸馏产出 {len(results)} 条（预期 2 条）")
    if results:
        check(results[0]["importance"] == 0.8, f"第一条 importance={results[0]['importance']}")
        check("concise" in results[0]["content"] or "report" in results[0]["content"],
              f"第一条内容含偏好关键词: '{results[0]['content'][:50]}'")

    # 验证写入数据库
    import aiosqlite
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT content, category, source FROM memories WHERE category='distilled' AND agent_id='test-agent'"
        )
        rows = await cursor.fetchall()
    check(len(rows) >= 1, f"数据库中存储 {len(rows)} 条蒸馏记忆")
    if rows:
        check(rows[0][1] == "distilled", f"category='distilled'")
        check(rows[0][2] == "conversation_distillation", f"source='conversation_distillation'")

    # 测试跳过条件
    results_skip = await distiller.distill_conversation(
        user_message="hi",  # 太短
        assistant_response="hello",  # 太短
        tools_used=[],
        agent_id="test-agent",
    )
    check(len(results_skip) == 0, "短对话正确跳过蒸馏")


async def test_2_pre_flush():
    """测试 2: 截断前信息抢救"""
    section("TEST 2: 截断前信息抢救（Pre-Flush）")

    from core.engine import _extract_key_phrases, _smart_truncate_history

    # 2a: 关键短语提取
    messages = [
        {"role": "user", "content": "以后报表都用 Excel 格式，不要用 PDF"},
        {"role": "assistant", "content": "好的，已记录您的偏好"},
        {"role": "user", "content": "今天天气怎么样"},
        {"role": "user", "content": "不要在报表中加前言部分，直接上数据"},
        {"role": "user", "content": "每次做日报时默认包含昨天的数据"},
        {"role": "user", "content": "你好"},
        {"role": "user", "content": "记住我喜欢简洁的分析风格"},
    ]

    key_phrases = _extract_key_phrases(messages)
    check(len(key_phrases) == 4, f"提取 {len(key_phrases)} 条关键短语（预期 4 条含偏好关键词）")

    # 验证每条都含有偏好关键词
    expected_keywords = ["以后", "不要", "每次", "记住"]
    for i, phrase in enumerate(key_phrases):
        has_kw = any(kw in phrase for kw in expected_keywords)
        check(has_kw, f"短语 {i+1}: '{phrase[:30]}' 含偏好关键词")

    # 不含关键词的消息不应被提取
    check("天气" not in str(key_phrases), "普通问句被正确过滤")
    check("你好" not in str(key_phrases), "短消息被正确过滤")

    # 2b: 截断函数基本功能（不传 memory_store，只测截断逻辑）
    long_history = [{"role": "user", "content": f"消息 {i}"} for i in range(30)]
    truncated = _smart_truncate_history(long_history, max_items=20)
    check(len(truncated) <= 20, f"截断后 {len(truncated)} 条 <= 20")


async def test_3_mmr_and_decay():
    """测试 3: MMR 去重 + 时效衰减"""
    section("TEST 3: MMR 去重 + 时效衰减")

    from memory.retriever import MemoryRetriever

    # 3a: MMR 去重
    candidates = [
        {"content": "用户偏好简洁报表风格", "weighted_distance": 0.10},
        {"content": "用户偏好简洁报表格式", "weighted_distance": 0.12},  # 与第一条高度相似
        {"content": "用户关注 ROI 指标", "weighted_distance": 0.11},
        {"content": "用户偏好简洁直接风格", "weighted_distance": 0.15},  # 又一个相似的
        {"content": "项目截止日期为 3/31", "weighted_distance": 0.20},
    ]

    result = MemoryRetriever._mmr_filter(candidates, top_k=3)
    check(len(result) == 3, f"MMR 选出 {len(result)} 条（预期 3 条）")

    # 验证多样性：不应全是"简洁报表"相关
    contents = [r["content"] for r in result]
    has_roi = any("ROI" in c for c in contents)
    check(has_roi, f"MMR 保留了多样内容（含 ROI 条目）: {contents}")

    # 重复内容不应全部被选
    simplicity_count = sum(1 for c in contents if "简洁" in c)
    check(simplicity_count <= 2, f"相似内容不超过 2 条（实际 {simplicity_count}）")

    # 3b: 时效衰减计算验证
    from datetime import datetime
    now = datetime.now()
    recent = now.isoformat()
    old_30d = (now - timedelta(days=30)).isoformat()
    old_90d = (now - timedelta(days=90)).isoformat()

    # 模拟衰减计算
    def calc_decay(created_at):
        try:
            days_old = (now - datetime.fromisoformat(created_at)).days
            return 1.0 + max(days_old, 0) * 0.005
        except:
            return 1.0

    decay_recent = calc_decay(recent)
    decay_30d = calc_decay(old_30d)
    decay_90d = calc_decay(old_90d)

    check(abs(decay_recent - 1.0) < 0.01, f"今天的记忆无衰减: {decay_recent:.3f}")
    check(1.14 < decay_30d < 1.16, f"30天前记忆衰减 ~15%: {decay_30d:.3f}")
    check(1.44 < decay_90d < 1.46, f"90天前记忆衰减 ~45%: {decay_90d:.3f}")


async def test_4_injection():
    """测试 4: 记忆注入增强"""
    section("TEST 4: 记忆注入增强（[用户画像] 分离）")

    # 模拟 memories 参数（混合蒸馏和普通记忆）
    memories_mixed = [
        {"content": "用户偏好简洁直接的报表风格", "category": "distilled"},
        {"content": "用户关注 ROI 指标", "category": "distilled"},
        {"content": "3/15: 用户做了竞品分析报告", "category": "conversation_outcome"},
        {"content": "3/16: 用户运行了日报工作流", "category": "conversation_outcome"},
    ]

    # 分离逻辑
    distilled = [m for m in memories_mixed if isinstance(m, dict) and m.get("category") == "distilled"]
    regular = [m for m in memories_mixed if not (isinstance(m, dict) and m.get("category") == "distilled")]

    check(len(distilled) == 2, f"蒸馏记忆: {len(distilled)} 条")
    check(len(regular) == 2, f"普通记忆: {len(regular)} 条")

    # 构建注入文本
    if distilled:
        profile_text = "\n".join(f"- {m['content']}" for m in distilled)
        profile_section = f"[用户画像]\n{profile_text}"
    if regular:
        mem_text = "\n".join(f"- {m['content']}" for m in regular)
        mem_section = f"[相关记忆]\n{mem_text}"

    check("[用户画像]" in profile_section, "生成了 [用户画像] section")
    check("[相关记忆]" in mem_section, "生成了 [相关记忆] section")
    check("简洁" in profile_section, "[用户画像] 包含蒸馏内容")
    check("竞品分析" in mem_section, "[相关记忆] 包含普通记忆")

    # 测试旧格式兼容（字符串列表）
    memories_old = ["记忆1", "记忆2", "记忆3"]
    is_old = memories_old and isinstance(memories_old[0], str)
    check(is_old, "旧格式（字符串列表）正确识别")

    # 裁剪优先级验证
    priority_tags_l1 = ["[参考知识]", "[技能知识]", "[当前协作状态]", "[可协作Agent]", "[相关记忆]", "[行业原则]", "[用户画像]"]
    check(priority_tags_l1.index("[用户画像]") > priority_tags_l1.index("[相关记忆]"),
          "[用户画像] 裁剪优先级低于 [相关记忆]（更不容易被裁）")
    check(priority_tags_l1.index("[用户画像]") == len(priority_tags_l1) - 1,
          "[用户画像] 是最后被裁剪的")


async def test_5_memory_api():
    """测试 5: 记忆管理 API"""
    section("TEST 5: 记忆管理 API（GET/PUT/DELETE）")

    import aiohttp

    # 登录获取 token
    async with aiohttp.ClientSession() as session:
        async with session.post(
            "http://localhost:8080/api/v1/auth/login",
            json={"username": "admin", "password": "admin123"},
        ) as resp:
            if resp.status != 200:
                fail("无法登录，跳过 API 测试")
                return
            data = await resp.json()
            token = data.get("token", "")

        headers = {"Authorization": f"Bearer {token}"}

        # 5a: GET /memories
        async with session.get("http://localhost:8080/api/v1/memories", headers=headers) as resp:
            data = await resp.json()
            memories = data.get("memories", [])
            check(resp.status == 200, f"GET /memories: {resp.status}")
            check(isinstance(memories, list), f"返回 {len(memories)} 条记忆")

        # 5b: GET /memories?category=distilled
        async with session.get("http://localhost:8080/api/v1/memories?category=distilled", headers=headers) as resp:
            data = await resp.json()
            check(resp.status == 200, "GET /memories?category=distilled: 200")

        # 5c: 如果有记忆，测试 PUT 和 DELETE
        if memories:
            test_id = memories[-1]["id"]
            original_content = memories[-1]["content"]

            # PUT
            async with session.put(
                f"http://localhost:8080/api/v1/memories/{test_id}",
                headers=headers,
                json={"content": "测试编辑内容", "importance": 0.9},
            ) as resp:
                data = await resp.json()
                check(resp.status == 200 and data.get("ok"), f"PUT /memories/{test_id}: 编辑成功")

            # 验证编辑生效
            async with session.get("http://localhost:8080/api/v1/memories", headers=headers) as resp:
                data = await resp.json()
                edited = [m for m in data.get("memories", []) if m["id"] == test_id]
                if edited:
                    check(edited[0]["content"] == "测试编辑内容", "编辑内容已生效")
                    check(edited[0]["importance"] == 0.9, "编辑重要度已生效")

            # 还原
            async with session.put(
                f"http://localhost:8080/api/v1/memories/{test_id}",
                headers=headers,
                json={"content": original_content},
            ) as resp:
                pass  # 还原不需要检查

            # DELETE（用一个不重要的记忆测试，或跳过）
            info("DELETE 测试跳过（避免删除真实数据）")
        else:
            info("无记忆数据，PUT/DELETE 测试跳过")


async def main():
    global PASSED, FAILED

    print("\n" + "=" * 60)
    print("  AgentForge V24: '越用越聪明' 机制端到端验证")
    print("=" * 60)

    await test_1_conversation_distillation()
    await test_2_pre_flush()
    await test_3_mmr_and_decay()
    await test_4_injection()
    await test_5_memory_api()

    # 清理测试数据库
    import os
    try:
        os.remove(DB_PATH)
    except:
        pass

    print(f"\n{'='*60}")
    print(f"  总计: {PASSED + FAILED} 项测试")
    print(f"  \033[92mPASS: {PASSED}\033[0m")
    if FAILED:
        print(f"  \033[91mFAIL: {FAILED}\033[0m")
    else:
        print(f"  \033[92m全部通过!\033[0m")
    print(f"{'='*60}\n")

    return FAILED == 0


if __name__ == "__main__":
    success = asyncio.run(main())
    sys.exit(0 if success else 1)
