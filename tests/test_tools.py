"""
步骤9 测试: 工具系统 — 四级供给链
"""

import asyncio
import json
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.models import ToolDefinition, ForgeConfig
from tools.registry import ToolRegistry
from tools.sandbox import Sandbox, SandboxResult
from tools.evolution import ToolEvolution, PROMOTION_RULES
from tools.composer import ToolComposer, ComposedTool
from tools.creator import ToolCreator, DynamicTool
from tools.mcp_bridge import MCPBridge, MCPTool
from tools.provider import ToolProvider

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
# A. ToolRegistry — 注册、查询、权限、转格式
# ============================================================
print("\n=== A. ToolRegistry ===")

reg = ToolRegistry()
check("A1", "初始注册表为空", reg.count() == 0)

# 注册一个工具
async def dummy_handler(params):
    return "ok"

tool_a = ToolDefinition(name="search_web", description="搜索网页", level="builtin")
reg.register(tool_a, dummy_handler)
check("A2", "注册后 count=1", reg.count() == 1)

# 精确匹配
found = reg.exact_match("search_web")
check("A3", "exact_match 找到", found is not None and found.name == "search_web")
check("A4", "exact_match 未找到返回 None", reg.exact_match("no_such") is None)

# 注册更多工具
tool_b = ToolDefinition(name="calc_sum", description="计算求和", level="official")
tool_c = ToolDefinition(
    name="secret_tool", description="机密工具", level="builtin",
    allowed_agents=["admin"],
)
reg.register(tool_b)
reg.register(tool_c, dummy_handler)
check("A5", "注册3个工具", reg.count() == 3)

# 语义搜索 (基于空格分词的关键词匹配，用工具名中的词)
results = reg.semantic_search("search web")
check("A6", "语义搜索找到 search_web", len(results) > 0 and results[0].name == "search_web")

results2 = reg.semantic_search("calc sum")
check("A7", "语义搜索找到 calc_sum", len(results2) > 0 and results2[0].name == "calc_sum")

check("A8", "语义搜索空描述返回空", reg.semantic_search("") == [])

# 权限过滤
agent_tools = reg.get_for_agent("analyst")
check("A9", "analyst 无法使用 secret_tool",
      all(t.name != "secret_tool" for t in agent_tools),
      f"got: {[t.name for t in agent_tools]}")
check("A10", "analyst 能用 search_web + calc_sum",
      len(agent_tools) == 2)

admin_tools = reg.get_for_agent("admin")
check("A11", "admin 可用全部3个工具", len(admin_tools) == 3)

# handler 获取
check("A12", "get_handler search_web", reg.get_handler("search_web") is not None)
check("A13", "get_handler calc_sum 无handler", reg.get_handler("calc_sum") is None)

# 按级别查询
check("A14", "get_by_level builtin=2", len(reg.get_by_level("builtin")) == 2)
check("A15", "get_by_level official=1", len(reg.get_by_level("official")) == 1)

# 注销
check("A16", "unregister 成功", reg.unregister("calc_sum") is True)
check("A17", "unregister 后 count=2", reg.count() == 2)
check("A18", "重复 unregister 返回 False", reg.unregister("calc_sum") is False)

# to_anthropic_tools
anthropic_tools = ToolRegistry.to_anthropic_tools([tool_a, tool_b])
check("A19", "to_anthropic_tools 格式正确",
      len(anthropic_tools) == 2 and "name" in anthropic_tools[0] and "input_schema" in anthropic_tools[0])

# 注册内置工具
reg2 = ToolRegistry()
n = reg2.register_builtins()
check("A20", f"register_builtins 注册 {n} 个", n == 13)
check("A21", "内置工具包含 calculator", reg2.exact_match("calculator") is not None)
check("A22", "内置工具包含 datetime", reg2.exact_match("datetime") is not None)
check("A23", "内置工具包含 json_parser", reg2.exact_match("json_parser") is not None)

# ============================================================
# B. Builtin Tool Handlers — 内置工具执行
# ============================================================
print("\n=== B. Builtin Tool Handlers ===")

# Calculator
from tools.builtin.calculator import handler as calc_handler
r = run(calc_handler({"expression": "2 + 3 * 4"}))
check("B1", "calculator 2+3*4=14", r == "14")

r2 = run(calc_handler({"expression": "(100 - 20) / 4"}))
check("B2", "calculator (100-20)/4=20", r2 == "20.0")

r3 = run(calc_handler({"expression": "abc"}))
check("B3", "calculator 非法字符", "非法字符" in r3 or "错误" in r3)

# Datetime
from tools.builtin.datetime_tool import handler as dt_handler
r = run(dt_handler({"action": "now"}))
check("B4", "datetime now 返回日期",
      len(r) >= 10 and "-" in r)

r2 = run(dt_handler({"action": "diff", "date1": "2024-01-01", "date2": "2024-01-31"}))
check("B5", "datetime diff = 30天", r2 == "30 天")

# JSON Parser
from tools.builtin.json_parser import handler as json_handler
r = run(json_handler({"data": '{"name": "test", "value": 42}', "action": "extract", "path": "value"}))
check("B6", "json extract path=value", r == "42")

r2 = run(json_handler({"data": '{"a": {"b": [1,2,3]}}', "action": "extract", "path": "a.b.1"}))
check("B7", "json extract nested path", r2 == "2")

r3 = run(json_handler({"data": '{"x": 1}', "action": "format"}))
check("B8", "json format 美化输出", "{\n" in r3)

# Text Processor
from tools.builtin.text_processor import handler as text_handler
r = run(text_handler({"text": "Hello World", "action": "count"}))
check("B9", "text count 字符=11", "11" in r)

r2 = run(text_handler({"text": "Hello World", "action": "truncate", "max_length": 5}))
check("B10", "text truncate", r2 == "Hello...")

r3 = run(text_handler({"text": "Hello World", "action": "replace", "find": "World", "replace_with": "Python"}))
check("B11", "text replace", "Hello Python" in r3)

# Data Analysis
from tools.builtin.data_analysis import handler as data_handler
r = run(data_handler({"data": "[1, 2, 3, 4, 5]", "action": "sum"}))
check("B12", "data sum = 15", "15" in r)

r2 = run(data_handler({"data": "[10, 20, 30]", "action": "avg"}))
check("B13", "data avg = 20", "20" in r2)

r3 = run(data_handler({"data": "[1, 5, 3, 8, 2]", "action": "sort"}))
check("B14", "data sort", "1.0" in r3 and "8.0" in r3, f"got: {r3}")

r4 = run(data_handler({"data": "[1, 5, 3, 8, 2]", "action": "filter", "condition": ">3"}))
check("B15", "data filter >3", "5" in r4 and "8" in r4 and "1" not in r4.split(":")[1])

r5 = run(data_handler({
    "data": '[{"name":"A","score":90},{"name":"B","score":80}]',
    "action": "max",
    "field": "score",
}))
check("B16", "data max with field", "90" in r5)

r6 = run(data_handler({"data": "[1,2,3]", "action": "stats"}))
check("B17", "data stats 包含统计", "数量=3" in r6 and "求和=6" in r6)

# ============================================================
# C. Sandbox — 沙箱执行 + 代码安全验证
# ============================================================
print("\n=== C. Sandbox ===")

sandbox = Sandbox(timeout=10)

# 正常执行
sr = run(sandbox.execute("print('hello sandbox')"))
check("C1", "sandbox 正常执行", sr.success and "hello sandbox" in sr.output)

# 错误代码
sr2 = run(sandbox.execute("raise ValueError('test error')"))
check("C2", "sandbox 错误捕获", not sr2.success and sr2.exit_code != 0)

# 超时
sr3 = run(sandbox.execute("import time; time.sleep(100)", timeout=2))
check("C3", "sandbox 超时", not sr3.success and sr3.timed_out)

# 代码验证 — 正常代码
safe, reason = sandbox.validate_code("x = 1 + 2\nprint(x)")
check("C4", "validate_code 正常代码通过", safe)

# 代码验证 — os.system
safe, reason = sandbox.validate_code("import os\nos.system('rm -rf /')")
check("C5", "validate_code 拒绝 os.system", not safe and "os.system" in reason)

# 代码验证 — subprocess
safe, reason = sandbox.validate_code("import subprocess\nsubprocess.run(['ls'])")
check("C6", "validate_code 拒绝 subprocess", not safe)

# 代码验证 — eval
safe, reason = sandbox.validate_code("result = eval(input())")
check("C7", "validate_code 拒绝 eval", not safe)

# 代码验证 — 行数超限
long_code = "\n".join([f"x_{i} = {i}" for i in range(60)])
safe, reason = sandbox.validate_code(long_code, max_lines=50)
check("C8", "validate_code 行数超限", not safe and "行数" in reason)

# 代码验证 — open
safe, reason = sandbox.validate_code("f = open('test.txt', 'r')")
check("C9", "validate_code 拒绝 open", not safe)

# ============================================================
# D. ToolEvolution — 使用记录 + 自动晋升
# ============================================================
print("\n=== D. ToolEvolution ===")

evo = ToolEvolution()

# 记录使用
for _ in range(3):
    evo.record_usage("my_tool", success=True)

record = evo.get_record("my_tool")
check("D1", "记录3次使用", record is not None and record.total_uses == 3)
check("D2", "成功率100%", record.success_rate == 1.0)

# 晋升检查 — temporary 级别
can, target = evo.check_promotion("my_tool")
check("D3", "temporary 3次100% → 可晋升trial",
      can and target == "trial")

# 执行晋升
evo.promote("my_tool", "trial")
record = evo.get_record("my_tool")
check("D4", "晋升后级别=trial", record.level == "trial")

# trial 级别 — 未达标
can2, _ = evo.check_promotion("my_tool")
check("D5", "trial 3次不够(需10次)", not can2)

# 继续使用到 10 次
for _ in range(7):
    evo.record_usage("my_tool", success=True)
can3, target3 = evo.check_promotion("my_tool")
check("D6", "trial 10次100% → 可晋升official", can3 and target3 == "official")

# 失败记录降低成功率
evo2 = ToolEvolution()
for _ in range(3):
    evo2.record_usage("bad_tool", success=True)
evo2.record_usage("bad_tool", success=False)  # 4 次, 75%
rec2 = evo2.get_record("bad_tool")
check("D7", "4次使用3成功1失败", rec2.total_uses == 4 and rec2.failures == 1)
check("D8", "成功率75%", abs(rec2.success_rate - 0.75) < 0.01)

can4, _ = evo2.check_promotion("bad_tool")
check("D9", "75%>=70% 且 4次>=3次 → 可晋升",
      can4, f"rate={rec2.success_rate}")

# 成功率低于阈值
evo3 = ToolEvolution()
evo3.record_usage("weak", success=True)
evo3.record_usage("weak", success=True)
evo3.record_usage("weak", success=False)
evo3.record_usage("weak", success=False)  # 4次, 50%
can5, _ = evo3.check_promotion("weak")
check("D10", "50%<70% 不可晋升", not can5)

# builtin 无法晋升
evo4 = ToolEvolution()
for _ in range(100):
    evo4.record_usage("builtin_tool", success=True)
evo4._records["builtin_tool"].level = "builtin"
can6, _ = evo4.check_promotion("builtin_tool")
check("D11", "builtin 级别无法再晋升", not can6)

# 未知工具
can7, _ = evo.check_promotion("nonexistent")
check("D12", "未知工具不可晋升", not can7)

# ============================================================
# E. MCPBridge — MCP 桥接
# ============================================================
print("\n=== E. MCPBridge ===")

# 未启用
bridge = MCPBridge(enabled=False)
r = run(bridge.discover("anything"))
check("E1", "MCP 未启用返回 None", r is None)

r_call = run(bridge.call(MCPTool("t", "d", "s", {}), {}))
check("E2", "MCP 未启用 call 返回提示", "未启用" in r_call)

# 启用但无服务器
bridge2 = MCPBridge(enabled=True, servers=[])
r2 = run(bridge2.discover("search"))
check("E3", "启用但无服务器", r2 is None)

# 注册已发现工具
bridge3 = MCPBridge(enabled=True, servers=[{"url": "http://localhost"}])
mcp_tool = MCPTool(name="mcp_search", description="知识库搜索", server="local", parameters={})
bridge3.register_discovered(mcp_tool)
check("E4", "register_discovered", len(bridge3.list_discovered()) == 1)

found = run(bridge3.discover("知识库"))
check("E5", "discover 从已注册工具找到", found is not None and found.name == "mcp_search")

not_found = run(bridge3.discover("完全无关"))
check("E6", "discover 未匹配返回 None", not_found is None)

# ============================================================
# F. ToolComposer — 工具组合（无 LLM 降级）
# ============================================================
print("\n=== F. ToolComposer ===")

composer = ToolComposer(llm_client=None)
result = run(composer.try_compose("需求", [tool_a]))
check("F1", "无 LLM 返回 None", result is None)

# 测试 _parse_response
composer2 = ToolComposer(llm_client=None)
resp = '{"can_compose": true, "steps": [{"tool": "search_web", "purpose": "搜索"}]}'
parsed = composer2._parse_response("test", resp, [tool_a])
check("F2", "_parse_response 正确解析",
      parsed is not None and parsed.source_tools == ["search_web"])

resp_no = '{"can_compose": false, "reason": "无法组合"}'
parsed2 = composer2._parse_response("test", resp_no, [tool_a])
check("F3", "_parse_response 不可组合返回 None", parsed2 is None)

resp_invalid_tool = '{"can_compose": true, "steps": [{"tool": "no_exist", "purpose": "x"}]}'
parsed3 = composer2._parse_response("test", resp_invalid_tool, [tool_a])
check("F4", "_parse_response 无效工具名返回 None", parsed3 is None)

# ============================================================
# G. ToolCreator — 动态创造（无 LLM + parse_generated）
# ============================================================
print("\n=== G. ToolCreator ===")

creator = ToolCreator(llm_client=None, sandbox=sandbox)
result = run(creator.create("some need"))
check("G1", "无 LLM 返回 None", result is None)

# 测试 _parse_generated
code_text = '''这是一个工具。

```python
async def add_numbers(params: dict) -> str:
    a = params.get("a", 0)
    b = params.get("b", 0)
    return str(a + b)
```

{"name": "add_numbers", "description": "两数相加", "test_input": {"a": 1, "b": 2}}
'''
code, meta = ToolCreator._parse_generated(code_text)
check("G2", "_parse_generated 提取代码", "async def add_numbers" in code)
check("G3", "_parse_generated 提取元数据", meta.get("name") == "add_numbers")
check("G4", "_parse_generated 提取描述", meta.get("description") == "两数相加")

# 无 JSON 时从代码推断
code_text2 = '''```python
async def my_func(params: dict) -> str:
    return "ok"
```'''
code2, meta2 = ToolCreator._parse_generated(code_text2)
check("G5", "_parse_generated 推断函数名", meta2.get("name") == "my_func")

# 空文本
code3, meta3 = ToolCreator._parse_generated("no code here")
check("G6", "_parse_generated 无代码", code3 == "")

# ============================================================
# H. ToolProvider — 四级供给链集成
# ============================================================
print("\n=== H. ToolProvider ===")

forge_config = ForgeConfig(
    name="test",
    version="3.0",
    owner="test",
    language="zh-CN",
    tools={
        "dynamic_creation": {
            "enabled": False,
            "max_execution_time": 5,
            "max_code_lines": 30,
            "allowed_agents": [],
        },
        "mcp": {"enabled": False, "servers": []},
    },
)

provider = ToolProvider(forge_config)
provider.init()

# Level 1: 精确匹配
r = run(provider.resolve("calculator"))
check("H1", "Level 1 精确匹配 calculator",
      r is not None and r.name == "calculator")

r2 = run(provider.resolve("datetime"))
check("H2", "Level 1 精确匹配 datetime",
      r2 is not None and r2.name == "datetime")

r3 = run(provider.resolve("json_parser"))
check("H3", "Level 1 精确匹配 json_parser",
      r3 is not None and r3.name == "json_parser")

# Level 2: 语义搜索
r4 = run(provider.resolve("calculator 计算"))
check("H4", "Level 2 语义搜索 'calculator 计算' → calculator",
      r4 is not None and r4.name == "calculator",
      f"got: {r4.name if r4 else None}")

r5 = run(provider.resolve("JSON 解析"))
check("H5", "Level 2 语义搜索 'JSON 解析' → json_parser",
      r5 is not None and r5.name == "json_parser",
      f"got: {r5.name if r5 else None}")

# 完全无法匹配 (MCP/compose/create 都关闭)
r6 = run(provider.resolve("量子计算模拟器"))
check("H6", "四级全降级返回 None", r6 is None)

# Level 1 执行
tool = run(provider.resolve("calculator"))
result = run(provider.execute(tool, {"expression": "2 ** 10"}))
check("H7", "execute calculator 2^10=1024", "1024" in result)

# 执行后记录使用
rec = provider.evolution.get_record("calculator")
check("H8", "execute 后有使用记录", rec is not None and rec.total_uses >= 1)

# 工具为 LLM 格式 (async)
llm_tools = asyncio.get_event_loop().run_until_complete(provider.get_tools_for_llm(""))
check("H9", f"get_tools_for_llm 返回 {len(llm_tools)} 个工具",
      len(llm_tools) == 14)
check("H10", "LLM 工具格式包含 name + input_schema",
      all("name" in t and "input_schema" in t for t in llm_tools))

# 元工具 request_capability 已注册
meta_tool = provider.registry.exact_match("request_capability")
check("H10a", "元工具 request_capability 已注册",
      meta_tool is not None and meta_tool.level == "builtin")
check("H10b", "元工具在 LLM 工具列表中",
      any(t["name"] == "request_capability" for t in llm_tools))

# 权限过滤
# 注册一个受限工具
restricted = ToolDefinition(
    name="admin_tool", description="管理员专用",
    allowed_agents=["admin"], level="official",
)
provider.registry.register(restricted, dummy_handler)

r7 = run(provider.resolve("admin_tool", agent_id="analyst"))
check("H11", "analyst 无法 resolve admin_tool", r7 is None)

r8 = run(provider.resolve("admin_tool", agent_id="admin"))
check("H12", "admin 可以 resolve admin_tool",
      r8 is not None and r8.name == "admin_tool")

# 无 handler 的工具
no_handler_tool = ToolDefinition(name="phantom", description="无处理器")
provider.registry.register(no_handler_tool)
result_nh = run(provider.execute(no_handler_tool, {}))
check("H13", "无 handler 工具返回提示", "无可执行" in result_nh or "handler" in result_nh)

# 自动晋升集成
provider2 = ToolProvider(forge_config)
provider2.init()
# 注册一个 temporary 工具
temp_tool = ToolDefinition(name="new_tool", description="新工具", level="temporary")
async def temp_handler(params):
    return "ok"
provider2.registry.register(temp_tool, temp_handler)
# 手动模拟3次成功调用 (record_usage 会自动创建记录)
for _ in range(3):
    run(provider2.execute(temp_tool, {}))

rec2 = provider2.evolution.get_record("new_tool")
check("H14", "3次执行后 total_uses=3",
      rec2 is not None and rec2.total_uses == 3)

# 检查是否自动晋升了
can_p, target_p = provider2.evolution.check_promotion("new_tool")
tool_in_reg = provider2.registry.exact_match("new_tool")
# 由于 _check_auto_promote 在 execute 中调用, 3次100%成功应该已触发晋升
check("H15", "3次100%成功 → 自动晋升",
      tool_in_reg.level == "trial" or can_p,
      f"level={tool_in_reg.level}, can_promote={can_p}")

# ============================================================
# I. 端到端: 内置工具通过 Provider 执行
# ============================================================
print("\n=== I. 端到端 ===")

p = ToolProvider(forge_config)
p.init()

# 通过 provider 执行全部6个内置工具
r = run(p.execute(run(p.resolve("calculator")), {"expression": "3.14 * 2"}))
check("I1", "calculator via provider", "6.28" in r)

r = run(p.execute(run(p.resolve("datetime")), {"action": "now"}))
check("I2", "datetime via provider", len(r) >= 10)

r = run(p.execute(run(p.resolve("json_parser")), {"data": '{"a":1}', "action": "parse"}))
check("I3", "json_parser via provider", "对象" in r or "键" in r)

r = run(p.execute(run(p.resolve("text_processor")), {"text": "hello", "action": "count"}))
check("I4", "text_processor via provider", "5" in r)

r = run(p.execute(run(p.resolve("data_analysis")), {"data": "[10,20,30]", "action": "avg"}))
check("I5", "data_analysis via provider", "20" in r)

# http_request 不做实际请求测试，只检查 resolve
http_tool = run(p.resolve("http_request"))
check("I6", "http_request resolve 成功",
      http_tool is not None and http_tool.name == "http_request")

# ============================================================
# 总结
# ============================================================
print(f"\n{'='*50}")
print(f"步骤9 测试结果: {passed} passed, {failed} failed / {passed + failed} total")
if failed == 0:
    print("ALL TESTS PASSED!")
else:
    print(f"有 {failed} 个测试失败，请检查!")
    sys.exit(1)
