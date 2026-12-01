from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import select

from app.api import routes
from app.auth import hash_password, verify_password
from app.models import EmailOtp, User
from app.password_policy import new_password_error
from app.schemas import ChangePasswordIn, ResetPasswordIn
from app.services.email_service import EmailDeliveryError
from tests.test_resend_otp import auth_db


@pytest.mark.parametrize(("password", "accepted"), [
    ("a" * 10 + "1", False),
    ("a" * 11 + "1", True),
    ("a" * 12, False),
    ("a" * 12 + "\u00a0", False),
    ("1" * 12, False),
    ("ạ" * 23 + "1! ", True),
    ("ạ" * 24 + "1", False),
    ("a" * 11 + "\x00", False),
    ("a" * 11 + "\ud800", False),
])
def test_policy_checks_unicode_length_and_bcrypt_limit(password, accepted):
    assert (new_password_error(password, password) is None) == accepted


@pytest.fixture
def commercial(monkeypatch):
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    monkeypatch.setattr(routes, "limit_identity", Mock())
    monkeypatch.setattr(routes, "limit_otp_delivery", Mock())
    # SQLite unit test. The real advisory lock is covered by the Commercial PG fixture.
    monkeypatch.setattr(routes.onboarding, "lock_email", Mock())


def test_recovery_public_response_and_delivery_are_separate(auth_db, commercial, monkeypatch, caplog):
    mail = Mock()
    monkeypatch.setattr(routes, "send_otp_email", mail)
    active = "active@example.org"
    locked = "locked@example.org"
    unavailable = "unknown@example.org"
    with auth_db.begin() as db:
        for address, status in [(active, "ACTIVE"), (locked, "LOCKED")]:
            db.add(User(email=address, full_name="Fixture Customer", role="CUSTOMER", status=status,
                        password_hash=hash_password("legacy9")))

    def recover(address):
        with auth_db() as db:
            response = Response()
            result = routes.forgot_password(address, response, db)
            return response.status_code, response.headers["Retry-After"], result

    sent = recover(active)
    assert sent == recover(active) == recover(locked) == recover(unavailable)
    assert sent[0] == 200
    assert int(sent[1]) == sent[2]["resend_after_seconds"] == routes.settings.otp_resend_seconds
    assert mail.call_count == 1
    mail.side_effect = EmailDeliveryError("private fixture delivery detail")
    with auth_db.begin() as db:
        otp = db.scalar(select(EmailOtp).where(EmailOtp.email == active))
        otp.created_at -= timedelta(minutes=10)
    assert recover(active) == sent
    assert mail.call_count == 2
    assert "OTP delivery unavailable" in caplog.text
    assert "private fixture delivery detail" not in caplog.text
    assert len(mail.call_args.args[1]) == 6


def test_reset_preserves_otp_for_policy_errors_and_revokes_session_on_success(auth_db, commercial):
    email = "fixture@example.org"
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    code = "867235"
    next_password = "  mật khẩu dài 2  "
    with auth_db.begin() as db:
        db.add(User(email=email, full_name="Fixture Customer", role="CUSTOMER", status="ACTIVE",
                    password_hash=hash_password("legacy9"), session_version="before"))
        db.add(EmailOtp(email=email, code_hash=routes._otp_hash(code), purpose="RESET_PASSWORD",
                        expires_at=now + timedelta(minutes=10)))

    for password, confirmation in [("abc123", "abc123"), (next_password, None),
                                   (next_password, next_password.strip()), ("ạ" * 24 + "1", "ạ" * 24 + "1")]:
        payload = ResetPasswordIn(email=email, code=code, new_password=password, confirm_password=confirmation)
        with auth_db() as db, pytest.raises(HTTPException) as error:
            routes.reset_password(payload, db)
        assert error.value.status_code == 422

    with auth_db() as db:
        otp = db.scalar(select(EmailOtp))
        assert otp.attempts == 0 and otp.consumed_at is None

    payload = ResetPasswordIn(email=email, code=code, new_password=next_password, confirm_password=next_password)
    with auth_db() as db:
        routes.reset_password(payload, db)
        user = db.scalar(select(User))
        assert user.session_version != "before"
        assert verify_password(next_password, user.password_hash)
        assert not verify_password(next_password.strip(), user.password_hash)
        assert not verify_password("legacy9", user.password_hash)
        assert db.scalar(select(EmailOtp)).consumed_at is not None


def test_change_uses_same_policy_and_accepts_a_valid_legacy_current_password(auth_db, commercial):
    original = "legacy9"
    updated = "New fixture password 1"
    with auth_db.begin() as db:
        db.add(User(email="legacy@example.org", full_name="Fixture Customer", role="CUSTOMER",
                    status="ACTIVE", password_hash=hash_password(original), session_version="old"))
    for current, new, confirmation, expected in [
        (original, "abc123", "abc123", 422),
        (original, updated, None, 422),
        ("ạ" * 25, updated, updated, 400),
    ]:
        with auth_db() as db, pytest.raises(HTTPException) as error:
            user = db.scalar(select(User))
            routes.change_password(ChangePasswordIn(current_password=current, new_password=new,
                                                    confirm_password=confirmation), user, db, Response())
        assert error.value.status_code == expected

    with auth_db() as db:
        user = db.scalar(select(User))
        assert user.session_version == "old"
        routes.change_password(ChangePasswordIn(current_password=original, new_password=updated,
                                                confirm_password=updated), user, db, Response())
        assert user.session_version != "old"
        assert verify_password(updated, user.password_hash)
        assert not verify_password(original, user.password_hash)
