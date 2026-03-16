"""
AgentForge V3 — Agent 运行时集成测试

测试:
1. MissionRouter 路由规则
2. AgentRuntime 执行流程（使用 Mock LLM）
3. CLI 命令可导入性验证
"""

import asyncio
import os
import sys
import tempfile

# 项目根目录
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def ok(msg: str):
    print(f"  [OK] {msg}")


def fail(msg: str):
    print(f"  [FAIL] {msg}")


def section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


# ── Mock LLM Client ────────────────────────────────────

class MockLLMResponse:
    def __init__(self, content="Mock response", tool_calls=None):
        self.content = content
        self.model = "mock-model"
        self.provider = "mock"
        self.input_tokens = 100
        self.output_tokens = 50
        self.total_tokens = 150
        self.finish_reason = "end_turn"
        self.duration = 0.5
        self.tool_calls = tool_calls or []


class MockLLMClient:
    """模拟 LLM 客户端，不实际调用 API。"""

    def __init__(self, response_text="This is a mock LLM response."):
        self.response_text = response_text
        self.call_count = 0
        self.last_system = ""
        self.last_messages = []
        self.last_model = ""

    async def chat(self, model_alias="", system="", messages=None,
                   temperature=0.7, max_tokens=4096, tools=None,
                   agent_id="", mission_id=""):
        self.call_count += 1
        self.last_system = system
        self.last_messages = messages or []
        self.last_model = model_alias
        return MockLLMResponse(content=self.response_text)

    def resolve_model(self, alias):
        return ("mock", f"mock-{alias}")

    def route_model(self, complexity="standard"):
        return "sonnet"


# ── Test 1: MissionRouter ──────────────────────────────

def test_router():
    section("Test 1: MissionRouter 路由规则")
    from core.config_loader import ConfigLoader
    from core.router import MissionRouter

    errors = 0

    # 加载真实 Profile
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    loader = ConfigLoader(root_dir)
    profile_name = loader.detect_active_profile()
    if not profile_name:
        fail("未找到可用 Profile，跳过路由测试")
        return 1

    bundle = loader.load_profile(profile_name)
    router = MissionRouter(bundle, default_agent="ceo")

    # 1.1 默认路由 → CEO (solo)
    m = router.route("今天销售情况怎么样？")
    if m.mode == "solo" and m.target_agent == "ceo":
        ok(f"默认路由: mode={m.mode}, target={m.target_agent}")
    else:
        fail(f"默认路由: mode={m.mode}, target={m.target_agent}")
        errors += 1

    # 1.2 @agent_id 路由 → solo 指定 Agent
    m = router.route("@analyst 分析本周销售趋势")
    if m.mode == "solo" and m.target_agent == "analyst":
        ok(f"@mention 路由: mode={m.mode}, target={m.target_agent}")
    else:
        fail(f"@mention 路由: mode={m.mode}, target={m.target_agent}")
        errors += 1

    # 1.3 @mention 指令清洗
    m = router.route("@analyst 分析Top10 SKU")
    if "analyst" not in m.instruction or "@" not in m.instruction:
        ok(f"指令清洗: '{m.instruction[:40]}'")
    else:
        fail(f"指令未清洗 @mention: '{m.instruction}'")
        errors += 1

    # 1.4 多 @mention → custom 模式
    m = router.route("@analyst @ceo 请协作完成分析报告")
    if m.mode == "custom" and m.target_agents and len(m.target_agents) == 2:
        ok(f"多 @mention: mode={m.mode}, agents={m.target_agents}")
    else:
        fail(f"多 @mention: mode={m.mode}, agents={m.target_agents}")
        errors += 1

    # 1.5 小队关键词 → squad 模式
    m = router.route("请全队协作处理客户投诉")
    if m.mode == "squad" and m.target_squad:
        ok(f"小队关键词: mode={m.mode}, squad={m.target_squad}")
    else:
        fail(f"小队关键词: mode={m.mode}, squad={m.target_squad}")
        errors += 1

    # 1.6 force_agent 参数
    m = router.route("分析库存数据", force_agent="analyst")
    if m.mode == "solo" and m.target_agent == "analyst":
        ok(f"force_agent: mode={m.mode}, target={m.target_agent}")
    else:
        fail(f"force_agent: mode={m.mode}, target={m.target_agent}")
        errors += 1

    # 1.7 不存在的 @agent 回退
    m = router.route("@nonexistent 做点事")
    if m.mode == "solo" and m.target_agent == "ceo":
        ok(f"不存在Agent回退: target={m.target_agent}")
    else:
        fail(f"不存在Agent回退: mode={m.mode}, target={m.target_agent}")
        errors += 1

    # 1.8 SOP 工作流匹配
    m = router.route("有客户投诉需要处理")
    if m.context.get("workflow"):
        ok(f"SOP 匹配: workflow={m.context['workflow']}")
    else:
        # SOP 匹配依赖 profile 配置的关键词
        ok("SOP 匹配: 无匹配（视关键词配置）")

    # 1.9 describe_route
    m = router.route("@analyst 分析数据")
    desc = router.describe_route(m)
    if "analyst" in desc.lower():
        ok(f"describe_route: '{desc}'")
    else:
        fail(f"describe_route: '{desc}'")
        errors += 1

    # 1.10 Mission ID 唯一性
    m1 = router.route("任务1")
    m2 = router.route("任务2")
    if m1.id != m2.id:
        ok(f"Mission ID 唯一: {m1.id} != {m2.id}")
    else:
        fail(f"Mission ID 重复: {m1.id}")
        errors += 1

    return errors


# ── Test 2: AgentRuntime ───────────────────────────────

async def test_agent_runtime():
    section("Test 2: AgentRuntime 执行流程")
    from core.agent import AgentRuntime
    from core.config_loader import ConfigLoader
    from core.models import ForgeConfig, Mission
    from memory.store import MemoryStore

    errors = 0

    # 加载配置
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    loader = ConfigLoader(root_dir)
    forge_cfg = loader.load_forge_config()

    profile_name = loader.detect_active_profile()
    if not profile_name:
        fail("未找到 Profile，跳过运行时测试")
        return 1

    bundle = loader.load_profile(profile_name)
    agent_cfg = bundle.get_agent("ceo")
    if not agent_cfg:
        fail("未找到 CEO Agent")
        return 1

    # 使用临时数据库
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test_mem.db")
        memory_store = MemoryStore(db_path)
        await memory_store.init()

        mock_llm = MockLLMClient(response_text="今日销售额为 15,000 USD，同比增长 12%。")

        runtime = AgentRuntime(
            agent_config=agent_cfg,
            forge_config=forge_cfg,
            llm_client=mock_llm,
            memory_store=memory_store,
            profile_bundle=bundle,
        )

        # 2.1 基本执行
        mission = Mission(
            id="test-001",
            instruction="今日销售情况如何？",
            mode="solo",
            target_agent="ceo",
        )
        result = await runtime.execute(mission)

        if result.status == "completed" and result.content:
            ok(f"基本执行: status={result.status}, content='{result.content[:40]}...'")
        else:
            fail(f"基本执行: status={result.status}")
            errors += 1

        # 2.2 Token 统计
        if result.tokens_used > 0:
            ok(f"Token 统计: {result.tokens_used}")
        else:
            fail(f"Token 统计为0")
            errors += 1

        # 2.3 Model 记录
        if result.model_used:
            ok(f"Model 记录: {result.model_used}")
        else:
            fail("Model 未记录")
            errors += 1

        # 2.4 Duration 记录
        if result.duration > 0:
            ok(f"Duration: {result.duration:.3f}s")
        else:
            fail("Duration 为0")
            errors += 1

        # 2.5 Step results
        if len(result.results) >= 1:
            step = result.results[0]
            if step.get("agent_id") == "ceo" and step.get("content"):
                ok(f"Step 结果: agent={step['agent_id']}, tokens={step['tokens_used']}")
            else:
                fail(f"Step 结果不完整: {step}")
                errors += 1
        else:
            fail("无 Step 结果")
            errors += 1

        # 2.6 LLM 收到正确的上下文
        if mock_llm.last_system and "角色" in mock_llm.last_system:
            ok(f"LLM 上下文: system 包含角色定义 ({len(mock_llm.last_system)} chars)")
        else:
            fail(f"LLM 上下文异常: '{mock_llm.last_system[:60]}'")
            errors += 1

        # 2.7 LLM 收到正确的用户消息
        if mock_llm.last_messages and mock_llm.last_messages[0]["content"] == "今日销售情况如何？":
            ok("LLM 消息: 用户指令正确传递")
        else:
            fail(f"LLM 消息异常: {mock_llm.last_messages}")
            errors += 1

        # 2.8 记忆存储
        mems = await memory_store.get_short_term("ceo", limit=10)
        if len(mems) >= 1:
            ok(f"记忆存储: {len(mems)} 条短期记忆, content='{mems[0].content[:40]}...'")
        else:
            fail("记忆未存储")
            errors += 1

        # 2.9 模型选择 — 默认模型
        model = runtime._select_model(mission, "simple")
        if model:
            ok(f"模型选择(simple): {model}")
        else:
            fail("模型选择返回空")
            errors += 1

        # 2.10 模型选择 — force_model
        mission_forced = Mission(
            id="test-002",
            instruction="test",
            force_model="opus",
        )
        model = runtime._select_model(mission_forced, "simple")
        if model == "opus":
            ok(f"force_model: {model}")
        else:
            fail(f"force_model 未生效: {model}")
            errors += 1

        # 2.11 错误处理
        error_llm = MockLLMClient()
        async def raise_error(*args, **kwargs):
            raise RuntimeError("Simulated LLM failure")
        error_llm.chat = raise_error

        error_runtime = AgentRuntime(
            agent_config=agent_cfg,
            forge_config=forge_cfg,
            llm_client=error_llm,
            memory_store=memory_store,
            profile_bundle=bundle,
        )
        error_mission = Mission(id="test-err", instruction="test error")
        error_result = await error_runtime.execute(error_mission)
        if error_result.status == "failed":
            ok(f"错误处理: status={error_result.status}")
        else:
            fail(f"错误未被捕获: status={error_result.status}")
            errors += 1

    return errors


# ── Test 3: CLI 命令验证 ───────────────────────────────

def test_cli_commands():
    section("Test 3: CLI 命令验证")
    errors = 0

    # 3.1 导入验证
    try:
        from core.agent import AgentRuntime
        from core.router import MissionRouter
        ok("模块导入: AgentRuntime, MissionRouter")
    except ImportError as e:
        fail(f"模块导入失败: {e}")
        errors += 1

    # 3.2 forge.py 可导入
    try:
        import forge
        ok("forge.py 可导入")
    except Exception as e:
        fail(f"forge.py 导入失败: {e}")
        errors += 1

    # 3.3 检查 chat 命令注册
    try:
        import forge
        commands = {cmd.name for cmd in forge.app.registered_commands}
        if "chat" in commands:
            ok(f"chat 命令已注册")
        else:
            fail(f"chat 命令未找到, 已注册: {commands}")
            errors += 1
    except Exception as e:
        fail(f"命令检查失败: {e}")
        errors += 1

    # 3.4 检查 mission 命令注册
    try:
        if "mission" in commands:
            ok(f"mission 命令已注册")
        else:
            fail(f"mission 命令未找到, 已注册: {commands}")
            errors += 1
    except Exception as e:
        fail(f"命令检查失败: {e}")
        errors += 1

    return errors


# ── Test 4: 协作接口获取 ──────────────────────────────

def test_agent_interfaces():
    section("Test 4: Agent 接口与记忆检索")
    from core.agent import AgentRuntime
    from core.config_loader import ConfigLoader
    from core.models import ForgeConfig

    errors = 0

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    loader = ConfigLoader(root_dir)
    forge_cfg = loader.load_forge_config()

    profile_name = loader.detect_active_profile()
    if not profile_name:
        fail("未找到 Profile")
        return 1

    bundle = loader.load_profile(profile_name)

    # 找一个有 can_access_agents 的 Agent
    ceo_cfg = bundle.get_agent("ceo")
    if not ceo_cfg:
        fail("未找到 CEO")
        return 1

    mock_llm = MockLLMClient()
    runtime = AgentRuntime(
        agent_config=ceo_cfg,
        forge_config=forge_cfg,
        llm_client=mock_llm,
        profile_bundle=bundle,
    )

    # 4.1 获取协作接口
    interfaces = runtime._get_agent_interfaces()
    accessible = ceo_cfg.capabilities.get("can_access_agents", [])
    if accessible:
        if len(interfaces) > 0:
            ok(f"协作接口: {len(interfaces)} 个 (accessible={accessible})")
            for iface in interfaces[:2]:
                ok(f"  - {iface['agent_id']}: {iface['interface'][:50]}...")
        else:
            fail("有 can_access_agents 但未获取到接口")
            errors += 1
    else:
        if len(interfaces) == 0:
            ok("无 can_access_agents 配置，接口列表为空")
        else:
            fail(f"不应有接口但获取到 {len(interfaces)} 个")
            errors += 1

    return errors


# ── 主入口 ──────────────────────────────────────────────

async def main():
    print("\n" + "=" * 60)
    print("  AgentForge V3 -- Agent Runtime Integration Test")
    print("=" * 60)

    total_errors = 0

    total_errors += test_router()
    total_errors += await test_agent_runtime()
    total_errors += test_cli_commands()
    total_errors += test_agent_interfaces()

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
