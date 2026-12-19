"""Local prepaid checkout and Driver earnings on the disposable Commercial TEST database."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import secrets
from uuid import uuid4

from PIL import Image
import pytest
from sqlalchemy import select, text

from app.api import payos_routes, routes
from app.config import settings
from app.models import (CustomerAddress, DeliveryEvent, DriverEarning, DriverProfile, Order,
                        SellerOrder, SellerSettlement, Shop, User, WalletTransaction)
from app.services import driver_wallet
from app.services.payos import PayOSCheckout
from app.services.routing_location_service import location_fingerprint, review_location
from test_catalog_verified_sales_search import catalog
from test_external_checkout import checkout
from test_external_claims import claims
from test_external_finance import carrier_finance, confirmed
from test_external_lifecycle import lifecycle
from test_external_refund_postgres import funded_checkout
from test_external_shipping_tariffs import freight
from test_external_stock_issue import stock
from test_local_shipping_checkout_pg import local_target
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


def test_local_payos_delivery_posts_one_whole_vnd_driver_credit(
        prepaid_driver_target, shipping_order_target, funded_checkout, monkeypatch, tmp_path):
    client, sessions, actor, order_request = prepaid_driver_target
    monkeypatch.setattr(settings, 'road_distance_provider', 'vietmap')
    monkeypatch.setattr(routes, '_road_distance_provider', FixtureRoad)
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
    quote = checked(client.get('/delivery-quote', params=internal_params(body) | {'payment_method': 'PAYOS'}))
    assert Decimal(quote['total_fee']) == 9_003
    order = checked(client.post('/orders/checkout', headers={'Idempotency-Key': uuid4().hex}, json=body | {
        'delivery_quote_token': quote['delivery_quote_token'], 'expected_total': quote['total_amount'],
    }), 201)
    oid, parcel = order['id'], order['seller_orders'][0]['id']
    payable = 450_000
    assert Decimal(order['seller_orders'][0]['seller_payout']) == payable
    assert Decimal(order['total_amount']) == 509_003
    assert order['payment']['status'] == 'PENDING'
    with sessions() as db:
        assert db.get(SellerOrder, parcel).delivery.job is None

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
        assert (method, path) == ('POST', '/v2/payment-requests')
        link_requests.append(data)
        return create_response(key, data, LINK if len(link_requests) == 1 else carrier_link)

    monkeypatch.setattr(payos_routes, 'gateway', lambda order_id=None: PayOSCheckout(
        'fixture', 'fixture', key, f'https://frontend.example.com/orders/{order_id}/payment' if order_id else '', transport))
    assert checked(client.post(f'/orders/{oid}/payments/payos'))['status'] == 'PENDING'
    assert link_requests[0]['amount'] == 509_003
    assert link_requests[0]['returnUrl'] == link_requests[0]['cancelUrl'] == f'https://frontend.example.com/orders/{oid}/payment'
    notice = signed(key, dict(orderCode=link_requests[0]['orderCode'], amount=509_003, currency='VND',
                               paymentLinkId=LINK, code='00', reference='TEST-DRIVER-PREPAID-FLOW'))
    assert client.post('/payments/payos/webhook', json=notice).status_code == 204
    settle_url = f'/api/v1/admin/finance/settlements/{parcel}'
    settlement = {'custody': 'PLATFORM', 'evidence_ref': 'TEST-prepaid-driver-reconciled',
                  'shipping_cost': 7_202, 'confirmed_amount': 509_003}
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
    actor[0] = 2
    otp = checked(client.get(f'/orders/{oid}/delivery-otp'))['jobs'][0]['otp_code']
    actor[0] = 4
    for _ in range(2):
        checked(client.post(route + '/photos', data={'phase': 'DELIVERY', 'latitude': '21.04', 'longitude': '105.86'},
                            files={'file': evidence}), 201)
    completion = {'otp': otp, 'latitude': 21.04, 'longitude': 105.86}
    assert checked(client.post(route + '/complete', json=completion))['cod'] is None
    assert client.post(route + '/complete', json=completion).status_code == 409
    assert client.post(route + '/cod-collection', data={'amount': 509_003}, files={'evidence_file': evidence}).status_code == 409

    with sessions() as db:
        observed = db.get(Order, oid)
        assert (observed.status, observed.payment.status, observed.payment.amount) == ('DELIVERED', 'PAID', 509_003)
        earning = db.scalars(select(DriverEarning).where(DriverEarning.delivery_job_id == job_id)).one()
        assert (earning.delivery_fee, earning.driver_amount, earning.platform_amount) == (9_003, 7_202, 1_801)
        assert db.get(DriverProfile, driver_id).total_earnings == 7_202
        assert driver_wallet.summary(db, driver_id)['credited'] == 7_202
        assert db.execute(text('SELECT amount,payment_method FROM public.driver_wallet_credits')).one() == (7_202, 'PAYOS')
        assert not db.scalars(select(DeliveryEvent.id).where(DeliveryEvent.delivery_job_id == job_id,
                                                             DeliveryEvent.event_type.like('COD_%'))).all()

    actor[0] = 1
    assert confirmed(funded_checkout, settle_url, settlement | {'custody': 'DIRECT'})[0].status_code == 409
    ship_case = checked(client.post(f'/api/v1/admin/finance/parcels/{parcel}/reconciliation',
                                    headers={'Idempotency-Key': uuid4().hex}, json={
        'kind': 'SHIPPING', 'reason': 'CARRIER_INVOICE', 'evidence_ref': 'TEST-local-prepaid-driver-cost', 'actual': 7_202,
    }), 201)
    decision, _, _ = confirmed(funded_checkout, f'/api/v1/admin/finance/reconciliation/{ship_case["id"]}/decision', {
        'status': 'APPLIED', 'reason': 'EVIDENCE_VERIFIED', 'evidence_ref': 'TEST-driver-cost-verified',
    })
    checked(decision)
    result, raw, headers = confirmed(funded_checkout, settle_url, settlement)
    assert Decimal(checked(result)['credit']) == payable
    assert Decimal(checked(client.post(settle_url, content=raw, headers=headers))['credit']) == payable
    with sessions() as db:
        settled = db.get(SellerSettlement, parcel)
        assert (settled.custody, settled.shipping_charge, settled.shipping_cost) == ('PLATFORM', 9_003, 7_202)
        assert (settled.goods, settled.commission, settled.credit) == (500_000, 50_000, payable)
        assert db.scalars(select(WalletTransaction.amount)).all() == [payable]
        assert driver_wallet.summary(db, driver_id)['credited'] == 7_202
    today = datetime.now(timezone.utc).date()
    report = checked(client.get('/api/v1/admin/mis/finance', params={'start': (today - timedelta(days=1)).isoformat(),
                                                                    'end': (today + timedelta(days=1)).isoformat()}))
    row, = report['rows']
    assert (Decimal(row['collected_allocated_vnd']), Decimal(row['shipping_cost_vnd'])) == (509_003, 7_202)
    assert Decimal(row['platform_shipping_revenue_vnd']) - Decimal(row['platform_shipping_cost_vnd']) == 1_801
    assert Decimal(row['cod_pending_vnd']) == Decimal(row['cod_unconfirmed_vnd']) == 0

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
        assert db.get(Order, oid).payment.amount == 509_003
        assert db.get(Order, carrier_id).payment.status == 'PAID'
        assert db.get(Order, carrier_id).seller_orders[0].delivery is None
        applied = db.execute(text("""
            SELECT attempt.order_id, receipt.amount_vnd
            FROM public.external_payment_attempts attempt
            JOIN public.external_payment_receipts receipt ON receipt.attempt_id=attempt.id
            WHERE receipt.disposition='APPLIED'
        """)).all()
        assert dict(applied) == {oid: 509_003, carrier_id: carrier_amount} and len(applied) == 2
        assert db.scalars(select(WalletTransaction.amount)).all() == [payable]
