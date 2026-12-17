"""Order creation, quote and SQL reconciliation on the isolated carrier fixture."""

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.models import CartItem, Order, Payment, ProductVariant, Voucher, VoucherRedemption
from app.services.minimum_order_payable import snapshot, verify_schema_ready
from test_catalog_verified_sales_search import catalog
from test_external_checkout import checkout, quote_and_checkout
from test_external_refund_postgres import funded_checkout
from test_external_finance import carrier_finance
from test_external_claims import claims
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle
from test_external_shipping_tariffs import freight
from test_marketplace_postgres_migrations import script


@pytest.fixture
def minimum_schema(checkout):
    _, sessions, _, _, _ = checkout
    with sessions.begin() as db:
        script(db, "20261203_commercial_voucher_terms.up.sql")
        db.execute(text("ALTER TABLE commercial_voucher_terms ADD COLUMN policy_enabled boolean"))
        script(db, "20261217_z_minimum_order_payable.up.sql")
    try:
        yield checkout
    finally:
        # Only the verified disposable fixture is cleared between tests.
        with sessions.begin() as db:
            db.execute(text("DROP TRIGGER commercial_order_minimum_payable_insert ON commercial_order_origin"))
            db.execute(text("DROP TABLE commercial_order_minimum_payable, commercial_voucher_terms"))
            db.execute(text("DROP FUNCTION verify_commercial_order_minimum_payable(), preserve_commercial_order_minimum_payable()"))


def test_payos_method_floor_rejects_quote_and_write_without_side_effects(minimum_schema, monkeypatch):
    client, sessions, _, actor, base = minimum_schema
    actor[0] = 2
    quoted = client.post("/orders/external/quote", json=base)
    assert quoted.status_code == 200, quoted.text
    old_quote = quoted.json()
    assert Decimal(old_quote["total_amount"]) == 460_000
    monkeypatch.setattr(settings, "payos_verified_min_order_vnd", 460_001)
    rejected_quote = client.post("/orders/external/quote", json=base)
    assert rejected_quote.status_code == 409
    assert rejected_quote.json()["detail"]["minimum_payable_vnd"] == 460_001
    rejected_order = client.post("/orders/checkout", json=base | {
        "delivery_quote_token": old_quote["delivery_quote_token"], "expected_total": 900_000,
    }, headers={"Idempotency-Key": uuid4().hex})
    assert rejected_order.status_code == 409
    assert rejected_order.json()["detail"]["message"] == "CHECKOUT_MINIMUM_PAYABLE"
    with sessions() as db:
        for model in (Order, Payment):
            assert db.scalar(select(func.count()).select_from(model)) == 0
        assert db.scalar(select(func.count()).select_from(CartItem)) == 1
        assert db.get(ProductVariant, 1).stock_quantity == 20
        assert db.scalar(text("SELECT count(*) FROM commercial_order_minimum_payable")) == 0


def test_payos_exact_floor_binds_snapshot_to_order_and_payment_on_retry(minimum_schema, monkeypatch):
    client, sessions, _, _, _ = minimum_schema
    monkeypatch.setattr(settings, "payos_verified_min_order_vnd", 460_000)
    order, payload, key, quote = quote_and_checkout(minimum_schema)
    assert quote["minimum_payable_vnd"] == 460_000
    assert Decimal(order["total_amount"]) == 460_000
    replay = client.post("/orders/checkout", json=payload, headers={"Idempotency-Key": key})
    assert replay.status_code in (200, 201) and replay.json()["id"] == order["id"]
    with sessions() as db:
        row = db.execute(text("""
            SELECT policy.minimum_vnd, policy.payable_vnd, policy.policy_version,
                   payment.amount, payment.status, policy.net_freight_vnd
            FROM commercial_order_minimum_payable policy JOIN payments payment USING (order_id)
        """)).one()
        assert tuple(row) == (460_000, 460_000, "COMMERCIAL_MIN_PAYABLE_V1", 460_000, "PENDING", 60_000)
        assert db.get(ProductVariant, 1).stock_quantity == 19
        with pytest.raises(IntegrityError, match="immutable"):
            db.execute(text("UPDATE commercial_order_minimum_payable SET minimum_vnd = 1000"))
        db.rollback()


def test_runtime_role_cannot_skip_missing_policy_snapshot(checkout):
    _, sessions, _, _, _ = checkout
    with sessions.begin() as db:
        db.execute(text("SET LOCAL ROLE flower_commercial_api"))
        with pytest.raises(HTTPException, match="CHECKOUT_MINIMUM_PAYABLE_SCHEMA_UNAVAILABLE"):
            snapshot(db, None, "PAYOS", voucher_adjusted=False, goods_discount=0, loyalty_discount=0)


@pytest.mark.parametrize("allow_partial", [False, True])
def test_funded_voucher_uses_actual_discount_at_verified_method_floor(funded_checkout, monkeypatch, allow_partial):
    client, sessions, engine, actor, base = funded_checkout
    monkeypatch.setattr(settings, "payos_verified_min_order_vnd", 860_000)
    actor[0] = 2
    with pytest.raises(RuntimeError, match="requires the minimum payable migration"):
        verify_schema_ready(engine)
    with sessions.begin() as db:
        script(db, "20261217_z_minimum_order_payable.up.sql")
        voucher = db.scalar(select(Voucher).where(Voucher.code == base["voucher_code"]))
        voucher.discount_value = 50_000
        db.execute(text("UPDATE commercial_voucher_terms SET allow_partial_discount=:allowed WHERE voucher_id=:id"),
                   {"allowed": allow_partial, "id": voucher.id})
    verify_schema_ready(engine)
    try:
        if not allow_partial:
            payload = base | {"loyalty_points": 0}
            for route in ("/orders/external/quote", "/orders/checkout"):
                rejected = client.post(route, json=payload, headers={"Idempotency-Key": uuid4().hex})
                assert rejected.status_code == 409
                assert rejected.json()["detail"]["message"] == "CHECKOUT_VOUCHER_MINIMUM_CONFLICT"
            with sessions() as db:
                assert db.scalar(select(func.count()).select_from(Order)) == 0
                assert db.scalar(select(func.count()).select_from(VoucherRedemption)) == 0
                assert db.get(ProductVariant, 1).stock_quantity == 20
        else:
            order, _, _, quote = quote_and_checkout(funded_checkout, loyalty_points=0)
            assert quote["voucher_discount_adjusted"] is True
            assert Decimal(order["total_amount"]) == 860_000
            assert Decimal(order["discount_amount"]) == 40_000
            with sessions() as db:
                assert db.scalar(select(VoucherRedemption.discount_amount)) == 40_000
                assert db.scalar(text("SELECT sum(platform_vnd) FROM commercial_voucher_item_funding")) == 40_000
                assert db.execute(text("""
                    SELECT payable_vnd, goods_discount_vnd, voucher_adjusted FROM commercial_order_minimum_payable
                """)).one() == (860_000, 40_000, True)
    finally:
        with sessions.begin() as db:
            db.execute(text("DROP TRIGGER commercial_order_minimum_payable_insert ON commercial_order_origin"))
            db.execute(text("DROP TABLE commercial_order_minimum_payable"))
            db.execute(text("DROP FUNCTION verify_commercial_order_minimum_payable(), preserve_commercial_order_minimum_payable()"))
