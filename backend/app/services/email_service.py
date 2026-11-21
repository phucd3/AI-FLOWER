import smtplib
from email.message import EmailMessage

from app.config import settings


class EmailDeliveryError(Exception):
    pass


def send_otp_email(recipient: str, code: str, purpose: str) -> None:
    smtp_password = settings.smtp_password.get_secret_value()
    if not settings.smtp_username or not smtp_password or not settings.mail_from:
        raise EmailDeliveryError("Email OTP chưa được cấu hình SMTP.")
    subject = "Mã xác thực FlowerAI" if purpose == "VERIFY_EMAIL" else "Mã khôi phục tài khoản FlowerAI"
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.mail_from
    message["To"] = recipient
    message.set_content(
        f"Mã OTP của bạn là: {code}\n\n"
        f"Mã có hiệu lực trong {settings.otp_expire_minutes} phút. "
        "Không chia sẻ mã này với bất kỳ ai."
    )
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            smtp.starttls()
            smtp.login(settings.smtp_username, smtp_password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise EmailDeliveryError("Không thể gửi email OTP.") from exc
