"""TEST-only guarded pilot against the real HTTP routes and isolated PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app import database
from app.api import external_shipping, payos_routes, routes
from app.config import settings
from app.models import Cart, CartItem, CheckoutRequest, Order, Payment, ProductVariant, User, WalletTransaction
from app.production_policy import ProductionWritePolicy
from app.services import minimum_order_payable, payos_orders
from app.services.payos import PayOSCheckout
from app.services.payment_providers import PaymentObservation, PaymentStatus
from test_catalog_verified_sales_search import catalog
from test_external_checkout import checkout
from test_external_shipping_tariffs import body, freight
from test_minimum_order_payable_pg import minimum_schema
from test_payos_checkout import LINK, create_response, signed


@pytest.fixture
def guarded_payos(minimum_schema, monkeypatch):
    preparer, sessions, _, actor, request = minimum_schema
    actor[0] = 3
    tariff = preparer.post('/seller/shops/1/external-tariffs', json=body(carrier='GHN', base_fee_vnd=1, step_fee_vnd=0))
    assert tariff.status_code == 200, tariff.text
    with sessions.begin() as db:
        db.get(ProductVariant, 1).price = 1999
        db.execute(text("CREATE TABLE public.commercial_provenance (data_mode TEXT NOT NULL)"))
        db.execute(text("INSERT INTO public.commercial_provenance VALUES ('TEST')"))
        # A prior charged TEST order intentionally exceeds the pilot value.
        old = Order(customer_id=2, subtotal=50000, total_amount=50000, status='CONFIRMED',
                    payment_status='PAID', shipping_address='Fixture Street', recipient_name='Test Customer',
                    recipient_phone='0900000001', requested_delivery_date=datetime.now().date())
        db.add(old)
        db.flush()
        old_id = old.id
        db.add(Payment(order_id=old_id, amount=50000, method='PAYOS', status='PAID'))
        db.execute(text("INSERT INTO commercial_order_origin VALUES (:id, 'TEST', 'TEST', 1)"), {'id': old_id})
        minimum_order_payable.snapshot(db, old, 'PAYOS', voucher_adjusted=False,
                                       goods_discount=0, loyalty_discount=0)
        db.add(User(id=9, full_name='Other Customer', email='other-customer@example.com',
                    password_hash='fixture', role='CUSTOMER'))
    for name, value in dict(
        commercial_operational_guard_enabled=True,
        commercial_cod_checkout_enabled=True,
        commercial_cod_new_orders_from=datetime.now(timezone.utc)-timedelta(days=1),
        commercial_cod_after_order_id=old_id,
        payos_isolated_pilot_test_enabled=True,
        payos_enabled=True,
        payos_reconciliation_enabled=True,
        payos_pilot_customer_ids=[2],
        payos_pilot_sku_ids=[1],
        payos_verified_min_order_vnd=2000,
        commercial_payos_max_order_vnd=2000,
        commercial_pilot_total_vnd=2000,
        commercial_pilot_customer_daily_vnd=2000,
        payos_frontend_origin='https://fixture.example.com',
    ).items():
        monkeypatch.setattr(settings, name, value)
    # The router, middleware and database guard run unchanged. The namespace
    # has no provider route. Availability supplies only the fixture boundary.
    monkeypatch.setattr(payos_orders, 'reconciliation_available', lambda: True)
    monkeypatch.setattr(payos_orders, 'payos_routing_schema_exists', lambda db: True)
    monkeypatch.setattr(payos_routes, 'reconciliation_available', lambda: True)
    monkeypatch.setattr(routes, 'payos_checkout_available', payos_orders.checkout_available)
    monkeypatch.setattr(database, 'SessionLocal', sessions)
    app = FastAPI()
    app.add_middleware(ProductionWritePolicy)
    app.include_router(routes.router, prefix='/api/v1')
    app.include_router(external_shipping.router, prefix='/api/v1')
    signing_key, calls = uuid4().hex, []

    def transport(method, path, data, headers):
        assert method == 'POST' and data['amount'] == 2000
        calls.append(data)
        return create_response(signing_key, data)

    monkeypatch.setattr(payos_routes, 'gateway', lambda *_: PayOSCheckout(
        'fixture', 'fixture', signing_key, 'https://fixture.example.com/orders/1/payment', transport))
    def client_for(user_id=2):
        from app.auth import ACADEMIC_SESSION, create_token
        with sessions() as db:
            token = create_token(db.get(User, user_id))
        return TestClient(app, base_url='https://fixture.example.com/api/v1/',
                          cookies={ACADEMIC_SESSION: token})
    try:
        yield client_for, sessions, request | {'external_tariffs': {'1': tariff.json()['id']}}, old_id, signing_key, calls
    finally:
        monkeypatch.setattr(settings, 'commercial_operational_guard_enabled', False)
        with sessions.begin() as db:
            db.execute(text("DROP TABLE public.commercial_provenance"))


def create(client, payload, key=None):
    return client.post('orders/checkout', json=payload, headers={'Idempotency-Key': key or uuid4().hex})


def quote(client, request):
    response = client.post('orders/external/quote', json=request)
    assert response.status_code == 200, response.text
    assert response.json()['total_amount'] in (2000, '2000')
    return request | {'expected_total': 2000, 'delivery_quote_token': response.json()['delivery_quote_token']}


def verify_one(sessions, order_id, old_id, payment_status):
    with sessions() as db:
        order = db.get(Order, order_id)
        assert order.id > old_id and order.total_amount == order.payment.amount == 2000
        assert order.payment.method == 'PAYOS' and order.payment.status == payment_status
        assert db.get(Order, old_id).payment.amount == 50000
        assert db.get(Order, old_id).payment.status == 'PAID'
        assert db.scalar(select(func.count()).select_from(Order)) == 2
        assert db.scalar(select(func.count()).select_from(Payment)) == 2
        assert db.scalar(select(func.count()).select_from(CheckoutRequest)) == 1
        assert db.scalar(select(func.count()).select_from(WalletTransaction)) == 0


def test_guarded_pilot_parallel_checkout_and_lost_response(guarded_payos, monkeypatch):
    client_for, sessions, request, old_id, signing_key, calls = guarded_payos
    client = client_for()
    stranger = client_for(9)
    assert stranger.post('orders/checkout', json=request).status_code == 403
    assert client.post('wallet/fundings', json={}).status_code == 403
    assert client.post('admin/payouts/run', json={}).status_code == 403
    assert client.post(f'orders/{old_id}/payments/payos').status_code == 403
    with monkeypatch.context() as negative:
        negative.setattr(settings, 'payos_pilot_sku_ids', [3])
        assert client.post('orders/external/quote', json=request).json()['detail'] == 'PAYOS_PILOT_SKU_NOT_ALLOWED'
    payload = quote(client, request)
    keys = [uuid4().hex, uuid4().hex]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda key: create(client_for(), payload, key), keys))
    assert sorted(response.status_code for response in responses) == [201, 409], [r.text for r in responses]
    winner = next(i for i, response in enumerate(responses) if response.status_code == 201)
    oid = responses[winner].json()['id']
    recovered = client.get('orders/checkout/recovery', headers={'Idempotency-Key': keys[winner]})
    assert recovered.json() == {'order_id': oid, 'payment_method': 'PAYOS'}
    replay = create(client, payload, keys[winner])
    assert replay.status_code == 200 and replay.json()['id'] == oid
    path = f'orders/{oid}/payments/payos'
    assert client.get(path).status_code == 200
    assert client.post(path).status_code == 200
    assert client.post(path).status_code == 200
    assert len(calls) == 1
    assert client.post(f'orders/{oid}/cancel').status_code == 409
    notice = signed(signing_key, dict(orderCode=calls[0]['orderCode'], amount=2000, currency='VND',
                                    paymentLinkId=LINK, code='00', reference='TEST-BL312-PAID'))
    for _ in range(2):
        assert client.post('payments/payos/webhook', json=notice).status_code == 204
    verify_one(sessions, oid, old_id, 'PAID')
    with sessions() as db:
        assert db.execute(text('SELECT amount_vnd, disposition FROM external_payment_receipts')).all() == [(2000, 'APPLIED')]
    assert settings.commercial_operational_guard_enabled


@pytest.mark.parametrize('outcome', ['cancel-before-link', 'late-capture', 'wrong-amount', 'expiry'])
def test_guarded_pilot_does_not_reissue_slot(guarded_payos, outcome):
    client_for, sessions, request, old_id, signing_key, calls = guarded_payos
    client = client_for()
    payload = quote(client, request)
    created = create(client, payload)
    assert created.status_code == 201, created.text
    oid = created.json()['id']
    expected = 'CANCELLED'
    if outcome == 'cancel-before-link':
        assert client.post(f'orders/{oid}/cancel').status_code == 200
        assert client.post(f'orders/{oid}/payments/payos').status_code == 409
        assert calls == []
    else:
        assert client.post(f'orders/{oid}/payments/payos').status_code == 200
        if outcome == 'wrong-amount':
            amount = 1999
            expected = 'PENDING'
        else:
            # The provider later verifies expiry with zero captured funds.
            amount = 2000
            with sessions.begin() as db:
                from app.services.payment_attempts import payos_attempt
                order = payos_orders.lock_order(db, oid)
                attempt = payos_attempt(db, oid, lock=True)
                payos_orders.apply_observation(db, order, attempt, PaymentObservation(PaymentStatus.EXPIRED))
        if outcome != 'expiry':
            notice = signed(signing_key, dict(orderCode=calls[0]['orderCode'], amount=amount, currency='VND',
                                             paymentLinkId=LINK, code='00', reference='TEST-BL312-REVIEW'))
            assert client.post('payments/payos/webhook', json=notice).status_code == 204
            with sessions() as db:
                assert db.execute(text('SELECT amount_vnd, disposition FROM external_payment_receipts')).all() == [(amount, 'REVIEW')]
    verify_one(sessions, oid, old_id, expected)
    with sessions.begin() as db:
        cart = db.scalar(select(Cart).where(Cart.user_id == 2))
        db.add(CartItem(cart_id=cart.id, product_id=1, variant_id=1, quantity=1))
    assert create(client, payload).json()['detail'] == 'PAYOS_PILOT_SLOT_USED'
    assert settings.commercial_operational_guard_enabled
