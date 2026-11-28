import asyncio
import json
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from secrets import token_urlsafe
from unittest.mock import MagicMock

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.api import routes
from app.database import Base, get_db
from app.main import app
from app.models import EmailOtp, Seller, User
from app.services import email_service


@pytest.fixture
def auth_db(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'auth.db').as_posix()}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)

    def get_session():
        with sessions() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, get_session)
    monkeypatch.setattr(routes.settings, "demo_otp_sink_enabled", False)
    yield sessions
    engine.dispose()


@pytest.fixture
def resend(monkeypatch):
    key = token_urlsafe(32)
    monkeypatch.setattr(email_service.settings, "email_provider", "resend")
    monkeypatch.setattr(email_service.settings, "email_from", "Ai FlowER <otp@example.com>")
    monkeypatch.setattr(email_service.settings, "resend_api_key", SecretStr(key))
    connection = MagicMock()
    response = connection.getresponse.return_value.__enter__.return_value
    response.status = 200
    factory = MagicMock(return_value=connection)
    monkeypatch.setattr(email_service, "HTTPSConnection", factory)
    return factory, connection, response, key


def request(path, payload=None, *, token=None):
    async def send():
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="https://example.test") as client:
            if payload is None:
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                return await client.get(f"/api/v1/auth/{path}", headers=headers)
            return await client.post(f"/api/v1/auth/{path}", json=payload)

    return asyncio.run(send())


def registration(email, password, role="CUSTOMER"):
    return {"email": email, "full_name": "Fixture Account", "password": password, "role": role}


def sent_message(connection):
    return json.loads(connection.request.call_args.kwargs["body"])


def sent_code(message):
    return message["text"].splitlines()[0].rsplit(" ", 1)[-1]


def test_sender_brand_preserves_the_configured_mailbox():
    assert email_service._brand_sender("otp@example.com") == "AI FLOWER <otp@example.com>"
    assert email_service._brand_sender("Support <otp@example.com>") == "Support <otp@example.com>"


def test_register_resend_and_verify_over_https(auth_db, resend):
    factory, connection, response, key = resend
    email = "seller@example.com"
    password = token_urlsafe(24)
    result = request("register", registration(email, password, "SELLER"))
    assert result.status_code == 202
    assert result.json()["email_verification_required"] is True
    factory.assert_called_once_with("api.resend.com", timeout=15)
    args, kwargs = connection.request.call_args
    assert args == ("POST", "/emails")
    assert kwargs["headers"]["Authorization"] == f"Bearer {key}"
    assert kwargs["headers"]["Content-Type"] == "application/json"
    response.read.assert_not_called()
    initial = sent_message(connection)
    assert initial["from"] == "AI FLOWER <otp@example.com>"
    assert initial["to"] == [email]
    assert initial["subject"] == "Mã xác thực AI FLOWER"
    assert f"{routes.settings.otp_expire_minutes} phút" in initial["text"]
    otp = sent_code(initial)
    assert len(otp) == 6 and otp.isdigit()
    assert otp not in result.text and key not in result.text

    assert request("login", {"username": email, "password": password}).status_code == 403
    assert request("me").status_code == 401
    assert request("resend-verification", {"email": email}).status_code == 429
    assert connection.request.call_count == 1
    with auth_db.begin() as db:
        pending = db.scalar(select(User).where(User.email == email))
        assert pending.status == "PENDING_EMAIL" and pending.role == "SELLER"
        assert db.scalar(select(Seller).where(Seller.user_id == pending.id))
        record = db.scalar(select(EmailOtp).where(EmailOtp.email == email))
        assert record.code_hash == routes._otp_hash(otp)
        record.created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=routes.settings.otp_resend_seconds + 1)

    assert request("resend-verification", {"email": email}).status_code == 200
    assert connection.request.call_count == 2
    code = sent_code(sent_message(connection))
    assert request("verify-email", {"email": "other@example.com", "code": code}).status_code == 400
    verify = request("verify-email", {"email": email, "code": code})
    assert verify.status_code == 200 and code not in verify.text
    assert request("verify-email", {"email": email, "code": code}).status_code == 400
    login = request("login", {"username": email, "password": password})
    assert login.status_code == 200
    assert request("me", token=login.json()["access_token"]).json()["role"] == "SELLER"
    assert request("resend-verification", {"email": email}).status_code == 200
    assert connection.request.call_count == 2


def test_password_reset_attempt_limit_one_use_and_session_revocation(auth_db, resend):
    _, connection, _, _ = resend
    email = "customer@example.com"
    previous, next_password = token_urlsafe(24), token_urlsafe(24)
    assert request("register", registration(email, previous)).status_code == 202
    assert request("verify-email", {"email": email, "code": sent_code(sent_message(connection))}).status_code == 200
    old_token = request("login", {"username": email, "password": previous}).json()["access_token"]
    assert request("forgot-password", {"email": "unknown@example.com"}).status_code == 200
    assert connection.request.call_count == 1
    assert request("forgot-password", {"email": email}).status_code == 200
    assert request("forgot-password", {"email": email}).status_code == 429
    message = sent_message(connection)
    assert message["subject"] == "Mã khôi phục tài khoản AI FLOWER"
    code = sent_code(message)
    bad_code = str((int(code) + 1) % 1_000_000).zfill(6)
    reset = {"email": email, "code": bad_code, "new_password": next_password}
    for _ in range(5):
        assert request("reset-password", reset).status_code == 400
    assert request("reset-password", {**reset, "code": code}).status_code == 429
    with auth_db.begin() as db:
        record = db.scalar(select(EmailOtp).where(EmailOtp.email == email, EmailOtp.purpose == "RESET_PASSWORD"))
        assert record.attempts == 5 and record.consumed_at is None
        record.created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=routes.settings.otp_resend_seconds + 1)

    assert request("forgot-password", {"email": email}).status_code == 200
    reset["code"] = sent_code(sent_message(connection))
    result = request("reset-password", reset)
    assert result.status_code == 200 and reset["code"] not in result.text
    assert request("reset-password", reset).status_code == 400
    assert request("me", token=old_token).status_code == 401
    assert request("login", {"username": email, "password": previous}).status_code == 401
    assert request("login", {"username": email, "password": next_password}).status_code == 200


@pytest.mark.parametrize("status", [302, 401, 403, 422, 429, 500])
def test_provider_http_failure_is_sanitized_and_pending_user_can_retry(auth_db, resend, caplog, status):
    _, connection, response, key = resend
    response.status = status
    email = "provider-failure@example.com"
    result = request("register", registration(email, token_urlsafe(24)))
    assert result.status_code == 503
    assert result.json() == {"detail": email_service.EMAIL_DELIVERY_FAILED}
    assert f"HTTP {status}" in caplog.text
    for value in (key, email, sent_code(sent_message(connection))):
        assert value not in caplog.text and value not in result.text
    assert connection.request.call_count == 1
    response.read.assert_not_called()
    with auth_db() as db:
        assert db.scalar(select(User).where(User.email == email)).status == "PENDING_EMAIL"
        assert db.scalar(select(EmailOtp).where(EmailOtp.email == email)) is None

    response.status = 200
    assert request("resend-verification", {"email": email}).status_code == 200
    assert connection.request.call_count == 2


def test_resend_timeout_and_missing_configuration_do_not_fall_back_to_smtp(resend, monkeypatch, caplog):
    factory, connection, _, key = resend
    smtp = MagicMock()
    monkeypatch.setattr(email_service.smtplib, "SMTP", smtp)
    code = "000012"
    connection.request.side_effect = TimeoutError(f"{key} {code}")
    with pytest.raises(email_service.EmailDeliveryError) as error:
        email_service.send_otp_email("customer@example.com", code, "VERIFY_EMAIL")
    assert error.value.__cause__ is None
    assert str(error.value) == email_service.EMAIL_DELIVERY_FAILED
    assert "TimeoutError" in caplog.text and key not in caplog.text and code not in caplog.text
    monkeypatch.setattr(email_service.settings, "resend_api_key", SecretStr(""))
    with pytest.raises(email_service.EmailDeliveryError, match="chưa được cấu hình Resend"):
        email_service.send_otp_email("customer@example.com", code, "VERIFY_EMAIL")
    factory.assert_called_once()
    smtp.assert_not_called()


def test_smtp_still_accepts_legacy_sender(monkeypatch):
    smtp = MagicMock()
    factory = MagicMock()
    factory.return_value.__enter__.return_value = smtp
    monkeypatch.setattr(email_service.smtplib, "SMTP", factory)
    monkeypatch.setattr(email_service.settings, "email_provider", "smtp")
    monkeypatch.setattr(email_service.settings, "email_from", "")
    monkeypatch.setattr(email_service.settings, "mail_from", "otp@example.com")
    monkeypatch.setattr(email_service.settings, "smtp_username", "test-sender")
    monkeypatch.setattr(email_service.settings, "smtp_password", SecretStr(token_urlsafe(24)))
    email_service.send_otp_email("customer@example.com", "000012", "VERIFY_EMAIL")
    smtp.starttls.assert_called_once()
    message = smtp.send_message.call_args.args[0]
    assert isinstance(message, EmailMessage)
    assert message["From"].addresses[0].addr_spec == "otp@example.com"
    assert message["From"].addresses[0].display_name == "AI FLOWER"


def test_production_hides_demo_sink_and_does_not_echo_invalid_codes(auth_db, monkeypatch):
    monkeypatch.setattr(routes.settings, "app_env", "production")
    assert request("demo/otp", {"email": "customer@example.com"}).status_code == 404
    invalid_otp = "1234567"
    for path in ("verify-email", "reset-password"):
        body = {"email": "customer@example.com", "code": invalid_otp}
        if path == "reset-password":
            body["new_password"] = token_urlsafe(24)
        response = request(path, body)
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"][-1] == "code"
        assert invalid_otp not in response.text
