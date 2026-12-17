"""Actual HTTP/SQL tests for one Commercial TEST voucher spanning independent orders."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import Header
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api import routes
from app.auth import current_user
from app.config import settings
from app.models import (Cart, CartItem, CustomerAddress, DeliverySlot, DeliveryZone, Order, Payment,
                        ProductVariant, Shop, User, Voucher, VoucherRedemption)
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_external_lifecycle import lifecycle
from test_external_stock_issue import stock
from test_external_claims import claims
from test_external_finance import carrier_finance
from test_external_refund_postgres import funded_checkout
from test_catalog_verified_sales_search import catalog
from test_marketplace_postgres_migrations import script


@pytest.fixture
def mixed_voucher_target(funded_checkout, monkeypatch):
    client, sessions, _, actor, original = funded_checkout
    base = {key: value for key, value in original.items() if key not in {'voucher_code', 'loyalty_points'}}
    with sessions.begin() as db:
        db.execute(text('CREATE TABLE public.commercial_provenance (data_mode text NOT NULL)'))
        db.execute(text("INSERT INTO public.commercial_provenance VALUES ('TEST')"))
        script(db, '20261217_mixed_voucher_checkout_test.up.sql')
        voucher = db.scalar(select(Voucher).where(Voucher.code == 'TEST-M2-FUND'))
        voucher.scope, voucher.shop_id, voucher.discount_value, voucher.usage_limit = 'PLATFORM', None, 3, 1
        db.get(ProductVariant, 2).shipping_method = 'INTERNAL'
        shop = db.get(Shop, 1)
        shop.latitude, shop.longitude = Decimal('21.03'), Decimal('105.85')
        items = dict(db.execute(select(CartItem.variant_id, CartItem.id)).all())
        db.add_all([CustomerAddress(id=2, customer_id=2, recipient_name='Khách Kiểm Thử',
                    recipient_phone='0900000001', address='14 Đường Kiểm Thử', city=shop.city,
                    latitude=Decimal('21.04'), longitude=Decimal('105.86')),
                    DeliveryZone(shop_id=1, zone_name='TEST', radius_km=10, is_active=True),
                    DeliverySlot(shop_id=1, time_slot='17:00-18:00', capacity=5, is_active=True)])
    actor[0] = 2
    monkeypatch.setattr(settings, 'mixed_checkout_enabled', True)
    monkeypatch.setattr(settings, 'road_distance_provider', 'disabled')
    monkeypatch.setattr(settings, 'delivery_calendar_enabled', False)
    monkeypatch.setattr(routes, '_shop_road_estimate', lambda *args: (Decimal(2), 15))
    internal = {key: value for key, value in base.items() if not key.startswith('external_')}
    internal |= dict(address_id=2, mixed_shop_id=1, cart_item_ids=[items[2]], delivery_type='STANDARD',
                     payment_method='COD', requested_time_slot='17:00-18:00')
    external = base | dict(mixed_shop_id=1, cart_item_ids=[items[1]])
    groups = [dict(shop_id=1, fulfillment='EXTERNAL', cart_item_ids=[items[1]]),
              dict(shop_id=1, fulfillment='INTERNAL', cart_item_ids=[items[2]])]
    plan = dict(plan_id=str(uuid4()), voucher_code='TEST-M2-FUND', expected_discount_vnd=3,
                expected_group_discounts_vnd={'1:EXTERNAL': 2, '1:INTERNAL': 1}, groups=groups)
    try:
        plan['quote_proofs'] = quote_proofs(client, internal, external)
        yield client, sessions, actor, internal, external, plan
    finally:
        with sessions.begin() as db:
            # This test owns the verified disposable database; exercise the guarded down in the tests.
            db.execute(text('DROP TABLE public.mixed_voucher_cancellations, public.mixed_voucher_orders, '
                            'public.mixed_voucher_groups, public.mixed_voucher_plans, public.mixed_voucher_closed_requests, '
                            'public.commercial_provenance'))
            db.execute(text('DROP FUNCTION public.protect_mixed_voucher_history(), public.verify_mixed_voucher_totals(), '
                            'public.verify_mixed_voucher_order(), public.verify_mixed_voucher_cancellation(), '
                            'public.lock_mixed_voucher_lifecycle()'))


RESERVE = '/orders/mixed/voucher-reservations'


def internal_params(body):
    return dict(address_id=body['address_id'], delivery_type='STANDARD', delivery_date=body['requested_delivery_date'],
                time_slot=body['requested_time_slot'], cart_item_ids=','.join(map(str, body['cart_item_ids'])),
                mixed_shop_id=body['mixed_shop_id']) | ({'mixed_voucher_plan_id': body['mixed_voucher_plan_id']}
                                                       if 'mixed_voucher_plan_id' in body else {})


def quote_proofs(client, internal, external, headers=None):
    inside = client.get('/delivery-quote', params=internal_params(internal), headers=headers)
    outside = client.post('/orders/external/quote', json=external, headers=headers)
    assert inside.status_code == outside.status_code == 200, [inside.text, outside.text]
    return {'1:INTERNAL': inside.json()['mixed_voucher_proof'], '1:EXTERNAL': outside.json()['mixed_voucher_proof']}


def test_two_group_orders_take_one_use_and_release_only_after_both_cancel(mixed_voucher_target):
    client, sessions, actor, internal, external, plan = mixed_voucher_target
    swapped = {'1:EXTERNAL': 1, '1:INTERNAL': 2}
    assert client.post(RESERVE, json=plan | {'expected_group_discounts_vnd': swapped}).status_code == 409
    wrong_proof = plan['quote_proofs'] | {'1:EXTERNAL': plan['quote_proofs']['1:INTERNAL']}
    assert client.post(RESERVE, json=plan | {'quote_proofs': wrong_proof}).status_code == 409
    with sessions.begin() as db:
        db.get(ProductVariant, 2).stock_quantity = 0
    assert client.post(RESERVE, json=plan).status_code == 409
    with sessions.begin() as db:
        db.get(ProductVariant, 2).stock_quantity = 20
    created = client.post(RESERVE, json=plan)
    assert created.status_code == 201, created.text
    original = created.json()
    assert [group['discount_vnd'] for group in original['groups']] == [2, 1]
    assert client.post(RESERVE, json=plan | {'groups': list(reversed(plan['groups']))}).json() == original
    assert client.post(RESERVE, json=plan | {'expected_discount_vnd': 4}).status_code == 409
    assert client.post(RESERVE, json=plan | {'plan_id': str(uuid4())}).status_code == 400
    actor[0] = 3
    assert client.post(RESERVE, json=plan).status_code == 403
    actor[0] = 2

    def facts():
        from app.services import commercial_vouchers, mixed_voucher_reservations
        with sessions() as db:
            voucher = db.scalar(select(Voucher).where(Voucher.code == 'TEST-M2-FUND'))
            return (voucher.used_count, commercial_vouchers.effective_usage(db, voucher, 2),
                    mixed_voucher_reservations.exposure(db, voucher.id))

    assert facts() == (0, (1, 1), 3)
    order_ids = {}
    for method, body in [('INTERNAL', internal), ('EXTERNAL', external)]:
        body['mixed_voucher_plan_id'] = plan['plan_id']
        quote = (client.get('/delivery-quote', params=internal_params(body)) if method == 'INTERNAL'
                 else client.post('/orders/external/quote', json=body))
        assert quote.status_code == 200 and quote.json()['eligible'], quote.text
        quote = quote.json()
        assert Decimal(quote['discount_amount']) == (1 if method == 'INTERNAL' else 2)
        body |= dict(expected_total=quote['total_amount'], delivery_quote_token=quote['delivery_quote_token'])
        key = {'Idempotency-Key': uuid4().hex}
        response = client.post('/orders/checkout', json=body, headers=key)
        assert response.status_code == 201, response.text
        order_ids[method] = response.json()['id']
        replay = client.post('/orders/checkout', json=body, headers=key)
        assert replay.status_code == 200 and replay.json()['id'] == order_ids[method]
        assert facts() == (1, (1, 1), 3)

    with sessions() as db:
        assert db.scalar(select(VoucherRedemption.id)) is None
        assert db.scalar(text('SELECT count(*) FROM mixed_voucher_orders')) == 2
        assert db.execute(text('SELECT platform_vnd, seller_vnd FROM commercial_voucher_item_funding '
                               'ORDER BY platform_vnd')).all() == [(1, 0), (2, 0)]
        assert len(db.scalars(select(Payment)).all()) == 2
        assert all(order.voucher_code == 'TEST-M2-FUND' for order in db.scalars(select(Order)))
    with pytest.raises(DBAPIError, match='requires a cancelled order'), sessions.begin() as db:
        db.execute(text("INSERT INTO mixed_voucher_cancellations(plan_id,shop_id,fulfillment) VALUES (:id,1,'INTERNAL')"),
                   {'id': plan['plan_id']})
    first = client.post(f"/orders/{order_ids['EXTERNAL']}/cancel")
    assert first.status_code == 200, first.text
    assert facts() == (1, (1, 1), 1)
    second = client.post(f"/orders/{order_ids['INTERNAL']}/cancel")
    assert second.status_code == 200, second.text
    assert facts() == (0, (0, 0), 0)
    assert client.post(f"/orders/{order_ids['INTERNAL']}/cancel").status_code == 409
    assert facts() == (0, (0, 0), 0)
    with sessions() as db:
        with pytest.raises(DBAPIError, match='Preserve mixed voucher history'):
            script(db, '20261217_mixed_voucher_checkout_test.down.sql')


def test_two_customers_race_for_last_reservation_then_release_unused(mixed_voucher_target, monkeypatch):
    client, sessions, _, internal, external, first = mixed_voucher_target
    with sessions.begin() as db:
        db.add(User(id=4, role='CUSTOMER', full_name='Khách thứ hai TEST',
                    email='second-customer@example.invalid', password_hash='TEST no login'))
        db.flush()
        cart = Cart(user_id=4)
        db.add(cart)
        db.flush()
        items = [CartItem(cart_id=cart.id, product_id=1, variant_id=variant, quantity=1) for variant in (1, 2)]
        db.add_all(items)
        db.flush()
        db.add_all([CustomerAddress(id=address_id + 2, customer_id=4, recipient_name=source.recipient_name,
                    recipient_phone=source.recipient_phone, address=source.address, city=source.city,
                    district=source.district, latitude=source.latitude, longitude=source.longitude)
                    for address_id in (1, 2) for source in [db.get(CustomerAddress, address_id)]])
        second = first | {'plan_id': str(uuid4()), 'groups': [group | {'cart_item_ids': [item.id]}
                          for group, item in zip(first['groups'], items, strict=True)]}
    monkeypatch.setattr(settings, 'commercial_pilot_customer_ids', {2, 4})
    monkeypatch.setattr(routes, 'payos_checkout_available', lambda db, customer_id: customer_id in {2, 4})

    def named_actor(x_test_actor: int = Header()):
        with sessions() as db:
            return db.get(User, x_test_actor)

    client.app.dependency_overrides[current_user] = named_actor
    second['quote_proofs'] = quote_proofs(client, internal | {'address_id': 4, 'cart_item_ids': second['groups'][1]['cart_item_ids']},
        external | {'address_id': 3, 'cart_item_ids': second['groups'][0]['cart_item_ids']}, {'X-Test-Actor': '4'})
    start = Barrier(2, timeout=10)

    def request(actor, payload):
        start.wait()
        return client.post(RESERVE, json=payload, headers={'X-Test-Actor': str(actor)})

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(request, actor, payload) for actor, payload in ((2, first), (4, second))]
        assert sorted(response.result(timeout=20).status_code for response in results) == [201, 400]
    winner, loser = ((2, first), (4, second)) if results[0].result().status_code == 201 else ((4, second), (2, first))
    cancel = f"{RESERVE}/{winner[1]['plan_id']}/cancel"
    assert client.post(cancel, headers={'X-Test-Actor': str(loser[0])}).status_code == 404
    for _ in range(2):
        stopped = client.post(cancel, headers={'X-Test-Actor': str(winner[0])})
        assert stopped.status_code == 200 and all(group['cancelled'] for group in stopped.json()['groups'])
    assert client.post(RESERVE, json=loser[1], headers={'X-Test-Actor': str(loser[0])}).status_code == 201
    with sessions() as db:
        assert db.scalar(select(Voucher.used_count).where(Voucher.code == 'TEST-M2-FUND')) == 0
        assert db.scalar(select(Order.id)) is None
        assert db.execute(text("SELECT has_table_privilege('flower_commercial_api', 'mixed_voucher_plans', 'UPDATE'), "
                               "has_table_privilege('flower_commercial_api', 'mixed_voucher_plans', 'INSERT')")).one() == (False, True)
        with pytest.raises(DBAPIError, match='append-only'):
            db.execute(text('UPDATE public.mixed_voucher_plans SET discount_vnd=1'))


def test_expired_unused_plan_frees_capacity_without_using_a_voucher(mixed_voucher_target, monkeypatch):
    from app.services import mixed_voucher_reservations

    client, sessions, _, _, external, plan = mixed_voucher_target
    with monkeypatch.context() as patch:
        patch.setattr(mixed_voucher_reservations, 'PLAN_TTL', timedelta(milliseconds=30))
        expired = client.post(RESERVE, json=plan)
        assert expired.status_code == 201, expired.text
    with sessions.begin() as db:
        db.execute(text('SELECT pg_sleep(0.05)'))
    quote = client.post('/orders/external/quote', json=external | {'mixed_voucher_plan_id': plan['plan_id']})
    assert quote.status_code == 409
    reused = client.post(RESERVE, json=plan | {'plan_id': str(uuid4())})
    assert reused.status_code == 201, reused.text
    with sessions() as db:
        assert db.scalar(select(Voucher.used_count).where(Voucher.code == 'TEST-M2-FUND')) == 0
        assert db.scalar(select(Order.id)) is None


def test_unknown_plan_can_be_closed_without_allowing_a_late_create(mixed_voucher_target):
    client, sessions, _, _, _, plan = mixed_voucher_target
    location = f"{RESERVE}/{plan['plan_id']}"
    assert client.get(location).status_code == 404
    closed = client.post(f'{location}/cancel')
    assert closed.status_code == 200 and closed.json()['status'] == 'CANCELLED_UNCOMMITTED'
    assert client.get(location).json() == closed.json()
    assert client.post(RESERVE, json=plan).status_code == 409
    assert client.post(RESERVE, json=plan | {'plan_id': str(uuid4())}).status_code == 201
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM mixed_voucher_plans')) == 1
        assert db.scalar(text('SELECT count(*) FROM mixed_voucher_closed_requests')) == 1


@pytest.mark.parametrize('outcome', ['settlement', 'refund'])
def test_shared_voucher_reconciles_with_verified_payment_and_finance(mixed_voucher_target, funded_checkout, outcome):
    from app.crm_models import CRMCampaign
    from app.models import Seller, SellerSettlement, WalletTransaction
    from app.services import financial_reconciliation, mixed_voucher_reservations, payos_orders
    from app.services.payment_attempts import payos_attempt
    from app.services.payment_providers import PaymentObservation, PaymentStatus
    from test_external_claims import upload
    from test_external_finance import apply, confirmed, submit
    from test_external_lifecycle import action, handoff, path

    client, sessions, actor, _, external, plan = mixed_voucher_target
    with sessions.begin() as db:
        voucher_id = db.scalar(select(Voucher.id).where(Voucher.code == plan['voucher_code']))
        campaign = CRMCampaign(name='Chiến dịch TEST', scope='PLATFORM', voucher_id=voucher_id,
            target_segment='NEW', budget_vnd=1000, funded_by='PLATFORM', status='APPROVED', created_by=1,
            approved_by=1, approved_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1))
        db.add(campaign)
        db.flush()
        campaign_id = campaign.id
    assert client.post(RESERVE, json=plan).status_code == 201
    external['mixed_voucher_plan_id'] = plan['plan_id']
    quoted = client.post('/orders/external/quote', json=external)
    assert quoted.status_code == 200, quoted.text
    data = quoted.json()
    checkout_input = external | {'delivery_quote_token': data['delivery_quote_token'], 'expected_total': data['total_amount']}
    order = client.post('/orders/checkout', json=checkout_input, headers={'Idempotency-Key': uuid4().hex})
    assert order.status_code == 201, order.text
    oid, parcel_id = order.json()['id'], order.json()['seller_orders'][0]['id']
    assert Decimal(order.json()['total_amount']) == 459998
    with sessions.begin() as db:
        payos_orders.reserve_attempt(db, payos_orders.lock_order(db, oid))
    unresolved = client.post(f'/orders/{oid}/cancel')
    assert unresolved.status_code == 409 and 'trước khi hủy nhóm' in unresolved.json()['detail']
    for _ in range(2):
        with sessions.begin() as db:
            parent = payos_orders.lock_order(db, oid)
            attempt = payos_attempt(db, oid, lock=True)
            payos_orders.apply_observation(db, parent, attempt, PaymentObservation(PaymentStatus.PAID, 'TEST-MIXED-VOUCHER'))

    if outcome == 'refund':
        request, _, _ = submit(funded_checkout, parcel_id, goods=399998, freight=60000)
        assert request.status_code == 201, request.text
        _, raw, headers = apply(funded_checkout, request.json()['id'], 459998)
        assert client.post(f"/api/v1/admin/finance/reconciliation/{request.json()['id']}/decision",
                           content=raw, headers=headers).status_code == 200
        with sessions() as db:
            assert db.get(Order, oid).payment_status == 'REFUNDED'
            assert db.scalar(text('SELECT count(*) FROM public.mixed_voucher_cancellations')) == 1
            assert db.scalar(text('SELECT sum(platform_vnd) FROM commercial_voucher_funding_refunds')) == 2
            assert db.scalar(text('SELECT count(*) FROM external_refund_verifications')) == 1
            assert db.get(Voucher, voucher_id).used_count == 1
            assert mixed_voucher_reservations.exposure(db, voucher_id) == 1
        actor[0] = 2
        assert client.post(f"{RESERVE}/{plan['plan_id']}/cancel").status_code == 200
        with sessions() as db:
            assert db.get(Voucher, voucher_id).used_count == 0
            assert mixed_voucher_reservations.exposure(db, voucher_id) == 0
            assert db.scalar(select(WalletTransaction.id)) is None
    else:
        handoff(funded_checkout, parcel_id)
        actor[0] = 2
        view = client.get(path(parcel_id)).json()
        received, _ = action(client, parcel_id, 'RECEIVE', handoff_event_id=view['handoff_event_id'],
                             receipt_lines=view['receipt_lines'])
        assert received.status_code == 200, received.text
        actor[0] = 3
        document, _ = upload(funded_checkout, parcel_id)
        actor[0] = 1
        settlement = f'/api/v1/admin/finance/settlements/{parcel_id}'
        result, raw, headers = confirmed(funded_checkout, settlement, dict(custody='PLATFORM',
            evidence_ref='external-doc:'+document['id'], shipping_cost=55000, confirmed_amount=459998))
        assert result.status_code == 200, result.text
        assert client.post(settlement, content=raw, headers=headers).status_code == 200
        with sessions() as db:
            row = db.get(SellerSettlement, parcel_id)
            assert (row.goods, row.commission, row.shipping_charge, row.shipping_cost, row.credit) == (
                399998, 20000, 60000, 55000, 440000)
            assert financial_reconciliation.audit_seller_ledger(db, db.get(Seller, 1))['verified']
            assert db.scalars(select(WalletTransaction.amount)).all() == [440000]
        campaign_report = client.get(f'/api/v1/admin/crm/campaigns/{campaign_id}/report')
        assert campaign_report.status_code == 200, campaign_report.text
        actual = campaign_report.json()
        assert actual['redemptions'] == 1
        assert (Decimal(actual['discount_cost_vnd']), Decimal(actual['goods_at_checkout_vnd'])) == (2, 399998)

    actor[0] = 1
    today = date.today()
    period = {'start': (today - timedelta(days=1)).isoformat(), 'end': (today + timedelta(days=2)).isoformat()}
    report = client.get('/api/v1/admin/mis/finance', params=period)
    assert report.status_code == 200, report.text
    summary = report.json()['summary']
    assert Decimal(summary['shipping_revenue_vnd']) == 0
    assert Decimal(summary['refunds_vnd']) == (459998 if outcome == 'refund' else 0)
    assert Decimal(summary['seller_revenue_settled_vnd']) == (440000 if outcome == 'settlement' else 0)
