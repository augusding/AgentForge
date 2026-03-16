"""Stub: Blackboard — V7 不再使用，保留空壳兼容可能的导入。"""


class Blackboard:
    def __init__(self, *args, **kwargs):
        self._data = {}

    async def get(self, key, default=None):
        return self._data.get(key, default)

    async def set(self, key, value):
        self._data[key] = value
