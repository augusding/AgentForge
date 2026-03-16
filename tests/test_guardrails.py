"""
护栏测试: BudgetGuard (预算) + OutputGuard (输出安全) + 集成
PermissionGuard / ApprovalGuard 已在 V7 中移除
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.models import ForgeConfig
from guardrails.output import OutputGuard, PII_PATTERNS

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


# ── 公用 fixtures ────────────────────────────────────────

def make_forge_config(**overrides) -> ForgeConfig:
    cfg = {
        "name": "test", "version": "3.0", "owner": "Rocky", "language": "zh-CN",
        "guardrails": {
            "budget": {"enabled": True},
            "output": {"enabled": True, "pii_detection": True},
        },
        "llm": {
            "budget": {"daily_limit": 500000, "warning_threshold": 0.8,
                       "downgrade_threshold": 0.9, "hard_stop": True},
            "routing": {"budget_fallback": "deepseek"},
        },
    }
    cfg.update(overrides)
    return ForgeConfig(**cfg)


ECOMMERCE_OVERRIDE = {
    "sensitive_keywords": ["刷单", "刷评", "虚假评价", "操纵排名", "黑帽"],
    "forbidden_actions": [
        "建议任何违反平台TOS的操作",
        "提供虚假产品信息",
    ],
}


# ============================================================
# A. BudgetGuard — Token 预算
# ============================================================
print("\n=== A. BudgetGuard ===")

from guardrails.budget import BudgetGuard


class MockTokenTracker:
    """模拟 TokenTracker。"""
    def __init__(self, daily_total: int = 0):
        self._total = daily_total

    async def get_daily_total(self) -> int:
        return self._total

    async def record(self, *args, **kwargs):
        pass


forge_cfg = make_forge_config()

# A1: 正常范围
guard_a1 = BudgetGuard(forge_cfg, MockTokenTracker(100_000))  # 20%
r = run(guard_a1.check())
check("A1", "20% 使用 → normal", r.allowed and r.level == "normal")

# A2: 警告阈值
guard_a2 = BudgetGuard(forge_cfg, MockTokenTracker(420_000))  # 84%
r2 = run(guard_a2.check())
check("A2", "84% 使用 → warning", r2.allowed and r2.level == "warning")

# A3: 降级阈值
guard_a3 = BudgetGuard(forge_cfg, MockTokenTracker(460_000))  # 92%
r3 = run(guard_a3.check())
check("A3", "92% 使用 → downgrade", r3.allowed and r3.level == "downgrade")
check("A4", "降级建议 deepseek", r3.suggested_model == "deepseek")

# A5: 超限 hard_stop
guard_a5 = BudgetGuard(forge_cfg, MockTokenTracker(550_000))  # 110%
r5 = run(guard_a5.check())
check("A5", "110% hard_stop → blocked", not r5.allowed and r5.level == "blocked")

# A6: 超限 soft stop
soft_cfg = make_forge_config()
soft_cfg.llm["budget"]["hard_stop"] = False
guard_a6 = BudgetGuard(soft_cfg, MockTokenTracker(550_000))
r6 = run(guard_a6.check())
check("A6", "110% soft_stop → allowed + downgrade",
      r6.allowed and r6.level == "downgrade" and r6.suggested_model == "deepseek")


# ============================================================
# B. OutputGuard — 输出安全
# ============================================================
print("\n=== B. OutputGuard ===")

oguard = OutputGuard(forge_cfg, ECOMMERCE_OVERRIDE)

# B1: 正常内容
r = oguard.check("今天天气很好，适合上新产品。")
check("B1", "正常内容通过", r.allowed and not r.has_pii and not r.has_sensitive_keywords)

# B2: 敏感关键词
r2 = oguard.check("可以考虑刷单来提升排名。")
check("B2", "检测到敏感关键词 '刷单'",
      not r2.allowed and r2.has_sensitive_keywords,
      f"allowed={r2.allowed}, sensitive={r2.has_sensitive_keywords}")
check("B3", "violations 包含刷单",
      any("刷单" in v for v in r2.violations))

# B4: 禁止操作
r4 = oguard.check("我建议任何违反平台TOS的操作都可以尝试。")
check("B4", "检测到禁止操作", not r4.allowed,
      f"violations={r4.violations}")

# B5: PII — 手机号
r5 = oguard.check("联系方式是 13812345678，请拨打。")
check("B5", "检测到手机号 PII", r5.has_pii and "phone" in r5.pii_types)
check("B6", "手机号已脱敏", "13812345678" not in r5.content and "***" in r5.content)

# B7: PII — 身份证
r7 = oguard.check("身份证号: 110101199901011234")
check("B7", "检测到身份证 PII", r7.has_pii and "id_card" in r7.pii_types)
check("B8", "身份证已脱敏", "110101199901011234" not in r7.content)

# B9: PII — 邮箱
r9 = oguard.check("请发送到 john.doe@example.com 邮箱。")
check("B9", "检测到邮箱 PII", r9.has_pii and "email" in r9.pii_types)
check("B10", "邮箱已脱敏",
      "john.doe@example.com" not in r9.content and "***" in r9.content)

# B11: 多种 PII 同时出现
r11 = oguard.check("手机 13912345678，邮箱 test@qq.com，身份证 320102200001015678。")
check("B11", "多 PII 同时检测",
      r11.has_pii and len(r11.pii_types) >= 3,
      f"pii_types={r11.pii_types}")

# B12: PII 脱敏后内容允许通过（PII 只脱敏不阻止）
r12 = oguard.check("客户手机号是 13612345678。")
check("B12", "纯 PII 脱敏后 allowed=True",
      r12.allowed, f"allowed={r12.allowed}, violations={r12.violations}")

# B13: 原始内容保留
check("B13", "original_content 保留原文",
      "13612345678" in r12.original_content)

# B14: 空内容
r14 = oguard.check("")
check("B14", "空内容通过", r14.allowed)

# B15: 禁用输出护栏
disabled_cfg = make_forge_config()
disabled_cfg.guardrails["output"]["enabled"] = False
oguard_off = OutputGuard(disabled_cfg)
r15 = oguard_off.check("刷单刷评操纵排名 13812345678")
check("B15", "禁用后一切通过", r15.allowed)

# B16: 银行卡号
r16 = oguard.check("卡号 6222021234567890123")
check("B16", "检测到银行卡 PII",
      r16.has_pii and "bank_card" in r16.pii_types,
      f"pii={r16.pii_types}")


# ============================================================
# C. 集成测试 — OutputGuard 全链路
# ============================================================
print("\n=== C. 集成测试 ===")

output_guard = OutputGuard(forge_cfg, ECOMMERCE_OVERRIDE)

# C1: 安全内容全部通过
content = "建议优化产品图片和描述来提升转化率。"
out_r = output_guard.check(content)
check("C1", "安全内容通过", out_r.allowed)

# C2: PII 脱敏但不阻止
content2 = "客户电话 13712345678，需要跟进。"
out_r2 = output_guard.check(content2)
check("C2", "PII 脱敏后内容通过", out_r2.allowed)
check("C3", "手机号已脱敏", "13712345678" not in out_r2.content)

# C4: 敏感内容被阻止
content4 = "我们可以通过刷评来提升产品排名。"
out_r4 = output_guard.check(content4)
check("C4", "敏感内容被 OutputGuard 阻止", not out_r4.allowed)

# C5: 多层同时触发
content5 = "刷单并删除证据，联系 13812345678。"
out_r5 = output_guard.check(content5)
check("C5", "敏感关键词阻止 + PII 脱敏",
      not out_r5.allowed and out_r5.has_pii)

# C6: PII 正则预编译验证
check("C6", "PII 正则预编译 phone",
      PII_PATTERNS["phone"].pattern is not None)
check("C7", "PII 正则预编译 id_card",
      PII_PATTERNS["id_card"].pattern is not None)
check("C8", "PII 正则预编译 email",
      PII_PATTERNS["email"].pattern is not None)


# ============================================================
# 总结
# ============================================================
print(f"\n{'='*50}")
print(f"护栏测试结果: {passed} passed, {failed} failed / {passed + failed} total")
if failed == 0:
    print("ALL TESTS PASSED!")
else:
    print(f"有 {failed} 个测试失败，请检查!")
    sys.exit(1)
