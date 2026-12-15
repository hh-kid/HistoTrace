import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from uuid import uuid4

local_mailbox = Path(__file__).resolve().parents[1] / ".local-mail"


class EmailDeliveryError(Exception):
    pass


def deliver_verification_code(recipient: str, code: str) -> None:
    deliver_email(
        recipient,
        "病理资料接力 · 邮箱验证码",
        f"您的邮箱验证码是 {code}，10 分钟内有效。若不是您本人操作，可以忽略这封邮件。",
    )


def deliver_password_reset_token(recipient: str, token: str, valid_minutes: int) -> None:
    deliver_email(
        recipient,
        "病理资料接力 · 找回密码",
        f"请复制以下一次性凭证以重置密码，{valid_minutes} 分钟内有效。\n\n"
        f"{token}\n\n若不是您本人操作，可以忽略这封邮件。",
    )


def deliver_email(recipient: str, subject: str, content: str) -> None:
    mode = os.getenv("PATHOLOGY_EMAIL_MODE", "smtp")
    message = EmailMessage()
    message["To"] = recipient
    message["Subject"] = subject
    message["Date"] = formatdate()
    message["Message-ID"] = make_msgid(domain="pathology.local")
    message.set_content(content)

    if mode == "local":
        message["From"] = "pathology@example.com"
        try:
            local_mailbox.mkdir(exist_ok=True)
            with (local_mailbox / f"{uuid4()}.eml").open("xb") as output:
                output.write(message.as_bytes())
        except OSError as error:
            raise EmailDeliveryError("无法写入本地邮箱") from error
        return

    host = os.getenv("PATHOLOGY_SMTP_HOST")
    sender = os.getenv("PATHOLOGY_SMTP_FROM")
    if mode != "smtp" or not host or not sender:
        raise EmailDeliveryError("邮件服务配置不完整")

    user = os.getenv("PATHOLOGY_SMTP_USERNAME")
    password = os.getenv("PATHOLOGY_SMTP_PASSWORD")
    if bool(user) != bool(password):
        raise EmailDeliveryError("SMTP 用户名和密码必须同时配置")

    try:
        message["From"] = sender
        port = int(os.getenv("PATHOLOGY_SMTP_PORT", "465"))
        encryption = os.getenv("PATHOLOGY_SMTP_TLS", "implicit")
        context = ssl.create_default_context()
        if encryption == "implicit":
            connection = smtplib.SMTP_SSL(host, port, timeout=10, context=context)
        elif encryption == "starttls":
            connection = smtplib.SMTP(host, port, timeout=10)
        else:
            raise EmailDeliveryError("SMTP 加密方式须为 implicit 或 starttls")
        with connection as client:
            if encryption == "starttls":
                client.starttls(context=context)
            if user and password:
                client.login(user, password)
            client.send_message(message)
    except (OSError, smtplib.SMTPException, ValueError) as error:
        raise EmailDeliveryError("SMTP 未确认邮件已接收") from error
