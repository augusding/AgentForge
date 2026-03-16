"""Stub: SoulEvolutionEngine — V7 不再使用，保留空壳兼容 api.py 导入。"""


class SoulEvolutionEngine:
    def __init__(self, *args, **kwargs):
        pass

    async def suggest(self, *args, **kwargs):
        return []

    async def apply(self, *args, **kwargs):
        return {"status": "skipped", "message": "V7: Soul evolution removed"}
