from secrets import token_urlsafe

import pytest
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import routes
from app.models import Cart, CustomerAddress, EmailOtp, User
from app.schemas import ChangePasswordIn, CustomerAddressIn, LoginIn, ProfileUpdateIn, RegisterIn


class FakeSession:
    def __init__(self, existing=None):
        self.existing = existing
        self.added = []
        self.commits = 0
        self.rollbacks = 0
        self.address_locks = []

    def scalar(self, _statement):
        return self.existing

    def execute(self, statement):
        # Model only the new owner-row lock. Do not silently accept other SQL
        # or pretend this fake proves PostgreSQL concurrency.
        from types import SimpleNamespace
        assert statement.is_select
        assert len(statement.selected_columns) == 1
        assert statement.selected_columns[0].compare(User.__table__.c.id)
        assert statement._for_update_arg is not None
        assert statement.compile().params == {"id_1": 7}
        self.address_locks.append(statement)
        return SimpleNamespace(scalar_one=lambda: 7)

    def add(self, value):
        self.added.append(value)

    def flush(self):
        for value in self.added:
            if isinstance(value, User) and value.id is None:
                value.id = 101

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def refresh(self, _value):
        pass

    def get_bind(self):
        from types import SimpleNamespace
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))


def _user(*, status="ACTIVE", role="CUSTOMER"):
    return User(
        id=7,
        full_name="Synthetic Customer",
        email="customer@example.com",
        password_hash="stored-hash",
        status=status,
        role=role,
    )


def test_registration_creates_customer_and_cart_without_returning_credentials(monkeypatch):
    db = FakeSession()
    sent = []
    monkeypatch.setattr(routes, "hash_password", lambda _password: "stored-hash")
    monkeypatch.setattr(routes, "_issue_email_otp", lambda _db, email, purpose: sent.append((email, purpose)))
    payload = RegisterIn(
        full_name="Synthetic Customer",
        email="new-customer@example.com",
        password="Strong123",
        role="CUSTOMER",
    )

    result = routes.register(payload, db)

    user = next(value for value in db.added if isinstance(value, User))
    cart = next(value for value in db.added if isinstance(value, Cart))
    assert user.role == "CUSTOMER"
    assert user.status == "PENDING_EMAIL"
    assert user.password_hash == "stored-hash"
    assert cart.user_id == user.id == 101
    assert db.commits == 1
    assert sent == [("new-customer@example.com", "VERIFY_EMAIL")]
    assert result == {"message": "Mã OTP đã được gửi tới email.", "email_verification_required": True}
    assert "password" not in result and "token" not in result


def test_registration_rejects_duplicate_email_without_mutation_or_otp(monkeypatch):
    db = FakeSession(existing=_user())
    sent = []
    monkeypatch.setattr(routes, "_issue_email_otp", lambda *args: sent.append(args))
    payload = RegisterIn(
        full_name="Synthetic Customer",
        email="customer@example.com",
        password="Strong123",
    )

    with pytest.raises(HTTPException) as error:
        routes.register(payload, db)

    assert error.value.status_code == 409
    assert db.added == [] and db.commits == 0 and sent == []


@pytest.mark.parametrize(
    "values",
    [
        {"full_name": "Customer", "email": "not-an-email", "password": "Strong123"},
        {"full_name": "Customer", "email": "new@example.com", "password": "short"},
    ],
)
def test_registration_schema_rejects_invalid_email_and_short_password(values):
    with pytest.raises(ValidationError):
        RegisterIn(**values)


def test_login_returns_token_only_for_active_user_with_valid_password(monkeypatch):
    user = _user()
    db = FakeSession(existing=user)
    monkeypatch.setattr(routes.onboarding, "verify_password", lambda password, stored: password == "Strong123" and stored == "stored-hash")
    monkeypatch.setattr(routes, "create_token", lambda _user: "synthetic-test-token")

    result = routes.login(LoginIn(username=user.email, password="Strong123"), db)

    assert result.access_token == "synthetic-test-token"
    assert result.token_type == "bearer"


@pytest.mark.parametrize(
    ("existing", "password", "status"),
    [(_user(), "wrong", 401), (None, "Strong123", 401), (_user(status="PENDING_EMAIL"), "Strong123", 403)],
)
def test_login_rejects_bad_credentials_missing_users_and_unverified_users(monkeypatch, existing, password, status):
    db = FakeSession(existing=existing)
    monkeypatch.setattr(routes.onboarding, "verify_password", lambda candidate, _stored: candidate == "Strong123")

    with pytest.raises(HTTPException) as error:
        routes.login(LoginIn(username="customer@example.com", password=password), db)

    assert error.value.status_code == status


def test_profile_update_changes_only_the_authenticated_user_record():
    user = _user()
    db = FakeSession()

    payload = ProfileUpdateIn.model_validate({"full_name": "Updated Customer", "role": "ADMIN"})
    result = routes.update_profile(payload, user, db)

    assert result is user
    assert user.full_name == "Updated Customer"
    assert user.email == "customer@example.com"
    assert user.role == "CUSTOMER"
    assert db.commits == 1


def test_password_update_verifies_current_password_and_stores_only_hash(monkeypatch):
    user = _user()
    db = FakeSession(existing=user)
    monkeypatch.setattr(routes, "verify_password", lambda password, stored: password == "Current123" and stored == "stored-hash")
    monkeypatch.setattr(routes, "hash_password", lambda password: f"hashed:{password}")

    result = routes.change_password(ChangePasswordIn(current_password="Current123", new_password="NewPass123"), user, db)

    assert result["message"] == "Mật khẩu đã được cập nhật." and result["access_token"]
    assert user.password_hash == "hashed:NewPass123"
    assert user.password_hash != "NewPass123"
    assert db.commits == 1


def test_password_update_rejects_wrong_current_password(monkeypatch):
    user = _user()
    db = FakeSession(existing=user)
    monkeypatch.setattr(routes, "verify_password", lambda *_args: False)

    with pytest.raises(HTTPException) as error:
        routes.change_password(ChangePasswordIn(current_password="Wrong123", new_password="NewPass123"), user, db)

    assert error.value.status_code == 400
    assert user.password_hash == "stored-hash"
    assert db.commits == 0


def test_password_change_allows_new_password_and_rejects_old_password():
    old_credential = token_urlsafe(24)
    new_credential = token_urlsafe(24)
    user = _user()
    user.password_hash = routes.hash_password(old_credential)
    db = FakeSession(existing=user)

    result = routes.change_password(
        ChangePasswordIn(current_password=old_credential, new_password=new_credential),
        user,
        db,
    )

    assert result["message"] == "Mật khẩu đã được cập nhật." and result["access_token"]
    assert user.password_hash != new_credential
    assert routes.verify_password(new_credential, user.password_hash)
    assert routes.login(LoginIn(username=user.email, password=new_credential), db).access_token
    with pytest.raises(HTTPException) as error:
        routes.login(LoginIn(username=user.email, password=old_credential), db)
    assert error.value.status_code == 401


def test_customer_cannot_update_address_that_does_not_belong_to_them():
    db = FakeSession(existing=None)
    payload = CustomerAddressIn(recipient_name="Synthetic Customer", recipient_phone="0900000024", address="24 Demo Street")

    with pytest.raises(HTTPException) as error:
        routes.update_customer_address(901, payload, _user(), db)

    assert error.value.status_code == 404
    assert db.commits == 0
    assert len(db.address_locks) == 1


def test_customer_address_create_replays_identical_saved_address_without_duplicate_insert():
    from decimal import Decimal
    from datetime import datetime, timezone

    saved = CustomerAddress(
        id=81, customer_id=7, recipient_name="Synthetic Customer", recipient_phone="0900000024",
        city="Hà Nội", district="Quận Hà Đông", address="24 Demo Street",
        latitude=Decimal("20.98"), longitude=Decimal("105.76"), note="Gọi trước",
        is_default=False, created_at=datetime.now(timezone.utc),
    )
    db = FakeSession(existing=saved)
    payload = CustomerAddressIn(
        recipient_name="Synthetic Customer", recipient_phone="0900000024", city="Hà Nội",
        district="Quận Hà Đông", address="24 Demo Street", latitude=Decimal("20.98"),
        longitude=Decimal("105.76"), note="Gọi trước",
    )

    result = routes.create_customer_address(payload, _user(), db)

    assert result.id == saved.id
    assert db.added == [] and db.commits == 0 and db.rollbacks == 0
    assert len(db.address_locks) == 1


def test_customer_order_lookup_is_scoped_to_authenticated_customer():
    class CapturingSession(FakeSession):
        def scalar(self, statement):
            self.statement = statement
            return None

    db = CapturingSession()
    with pytest.raises(HTTPException) as error:
        routes.get_order(901, _user(), db)

    assert error.value.status_code == 404
    compiled = db.statement.compile()
    assert "orders.customer_id" in str(compiled)
    assert 901 in compiled.params.values()
    assert 7 in compiled.params.values()


def test_demo_otp_sink_uses_random_code_only_when_explicitly_enabled(monkeypatch):
    db = FakeSession()
    monkeypatch.setattr(routes.settings, "app_env", "demo")
    monkeypatch.setattr(routes.settings, "demo_otp_sink_enabled", True)
    monkeypatch.setattr(routes, "send_otp_email", lambda *_args: pytest.fail("demo sink must not send email"))
    monkeypatch.setattr(routes.secrets, "randbelow", lambda _limit: 482731)
    routes._demo_otp_sink.clear()

    routes._issue_email_otp(db, "demo@example.com", "VERIFY_EMAIL")

    otp = next(row for row in db.added if isinstance(row, EmailOtp))
    assert otp.code_hash == routes._otp_hash("482731")
    assert routes._demo_otp_sink[("demo@example.com", "VERIFY_EMAIL")][0] == "482731"
    assert db.commits == 1


def test_demo_otp_sink_endpoint_is_loopback_and_expiry_gated(monkeypatch):
    from starlette.requests import Request

    monkeypatch.setattr(routes.settings, "app_env", "demo")
    monkeypatch.setattr(routes.settings, "demo_otp_sink_enabled", True)
    routes._demo_otp_sink[("demo@example.com", "VERIFY_EMAIL")] = ("482731", datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=1))
    scope = {"type": "http", "method": "GET", "path": "/", "headers": [], "client": ("127.0.0.1", 1234), "server": ("127.0.0.1", 8001), "scheme": "http", "query_string": b""}

    assert routes.get_demo_otp("demo@example.com", Request(scope))["code"] == "482731"
    remote_scope = {**scope, "client": ("192.0.2.10", 1234)}
    with pytest.raises(HTTPException) as error:
        routes.get_demo_otp("demo@example.com", Request(remote_scope))
    assert error.value.status_code == 404

    routes._demo_otp_sink[("demo@example.com", "VERIFY_EMAIL")] = ("482731", datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1))
    with pytest.raises(HTTPException) as error:
        routes.get_demo_otp("demo@example.com", Request(scope))
    assert error.value.status_code == 404
    routes._demo_otp_sink.clear()


def test_otp_validation_rejects_incorrect_expired_and_reused_codes():
    valid = EmailOtp(email="demo@example.com", purpose="VERIFY_EMAIL", code_hash=routes._otp_hash("123456"), expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=1), attempts=0)

    class OtpSession(FakeSession):
        def __init__(self, otp):
            super().__init__()
            self.otp = otp

        def scalar(self, _statement):
            return self.otp

    db = OtpSession(valid)
    with pytest.raises(HTTPException) as error:
        routes._consume_email_otp(db, "demo@example.com", "VERIFY_EMAIL", "000000")
    assert error.value.status_code == 400 and valid.attempts == 1
    routes._consume_email_otp(db, "demo@example.com", "VERIFY_EMAIL", "123456")
    assert valid.consumed_at is not None
    db.otp = None
    with pytest.raises(HTTPException) as error:
        routes._consume_email_otp(db, "demo@example.com", "VERIFY_EMAIL", "123456")
    assert error.value.status_code == 400

    expired = EmailOtp(email="demo@example.com", purpose="VERIFY_EMAIL", code_hash=routes._otp_hash("123456"), expires_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1), attempts=0)
    with pytest.raises(HTTPException) as error:
        routes._consume_email_otp(OtpSession(expired), "demo@example.com", "VERIFY_EMAIL", "123456")
    assert error.value.status_code == 400
