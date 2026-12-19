"""Order creation, quote and SQL reconciliation on the isolated carrier fixture."""

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.models import Cart, CartItem, Order, Payment, ProductVariant, Voucher, VoucherRedemption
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

@pytest.mark.parametrize(('amount', 'expected_error'), [
    (999, 'CHECKOUT_MINIMUM_PAYABLE'),
    (1000, 'PAYOS_PILOT_EXACT_AMOUNT_REQUIRED'),
    (1999, 'PAYOS_PILOT_EXACT_AMOUNT_REQUIRED'),
    (2000, None),
    (2001, 'PAYOS_PILOT_EXACT_AMOUNT_REQUIRED'),
])
def test_fixed_payos_pilot_keeps_authoritative_amount_at_checkout(minimum_schema, monkeypatch, amount, expected_error):
    from app.api import payos_routes
    from test_external_shipping_tariffs import body
    from test_payos_checkout import LINK, create_response, signed
    from app.services.payos import PayOSCheckout

    client, sessions, _, actor, base = minimum_schema
    for name in ('payos_verified_min_order_vnd', 'commercial_payos_max_order_vnd',
                 'commercial_pilot_total_vnd', 'commercial_pilot_customer_daily_vnd'):
        monkeypatch.setattr(settings, name, 2000)
    actor[0] = 3
    tariff = client.post('/seller/shops/1/external-tariffs', json=body(carrier='GHN', base_fee_vnd=1, step_fee_vnd=0))
    assert tariff.status_code == 200, tariff.text
    actor[0] = 2
    with sessions.begin() as db:
        db.get(ProductVariant, 1).price = amount - 1
    request = base | {'external_tariffs': {'1': tariff.json()['id']}}
    quote = client.post('/orders/external/quote', json=request)
    if expected_error:
        if amount < 1000:
            assert quote.status_code == 409, quote.text
            assert quote.json()['detail']['message'] == expected_error
        else:
            assert quote.status_code == 200, quote.text
            preview = quote.json()
            assert Decimal(preview['total_amount']) == amount
            assert preview['pilot_amount_required_vnd'] == 2000 and preview['delivery_quote_token'] is None
        bypass = client.post('/orders/checkout', json=request | {'expected_total':2000, 'delivery_quote_token':'x' * 100},
                             headers={'Idempotency-Key':uuid4().hex})
        assert bypass.status_code == 409, bypass.text
        assert bypass.json()['detail']['message'] == expected_error
        with sessions() as db:
            assert db.scalar(select(func.count()).select_from(Order)) == db.scalar(select(func.count()).select_from(Payment)) == 0
            assert db.get(ProductVariant, 1).stock_quantity == 20
        return

    assert quote.status_code == 200, quote.text
    quoted = quote.json()
    assert (Decimal(quoted['total_amount']), quoted['minimum_payable_vnd']) == (2000, 2000)
    request = request | {'expected_total':2000, 'delivery_quote_token':quoted['delivery_quote_token']}
    headers = {'Idempotency-Key':uuid4().hex}
    created = client.post('/orders/checkout', json=request, headers=headers)
    assert created.status_code == 201, created.text
    oid = created.json()['id']
    response = client.post('/orders/checkout', json=request, headers=headers)
    assert response.status_code in (200, 201) and response.json()['id'] == oid

    signing_key = uuid4().hex
    calls = []

    def transport(method, path, data, headers):
        assert method == 'POST'
        calls.append(data)
        assert data['amount'] == 2000
        return create_response(signing_key, data)

    client.app.include_router(payos_routes.router)
    monkeypatch.setattr(payos_routes, 'checkout_available', lambda db, uid: uid == 2)
    monkeypatch.setattr(payos_routes, 'reconciliation_available', lambda: True)
    monkeypatch.setattr(payos_routes, 'gateway', lambda *_: PayOSCheckout(
        'fixture', 'fixture', signing_key, f'https://frontend.example.com/orders/{oid}/payment', transport))
    path = f'/orders/{oid}/payments/payos'
    with monkeypatch.context() as changed:
        changed.setattr(settings, 'payos_verified_min_order_vnd', 2001)
        changed.setattr(settings, 'commercial_payos_max_order_vnd', 2001)
        projection = client.get(path).json()
        assert projection['pilot_amount_required_vnd'] == 2001 and not projection['can_create']
        assert projection['checkout_url'] is None and projection['qr_payload'] is None
        rejected = client.post(path)
        assert rejected.status_code == 409
        assert rejected.json()['detail']['message'] == 'PAYOS_PILOT_EXACT_AMOUNT_REQUIRED'
        assert calls == []
    assert client.post(path).status_code == 200
    assert client.post(path).status_code == 200
    assert len(calls) == 1
    with monkeypatch.context() as changed:
        changed.setattr(settings, 'payos_verified_min_order_vnd', 2001)
        changed.setattr(settings, 'commercial_payos_max_order_vnd', 2001)
        projection = client.get(path).json()
        assert projection['requires_review'] and projection['status'] == 'PENDING'
        assert not projection['can_create'] and projection['checkout_url'] is None
        assert projection['qr_payload'] is None
    notice = signed(signing_key, dict(orderCode=calls[0]['orderCode'], amount=2000, currency='VND',
                                     paymentLinkId=LINK, code='00', reference='TEST-FIXED-PILOT-2000'))
    for _ in range(2):
        assert client.post('/payments/payos/webhook', json=notice).status_code == 204
    with sessions() as db:
        order = db.scalars(select(Order)).one()
        assert (order.id, order.total_amount, order.payment.amount, order.payment.method, order.payment.status) == (
            oid, 2000, 2000, 'PAYOS', 'PAID')
        assert db.scalar(select(func.count()).select_from(Payment)) == 1
        assert db.execute(text('SELECT amount_vnd, provider_link_id FROM external_payment_attempts')).all() == [(2000, LINK)]
        assert db.execute(text('SELECT amount_vnd, disposition FROM external_payment_receipts')).all() == [(2000, 'APPLIED')]
    with sessions.begin() as db:
        cart = db.scalar(select(Cart).where(Cart.user_id == 2))
        db.add(CartItem(cart_id=cart.id, product_id=1, variant_id=1, quantity=1))
    quote_request = {key: value for key, value in request.items() if key not in {'delivery_quote_token', 'expected_total'}}
    second_quote = client.post('/orders/external/quote', json=quote_request)
    assert second_quote.status_code == 200, second_quote.text
    blocked = client.post('/orders/checkout', json=request | {'delivery_quote_token':second_quote.json()['delivery_quote_token']},
                          headers={'Idempotency-Key':uuid4().hex})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()['detail'] == 'COMMERCIAL_PILOT_EXPOSURE_LIMIT'
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 1
        assert db.scalar(select(func.count()).select_from(Payment)) == 1
        assert db.scalar(select(func.count()).select_from(CartItem)) == 1


def test_fixed_payos_pilot_preserves_discount_pricing():
    from app.api import routes
    from app.services import minimum_order_payable as minimum

    with pytest.MonkeyPatch.context() as patch:
        for name, value in {
            'app_env':'commercial_live', 'commercial_public_payos_enabled':False,
            'payos_verified_min_order_vnd':2000, 'commercial_payos_max_order_vnd':2000,
        }.items():
            patch.setattr(settings, name, value)
        discount = minimum.limit_goods_discount(2500, 0, 501, minimum.voucher_minimum_for('PAYOS'))
        assert discount == 501
        with pytest.raises(HTTPException) as conflict:
            routes._checkout_total(Decimal(2500), Decimal(0), Decimal(discount), payment_method='PAYOS')
        assert conflict.value.detail['message'] == 'PAYOS_PILOT_EXACT_AMOUNT_REQUIRED'
        assert routes._checkout_total(Decimal(2500), Decimal(0), Decimal(discount), payment_method='COD') == 1999
        assert routes._checkout_total(Decimal(2500), Decimal(0), Decimal(500), payment_method='PAYOS') == 2000
