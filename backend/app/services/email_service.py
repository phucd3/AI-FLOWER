import json
import logging
import re
import smtplib
from contextlib import closing
from email.message import EmailMessage
from http.client import HTTPException as HTTPClientError, HTTPSConnection

from app.config import settings


logger = logging.getLogger(__name__)
EMAIL_DELIVERY_FAILED = "Không thể gửi email OTP."


class EmailDeliveryError(Exception):
    pass


def _brand_sender(sender: str) -> str:
    display_name, separator, mailbox = sender.rpartition("<")
    if not separator and re.fullmatch(r"[^@\s<>]+@[^@\s<>]+", sender):
        return f"AI FLOWER <{sender}>"
    if not separator or not mailbox.endswith(">"):
        return sender
    display_name = re.sub(r"\b(?:ai[ -]flower|flowerai)\b", "AI FLOWER", display_name, flags=re.IGNORECASE)
    return f"{display_name}{separator}{mailbox}"


def send_otp_email(recipient: str, code: str, purpose: str) -> None:
    subject = "Mã xác thực AI FLOWER" if purpose in {"VERIFY_EMAIL", "PUBLIC_VERIFY_EMAIL"} else "Mã khôi phục tài khoản AI FLOWER"
    body = (
        f"Mã OTP của bạn là: {code}\n\n"
        f"Mã có hiệu lực trong {settings.otp_expire_minutes} phút. "
        "Không chia sẻ mã này với bất kỳ ai."
    )
    if settings.email_provider == "resend":
        _send_resend(recipient, subject, body)
    else:
        _send_smtp(recipient, subject, body)


def _send_resend(recipient: str, subject: str, body: str) -> None:
    api_key = settings.resend_api_key.get_secret_value().strip()
    sender = settings.email_from.strip()
    if not api_key or not sender:
        logger.warning("Resend OTP delivery is missing an API key or sender.")
        raise EmailDeliveryError("Email OTP chưa được cấu hình Resend.")

    payload = json.dumps({"from": _brand_sender(sender), "to": [recipient], "subject": subject, "text": body})
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "AI-FLOWer",
    }
    try:
        # A fixed HTTPS destination and no redirects keep the key and OTP on Resend.
        with closing(HTTPSConnection("api.resend.com", timeout=15)) as connection:
            connection.request("POST", "/emails", body=payload, headers=headers)
            with connection.getresponse() as response:
                status = response.status
    except (OSError, HTTPClientError, ValueError) as exc:
        logger.warning("Resend OTP request failed (%s).", type(exc).__name__)
        raise EmailDeliveryError(EMAIL_DELIVERY_FAILED) from None

    if status != 200:
        # Provider responses can include recipient details. Keep only the status.
        logger.warning("Resend rejected OTP delivery (HTTP %d).", status)
        raise EmailDeliveryError(EMAIL_DELIVERY_FAILED)


def _send_smtp(recipient: str, subject: str, body: str) -> None:
    smtp_password = settings.smtp_password.get_secret_value()
    sender = settings.email_from.strip() or settings.mail_from
    if not settings.smtp_username or not smtp_password or not sender:
        raise EmailDeliveryError("Email OTP chưa được cấu hình SMTP.")
    try:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = _brand_sender(sender)
        message["To"] = recipient
        message.set_content(body)
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            smtp.starttls()
            smtp.login(settings.smtp_username, smtp_password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException, ValueError) as exc:
        logger.warning("SMTP OTP delivery failed (%s).", type(exc).__name__)
        raise EmailDeliveryError(EMAIL_DELIVERY_FAILED) from None
