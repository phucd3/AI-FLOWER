from decimal import Decimal
import os
import subprocess
from secrets import token_hex
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError
from sqlalchemy import create_engine, text

from app import commercial_runtime
from app.api import routes
from app.config import Settings, settings
from app.main import cors_allowed_origins
from app.services import payos_orders


def commercial_settings(**updates):
    values = dict(
        app_env="commercial_live", database_url="postgresql://flower_commercial_api:fixture@db.railway.internal/ai_flower_commercial",
        jwt_secret=token_hex(32), delivery_otp_secret=token_hex(32), delivery_otp_legacy_secret=token_hex(32),
        media_root=commercial_runtime.MEDIA_PATH, cors_frontend_origins="https://pilot.example.com",
        commercial_proxy_secret=token_hex(24), jwt_expire_minutes=30,
        commercial_pilot_total_vnd=500_000, commercial_pilot_customer_daily_vnd=200_000,
    )
    return Settings(_env_file=None, **{**values, **updates})


@pytest.mark.parametrize("change, message", [
    ({"database_url": "postgresql://flower_academic_api:fixture@db.railway.internal/ai_flower_academic_demo"}, "private PostgreSQL"),
    ({"media_root": "/tmp/media"}, "dedicated media"),
    ({"demo_otp_sink_enabled": True}, "demo OTP"),
    ({"road_distance_provider": "mock"}, "must be disabled or use VIETMAP"),
    ({"commercial_checkout_enabled": True}, "live routing"),
    ({"payos_enabled": True}, "explicit pilot allowlist"),
    ({"public_registration_enabled": True}, "requires Resend"),
])
def test_commercial_settings_fail_closed(change, message):
    with pytest.raises(ValidationError, match=message):
        commercial_settings(**change)


def test_staging_reuse_requires_explicit_private_database_and_media():
    options = {
        "commercial_railway_reuse_staging": True,
        "database_url": "postgresql://flower_commercial_api:fixture@pgvector.railway.internal/ai_flower_commercial",
        "media_root": commercial_runtime.REUSED_MEDIA_PATH,
    }
    assert commercial_settings(**options).commercial_railway_reuse_staging
    with pytest.raises(ValidationError, match="approved private PostgreSQL service"):
        commercial_settings(**{**options, "database_url": options["database_url"].replace("pgvector", "other")})
    with pytest.raises(ValidationError, match="dedicated media"):
        commercial_settings(**{**options, "media_root": commercial_runtime.STAGING_MOUNT})


def test_staging_reuse_pins_environment_and_service_identity(monkeypatch):
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "staging")
    for scope in ("PROJECT", "ENVIRONMENT"):
        value = str(uuid4())
        monkeypatch.setenv(f"RAILWAY_{scope}_ID", value)
        monkeypatch.setenv(f"FLOWER_COMMERCIAL_{scope}_ID", value)
    backend_id, migration_id = str(uuid4()), str(uuid4())
    monkeypatch.setenv("FLOWER_COMMERCIAL_BACKEND_SERVICE_ID", backend_id)
    monkeypatch.setenv("FLOWER_COMMERCIAL_MIGRATION_SERVICE_ID", migration_id)
    monkeypatch.setenv("RAILWAY_SERVICE_NAME", "AI-FLOWER")
    monkeypatch.setenv("RAILWAY_SERVICE_ID", backend_id)
    commercial_runtime.verify_environment(reuse_staging=True)
    with pytest.raises(RuntimeError, match="environment name"):
        commercial_runtime.verify_environment()
    with pytest.raises(RuntimeError, match="service name"):
        commercial_runtime.verify_environment(reuse_staging=True, migration=True)
    monkeypatch.setenv("RAILWAY_SERVICE_NAME", "flower-staging-migration")
    with pytest.raises(RuntimeError, match="service identity"):
        commercial_runtime.verify_environment(reuse_staging=True, migration=True)
    monkeypatch.setenv("RAILWAY_SERVICE_ID", migration_id)
    commercial_runtime.verify_environment(reuse_staging=True, migration=True)


def test_reused_media_requires_real_subdirectory_on_original_mount(monkeypatch, tmp_path):
    mount = tmp_path / "mount"
    media = mount / "delivery_photos" / "commercial-live"
    media.mkdir(parents=True)
    monkeypatch.setattr(commercial_runtime, "STAGING_MOUNT", mount)
    monkeypatch.setattr(commercial_runtime, "REUSED_MEDIA_PATH", media)
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(mount))
    mount_line = f"42 1 8:1 / {mount} rw - ext4 /dev/test rw"
    monkeypatch.setattr(commercial_runtime.Path, "read_text", lambda _: mount_line)
    commercial_runtime.verify_storage(reuse_staging=True)
    monkeypatch.setattr(commercial_runtime.Path, "read_text", lambda _: f"{mount_line}\n43 42 8:1 / {media} rw")
    with pytest.raises(RuntimeError, match="real directory"):
        commercial_runtime.verify_storage(reuse_staging=True)
    monkeypatch.setattr(commercial_runtime.Path, "read_text", lambda _: mount_line)
    media.rmdir()
    sibling = tmp_path / "old-media"
    sibling.mkdir()
    try:
        media.symlink_to(sibling, target_is_directory=True)
    except OSError:
        # Windows commonly disables symbolic links for non-elevated test users.
        # A directory junction exercises the same reparse-point escape path.
        assert os.name == "nt", "symlink creation failed outside Windows"
        result = subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(media), str(sibling)],
                                capture_output=True, text=True, check=False)
        assert result.returncode == 0, f"could not create Windows directory junction: {result.stderr or result.stdout}"
    assert media.resolve() == sibling.resolve()
    with pytest.raises(RuntimeError, match="real directory"):
        commercial_runtime.verify_storage(reuse_staging=True)
    if os.name == "nt":
        os.rmdir(media)
    else:
        media.unlink()


def test_checkout_and_registration_reject_before_accessing_database(monkeypatch):
    config = commercial_settings(commercial_checkout_enabled=True, commercial_pilot_customer_ids={1},
                                 road_distance_provider="vietmap", vietmap_api_key="fixture", delivery_calendar_enabled=True)
    assert config.production and not config.demo_wallet_topup_enabled
    assert cors_allowed_origins(config.app_env, config.frontend_origins) == ["https://pilot.example.com"]
    monkeypatch.setattr(routes, "settings", config)
    with pytest.raises(HTTPException, match="COMMERCIAL_CHECKOUT_UNAVAILABLE"):
        routes.checkout(None, Response(), user=SimpleNamespace(role="CUSTOMER", id=2), db=None)
    with pytest.raises(HTTPException) as error:
        routes.register(None, db=None)
    assert error.value.status_code == 404


def test_commercial_registration_requires_versioned_terms_and_reuses_onboarding(monkeypatch):
    email = {"public_registration_enabled": True, "email_provider": "resend", "email_from": "qa@example.org",
             "resend_api_key": "fixture"}
    with pytest.raises(ValidationError, match="approved versioned terms"):
        commercial_settings(**email)
    config = commercial_settings(**email, commercial_terms_version="owner-pilot-2026-12-v2",
                                 commercial_terms_url="https://pilot.example.com/legal")
    monkeypatch.setattr(routes, "settings", config)
    monkeypatch.setattr(routes.onboarding, "begin_registration", lambda db, payload: "web flow reached")
    assert routes.register(SimpleNamespace(email="user@example.org"), db=None) == "web flow reached"


def test_owner_only_live_and_indexed_order_sources():
    options = dict(commercial_data_mode="LIVE", commercial_checkout_enabled=True, commercial_pilot_customer_ids={1, 2},
                   road_distance_provider="vietmap", vietmap_api_key="fixture", delivery_calendar_enabled=True)
    with pytest.raises(ValidationError, match="confirmed Owner accounts"):
        commercial_settings(commercial_owner_customer_ids={1}, **options)
    assert commercial_settings(commercial_owner_customer_ids={1, 2}, **options).commercial_owner_pilot_only
    assert commercial_runtime.order_origin("LIVE", 1, {1}) == "LIVE_OWNER_PILOT"
    assert commercial_runtime.order_origin("LIVE", 2, {1}) == "LIVE_CUSTOMER"
    assert commercial_runtime.order_origin("TEST", 1, {1}) == "TEST"
    with pytest.raises(ValueError):
        commercial_runtime.order_origin("DEMO", 1, {1})


def test_owner_signup_admits_only_approved_email_and_role_before_otp(monkeypatch):
    options = dict(commercial_data_mode="LIVE", public_registration_enabled=True,
                   email_provider="resend", email_from="verified@example.org", resend_api_key="fixture",
                   commercial_terms_version="owner-pilot-2026-12-v2", commercial_terms_url="https://pilot.example.com/terms")
    with pytest.raises(ValidationError, match="email-to-role"):
        commercial_settings(**options)
    with pytest.raises(ValidationError):
        commercial_settings(**options, commercial_owner_signup_roles={"admin@example.org": "ADMIN"})
    config = commercial_settings(**options, commercial_owner_signup_roles={"OWNER@example.org": "CUSTOMER"})
    monkeypatch.setattr(routes.onboarding, "settings", config)
    assert routes.onboarding.owner_signup_permitted("owner@example.org", "CUSTOMER")
    assert not routes.onboarding.owner_signup_permitted("owner@example.org", "SELLER")
    with pytest.raises(HTTPException) as blocked:
        routes.onboarding.begin_registration(None, SimpleNamespace(email="outsider@example.org", role="CUSTOMER"))
    assert blocked.value.status_code == 403


def test_public_email_signup_does_not_expand_checkout_or_google(monkeypatch):
    options = dict(commercial_data_mode="LIVE", public_registration_enabled=True,
                   commercial_public_email_signup_enabled=True, email_provider="resend",
                   email_from="verified@example.org", resend_api_key="fixture",
                   commercial_terms_version="public-registration-2026-12-v2",
                   commercial_terms_url="https://pilot.example.com/terms")
    config = commercial_settings(**options)
    monkeypatch.setattr(routes.onboarding, "settings", config)
    for role in ("CUSTOMER", "SELLER", "DRIVER"):
        assert routes.onboarding.email_signup_permitted("outsider@example.org", role)
    assert not routes.onboarding.email_signup_permitted("outsider@example.org", "ADMIN")
    assert not routes.onboarding.owner_signup_permitted("outsider@example.org", "CUSTOMER")
    assert config.commercial_owner_pilot_only
    assert not config.commercial_checkout_enabled and not config.payos_enabled
    assert not config.social_google_public_signup_enabled
    assert not routes.onboarding.pending_terms_current(SimpleNamespace(details={"terms_version": "old"}))
    assert routes.onboarding.pending_terms_current(SimpleNamespace(details={"terms_version": config.commercial_terms_version}))
    with pytest.raises(ValidationError, match="public registration terms version"):
        commercial_settings(**{**options, "commercial_terms_version": "owner-pilot-2026-11-v1"})
    with pytest.raises(ValidationError, match="requires Resend"):
        commercial_settings(**{**options, "resend_api_key": ""})
    with pytest.raises(ValidationError, match="capacity reserved"):
        commercial_settings(**options, commercial_public_signup_otp_daily_limit=30,
                            public_registration_otp_daily_limit=30)
    with pytest.raises(ValidationError, match="confirmed Owner accounts"):
        commercial_settings(**options, commercial_checkout_enabled=True, commercial_pilot_customer_ids={2},
                            commercial_owner_customer_ids={1}, road_distance_provider="vietmap",
                            vietmap_api_key="fixture", delivery_calendar_enabled=True)
    config = commercial_settings(**{**options, "public_registration_enabled": False})
    monkeypatch.setattr(routes.onboarding, "settings", config)
    assert not routes.onboarding.email_signup_permitted("outsider@example.org", "CUSTOMER")


def test_payos_pilot_checks_identity_and_amount(monkeypatch):
    config = commercial_settings(commercial_checkout_enabled=True, commercial_pilot_customer_ids={1, 2},
                                 road_distance_provider="vietmap", vietmap_api_key="fixture", delivery_calendar_enabled=True,
                                 payos_enabled=True, payos_reconciliation_enabled=True, payos_pilot_customer_ids=[1],
                                 commercial_payos_max_order_vnd=20000, payos_frontend_origin="https://pilot.example.com",
                                 payos_api_key="fixture", payos_client_id="fixture", payos_checksum_key="fixture")
    monkeypatch.setattr(payos_orders, "settings", config)
    monkeypatch.setattr(payos_orders, "payos_schema_exists", lambda _: True)
    monkeypatch.setattr(payos_orders, "payos_routing_schema_exists", lambda _: True)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "commercial-live")
    for scope in ("PROJECT", "ENVIRONMENT"):
        value = str(uuid4())
        monkeypatch.setenv(f"RAILWAY_{scope}_ID", value)
        monkeypatch.setenv(f"FLOWER_COMMERCIAL_{scope}_ID", value)
    assert payos_orders.checkout_available(None, 1)
    assert not payos_orders.checkout_available(None, 2)
    assert payos_orders.checkout_amount_allowed(Decimal("20000"))
    assert not payos_orders.checkout_amount_allowed(Decimal("20001"))
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "academic-demo")
    assert not payos_orders.reconciliation_available()


def test_public_checkout_and_payos_rollout_are_independent(monkeypatch):
    checkout = dict(commercial_data_mode="LIVE", commercial_checkout_enabled=True,
                    commercial_public_checkout_enabled=True, road_distance_provider="vietmap",
                    vietmap_api_key="fixture", delivery_calendar_enabled=True)
    merchant = dict(payos_enabled=True, payos_reconciliation_enabled=True,
                    commercial_payos_max_order_vnd=20000, payos_frontend_origin="https://pilot.example.com",
                    payos_api_key="fixture", payos_client_id="fixture", payos_checksum_key="fixture")
    with pytest.raises(ValidationError, match="exposure limits"):
        commercial_settings(**checkout, commercial_pilot_total_vnd=None)
    with pytest.raises(ValidationError, match="public checkout"):
        commercial_settings(**merchant, commercial_public_payos_enabled=True)

    customer = SimpleNamespace(role="CUSTOMER", id=73)
    config = commercial_settings(**checkout, **merchant, payos_pilot_customer_ids=[1])
    monkeypatch.setattr(routes, "settings", config)
    monkeypatch.setattr(routes, "_quote_cart", lambda *_: ([], {}))
    monkeypatch.setattr(routes, "_commercial_slots", lambda *_: {"slots": []})
    assert routes.delivery_slots(routes._business_today(), user=customer, db=None)["checkout_allowed"] is True
    with pytest.raises(HTTPException, match="COMMERCIAL_IDEMPOTENCY_KEY_REQUIRED"):
        routes.checkout(None, Response(), user=customer, db=None)

    monkeypatch.setattr(payos_orders, "settings", config)
    monkeypatch.setattr(payos_orders, "reconciliation_available", lambda: True)
    monkeypatch.setattr(payos_orders, "payos_schema_exists", lambda _: True)
    monkeypatch.setattr(payos_orders, "payos_routing_schema_exists", lambda _: True)
    assert payos_orders.checkout_available(None, 1)
    assert not payos_orders.checkout_available(None, customer.id)
    public_payos = commercial_settings(**checkout, **merchant, commercial_public_payos_enabled=True)
    monkeypatch.setattr(payos_orders, "settings", public_payos)
    assert payos_orders.checkout_available(None, customer.id)
    assert not payos_orders.checkout_amount_allowed(Decimal("20001"))
    public_payos.recovery_mode = True
    assert not payos_orders.checkout_available(None, customer.id)


@pytest.mark.parametrize("table, column, value", [("payments", "method", "DEMO"), ("wallet_transactions", "tx_type", "TOPUP")])
def test_restore_of_demo_ledger_blocks_commercial_start(table, column, value):
    with create_engine("sqlite://").begin() as connection:
        connection.execute(text("CREATE TABLE payments (method TEXT)"))
        connection.execute(text("CREATE TABLE wallet_transactions (tx_type TEXT)"))
        commercial_runtime.verify_ledger(connection.engine)
        connection.execute(text(f"INSERT INTO {table} ({column}) VALUES (:value)"), {"value": value})
        with pytest.raises(RuntimeError, match="contains demo payments or wallet top-ups"):
            commercial_runtime.verify_ledger(connection.engine)
def test_authenticated_commercial_ingress_preserves_https_canonical_redirect(monkeypatch):
    from fastapi.testclient import TestClient
    from pydantic import SecretStr
    from app import main

    monkeypatch.setattr(main.settings, "app_env", "commercial_live")
    monkeypatch.setattr(main.settings, "commercial_proxy_secret", SecretStr("fixture-secret"))
    monkeypatch.setattr(main, "limit_request", lambda *_: None)
    client = TestClient(main.app, base_url="http://pilot.example.org")
    headers = {"X-Forwarded-Proto": "https", "X-Academic-Client-IP": "192.0.2.1"}
    assert client.get("/api/v1/products/", headers=headers, follow_redirects=False).status_code == 403

    headers["X-Commercial-Proxy-Key"] = "fixture-secret"
    response = client.get("/api/v1/products/", headers=headers, follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "https://pilot.example.org/api/v1/products"
