# Phase 2: 预置连接器模板（飞书/Confluence/钉钉/腾讯文档）
# 导入触发各连接器的 registry.register() 调用

from knowledge.connectors.presets.feishu import FeishuConnector       # noqa: F401
from knowledge.connectors.presets.confluence import ConfluenceConnector  # noqa: F401
from knowledge.connectors.presets.dingtalk import DingTalkConnector    # noqa: F401
from knowledge.connectors.presets.tencent_docs import TencentDocsConnector  # noqa: F401
