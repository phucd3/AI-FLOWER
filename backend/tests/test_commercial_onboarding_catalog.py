from datetime import date, timedelta
from os import getenv

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import catalog_admin, onboarding, routes, social_auth
from app.auth import ACADEMIC_SESSION, hash_password
from app.config import settings
from app.database import Base, get_db
from app.models import Cart, DriverProfile, EmailOtp, InventoryBatch, Product, ProductVariant, Seller, Shop, User
from app.onboarding_models import Onboarding, OnboardingDecision


PASSWORD = "isolated-fixture-password"


@pytest.fixture
def commercial(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "public_registration_enabled", False)
    monkeypatch.setattr(routes, "limit_identity", lambda *_args: None)
    if value := getenv("APPROVAL_TEST_POSTGRES_URL"):
        url = make_url(value)
        target = (url.get_backend_name(), url.host, url.port, url.database, url.username)
        assert target == ("postgresql", "commercial-approval-test-db", 5432, "commercial_approval_test", "approval_fixture")
        engine = create_engine(url)
        with engine.connect() as connection:
            assert connection.execute(text("SELECT current_database(), current_user")).one() == (
                "commercial_approval_test", "approval_fixture",
            )
            assert not connection.execute(text("SELECT 1 FROM pg_tables WHERE schemaname = 'public'")).first()
    else:
        engine = create_engine("sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    app = FastAPI()
    for router in (onboarding.router, catalog_admin.router, routes.router):
        app.include_router(router)

    def session():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = session
    secret = hash_password(PASSWORD)
    with sessions.begin() as db:
        users = {role: User(email=f"{role.lower()}@example.org", full_name=f"TEST {role}", role=role,
                            status="PENDING_REVIEW" if role in {"SELLER", "DRIVER"} else "ACTIVE",
                            password_hash=secret) for role in ("ADMIN", "CUSTOMER", "SELLER", "DRIVER")}
        db.add_all(users.values())
        db.flush()
        ids = {role: user.id for role, user in users.items()}
        db.add_all([
            Seller(user_id=ids["SELLER"], business_name="TEST Shop"),
            DriverProfile(user_id=ids["DRIVER"], full_name="TEST Driver", phone="0901112222", status="SUSPENDED"),
            Onboarding(user_id=ids["SELLER"], status="PENDING", details={"shop_address": "TEST address"},
                       terms_version="TEST"),
            Onboarding(user_id=ids["DRIVER"], status="PENDING", details={}, terms_version="TEST"),
        ])
    try:
        yield app, sessions, ids
    finally:
        if value:
            Base.metadata.drop_all(engine)
        engine.dispose()


def login(app, role):
    client = TestClient(app, base_url="https://pilot.example.org")
    result = client.post("/auth/login", json={"username": f"{role.upper()}@example.org", "password": PASSWORD})
    assert result.status_code == 204, result.text
    assert ACADEMIC_SESSION in client.cookies
    return client


def test_closed_registration_keeps_review_sessions_and_audit(commercial):
    app, sessions, ids = commercial
    admin, seller, driver, customer = (login(app, role) for role in ("ADMIN", "SELLER", "DRIVER", "CUSTOMER"))
    guest = TestClient(app, base_url="https://pilot.example.org")
    email = "new@example.org"
    assert guest.post("/auth/register", json={"email": email, "full_name": "TEST registration",
                                            "password": PASSWORD, "role": "CUSTOMER"}).status_code == 404
    assert guest.post("/auth/verify-email", json={"email": email, "code": "123456"}).status_code == 404
    assert guest.post("/auth/resend-verification", json={"email": email}).status_code == 404
    assert guest.get("/admin/onboarding").status_code == 401
    assert customer.get("/admin/onboarding").status_code == 403
    assert seller.get("/auth/me").json()["approval_required"] is True
    assert seller.get("/auth/onboarding").json()["status"] == "PENDING"
    assert seller.get("/seller/products").status_code == 403
    assert driver.get("/drivers/me").status_code == 403
    assert driver.post("/auth/logout").status_code == 204
    assert driver.get("/auth/me").status_code == 401
    driver = login(app, "DRIVER")

    rows = admin.get("/admin/onboarding")
    assert rows.headers["cache-control"] == "no-store"
    assert {row["id"] for row in rows.json()} == {ids["SELLER"], ids["DRIVER"]}
    for user_id in (ids["SELLER"], ids["DRIVER"]):
        path = f"/admin/onboarding/{user_id}"
        assert customer.get(path).status_code == 403
        approval = {"status": "APPROVED", "reason": "TEST audit", "expected_status": "PENDING"}
        assert customer.post(path + "/decision", json=approval).status_code == 403
        assert admin.post(path + "/decision", json=approval).status_code == 200
        assert admin.post(path + "/decision", json=approval).status_code == 409
        history = admin.get(path).json()["decisions"]
        assert len(history) == 1 and history[0]["admin_id"] == ids["ADMIN"]
        assert history[0]["reason"] == "TEST audit"

    assert seller.get("/auth/me").json()["approval_required"] is False
    assert seller.get("/auth/onboarding").json()["status"] == "APPROVED"
    for path in ("/seller/shop", "/seller/products", "/seller/categories"):
        assert seller.get(path).status_code == 200
    for path in ("/drivers/me", "/drivers/jobs", "/drivers/jobs?history=true", "/drivers/earnings"):
        assert driver.get(path).status_code == 200
    assert admin.post(f"/admin/onboarding/{ids['DRIVER']}/decision", json={"status": "LOCKED",
                         "reason": "TEST only", "expected_status": "APPROVED"}).status_code == 200
    assert driver.get("/auth/me").status_code == 401
    with sessions() as db:
        decisions = db.scalars(select(OnboardingDecision).order_by(OnboardingDecision.id)).all()
        assert [event.previous_status for event in decisions] == ["PENDING", "PENDING", "APPROVED"]


def test_catalog_admin_and_batch_stock(commercial):
    app, sessions, ids = commercial
    with sessions.begin() as db:
        db.get(User, ids["SELLER"]).status = "ACTIVE"
        seller_id = db.scalar(select(Seller.id).where(Seller.user_id == ids["SELLER"]))
        shop = Shop(seller_id=seller_id, name="TEST Shop", status="ACTIVE")
        db.add(shop)
        db.flush()
        shop_id = shop.id

    admin, seller = login(app, "ADMIN"), login(app, "SELLER")
    path = "/admin/catalog/categories"
    assert admin.get(path).json() == []
    assert seller.post(path, json={"name": "Shared TEST"}).status_code == 403
    response = admin.post(path, json={"name": " Shared TEST ", "description": " Test only "})
    assert response.status_code == 201, response.text
    category = response.json()
    assert category["name"] == "Shared TEST" and category["description"] == "Test only"
    assert admin.post(path, json={"name": "shared test"}).status_code == 409
    assert admin.post(path, json={"name": "  "}).status_code == 422
    assert admin.put(path + "/9999", json={"name": "Other TEST"}).status_code == 404
    assert admin.put(f"{path}/{category['id']}", json={"name": "Renamed TEST"}).status_code == 200
    assert seller.get("/seller/categories").json() == [{"id": category["id"], "name": "Renamed TEST"}]

    with sessions.begin() as db:
        product = Product(shop_id=shop_id, category_id=category["id"], name="TEST Product", base_price=100)
        db.add(product)
        db.flush()
        variant = ProductVariant(product_id=product.id, name="TEST Variant", price=100, stock_quantity=20)
        db.add(variant)
        db.flush()
        db.add_all([
            InventoryBatch(variant_id=variant.id, batch_code="valid", expires_at=date.today() + timedelta(days=5),
                           quantity=3, available_quantity=2),
            InventoryBatch(variant_id=variant.id, batch_code="expired", expires_at=date.today() - timedelta(days=5),
                           quantity=4, available_quantity=4),
        ])
    product_variants = seller.get("/seller/products").json()[0]["variants"]
    assert product_variants[0]["stock_quantity"] == 20
    assert product_variants[0]["sellable_stock_quantity"] == 2



@pytest.mark.parametrize("role", ["CUSTOMER", "SELLER", "DRIVER"])
def test_public_commercial_email_onboarding_outside_owner_list(commercial, monkeypatch, role):
    app, sessions, _ = commercial
    monkeypatch.setattr(settings, "commercial_data_mode", "LIVE")
    monkeypatch.setattr(settings, "commercial_owner_pilot_only", True)
    monkeypatch.setattr(settings, "commercial_owner_signup_roles", {})
    monkeypatch.setattr(settings, "commercial_public_email_signup_enabled", True)
    monkeypatch.setattr(settings, "public_registration_enabled", True)
    monkeypatch.setattr(settings, "commercial_terms_version", "public-registration-2026-11-v1")
    if sessions.kw["bind"].dialect.name == "sqlite":
        # PostgreSQL test retains the real advisory lock.
        monkeypatch.setattr(onboarding, "lock_email", lambda *_args: None)
    monkeypatch.setattr(onboarding, "limit_otp_delivery", lambda *_args: None)
    sent = {}
    monkeypatch.setattr(onboarding, "send_otp_email", lambda email, code, purpose: sent.update({email: code}))
    client = TestClient(app, base_url="https://pilot.example.org")
    email = "new-public@example.org"
    password = "publicFixture-123"
    profile = {
        "SELLER": {"phone": "0902223334", "business_name": "TEST New Shop", "shop_address": "TEST address"},
        "DRIVER": {"phone": "0902223335", "vehicle_type": "MOTORBIKE", "vehicle_number": "TEST-123",
                   "service_area": "TEST area"},
    }.get(role, {})
    payload = dict(email=email, full_name="TEST New Account", role=role, password=password,
                   confirm_password=password, accept_terms=True, terms_version=settings.commercial_terms_version, **profile)
    assert client.post("/auth/register", json={**payload, "role": "ADMIN"}).status_code == 422
    assert client.post("/auth/register", json={**payload, "terms_version": "old"}).status_code == 422
    assert not sent
    registered = client.post("/auth/register", json=payload)
    assert registered.status_code == 202
    verification = dict(email=email, code=sent[email], password=password)
    verified = client.post("/auth/verify-email", json=verification)
    assert verified.status_code == 200, verified.text
    assert verified.json()["approval_required"] == (role != "CUSTOMER")
    assert client.post("/auth/verify-email", json=verification).status_code == 400
    duplicate = client.post("/auth/register", json=payload)
    assert duplicate.status_code == 202 and duplicate.json() == registered.json()
    assert sent[email] == verification["code"]
    with sessions() as db:
        user = db.scalar(select(User).where(User.email == email))
        assert user.role == role
        assert user.status == ("ACTIVE" if role == "CUSTOMER" else "PENDING_REVIEW")
        record = db.get(Onboarding, user.id)
        assert record.status == ("APPROVED" if role == "CUSTOMER" else "PENDING")
        assert record.terms_version == settings.commercial_terms_version


def test_public_otp_retries_expire_and_cannot_cross_terms_versions(commercial, monkeypatch):
    app, sessions, _ = commercial
    monkeypatch.setattr(settings, "public_registration_enabled", True)
    monkeypatch.setattr(settings, "commercial_public_email_signup_enabled", True)
    monkeypatch.setattr(settings, "commercial_terms_version", "public-registration-2026-11-v1")
    if sessions.kw["bind"].dialect.name == "sqlite":
        monkeypatch.setattr(onboarding, "lock_email", lambda *_args: None)
    monkeypatch.setattr(onboarding, "limit_otp_delivery", lambda *_args: None)
    deliveries = []
    monkeypatch.setattr(onboarding, "send_otp_email", lambda _, code, __: deliveries.append(code))
    initial = onboarding.now()
    at = [initial]
    monkeypatch.setattr(onboarding, "now", lambda: at[0])
    http = TestClient(app, base_url="https://pilot.example.org")
    email = "public-otp@example.org"
    password = "fixture-long-password1"
    assert http.post("/auth/register", json={
        "email": email, "password": password, "confirm_password": password, "full_name": "OTP Fixture",
        "role": "CUSTOMER", "accept_terms": True, "terms_version": settings.commercial_terms_version,
    }).status_code == 202
    resend = {"email": email, "password": password}
    assert http.post("/auth/resend-verification", json=resend).status_code == 429
    first = deliveries[-1]
    wrong = "000000" if first != "000000" else "000001"
    for _ in range(5):
        assert http.post("/auth/verify-email", json={**resend, "code": wrong}).status_code == 400
    assert http.post("/auth/verify-email", json={**resend, "code": first}).status_code == 429
    at[0] += timedelta(seconds=settings.otp_resend_seconds + 1)
    assert http.post("/auth/resend-verification", json={**resend, "password": "incorrect-password"}).status_code == 200
    assert deliveries == [first]
    assert http.post("/auth/resend-verification", json=resend).status_code == 200
    second = deliveries[-1]
    assert second != first
    assert http.post("/auth/verify-email", json={**resend, "code": first}).status_code == 400
    at[0] += timedelta(minutes=settings.otp_expire_minutes, seconds=1)
    assert http.post("/auth/verify-email", json={**resend, "code": second}).status_code == 400
    assert http.post("/auth/resend-verification", json=resend).status_code == 200
    third = deliveries[-1]
    monkeypatch.setattr(settings, "commercial_terms_version", "owner-pilot-2026-11-v1")
    assert http.post("/auth/verify-email", json={**resend, "code": third}).status_code == 400
    assert http.post("/auth/resend-verification", json=resend).status_code == 200
    assert len(deliveries) == 3
    monkeypatch.setattr(settings, "commercial_terms_version", "public-registration-2026-11-v1")
    assert http.post("/auth/verify-email", json={**resend, "code": third}).status_code == 200
    assert http.post("/auth/verify-email", json={**resend, "code": third}).status_code == 400
    with sessions() as db:
        assert len(db.scalars(select(EmailOtp).where(EmailOtp.email == email)).all()) == 3
        assert len(db.scalars(select(User).where(User.email == email)).all()) == 1


def test_public_google_customer_signup_works_when_pilot_gated_and_prevents_duplicates(commercial, monkeypatch):
    from types import SimpleNamespace
    _, sessions, _ = commercial
    monkeypatch.setattr(settings, "commercial_data_mode", "LIVE")
    monkeypatch.setattr(settings, "commercial_owner_pilot_only", True)
    monkeypatch.setattr(settings, "commercial_owner_signup_roles", {})
    monkeypatch.setattr(settings, "social_google_public_signup_enabled", True)
    monkeypatch.setattr(settings, "commercial_terms_version", "public-registration-2026-11-v1")
    if sessions.kw["bind"].dialect.name == "sqlite":
        monkeypatch.setattr(social_auth, "lock_email", lambda *_args: None)

    profile = SimpleNamespace(
        subject="google-public-sub-1",
        email="PublicBuyer@gmail.com",
        email_verified=True,
        hosted_domain="",
        name="Public Google Buyer",
    )
    with sessions() as db:
        with pytest.raises(social_auth.Rejected) as missing_terms:
            social_auth.create_google_customer(db, profile, None)
        assert missing_terms.value.reason == "signup_unavailable"

        created = social_auth.create_google_customer(db, profile, "public-registration-2026-11-v1")
        db.commit()
        assert created.role == "CUSTOMER" and created.status == "ACTIVE"
        assert created.email == "publicbuyer@gmail.com"
        assert db.scalar(select(Cart.id).where(Cart.user_id == created.id)) is not None
        assert db.get(Onboarding, created.id).status == "APPROVED"

        duplicate_profile = SimpleNamespace(
            subject="google-public-sub-2",
            email="PublicBuyer@gmail.com",
            email_verified=True,
            hosted_domain="",
            name="Duplicate Attempt",
        )
        with pytest.raises(social_auth.Rejected) as dup:
            social_auth.create_google_customer(db, duplicate_profile, "public-registration-2026-11-v1")
        assert dup.value.reason == "link_required"
