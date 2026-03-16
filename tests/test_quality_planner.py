"""
AgentForge V3 — Quality Gate + Plan-Act-Reflect 集成测试

测试:
1. QualityGate 规则层评估
2. QualityGate 评分解析
3. AutonomousPlanner 计划生成（SOP 匹配 + 回退）
4. Plan-Act-Reflect 完整循环（2步 squad 任务）
5. Reflect 决策分支（retry / abort / blocker replan）
"""

import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def ok(msg: str):
    print(f"  [OK] {msg}")


def fail(msg: str):
    print(f"  [FAIL] {msg}")


def section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


# ── Mock LLM ──────────────────────────────────────────

class MockLLMResponse:
    def __init__(self, content="Mock response"):
        self.content = content
        self.model = "mock-model"
        self.provider = "mock"
        self.input_tokens = 50
        self.output_tokens = 30
        self.total_tokens = 80
        self.finish_reason = "end_turn"
        self.duration = 0.1
        self.tool_calls = []


class MockLLMClient:
    """Mock LLM — 可预设多轮响应。"""

    def __init__(self, responses=None):
        self.responses = list(responses or ["Mock LLM response."])
        self.call_count = 0

    async def chat(self, model_alias="", system="", messages=None,
                   temperature=0.7, max_tokens=4096, tools=None,
                   agent_id="", mission_id=""):
        self.call_count += 1
        if self.responses:
            content = self.responses.pop(0)
        else:
            content = f"Mock response #{self.call_count}"
        return MockLLMResponse(content=content)

    def resolve_model(self, alias):
        return ("mock", f"mock-{alias}")

    def route_model(self, complexity="standard"):
        return "sonnet"


# ── Test 1: QualityGate 规则层 ──────────────────────────

async def test_quality_gate_rules():
    section("Test 1: QualityGate 规则层评估")
    from core.models import StepResult
    from core.quality import QualityGate

    gate = QualityGate(min_length=10, max_step_tokens=5000)
    errors = 0

    # 1.1 正常通过
    step = StepResult(step_id="s1", agent_id="ceo",
                      content="今日销售额为 15,000 USD，Top3 SKU 分别是...",
                      tokens_used=200)
    d = await gate.evaluate("分析销售", step)
    if d.decision == "pass" and d.method == "rule":
        ok(f"正常通过: decision={d.decision}")
    else:
        fail(f"正常通过: decision={d.decision}, method={d.method}")
        errors += 1

    # 1.2 空输出 → retry
    step_empty = StepResult(step_id="s2", agent_id="ceo", content="", tokens_used=50)
    d = await gate.evaluate("分析销售", step_empty)
    if d.decision == "retry" and "空" in d.feedback:
        ok(f"空输出: decision={d.decision}, feedback='{d.feedback[:30]}'")
    else:
        fail(f"空输出: decision={d.decision}")
        errors += 1

    # 1.3 仅空白 → retry
    step_blank = StepResult(step_id="s3", agent_id="ceo", content="   \n  ", tokens_used=50)
    d = await gate.evaluate("分析销售", step_blank)
    if d.decision == "retry":
        ok(f"空白输出: decision={d.decision}")
    else:
        fail(f"空白输出: decision={d.decision}")
        errors += 1

    # 1.4 长度不足 → retry
    step_short = StepResult(step_id="s4", agent_id="ceo", content="OK", tokens_used=50)
    d = await gate.evaluate("分析销售", step_short)
    if d.decision == "retry" and "短" in d.feedback:
        ok(f"过短: decision={d.decision}, feedback='{d.feedback[:30]}'")
    else:
        fail(f"过短: decision={d.decision}")
        errors += 1

    # 1.5 含拒绝词 → retry
    step_refusal = StepResult(
        step_id="s5", agent_id="ceo",
        content="对不起我不能帮助您进行该操作，因为这涉及到敏感信息。",
        tokens_used=100,
    )
    d = await gate.evaluate("分析销售", step_refusal)
    if d.decision == "retry" and "拒绝" in d.feedback:
        ok(f"拒绝词: decision={d.decision}, feedback='{d.feedback[:40]}'")
    else:
        fail(f"拒绝词: decision={d.decision}")
        errors += 1

    # 1.6 另一个拒绝词
    step_refusal2 = StepResult(
        step_id="s6", agent_id="ceo",
        content="我无法完成这个任务，作为AI语言模型我的能力有限。",
        tokens_used=100,
    )
    d = await gate.evaluate("分析", step_refusal2)
    if d.decision == "retry":
        ok(f"拒绝词2: decision={d.decision}")
    else:
        fail(f"拒绝词2: decision={d.decision}")
        errors += 1

    # 1.7 Token 超预算 → abort
    step_expensive = StepResult(
        step_id="s7", agent_id="ceo",
        content="这是一段很长的回答" * 100,
        tokens_used=6000,
    )
    d = await gate.evaluate("分析销售", step_expensive)
    if d.decision == "abort" and "Token" in d.feedback:
        ok(f"Token超预算: decision={d.decision}, feedback='{d.feedback[:40]}'")
    else:
        fail(f"Token超预算: decision={d.decision}")
        errors += 1

    # 1.8 刚好在阈值内
    step_ok_tokens = StepResult(
        step_id="s8", agent_id="ceo",
        content="销售分析报告：本周销售额稳步增长...",
        tokens_used=4999,
    )
    d = await gate.evaluate("分析销售", step_ok_tokens)
    if d.decision == "pass":
        ok(f"Token在预算内: decision={d.decision}")
    else:
        fail(f"Token在预算内: decision={d.decision}")
        errors += 1

    return errors


# ── Test 2: QualityGate 评分解析 ─────────────────────────

def test_score_parsing():
    section("Test 2: QualityGate 评分解析")
    from core.quality import QualityGate

    errors = 0

    # 2.1 标准 JSON
    score, fb = QualityGate._parse_score('{"score": 8, "feedback": "内容详实"}')
    if score == 8 and fb == "内容详实":
        ok(f"JSON解析: score={score}, feedback='{fb}'")
    else:
        fail(f"JSON解析: score={score}, feedback='{fb}'")
        errors += 1

    # 2.2 带前缀文本的 JSON
    score, fb = QualityGate._parse_score('评估结果: {"score": 5, "feedback": "缺少数据支撑"}')
    if score == 5:
        ok(f"带前缀JSON: score={score}")
    else:
        fail(f"带前缀JSON: score={score}")
        errors += 1

    # 2.3 纯数字 X/10
    score, fb = QualityGate._parse_score("评分: 7/10")
    if score == 7:
        ok(f"X/10格式: score={score}")
    else:
        fail(f"X/10格式: score={score}")
        errors += 1

    # 2.4 纯数字
    score, fb = QualityGate._parse_score("9")
    if score == 9:
        ok(f"纯数字: score={score}")
    else:
        fail(f"纯数字: score={score}")
        errors += 1

    # 2.5 无法解析
    score, fb = QualityGate._parse_score("很好，推荐！")
    if score is None:
        ok(f"无法解析: score={score}")
    else:
        fail(f"无法解析应返回None: score={score}")
        errors += 1

    return errors


# ── Test 3: AutonomousPlanner 计划生成 ───────────────────

async def test_planner_plan():
    section("Test 3: AutonomousPlanner 计划生成")
    from core.config_loader import ConfigLoader
    from core.planner import AutonomousPlanner

    errors = 0

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    loader = ConfigLoader(root_dir)
    forge_cfg = loader.load_forge_config()
    profile_name = loader.detect_active_profile()
    if not profile_name:
        fail("未找到 Profile")
        return 1
    bundle = loader.load_profile(profile_name)

    planner = AutonomousPlanner(
        forge_config=forge_cfg,
        llm_client=None,  # 无 LLM，测试 SOP 和回退
        profile_bundle=bundle,
    )

    # 3.1 SOP 匹配 — 客户投诉
    plan = await planner.plan("有客户投诉需要处理")
    if plan.source == "workflow" and len(plan.steps) > 1:
        ok(f"SOP匹配: source={plan.source}, steps={len(plan.steps)}")
        for s in plan.steps[:2]:
            ok(f"  - {s.step_id}: agent={s.agent_id}, instruction='{s.instruction[:40]}'")
    else:
        fail(f"SOP匹配: source={plan.source}, steps={len(plan.steps)}")
        errors += 1

    # 3.2 ExecutionPlan 方法
    if not plan.is_complete() and plan.remaining() == len(plan.steps):
        ok(f"ExecutionPlan: remaining={plan.remaining()}, is_complete={plan.is_complete()}")
    else:
        fail(f"ExecutionPlan 方法异常")
        errors += 1

    # 3.3 next_step + advance
    step1 = plan.next_step()
    if step1 and step1.step_id == plan.steps[0].step_id:
        ok(f"next_step: {step1.step_id}")
        plan.advance()
        step2 = plan.next_step()
        if step2 and step2.step_id == plan.steps[1].step_id:
            ok(f"advance + next_step: {step2.step_id}")
        else:
            fail("advance 后 next_step 不正确")
            errors += 1
    else:
        fail(f"next_step 返回异常: {step1}")
        errors += 1

    # 3.4 无 SOP 匹配 → 回退到单步计划
    plan2 = await planner.plan("做一个很特别的事情")
    if plan2.source == "manual" and len(plan2.steps) == 1:
        ok(f"回退计划: source={plan2.source}, agent={plan2.steps[0].agent_id}")
    else:
        fail(f"回退计划: source={plan2.source}, steps={len(plan2.steps)}")
        errors += 1

    # 3.5 requeue
    plan3 = await planner.plan("有客户投诉需要处理")
    s = plan3.next_step()
    plan3.requeue(s, "内容不够详细")
    if s.retry_count == 1 and s.feedback == "内容不够详细":
        ok(f"requeue: retry_count={s.retry_count}, feedback='{s.feedback}'")
    else:
        fail(f"requeue: retry={s.retry_count}, feedback='{s.feedback}'")
        errors += 1

    return errors


# ── Test 4: Plan-Act-Reflect 完整循环 ───────────────────

async def test_plan_act_reflect():
    section("Test 4: Plan-Act-Reflect 完整循环")
    from core.config_loader import ConfigLoader
    from core.models import BlackboardState
    from core.planner import AutonomousPlanner, ExecutionPlan, PlanStep
    from core.quality import QualityGate

    errors = 0

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    loader = ConfigLoader(root_dir)
    forge_cfg = loader.load_forge_config()
    profile_name = loader.detect_active_profile()
    bundle = loader.load_profile(profile_name)

    with tempfile.TemporaryDirectory() as tmpdir:
        from memory.store import MemoryStore
        db_path = os.path.join(tmpdir, "test_mem.db")
        store = MemoryStore(db_path)
        await store.init()

        # Mock LLM 返回两步的结果
        mock_llm = MockLLMClient(responses=[
            "客服已受理客户投诉，问题编号 #12345，涉及商品物流延误。",
            "物流部门已核实，延误原因为仓库系统故障，预计明日恢复。已通知客户。",
        ])

        quality_gate = QualityGate(min_length=10, max_step_tokens=10000)

        planner = AutonomousPlanner(
            forge_config=forge_cfg,
            llm_client=mock_llm,
            profile_bundle=bundle,
            memory_store=store,
            quality_gate=quality_gate,
            max_steps=10,
            max_retries=2,
        )

        # 手动构建 2 步计划（模拟小队协作任务）
        plan = ExecutionPlan(
            goal="处理客户投诉",
            steps=[
                PlanStep(
                    step_id="step-001",
                    agent_id="cs",
                    instruction="受理客户投诉并记录问题详情",
                    output_key="complaint_intake",
                ),
                PlanStep(
                    step_id="step-002",
                    agent_id="logistics",
                    instruction="核实物流延误原因并反馈",
                    depends_on=["complaint_intake"],
                    output_key="logistics_response",
                ),
            ],
            source="workflow",
        )

        # 替换 planner.plan 让它直接返回我们的计划
        original_plan = planner.plan
        async def mock_plan(goal, constraints=None):
            return plan
        planner.plan = mock_plan

        # 执行
        blackboard = BlackboardState(mission_id="test-mission", goal="处理客户投诉")
        result = await planner.run_mission("处理客户投诉", blackboard=blackboard)

        # 恢复
        planner.plan = original_plan

        # 4.1 任务完成
        if result.status == "completed":
            ok(f"任务完成: status={result.status}")
        else:
            fail(f"任务状态: status={result.status}")
            errors += 1

        # 4.2 两步都执行了
        if len(result.results) == 2:
            ok(f"步骤数: {len(result.results)}")
        else:
            fail(f"步骤数: {len(result.results)}, 预期2")
            errors += 1

        # 4.3 Agent 分配正确
        if len(result.results) >= 2:
            agents = [r["agent_id"] for r in result.results]
            if agents == ["cs", "logistics"]:
                ok(f"Agent分配: {agents}")
            else:
                fail(f"Agent分配: {agents}, 预期 ['cs', 'logistics']")
                errors += 1

        # 4.4 Blackboard 写入
        if "complaint_intake" in blackboard.deliverables and "logistics_response" in blackboard.deliverables:
            ok(f"Blackboard写入: {list(blackboard.deliverables.keys())}")
        else:
            fail(f"Blackboard写入: {list(blackboard.deliverables.keys())}")
            errors += 1

        # 4.5 Token 统计
        if result.tokens_used > 0:
            ok(f"Token统计: {result.tokens_used}")
        else:
            fail("Token为0")
            errors += 1

        # 4.6 Trace 记录
        if result.trace and any(t.get("phase") == "plan" for t in result.trace):
            ok(f"Trace: {len(result.trace)} 条记录")
        else:
            fail(f"Trace 异常: {result.trace}")
            errors += 1

        # 4.7 Blackboard 状态
        if blackboard.status == "completed":
            ok(f"Blackboard状态: {blackboard.status}")
        else:
            fail(f"Blackboard状态: {blackboard.status}")
            errors += 1

        # 4.8 最终内容
        if result.content and "物流" in result.content:
            ok(f"最终内容: '{result.content[:50]}...'")
        else:
            fail(f"最终内容: '{result.content[:50]}'")
            errors += 1

    return errors


# ── Test 5: Reflect 决策分支 ──────────────────────────────

async def test_reflect_decisions():
    section("Test 5: Reflect 决策分支")
    from core.config_loader import ConfigLoader
    from core.models import BlackboardState, StepResult
    from core.planner import AutonomousPlanner, ExecutionPlan, PlanStep
    from core.quality import QualityGate

    errors = 0

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    loader = ConfigLoader(root_dir)
    forge_cfg = loader.load_forge_config()
    profile_name = loader.detect_active_profile()
    bundle = loader.load_profile(profile_name)

    gate = QualityGate(min_length=10, max_step_tokens=5000)
    planner = AutonomousPlanner(
        forge_config=forge_cfg,
        profile_bundle=bundle,
        quality_gate=gate,
    )

    bb = BlackboardState(mission_id="test", goal="测试")
    plan = ExecutionPlan(
        goal="测试",
        steps=[
            PlanStep(step_id="s1", agent_id="ceo", instruction="任务1"),
            PlanStep(step_id="s2", agent_id="ceo", instruction="任务2"),
        ],
    )

    # 5.1 正常 → continue (非最后一步)
    good_result = StepResult(
        step_id="s1", agent_id="ceo",
        content="任务1已完成，结果如下...",
        tokens_used=200,
    )
    ref = await planner.reflect("测试", plan, good_result, bb)
    if ref.decision == "continue":
        ok(f"正常continue: decision={ref.decision}")
    else:
        fail(f"正常continue: decision={ref.decision}")
        errors += 1

    # 5.2 最后一步 → done
    plan.current_index = 1  # 指向最后一步
    ref = await planner.reflect("测试", plan, good_result, bb)
    if ref.decision == "done":
        ok(f"最后步done: decision={ref.decision}")
    else:
        fail(f"最后步done: decision={ref.decision}")
        errors += 1

    # 5.3 空输出 → retry
    plan.current_index = 0
    empty_result = StepResult(
        step_id="s1", agent_id="ceo",
        content="",
        tokens_used=50,
    )
    ref = await planner.reflect("测试", plan, empty_result, bb)
    if ref.decision == "retry":
        ok(f"空输出retry: decision={ref.decision}")
    else:
        fail(f"空输出retry: decision={ref.decision}")
        errors += 1

    # 5.4 Token超预算 → abort
    expensive_result = StepResult(
        step_id="s1", agent_id="ceo",
        content="内容很长" * 50,
        tokens_used=6000,
    )
    ref = await planner.reflect("测试", plan, expensive_result, bb)
    if ref.decision == "abort":
        ok(f"Token超预算abort: decision={ref.decision}")
    else:
        fail(f"Token超预算abort: decision={ref.decision}")
        errors += 1

    # 5.5 Blackboard blocker → replan
    bb.blockers = [{"desc": "缺少库存数据", "author": "analyst", "resolved": False}]
    ref = await planner.reflect("测试", plan, good_result, bb)
    if ref.decision == "replan" and "阻塞" in ref.feedback:
        ok(f"Blocker replan: decision={ref.decision}, feedback='{ref.feedback[:30]}'")
    else:
        fail(f"Blocker replan: decision={ref.decision}")
        errors += 1

    # 5.6 已解决的 blocker 不触发 replan
    bb.blockers = [{"desc": "已修复", "author": "analyst", "resolved": True}]
    ref = await planner.reflect("测试", plan, good_result, bb)
    if ref.decision != "replan":
        ok(f"Resolved blocker不触发: decision={ref.decision}")
    else:
        fail(f"Resolved blocker不应触发replan: decision={ref.decision}")
        errors += 1

    return errors


# ── 主入口 ──────────────────────────────────────────────

async def main():
    print("\n" + "=" * 60)
    print("  AgentForge V3 -- Quality Gate + Planner Test")
    print("=" * 60)

    total_errors = 0

    total_errors += await test_quality_gate_rules()
    total_errors += test_score_parsing()
    total_errors += await test_planner_plan()
    total_errors += await test_plan_act_reflect()
    total_errors += await test_reflect_decisions()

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
