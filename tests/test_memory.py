"""
AgentForge V3 — 记忆系统集成测试

测试:
1. MemoryStore CRUD（存储、查询、提升、删除）
2. MemoryRetriever 语义检索
3. SharedMemory 三级共享 + 权限
4. MemoryCompressor 规则压缩
"""

import asyncio
import os
import sys
import tempfile
import shutil

# 项目根目录
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.models import MemoryEntry


# ── 颜色输出 ────────────────────────────────────────────
def ok(msg: str):
    print(f"  [OK] {msg}")


def fail(msg: str):
    print(f"  [FAIL] {msg}")


def section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


# ── Test 1: MemoryStore ─────────────────────────────────

async def test_memory_store():
    section("Test 1: MemoryStore CRUD")
    from memory.store import MemoryStore

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test_memories.db")
        store = MemoryStore(db_path)
        await store.init()
        errors = 0

        # 1.1 存储
        e1 = await store.store("ceo", "今日销售额 12345 USD", importance=0.8, mission_id="m001")
        e2 = await store.store("ceo", "竞品降价10%", importance=0.6, mission_id="m001")
        e3 = await store.store("ceo", "新品A003上架完成", importance=0.9)
        e4 = await store.store("analyst", "周报已生成", importance=0.5)

        if e1.id and e1.agent_id == "ceo" and e1.type == "short_term":
            ok("store() 基本存储")
        else:
            fail("store() 基本存储")
            errors += 1

        # 1.2 count
        ceo_count = await store.count("ceo")
        analyst_count = await store.count("analyst")
        ceo_st_count = await store.count("ceo", type="short_term")

        if ceo_count == 3 and analyst_count == 1 and ceo_st_count == 3:
            ok(f"count(): ceo={ceo_count}, analyst={analyst_count}, ceo_short_term={ceo_st_count}")
        else:
            fail(f"count(): ceo={ceo_count}, analyst={analyst_count}, ceo_short_term={ceo_st_count}")
            errors += 1

        # 1.3 get_short_term (倒序)
        st = await store.get_short_term("ceo", limit=10)
        if len(st) == 3 and st[0].content == "新品A003上架完成":
            ok("get_short_term() 倒序正确")
        else:
            fail(f"get_short_term() 结果: {[m.content[:20] for m in st]}")
            errors += 1

        # 1.4 get_by_mission
        mission_mems = await store.get_by_mission("ceo", "m001")
        if len(mission_mems) == 2:
            ok("get_by_mission() 筛选正确")
        else:
            fail(f"get_by_mission() 预期2条，实际{len(mission_mems)}")
            errors += 1

        # 1.5 promote_to_long_term
        promoted = await store.promote_to_long_term(e3.id, importance=0.95)
        if promoted:
            lt = await store.get_long_term("ceo")
            if len(lt) == 1 and lt[0].importance == 0.95:
                ok("promote_to_long_term() 提升成功")
            else:
                fail(f"promote 后 long_term 查询异常: {lt}")
                errors += 1
        else:
            fail("promote_to_long_term() 返回 False")
            errors += 1

        # 1.6 update_importance
        updated = await store.update_importance(e1.id, 0.99)
        if updated:
            ok("update_importance() 成功")
        else:
            fail("update_importance() 返回 False")
            errors += 1

        # 1.7 delete
        deleted = await store.delete(e2.id)
        remaining = await store.count("ceo")
        if deleted and remaining == 2:
            ok(f"delete() 删除后剩余 {remaining} 条")
        else:
            fail(f"delete() deleted={deleted}, remaining={remaining}")
            errors += 1

        # 1.8 delete_old_short_term
        # 先多存几条
        for i in range(5):
            await store.store("analyst", f"分析报告 #{i}", importance=0.3)
        before = await store.count("analyst", type="short_term")
        cleaned = await store.delete_old_short_term("analyst", keep=2)
        after = await store.count("analyst", type="short_term")
        if after == 2 and cleaned > 0:
            ok(f"delete_old_short_term(): {before} -> {after}, cleaned={cleaned}")
        else:
            fail(f"delete_old_short_term(): before={before}, after={after}, cleaned={cleaned}")
            errors += 1

        # 1.9 clear
        cleared = await store.clear("analyst")
        final = await store.count("analyst")
        if final == 0 and cleared > 0:
            ok(f"clear(): cleared={cleared}")
        else:
            fail(f"clear(): cleared={cleared}, final_count={final}")
            errors += 1

        return errors


# ── Test 2: MemoryRetriever ──────────────────────────────

async def test_memory_retriever():
    section("Test 2: MemoryRetriever (ChromaDB)")
    from memory.retriever import MemoryRetriever

    tmpdir = tempfile.mkdtemp()
    try:
        chroma_dir = os.path.join(tmpdir, "chroma")
        retriever = MemoryRetriever(chroma_dir)
        errors = 0

        # 2.1 存储 embedding
        entries = [
            MemoryEntry(id="mem1", agent_id="analyst", content="本周销售额同比增长15%，Top SKU为A001和B003",
                        type="short_term", importance=0.8, created_at="2025-01-01T10:00:00"),
            MemoryEntry(id="mem2", agent_id="analyst", content="竞品X公司推出新促销方案，价格降低8%",
                        type="short_term", importance=0.7, created_at="2025-01-01T11:00:00"),
            MemoryEntry(id="mem3", agent_id="analyst", content="物流延误导致3个订单投诉",
                        type="short_term", importance=0.6, created_at="2025-01-01T12:00:00"),
            MemoryEntry(id="mem4", agent_id="analyst", content="新品C002的详情页转化率低于行业平均",
                        type="long_term", importance=0.9, created_at="2025-01-01T13:00:00"),
        ]

        eid = retriever.store_embedding(entries[0])
        if eid == "mem1":
            ok("store_embedding() 单条存储")
        else:
            fail(f"store_embedding() 返回: {eid}")
            errors += 1

        # 2.2 批量存储
        count = retriever.store_batch(entries[1:])
        if count == 3:
            ok(f"store_batch() 批量存储 {count} 条")
        else:
            fail(f"store_batch() 预期3，实际{count}")
            errors += 1

        # 2.3 count
        total = retriever.count("analyst")
        if total == 4:
            ok(f"count() = {total}")
        else:
            fail(f"count() 预期4，实际{total}")
            errors += 1

        # 2.4 语义搜索 - 销售相关
        results = retriever.search("销售趋势和业绩", agent_id="analyst", top_k=2)
        if len(results) > 0:
            top_result = results[0]
            ok(f"search('销售趋势') top1: '{top_result['content'][:40]}...' (distance={top_result['distance']:.3f})")
        else:
            fail("search() 返回空结果")
            errors += 1

        # 2.5 语义搜索 - 物流相关
        results2 = retriever.search("物流问题和客户投诉", agent_id="analyst", top_k=2)
        if len(results2) > 0:
            ok(f"search('物流投诉') top1: '{results2[0]['content'][:40]}...'")
        else:
            fail("search('物流投诉') 空结果")
            errors += 1

        # 2.6 type_filter
        results3 = retriever.search("产品转化率", agent_id="analyst", top_k=5, type_filter="long_term")
        if len(results3) > 0 and all(r["metadata"]["type"] == "long_term" for r in results3):
            ok(f"search(type_filter='long_term') 过滤正确, 共{len(results3)}条")
        else:
            fail(f"search(type_filter='long_term') 结果: {results3}")
            errors += 1

        # 2.7 min_importance
        results4 = retriever.search("销售", agent_id="analyst", top_k=5, min_importance=0.75)
        if len(results4) > 0 and all(r["metadata"]["importance"] >= 0.75 for r in results4):
            ok(f"search(min_importance=0.75) 过滤正确, 共{len(results4)}条")
        else:
            fail(f"search(min_importance=0.75) 结果: {results4}")
            errors += 1

        # 2.8 删除
        retriever.delete_embedding("analyst", "mem3")
        after_delete = retriever.count("analyst")
        if after_delete == 3:
            ok(f"delete_embedding() 后剩余 {after_delete}")
        else:
            fail(f"delete_embedding() 后剩余 {after_delete}，预期3")
            errors += 1

        # 2.9 清空
        retriever.delete_agent_embeddings("analyst")
        # 重新获取 collection（已被删除）
        after_clear = retriever.count("analyst")
        if after_clear == 0:
            ok("delete_agent_embeddings() 清空成功")
        else:
            fail(f"delete_agent_embeddings() 后剩余 {after_clear}")
            errors += 1

        # 关闭 ChromaDB 客户端释放文件锁 (Windows)
        del retriever._client
        del retriever
        return errors
    finally:
        # Windows 下 ChromaDB 可能仍锁定文件，忽略清理错误
        shutil.rmtree(tmpdir, ignore_errors=True)


# ── Test 3: SharedMemory ─────────────────────────────────

async def test_shared_memory():
    section("Test 3: SharedMemory (三级共享)")
    from memory.shared import SharedMemory

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "shared.db")
        shared = SharedMemory(db_path)
        await shared.init()
        errors = 0

        # 3.1 存储
        e1 = await shared.store("org", "global", "全局公告：系统升级", author="ceo")
        e2 = await shared.store("squad", "product-team", "新品A003详情页已完成", author="listing-specialist")
        e3 = await shared.store("squad", "product-team", "A003图片素材已上传", author="content-creator")
        e4 = await shared.store("squad", "marketing-team", "广告计划已审批", author="ad-optimizer")
        e5 = await shared.store("project", "proj-001", "项目里程碑1完成", author="ceo")

        if e1.id and e1.scope == "org":
            ok("store() 写入共享记忆")
        else:
            fail("store() 异常")
            errors += 1

        # 3.2 get by scope
        org_mems = await shared.get("org", "global")
        if len(org_mems) == 1 and org_mems[0].content == "全局公告：系统升级":
            ok("get(org/global) 正确")
        else:
            fail(f"get(org/global): {org_mems}")
            errors += 1

        product_mems = await shared.get("squad", "product-team")
        if len(product_mems) == 2:
            ok(f"get(squad/product-team) = {len(product_mems)}条")
        else:
            fail(f"get(squad/product-team) 预期2，实际{len(product_mems)}")
            errors += 1

        # 3.3 权限: Level 1 (仅 org)
        level1 = await shared.get_for_agent("new-agent", squad_id="product-team", permission_level=1)
        if len(level1) == 1 and level1[0].scope == "org":
            ok(f"get_for_agent(level=1) 仅org={len(level1)}条")
        else:
            fail(f"get_for_agent(level=1): {[(e.scope, e.scope_id) for e in level1]}")
            errors += 1

        # 3.4 权限: Level 2 (org + 所属 squad)
        level2 = await shared.get_for_agent("listing-specialist", squad_id="product-team", permission_level=2)
        org_or_squad = all(e.scope in ("org",) or (e.scope == "squad" and e.scope_id == "product-team") for e in level2)
        if len(level2) == 3 and org_or_squad:
            ok(f"get_for_agent(level=2) org+squad={len(level2)}条")
        else:
            fail(f"get_for_agent(level=2): {[(e.scope, e.scope_id) for e in level2]}")
            errors += 1

        # 3.5 权限: Level 3 (全部)
        level3 = await shared.get_for_agent("ceo", permission_level=3)
        if len(level3) == 5:
            ok(f"get_for_agent(level=3) 全部={len(level3)}条")
        else:
            fail(f"get_for_agent(level=3) 预期5，实际{len(level3)}")
            errors += 1

        # 3.6 get_by_author
        ceo_mems = await shared.get_by_author("ceo")
        if len(ceo_mems) == 2:
            ok(f"get_by_author('ceo') = {len(ceo_mems)}条")
        else:
            fail(f"get_by_author('ceo') 预期2，实际{len(ceo_mems)}")
            errors += 1

        # 3.7 delete
        deleted = await shared.delete(e1.id)
        if deleted:
            org_after = await shared.get("org", "global")
            if len(org_after) == 0:
                ok("delete() 删除成功")
            else:
                fail("delete() 后记录仍存在")
                errors += 1
        else:
            fail("delete() 返回 False")
            errors += 1

        # 3.8 clear_scope
        cleared = await shared.clear_scope("squad", "product-team")
        if cleared == 2:
            ok(f"clear_scope() 清除 {cleared} 条")
        else:
            fail(f"clear_scope() 预期2，实际{cleared}")
            errors += 1

        return errors


# ── Test 4: MemoryCompressor ─────────────────────────────

async def test_memory_compressor():
    section("Test 4: MemoryCompressor (规则压缩)")
    from memory.store import MemoryStore
    from memory.compressor import MemoryCompressor

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "compress_test.db")
        store = MemoryStore(db_path)
        await store.init()
        errors = 0

        # 不传 LLM client，测试规则退化模式
        compressor = MemoryCompressor(store, threshold=10)

        # 4.1 未达阈值 - 不压缩
        for i in range(5):
            await store.store("ceo", f"记忆条目 #{i}", importance=0.5)

        result = await compressor.auto_compress("ceo")
        if not result:
            ok("auto_compress() 未达阈值不压缩")
        else:
            fail("auto_compress() 不应压缩")
            errors += 1

        # 4.2 达到阈值 - 触发压缩
        for i in range(5, 15):
            importance = 0.3 + (i % 5) * 0.15
            await store.store("ceo", f"记忆条目 #{i}: 重要信息片段{i}", importance=importance)

        before_count = await store.count("ceo", type="short_term")
        result2 = await compressor.auto_compress("ceo")
        after_st = await store.count("ceo", type="short_term")
        after_lt = await store.count("ceo", type="long_term")

        if result2:
            ok(f"auto_compress() 触发压缩: short_term {before_count} -> {after_st}, long_term={after_lt}")
        else:
            fail(f"auto_compress() 应该触发压缩 (count={before_count}, threshold=10)")
            errors += 1

        if after_lt >= 1:
            ok(f"压缩产生 {after_lt} 条长期记忆")
        else:
            fail(f"压缩后长期记忆数={after_lt}，预期>=1")
            errors += 1

        # 4.3 直接测试 compress()
        test_memories = [
            MemoryEntry(id="t1", agent_id="ceo", content="今日销售额15000 USD", type="short_term",
                        importance=0.9, created_at="2025-01-01T10:00:00"),
            MemoryEntry(id="t2", agent_id="ceo", content="客户投诉3单已处理", type="short_term",
                        importance=0.6, created_at="2025-01-01T11:00:00"),
            MemoryEntry(id="t3", agent_id="ceo", content="新品B005预计下周上架", type="short_term",
                        importance=0.7, created_at="2025-01-01T12:00:00"),
        ]
        summary = await compressor.compress(test_memories)
        if summary and "摘要" in summary and len(summary) < 500:
            ok(f"compress() 规则摘要: '{summary[:60]}...' ({len(summary)}字)")
        else:
            fail(f"compress() 结果异常: '{summary}'")
            errors += 1

        # 4.4 空列表
        empty_summary = await compressor.compress([])
        if empty_summary == "":
            ok("compress([]) 返回空字符串")
        else:
            fail(f"compress([]) 应返回空, 实际: '{empty_summary}'")
            errors += 1

        # 4.5 _rule_based_compress 按重要度排序
        sorted_summary = MemoryCompressor._rule_based_compress(test_memories)
        # 应该先包含 importance=0.9 的内容
        if "销售额" in sorted_summary[:50]:
            ok("_rule_based_compress() 按重要度排序正确")
        else:
            fail(f"_rule_based_compress() 排序可能不对: '{sorted_summary[:80]}'")
            errors += 1

        return errors


# ── 主入口 ──────────────────────────────────────────────

async def main():
    print("\n" + "=" * 60)
    print("  AgentForge V3 -- Memory System Integration Test")
    print("=" * 60)

    total_errors = 0

    total_errors += await test_memory_store()
    total_errors += await test_memory_retriever()
    total_errors += await test_shared_memory()
    total_errors += await test_memory_compressor()

    print(f"\n{'='*60}")
    if total_errors == 0:
        print("  ALL TESTS PASSED!")
    else:
        print(f"  {total_errors} ERROR(S) FOUND")
    print(f"{'='*60}\n")

    return total_errors


if __name__ == "__main__":
    errors = asyncio.run(main())
    sys.exit(errors)
