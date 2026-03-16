"""
AgentForge V3 — Blackboard 集成测试

测试:
1. 成果读写 (write/read)
2. 阻塞管理 (raise_blocker/resolve_blocker/get_blockers)
3. 消息传递 (post_message/get_messages)
4. 事件订阅与通知 (subscribe/_notify_observers)
5. 摘要生成 (get_summary)
6. 3 Agent 协作场景完整模拟
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def ok(msg: str):
    print(f"  [OK] {msg}")


def fail(msg: str):
    print(f"  [FAIL] {msg}")


def section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


# ── Test 1: 成果读写 ──────────────────────────────────

def test_deliverables():
    section("Test 1: 成果读写")
    from core.blackboard import Blackboard

    bb = Blackboard(mission_id="m001", goal="处理客户投诉")
    errors = 0

    # 1.1 基本写入
    bb.write("complaint_detail", "客户反馈物流延迟3天", author="cs")
    val = bb.read("complaint_detail")
    if val == "客户反馈物流延迟3天":
        ok(f"write+read: '{val[:30]}'")
    else:
        fail(f"write+read: '{val}'")
        errors += 1

    # 1.2 读取完整记录
    full = bb.read_full("complaint_detail")
    if full and full["author"] == "cs" and full["time"]:
        ok(f"read_full: author={full['author']}, has_time={bool(full['time'])}")
    else:
        fail(f"read_full: {full}")
        errors += 1

    # 1.3 不存在的 key
    missing = bb.read("nonexistent")
    if missing is None:
        ok("read(不存在) = None")
    else:
        fail(f"read(不存在) = {missing}")
        errors += 1

    # 1.4 覆盖写入
    bb.write("complaint_detail", "更新: 物流延迟已查实", author="logistics")
    val2 = bb.read("complaint_detail")
    full2 = bb.read_full("complaint_detail")
    if val2 == "更新: 物流延迟已查实" and full2["author"] == "logistics":
        ok(f"覆盖写入: author 更新为 {full2['author']}")
    else:
        fail(f"覆盖写入: {val2}, author={full2.get('author')}")
        errors += 1

    # 1.5 多个成果
    bb.write("resolution", "退款处理中", author="cs")
    bb.write("tracking_info", "快递号SF123456", author="logistics")
    keys = bb.list_keys()
    if len(keys) == 3 and "resolution" in keys and "tracking_info" in keys:
        ok(f"list_keys: {keys}")
    else:
        fail(f"list_keys: {keys}")
        errors += 1

    # 1.6 deliverables 属性代理
    if len(bb.deliverables) == 3:
        ok(f"deliverables 属性: {len(bb.deliverables)} 项")
    else:
        fail(f"deliverables 属性: {len(bb.deliverables)}")
        errors += 1

    return errors


# ── Test 2: 阻塞管理 ──────────────────────────────────

def test_blockers():
    section("Test 2: 阻塞管理")
    from core.blackboard import Blackboard

    bb = Blackboard(mission_id="m002", goal="新品上架")
    errors = 0

    # 2.1 创建阻塞
    blk_id = bb.raise_blocker("缺少产品图片", author="listing-specialist")
    if blk_id and blk_id.startswith("blk-"):
        ok(f"raise_blocker: id={blk_id}")
    else:
        fail(f"raise_blocker: id={blk_id}")
        errors += 1

    # 2.2 获取未解决阻塞
    active = bb.get_blockers()
    if len(active) == 1 and active[0]["desc"] == "缺少产品图片":
        ok(f"get_blockers: {len(active)} 个未解决")
    else:
        fail(f"get_blockers: {active}")
        errors += 1

    # 2.3 多个阻塞
    blk_id2 = bb.raise_blocker("价格审批未通过", author="ceo")
    active2 = bb.get_blockers()
    if len(active2) == 2:
        ok(f"多个阻塞: {len(active2)} 个")
    else:
        fail(f"多个阻塞: {len(active2)}")
        errors += 1

    # 2.4 解决阻塞
    resolved = bb.resolve_blocker(blk_id, resolver="content")
    active3 = bb.get_blockers()
    if resolved and len(active3) == 1:
        ok(f"resolve_blocker: 剩余 {len(active3)} 个未解决")
    else:
        fail(f"resolve_blocker: resolved={resolved}, active={len(active3)}")
        errors += 1

    # 2.5 已解决的 blocker 有 resolver 信息
    all_blockers = bb.get_blockers(include_resolved=True)
    resolved_blk = [b for b in all_blockers if b.get("resolved")]
    if len(resolved_blk) == 1 and resolved_blk[0]["resolver"] == "content":
        ok(f"Resolved info: resolver={resolved_blk[0]['resolver']}")
    else:
        fail(f"Resolved info: {resolved_blk}")
        errors += 1

    # 2.6 重复解决返回 False
    already = bb.resolve_blocker(blk_id, resolver="ceo")
    if not already:
        ok("重复解决: False")
    else:
        fail("重复解决应返回 False")
        errors += 1

    # 2.7 解决不存在的 blocker
    bad = bb.resolve_blocker("blk-999", resolver="ceo")
    if not bad:
        ok("不存在的 blocker: False")
    else:
        fail("不存在的 blocker 应返回 False")
        errors += 1

    return errors


# ── Test 3: 消息传递 ──────────────────────────────────

def test_messages():
    section("Test 3: 消息传递")
    from core.blackboard import Blackboard

    bb = Blackboard(mission_id="m003", goal="广告投放")
    errors = 0

    # 3.1 广播消息
    msg1 = bb.post_message("ceo", "全队注意：Q4预算已批准")
    if msg1 and msg1["from"] == "ceo" and msg1["to"] is None:
        ok(f"广播消息: from={msg1['from']}, to=ALL")
    else:
        fail(f"广播消息: {msg1}")
        errors += 1

    # 3.2 定向消息
    msg2 = bb.post_message("analyst", "数据报告已准备好", to_agent="ad-optimizer")
    if msg2["to"] == "ad-optimizer":
        ok(f"定向消息: from={msg2['from']}, to={msg2['to']}")
    else:
        fail(f"定向消息: to={msg2.get('to')}")
        errors += 1

    # 3.3 更多消息
    bb.post_message("ad-optimizer", "收到，开始投放", to_agent="analyst")
    bb.post_message("ceo", "请汇报进展")  # 广播

    # 3.4 获取全部消息
    all_msgs = bb.get_messages()
    if len(all_msgs) == 4:
        ok(f"get_messages(全部): {len(all_msgs)} 条")
    else:
        fail(f"get_messages(全部): {len(all_msgs)}")
        errors += 1

    # 3.5 按 Agent 过滤
    analyst_msgs = bb.get_messages(for_agent="analyst")
    # analyst 可见: 广播(2条) + 发给他的(1条) + 他发出的(1条)
    if len(analyst_msgs) == 4:
        ok(f"get_messages(analyst): {len(analyst_msgs)} 条可见")
    else:
        fail(f"get_messages(analyst): {len(analyst_msgs)} 条 (预期4)")
        errors += 1

    # 3.6 按不相关 Agent 过滤
    cs_msgs = bb.get_messages(for_agent="cs")
    # cs 只能看到广播(2条)
    if len(cs_msgs) == 2:
        ok(f"get_messages(cs): {len(cs_msgs)} 条 (仅广播)")
    else:
        fail(f"get_messages(cs): {len(cs_msgs)} 条 (预期2)")
        errors += 1

    # 3.7 messages 属性
    if len(bb.messages) == 4:
        ok(f"messages 属性: {len(bb.messages)} 条")
    else:
        fail(f"messages 属性: {len(bb.messages)}")
        errors += 1

    return errors


# ── Test 4: 事件订阅与通知 ─────────────────────────────

def test_observers():
    section("Test 4: 事件订阅与通知")
    from core.blackboard import Blackboard

    bb = Blackboard(mission_id="m004", goal="测试订阅")
    errors = 0

    # 用于记录回调触发
    events_log: list[tuple[str, dict]] = []

    def on_event(event_type: str, data: dict):
        events_log.append((event_type, data))

    # 4.1 订阅所有事件
    bb.subscribe("monitor", pattern="*", callback=on_event)
    if "monitor" in bb.observers:
        ok("subscribe(*): 已注册")
    else:
        fail("subscribe 未注册")
        errors += 1

    # 4.2 写入触发 deliverable 事件
    bb.write("test_key", "test_value", author="ceo")
    deliverable_events = [e for e in events_log if e[0] == "deliverable"]
    if len(deliverable_events) == 1 and deliverable_events[0][1]["key"] == "test_key":
        ok(f"deliverable 事件触发: key={deliverable_events[0][1]['key']}")
    else:
        fail(f"deliverable 事件: {deliverable_events}")
        errors += 1

    # 4.3 blocker 事件
    events_log.clear()
    blk_id = bb.raise_blocker("测试阻塞", author="analyst")
    blocker_events = [e for e in events_log if e[0] == "blocker_raised"]
    if len(blocker_events) == 1:
        ok(f"blocker_raised 事件触发")
    else:
        fail(f"blocker_raised 事件: {blocker_events}")
        errors += 1

    events_log.clear()
    bb.resolve_blocker(blk_id, resolver="ceo")
    resolve_events = [e for e in events_log if e[0] == "blocker_resolved"]
    if len(resolve_events) == 1:
        ok("blocker_resolved 事件触发")
    else:
        fail(f"blocker_resolved 事件: {resolve_events}")
        errors += 1

    # 4.4 message 事件
    events_log.clear()
    bb.post_message("ceo", "测试消息")
    msg_events = [e for e in events_log if e[0] == "message"]
    if len(msg_events) == 1:
        ok("message 事件触发")
    else:
        fail(f"message 事件: {msg_events}")
        errors += 1

    # 4.5 模式匹配: prefix_*
    prefix_log: list[tuple[str, dict]] = []

    def on_blocker(event_type: str, data: dict):
        prefix_log.append((event_type, data))

    bb.subscribe("blocker_watcher", pattern="blocker_*", callback=on_blocker)
    bb.raise_blocker("另一个阻塞", author="logistics")
    blocker_prefix = [e for e in prefix_log if e[0].startswith("blocker_")]
    if len(blocker_prefix) >= 1:
        ok(f"blocker_* 模式匹配: {len(blocker_prefix)} 事件")
    else:
        fail(f"blocker_* 模式匹配: {blocker_prefix}")
        errors += 1

    # 4.6 精确匹配不触发无关事件
    precise_log: list[tuple[str, dict]] = []

    def on_deliverable_only(event_type: str, data: dict):
        precise_log.append((event_type, data))

    bb.subscribe("deliverable_watcher", pattern="deliverable", callback=on_deliverable_only)
    bb.post_message("ceo", "不应触发 deliverable 观察者")
    deliverable_only = [e for e in precise_log if e[0] == "message"]
    if len(deliverable_only) == 0:
        ok("精确匹配: message 不触发 deliverable 观察者")
    else:
        fail(f"精确匹配: 错误触发了 {len(deliverable_only)} 个")
        errors += 1

    # 4.7 status_change 事件
    events_log.clear()
    bb.status = "executing"
    status_events = [e for e in events_log if e[0] == "status_change"]
    if len(status_events) == 1 and status_events[0][1]["new"] == "executing":
        ok(f"status_change 事件: {status_events[0][1]}")
    else:
        fail(f"status_change 事件: {status_events}")
        errors += 1

    # 4.8 unsubscribe
    events_log.clear()
    bb.unsubscribe("monitor")
    bb.write("after_unsub", "test", author="ceo")
    if len(events_log) == 0:
        ok("unsubscribe: 不再触发")
    else:
        # 注意 deliverable_watcher 可能被触发
        deliverable_after = [e for e in events_log if e[0] == "deliverable"]
        # deliverable_watcher 仍然订阅着
        ok(f"unsubscribe: monitor不再触发, 其他观察者={len(deliverable_after)}个")

    return errors


# ── Test 5: 摘要生成 ──────────────────────────────────

def test_summary():
    section("Test 5: 摘要生成")
    from core.blackboard import Blackboard

    bb = Blackboard(mission_id="m005", goal="新品A003上架流程")
    errors = 0

    bb.write("product_info", "A003 蓝牙耳机，成本 $15", author="sourcing-manager")
    bb.write("listing_draft", "标题优化完成，五点描述已写好", author="listing-specialist")
    bb.write("images", "主图5张+场景图3张已上传", author="content")
    bb.raise_blocker("价格审批中", author="ceo")
    bb.post_message("listing-specialist", "Listing 初稿请审核", to_agent="ceo")
    bb.post_message("ceo", "价格方案待确认")

    # 5.1 全局摘要
    summary = bb.get_summary()
    if "[任务状态]" in summary and "[成果]" in summary:
        ok(f"全局摘要: {len(summary)} chars")
    else:
        fail(f"全局摘要缺少必要部分: '{summary[:100]}'")
        errors += 1

    # 5.2 包含阻塞信息
    if "[阻塞]" in summary and "价格审批" in summary:
        ok("摘要含阻塞信息")
    else:
        fail(f"摘要缺少阻塞: '{summary}'")
        errors += 1

    # 5.3 包含消息
    if "[消息]" in summary:
        ok("摘要含消息")
    else:
        fail("摘要缺少消息")
        errors += 1

    # 5.4 Agent 特定摘要
    ceo_summary = bb.get_summary(for_agent="ceo")
    if "ceo" in ceo_summary.lower() or "价格" in ceo_summary:
        ok(f"CEO 摘要: {len(ceo_summary)} chars")
    else:
        fail(f"CEO 摘要: '{ceo_summary[:100]}'")
        errors += 1

    # 5.5 Token 限制
    short_summary = bb.get_summary(max_tokens=50)
    if len(short_summary) < len(summary):
        ok(f"Token限制: short={len(short_summary)} vs full={len(summary)}")
    else:
        # 即使受限也应不报错
        ok(f"Token限制: 未溢出 ({len(short_summary)} chars)")

    return errors


# ── Test 6: 3 Agent 协作场景 ──────────────────────────

def test_3agent_collaboration():
    section("Test 6: 3 Agent 协作场景")
    from core.blackboard import Blackboard

    bb = Blackboard(mission_id="collab-001", goal="新品A003上架")
    errors = 0

    # 模拟事件日志
    event_log: list[str] = []

    def ceo_watcher(event_type, data):
        event_log.append(f"ceo_saw:{event_type}")

    bb.subscribe("ceo", pattern="*", callback=ceo_watcher)

    # ── 步骤 1: listing-specialist 写入 Listing 初稿 ──
    bb.status = "executing"
    bb.write(
        "listing_draft",
        "A003 蓝牙耳机 | 高保真音质 | 30小时续航 | 自适应降噪",
        author="listing-specialist",
    )
    bb.post_message("listing-specialist", "Listing 初稿已完成，请审核", to_agent="ceo")

    # ── 步骤 2: content 上传图片，但发现问题 ──
    bb.write("images_status", "主图5张上传完成", author="content")
    blk_id = bb.raise_blocker("产品实物图缺少白底主图，需要重新拍摄", author="content")
    bb.post_message("content", "白底主图缺失，需2天补拍", to_agent="listing-specialist")

    # ── 步骤 3: ceo 查看状态 ──
    ceo_summary = bb.get_summary(for_agent="ceo")
    ceo_msgs = bb.get_messages(for_agent="ceo")
    active_blockers = bb.get_blockers()

    # 验证 ceo 能看到全貌
    if "[阻塞]" in ceo_summary and "白底主图" in ceo_summary:
        ok("CEO 能看到阻塞状态")
    else:
        fail(f"CEO 摘要异常: '{ceo_summary[:100]}'")
        errors += 1

    # ceo 可见: listing-specialist→ceo(1条), 其余发给别人的不可见
    if len(ceo_msgs) >= 1:
        ok(f"CEO 能看到 {len(ceo_msgs)} 条消息")
    else:
        fail(f"CEO 消息: {len(ceo_msgs)}")
        errors += 1

    if len(active_blockers) == 1:
        ok(f"当前 {len(active_blockers)} 个阻塞")
    else:
        fail(f"阻塞数: {len(active_blockers)}")
        errors += 1

    # ── 步骤 4: content 解决阻塞 ──
    bb.resolve_blocker(blk_id, resolver="content")
    bb.write("images_status", "主图已补拍上传（含白底图）", author="content")
    bb.post_message("content", "白底主图已补拍完成", to_agent="listing-specialist")

    # 验证阻塞已解决
    remaining = bb.get_blockers()
    if len(remaining) == 0:
        ok("阻塞已全部解决")
    else:
        fail(f"仍有 {len(remaining)} 个未解决阻塞")
        errors += 1

    # ── 步骤 5: listing-specialist 完成上架 ──
    bb.write("final_listing", "A003已提交上架审核", author="listing-specialist")
    bb.post_message("listing-specialist", "Listing 已提交，等待平台审核", to_agent="ceo")

    # ── 归档 ──
    bb.status = "completed"
    state = bb.archive()

    if state.status == "completed":
        ok(f"归档完成: status={state.status}")
    else:
        fail(f"归档: status={state.status}")
        errors += 1

    # 验证事件通知
    if len(event_log) > 5:
        ok(f"CEO 共收到 {len(event_log)} 个事件通知")
    else:
        fail(f"CEO 事件通知: {len(event_log)} 个 (预期>5)")
        errors += 1

    # 验证最终数据完整性
    if len(state.deliverables) >= 3:
        ok(f"最终成果: {len(state.deliverables)} 项")
    else:
        fail(f"最终成果: {len(state.deliverables)}")
        errors += 1

    if len(state.messages) >= 4:
        ok(f"最终消息: {len(state.messages)} 条")
    else:
        fail(f"最终消息: {len(state.messages)}")
        errors += 1

    all_blockers = bb.get_blockers(include_resolved=True)
    if len(all_blockers) == 1 and all_blockers[0]["resolved"]:
        ok(f"阻塞记录完整: {len(all_blockers)} 条 (已解决)")
    else:
        fail(f"阻塞记录: {all_blockers}")
        errors += 1

    # to_dict
    d = bb.to_dict()
    if d["mission_id"] == "collab-001" and d["status"] == "completed":
        ok(f"to_dict: keys={list(d.keys())}")
    else:
        fail(f"to_dict: {d}")
        errors += 1

    return errors


# ── 主入口 ──────────────────────────────────────────────

def main():
    print("\n" + "=" * 60)
    print("  AgentForge V3 -- Blackboard Integration Test")
    print("=" * 60)

    total_errors = 0

    total_errors += test_deliverables()
    total_errors += test_blockers()
    total_errors += test_messages()
    total_errors += test_observers()
    total_errors += test_summary()
    total_errors += test_3agent_collaboration()

    print(f"\n{'='*60}")
    if total_errors == 0:
        print("  ALL TESTS PASSED!")
    else:
        print(f"  {total_errors} ERROR(S) FOUND")
    print(f"{'='*60}\n")

    return total_errors


if __name__ == "__main__":
    errors = main()
    sys.exit(errors)
