"""Guarded live-policy contract exercised on a disposable TEST cluster."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import Response
from PIL import Image
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app import academic_limits
from app.api import payos_routes, routes
from app.auth import hash_password
from app.config import Settings, settings
from app.models import Cart, CartItem, CheckoutRequest, CustomerAddress, DeliverySlot, DeliveryZone, DriverProfile, InventoryBatch, Order, Payment, ProductVariant, RoutingLocationApproval, Shop, User, WalletTransaction
from app.services import finance_approval, limited_payos, payos_orders
from app.services.payment_attempts import payos_routing_schema_exists
from app.services.payos import PayOSCheckout, PayOSUnavailable
from app.services.routing_location_service import location_fingerprint, review_location
from test_bl312_guarded_payos_pg import create, guarded_payos
from test_bl312_isolated_pilot_guard import _base_commercial_env
from test_catalog_verified_sales_search import catalog
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_marketplace_postgres_migrations import script
from test_minimum_order_payable_pg import minimum_schema
from test_payos_checkout import FixtureRoad, LINK, create_response, signed
from test_vietmap_road_distance import MockTransport, _provider as vietmap_fixture, _response as vietmap_response


MIGRATION = '20261222_limited_live_payos_pilot'
QUOTE_MIGRATION = '20261223_limited_live_payos_approval'
ADMIN_PASSWORD = 'Synthetic-stepup-test-only'
REAL_TARIFF = routes.quote_delivery_fee
REAL_PARCEL_FARES = routes.quote_parcel_fees
LEGACY_RECONCILIATION = payos_orders.reconciliation_available
STANDARD_FIXTURE_FREIGHT = 9_000
FIXTURE_GOODS = 1_999


def approved_quote(request=None, *, goods_vnd=FIXTURE_GOODS, freight_vnd=1, **updates):
    request = request or {}
    return {
        'shop_id': 1,
        'address_id': request.get('address_id', 1),
        'pickup_revision': 'a' * 32,
        'destination_revision': 'b' * 32,
        'delivery_type': request.get('delivery_type', 'STANDARD'),
        'delivery_date': request.get('requested_delivery_date', date.today() + timedelta(days=1)),
        'time_slot': request.get('requested_time_slot', '17:00-18:00'),
        'goods_vnd': goods_vnd,
        'freight_vnd': freight_vnd,
        'amount_vnd': goods_vnd + freight_vnd,
        'expires_at': datetime.now(timezone.utc) + timedelta(minutes=5),
    } | updates


def set_approved_quote(monkeypatch, request, **terms):
    current = settings.payos_limited_live_quote
    revisions = {'pickup_revision': current.pickup_revision, 'destination_revision': current.destination_revision} if current else {}
    approval = Settings(_env_file=None, **profile(
        payos_limited_live_quote=approved_quote(request, **(revisions | terms))
    )).payos_limited_live_quote
    monkeypatch.setattr(settings, 'payos_limited_live_quote', approval)
    return approval



def profile(**changes):
    return _base_commercial_env(**({
        'commercial_data_mode': 'LIVE',
        'commercial_owner_customer_ids': [2],
        'cors_frontend_origins': 'https://aiflower.id.vn',
        'payos_frontend_origin': 'https://aiflower.id.vn',
        'financial_admin_user_ids': [1],
        'commercial_finance_approval_mode': 'SINGLE_ADMIN',
        'payos_isolated_pilot_test_enabled': False,
        'payos_enabled': False,
        'payos_reconciliation_enabled': False,
        'payos_limited_live_pilot_enabled': True,
        'payos_limited_live_create_enabled': True,
        'payos_limited_live_webhook_enabled': True,
        'payos_limited_live_reconcile_enabled': True,
        'payos_limited_live_after_order_id': 10,
        'payos_limited_live_quote': approved_quote(),
    } | changes))


def test_guarded_live_profile_can_arm_or_drain_independently():
    armed = Settings(_env_file=None, **profile())
    drained = Settings(_env_file=None, **profile(payos_limited_live_create_enabled=False))
    assert armed.commercial_operational_guard_enabled and armed.commercial_cod_checkout_enabled
    assert drained.payos_limited_live_webhook_enabled and drained.payos_limited_live_reconcile_enabled
    assert not drained.payos_limited_live_create_enabled
    assert not any((armed.payos_enabled, armed.payos_reconciliation_enabled, armed.commercial_public_payos_enabled,
                    armed.payos_payout_enabled, armed.commercial_payos_wallet_funding_enabled,
                    armed.commercial_payos_seller_funding_enabled))


@pytest.mark.parametrize('overrides', [
    {'commercial_operational_guard_enabled': False},
    {'commercial_data_mode': 'TEST'},
    {'commercial_owner_customer_ids': [9]},
    {'payos_pilot_customer_ids': [2, 9]},
    {'payos_pilot_sku_ids': [101, 102]},
    {'payos_limited_live_create_enabled': True, 'payos_limited_live_webhook_enabled': False},
    {'payos_limited_live_create_enabled': True, 'payos_limited_live_reconcile_enabled': False},
    {'payos_limited_live_after_order_id': None},
    {'payos_verified_min_order_vnd': 1999},
    {'payos_limited_live_quote': None},
    {'payos_limited_live_quote': approved_quote(goods_vnd=1998)},
    {'payos_limited_live_quote': approved_quote(amount_vnd=2001)},
    {'payos_limited_live_quote': approved_quote(delivery_type='EXTERNAL')},
    {'payos_limited_live_quote': approved_quote(expires_at=datetime(2026, 12, 20))},
    {'payos_enabled': True},
    {'payos_reconciliation_enabled': True},
    {'commercial_public_payos_enabled': True},
    {'commercial_payos_wallet_funding_enabled': True},
    {'commercial_payos_seller_funding_enabled': True},
    {'payos_payout_enabled': True},
])
def test_limited_profile_rejects_unsafe_configuration(overrides):
    with pytest.raises(ValueError):
        Settings(_env_file=None, **profile(**overrides))


@pytest.fixture
def limited_live_payos(guarded_payos, monkeypatch):
    client_for, sessions, request, old_id, key, calls = guarded_payos
    with sessions.begin() as db:
        assert db.scalar(text("SELECT data_mode FROM public.commercial_provenance")) == 'TEST'
        script(db, f'{MIGRATION}.up.sql')
        script(db, f'{QUOTE_MIGRATION}.up.sql')
        db.execute(text("""DO $$ BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='flower_staging_api') THEN
                CREATE ROLE flower_staging_api;
            END IF; END $$"""))
        script(db, '20261123_payos_routing_quote.up.sql')
        db.execute(text("""CREATE TABLE academic_rate_buckets (
            scope varchar(100) NOT NULL, subject char(64) NOT NULL, window_end bigint NOT NULL,
            hits integer NOT NULL CHECK (hits > 0), PRIMARY KEY (scope, subject, window_end)
        )"""))
        db.get(User, 1).password_hash = hash_password(ADMIN_PASSWORD)
        db.get(ProductVariant, 1).shipping_method = 'INTERNAL'
        address = db.get(CustomerAddress, request['address_id'])
        address.latitude, address.longitude, address.is_default = Decimal('21.04'), Decimal('105.86'), True
        shop = db.get(Shop, 1)
        shop.latitude, shop.longitude = Decimal('21.03'), Decimal('105.85')
        shop.city, shop.address = address.city, '12 Đường Lấy Hoa TEST'
        db.add_all([DeliveryZone(shop_id=1, zone_name='TEST', radius_km=10),
                    DeliverySlot(shop_id=1, time_slot='17:00-18:00', capacity=5, is_active=True)])
    with sessions() as db:
        for kind, model, key_id in (('shop', Shop, 1), ('customer-address', CustomerAddress, request['address_id'])):
            location = db.get(model, key_id)
            review_location(db, db.get(User, 1), kind, key_id,
                            confirmation=(location_fingerprint(kind, location), 'Synthetic routing fixture'))
    for name, value in profile(payos_limited_live_after_order_id=old_id).items():
        if name.startswith('payos_limited_live_') and name != 'payos_limited_live_quote':
            monkeypatch.setattr(settings, name, value)
    for name, value in {
        'payos_isolated_pilot_test_enabled': False,
        'payos_enabled': False,
        'payos_reconciliation_enabled': False,
        'commercial_owner_customer_ids': {2},
        'commercial_finance_approval_mode': 'SINGLE_ADMIN',
        'financial_admin_user_ids': [1],
        'road_distance_provider': 'vietmap',
        'delivery_calendar_enabled': True,
        'parcel_pricing': None,
    }.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(routes, '_road_distance_provider', FixtureRoad)
    monkeypatch.setattr(routes, 'quote_delivery_fee',
        lambda tariff, distance: replace(REAL_TARIFF(tariff, distance), fee_vnd=1, tariff_version='SYNTHETIC-TEST-ONLY'))
    monkeypatch.setattr(routes, 'quote_parcel_fees', lambda _tariff, distances: {shop: 1 for shop in distances})
    request = {key: value for key, value in request.items() if not key.startswith('external_')}
    request |= {'delivery_type': 'STANDARD', 'requested_time_slot': '17:00-18:00'}
    with sessions() as db:
        set_approved_quote(monkeypatch, request,
            pickup_revision=db.get(RoutingLocationApproval, ('shop', 1)).revision,
            destination_revision=db.get(RoutingLocationApproval, ('customer-address', request['address_id'])).revision)

    def fixture_database(db):
        return bool(db.get_bind().dialect.name == 'postgresql' and db.scalar(text("""
            SELECT data_mode = 'TEST' AND
                to_regclass('public.limited_live_payos_pilot') IS NOT NULL
            FROM public.commercial_provenance
        """)))

    monkeypatch.setattr(limited_payos, 'verified_database', fixture_database)
    monkeypatch.setattr(limited_payos, 'merchant_ready', lambda: True)
    monkeypatch.setattr(academic_limits, 'SessionLocal', sessions)
    monkeypatch.setattr(payos_orders, 'reconciliation_available', LEGACY_RECONCILIATION)
    monkeypatch.setattr(payos_routes, 'reconciliation_available', LEGACY_RECONCILIATION)
    monkeypatch.setattr(payos_orders, 'payos_routing_schema_exists', payos_routing_schema_exists)
    bank = {'status': 'PENDING', 'ambiguous_create': False, 'queries': 0}

    def provider(method, path, data, _headers):
        if method == 'POST':
            assert data['amount'] == settings.payos_limited_live_quote.amount_vnd
            calls.append(data)
            if bank['ambiguous_create']:
                raise PayOSUnavailable('fixture: result lost after provider accepted')
            return create_response(key, data)
        bank['queries'] += 1
        assert method == 'GET' and path.endswith(f"/{calls[0]['orderCode']}") and data is None
        paid = bank['status'] == 'PAID'
        amount = calls[0]['amount']
        return signed(key, dict(id=LINK, orderCode=calls[0]['orderCode'], amount=amount,
            amountPaid=amount if paid else 0, amountRemaining=0 if paid else amount,
            status=bank['status'], transactions=[{'reference': 'TEST-LIMITED-BANK', 'amount': amount}] if paid else []))

    monkeypatch.setattr(payos_routes, 'gateway', lambda *_: PayOSCheckout(
        'fixture', 'fixture', key, 'https://fixture.example.com/orders/1/payment', provider))
    try:
        yield client_for, sessions, request, old_id, key, calls, bank
    finally:
        with sessions.begin() as db:
            # Parent fixtures own this verified temporary cluster. Their teardown
            # must be able to remove attempts and orders after rollback refusal.
            db.execute(text('DROP TABLE IF EXISTS public.limited_live_payos_pilot CASCADE'))
            db.execute(text('DROP TABLE public.payos_routing_quotes'))
            db.execute(text('DROP TABLE public.academic_rate_buckets'))


def quote_response(client, request):
    return client.get('delivery-quote', params={
        'address_id': request['address_id'],
        'delivery_type': request['delivery_type'],
        'delivery_date': request['requested_delivery_date'],
        'time_slot': request['requested_time_slot'],
        'payment_method': request['payment_method'],
    })


def quote(client, request):
    response = quote_response(client, request)
    assert response.status_code == 200, response.text
    return response.json()


def payload_for_amount(client, request, amount=2000):
    quoted = quote(client, request)
    assert quoted.get('total_amount') is not None and Decimal(quoted['total_amount']) == amount, quoted
    assert quoted['delivery_quote_token']
    return request | {'expected_total': amount, 'delivery_quote_token': quoted['delivery_quote_token']}


def verify_one(sessions, order_id, old_id, payment_status, amount=2000):
    with sessions() as db:
        order = db.get(Order, order_id)
        assert order_id > old_id and order.total_amount == order.payment.amount == amount
        assert order.payment.method == 'PAYOS' and order.payment.status == payment_status
        assert db.get(Order, old_id).payment.amount == 50_000
        assert db.get(Order, old_id).payment.status == 'PAID'
        for model, count in ((Order, 2), (Payment, 2), (CheckoutRequest, 1), (WalletTransaction, 0)):
            assert db.scalar(select(func.count()).select_from(model)) == count


def reconcile(client, sessions, order_id):
    path = f'/admin/orders/{order_id}/payments/payos/reconcile'
    with sessions() as db:
        confirmation = finance_approval.issue_confirmation(finance_approval.ConfirmOperationIn(
            password=ADMIN_PASSWORD, path=path, fingerprint=sha256(b'{}').hexdigest(),
        ), db.get(User, 1), Response())['confirmation']
    return client.post(path.removeprefix('/'), content=b'{}', headers={
        'X-Finance-Confirmation': confirmation, 'Content-Type': 'application/json',
    })


def webhook(key, calls, *, amount=None, reference='TEST-LIMITED-BANK'):
    captured = calls[0]['amount'] if amount is None else amount
    return signed(key, dict(orderCode=calls[0]['orderCode'], amount=captured, currency='VND',
                           paymentLinkId=LINK, code='00', reference=reference))


def receipts(sessions):
    with sessions() as db:
        return db.execute(text('SELECT amount_vnd, disposition FROM public.external_payment_receipts')).all()


@pytest.mark.parametrize('amount', [1999, 2001])
def test_live_policy_does_not_reprice_outside_amount(limited_live_payos, amount):
    client_for, sessions, request, old_id, _, calls, _ = limited_live_payos
    with sessions.begin() as db:
        db.get(ProductVariant, 1).price = amount - 1
    client = client_for()
    result = quote_response(client, request)
    if result.status_code == 200:
        assert result.json().get('total_amount') is not None, result.text
        assert Decimal(result.json()['total_amount']) == amount
        assert not result.json()['delivery_quote_token']
    else:
        assert result.status_code == 409, result.text
    rejected = create(client, request | {'expected_total': 2000, 'delivery_quote_token': 'x' * 100})
    assert rejected.status_code == 409, rejected.text
    with sessions() as db:
        assert db.scalars(select(Order.id)).all() == [old_id]
        assert db.scalar(select(func.count()).select_from(Payment)) == 1
        assert db.get(ProductVariant, 1).price == amount - 1
    assert calls == []


def test_guarded_live_race_recovers_and_drains_after_link_created(limited_live_payos, monkeypatch):
    client_for, sessions, request, old_id, key, calls, bank = limited_live_payos
    client = client_for()
    assert create(client_for(9), request).status_code == 403
    assert client.post('wallet/fundings', json={}).status_code == 403
    assert client.post(f'orders/{old_id}/payments/payos').status_code == 403
    with monkeypatch.context() as different_sku:
        different_sku.setattr(settings, 'payos_pilot_sku_ids', [3])
        assert quote_response(client, request).status_code == 409
    payload = payload_for_amount(client, request)
    keys = [uuid4().hex, uuid4().hex]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda k: create(client_for(), payload, k), keys))
    assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]
    winner = next(i for i, response in enumerate(responses) if response.status_code == 201)
    order_id = responses[winner].json()['id']
    recovered = client.get('orders/checkout/recovery', headers={'Idempotency-Key': keys[winner]})
    assert recovered.json() == {'order_id': order_id, 'payment_method': 'PAYOS'}
    assert create(client, payload, keys[winner]).json()['id'] == order_id
    path = f'orders/{order_id}/payments/payos'
    with monkeypatch.context() as closed:
        closed.setattr(settings, 'payos_limited_live_create_enabled', False)
        assert client.post(path).status_code == 403
        assert calls == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        links = list(pool.map(lambda _: client_for().post(path), range(2)))
    assert any(r.status_code == 200 and r.json()['checkout_url'] for r in links)
    assert len(calls) == 1
    monkeypatch.setattr(settings, 'payos_limited_live_create_enabled', False)
    assert client.post(path).status_code == 200
    assert client.get(path).json()['checkout_url']
    assert not client.get(path).json()['can_create']
    listing = client_for(1).get('admin/orders')
    assert listing.status_code == 200, listing.text
    capabilities = {row['id']: row['operations']['can_reconcile_limited_payos'] for row in listing.json()}
    assert capabilities[order_id] and not capabilities[old_id]
    assert client_for(9).get('admin/orders').status_code == 403
    notice = webhook(key, calls)
    invalid = notice | {'signature': '0' * 64}
    assert client.post('payments/payos/webhook', json=invalid).status_code == 400
    with monkeypatch.context() as no_webhook:
        no_webhook.setattr(settings, 'payos_limited_live_webhook_enabled', False)
        assert client.post('payments/payos/webhook', json=notice).status_code == 503
    assert receipts(sessions) == []
    bank['status'] = 'PAID'
    assert client_for(9).post(f'admin/orders/{order_id}/payments/payos/reconcile').status_code == 403
    assert client_for(1).post(f'admin/orders/{order_id}/payments/payos/reconcile').status_code == 403
    with monkeypatch.context() as no_reconcile:
        no_reconcile.setattr(settings, 'payos_limited_live_reconcile_enabled', False)
        assert reconcile(client_for(1), sessions, order_id).status_code in (403, 503)
        assert bank['queries'] == 0
        assert client.post('payments/payos/webhook', json=notice).status_code == 204
    replay = reconcile(client_for(1), sessions, order_id)
    assert replay.status_code == 200, replay.text
    assert replay.json()['status'] == 'PAID'
    for _ in range(2):
        assert client.post('payments/payos/webhook', json=notice).status_code == 204
    assert receipts(sessions) == [(2000, 'APPLIED')]
    assert bank['queries'] == 1 and len(calls) == 1
    verify_one(sessions, order_id, old_id, 'PAID')
    with pytest.raises(DBAPIError, match='LIMITED_LIVE_PAYOS_PILOT_HISTORY_REQUIRES_COMPATIBLE_RUNTIME'), sessions.begin() as db:
        script(db, f'{MIGRATION}.down.sql')
    assert receipts(sessions) == [(2000, 'APPLIED')]


def test_admin_proactively_recovers_pilot_without_webhook_redelivery(limited_live_payos, monkeypatch):
    client_for, sessions, request, old_id, key, calls, bank = limited_live_payos
    path = 'admin/payments/payos/pilot-recovery'
    admin, buyer = client_for(1), client_for()
    assert buyer.get(path).status_code == 403
    assert admin.get(path).json() == {'attempt': None}
    created = create(buyer, payload_for_amount(buyer, request))
    assert created.status_code == 201, created.text
    order_id = created.json()['id']
    bank['ambiguous_create'] = True
    link = buyer.post(f'orders/{order_id}/payments/payos')
    assert link.status_code == 202 and len(calls) == 1
    monkeypatch.setattr(settings, 'payos_limited_live_create_enabled', False)
    with monkeypatch.context() as outage:
        outage.setattr(settings, 'payos_limited_live_webhook_enabled', False)
        assert buyer.post('payments/payos/webhook', json=webhook(key, calls)).status_code == 503
        assert receipts(sessions) == []
        state = admin.get(path)
        assert state.status_code == 200 and state.headers['Cache-Control'] == 'no-store'
        assert state.json() == {'attempt': {
            'order_id': order_id, 'status': 'UNKNOWN', 'provider_link_bound': False, 'requires_review': True,
        }}
        assert bank['queries'] == 0
        bank['status'] = 'PAID'
        for _ in range(2):
            replay = reconcile(admin, sessions, order_id)
            assert replay.status_code == 200 and replay.json()['status'] == 'PAID', replay.text
        assert bank['queries'] == 2 and len(calls) == 1
        assert receipts(sessions) == [(2000, 'APPLIED')]
        assert admin.get(path).json()['attempt'] == {
            'order_id': order_id, 'status': 'PAID', 'provider_link_bound': True, 'requires_review': False,
        }
    assert buyer.post('payments/payos/webhook', json=webhook(key, calls)).status_code == 204
    assert receipts(sessions) == [(2000, 'APPLIED')]
    verify_one(sessions, order_id, old_id, 'PAID')


@pytest.mark.parametrize('review_after_pickup', [False, True], ids=['delivered', 'review-return'])
def test_paid_pilot_fulfillment_under_guard(limited_live_payos, monkeypatch, tmp_path, request, review_after_pickup):
    client_for, sessions, order_request, old_id, key, calls, _ = limited_live_payos
    approval = use_standard_tariff(monkeypatch, order_request)
    media = tmp_path / 'delivery_photos'
    media.mkdir()
    monkeypatch.setattr(settings, 'media_root', tmp_path)
    monkeypatch.setattr(routes, '_MEDIA_DIR', media)
    with sessions.begin() as db:
        script(db, '20261129_driver_wallet.up.sql')
        db.add(User(id=4, full_name='Fixture Driver', email='driver-live-pilot@example.invalid',
                    password_hash='fixture', role='DRIVER'))
        db.flush()
        driver = DriverProfile(user_id=4, full_name='Fixture Driver', phone='0900000004',
                               status='AVAILABLE', current_lat=Decimal('21.03'), current_lng=Decimal('105.85'),
                               location_updated_at=datetime.now(timezone.utc).replace(tzinfo=None))
        db.add(driver)
        db.flush()
        driver_id = driver.id

    def drop_wallet_fixture():
        with sessions.begin() as db:
            db.execute(text("DROP VIEW public.verified_driver_wallet_earnings"))
            db.execute(text("DROP TABLE public.driver_withdrawals, public.driver_bank_accounts, public.driver_wallet_credits"))

    request.addfinalizer(drop_wallet_fixture)
    buyer, seller, admin, driver = (client_for(i) for i in (2, 3, 1, 4))

    def ok(result, status=200):
        assert result.status_code == status, result.text
        return result.json()

    order_id = ok(create(buyer, payload_for_amount(buyer, order_request, approval.amount_vnd)), 201)['id']
    with sessions() as db:
        parcel_id = db.get(Order, order_id).seller_orders[0].id
    prepare = f'seller/orders/{parcel_id}/status'
    monkeypatch.setattr(settings, 'payos_limited_live_fulfillment_enabled', True)
    assert seller.patch(prepare, params={'status': 'PREPARING'}).status_code == 403
    ok(buyer.post(f'orders/{order_id}/payments/payos'))
    assert buyer.post('payments/payos/webhook', json=webhook(key, calls)).status_code == 204
    with monkeypatch.context() as default_off:
        default_off.setattr(settings, 'payos_limited_live_fulfillment_enabled', False)
        assert seller.patch(prepare, params={'status': 'PREPARING'}).status_code == 403
    assert buyer.patch(prepare, params={'status': 'PREPARING'}).status_code == 403
    for state in ('PREPARING', 'READY'):
        ok(seller.patch(prepare, params={'status': state}))
    with sessions() as db:
        job_id = db.get(Order, order_id).seller_orders[0].delivery.job.id
    job = f'drivers/jobs/{job_id}'
    assign = f'admin/delivery-jobs/{job_id}/assign'
    assert seller.post(assign, json={'driver_id': driver_id}).status_code == 403
    ok(admin.post(assign, json={'driver_id': driver_id}))
    assert ok(driver.post(f'{job}/accept'))['cod'] is None
    ok(driver.post(f'{job}/arrived-shop'))
    image = BytesIO()
    Image.new('RGB', (3, 3), 'red').save(image, format='PNG')
    evidence = ('fixture.png', image.getvalue(), 'image/png')

    def photos(phase, latitude, longitude):
        for uploaded in range(1, 3):
            proof = ok(driver.post(f'{job}/photos', files={'file': evidence},
                                   data={'phase': phase, 'latitude': latitude, 'longitude': longitude}), 201)
            assert proof['total_photos'] == uploaded, proof

    with sessions() as db:
        assigned_at = db.get(Order, order_id).seller_orders[0].delivery.job.assigned_at
    assert assigned_at is not None
    with monkeypatch.context() as upload_clock:
        # Only the upload process sees the clock step. Pickup is a later HTTP
        # request and must count evidence committed after assignment.
        upload_clock.setattr(routes, '_legacy_utc_now', lambda: assigned_at - timedelta(seconds=5))
        photos('PICKUP', '21.03', '105.85')
    ok(driver.post(f'{job}/picked-up'))
    assert driver.post(f'{job}/review-return').status_code == 403
    if review_after_pickup:
        extra_amount = approval.amount_vnd + 1
        assert buyer.post('payments/payos/webhook', json=webhook(
            key, calls, amount=extra_amount, reference='FIXTURE-EXTRA-AFTER-PICKUP'
        )).status_code == 204
        assert ok(driver.get(job))['payment_review_return'] is True
        assert buyer.post(f'{job}/review-return').status_code == 403
        assert driver.post(f'{job}/arrived-customer').status_code == 403
        assert driver.post(f'{job}/complete', json={}).status_code == 403
        assert ok(driver.post(f'{job}/review-return'))['status'] == 'RETURN_PENDING'
        assert ok(driver.post(f'{job}/review-return'))['status'] == 'RETURN_PENDING'
        assert driver.post(f'{job}/complete-return').status_code == 422
        assert driver.post(f'{job}/photos', files={'file': evidence}, data={'phase': 'DELIVERY'}).status_code == 409
        returned = ok(driver.post(f'{job}/photos', files={'file': evidence},
                                  data={'phase': 'RETURN_TO_SHOP'}), 201)
        assert ok(driver.post(f'{job}/complete-return'))['status'] == 'FAILED'
        payload = {'photo_id': returned['id'], 'condition': 'GOOD', 'reason': 'Fixture nhận lại hàng'}
        assert admin.post(f'delivery-incidents/{parcel_id}/return-inspection', json=payload).status_code == 403
        incident = ok(seller.get(f'delivery-incidents/{parcel_id}'))
        assert incident['can_inspect_return'] and not incident['can_prepare_failed_refund']
        with sessions() as db:
            media_path = Path(db.scalar(text('SELECT file_path FROM public.delivery_photos WHERE id=:id'),
                                        {'id': returned['id']}))
        returned_bytes = media_path.read_bytes()
        media_path.write_bytes(returned_bytes[:-1])
        assert seller.post(f'delivery-incidents/{parcel_id}/return-inspection', json=payload).status_code == 409
        media_path.write_bytes(returned_bytes)
        inspection = ok(seller.post(f'delivery-incidents/{parcel_id}/return-inspection', json=payload))
        assert ok(seller.post(f'delivery-incidents/{parcel_id}/return-inspection', json=payload)) == inspection
        assert admin.post(f'admin/finance/parcels/{parcel_id}/reconciliation', json={}).status_code == 403
        verify_one(sessions, order_id, old_id, 'PAID', approval.amount_vnd)
        assert sorted(receipts(sessions)) == [(approval.amount_vnd, 'APPLIED'), (extra_amount, 'REVIEW')]
        with sessions() as db:
            assert db.get(Order, order_id).status == 'FAILED'
            assert db.scalar(text('SELECT count(*) FROM public.driver_wallet_credits')) == 0
            assert db.scalar(text("SELECT count(*) FROM public.delivery_events "
                                  "WHERE event_type='PAYOS_REVIEW_RETURN_STARTED'")) == 1
        return
    ok(driver.post(f'{job}/arrived-customer'))
    photos('DELIVERY', '21.04', '105.86')
    code = ok(buyer.get(f'orders/{order_id}/delivery-otp'))['jobs'][0]['otp_code']
    assert ok(driver.post(f'{job}/complete', json={'otp': code, 'latitude': 21.04, 'longitude': 105.86}))['cod'] is None
    assert driver.post(f'{job}/cod-collection').status_code == 403
    assert admin.post(f'admin/finance/settlements/{parcel_id}', json={}).status_code == 403
    assert admin.post(f'admin/finance/parcels/{parcel_id}/reconciliation', json={}).status_code == 403
    verify_one(sessions, order_id, old_id, 'PAID', approval.amount_vnd)
    with sessions() as db:
        assert db.get(Order, order_id).status == 'DELIVERED'
        credit = db.execute(text("SELECT amount,payment_method FROM public.driver_wallet_credits")).one()
        assert credit == (Decimal('7200'), 'PAYOS')


def test_fulfillment_pilot_rejects_batch_before_consuming_slot_or_contacting_provider(limited_live_payos, monkeypatch):
    client_for, sessions, request, old_id, _, calls, _ = limited_live_payos
    buyer = client_for()
    with sessions.begin() as db:
        db.add(InventoryBatch(variant_id=1, batch_code='PILOT-LOT-TEST', quantity=10,
                              available_quantity=10, status='ACTIVE',
                              expires_at=datetime.now(timezone.utc).date()+timedelta(days=30)))
    payload = payload_for_amount(buyer, request)
    monkeypatch.setattr(settings, 'payos_limited_live_fulfillment_enabled', True)
    rejected = create(buyer, payload)
    assert rejected.status_code == 409 and 'xuất kho theo lô' in rejected.text
    with sessions() as db:
        assert db.scalars(select(Order.id)).all() == [old_id]
        assert db.scalar(select(InventoryBatch.available_quantity)) == 10
        assert not db.scalar(text('SELECT count(*) FROM public.limited_live_payos_pilot'))
    with monkeypatch.context() as before_fulfillment:
        before_fulfillment.setattr(settings, 'payos_limited_live_fulfillment_enabled', False)
        created = create(buyer, payload_for_amount(buyer, request))
    assert created.status_code == 201, created.text
    link = buyer.post(f"orders/{created.json()['id']}/payments/payos")
    assert link.status_code == 409 and 'xuất kho theo lô' in link.text
    assert calls == [] and receipts(sessions) == []
    with sessions() as db:
        assert not db.scalar(text('SELECT count(*) FROM public.external_payment_attempts'))


@pytest.mark.parametrize('outcome', ['cancel', 'late', 'wrong-amount', 'ambiguous-link'])
def test_limited_live_slot_and_receipt_survive_nonhappy_outcome(limited_live_payos, outcome):
    client_for, sessions, request, old_id, key, calls, bank = limited_live_payos
    client = client_for()
    payload = payload_for_amount(client, request)
    created = create(client, payload)
    assert created.status_code == 201, created.text
    order_id = created.json()['id']
    path = f'orders/{order_id}/payments/payos'
    with pytest.raises(DBAPIError, match='LIMITED_LIVE_PAYOS_PILOT_HISTORY_REQUIRES_COMPATIBLE_RUNTIME'), sessions.begin() as db:
        script(db, f'{MIGRATION}.down.sql')
    expected_payment = 'PENDING'
    expected_receipts = []
    if outcome == 'cancel':
        cancelled = client.post(f'orders/{order_id}/cancel')
        assert cancelled.status_code == 200, cancelled.text
        assert client.post(path).status_code in (409, 503)
        assert calls == []
        expected_payment = 'CANCELLED'
    else:
        bank['ambiguous_create'] = outcome == 'ambiguous-link'
        link = client.post(path)
        assert link.status_code == (202 if bank['ambiguous_create'] else 200), link.text
        assert len(calls) == 1
        if outcome == 'ambiguous-link':
            result = client.post(path)
            assert result.status_code in (200, 403, 409, 503), result.text
            assert len(calls) == 1
            bank['status'] = 'PAID'
            settled = reconcile(client_for(1), sessions, order_id)
            assert settled.status_code == 200, settled.text
            expected_payment = 'PAID'
            expected_receipts = [(2000, 'APPLIED')]
        elif outcome == 'late':
            bank['status'] = 'EXPIRED'
            expired = reconcile(client_for(1), sessions, order_id)
            assert expired.status_code == 200, expired.text
            expected_payment = 'CANCELLED'
            assert client.post('payments/payos/webhook', json=webhook(key, calls)).status_code == 204
            expected_receipts = [(2000, 'REVIEW')]
        else:
            assert client.post('payments/payos/webhook', json=webhook(key, calls, amount=1999)).status_code == 204
            expected_receipts = [(1999, 'REVIEW')]
    assert receipts(sessions) == expected_receipts
    verify_one(sessions, order_id, old_id, expected_payment)
    with sessions.begin() as db:
        if not db.scalar(select(CartItem.id).where(CartItem.variant_id == 1)):
            cart = db.scalar(select(Cart).where(Cart.user_id == 2))
            db.add(CartItem(cart_id=cart.id, product_id=1, variant_id=1, quantity=1))
    assert create(client, payload).status_code == 409


def test_actual_internal_tariff_requires_the_approved_quote(limited_live_payos, monkeypatch):
    """A discounted or overridden live fare is not enabled by the policy."""
    client_for, sessions, request, old_id, _, calls, _ = limited_live_payos
    monkeypatch.setattr(routes, 'quote_delivery_fee', REAL_TARIFF)
    monkeypatch.setattr(routes, 'quote_parcel_fees', REAL_PARCEL_FARES)
    client = client_for()
    observed = quote_response(client, request)
    if observed.status_code == 200:
        assert Decimal(observed.json()['total_fee']) == STANDARD_FIXTURE_FREIGHT
        assert Decimal(observed.json()['total_amount']) == FIXTURE_GOODS + STANDARD_FIXTURE_FREIGHT
        assert not observed.json().get('delivery_quote_token')
    else:
        assert observed.status_code == 409, observed.text
    assert create(client, request | {'expected_total': 2000, 'delivery_quote_token': 'x' * 100}).status_code == 409
    with sessions() as db:
        assert db.scalars(select(Order.id)).all() == [old_id]
    assert calls == []


def use_standard_tariff(monkeypatch, request):
    monkeypatch.setattr(routes, 'quote_delivery_fee', REAL_TARIFF)
    monkeypatch.setattr(routes, 'quote_parcel_fees', REAL_PARCEL_FARES)
    return set_approved_quote(monkeypatch, request, freight_vnd=STANDARD_FIXTURE_FREIGHT)


class ChangedFixtureRoad(FixtureRoad):
    def route(self, *coordinates, departure_at=None):
        original = super().route(*coordinates, departure_at=departure_at)
        return replace(original, distance_meters=Decimal('3000'))


def test_guarded_live_quote_uses_current_tariff_and_preserves_bound_amount(limited_live_payos, monkeypatch):
    client_for, sessions, request, old_id, key, calls, _ = limited_live_payos
    approval = use_standard_tariff(monkeypatch, request)
    client = client_for()
    payload = payload_for_amount(client, request, approval.amount_vnd)
    assert create(client, payload | {'expected_total': 2000}).status_code == 409
    created = create(client, payload)
    assert created.status_code == 201, created.text
    order_id = created.json()['id']
    assert Decimal(created.json()['total_amount']) == approval.amount_vnd == 10_999
    link_path = f'orders/{order_id}/payments/payos'
    link = client.post(link_path)
    assert link.status_code == 200, link.text
    assert len(calls) == 1 and calls[0]['amount'] == 10_999

    # Rotating the approved amount cannot modify consent on an issued link or
    # make the singleton available to another Order.
    replacement = set_approved_quote(monkeypatch, request, goods_vnd=2000, freight_vnd=STANDARD_FIXTURE_FREIGHT)
    assert replacement.amount_vnd == 11_000
    monkeypatch.setattr(settings, 'payos_limited_live_create_enabled', False)
    assert client.post(link_path).status_code == 200
    assert client.get(link_path).json()['checkout_url']
    assert not client.get(link_path).json()['can_create']
    for _ in range(2):
        assert client.post('payments/payos/webhook', json=webhook(key, calls)).status_code == 204
    assert receipts(sessions) == [(10_999, 'APPLIED')]
    with pytest.raises(DBAPIError, match='LIMITED_LIVE_PAYOS_APPROVAL_REQUIRES_COMPATIBLE_RUNTIME'), sessions.begin() as db:
        script(db, f'{QUOTE_MIGRATION}.down.sql')
    verify_one(sessions, order_id, old_id, 'PAID', 10_999)
    with sessions.begin() as db:
        cart = db.scalar(select(Cart).where(Cart.user_id == 2))
        db.add(CartItem(cart_id=cart.id, product_id=1, variant_id=1, quantity=1))
        db.get(ProductVariant, 1).price = 2000
    monkeypatch.setattr(settings, 'payos_limited_live_create_enabled', True)
    assert create(client, payload | {'expected_total': 11_000}).status_code == 409
    assert len(calls) == 1


@pytest.mark.parametrize(('meters', 'snapshot_km', 'method', 'shipping_fee', 'total', 'payment_method'), [
    (220, '0.22', 'STANDARD', 7_200, 66_200, 'COD'),
    (220, '0.22', 'STANDARD', 7_200, 66_200, 'PAYOS'),
    (220, '0.22', 'EXPRESS', 12_000, 71_000, 'PAYOS'),
    (0, '0.00', 'STANDARD', 7_200, 66_200, 'PAYOS'),
    (4, '0.00', 'STANDARD', 7_200, 66_200, 'COD'),
    (5, '0.01', 'STANDARD', 7_200, 66_200, 'COD'),
])
def test_verified_short_route_uses_actual_tariff_and_keeps_the_confirmed_payment(
        limited_live_payos, monkeypatch, meters, snapshot_km, method, shipping_fee, total, payment_method):
    client_for, sessions, request, old_id, key, calls, _ = limited_live_payos
    request |= {'delivery_type': method, 'payment_method': payment_method}
    with sessions.begin() as db:
        db.get(ProductVariant, 1).price = 59_000
        if meters == 0:
            shop = db.get(Shop, 1)
            address = db.get(CustomerAddress, request['address_id'])
            address.latitude, address.longitude = shop.latitude, shop.longitude
    if meters == 0:
        with sessions() as db:
            address = db.get(CustomerAddress, request['address_id'])
            review_location(db, db.get(User, 1), 'customer-address', address.id,
                            confirmation=(location_fingerprint('customer-address', address), 'Same pickup TEST'))
    with sessions() as db:
        destination_revision = db.get(RoutingLocationApproval, ('customer-address', request['address_id'])).revision
    monkeypatch.setattr(routes, 'quote_delivery_fee', REAL_TARIFF)
    monkeypatch.setattr(routes, 'quote_parcel_fees', REAL_PARCEL_FARES)
    response = vietmap_response({'code': 'OK', 'paths': [{'distance': meters, 'time': 60_000}]})
    transport = MockTransport(response, response, response, response)
    monkeypatch.setattr(routes, '_road_distance_provider', lambda: vietmap_fixture(transport))
    if payment_method == 'PAYOS':
        set_approved_quote(monkeypatch, request, goods_vnd=59_000, freight_vnd=shipping_fee,
                           destination_revision=destination_revision)
    else:
        monkeypatch.setattr(settings, 'commercial_pilot_total_vnd', 5_000_000)
        monkeypatch.setattr(settings, 'commercial_pilot_customer_daily_vnd', 5_000_000)
    client = client_for()
    observed = quote(client, request)
    assert observed['eligible'], observed
    distance = Decimal(snapshot_km)
    assert Decimal(str(observed['distance_km'])) == distance
    assert Decimal(observed['total_fee']) == shipping_fee
    assert Decimal(observed['total_amount']) == total
    assert Decimal(observed['rounded_distance_km']) == 0
    created = create(client, request | {'expected_total': total, 'delivery_quote_token': observed['delivery_quote_token']})
    assert created.status_code == 201, created.text
    order_id = created.json()['id']
    with sessions() as db:
        order = db.get(Order, order_id)
        delivery = order.seller_orders[0].delivery
        assert (delivery.distance_km, delivery.delivery_fee, delivery.distance_source) == (distance, shipping_fee, 'ROAD')
        assert (order.payment.amount, order.payment.method) == (total, payment_method)
        assert db.get(Order, old_id).payment.amount == 50_000
    if payment_method == 'PAYOS':
        response = client.post(f'orders/{order_id}/payments/payos')
        assert response.status_code == 200, response.text
        assert len(calls) == 1 and calls[0]['amount'] == total
        monkeypatch.setattr(settings, 'payos_limited_live_create_enabled', False)
        for _ in range(2):
            assert client.post('payments/payos/webhook', json=webhook(key, calls)).status_code == 204
        assert receipts(sessions) == [(total, 'APPLIED')]
        verify_one(sessions, order_id, old_id, 'PAID', total)
    if meters == 0:
        assert not transport.calls


@pytest.mark.parametrize('change', ['price', 'freight', 'stock', 'expired-token', 'shop', 'method', 'window'])
def test_pilot_checkout_revalidates_quote_before_consuming_slot(limited_live_payos, monkeypatch, change):
    client_for, sessions, request, old_id, _, calls, _ = limited_live_payos
    approval = use_standard_tariff(monkeypatch, request)
    client = client_for()
    if change == 'expired-token':
        monkeypatch.setattr(routes, 'QUOTE_TTL', timedelta(seconds=-1))
    payload = payload_for_amount(client, request, approval.amount_vnd)
    if change in ('price','stock'):
        with sessions.begin() as db:
            variant = db.get(ProductVariant,1)
            if change == 'price':
                variant.price += 1
            else:
                variant.stock_quantity = 0
    elif change == 'freight':
        monkeypatch.setattr(routes, '_road_distance_provider', ChangedFixtureRoad)
    elif change == 'shop':
        set_approved_quote(monkeypatch, request, shop_id=2, freight_vnd=STANDARD_FIXTURE_FREIGHT)
    elif change == 'method':
        payload['delivery_type'] = 'EXPRESS'
    elif change == 'window':
        payload['requested_time_slot'] = '18:00-19:00'
    response = create(client, payload)
    assert response.status_code in (403, 409, 422), response.text
    with sessions() as db:
        assert db.scalars(select(Order.id)).all() == [old_id]
        assert db.scalar(select(func.count()).select_from(Payment)) == 1
        assert db.scalar(text('SELECT count(*) FROM public.limited_live_payos_pilot')) == 0
    assert not calls


@pytest.mark.parametrize('change', ['price', 'freight', 'window', 'inactive-sku', 'approval', 'approval-expiry'])
def test_pilot_link_revalidates_quote_before_attempt(limited_live_payos, monkeypatch, change):
    client_for, sessions, request, old_id, _, calls, _ = limited_live_payos
    approval = use_standard_tariff(monkeypatch, request)
    client = client_for()
    created = create(client, payload_for_amount(client, request, approval.amount_vnd))
    assert created.status_code == 201, created.text
    order_id = created.json()['id']
    if change in ('price', 'inactive-sku', 'window'):
        with sessions.begin() as db:
            variant = db.get(ProductVariant,1)
            if change == 'price':
                variant.price += 1
            elif change == 'inactive-sku':
                variant.is_active = False
            else:
                slot = db.scalar(select(DeliverySlot).where(DeliverySlot.shop_id == 1))
                slot.is_active = False
    elif change == 'freight':
        monkeypatch.setattr(routes, '_road_distance_provider', ChangedFixtureRoad)
    elif change == 'approval':
        set_approved_quote(monkeypatch, request, goods_vnd=2000, freight_vnd=STANDARD_FIXTURE_FREIGHT)
    elif change == 'approval-expiry':
        class AfterApproval(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + timedelta(minutes=10)

        monkeypatch.setattr(limited_payos, 'datetime', AfterApproval)
    link = client.post(f'orders/{order_id}/payments/payos')
    assert link.status_code in (403, 409, 503), link.text
    assert not calls
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM external_payment_attempts')) == 0
    verify_one(sessions, order_id, old_id, 'PENDING', approval.amount_vnd)


@pytest.mark.parametrize('kind', ['shop', 'customer-address'])
def test_changed_route_revision_requires_new_owner_approval_even_with_same_price(limited_live_payos, kind):
    client_for, sessions, request, _old_id, _key, calls, _bank = limited_live_payos
    client = client_for()
    approved = payload_for_amount(client, request)
    with sessions.begin() as db:
        subject = 1 if kind == 'shop' else request['address_id']
        db.get(RoutingLocationApproval, (kind, subject)).revision = uuid4().hex
    quoted = quote_response(client, request)
    assert quoted.status_code == 409 and quoted.json()['detail'] == limited_payos.REAPPROVAL_REQUIRED
    rejected = create(client, approved)
    assert rejected.status_code == 409 and not calls


def test_guarded_cod_uses_unchanged_tariff_and_unrelated_checkout(limited_live_payos, monkeypatch):
    client_for, sessions, request, _, _, calls, _ = limited_live_payos
    monkeypatch.setattr(routes, 'quote_delivery_fee', REAL_TARIFF)
    monkeypatch.setattr(routes, 'quote_parcel_fees', REAL_PARCEL_FARES)
    monkeypatch.setattr(settings, 'commercial_pilot_total_vnd', 5_000_000)
    monkeypatch.setattr(settings, 'commercial_pilot_customer_daily_vnd', 5_000_000)
    client = client_for()
    cod = request | {'payment_method': 'COD'}
    priced = quote(client, cod)
    assert Decimal(priced['total_amount']) >= 7200 and priced['delivery_quote_token'], priced
    result = create(client, cod | {'expected_total': priced['total_amount'],
                                   'delivery_quote_token': priced['delivery_quote_token']})
    assert result.status_code == 201, result.text
    with sessions() as db:
        order = db.get(Order, result.json()['id'])
        assert order.payment.method == 'COD' and order.total_amount == Decimal(priced['total_amount'])
        assert db.scalar(text('SELECT count(*) FROM public.limited_live_payos_pilot')) == 0
    assert receipts(sessions) == [] and calls == []
