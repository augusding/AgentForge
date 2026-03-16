"""Stub: SOPMatcher — V7 不再使用，保留空壳兼容 planner.py 导入。"""

THRESHOLD_HIGH = 0.85
THRESHOLD_MEDIUM = 0.6


class SOPMatch:
    def __init__(self, *args, **kwargs):
        self.score = 0
        self.sop_id = ""
        self.matched_steps = []


class SOPMatcher:
    def __init__(self, *args, **kwargs):
        pass

    async def match(self, *args, **kwargs):
        return None
