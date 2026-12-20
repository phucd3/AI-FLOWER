"""Tests for BL-312 TEST-only isolated payOS pilot guard and SKU allowlist."""

from decimal import Decimal
import pytest
from fastapi import HTTPException

from app.config import Settings
from app.services.payos import PayOSUnavailable
from app.services import payos_orders


def _base_commercial_env(**overrides):
    data = dict(
        app_env="commercial_live",
        commercial_data_mode="TEST",
        commercial_operational_guard_enabled=True,
        commercial_cod_checkout_enabled=True,
        commercial_cod_new_orders_from="2026-12-19T00:00:00Z",
        commercial_cod_after_order_id=10,
        commercial_checkout_enabled=True,
        commercial_pilot_customer_ids=[2],
        commercial_pilot_total_vnd=2000,
        commercial_pilot_customer_daily_vnd=2000,
        commercial_proxy_secret="AbCdEfGh12345678IjKlMnOp90123456",
        database_url="postgresql+psycopg://flower_commercial_api:pw@pgvector.railway.internal/ai_flower_commercial",
        media_root="/srv/ai-flower-commercial-media",
        cors_frontend_origins="https://pilot.flower.test",
        jwt_secret="test-jwt-secret-0123456789abcdef0123456789",
        jwt_expire_minutes=30,
        delivery_otp_secret="test-otp-secret-0123456789abcdef0123456789",
        delivery_otp_legacy_secret="test-legacy-otp-0123456789abcdef0123456789",
        road_distance_provider="vietmap",
        vietmap_api_key="test-vietmap-key",
        delivery_calendar_enabled=True,
        seller_finance_enabled=True,
        financial_reconciliation_enabled=True,
        payos_enabled=True,
        payos_reconciliation_enabled=True,
        payos_client_id="test-client",
        payos_api_key="test-api-key",
        payos_checksum_key="test-checksum-key",
        payos_frontend_origin="https://pilot.flower.test",
        payos_pilot_customer_ids=[2],
        payos_pilot_sku_ids=[101],
        payos_verified_min_order_vnd=2000,
        commercial_payos_max_order_vnd=2000,
        payos_isolated_pilot_test_enabled=True,
    )
    data.update(overrides)
    return data


def test_bl312_allows_isolated_pilot_on_test_with_operational_guard_on():
    cfg = Settings(_env_file=None, **_base_commercial_env())
    assert cfg.commercial_operational_guard_enabled is True
    assert cfg.payos_enabled is True
    assert cfg.payos_reconciliation_enabled is True
    assert cfg.commercial_public_payos_enabled is False
    assert cfg.payos_payout_enabled is False
    assert cfg.commercial_payos_wallet_funding_enabled is False
    assert cfg.commercial_payos_seller_funding_enabled is False
    assert cfg.payos_verified_min_order_vnd == cfg.commercial_payos_max_order_vnd == 2000


@pytest.mark.parametrize(("overrides", "expected_error"), [
    ({"payos_isolated_pilot_test_enabled": False}, "keeps checkout, provider and wallet financial writes closed"),
    ({"commercial_data_mode": "LIVE"}, "Isolated payOS pilot guard is TEST-only"),
    ({"commercial_public_payos_enabled": True}, "Isolated payOS pilot guard is TEST-only"),
    ({"payos_payout_enabled": True}, "Isolated payOS pilot guard is TEST-only"),
    ({"commercial_payos_wallet_funding_enabled": True}, "Isolated payOS pilot guard is TEST-only"),
    ({"commercial_payos_seller_funding_enabled": True}, "Isolated payOS pilot guard is TEST-only"),
    ({"payos_verified_min_order_vnd": 1000}, "Isolated payOS pilot guard is TEST-only"),
    ({"commercial_payos_max_order_vnd": 2001}, "Isolated payOS pilot guard is TEST-only"),
    ({"payos_pilot_sku_ids": []}, "Isolated payOS pilot guard is TEST-only"),
    ({"commercial_cod_after_order_id": None}, "Guarded COD requires Commercial, checkout, UTC cohort, watermark and reconciliation guards"),
    ({"payos_pilot_sku_ids": [0]}, "payOS pilot SKU allowlist must contain positive variant IDs"),
])
def test_bl312_rejects_unsafe_pilot_guard_combinations(overrides, expected_error):
    with pytest.raises(ValueError, match=expected_error):
        Settings(_env_file=None, **_base_commercial_env(**overrides))


def test_bl312_sku_allowlist_guard(monkeypatch):
    monkeypatch.setattr(payos_orders.settings, "payos_pilot_sku_ids", [101, 102])
    assert payos_orders.pilot_sku_allowed([101]) is True
    assert payos_orders.pilot_sku_allowed([101, 102]) is True
    assert payos_orders.pilot_sku_allowed([101, 999]) is False
    assert payos_orders.pilot_sku_allowed([]) is False
    with pytest.raises(HTTPException) as exc:
        payos_orders.require_pilot_skus([999])
    assert exc.value.status_code == 409
    assert exc.value.detail == "PAYOS_PILOT_SKU_NOT_ALLOWED"


def test_bl312_runtime_does_not_use_the_real_provider(monkeypatch):
    monkeypatch.setattr(payos_orders.settings, 'payos_isolated_pilot_test_enabled', True)
    assert payos_orders.reconciliation_available() is False
    with pytest.raises(PayOSUnavailable):
        payos_orders.gateway(77)


def test_bl312_production_write_policy_keeps_non_pilot_closed(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.production_policy import ProductionWritePolicy

    app = FastAPI()
    app.add_middleware(ProductionWritePolicy)

    @app.post("/api/v1/orders/{order_id}/payments/payos")
    def _create_link(order_id: int):
        return {"ok": True, "order_id": order_id}

    @app.post("/api/v1/payments/payos/webhook")
    def _webhook():
        return {"ok": True}

    @app.post("/api/v1/wallet/topup")
    def _wallet():
        return {"ok": True}

    @app.post("/api/v1/admin/payouts/run")
    def _payout():
        return {"ok": True}

    monkeypatch.setattr(payos_orders.settings, "app_env", "commercial_live")
    monkeypatch.setattr(payos_orders.settings, "commercial_data_mode", "TEST")
    monkeypatch.setattr(payos_orders.settings, "commercial_operational_guard_enabled", True)
    monkeypatch.setattr(payos_orders.settings, "payos_isolated_pilot_test_enabled", True)
    monkeypatch.setattr(payos_orders.settings, "recovery_mode", False)
    monkeypatch.setattr(payos_orders.settings, "commercial_demo_read_only", False)
    monkeypatch.setattr(payos_orders.settings, "commercial_cod_checkout_enabled", False)
    cfg = Settings(_env_file=None, **_base_commercial_env())
    for name in (
        "commercial_checkout_enabled", "payos_enabled", "payos_reconciliation_enabled",
        "commercial_public_payos_enabled", "payos_payout_enabled",
        "commercial_payos_wallet_funding_enabled", "commercial_payos_seller_funding_enabled",
        "payos_verified_min_order_vnd", "commercial_payos_max_order_vnd",
        "commercial_cod_after_order_id", "payos_pilot_customer_ids", "payos_pilot_sku_ids",
    ):
        monkeypatch.setattr(payos_orders.settings, name, getattr(cfg, name))
    monkeypatch.setattr(payos_orders, "isolated_pilot_order_id_allowed", lambda db, oid: oid == 77)

    client = TestClient(app)
    assert client.post("/api/v1/orders/77/payments/payos").status_code == 200
    assert client.post("/api/v1/orders/78/payments/payos").status_code == 403
    assert client.post("/api/v1/payments/payos/webhook").status_code == 200
    assert client.post("/api/v1/wallet/topup").status_code == 403
    assert client.post("/api/v1/admin/payouts/run").status_code == 403

    # Also verify webhook returns 503 when isolated pilot is disabled under operational_guard
    monkeypatch.setattr(payos_orders.settings, "payos_isolated_pilot_test_enabled", False)
    assert client.post("/api/v1/payments/payos/webhook").status_code == 503
