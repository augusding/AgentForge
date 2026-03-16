"""
AgentForge V7 — 自然语言定时表达式解析器

将中文自然语言时间描述转换为 cron 表达式或一次性执行计划。

支持的表达式:
    "每天8点"           → "0 8 * * *"
    "每天上午9点30"     → "30 9 * * *"
    "每天下午3点"       → "0 15 * * *"
    "每周一10点"        → "0 10 * * 1"
    "每周五下午2点"     → "0 14 * * 5"
    "每小时"            → "0 */1 * * *"
    "每30分钟"          → "*/30 * * * *"
    "工作日9点"         → "0 9 * * 1-5"
    "30分钟后"          → once, run_at=now+30min
    "1小时后"           → once, run_at=now+1h
    "今天下午3点"       → once, run_at=today 15:00
    "明天早上8点"       → once, run_at=tomorrow 08:00
"""

from __future__ import annotations

import re
import logging
import time
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

# 中文数字映射
CN_NUM = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
    "十一": 11, "十二": 12,
}

# 星期映射
WEEKDAY_MAP = {
    "一": "1", "二": "2", "三": "3", "四": "4",
    "五": "5", "六": "6", "日": "0", "天": "0",
}

# 定时任务关键词
SCHEDULE_KEYWORDS = [
    "每天", "每日", "每周", "每月", "每小时", "每隔",
    "定时", "定期", "工作日", "每分钟",
    "分钟后", "小时后", "今天", "明天", "后天",
]


def detect_schedule_intent(text: str) -> bool:
    """检测文本是否包含定时任务意图。"""
    return any(kw in text for kw in SCHEDULE_KEYWORDS)


def parse_cn_number(s: str) -> int | None:
    """解析中文或阿拉伯数字。"""
    s = s.strip()
    if not s:
        return None
    # 直接阿拉伯数字
    if s.isdigit():
        return int(s)
    # 中文数字
    if s in CN_NUM:
        return CN_NUM[s]
    # "十X" 模式 (如 十五=15)
    if s.startswith("十") and len(s) == 2:
        tail = CN_NUM.get(s[1])
        if tail is not None:
            return 10 + tail
    # "X十" 模式 (如 二十=20)
    if s.endswith("十") and len(s) == 2:
        head = CN_NUM.get(s[0])
        if head is not None:
            return head * 10
    # "X十Y" 模式 (如 二十三=23)
    m = re.match(r"(.+)十(.+)", s)
    if m:
        head = CN_NUM.get(m.group(1))
        tail = CN_NUM.get(m.group(2))
        if head is not None and tail is not None:
            return head * 10 + tail
    return None


def _parse_once(text: str) -> dict | None:
    """解析一次性延迟/定点执行。返回 dict 或 None。"""
    now = datetime.now()

    # ── N分钟后 / N小时后 ──
    m = re.search(r"(\d+)\s*分钟后", text)
    if m:
        mins = int(m.group(1))
        target = now + timedelta(minutes=mins)
        return _once_result(target, f"{mins}分钟后", text)

    m = re.search(r"(\d+)\s*(?:小时|个小时)后", text)
    if m:
        hours = int(m.group(1))
        target = now + timedelta(hours=hours)
        return _once_result(target, f"{hours}小时后", text)

    # ── 半小时后 ──
    if "半小时后" in text:
        target = now + timedelta(minutes=30)
        return _once_result(target, "30分钟后", text)

    # ── 今天/明天/后天 X点 ──
    m = re.search(
        r"(今天|今晚|明天|后天)"
        r"(?:的?)?"
        r"(?:(?:上午|早上|凌晨)|(?:下午|晚上|傍晚))?"
        r"(\d{1,2}|[零一二两三四五六七八九十]+)[点时:]"
        r"(?:(\d{1,2}|[零一二三四五六七八九十]+)[分]?)?",
        text,
    )
    if m:
        day_word = m.group(1)
        hour = parse_cn_number(m.group(2))
        minute = parse_cn_number(m.group(3)) if m.group(3) else 0
        if hour is not None and minute is not None:
            pm_match = re.search(r"(下午|晚上|傍晚|今晚)", text[:m.start() + 15])
            if pm_match and hour < 12:
                hour += 12

            if day_word in ("今天", "今晚"):
                target_date = now.date()
            elif day_word == "明天":
                target_date = (now + timedelta(days=1)).date()
            else:  # 后天
                target_date = (now + timedelta(days=2)).date()

            target = datetime(target_date.year, target_date.month,
                              target_date.day, hour, minute)
            day_label = {"今天": "今天", "今晚": "今晚", "明天": "明天", "后天": "后天"}[day_word]
            return _once_result(target, f"{day_label} {hour}:{str(minute).zfill(2)}", text)

    return None


def _once_result(target: datetime, description: str, text: str) -> dict:
    """构建一次性执行结果。"""
    task_text = text
    for pattern in [
        r"\d+\s*分钟后", r"\d+\s*(?:小时|个小时)后", r"半小时后",
        r"(?:今天|今晚|明天|后天)(?:的?)?(?:上午|下午|早上|晚上|凌晨|傍晚)?\d{1,2}[点时:]\d{0,2}[分]?",
    ]:
        task_text = re.sub(pattern, "", task_text).strip()
    task_text = re.sub(r"^[，,。、\s]+", "", task_text)
    task_text = re.sub(r"[，,。、\s]+$", "", task_text)
    if not task_text:
        task_text = text

    return {
        "rule": "once",
        "run_at": target.timestamp(),
        "description": description,
        "task_name": task_text[:20].replace(" ", "-") or "once-task",
        "instruction": task_text,
    }


def parse_schedule(text: str) -> dict | None:
    """
    从自然语言文本中解析定时任务信息。

    Returns:
        {
            "cron": "0 8 * * *",
            "description": "每天 8:00",
            "task_name": "...",      # 提取的任务名
            "instruction": "...",    # 清理后的任务指令
        }
        或 None（无法解析）
    """
    cron = None
    description = ""
    once_result = _parse_once(text)
    if once_result:
        return once_result

    # ── 每X分钟 ──
    m = re.search(r"每(\d+)分钟", text)
    if m:
        mins = int(m.group(1))
        cron = f"*/{mins} * * * *"
        description = f"每 {mins} 分钟"

    # ── 每分钟 ──
    if not cron and "每分钟" in text:
        cron = "* * * * *"
        description = "每分钟"

    # ── 每小时 ──
    if not cron and "每小时" in text:
        cron = "0 */1 * * *"
        description = "每小时"

    # ── 每天/每日 X点[Y分] ──
    if not cron:
        m = re.search(
            r"(?:每天|每日|每天都)(?:的?)"
            r"(?:(?:上午|早上|凌晨)|(?:下午|晚上|傍晚))?"
            r"(\d{1,2}|[零一二两三四五六七八九十]+)[点时:]"
            r"(?:(\d{1,2}|[零一二三四五六七八九十]+)[分]?)?",
            text,
        )
        if m:
            hour = parse_cn_number(m.group(1))
            minute = parse_cn_number(m.group(2)) if m.group(2) else 0
            if hour is not None and minute is not None:
                # 处理上午/下午
                pm_match = re.search(r"(下午|晚上|傍晚)", text[:m.start() + 10])
                if pm_match and hour < 12:
                    hour += 12
                cron = f"{minute} {hour} * * *"
                description = f"每天 {hour}:{str(minute).zfill(2)}"

    # ── 简化匹配: 每天X点（没有"的"等干扰） ──
    if not cron:
        m = re.search(r"每天(\d{1,2})[点时]", text)
        if m:
            hour = int(m.group(1))
            cron = f"0 {hour} * * *"
            description = f"每天 {hour}:00"

    # ── 工作日 X点 ──
    if not cron:
        m = re.search(
            r"工作日(?:的?)"
            r"(?:(?:上午|早上)|(?:下午|晚上))?"
            r"(\d{1,2}|[零一二两三四五六七八九十]+)[点时:]"
            r"(?:(\d{1,2}|[零一二三四五六七八九十]+)[分]?)?",
            text,
        )
        if m:
            hour = parse_cn_number(m.group(1))
            minute = parse_cn_number(m.group(2)) if m.group(2) else 0
            if hour is not None and minute is not None:
                pm_match = re.search(r"(下午|晚上)", text[:m.start() + 10])
                if pm_match and hour < 12:
                    hour += 12
                cron = f"{minute} {hour} * * 1-5"
                description = f"工作日 {hour}:{str(minute).zfill(2)}"

    # ── 每周X X点 ──
    if not cron:
        m = re.search(
            r"每(?:周|星期)([\u4e00-\u4e94\u516d\u65e5\u5929])"
            r"(?:的?)?"
            r"(?:(?:上午|早上)|(?:下午|晚上))?"
            r"(\d{1,2}|[零一二两三四五六七八九十]+)?[点时:]?"
            r"(?:(\d{1,2}|[零一二三四五六七八九十]+)[分]?)?",
            text,
        )
        if m:
            wd_char = m.group(1)
            wd = WEEKDAY_MAP.get(wd_char, "1")
            hour = parse_cn_number(m.group(2)) if m.group(2) else 9  # default 9am
            minute = parse_cn_number(m.group(3)) if m.group(3) else 0
            if hour is not None and minute is not None:
                pm_match = re.search(r"(下午|晚上)", text[:m.start() + 15])
                if pm_match and hour < 12:
                    hour += 12
                weekday_name = {"1": "一", "2": "二", "3": "三", "4": "四",
                                "5": "五", "6": "六", "0": "日"}.get(wd, wd)
                cron = f"{minute} {hour} * * {wd}"
                description = f"每周{weekday_name} {hour}:{str(minute).zfill(2)}"

    if not cron:
        return None

    # 提取任务名和指令
    # 移除时间描述部分，剩下的就是任务内容
    task_text = text
    # 移除常见的定时前缀
    for pattern in [
        r"每天\d{1,2}[点时]\d{0,2}[分]?",
        r"每天(?:上午|下午|早上|晚上)?\d{1,2}[点时]\d{0,2}[分]?",
        r"每(?:周|星期)[一二三四五六日天](?:的?)?\d{0,2}[点时]?\d{0,2}[分]?",
        r"工作日\d{1,2}[点时]\d{0,2}[分]?",
        r"每小时", r"每\d+分钟", r"定时", r"定期",
    ]:
        task_text = re.sub(pattern, "", task_text).strip()

    # 清理多余标点
    task_text = re.sub(r"^[，,。、\s]+", "", task_text)
    task_text = re.sub(r"[，,。、\s]+$", "", task_text)

    if not task_text:
        task_text = text  # 无法提取时使用原文

    # 生成任务名
    task_name = task_text[:20].replace(" ", "-")
    if not task_name:
        task_name = "scheduled-task"

    return {
        "cron": cron,
        "description": description,
        "task_name": task_name,
        "instruction": task_text,
    }
