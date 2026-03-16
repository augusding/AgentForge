"""
批次 2 通讯节点 — Email SMTP / 企业微信 / 钉钉 / 飞书 群机器人。
"""

from __future__ import annotations

import json as _json
from typing import Any

from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
)
from core.workflow.registry import NodeType


# ── Email SMTP ────────────────────────────────────────────────────────────────

class EmailSmtpNode(NodeType):
    """SMTP 邮件发送节点。"""

    description = NodeTypeDescription(
        name="emailSmtp",
        display_name="Email (SMTP)",
        description="Send email via SMTP server",
        icon="Mail",
        group="communication",
        color="#EA580C",
        subtitle='{{ "Send to " + $parameter.to }}',
        properties=[
            NodeProperty(
                name="smtpHost",
                display_name="SMTP Host",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="smtp.example.com",
            ),
            NodeProperty(
                name="smtpPort",
                display_name="SMTP Port",
                type=PropertyType.NUMBER,
                default=465,
                type_options=TypeOptions(min_value=1, max_value=65535),
            ),
            NodeProperty(
                name="useSsl",
                display_name="Use SSL",
                type=PropertyType.BOOLEAN,
                default=True,
            ),
            NodeProperty(
                name="username",
                display_name="Username",
                type=PropertyType.STRING,
                default="",
                placeholder="user@example.com",
            ),
            NodeProperty(
                name="password",
                display_name="Password",
                type=PropertyType.STRING,
                default="",
                description="SMTP password or app-specific password",
            ),
            NodeProperty(
                name="fromAddress",
                display_name="From",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="sender@example.com",
            ),
            NodeProperty(
                name="to",
                display_name="To",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="recipient@example.com",
                description="Comma-separated email addresses",
            ),
            NodeProperty(
                name="subject",
                display_name="Subject",
                type=PropertyType.STRING,
                default="",
                required=True,
            ),
            NodeProperty(
                name="contentType",
                display_name="Content Type",
                type=PropertyType.OPTIONS,
                default="text",
                no_data_expression=True,
                options=[
                    PropertyOption("Plain Text", "text"),
                    PropertyOption("HTML", "html"),
                ],
            ),
            NodeProperty(
                name="body",
                display_name="Body",
                type=PropertyType.STRING,
                default="",
                required=True,
                type_options=TypeOptions(rows=6),
            ),
            NodeProperty(
                name="cc",
                display_name="CC",
                type=PropertyType.STRING,
                default="",
                placeholder="cc@example.com",
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        import smtplib
        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart

        p = node.parameters
        host = p.get("smtpHost", "")
        port = int(p.get("smtpPort", 465) or 465)
        use_ssl = p.get("useSsl", True)
        username = p.get("username", "")
        password = p.get("password", "")
        from_addr = p.get("fromAddress", "")
        to_addrs = [a.strip() for a in str(p.get("to", "")).split(",") if a.strip()]
        subject = p.get("subject", "")
        content_type = p.get("contentType", "text")
        body = p.get("body", "")
        cc = [a.strip() for a in str(p.get("cc", "")).split(",") if a.strip()]

        if not host or not to_addrs:
            return NodeOutput(items=[{"success": False, "error": "SMTP host and To address are required"}])

        try:
            msg = MIMEMultipart()
            msg["From"] = from_addr
            msg["To"] = ", ".join(to_addrs)
            msg["Subject"] = subject
            if cc:
                msg["Cc"] = ", ".join(cc)

            subtype = "html" if content_type == "html" else "plain"
            msg.attach(MIMEText(body, subtype, "utf-8"))

            all_recipients = to_addrs + cc

            if use_ssl:
                server = smtplib.SMTP_SSL(host, port, timeout=30)
            else:
                server = smtplib.SMTP(host, port, timeout=30)
                server.starttls()

            if username and password:
                server.login(username, password)

            server.sendmail(from_addr, all_recipients, msg.as_string())
            server.quit()

            return NodeOutput(items=[{
                "success": True,
                "to": to_addrs,
                "subject": subject,
                "recipients": len(all_recipients),
            }])

        except Exception as e:
            return NodeOutput(items=[{"success": False, "error": str(e)}])


# ── 企业微信群机器人 ──────────────────────────────────────────────────────────

class WecomNode(NodeType):
    """企业微信群机器人 Webhook 节点。"""

    description = NodeTypeDescription(
        name="wecom",
        display_name="WeCom Bot (企业微信)",
        description="Send messages via WeCom (企业微信) group bot webhook",
        icon="MessageSquare",
        group="communication",
        color="#07C160",
        properties=[
            NodeProperty(
                name="webhookUrl",
                display_name="Webhook URL",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx",
            ),
            NodeProperty(
                name="msgType",
                display_name="Message Type",
                type=PropertyType.OPTIONS,
                default="text",
                no_data_expression=True,
                options=[
                    PropertyOption("Text",     "text",     "Plain text message"),
                    PropertyOption("Markdown", "markdown", "Markdown formatted message"),
                ],
            ),
            NodeProperty(
                name="content",
                display_name="Content",
                type=PropertyType.STRING,
                default="",
                required=True,
                type_options=TypeOptions(rows=4),
                description="Message content (supports markdown when type is Markdown)",
            ),
            NodeProperty(
                name="mentionedList",
                display_name="Mentioned Users",
                type=PropertyType.STRING,
                default="",
                placeholder="userid1,userid2 or @all",
                description="Comma-separated user IDs to mention",
                display_options=DisplayOptions(show={"msgType": ["text"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        import aiohttp

        p = node.parameters
        url = p.get("webhookUrl", "")
        msg_type = p.get("msgType", "text")
        content = p.get("content", "")

        if not url:
            return NodeOutput(items=[{"success": False, "error": "Webhook URL is required"}])

        if msg_type == "text":
            mentioned = [m.strip() for m in str(p.get("mentionedList", "")).split(",") if m.strip()]
            payload = {
                "msgtype": "text",
                "text": {"content": content, "mentioned_list": mentioned},
            }
        else:
            payload = {
                "msgtype": "markdown",
                "markdown": {"content": content},
            }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    data = await resp.json()
                    return NodeOutput(items=[{
                        "success": data.get("errcode", -1) == 0,
                        "errcode": data.get("errcode"),
                        "errmsg": data.get("errmsg"),
                    }])
        except Exception as e:
            return NodeOutput(items=[{"success": False, "error": str(e)}])


# ── 钉钉群机器人 ──────────────────────────────────────────────────────────────

class DingtalkNode(NodeType):
    """钉钉群机器人 Webhook 节点。"""

    description = NodeTypeDescription(
        name="dingtalk",
        display_name="DingTalk Bot (钉钉)",
        description="Send messages via DingTalk (钉钉) group bot webhook",
        icon="MessageSquare",
        group="communication",
        color="#0089FF",
        properties=[
            NodeProperty(
                name="webhookUrl",
                display_name="Webhook URL",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="https://oapi.dingtalk.com/robot/send?access_token=xxx",
            ),
            NodeProperty(
                name="msgType",
                display_name="Message Type",
                type=PropertyType.OPTIONS,
                default="text",
                no_data_expression=True,
                options=[
                    PropertyOption("Text",       "text",       "Plain text message"),
                    PropertyOption("Markdown",   "markdown",   "Markdown formatted message"),
                    PropertyOption("Action Card", "actionCard", "Card with action buttons"),
                ],
            ),
            NodeProperty(
                name="content",
                display_name="Content",
                type=PropertyType.STRING,
                default="",
                required=True,
                type_options=TypeOptions(rows=4),
            ),
            NodeProperty(
                name="title",
                display_name="Title",
                type=PropertyType.STRING,
                default="",
                display_options=DisplayOptions(show={"msgType": ["markdown", "actionCard"]}),
            ),
            NodeProperty(
                name="atMobiles",
                display_name="@ Mobiles",
                type=PropertyType.STRING,
                default="",
                placeholder="13800138000,13900139000",
                description="Comma-separated phone numbers to @mention",
                display_options=DisplayOptions(show={"msgType": ["text"]}),
            ),
            NodeProperty(
                name="isAtAll",
                display_name="@ All",
                type=PropertyType.BOOLEAN,
                default=False,
                display_options=DisplayOptions(show={"msgType": ["text"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        import aiohttp

        p = node.parameters
        url = p.get("webhookUrl", "")
        msg_type = p.get("msgType", "text")
        content = p.get("content", "")
        title = p.get("title", "")

        if not url:
            return NodeOutput(items=[{"success": False, "error": "Webhook URL is required"}])

        if msg_type == "text":
            at_mobiles = [m.strip() for m in str(p.get("atMobiles", "")).split(",") if m.strip()]
            payload = {
                "msgtype": "text",
                "text": {"content": content},
                "at": {"atMobiles": at_mobiles, "isAtAll": bool(p.get("isAtAll", False))},
            }
        elif msg_type == "markdown":
            payload = {
                "msgtype": "markdown",
                "markdown": {"title": title or "Notification", "text": content},
            }
        else:  # actionCard
            payload = {
                "msgtype": "actionCard",
                "actionCard": {"title": title or "Action", "text": content, "btnOrientation": "0"},
            }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    data = await resp.json()
                    return NodeOutput(items=[{
                        "success": data.get("errcode", -1) == 0,
                        "errcode": data.get("errcode"),
                        "errmsg": data.get("errmsg"),
                    }])
        except Exception as e:
            return NodeOutput(items=[{"success": False, "error": str(e)}])


# ── 飞书群机器人 ──────────────────────────────────────────────────────────────

class FeishuNode(NodeType):
    """飞书群机器人 Webhook 节点。"""

    description = NodeTypeDescription(
        name="feishu",
        display_name="Feishu Bot (飞书)",
        description="Send messages via Feishu (飞书) group bot webhook",
        icon="MessageSquare",
        group="communication",
        color="#3370FF",
        properties=[
            NodeProperty(
                name="webhookUrl",
                display_name="Webhook URL",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/xxx",
            ),
            NodeProperty(
                name="msgType",
                display_name="Message Type",
                type=PropertyType.OPTIONS,
                default="text",
                no_data_expression=True,
                options=[
                    PropertyOption("Text",        "text",        "Plain text message"),
                    PropertyOption("Rich Text",   "post",        "Rich text with formatting"),
                    PropertyOption("Interactive",  "interactive", "Card message"),
                ],
            ),
            NodeProperty(
                name="content",
                display_name="Content",
                type=PropertyType.STRING,
                default="",
                required=True,
                type_options=TypeOptions(rows=4),
            ),
            NodeProperty(
                name="title",
                display_name="Title",
                type=PropertyType.STRING,
                default="",
                display_options=DisplayOptions(show={"msgType": ["post", "interactive"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        import aiohttp

        p = node.parameters
        url = p.get("webhookUrl", "")
        msg_type = p.get("msgType", "text")
        content = p.get("content", "")
        title = p.get("title", "")

        if not url:
            return NodeOutput(items=[{"success": False, "error": "Webhook URL is required"}])

        if msg_type == "text":
            payload = {"msg_type": "text", "content": {"text": content}}
        elif msg_type == "post":
            payload = {
                "msg_type": "post",
                "content": {
                    "post": {
                        "zh_cn": {
                            "title": title or "通知",
                            "content": [[{"tag": "text", "text": content}]],
                        }
                    }
                },
            }
        else:  # interactive card
            payload = {
                "msg_type": "interactive",
                "card": {
                    "header": {"title": {"tag": "plain_text", "content": title or "通知"}},
                    "elements": [{"tag": "markdown", "content": content}],
                },
            }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    data = await resp.json()
                    ok = data.get("code", -1) == 0 or data.get("StatusCode", -1) == 0
                    return NodeOutput(items=[{
                        "success": ok,
                        "code": data.get("code", data.get("StatusCode")),
                        "msg": data.get("msg", data.get("StatusMessage", "")),
                    }])
        except Exception as e:
            return NodeOutput(items=[{"success": False, "error": str(e)}])
