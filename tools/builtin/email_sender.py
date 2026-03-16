"""内置工具: 邮件发送"""

import os

from core.models import ToolDefinition

tool_def = ToolDefinition(
    name="email_sender",
    description="通过 SMTP 发送邮件。需配置 SMTP 环境变量。",
    parameters={
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "收件人邮箱"},
            "subject": {"type": "string", "description": "邮件主题"},
            "body": {"type": "string", "description": "邮件正文"},
            "html": {
                "type": "boolean",
                "description": "是否 HTML 格式",
                "default": False,
            },
        },
        "required": ["to", "subject", "body"],
    },
    level="builtin",
    risk_level="high",
    category="system",
    allowed_agents=None,
)


async def handler(params: dict) -> str:
    to = params.get("to", "").strip()
    subject = params.get("subject", "").strip()
    body = params.get("body", "")
    is_html = params.get("html", False)

    if not to or not subject:
        return "错误: 缺少 to 或 subject 参数"

    # 从环境变量获取 SMTP 配置
    smtp_host = os.environ.get("SMTP_HOST", "")
    smtp_port = int(os.environ.get("SMTP_PORT", "465"))
    smtp_user = os.environ.get("SMTP_USER", "")
    smtp_pass = os.environ.get("SMTP_PASS", "")

    if not smtp_host or not smtp_user:
        return "错误: SMTP 未配置。请设置环境变量 SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS"

    try:
        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText

        msg = MIMEMultipart()
        msg["From"] = smtp_user
        msg["To"] = to
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "html" if is_html else "plain", "utf-8"))

        # 使用 SSL
        import asyncio

        def _send():
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as server:
                server.login(smtp_user, smtp_pass)
                server.send_message(msg)

        await asyncio.get_event_loop().run_in_executor(None, _send)
        return f"邮件已发送至 {to}"

    except ImportError:
        return "错误: smtplib 不可用"
    except Exception as e:
        return f"邮件发送失败: {e}"
