"""Local prepaid checkout and Driver earnings on the disposable Commercial TEST database."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import secrets
from threading import Barrier, Event
from uuid import uuid4

from PIL import Image
import pytest
from sqlalchemy import select, text

from app.api import payos_routes, routes
from app.config import settings
from app.models import (CustomerAddress, DeliveryEvent, DriverEarning, DriverProfile, Order, Seller,
                        SellerOrder, SellerSettlement, Shop, User, WalletTransaction, FinancialCase)
from app.services import driver_wallet, local_shipping_funding, seller_finance_service
from app.services.payos import PayOSCheckout
from app.services.routing_location_service import location_fingerprint, review_location
from test_catalog_verified_sales_search import catalog
from test_external_checkout import checkout
from test_external_claims import claims
from test_external_finance import carrier_finance, confirmed, decision, apply
from test_external_lifecycle import lifecycle
from test_external_refund_postgres import funded_checkout
from test_external_shipping_tariffs import freight
from test_external_stock_issue import stock
from test_local_shipping_checkout_pg import local_target
from test_local_shipping_funding_pg import beneficiary, proceeds
from test_marketplace_postgres_migrations import script
from test_mixed_voucher_reservations_pg import admin_decision_windows, internal_params, mixed_voucher_target, shipping_order_target, shipping_voucher_target
from test_payos_checkout import FixtureRoad, LINK, create_response, signed


@pytest.fixture
def prepaid_driver_target(local_target):
    _, sessions, _, _ = local_target
    with sessions.begin() as db:
        db.execute(text("DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='flower_staging_api') THEN CREATE ROLE flower_staging_api; END IF; END $$"))
        script(db, '20261123_payos_routing_quote.up.sql')
        script(db, '20261129_driver_wallet.up.sql')
    try:
        yield local_target
    finally:
        with sessions.begin() as db:
            db.execute(text('DROP VIEW public.verified_driver_wallet_earnings'))
            db.execute(text('DROP TABLE public.driver_withdrawals, public.driver_bank_accounts, '
                            'public.driver_wallet_credits, public.payos_routing_quotes'))


@pytest.mark.parametrize(('route_meters', 'gross_fee', 'driver_entitlement'), [
    pytest.param(2_000, 9_003, 7_202, id='normal-route'),
    pytest.param(220, 7_203, 5_762, id='short-route'),
])
def test_local_payos_delivery_posts_one_whole_vnd_driver_credit(
        prepaid_driver_target, shipping_order_target, funded_checkout, monkeypatch, tmp_path,
        route_meters, gross_fee, driver_entitlement):
    exercise_prepaid_delivery(prepaid_driver_target, shipping_order_target, funded_checkout, monkeypatch, tmp_path,
                              route_meters=route_meters, gross_fee=gross_fee, driver_entitlement=driver_entitlement)


@pytest.fixture
def prepaid_voucher_target(prepaid_driver_target):
    _, sessions, _, _ = prepaid_driver_target
    with sessions.begin() as db:
        db.execute(text('GRANT UPDATE ON public.deliveries, public.delivery_jobs TO flower_commercial_api'))
        db.execute(text('GRANT INSERT ON public.delivery_events TO flower_commercial_api'))
        script(db, '20261220_local_shipping_payos_test.up.sql')
        script(db, '20261221_local_payos_refund_execution_test.up.sql')
    try:
        yield prepaid_driver_target
    finally:
        with sessions.begin() as db:
            db.execute(text('DROP TRIGGER local_shipping_payos_accounting_required ON public.seller_settlements'))
            db.execute(text('DROP TABLE public.local_shipping_payos_accounting'))
            db.execute(text('DROP FUNCTION public.require_local_shipping_payos_accounting()'))
            # Only this fixture owns these new policy terms. The migration down preserves issued history.
            db.execute(text('DROP FUNCTION public.local_shipping_voucher_method(jsonb)'))


@pytest.mark.parametrize(('source', 'discount'), [('PLATFORM_FUNDED', 9_003), ('PLATFORM_FUNDED', 2_000),
                                                 ('SELLER_FUNDED', 9_003), ('SELLER_FUNDED', 2_000)])
def test_prepaid_shipping_voucher_delivers_and_settles(prepaid_voucher_target, shipping_order_target, funded_checkout,
                                                      monkeypatch, tmp_path, source, discount):
    exercise_prepaid_delivery(prepaid_voucher_target, shipping_order_target, funded_checkout, monkeypatch, tmp_path,
                              source=source, discount=discount)


@pytest.mark.parametrize('ending', ['CANCELLED', 'EXPIRED', 'REFUNDED'])
def test_prepaid_shipping_releases_seller_reservation_once(prepaid_voucher_target, shipping_order_target, funded_checkout,
                                                          monkeypatch, tmp_path, ending):
    exercise_prepaid_delivery(prepaid_voucher_target, shipping_order_target, funded_checkout, monkeypatch, tmp_path,
                              source='SELLER_FUNDED', discount=9_003, ending=ending)


@pytest.mark.parametrize('source', ['PLATFORM_FUNDED', 'SELLER_FUNDED'])
def test_prepaid_shipping_failed_delivery_refunds_and_reverses_funding(
        prepaid_voucher_target, shipping_order_target, funded_checkout, monkeypatch, tmp_path, source):
    exercise_prepaid_delivery(prepaid_voucher_target, shipping_order_target, funded_checkout, monkeypatch, tmp_path,
                              source=source, discount=9_003, ending='FAILED_RETURN')


def test_prepaid_shipping_checkout_serializes_with_seller_withdrawal(
        prepaid_voucher_target, shipping_order_target, funded_checkout, monkeypatch, tmp_path):
    exercise_prepaid_delivery(prepaid_voucher_target, shipping_order_target, funded_checkout, monkeypatch, tmp_path,
                              source='SELLER_FUNDED', discount=9_003, ending='WITHDRAWAL_WINS')


def exercise_prepaid_delivery(prepaid_driver_target, shipping_order_target, funded_checkout, monkeypatch, tmp_path,
                              *, source=None, discount=0, ending='DELIVERED', route_meters=2_000,
                              gross_fee=9_003, driver_entitlement=7_202):
    client, sessions, actor, order_request = prepaid_driver_target
    monkeypatch.setattr(settings, 'road_distance_provider', 'vietmap')
    class PricedRoute(FixtureRoad):
        def route(self, *coordinates, departure_at=None):
            route = super().route(*coordinates, departure_at=departure_at)
            return replace(route, distance_meters=Decimal(route_meters))

    monkeypatch.setattr(routes, '_road_distance_provider', PricedRoute)
    monkeypatch.setattr(payos_routes, 'checkout_available', lambda db, user_id: user_id == 2)
    monkeypatch.setattr(payos_routes, 'reconciliation_available', lambda: True)
    photos = tmp_path / 'delivery_photos'
    photos.mkdir()
    monkeypatch.setattr(settings, 'media_root', tmp_path)
    monkeypatch.setattr(routes, '_MEDIA_DIR', photos)

    with sessions() as db:
        admin = db.get(User, 1)
        for kind, location in (('shop', db.get(Shop, 1)), ('customer-address', db.get(CustomerAddress, order_request['address_id']))):
            review_location(db, admin, kind, location.id, confirmation=(location_fingerprint(kind, location), 'TEST định tuyến đã xác minh'))
    with sessions.begin() as db:
        db.add(User(id=4, full_name='Tài xế TEST', email='driver-prepaid@example.com', password_hash='fixture', role='DRIVER'))
        db.flush()
        driver = DriverProfile(user_id=4, full_name='Tài xế TEST', phone='0900000004', status='AVAILABLE',
                               current_lat=Decimal('21.03'), current_lng=Decimal('105.85'),
                               location_updated_at=datetime.now(timezone.utc).replace(tzinfo=None))
        db.add(driver)
        db.flush()
        driver_id = driver.id

    def checked(response, status=200):
        assert response.status_code == status, response.text
        return response.json()

    actor[0] = 2
    body = order_request | {'payment_method': 'PAYOS'}
    quote_params = internal_params(body) | {'payment_method': 'PAYOS'}
    quote = checked(client.get('/delivery-quote', params=quote_params))
    assert Decimal(quote['total_fee']) == gross_fee
    net_freight = gross_fee - discount
    seller_funded = source == 'SELLER_FUNDED'
    if source:
        now = datetime.now(timezone.utc)
        policy = {'code': 'LOCAL-PAYOS-FREIGHT', 'fulfillment': ['INTERNAL'], 'payment_method': 'PAYOS', 'shop_id': 1,
                  'funding_source': source, 'starts_at': (now - timedelta(minutes=1)).isoformat(),
                  'ends_at': (now + timedelta(hours=1)).isoformat(), 'fixed_vnd': discount, 'budget_vnd': discount,
                  'usage_limit': 1, 'per_customer_limit': 1}
        if not seller_funded and discount == 9_003:
            from app.services import local_shipping_vouchers

            with monkeypatch.context() as other_profile, sessions() as db:
                other_profile.setattr(settings, 'commercial_finance_approval_mode', 'MULTI_ADMIN')
                assert not local_shipping_vouchers.prepaid_available(db)
        if seller_funded:
            actor[0] = 3
            issued = client.post('/seller/shipping-vouchers', json=policy)
        else:
            actor[0] = 1
            issued = confirmed(funded_checkout, '/api/v1/admin/shipping-vouchers', policy)[0]
        assert checked(issued, 201)['version'] == 'shipping-local-prepaid-v1'
        actor[0] = 2
        cod_quote = checked(client.get('/delivery-quote', params=quote_params | {'payment_method': 'COD'}))
        assert cod_quote['shipping_voucher_proof']['payment_method'] == 'COD'
        assert quote['shipping_voucher_proof']['payment_method'] == 'PAYOS'
        preview_ok = checked(client.post('/orders/mixed/shipping-voucher-preview', json={
            'voucher_code': policy['code'], 'proofs': [quote['shipping_voucher_proof']],
        }))
        assert preview_ok['voucher']['payment_method'] == 'PAYOS'
        assert preview_ok['groups'][0]['payment_method'] == 'PAYOS'
        assert client.post('/orders/mixed/shipping-voucher-preview', json={
            'voucher_code': policy['code'], 'proofs': [cod_quote['shipping_voucher_proof']],
        }).status_code == 422
        assert client.post('/orders/mixed/shipping-voucher-holds', json={
            'hold_id': str(uuid4()), 'voucher_code': policy['code'], 'proofs': [cod_quote['shipping_voucher_proof']],
            'expected_discounts_vnd': {'1:INTERNAL': discount},
        }).status_code == 422
        stripped_proof = {k: v for k, v in quote['shipping_voucher_proof'].items() if k != 'payment_method'}
        assert client.post('/orders/mixed/shipping-voucher-preview', json={
            'voucher_code': policy['code'], 'proofs': [stripped_proof],
        }).status_code == 409
        # P2-1 & P2-2: unbound proof rejected for PAYOS policy; WALLET quote omits INTERNAL shipping proof
        unbound_quote = checked(client.get('/delivery-quote', params={k: v for k, v in quote_params.items() if k != 'payment_method'}))
        assert 'payment_method' not in unbound_quote['shipping_voucher_proof']
        assert client.post('/orders/mixed/shipping-voucher-preview', json={
            'voucher_code': policy['code'], 'proofs': [unbound_quote['shipping_voucher_proof']],
        }).status_code == 422
        wallet_quote = checked(client.get('/delivery-quote', params=quote_params | {'payment_method': 'WALLET'}))
        assert wallet_quote.get('shipping_voucher_proof') is None
        hold_id = str(uuid4())
        hold = checked(client.post('/orders/mixed/shipping-voucher-holds', json={
            'hold_id': hold_id, 'voucher_code': policy['code'], 'proofs': [quote['shipping_voucher_proof']],
            'expected_discounts_vnd': {'1:INTERNAL': discount},
        }), 201)
        assert hold['groups'][0]['payment_method'] == 'PAYOS'
        discounts = {'shipping_voucher_hold_id': hold_id, 'voucher_code': 'LOCAL-TEST-SHOP', 'platform_voucher_code': 'TEST-M2-FUND'}
        assert client.get('/delivery-quote', params=quote_params | discounts | {'payment_method': 'COD'}).status_code == 422
        body |= discounts
        quote = checked(client.get('/delivery-quote', params=quote_params | discounts))
        if seller_funded:
            no_funds = client.post('/orders/checkout', headers={'Idempotency-Key': uuid4().hex}, json=body | {
                'delivery_quote_token': quote['delivery_quote_token'], 'expected_total': quote['total_amount'],
            })
            assert no_funds.status_code == 409, no_funds.text
            with sessions.begin() as db:
                assert db.scalar(select(Order.id)) is None
                proceeds(db, 55_000 if ending == 'WITHDRAWAL_WINS' else 20_000)
    if ending == 'WITHDRAWAL_WINS':
        with sessions.begin() as db:
            bank_id = beneficiary(db).id
        reached = Event()

        def checkout_while_withdrawal_pending():
            reached.set()
            return client.post('/orders/checkout', headers={'Idempotency-Key': uuid4().hex}, json=body | {
                'delivery_quote_token': quote['delivery_quote_token'], 'expected_total': quote['total_amount'],
            })

        with ThreadPoolExecutor(max_workers=1) as workers:
            with sessions.begin() as db:
                seller_finance_service.request_withdrawal(db, db.get(Seller, 1), bank_id, Decimal(50_000), 'test-prepaid-withdrawal')
                pending = workers.submit(checkout_while_withdrawal_pending)
                assert reached.wait(5) and not pending.done()
            rejected = pending.result(timeout=15)
        assert rejected.status_code == 409, rejected.text
        with sessions() as db:
            assert local_shipping_funding.balance_breakdown(db, 3) == (0, 0)
            assert db.scalar(text("SELECT count(*) FROM orders WHERE status='PENDING_PAYMENT'")) == 0
            assert db.scalar(text("SELECT count(*) FROM wallet_transactions WHERE tx_type='SELLER_WITHDRAWAL_HOLD'")) == 1
        return
    assert Decimal(quote['total_fee']) == net_freight
    order = checked(client.post('/orders/checkout', headers={'Idempotency-Key': uuid4().hex}, json=body | {
        'delivery_quote_token': quote['delivery_quote_token'], 'expected_total': quote['total_amount'],
    }), 201)
    oid, parcel = order['id'], order['seller_orders'][0]['id']
    goods = 360_000 if source else 500_000
    payable = 405_000 if source else 450_000
    total = goods + net_freight
    assert Decimal(order['seller_orders'][0]['seller_payout']) == payable
    assert Decimal(order['total_amount']) == total
    assert order['payment']['status'] == 'PENDING'
    with sessions() as db:
        assert db.get(SellerOrder, parcel).delivery.job is None
        if seller_funded:
            assert local_shipping_funding.balance_breakdown(db, 3) == (discount, 0)

    def check_released(expected):
        with sessions() as db:
            current = db.get(Order, oid)
            assert (current.status, current.payment.status) == ('CANCELLED', expected)
            assert current.items[0].inventory_reservation['released']
            assert local_shipping_funding.balance_breakdown(db, 3) == (0, 0)
            assert db.scalar(text('SELECT count(*) FROM public.local_shipping_voucher_releases')) == 1
            assert db.scalar(text("SELECT count(*) FROM public.local_shipping_funding_events WHERE kind='RELEASE'")) == 1
            assert db.get(SellerSettlement, parcel) is None

    if ending == 'CANCELLED':
        checked(client.post(f'/orders/{oid}/cancel'))
        assert client.post(f'/orders/{oid}/cancel').status_code == 409
        check_released('CANCELLED')
        return

    # The carrier group remains in the cart while the local prepaid group is pending.
    carrier = shipping_order_target[4]
    carrier_quote = checked(client.post('/orders/external/quote', json=carrier))
    carrier = carrier | {'delivery_quote_token': carrier_quote['delivery_quote_token'], 'expected_total': carrier_quote['total_amount']}
    carrier_request = {'Idempotency-Key': uuid4().hex}
    blocked = client.post('/orders/checkout', headers=carrier_request, json=carrier)
    assert blocked.status_code == 409 and blocked.json()['detail'] == 'PAYOS_PENDING_ORDER_EXISTS'
    assert client.get('/orders/checkout/recovery', headers=carrier_request).json() == {'order_id': None}

    key = secrets.token_hex(32)
    link_requests = []
    carrier_link = uuid4().hex

    def transport(method, path, data, headers):
        if ending == 'EXPIRED' and method == 'GET':
            return signed(key, dict(id=LINK, orderCode=link_requests[0]['orderCode'], amount=total, amountPaid=0,
                                    amountRemaining=total, status='EXPIRED', transactions=[]))
        assert (method, path) == ('POST', '/v2/payment-requests')
        link_requests.append(data)
        return create_response(key, data, LINK if len(link_requests) == 1 else carrier_link)

    monkeypatch.setattr(payos_routes, 'gateway', lambda order_id=None: PayOSCheckout(
        'fixture', 'fixture', key, f'https://frontend.example.com/orders/{order_id}/payment' if order_id else '', transport))
    assert checked(client.post(f'/orders/{oid}/payments/payos'))['status'] == 'PENDING'
    assert link_requests[0]['amount'] == total
    assert link_requests[0]['returnUrl'] == link_requests[0]['cancelUrl'] == f'https://frontend.example.com/orders/{oid}/payment'
    if ending == 'EXPIRED':
        assert client.post(f'/orders/{oid}/cancel').status_code == 409
        actor[0] = 1
        expired = confirmed(funded_checkout, f'/api/v1/admin/orders/{oid}/payments/payos/reconcile', {})[0]
        checked(expired)
        check_released('CANCELLED')
        return
    notice = signed(key, dict(orderCode=link_requests[0]['orderCode'], amount=total, currency='VND',
                               paymentLinkId=LINK, code='00', reference='TEST-DRIVER-PREPAID-FLOW'))
    assert client.post('/payments/payos/webhook', json=notice).status_code == 204
    assert client.post('/payments/payos/webhook', json=notice).status_code == 204
    if ending == 'REFUNDED':
        assert client.post(f'/orders/{oid}/cancel').status_code == 409
        actor[0] = 1
        request = {'kind': 'REFUND', 'reason': 'CUSTOMER_RETURN', 'evidence_ref': 'TEST-local-paid-cancel',
                   'goods': goods, 'freight': net_freight, 'seller_share': 0, 'channel': 'PAYOS',
                   'funded_by': 'PLATFORM', 'cancel_unfulfilled': True}
        refund = checked(client.post(f'/api/v1/admin/finance/parcels/{parcel}/reconciliation', json=request,
                                     headers={'Idempotency-Key': uuid4().hex}), 201)
        assert decision(funded_checkout, refund['id'], 'APPLIED', total)[0].status_code == 409
        applied, raw, headers = apply(funded_checkout, refund['id'], total)
        assert Decimal(applied.json()['outcome']['amount']) == total
        checked(client.post(f'/api/v1/admin/finance/reconciliation/{refund["id"]}/decision', content=raw, headers=headers))
        check_released('REFUNDED')
        return
    settle_url = f'/api/v1/admin/finance/settlements/{parcel}'
    settlement = {'custody': 'PLATFORM', 'evidence_ref': 'TEST-prepaid-driver-reconciled',
                  'shipping_cost': driver_entitlement, 'confirmed_amount': total}
    actor[0] = 1
    assert confirmed(funded_checkout, settle_url, settlement)[0].status_code == 409
    actor[0] = 3
    for status in ('CONFIRMED', 'PREPARING', 'READY'):
        checked(client.patch(f'/seller/orders/{parcel}/status', params={'status': status}))
    with sessions() as db:
        job_id = db.get(SellerOrder, parcel).delivery.job.id

    route = f'/drivers/jobs/{job_id}'
    actor[0] = 1
    checked(client.post(f'/admin/delivery-jobs/{job_id}/assign', json={'driver_id': driver_id}))
    actor[0] = 4
    assert checked(client.post(route + '/accept'))['cod'] is None
    checked(client.post(route + '/arrived-shop'))
    image_bytes = BytesIO()
    Image.new('RGB', (3, 3), color='red').save(image_bytes, format='PNG')
    evidence = ('proof.png', image_bytes.getvalue(), 'image/png')
    for _ in range(2):
        checked(client.post(route + '/photos', data={'phase': 'PICKUP', 'latitude': '21.03', 'longitude': '105.85'},
                            files={'file': evidence}), 201)
    assert client.post(route + '/cod-advance', data={'amount': 500_000}, files={'evidence_file': evidence}).status_code == 409
    checked(client.post(route + '/picked-up'))
    checked(client.post(route + '/arrived-customer'))
    if ending == 'FAILED_RETURN':
        checked(client.post(route + '/photos', data={'phase': 'FAILED_CALL', 'latitude': '21.04', 'longitude': '105.86'},
                            files={'file': evidence}), 201)
        checked(client.post(route + '/failed-attempt', json={'reason_code': 'RECIPIENT_UNAVAILABLE', 'contact_outcome': 'NO_ANSWER'}))
        photo = checked(client.post(route + '/photos', data={'phase': 'RETURN_TO_SHOP', 'latitude': '21.03', 'longitude': '105.85'},
                                    files={'file': evidence}), 201)
        checked(client.post(route + '/complete-return'))
        assert client.post(route + '/cod-collection', data={'amount': total}, files={'evidence_file': evidence}).status_code == 409
        actor[0] = 3
        incident = f'/delivery-incidents/{parcel}'
        request = checked(client.post(incident + '/request', json={'kind': 'CANCEL_REFUND', 'reason': 'Fixture hàng đã hoàn về Shop'}))
        refund = {'request_id': request['id'], 'goods': goods, 'freight': net_freight,
                  'reason': 'CUSTOMER_RETURN', 'evidence': 'TEST-return-inspection'}
        actor[0] = 1
        assert client.post(incident + '/failed-refund', json=refund).status_code == 409
        actor[0] = 3
        checked(client.post(incident + '/return-inspection', json={'photo_id': photo['id'], 'condition': 'GOOD', 'reason': 'Fixture đã kiểm hàng'}))
        actor[0] = 1
        case = checked(client.post(incident + '/failed-refund', json=refund))
        applied, _, _ = apply(funded_checkout, case['id'], total)
        reversal_field = 'local_shipping_seller_reversed_vnd' if seller_funded else 'local_shipping_platform_reversed_vnd'
        assert applied.json()['outcome'][reversal_field] == discount
        with sessions() as db:
            current = db.get(Order, oid)
            assert (current.status, current.payment.status) == ('FAILED', 'REFUNDED')
            assert driver_wallet.summary(db, driver_id)['credited'] == 0
            assert db.scalar(select(DriverEarning.id).where(DriverEarning.delivery_job_id == job_id)) is None
            assert db.get(SellerSettlement, parcel) is None
            assert local_shipping_funding.balance_breakdown(db, 3) == (0, 0)
        return
    actor[0] = 2
    otp = checked(client.get(f'/orders/{oid}/delivery-otp'))['jobs'][0]['otp_code']
    actor[0] = 4
    for _ in range(2):
        checked(client.post(route + '/photos', data={'phase': 'DELIVERY', 'latitude': '21.04', 'longitude': '105.86'},
                            files={'file': evidence}), 201)
    completion = {'otp': otp, 'latitude': 21.04, 'longitude': 105.86}
    assert checked(client.post(route + '/complete', json=completion))['cod'] is None
    assert client.post(route + '/complete', json=completion).status_code == 409
    assert client.post(route + '/cod-collection', data={'amount': total}, files={'evidence_file': evidence}).status_code == 409

    with sessions() as db:
        observed = db.get(Order, oid)
        assert (observed.status, observed.payment.status, observed.payment.amount) == ('DELIVERED', 'PAID', total)
        earning = db.scalars(select(DriverEarning).where(DriverEarning.delivery_job_id == job_id)).one()
        assert (earning.delivery_fee, earning.driver_amount, earning.platform_amount) == (gross_fee, driver_entitlement, gross_fee - driver_entitlement)
        assert db.get(DriverProfile, driver_id).total_earnings == driver_entitlement
        assert driver_wallet.summary(db, driver_id)['credited'] == driver_entitlement
        assert db.execute(text('SELECT amount,payment_method FROM public.driver_wallet_credits')).one() == (driver_entitlement, 'PAYOS')
        assert not db.scalars(select(DeliveryEvent.id).where(DeliveryEvent.delivery_job_id == job_id,
                                                             DeliveryEvent.event_type.like('COD_%'))).all()

    actor[0] = 1
    assert confirmed(funded_checkout, settle_url, settlement | {'custody': 'DIRECT'})[0].status_code == 409
    today = datetime.now(timezone(timedelta(hours=7))).date()
    report_query = {'start': (today - timedelta(days=1)).isoformat(), 'end': (today + timedelta(days=1)).isoformat()}
    if source:
        candidates = checked(client.get('/api/v1/admin/finance/settlements'))
        candidate = next(row for row in candidates if row['seller_order_id'] == parcel)
        assert candidate['can_settle'] and candidate['prepaid_driver_entitlement_vnd'] == driver_entitlement
        reversal_field = 'local_shipping_seller_reversed_vnd' if seller_funded else 'local_shipping_platform_reversed_vnd'
        request = {'kind': 'REFUND', 'reason': 'CUSTOMER_RETURN', 'evidence_ref': 'TEST-freight-funding-only',
                   'goods': 0, 'freight': 0, 'seller_share': 0, 'channel': 'PAYOS', 'funded_by': 'PLATFORM', reversal_field: 1_000}
        case_url = f'/api/v1/admin/finance/parcels/{parcel}/reconciliation'
        pending = checked(client.post(case_url, json=request, headers={'Idempotency-Key': uuid4().hex}), 201)
        candidate = next(row for row in checked(client.get('/api/v1/admin/finance/settlements'))
                         if row['seller_order_id'] == parcel)
        report = checked(client.get('/api/v1/admin/mis/finance', params=report_query))
        row, = (row for row in report['rows'] if row['order_id'] == oid)
        assert not candidate['can_settle'] and row['revenue_stage'] == 'RECONCILIATION'
        assert row['settlement_blocked_reason'] == candidate['settlement_blocked_reason']
        assert confirmed(funded_checkout, settle_url, settlement)[0].status_code == 409
        checked(decision(funded_checkout, pending['id'], 'REJECTED', None, reason='EVIDENCE_REJECTED')[0])
    if not source:
        ship_case = checked(client.post(f'/api/v1/admin/finance/parcels/{parcel}/reconciliation',
                                    headers={'Idempotency-Key': uuid4().hex}, json={
        'kind': 'SHIPPING', 'reason': 'CARRIER_INVOICE', 'evidence_ref': 'TEST-local-prepaid-driver-cost', 'actual': driver_entitlement,
    }), 201)
        shipping_decision, _, _ = confirmed(funded_checkout, f'/api/v1/admin/finance/reconciliation/{ship_case["id"]}/decision', {
            'status': 'APPLIED', 'reason': 'EVIDENCE_VERIFIED', 'evidence_ref': 'TEST-driver-cost-verified',
        })
        checked(shipping_decision)
    result, raw, headers = confirmed(funded_checkout, settle_url, settlement)
    assert Decimal(checked(result)['credit']) == payable
    assert Decimal(checked(client.post(settle_url, content=raw, headers=headers))['credit']) == payable
    with sessions() as db:
        settled = db.get(SellerSettlement, parcel)
        assert (settled.custody, settled.shipping_charge, settled.shipping_cost) == ('PLATFORM', net_freight, driver_entitlement)
        assert (settled.goods, settled.commission, settled.credit) == (goods, 45_000 if source else 50_000, payable)
        assert db.scalars(select(WalletTransaction.amount).where(WalletTransaction.reference_id == str(parcel),
                                                                 WalletTransaction.tx_type == 'SELLER_SETTLEMENT')).all() == [payable]
        if seller_funded:
            assert local_shipping_funding.balance_breakdown(db, 3) == (0, discount)
        assert driver_wallet.summary(db, driver_id)['credited'] == driver_entitlement
    report = checked(client.get('/api/v1/admin/mis/finance', params=report_query))
    row, = (row for row in report['rows'] if row['order_id'] == oid)
    assert (Decimal(row['collected_allocated_vnd']), Decimal(row['shipping_cost_vnd'])) == (total, driver_entitlement)
    assert Decimal(row['platform_shipping_revenue_vnd']) - Decimal(row['platform_shipping_cost_vnd']) == (
        net_freight + (discount if seller_funded else 0) - driver_entitlement)
    assert Decimal(row['cod_pending_vnd']) == Decimal(row['cod_unconfirmed_vnd']) == 0

    if source:
        if discount == 2_000:
            # BL-320: before reversing 1,000 VND subsidy, 7,003 freight + 2,000 subsidy - 7,202 Driver = 1,801 max.
            no_reversal = {k: v for k, v in request.items() if k != reversal_field}
            for blocked_freight, expected_shortfall in ((1_802, 1), (7_003, 5_202)):
                blocked = client.post(case_url, json=no_reversal | {'freight': blocked_freight},
                                      headers={'Idempotency-Key': uuid4().hex})
                assert blocked.status_code == 409, blocked.text
                detail = blocked.json()['detail']
                assert detail['code'] == 'PAYOS_FREIGHT_REFUND_FUNDING_CONFLICT'
                assert detail['shortfall_vnd'] == expected_shortfall
                assert detail['compensation_status'] == 'REQUIRES_OWNER_FUNDING_SOURCE'
                assert detail['platform_ledger_available'] is False
            allowed = checked(client.post(case_url, json=no_reversal | {'freight': 1_801},
                                          headers={'Idempotency-Key': uuid4().hex}), 201)
            assert decision(funded_checkout, allowed['id'], 'REJECTED', None, reason='EVIDENCE_REJECTED')[0].status_code == 200
        case = checked(client.post(case_url, json=request, headers={'Idempotency-Key': uuid4().hex}), 201)
        assert decision(funded_checkout, case['id'], 'APPLIED', 0)[0].status_code == 409
        checked(decision(funded_checkout, case['id'], 'APPROVED', 0)[0])
        applied, raw, headers = decision(funded_checkout, case['id'], 'APPLIED', 0)
        assert checked(applied)['outcome'][reversal_field] == 1_000
        checked(client.post(f'/api/v1/admin/finance/reconciliation/{case["id"]}/decision', content=raw, headers=headers))
        with sessions() as db:
            assert db.get(Order, oid).payment.status == 'PAID'
            assert driver_wallet.summary(db, driver_id)['credited'] == driver_entitlement
            if seller_funded:
                assert local_shipping_funding.balance_breakdown(db, 3) == (0, discount - 1_000)
        if discount == 2_000:
            check_refund_after_funding_reversal(funded_checkout, case_url, request, reversal_field,
                                                parcel, monkeypatch, tmp_path)
            with sessions() as db:
                assert db.get(Order, oid).payment.status == 'PAID'
                assert db.get(SellerSettlement, parcel).credit == payable
                assert driver_wallet.summary(db, driver_id)['credited'] == driver_entitlement
                if seller_funded:
                    assert local_shipping_funding.balance_breakdown(db, 3) == (0, 1_000)
                cases = db.scalars(select(FinancialCase).where(FinancialCase.parcel_id == parcel)).all()
                assert [(row.details['freight'], row.outcome[reversal_field]) for row in cases
                        if row.status == 'APPLIED'] == [('0.00', 1_000)]
                assert all(row.status != 'PENDING' for row in cases)

    actor[0] = 2
    carrier_order = checked(client.post('/orders/checkout', headers=carrier_request, json=carrier), 201)
    carrier_id = carrier_order['id']
    assert carrier_id != oid and carrier_order['seller_orders'][0]['fulfillment_method'] == 'EXTERNAL'
    assert checked(client.post(f'/orders/{carrier_id}/payments/payos'))['status'] == 'PENDING'
    assert len(link_requests) == 2
    assert link_requests[1]['returnUrl'] == link_requests[1]['cancelUrl'] == f'https://frontend.example.com/orders/{carrier_id}/payment'
    carrier_amount = link_requests[-1]['amount']
    assert carrier_amount == Decimal(carrier_quote['total_amount'])
    carrier_receipt = signed(key, dict(orderCode=link_requests[-1]['orderCode'], amount=carrier_amount, currency='VND',
                                      paymentLinkId=carrier_link, code='00', reference='TEST-PREPAID-SECOND-GROUP'))
    for event in (carrier_receipt, notice, carrier_receipt):
        assert client.post('/payments/payos/webhook', json=event).status_code == 204
    with sessions() as db:
        assert db.get(Order, oid).payment.amount == total
        assert db.get(Order, carrier_id).payment.status == 'PAID'
        assert db.get(Order, carrier_id).seller_orders[0].delivery is None
        applied = db.execute(text("""
            SELECT attempt.order_id, receipt.amount_vnd
            FROM public.external_payment_attempts attempt
            JOIN public.external_payment_receipts receipt ON receipt.attempt_id=attempt.id
            WHERE receipt.disposition='APPLIED'
        """)).all()
        assert dict(applied) == {oid: total, carrier_id: carrier_amount} and len(applied) == 2
        assert db.scalars(select(WalletTransaction.amount).where(WalletTransaction.reference_id == str(parcel),
                                                                 WalletTransaction.tx_type == 'SELLER_SETTLEMENT')).all() == [payable]

def check_refund_after_funding_reversal(target, form_url, original, reversal_field, parcel_id,
                                       monkeypatch, tmp_path):
    client, _, _, actor, _ = target
    # 7,003 customer freight + 1,000 retained subsidy - 7,202 Driver = 801 VND.
    refund = {key: value for key, value in original.items() if key != reversal_field}

    def submit(freight, key):
        return client.post(form_url, json=refund | {'freight': freight}, headers={'Idempotency-Key': key})

    def denied(response, shortfall=None):
        assert response.status_code == 409
        detail = response.json()['detail']
        assert detail['code'] == 'PAYOS_FREIGHT_REFUND_FUNDING_CONFLICT'
        assert detail['compensation_status'] == 'REQUIRES_OWNER_FUNDING_SOURCE'
        assert detail['platform_ledger_available'] is False
        if shortfall is not None:
            assert detail['shortfall_vnd'] == shortfall

    actor[0] = 3
    assert submit(801, uuid4().hex).status_code == 403
    actor[0] = 1
    denied(submit(802, uuid4().hex), shortfall=1)
    denied(submit(7_003, uuid4().hex), shortfall=6_202)
    start = Barrier(2)
    keys = [uuid4().hex, uuid4().hex]

    def compete(key):
        start.wait(timeout=5)
        return submit(401, key)

    with ThreadPoolExecutor(max_workers=2) as workers:
        attempts = list(zip(keys, workers.map(compete, keys), strict=True))
    assert sorted(result.status_code for _, result in attempts) == [201, 409]
    denied(next(result for _, result in attempts if result.status_code == 409))
    key, first = next((key, result.json()) for key, result in attempts if result.status_code == 201)
    assert first['parcel_id'] == parcel_id
    assert submit(401, key).json()['id'] == first['id']
    assert submit(400, key).status_code == 409
    assert decision(target, first['id'], 'REJECTED', None, reason='EVIDENCE_REJECTED')[0].status_code == 200

    exact = submit(801, uuid4().hex)
    assert exact.status_code == 201
    denied(submit(1, uuid4().hex))
    # BL-317: bank execution state machine for local prepaid payOS refunds
    case_id = exact.json()['id']
    assert decision(target, case_id, 'APPROVED', 801)[0].status_code == 200
    # Duplicate PROCESSING with same actor+evidence+reason is idempotent; conflicting evidence or reason fails 409
    assert decision(target, case_id, 'PROCESSING', None, reason='EVIDENCE_INCOMPLETE', evidence_ref='TEST-BANK-PROC-1')[0].status_code == 200
    assert decision(target, case_id, 'PROCESSING', None, reason='EVIDENCE_INCOMPLETE', evidence_ref='TEST-BANK-PROC-1')[0].status_code == 200
    assert decision(target, case_id, 'PROCESSING', None, reason='EVIDENCE_INCOMPLETE', evidence_ref='TEST-BANK-PROC-OTHER')[0].status_code == 409
    assert decision(target, case_id, 'PROCESSING', None, reason='EVIDENCE_REJECTED', evidence_ref='TEST-BANK-PROC-1')[0].status_code == 409
    # UNKNOWN keeps reservation held, blocks rejection and duplicate cash refund requests
    assert decision(target, case_id, 'UNKNOWN', None, reason='EVIDENCE_INCOMPLETE', evidence_ref='TEST-BANK-TIMEOUT')[0].status_code == 200
    assert decision(target, case_id, 'REJECTED', None, reason='EVIDENCE_REJECTED')[0].status_code == 409
    assert submit(1, uuid4().hex).status_code == 409
    # RBAC: Seller cannot transition bank state
    actor[0] = 3
    assert client.post(
        f'/api/v1/admin/finance/reconciliation/{case_id}/decision',
        json={'status': 'FAILED_VERIFIED', 'reason': 'NOT_EXECUTED', 'evidence_ref': 'TEST-BANK-FAIL'},
    ).status_code == 403
    actor[0] = 1
    # FAILED_VERIFIED requires NOT_EXECUTED, immutable proof image + bank ref + exact amount, blocks APPLIED, unlocks REJECTED
    from test_external_finance import image as proof_image
    proof_b64 = proof_image()
    assert decision(target, case_id, 'FAILED_VERIFIED', None, reason='EVIDENCE_REJECTED', evidence_ref='TEST-BANK-FAIL')[0].status_code == 422
    # Arbitrary evidence_ref without proof image/ref/amount must be rejected (BL-317)
    assert decision(target, case_id, 'FAILED_VERIFIED', None, reason='NOT_EXECUTED', evidence_ref='TEST-BANK-FAIL')[0].status_code == 422
    # Wrong amount must be rejected
    assert decision(target, case_id, 'FAILED_VERIFIED', 800, reason='NOT_EXECUTED', evidence_ref='TEST-BANK-FAIL',
                    movement_ref='bank-fail-ref-1', transfer_image=proof_b64)[0].status_code == 422
    def verify():
        return decision(target, case_id, 'FAILED_VERIFIED', 801, reason='NOT_EXECUTED',
                        evidence_ref='TEST-BANK-FAIL', movement_ref='bank-fail-ref-1', transfer_image=proof_b64)[0]

    if reversal_field == 'local_shipping_platform_reversed_vnd':
        exercise_failed_refund_proof_recovery(target, case_id, verify, monkeypatch, tmp_path)
    verified = verify()
    assert verified.status_code == 200, verified.text
    # Idempotent replay with same proof succeeds; conflicting bank ref or proof image fails 409
    assert decision(target, case_id, 'FAILED_VERIFIED', 801, reason='NOT_EXECUTED', evidence_ref='TEST-BANK-FAIL',
                    movement_ref='bank-fail-ref-1', transfer_image=proof_b64)[0].status_code == 200
    assert decision(target, case_id, 'FAILED_VERIFIED', 801, reason='NOT_EXECUTED', evidence_ref='TEST-BANK-FAIL',
                    movement_ref='bank-fail-ref-other', transfer_image=proof_b64)[0].status_code == 409
    from base64 import b64encode
    other_buf = BytesIO()
    Image.new('RGB', (3, 3), color='blue').save(other_buf, format='PNG')
    other_b64 = b64encode(other_buf.getvalue()).decode('ascii')
    assert decision(target, case_id, 'FAILED_VERIFIED', 801, reason='NOT_EXECUTED', evidence_ref='TEST-BANK-FAIL',
                    movement_ref='bank-fail-ref-1', transfer_image=other_b64)[0].status_code == 409
    assert client.get(f'/api/v1/admin/finance/reconciliation/{case_id}/failed-evidence').status_code == 200
    assert decision(target, case_id, 'APPLIED', 801, reason='EVIDENCE_VERIFIED', evidence_ref='TEST-BANK-RETRY')[0].status_code == 409
    assert decision(target, case_id, 'REJECTED', None, reason='EVIDENCE_REJECTED')[0].status_code == 200


def exercise_failed_refund_proof_recovery(target, case_id, verify, monkeypatch, tmp_path):
    from fastapi import HTTPException
    from sqlalchemy.orm import Session
    from app.api import seller_finance
    from app.models import SellerFinanceEvent
    from app.services import refund_failure_proof

    client, sessions, _, _, _ = target
    proof_dir = tmp_path / 'failure-proofs'
    proof_dir.mkdir()
    monkeypatch.setattr(seller_finance, '_MEDIA_DIR', proof_dir)
    prefix = f'finance_refund_proof_{case_id}_'
    read_path = f'/api/v1/admin/finance/reconciliation/{case_id}/failed-evidence'
    def event_ref():
        with sessions() as db:
            return db.scalar(select(SellerFinanceEvent.evidence_ref).where(
                SellerFinanceEvent.subject_type == 'RECONCILE',
                SellerFinanceEvent.subject_id == case_id,
                SellerFinanceEvent.action == 'FAILED_VERIFIED'))

    def failed_io(*_args, **_kwargs):
        raise OSError('Fixture filesystem failure')

    def failed_db(*_args, **_kwargs):
        raise HTTPException(503, 'Fixture database failure')

    flush = Session.flush

    def fail_flush(db, *args, **kwargs):
        if any(isinstance(row, SellerFinanceEvent) and row.action == 'FAILED_VERIFIED' for row in db.new):
            failed_db()
        return flush(db, *args, **kwargs)

    for owner, attribute, failure in (
        (refund_failure_proof.tempfile, 'NamedTemporaryFile', failed_io),
        (refund_failure_proof.os, 'fsync', failed_io),
        (refund_failure_proof.os, 'link', failed_io),
        (refund_failure_proof, 'sync_directory', failed_io),
        (seller_finance.finance, 'event', failed_db),
        (Session, 'flush', fail_flush),
    ):
        with monkeypatch.context() as fault:
            fault.setattr(owner, attribute, failure)
            assert verify().status_code == 503
        assert event_ref() is None
        assert client.get(read_path).status_code == 404
        assert not list(proof_dir.glob(f'{prefix}*'))

    commit = Session.commit

    def fail_commit(db):
        if db.info.get('failed_refund_proof_case') == case_id:
            assert len(list(proof_dir.glob(f'{prefix}*.proof'))) == 1
            failed_db()
        return commit(db)

    with monkeypatch.context() as fault:
        fault.setattr(Session, 'commit', fail_commit)
        assert verify().status_code == 503
    assert event_ref() is None and not list(proof_dir.glob(f'{prefix}*'))

    # Model a killed worker after staging or publication, before the DB commit.
    other = proof_dir / ('finance_refund_proof_' + '0' * 32 + '_' + 'c' * 64 + '.proof')
    other.write_bytes(b'independent fixture proof')
    (proof_dir / f'{prefix}a1b2c3d4.stage').write_bytes(b'unpublished stage')
    (proof_dir / (prefix + 'b' * 64 + '.proof')).write_bytes(b'rolled-back proof')

    def ambiguous_commit(db):
        commit(db)
        if db.info.get('failed_refund_proof_case') == case_id:
            failed_db()

    with monkeypatch.context() as fault:
        fault.setattr(Session, 'commit', ambiguous_commit)
        assert verify().status_code == 503
    reference = event_ref()
    assert reference and reference.startswith('failed-proof:')
    kept = proof_dir / (prefix + reference.removeprefix('failed-proof:') + '.proof')
    assert list(proof_dir.glob(f'{prefix}*')) == [kept]
    assert other.read_bytes() == b'independent fixture proof'
    assert client.get(read_path).status_code == 200
