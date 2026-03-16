"""
步骤12 测试: 通信层 — BaseChannel、MessageGateway、各通道
"""

import asyncio
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.models import UnifiedMessage
from channels.base import BaseChannel
from channels.gateway import MessageGateway, SessionContext
from channels.cli_channel import CLIChannel
from channels.api import APIChannel
from channels.feishu import FeishuChannel
from channels.wecom import WeComChannel
from channels.webhook import WebhookChannel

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
# A. BaseChannel — @agent 提取
# ============================================================
print("\n=== A. BaseChannel ===")

cli = CLIChannel({"enabled": True})  # 用 CLIChannel 测试基类方法

# A1: @agent 在开头
agent, cleaned = cli.extract_agent_target("@ceo 请分析这个问题")
check("A1", "@ceo 开头提取", agent == "ceo" and cleaned == "请分析这个问题")

# A2: @agent 在末尾
agent2, cleaned2 = cli.extract_agent_target("帮我查一下 @analyst")
check("A2", "@analyst 末尾提取", agent2 == "analyst" and "帮我查" in cleaned2)

# A3: 无 @agent
agent3, cleaned3 = cli.extract_agent_target("普通消息")
check("A3", "无 @ 返回 None", agent3 is None and cleaned3 == "普通消息")

# A4: @agent 带横线
agent4, cleaned4 = cli.extract_agent_target("@listing-specialist 优化标题")
check("A4", "@agent-id 带横线",
      agent4 == "listing-specialist" and "优化标题" in cleaned4)

# A5: 多个 @ 只取第一个
agent5, cleaned5 = cli.extract_agent_target("@ceo 和 @analyst 讨论")
check("A5", "多个@ 只取第一个", agent5 == "ceo")

# A6: 空字符串
agent6, cleaned6 = cli.extract_agent_target("")
check("A6", "空字符串", agent6 is None and cleaned6 == "")


# ============================================================
# B. CLIChannel — CLI 通道
# ============================================================
print("\n=== B. CLIChannel ===")

cli_ch = CLIChannel({"enabled": True, "user_name": "TestUser"})

# B1: channel_type
check("B1", "channel_type=cli", cli_ch.channel_type == "cli")

# B2: user_name 配置
check("B2", "user_name 配置", cli_ch.user_name == "TestUser")

# B3: receive 转换
msg = run(cli_ch.receive("@analyst 分析数据"))
check("B3", "receive → UnifiedMessage",
      isinstance(msg, UnifiedMessage) and msg.source == "cli")
check("B4", "receive 提取 agent_target",
      msg.agent_target == "analyst" and msg.content == "分析数据")
check("B5", "receive session_id 非空", len(msg.session_id) > 0)
check("B6", "receive timestamp 非空", len(msg.timestamp) > 0)

# B7: receive 普通消息
msg2 = run(cli_ch.receive("你好"))
check("B7", "普通消息 agent_target=None",
      msg2.agent_target is None and msg2.content == "你好")

# B8: send 返回 True (不实际输出到终端以避免测试干扰)
# 由于测试环境可能没有终端，我们测试异常不崩溃
result = run(cli_ch.send("cli_user", "测试回复", {"tokens_used": 100}))
check("B8", "send 不抛异常", isinstance(result, bool))


# ============================================================
# C. APIChannel — REST API 通道
# ============================================================
print("\n=== C. APIChannel ===")

api_ch = APIChannel({"enabled": True, "port": 8080, "auth_key_env": "TEST_API_KEY"})

# C1: channel_type
check("C1", "channel_type=api", api_ch.channel_type == "api")
check("C2", "port=8080", api_ch.port == 8080)

# C3: build_message
msg = api_ch.build_message(
    instruction="分析销售数据",
    agent_id="analyst",
    user_id="external_app",
)
check("C3", "build_message 创建 UnifiedMessage",
      msg.source == "api" and msg.content == "分析销售数据")
check("C4", "build_message agent_target", msg.agent_target == "analyst")
check("C5", "build_message user_id", msg.user_id == "external_app")

# C6: receive
msg2 = run(api_ch.receive({
    "instruction": "查询库存",
    "agent_id": "inventory",
    "user_id": "system",
}))
check("C6", "receive 解析正确",
      msg2.content == "查询库存" and msg2.agent_target == "inventory")

# C7: verify_auth — 无 key 时全部通过
api_no_key = APIChannel({"enabled": True})
check("C7", "无 auth_key 时全部通过", api_no_key.verify_auth(None))
check("C8", "无 auth_key 时任意 header 通过",
      api_no_key.verify_auth("Bearer anything"))

# C9: verify_auth — 有 key 时验证
os.environ["TEST_API_KEY_2"] = "secret123"
api_keyed = APIChannel({"enabled": True, "auth_key_env": "TEST_API_KEY_2"})
check("C9", "正确 key 通过",
      api_keyed.verify_auth("Bearer secret123"))
check("C10", "错误 key 拒绝",
      not api_keyed.verify_auth("Bearer wrong"))
check("C11", "缺少 header 拒绝",
      not api_keyed.verify_auth(None))
check("C12", "格式错误拒绝",
      not api_keyed.verify_auth("secret123"))
os.environ.pop("TEST_API_KEY_2", None)

# C13: send
r = run(api_ch.send("api_user", "结果内容", agent_name="analyst"))
check("C13", "send 返回 True", r is True)


# ============================================================
# D. FeishuChannel — 飞书通道
# ============================================================
print("\n=== D. FeishuChannel ===")

feishu_ch = FeishuChannel({
    "enabled": True,
    "app_id_env": "TEST_FEISHU_ID",
    "app_secret_env": "TEST_FEISHU_SECRET",
})

# D1: channel_type
check("D1", "channel_type=feishu", feishu_ch.channel_type == "feishu")

# D2: receive 解析
raw_feishu = {
    "event": {
        "sender": {"open_id": "ou_abc123", "name": "张三"},
        "message": {
            "content": '{"text":"@ceo 请分析财报"}',
            "chat_id": "oc_xyz",
            "message_id": "msg_001",
        },
    },
}
msg = run(feishu_ch.receive(raw_feishu))
check("D2", "飞书消息解析", msg.source == "feishu" and msg.user_name == "张三")
check("D3", "飞书 user_id", msg.user_id == "ou_abc123")
check("D4", "飞书 agent_target", msg.agent_target == "ceo")
check("D5", "飞书 content 已清理", "请分析财报" in msg.content)
check("D6", "飞书 metadata", msg.metadata.get("chat_id") == "oc_xyz")

# D7: build_message_card
card = feishu_ch.build_message_card(
    "分析结果如下...",
    {"tokens_used": 500, "model": "sonnet", "duration": 2.3},
    "CEO",
)
check("D7", "消息卡片结构",
      "header" in card and "elements" in card)
check("D8", "卡片标题=CEO",
      card["header"]["title"]["content"] == "CEO")
check("D9", "卡片包含 Markdown 元素",
      any(e.get("tag") == "markdown" for e in card["elements"]))

# D10: verify_signature
import hashlib
feishu_ch.app_secret = "test_secret"
ts = "1234567890"
body = '{"test": true}'
msg_str = f"{ts}{feishu_ch.app_secret}{body}"
expected_sig = hashlib.sha256(msg_str.encode("utf-8")).hexdigest()
check("D10", "签名验证通过",
      feishu_ch.verify_signature(ts, body, expected_sig))
check("D11", "错误签名拒绝",
      not feishu_ch.verify_signature(ts, body, "wrong_sig"))

# D12: send (无 Token 时返回 False)
r = run(feishu_ch.send("ou_abc", "回复内容", agent_name="CEO"))
check("D12", "飞书 send 返回 bool", isinstance(r, bool))


# ============================================================
# E. WeComChannel — 企微通道
# ============================================================
print("\n=== E. WeComChannel ===")

wecom_ch = WeComChannel({
    "enabled": True,
    "corp_id_env": "TEST_WECOM_CORP",
    "agent_id_env": "TEST_WECOM_AGENT",
    "secret_env": "TEST_WECOM_SECRET",
})

# E1: channel_type
check("E1", "channel_type=wecom", wecom_ch.channel_type == "wecom")

# E2: receive 解析
raw_wecom = {
    "FromUserName": "zhangsan",
    "Content": "@analyst 查看报表",
    "MsgType": "text",
}
msg = run(wecom_ch.receive(raw_wecom))
check("E2", "企微消息解析", msg.source == "wecom" and msg.user_id == "zhangsan")
check("E3", "企微 agent_target", msg.agent_target == "analyst")
check("E4", "企微 content 已清理", "查看报表" in msg.content)

# E5: build_text_message
text_msg = wecom_ch.build_text_message("zhangsan", "回复内容")
check("E5", "文本消息格式",
      text_msg["msgtype"] == "text" and text_msg["touser"] == "zhangsan")

# E6: build_markdown_message
md_msg = wecom_ch.build_markdown_message("zhangsan", "# 标题\n正文")
check("E6", "Markdown 消息格式",
      md_msg["msgtype"] == "markdown" and "标题" in md_msg["markdown"]["content"])

# E7: send (无 Token 时返回 False)
r = run(wecom_ch.send("zhangsan", "回复", agent_name="Analyst"))
check("E7", "企微 send 返回 bool", isinstance(r, bool))


# ============================================================
# E2. WebhookChannel — Webhook 通道
# ============================================================
print("\n=== E2. WebhookChannel ===")

wh_ch = WebhookChannel({"enabled": True, "secret_env": "TEST_WH_SECRET"})

# WH1: channel_type
check("WH1", "channel_type=webhook", wh_ch.channel_type == "webhook")

# WH2: 标准格式解析
msg_wh = run(wh_ch.receive({
    "instruction": "分析数据",
    "agent_id": "analyst",
    "user_id": "n8n_system",
    "metadata": {"workflow": "sales"},
}))
check("WH2", "标准格式 instruction",
      msg_wh.content == "分析数据" and msg_wh.agent_target == "analyst")
check("WH3", "标准格式 user_id", msg_wh.user_id == "n8n_system")
check("WH4", "标准格式 metadata", msg_wh.metadata.get("workflow") == "sales")

# WH5: n8n 格式解析
msg_n8n = run(wh_ch.receive({
    "body": {
        "text": "@ceo 制定战略",
        "user_id": "n8n",
        "workflow_id": "wf_123",
    }
}))
check("WH5", "n8n 格式 content", "制定战略" in msg_n8n.content)
check("WH6", "n8n 格式 agent_target", msg_n8n.agent_target == "ceo")
check("WH7", "n8n 格式 channel", msg_n8n.channel == "webhook:n8n")

# WH8: 通用格式探测
msg_gen = run(wh_ch.receive({"text": "通用消息", "sender": "zapier"}))
check("WH8", "通用格式 text 字段", msg_gen.content == "通用消息")
check("WH9", "通用格式 sender→user_id", msg_gen.user_id == "zapier")

# WH10: 签名验证
import hmac as _hmac, hashlib as _hashlib
os.environ["TEST_WH_SECRET_2"] = "webhook_key"
wh_keyed = WebhookChannel({"enabled": True, "secret_env": "TEST_WH_SECRET_2"})
body = '{"test": true}'
sig = _hmac.new(b"webhook_key", body.encode(), _hashlib.sha256).hexdigest()
check("WH10", "签名验证通过", wh_keyed.verify_signature(body, sig, "sha256"))
check("WH11", "错误签名拒绝", not wh_keyed.verify_signature(body, "wrong", "sha256"))
os.environ.pop("TEST_WH_SECRET_2", None)

# WH12: 无密钥时跳过验证
wh_nokey = WebhookChannel({"enabled": True})
check("WH12", "无密钥跳过验证", wh_nokey.verify_signature("body", "any"))

# WH13: send
r = run(wh_ch.send("caller", "回复结果", agent_name="CEO"))
check("WH13", "webhook send 返回 True", r is True)


# ============================================================
# F. MessageGateway — 消息网关
# ============================================================
print("\n=== F. MessageGateway ===")

# F1: 初始化
gw = MessageGateway({"port": 8765, "enabled": True})
check("F1", "网关初始化", gw.port == 8765 and gw.enabled)

# F2: 注册通道
gw.register_channel("cli", cli_ch)
gw.register_channel("api", api_ch)
check("F2", "注册2个通道", len(gw.list_channels()) == 2)
check("F3", "获取 cli 通道", gw.get_channel("cli") is cli_ch)
check("F4", "获取不存在通道", gw.get_channel("slack") is None)

# F5: 会话创建
sess = gw.get_or_create_session(None, "user1", "User One", "cli")
check("F5", "创建会话", sess.user_id == "user1" and sess.user_name == "User One")
check("F6", "session_id 非空", len(sess.session_id) > 0)

# F7: 会话复用
sess2 = gw.get_or_create_session(sess.session_id, "user1")
check("F7", "相同 session_id 复用", sess2 is sess)

# F8: 不同用户独立会话
sess3 = gw.get_or_create_session(None, "user2", "User Two", "api")
check("F8", "不同用户独立会话", sess3.session_id != sess.session_id)
check("F9", "活跃会话数=2", gw.active_sessions_count == 2)

# F10: 会话历史
check("F10", "新会话历史为空", len(sess.context_history) == 0)

# F11: 消息路由（无处理器）
msg = UnifiedMessage(
    source="cli", channel="cli", user_id="user1",
    user_name="User One", content="测试消息",
    session_id=sess.session_id,
)
result = run(gw.route_message(msg))
check("F11", "无处理器返回 error", result["type"] == "error")
check("F12", "消息记录到历史", len(sess.context_history) == 1)

# F13: 带处理器的路由
async def mock_handler(msg: UnifiedMessage) -> dict:
    return {
        "type": "response",
        "content": f"处理了: {msg.content}",
        "tokens_used": 42,
    }

gw2 = MessageGateway({"enabled": True}, message_handler=mock_handler)
sess4 = gw2.get_or_create_session(None, "user3", "User3", "cli")
msg2 = UnifiedMessage(
    source="cli", channel="cli", user_id="user3",
    user_name="User3", content="你好世界",
    session_id=sess4.session_id,
)
result2 = run(gw2.route_message(msg2))
check("F13", "处理器返回 response", result2["type"] == "response")
check("F14", "处理器内容正确", "处理了: 你好世界" in result2["content"])
check("F15", "session_id 回传", result2.get("session_id") == sess4.session_id)

# F16: 历史记录 user + assistant
history = gw2.get_session_history(sess4.session_id)
check("F16", "历史2条(user+assistant)", len(history) == 2)
check("F17", "第一条 role=user", history[0]["role"] == "user")
check("F18", "第二条 role=assistant", history[1]["role"] == "assistant")

# F19: 处理器异常
async def error_handler(msg: UnifiedMessage) -> dict:
    raise ValueError("模拟错误")

gw3 = MessageGateway({"enabled": True}, message_handler=error_handler)
sess5 = gw3.get_or_create_session(None, "user4")
msg3 = UnifiedMessage(
    source="api", channel="api", user_id="user4",
    user_name="U4", content="触发错误",
    session_id=sess5.session_id,
)
result3 = run(gw3.route_message(msg3))
check("F19", "处理器异常 → error",
      result3["type"] == "error" and "模拟错误" in result3["content"])

# F20: 会话过期清理
gw4 = MessageGateway({"enabled": True})
gw4.session_timeout_hours = 0  # 立即过期

old_sess = gw4.get_or_create_session(None, "old_user")
old_sess.last_activity = datetime.now() - timedelta(hours=1)
fresh_sess = gw4.get_or_create_session(None, "fresh_user")

cleaned = gw4.cleanup_expired_sessions()
check("F20", "清理1个过期会话", cleaned == 1)
check("F21", "过期会话已删除", gw4.get_session(old_sess.session_id) is None)
check("F22", "新鲜会话保留", gw4.get_session(fresh_sess.session_id) is not None)

# F23: 空历史查询
check("F23", "不存在 session 历史为空",
      gw.get_session_history("nonexistent") == [])


# ============================================================
# G. 集成测试 — 全通道消息流
# ============================================================
print("\n=== G. 集成测试 ===")

# 模拟完整消息流: 通道 → Gateway → Handler → 响应

async def integration_handler(msg: UnifiedMessage) -> dict:
    return {
        "type": "response",
        "content": f"[{msg.source}] 已处理: {msg.content}",
        "agent": msg.agent_target or "ceo",
        "tokens_used": 100,
    }

gw_int = MessageGateway({"enabled": True}, message_handler=integration_handler)
gw_int.register_channel("cli", CLIChannel({"enabled": True}))
gw_int.register_channel("api", APIChannel({"enabled": True}))
gw_int.register_channel("feishu", FeishuChannel({"enabled": True}))

# G1: CLI 消息流
cli_msg = run(gw_int.get_channel("cli").receive("@analyst 帮我分析"))
r1 = run(gw_int.route_message(cli_msg))
check("G1", "CLI 消息流完整",
      r1["type"] == "response" and "[cli]" in r1["content"])

# G2: API 消息流
api_msg = run(gw_int.get_channel("api").receive({
    "instruction": "查询库存",
    "agent_id": "inventory",
}))
r2 = run(gw_int.route_message(api_msg))
check("G2", "API 消息流完整",
      r2["type"] == "response" and "[api]" in r2["content"])

# G3: 飞书消息流
feishu_raw = {
    "event": {
        "sender": {"open_id": "ou_test", "name": "李四"},
        "message": {"content": '{"text":"汇报进度"}', "chat_id": "oc_1"},
    },
}
feishu_msg = run(gw_int.get_channel("feishu").receive(feishu_raw))
r3 = run(gw_int.route_message(feishu_msg))
check("G3", "飞书消息流完整",
      r3["type"] == "response" and "[feishu]" in r3["content"])

# G4: 跨通道同一用户会话共享
# 同一用户在 CLI 和 API 使用相同 session_id
shared_sess = gw_int.get_or_create_session(None, "shared_user", "Shared", "cli")
sid = shared_sess.session_id

msg_cli = UnifiedMessage(
    source="cli", channel="cli", user_id="shared_user",
    user_name="Shared", content="第一条消息",
    session_id=sid,
)
run(gw_int.route_message(msg_cli))

msg_api = UnifiedMessage(
    source="api", channel="api", user_id="shared_user",
    user_name="Shared", content="第二条消息",
    session_id=sid,
)
run(gw_int.route_message(msg_api))

history = gw_int.get_session_history(sid)
check("G4", "跨通道会话共享",
      len(history) == 4,  # 2 user + 2 assistant
      f"history_len={len(history)}")

# G5: 不同来源的消息都有记录
sources = [h.get("content", "") for h in history if h["role"] == "user"]
check("G5", "两条用户消息均记录",
      "第一条消息" in sources[0] and "第二条消息" in sources[1])

# G6: UnifiedMessage 数据模型完整性
um = UnifiedMessage(
    source="test", channel="test", user_id="u1",
    user_name="User", content="hello",
)
check("G6", "UnifiedMessage 默认值",
      um.agent_target is None and um.session_id == "" and um.metadata == {})


# ============================================================
# 总结
# ============================================================
print(f"\n{'='*50}")
print(f"步骤12 测试结果: {passed} passed, {failed} failed / {passed + failed} total")
if failed == 0:
    print("ALL TESTS PASSED!")
else:
    print(f"有 {failed} 个测试失败，请检查!")
    sys.exit(1)
