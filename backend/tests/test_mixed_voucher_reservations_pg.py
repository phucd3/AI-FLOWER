"""Actual HTTP/SQL tests for one Commercial TEST voucher spanning independent orders."""

import os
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
from app.config import ParcelPricing, settings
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


@pytest.fixture
def shipping_voucher_target(mixed_voucher_target):
    _, sessions, _, _, _, _ = mixed_voucher_target
    with sessions.begin() as db:
        script(db, '20261217_shipping_voucher_preview_test.up.sql')
    try:
        yield mixed_voucher_target
    finally:
        with sessions.begin() as db:
            db.execute(text('DROP TABLE public.shipping_voucher_holds, public.shipping_voucher_closed_requests, '
                            'public.shipping_voucher_preview_policies'))
            db.execute(text('DROP FUNCTION public.protect_shipping_voucher_preview_policy(), public.verify_shipping_voucher_hold()'))


@pytest.fixture
def shipping_order_target(shipping_voucher_target, monkeypatch):
    client, sessions, actor, internal, external, _ = shipping_voucher_target
    from app.models import Seller
    from test_external_shipping_tariffs import body

    monkeypatch.setattr(settings, 'shipping_voucher_preview_enabled', True)
    monkeypatch.setattr(settings, 'shipping_voucher_hold_enabled', True)
    with sessions.begin() as db:
        script(db, '20261217_shipping_voucher_orders_test.up.sql')
        script(db, '20261217_shipping_voucher_settlement_test.up.sql')
        db.get(ProductVariant, 1).price = 300000
        db.get(Seller, 1).commission_rate = 10
    actor[0] = 3
    tariff = client.post('/seller/shops/1/external-tariffs', json=body(service='VOUCHER_TEST', base_fee_vnd=20000, step_fee_vnd=2500))
    assert tariff.status_code == 200, tariff.text
    external = external | {'external_tariffs': {'1': tariff.json()['id']}}
    try:
        yield client, sessions, actor, internal, external
    finally:
        with sessions.begin() as db:
            drop_shipping_order_fixture(db)

def drop_shipping_order_fixture(db):
    """Discard development schema before PostgreSQL fixture teardown."""
    script(db, '20261215_external_finance.up.sql')
    db.execute(text('DROP TRIGGER shipping_voucher_manifest_link ON public.external_shipments'))
    db.execute(text('DROP TRIGGER shipping_voucher_issuer_guard ON public.shipping_voucher_preview_policies'))
    db.execute(text('DROP TRIGGER shipping_voucher_budget_guard ON public.shipping_voucher_holds'))
    db.execute(text('DROP FUNCTION public.shipping_voucher_exposure(text,integer)'))
    db.execute(text('DROP VIEW public.shipping_voucher_effective_groups'))
    db.execute(text('DROP TABLE public.shipping_voucher_order_releases,public.shipping_voucher_order_allocations'))
    db.execute(text('DROP FUNCTION public.verify_shipping_voucher_issuer(),public.verify_shipping_voucher_checkout(),'
                    'public.verify_shipping_voucher_order_facts(),public.verify_shipping_voucher_manifest_link(),'
                    'public.verify_shipping_voucher_release(),public.verify_shipping_voucher_budget()'))


@pytest.mark.parametrize('source,discount,cash,payable,pre_handoff_refund', [
    ('PLATFORM_FUNDED',20000,315000,305000,False),('SELLER_FUNDED',20000,315000,285000,False),
    ('PLATFORM_FUNDED',35000,300000,305000,False),('SELLER_FUNDED',35000,300000,270000,False),
    ('PLATFORM_FUNDED',35000,300000,305000,True), ('SELLER_FUNDED',20000,315000,285000,True),
])
def test_shipping_voucher_financial_oracle(shipping_order_target, funded_checkout, source, discount, cash, payable, pre_handoff_refund):
    exercise_shipping_voucher_finance(shipping_order_target, funded_checkout, source, discount, cash, payable, pre_handoff_refund)


@pytest.fixture
def shipping_reversal_target(shipping_order_target):
    _, sessions, *_ = shipping_order_target
    with sessions.begin() as db:
        script(db, '20261217_shipping_voucher_reversal_test.up.sql')
        script(db, '20261217_shipping_voucher_reversal_test.down.sql')
        script(db, '20261217_shipping_voucher_reversal_test.up.sql')
    try:
        yield shipping_order_target
    finally:
        # This DB is owned by the disposable fixture. Restore the original
        # definitions without discarding proven history through the rollback.
        from pathlib import Path
        original = (Path(__file__).resolve().parents[1]/'migrations/20261215_external_claims.up.sql').read_text(encoding='utf-8')
        with sessions.begin() as db:
            for name in ('external_claim_root_closed','protect_external_claim'):
                start = original.index('CREATE OR REPLACE FUNCTION public.'+name+'(')
                end = original.index('END $$;',start)+len('END $$;')
                db.connection().exec_driver_sql(original[start:end])
            script(db, '20261217_shipping_voucher_settlement_test.up.sql')
            db.execute(text('DROP FUNCTION public.external_shipping_grant_remaining(integer,varchar)'))


@pytest.fixture
def admin_decision_windows(monkeypatch):
    from itertools import count
    from types import SimpleNamespace
    from app import academic_limits

    # Advance the rate-limit clock between deliberate Admin step-ups while
    # retaining actual request binding and the configured per-window limit.
    clock = count(int(datetime.now(timezone.utc).timestamp()), 301)
    monkeypatch.setattr(academic_limits, 'time', SimpleNamespace(time=lambda: next(clock)))
@pytest.mark.parametrize('reverse_after_settlement',[False, True])
def test_zero_customer_cash_freight_grant_reversal(shipping_reversal_target, funded_checkout,
                                                   admin_decision_windows, reverse_after_settlement):
    exercise_shipping_voucher_finance(shipping_reversal_target, funded_checkout,
        'PLATFORM_FUNDED', 35000, 300000, 305000, False, reverse_after_settlement=reverse_after_settlement)


def test_freight_grant_reversal_after_verified_synthetic_seller_payout(shipping_reversal_target, funded_checkout,
                                                                     admin_decision_windows):
    exercise_shipping_voucher_finance(shipping_reversal_target, funded_checkout,
        'PLATFORM_FUNDED',35000,300000,305000,False,reverse_after_settlement=True,withdrawn=True)


@pytest.mark.skipif(os.getenv('FLOWER_FREIGHT_REVERSAL_BROWSER') not in {'chrome','edge'},
                    reason='Requires a real Admin browser and isolated PostgreSQL carrier checkout')
def test_freight_grant_reversal_admin_browser(shipping_reversal_target, funded_checkout):
    exercise_shipping_voucher_finance(shipping_reversal_target, funded_checkout,
        'PLATFORM_FUNDED',35000,300000,305000,False,reverse_after_settlement=True,browser=True)


def exercise_shipping_voucher_finance(shipping_order_target, funded_checkout, source, discount, cash, payable,
                                      pre_handoff_refund, *, reverse_after_settlement=None, browser=False, withdrawn=False):
    import csv
    import io

    from app.models import DeliveryJob, SellerFinanceEvent, SellerSettlement, WalletTransaction
    from app.services import payos_orders
    from app.services.payment_attempts import payos_attempt
    from app.services.payment_providers import PaymentObservation, PaymentStatus
    from test_external_claims import upload
    from test_external_finance import apply, confirmed, submit
    from test_external_lifecycle import action, handoff, path

    client, sessions, actor, _, external = shipping_order_target
    # Route wrappers use the same FastAPI app, with the production prefix for step-up.
    client.app.include_router(routes.router, prefix='/api/v1')
    now = datetime.now(timezone.utc)
    terms = dict(code='SHIP-ORACLE', funding_source=source, fulfillment=['EXTERNAL'], shop_id=1,
        destination_codes=['79'], starts_at=(now-timedelta(hours=1)).isoformat(), ends_at=(now+timedelta(hours=1)).isoformat(),
        fixed_vnd=discount, usage_limit=10, per_customer_limit=2, budget_vnd=discount)
    actor[0] = 3
    assert client.post('/seller/shipping-vouchers', json=terms | {'funding_source':'PLATFORM_FUNDED'}).status_code == 403
    if source == 'PLATFORM_FUNDED':
        actor[0] = 1
        issuance = '/api/v1/admin/shipping-vouchers'
        assert client.post(issuance, json=terms).status_code == 403
        created, raw, headers = confirmed(funded_checkout, issuance, terms)
        replay = client.post(issuance, content=raw, headers=headers)
    else:
        assert client.post('/seller/shipping-vouchers', json=terms | {'fixed_vnd':str(discount)}).status_code == 422
        created = client.post('/seller/shipping-vouchers', json=terms)
        replay = client.post('/seller/shipping-vouchers', json=terms)
    assert created.status_code == 201, created.text
    assert replay.status_code == 201 and created.json() == replay.json()
    with sessions() as db:
        audit = db.scalars(select(SellerFinanceEvent).where(SellerFinanceEvent.subject_type == 'SHIP_VOUCHER')).one()
        assert audit.action == 'ISSUED' and audit.actor_id == actor[0] and audit.reason_code == source
    actor[0] = 2
    quote = client.post('/orders/external/quote', json=external)
    assert quote.status_code == 200, quote.text
    assert Decimal(quote.json()['delivery_fee']) == 35000
    hold_id = str(uuid4())
    hold = client.post('/orders/mixed/shipping-voucher-holds', json=dict(hold_id=hold_id,
        voucher_code=terms['code'], proofs=[quote.json()['shipping_voucher_proof']], expected_discounts_vnd={'1:EXTERNAL':discount}))
    assert hold.status_code == 201, hold.text
    actor[0] = 1
    budget = '/admin/shipping-vouchers/SHIP-ORACLE/budget'
    assert Decimal(client.get(budget).json()['reserved_vnd']) == discount
    actor[0] = 2
    external |= {'shipping_voucher_hold_id':hold_id}
    quote = client.post('/orders/external/quote', json=external)
    assert quote.status_code == 200, quote.text
    revised = quote.json()
    assert Decimal(revised['total_amount']) == cash and Decimal(revised['delivery_fee']) == cash-300000
    key = {'Idempotency-Key':uuid4().hex}
    checkout_body = external | dict(delivery_quote_token=revised['delivery_quote_token'], expected_total=str(cash))
    assert client.post('/orders/checkout', json=checkout_body | {'expected_total':cash+1}, headers=key).status_code == 409
    placed = client.post('/orders/checkout', json=checkout_body, headers=key)
    assert placed.status_code == 201, placed.text
    oid, pid = placed.json()['id'], placed.json()['seller_orders'][0]['id']
    assert client.get('/orders/checkout/recovery', headers=key).json()['order_id'] == oid
    assert client.post('/orders/checkout', json=checkout_body, headers=key).json()['id'] == oid
    with sessions.begin() as db:
        order = payos_orders.lock_order(db, oid)
        assert order.payment.amount == cash
        assert db.scalar(select(WalletTransaction.id)) is None and db.scalar(select(DeliveryJob.id)) is None
        payos_orders.reserve_attempt(db, order)
    assert client.post(f'/orders/{oid}/cancel').status_code == 409
    for _ in range(2):
        with sessions.begin() as db:
            parent = payos_orders.lock_order(db, oid)
            attempt = payos_attempt(db, oid, lock=True)
            payos_orders.apply_observation(db, parent, attempt, PaymentObservation(PaymentStatus.PAID, 'TEST-SHIPPING-ORACLE'))
    if pre_handoff_refund:
        submitted, _, _ = submit(funded_checkout, pid, goods=300000, freight=cash-300000)
        assert submitted.status_code == 201, submitted.text
        case_id = submitted.json()['id']
        assert Decimal(client.get(budget).json()['used_vnd']) == discount
        applied, raw, headers = apply(funded_checkout, case_id, cash)
        assert Decimal(applied.json()['outcome']['amount']) == cash
        assert client.post(f'/api/v1/admin/finance/reconciliation/{case_id}/decision',
                           content=raw, headers=headers).status_code == 200
        with sessions() as db:
            assert db.scalar(text('SELECT count(*) FROM public.shipping_voucher_order_releases')) == 1
            assert db.scalar(text('SELECT count(*) FROM public.external_refund_verifications')) == 1
            assert db.scalar(select(WalletTransaction.id)) is None
        state = client.get(budget).json()
        assert Decimal(state['used_vnd']) == Decimal(state['reserved_vnd']) == 0
        return
    handoff(funded_checkout, pid)
    actor[0] = 2
    receipt = client.get(path(pid)).json()
    accepted, _ = action(client,pid,'RECEIVE',handoff_event_id=receipt['handoff_event_id'],receipt_lines=receipt['receipt_lines'])
    assert accepted.status_code == 200, accepted.text
    actor[0] = 3
    document, _ = upload(funded_checkout,pid)
    actor[0] = 1
    settlement_url=f'/api/v1/admin/finance/settlements/{pid}'
    settlement_input=dict(custody='PLATFORM',evidence_ref='external-doc:'+document['id'],
                          shipping_cost=42000,confirmed_amount=cash)
    if reverse_after_settlement is False:
        apply_freight_grant_reversal(funded_checkout, pid, oid, receipt['receipt_lines'], document, budget)
        from pathlib import Path
        ddl = (Path(__file__).resolve().parents[1]/'migrations/20261215_external_claims.up.sql').read_text(encoding='utf-8')
        start = ddl.index('CREATE OR REPLACE FUNCTION public.external_claim_root_closed(')
        end = ddl.index('END $$;',start)+len('END $$;')
        with sessions.begin() as db:
            updated = db.scalar(text("SELECT pg_get_functiondef('public.external_claim_root_closed(integer)'::regprocedure)"))
            db.connection().exec_driver_sql(ddl[start:end])
        try:
            blocked, _, _ = confirmed(funded_checkout,settlement_url,settlement_input)
            assert blocked.status_code == 503, blocked.text
            with sessions() as db:
                assert db.get(SellerSettlement,pid) is None and db.scalar(select(WalletTransaction.id)) is None
        finally:
            with sessions.begin() as db:
                db.connection().exec_driver_sql(updated)
    settled, raw, headers = confirmed(funded_checkout,settlement_url,settlement_input)
    assert settled.status_code == 200, settled.text
    assert client.post(f'/api/v1/admin/finance/settlements/{pid}',content=raw,headers=headers).status_code == 200
    if browser:
        run_freight_reversal_admin_browser(funded_checkout,pid,oid,receipt['receipt_lines'],document)
        return
    if withdrawn:
        record_synthetic_full_seller_payout(sessions,payable)
    if reverse_after_settlement is True:
        apply_freight_grant_reversal(funded_checkout, pid, oid, receipt['receipt_lines'], document, budget, withdrawn=withdrawn)
    reversed_grant = 12000 if reverse_after_settlement is not None else 0
    original_credit = payable-reversed_grant if reverse_after_settlement is False else payable
    with sessions() as db:
        assert db.get(SellerSettlement,pid).credit == original_credit
        expected_ledger = [original_credit]
        if withdrawn:
            expected_ledger += [original_credit,original_credit]
        elif reverse_after_settlement is True:
            expected_ledger.append(reversed_grant)
        assert db.scalars(select(WalletTransaction.amount).order_by(WalletTransaction.id)).all() == expected_ledger
        assert db.scalar(text('SELECT count(*) FROM public.shipping_voucher_order_allocations')) == 1
    state = client.get(budget).json()
    assert Decimal(state['used_vnd']) == Decimal(state['settled_vnd']) == discount
    assert Decimal(state['reserved_vnd']) == Decimal(state['awaiting_settlement_vnd']) == 0
    today = date.today()
    report = client.get('/api/v1/admin/mis/finance',params={'start':(today-timedelta(days=1)).isoformat(),
                                                            'end':(today+timedelta(days=2)).isoformat()})
    assert report.status_code == 200, report.text
    summary = report.json()['summary']
    platform_funding = discount if source == 'PLATFORM_FUNDED' else 0
    assert Decimal(summary['shipping_revenue_vnd']) == 0
    assert Decimal(summary['platform_shipping_voucher_vnd']) == platform_funding
    assert Decimal(summary['gross_profit_after_refunds_vnd']) == 30000-platform_funding+reversed_grant
    assert Decimal(summary['platform_shipping_funding_reversed_vnd']) == reversed_grant
    assert Decimal(summary['platform_shipping_funding_net_vnd']) == platform_funding-reversed_grant
    assert Decimal(summary['refunds_vnd']) == 0
    assert Decimal(summary['seller_shipping_voucher_vnd']) == discount-platform_funding
    assert Decimal(summary['carrier_customer_freight_vnd']) == cash-300000
    assert sum(Decimal(point['platform_shipping_voucher_vnd']) for point in report.json()['trends']) == platform_funding
    query = {'start': (today-timedelta(days=1)).isoformat(), 'end': (today+timedelta(days=2)).isoformat(), 'format': 'csv'}
    exported = client.get('/api/v1/admin/mis/finance', params=query)
    assert exported.status_code == 200, exported.text
    row, = list(csv.DictReader(io.StringIO(exported.text.lstrip('\ufeff'))))
    assert Decimal(row['Cước gốc VND']) == 35000
    assert Decimal(row['Phí giao ghi nhận VND']) == cash-300000
    assert Decimal(row['Sàn tài trợ cước VND']) == platform_funding
    assert Decimal(row['Seller tài trợ cước VND']) == discount-platform_funding
    assert Decimal(row['Đã đảo tài trợ cước sàn VND']) == reversed_grant


def run_freight_reversal_admin_browser(target, pid, oid, lines, document):
    import json
    import threading
    import time
    from pathlib import Path
    import uvicorn
    from fastapi import HTTPException, Request

    from app.auth import _session_from_token, session_user
    from app.main import storefront_mode
    from app.models import FinancialCase, SellerSettlement, WalletTransaction
    from test_external_claims import append
    from test_external_lifecycle import action

    client,sessions,_,actor,_ = target
    actor[0]=2
    assert action(client,pid,'DISPUTE')[0].status_code==200
    opened=append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=lines,document_ids=[]))[0]
    assert opened.status_code==200,opened.text
    root_id=opened.json()['event_id']
    with sessions.begin() as db:
        db.get(User,1).email='freight-reversal-admin@example.com'
    client.app.add_api_route('/api/v1/storefront-mode',storefront_mode,methods=['GET'])

    def authenticated(request:Request):
        try:
            uid,version=_session_from_token(request.headers.get('Authorization','').removeprefix('Bearer '))
        except ValueError:
            raise HTTPException(401,'Phiên TEST không hợp lệ.') from None
        with sessions() as db:
            user=db.get(User,uid)
            if not user or user.status!='ACTIVE' or user.session_version!=version:
                raise HTTPException(401,'Phiên TEST đã thay đổi.')
            return user

    client.app.dependency_overrides[current_user]=authenticated
    client.app.dependency_overrides[session_user]=authenticated
    server=uvicorn.Server(uvicorn.Config(client.app,host='127.0.0.1',port=8188,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True)
    thread.start()
    evidence=Path('/evidence')
    try:
        deadline=time.monotonic()+15
        while not server.started:
            assert time.monotonic()<deadline
            time.sleep(.05)
        (evidence/'browser-ready.json').write_text(json.dumps(dict(order=oid,parcel=pid,claim_root=root_id,
            invoice_document=document['id'],shipping_reversal=True,browser=os.environ['FLOWER_FREIGHT_REVERSAL_BROWSER'])),encoding='utf-8')
        deadline=time.monotonic()+180
        while not (evidence/'browser-result.json').exists():
            assert time.monotonic()<deadline
            time.sleep(.1)
        assert json.loads((evidence/'browser-result.json').read_text())['exit_code']==0
        with sessions() as db:
            assert db.get(Order,oid).payment_status=='PAID'
            assert db.get(SellerSettlement,pid).credit==305000
            case=db.scalar(select(FinancialCase).where(FinancialCase.parcel_id==pid))
            assert case.status=='APPLIED' and Decimal(case.outcome['platform_freight_reversal_vnd'])==12000
            assert case.movement_ref is None
            assert db.scalar(text('SELECT count(*) FROM public.external_refund_verifications'))==0
            assert db.scalar(text('SELECT public.external_claim_root_closed(:id)'),{'id':root_id})
            assert db.scalars(select(WalletTransaction.amount).order_by(WalletTransaction.id)).all()==[305000,12000]
    finally:
        server.should_exit=True
        thread.join(5)


def record_synthetic_full_seller_payout(sessions,payable):
    from app.api.seller_finance import WithdrawalReviewIn
    from app.models import Seller, SellerBankAccount
    from app.services import seller_finance_service as finance

    with sessions.begin() as db:
        bank=SellerBankAccount(seller_id=1,bank_code='TEST',last_four='1234',encrypted_details=b'SYNTHETIC-TEST-NO-ACCOUNT',
            verified_at=datetime.now(timezone.utc).replace(tzinfo=None),verified_by=1)
        db.add(bank)
        db.flush()
        request=finance.request_withdrawal(db,db.get(Seller,1),bank.id,Decimal(payable),uuid4().hex)
        withdrawal_id=request.id
    for status in ('APPROVED','PROCESSING','PAID'):
        with sessions.begin() as db:
            proof=dict(evidence_ref='test-reversal-payout-'+withdrawal_id,amount=payable,
                       beneficiary_last_four='1234') if status=='PAID' else {}
            finance.review_withdrawal(db,withdrawal_id,1,WithdrawalReviewIn(status=status,**proof))


def apply_freight_grant_reversal(target, pid, oid, lines, document, budget, *, withdrawn=False):
    from app.models import FinancialCase, Seller, SellerSettlement, WalletTransaction
    from app.services import financial_reconciliation as finance
    from test_external_claims import append, claim_path
    from test_external_finance import decision, submit
    from test_external_lifecycle import action

    client, sessions, _, actor, _ = target
    actor[0] = 2
    assert action(client,pid,'DISPUTE')[0].status_code == 200
    opened, _, _ = append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=lines,document_ids=[]))
    assert opened.status_code == 200, opened.text
    root_id = opened.json()['event_id']
    actor[0] = 1
    terms = dict(outcome='REFUND_AUTHORIZED',responsibility='CARRIER',goods_vnd=0,freight_vnd=0,
                 document_ids=[document['id']],platform_freight_reversal_vnd=12000)
    bad, _, _ = append(target,pid,'RESOLVE',terms | {'platform_freight_reversal_vnd':35001},root=root_id,admin=True)
    assert bad.status_code == 409, bad.text
    resolved, _, _ = append(target,pid,'RESOLVE',terms,root=root_id,admin=True)
    assert resolved.status_code == 200, resolved.text
    rid = resolved.json()['event_id']
    intent = dict(goods=0,freight=0,seller_share=0,cancel_unfulfilled=False,
                  external_resolution_id=rid,platform_freight_reversal_vnd=12000)
    assert submit(target,pid,**(intent | {'platform_freight_reversal_vnd':'12000'}))[0].status_code == 422
    assert submit(target,pid,**(intent | {'platform_freight_reversal_vnd':12001}))[0].status_code == 409
    simultaneous = Barrier(2,timeout=10)

    def submit_concurrently():
        simultaneous.wait()
        return submit(target,pid,**intent)

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(submit_concurrently) for _ in range(2)]
        calls = [request.result(timeout=15) for request in requests]
    assert sorted(response.status_code for response, _, _ in calls) == [201,409]
    result, body, key = next(call for call in calls if call[0].status_code==201)
    case_id = result.json()['id']
    replay = client.post(f'/api/v1/admin/finance/parcels/{pid}/reconciliation',json=body,headers={'Idempotency-Key':key})
    assert replay.json()['id'] == case_id
    assert decision(target,case_id,'APPLIED',0)[0].status_code == 409
    approved = decision(target,case_id,'APPROVED',0)[0]
    assert approved.status_code == 200, approved.text
    with sessions() as db:
        assert db.get(FinancialCase,case_id).status == 'PENDING'
        assert not db.scalar(text('SELECT public.external_claim_root_closed(:id)'), {'id':root_id})
        assert db.scalar(text('SELECT count(*) FROM public.external_refund_verifications')) == 0
    fake = decision(target,case_id,'APPLIED',0,movement_ref='test-no-zero-transfer')[0]
    assert fake.status_code == 409, fake.text
    applied, raw, headers = decision(target,case_id,'APPLIED',0)
    assert applied.status_code == 200, applied.text
    assert client.post(f'/api/v1/admin/finance/reconciliation/{case_id}/decision',content=raw,headers=headers).status_code == 200
    assert Decimal(applied.json()['outcome']['platform_freight_reversal_vnd']) == 12000
    with sessions() as db:
        assert db.get(Order,oid).payment_status == 'PAID'
        assert db.scalar(text('SELECT count(*) FROM public.external_refund_verifications')) == 0
        assert db.scalar(text('SELECT public.external_claim_root_closed(:id)'), {'id':root_id})
        assert db.scalar(text('SELECT count(*) FROM public.shipping_voucher_order_releases')) == 0
        settled = db.get(SellerSettlement,pid)
        entry = db.scalar(select(WalletTransaction).where(WalletTransaction.reference_id==case_id))
        if settled:
            assert settled.credit == 305000
            if withdrawn:
                assert entry is None
                assert Decimal(applied.json()['outcome']['refund_debt']) == 12000
                assert db.scalar(text("SELECT sum(amount) FROM public.seller_obligation_entries WHERE kind='REFUND' AND source_ref=:id"),
                                 {'id':case_id}) == 12000
            else:
                assert entry.amount == 12000 and entry.balance_after == 293000
        else:
            assert entry is None
        assert finance.audit_seller_ledger(db,db.get(Seller,1))['verified']
    assert Decimal(client.get(budget).json()['used_vnd']) == 35000
    assert client.get(claim_path(pid,True)).status_code == 200
    with pytest.raises(DBAPIError, match='Preserve shipping funding'), sessions.begin() as db:
        script(db,'20261217_shipping_voucher_reversal_test.down.sql')



@pytest.mark.parametrize('outcome,freight_discount,expected_cash', [
    ('settlement', 20000, 300000),
    ('refund', 35000, 285000),
])
def test_single_group_stacks_platform_goods_and_shipping(shipping_order_target, funded_checkout,
                                                          outcome, freight_discount, expected_cash):
    from app.crm_models import CRMCampaign
    from app.models import DeliveryJob, SellerSettlement, WalletTransaction
    from app.services import payos_orders
    from app.services.payment_attempts import payos_attempt
    from app.services.payment_providers import PaymentObservation, PaymentStatus
    from test_external_claims import upload
    from test_external_finance import apply, confirmed, submit
    from test_external_lifecycle import action, handoff, path

    client, sessions, actor, _, external = shipping_order_target
    client.app.include_router(routes.router, prefix='/api/v1')
    goods_discount = 15000
    with sessions.begin() as db:
        voucher = db.scalar(select(Voucher).where(Voucher.code == 'TEST-M2-FUND'))
        voucher.discount_value = goods_discount
        voucher_id = voucher.id
        campaign = CRMCampaign(name='TEST stacking', scope='PLATFORM', voucher_id=voucher_id,
            target_segment='NEW', budget_vnd=100000, funded_by='PLATFORM', status='APPROVED', created_by=1,
            approved_by=1, approved_at=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(days=1))
        db.add(campaign)
        db.flush()
        campaign_id = campaign.id
    now = datetime.now(timezone.utc)
    actor[0] = 1
    issued, _, _ = confirmed(funded_checkout, '/api/v1/admin/shipping-vouchers', dict(
        code='SHIP-STACK', funding_source='PLATFORM_FUNDED', fulfillment=['EXTERNAL'], shop_id=1,
        destination_codes=['79'], starts_at=(now-timedelta(hours=1)).isoformat(),
        ends_at=(now+timedelta(hours=1)).isoformat(), fixed_vnd=freight_discount, usage_limit=1,
        per_customer_limit=1, budget_vnd=freight_discount))
    assert issued.status_code == 201, issued.text
    actor[0] = 2

    def quote(**selection):
        result = client.post('/orders/external/quote', json=external | selection)
        assert result.status_code == 200, result.text
        return result.json()

    original = quote()
    product = dict(voucher_code='TEST-M2-FUND', groups=[
        dict(shop_id=1, fulfillment='EXTERNAL', cart_item_ids=external['cart_item_ids'])])
    preview = client.post('/orders/mixed/voucher-preview', json=product)
    assert preview.status_code == 200 and preview.json()['discount_vnd'] == goods_discount
    assert preview.json()['voucher']['code'] == product['voucher_code']

    def hold_goods():
        plan_id = str(uuid4())
        result = client.post(RESERVE, json=product | dict(plan_id=plan_id, expected_discount_vnd=goods_discount,
            expected_group_discounts_vnd={'1:EXTERNAL':goods_discount},
            quote_proofs={'1:EXTERNAL':original['mixed_voucher_proof']}))
        assert result.status_code == 201, result.text
        return plan_id

    shipping_path = '/orders/mixed/shipping-voucher-holds'
    def hold_shipping():
        hold_id = str(uuid4())
        result = client.post(shipping_path, json=dict(hold_id=hold_id, voucher_code='SHIP-STACK',
            proofs=[original['shipping_voucher_proof']], expected_discounts_vnd={'1:EXTERNAL':freight_discount}))
        assert result.status_code == 201, result.text
        return hold_id

    plan_id, hold_id = hold_goods(), hold_shipping()
    assert client.post(f'{RESERVE}/{plan_id}/cancel').status_code == 200
    assert client.get(f'{shipping_path}/{hold_id}').json()['status'] == 'HELD'
    assert Decimal(quote(shipping_voucher_hold_id=hold_id)['total_amount']) == 335000-freight_discount
    plan_id = hold_goods()
    assert client.post(f'{shipping_path}/{hold_id}/cancel').status_code == 200
    assert not client.get(f'{RESERVE}/{plan_id}').json()['groups'][0]['cancelled']
    assert Decimal(quote(mixed_voucher_plan_id=plan_id)['total_amount']) == 320000
    hold_id = hold_shipping()

    selection = dict(mixed_voucher_plan_id=plan_id, shipping_voucher_hold_id=hold_id)
    revised = quote(**selection)
    assert (Decimal(revised['subtotal']), Decimal(revised['discount_amount']),
            Decimal(revised['delivery_fee']), Decimal(revised['total_amount'])) == (
                300000, goods_discount, 35000-freight_discount, expected_cash)
    order_body = external | selection | dict(delivery_quote_token=revised['delivery_quote_token'], expected_total=expected_cash)
    key = {'Idempotency-Key':uuid4().hex}
    wrong_total = client.post('/orders/checkout', json=order_body | {'expected_total':expected_cash+1}, headers=key)
    assert wrong_total.status_code == 409
    with sessions() as db:
        assert db.scalar(select(Order.id)) is None
        assert db.get(Voucher, voucher_id).used_count == 0
        assert db.scalar(text('SELECT count(*) FROM public.shipping_voucher_order_allocations')) == 0

    placed = client.post('/orders/checkout', json=order_body, headers=key)
    assert placed.status_code == 201, placed.text
    oid, parcel_id = placed.json()['id'], placed.json()['seller_orders'][0]['id']
    assert client.get('/orders/checkout/recovery', headers=key).json()['order_id'] == oid
    assert client.post('/orders/checkout', json=order_body, headers=key).json()['id'] == oid
    assert client.post('/orders/checkout', json=order_body | {'shipping_voucher_hold_id': None}, headers=key).status_code == 409
    with sessions.begin() as db:
        order = payos_orders.lock_order(db, oid)
        assert order.payment.amount == expected_cash
        assert db.scalar(text('SELECT count(*) FROM public.mixed_voucher_orders WHERE order_id=:oid'), {'oid':oid}) == 1
        assert db.scalar(text('SELECT count(*) FROM public.shipping_voucher_order_allocations WHERE order_id=:oid'), {'oid':oid}) == 1
        assert db.scalar(text('SELECT sum(platform_vnd) FROM commercial_voucher_item_funding')) == goods_discount
        assert db.scalar(select(DeliveryJob.id)) is None
        assert db.scalar(select(WalletTransaction.id)) is None
        payos_orders.reserve_attempt(db, order)
    for _ in range(2):
        with sessions.begin() as db:
            order = payos_orders.lock_order(db, oid)
            attempt = payos_attempt(db, oid, lock=True)
            payos_orders.apply_observation(db, order, attempt, PaymentObservation(PaymentStatus.PAID, 'TEST-STACK'))

    if outcome == 'refund':
        submitted, _, _ = submit(funded_checkout, parcel_id, goods=285000, freight=0)
        assert submitted.status_code == 201, submitted.text
        applied, _, _ = apply(funded_checkout, submitted.json()['id'], expected_cash)
        assert Decimal(applied.json()['outcome']['amount']) == expected_cash
        with sessions() as db:
            assert db.get(Order, oid).payment_status == 'REFUNDED'
            assert db.scalar(text('SELECT count(*) FROM public.shipping_voucher_order_releases')) == 1
            assert db.scalar(text('SELECT sum(platform_vnd) FROM commercial_voucher_funding_refunds')) == goods_discount
            assert db.get(Voucher, voucher_id).used_count == 0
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
        settled, _, _ = confirmed(funded_checkout, f'/api/v1/admin/finance/settlements/{parcel_id}',
            dict(custody='PLATFORM', evidence_ref='external-doc:'+document['id'], shipping_cost=42000,
                 confirmed_amount=expected_cash))
        assert settled.status_code == 200, settled.text
        with sessions() as db:
            row = db.get(SellerSettlement, parcel_id)
            assert (row.commission, row.shipping_charge, row.credit) == (30000, 15000, 305000)
            assert db.scalars(select(WalletTransaction.amount)).all() == [305000]
        report = client.get(f'/api/v1/admin/crm/campaigns/{campaign_id}/report')
        assert report.status_code == 200, report.text
        assert report.json()['redemptions'] == 1
        assert Decimal(report.json()['discount_cost_vnd']) == goods_discount
        today = date.today()
        finance = client.get('/api/v1/admin/mis/finance', params={
            'start':(today-timedelta(days=1)).isoformat(), 'end':(today+timedelta(days=2)).isoformat()})
        assert finance.status_code == 200, finance.text
        summary = finance.json()['summary']
        assert Decimal(summary['shipping_revenue_vnd']) == 0
        assert Decimal(summary['platform_marketing_cost_vnd']) == 35000
        assert Decimal(summary['gross_profit_after_refunds_vnd']) == -5000


def test_stacking_preview_applies_shop_before_platform_and_writes_nothing(shipping_order_target):
    client, sessions, actor, _, external = shipping_order_target
    with sessions.begin() as db:
        platform = db.scalar(select(Voucher).where(Voucher.code == 'TEST-M2-FUND'))
        platform.discount_type, platform.discount_value, platform.min_subtotal = 'PERCENTAGE', 10, 250000
        platform_id = platform.id
        db.add(Voucher(code='SHOP-FIRST', name='Ưu đãi Shop TEST', discount_type='FIXED',
            discount_value=50000, min_subtotal=300000, scope='SHOP', shop_id=1, usage_limit=1, per_customer_limit=1))
    actor[0] = 2
    body = dict(voucher_code='TEST-M2-FUND', shop_voucher_codes={'1':'SHOP-FIRST'}, groups=[
        dict(shop_id=1, fulfillment='EXTERNAL', cart_item_ids=external['cart_item_ids'])])
    result = client.post('/orders/mixed/voucher-preview', json=body)
    assert result.status_code == 200, result.text
    preview = result.json()
    assert preview['reservation_available'] is False
    assert preview['group_discounts_vnd'] == {'1:EXTERNAL':25000}
    line, = preview['lines']
    assert (line['eligible_vnd'], line['discount_vnd'], line['platform_vnd'], line['seller_vnd']) == (
        250000,25000,25000,0)
    shop_line, = preview['shop_vouchers']['1']['lines']
    assert (shop_line['eligible_vnd'], shop_line['discount_vnd'], shop_line['platform_vnd'], shop_line['seller_vnd']) == (
        300000,50000,0,50000)
    assert client.post('/orders/mixed/voucher-preview', json=body | {'shop_voucher_codes':{'2':'SHOP-FIRST'}}).status_code == 422
    assert client.post('/orders/mixed/voucher-preview', json=body | {'shop_voucher_codes':{'1':'TEST-M2-FUND'}}).status_code == 409
    assert client.post(RESERVE, json=body | dict(plan_id=str(uuid4()),expected_group_discounts_vnd={'1:EXTERNAL':25000},
        expected_discount_vnd=25000,quote_proofs={'1:EXTERNAL':{'token':'TEST','service_date':str(date.today())}})).status_code == 422
    with sessions.begin() as db:
        db.get(Voucher, platform_id).min_subtotal = 250001
        assert db.scalar(select(Order.id)) is None
        assert db.scalar(select(VoucherRedemption.id)) is None
        assert db.scalar(text('SELECT count(*) FROM public.mixed_voucher_plans')) == 0
        assert db.scalar(text('SELECT count(*) FROM public.shipping_voucher_holds')) == 0
    assert client.post('/orders/mixed/voucher-preview', json=body).status_code == 400

    with sessions.begin() as db:
        db.get(Voucher, platform_id).min_subtotal = 0
        db.execute(text("UPDATE commercial_voucher_terms SET product_ids='[]',variant_ids='[2]' WHERE voucher_id=:id"),
                   {'id':platform_id})
    rejected_sku = client.post('/orders/mixed/voucher-preview', json=body)
    assert rejected_sku.status_code == 400 and 'không tạo khoản giảm giá' in rejected_sku.json()['detail']


def test_first_shop_then_platform_and_full_freight_three_layer_oracle(shipping_order_target, funded_checkout):
    from test_external_finance import confirmed

    client, sessions, actor, _, external = shipping_order_target
    client.app.include_router(routes.router,prefix='/api/v1')
    with sessions.begin() as db:
        db.get(ProductVariant,1).price = 500000
        platform = db.scalar(select(Voucher).where(Voucher.code=='TEST-M2-FUND'))
        platform.discount_type, platform.discount_value, platform.min_subtotal = 'PERCENTAGE', 20, 450000
        db.add(Voucher(code='SHOP-TEN',name='Voucher TEST 10%',discount_type='PERCENTAGE',
            discount_value=10,min_subtotal=500000,scope='SHOP',shop_id=1,usage_limit=1,per_customer_limit=1))
    actor[0] = 1
    now = datetime.now(timezone.utc)
    policy = dict(code='SHIP-THREE',funding_source='PLATFORM_FUNDED',fulfillment=['EXTERNAL'],shop_id=1,
        fixed_vnd=35000,starts_at=(now-timedelta(hours=1)).isoformat(),ends_at=(now+timedelta(hours=1)).isoformat(),
        usage_limit=1,per_customer_limit=1,budget_vnd=35000)
    assert confirmed(funded_checkout,'/api/v1/admin/shipping-vouchers',policy)[0].status_code == 201
    actor[0] = 2
    quoted = client.post('/orders/external/quote',json=external)
    assert quoted.status_code == 200,quoted.text
    quote = quoted.json()
    assert (Decimal(quote['subtotal']),Decimal(quote['delivery_fee'])) == (500000,35000)
    goods = client.post('/orders/mixed/voucher-preview',json=dict(
        voucher_code='TEST-M2-FUND',shop_voucher_codes={'1':'SHOP-TEN'},
        groups=[dict(shop_id=1,fulfillment='EXTERNAL',cart_item_ids=external['cart_item_ids'])]))
    freight = client.post('/orders/mixed/shipping-voucher-preview',json=dict(
        voucher_code='SHIP-THREE',proofs=[quote['shipping_voucher_proof']]))
    assert goods.status_code == freight.status_code == 200, [goods.text,freight.text]
    shop_discount = goods.json()['shop_vouchers']['1']['discount_vnd']
    platform_discount = goods.json()['discount_vnd']
    shipping_discount = freight.json()['total_shipping_discount_vnd']
    assert (shop_discount,platform_discount,shipping_discount) == (50000,90000,35000)
    total_discount = shop_discount+platform_discount+shipping_discount
    assert total_discount == 175000
    assert Decimal(quote['total_amount'])-total_discount == 360000
    assert goods.json()['reservation_available'] is False
    with sessions() as db:
        assert db.scalar(select(Order.id)) is None
        assert db.scalar(select(Payment.id)) is None
        assert db.scalar(select(VoucherRedemption.id)) is None
        assert db.scalar(text('SELECT count(*) FROM public.mixed_voucher_plans')) == 0
        assert db.scalar(text('SELECT count(*) FROM public.shipping_voucher_holds')) == 0


def test_shipping_voucher_preview_uses_actual_quotes_and_rejects_other_customer(shipping_voucher_target, monkeypatch):
    client, sessions, actor, internal, external, _ = shipping_voucher_target
    try:
        with sessions.begin() as db:
            db.add_all([User(id=4, role='DRIVER', full_name='Driver TEST', email='driver-shipping@example.invalid',
                             password_hash='TEST no login'),
                        User(id=5, role='CUSTOMER', full_name='Customer TEST hai', email='buyer-shipping@example.invalid',
                             password_hash='TEST no login')])
            db.execute(text("""
                INSERT INTO public.shipping_voucher_preview_policies
                (code, version, funding_source, fulfillment, shop_id, destination_codes, starts_at, ends_at,
                 fixed_vnd, percentage_bps)
                VALUES ('SHIP-PLATFORM', 'shipping-test-v1', 'PLATFORM_FUNDED', '{EXTERNAL,INTERNAL}', NULL,
                        '{01,79}', now()-interval '1 day', now()+interval '1 day', NULL, 10000),
                       ('SHIP-SELLER', 'shipping-test-v1', 'SELLER_FUNDED', '{EXTERNAL}', 1,
                        '{79}', now()-interval '1 day', now()+interval '1 day', 20000, NULL),
                       ('SHIP-EXPIRED', 'shipping-test-v1', 'PLATFORM_FUNDED', '{EXTERNAL}', NULL,
                        '{79}', now()-interval '2 days', now()-interval '1 day', 20000, NULL)
            """))
        path = '/orders/mixed/shipping-voucher-preview'
        old = client.post('/orders/external/quote', json=external)
        assert old.status_code == 200 and 'shipping_voucher_proof' not in old.json()
        monkeypatch.setattr(settings, 'shipping_voucher_preview_enabled', True)
        monkeypatch.setattr(settings, 'commercial_pilot_customer_ids', {2, 5})
        inside = client.get('/delivery-quote', params=internal_params(internal))
        outside = client.post('/orders/external/quote', json=external)
        assert inside.status_code == outside.status_code == 200, [inside.text, outside.text]
        proofs = [inside.json()['shipping_voucher_proof'], outside.json()['shipping_voucher_proof']]
        payload = {'voucher_code': 'ship-platform', 'proofs': proofs}
        quote = client.post(path, json=payload)
        assert quote.status_code == 200, quote.text
        assert quote.headers['Cache-Control'] == 'no-store'
        data = quote.json()
        assert data['status'] == 'PREVIEW_ONLY'
        in_fee = int(Decimal(inside.json()['total_fee']))
        assert data['total_shipping_discount_vnd'] == in_fee + 60_000
        by_method = {row['fulfillment']: row for row in data['groups']}
        assert by_method['EXTERNAL']['seller_freight_entitlement_vnd'] == 60_000
        assert by_method['INTERNAL']['seller_freight_entitlement_vnd'] == 0
        assert by_method['INTERNAL']['driver_entitlement_vnd'] == in_fee * 8 // 10
        assert all(row['customer_shipping_vnd'] == 0 for row in by_method.values())
        seller_preview = client.post(path, json=payload | {'voucher_code': 'SHIP-SELLER'})
        assert seller_preview.status_code == 200, seller_preview.text
        row, = seller_preview.json()['groups']
        assert (row['fulfillment'], row['customer_shipping_vnd'], row['seller_freight_entitlement_vnd']) == ('EXTERNAL', 40000, 40000)
        assert client.post(path, json=payload | {'voucher_code': 'SHIP-EXPIRED'}).status_code == 409
        changed = proofs[1] | {'group': proofs[1]['group'] | {'original_shipping_vnd': 1}}
        assert client.post(path, json=payload | {'proofs': [proofs[0], changed]}).status_code == 409
        assert client.post(path, json=payload | {'proofs': [proofs[0], proofs[0]]}).status_code == 409
        with sessions.begin() as db:
            db.get(ProductVariant, 1).shipping_method = 'BOTH'
        overlapping = internal_params(internal) | {'cart_item_ids': str(external['cart_item_ids'][0])}
        local_duplicate = client.get('/delivery-quote', params=overlapping)
        assert local_duplicate.status_code == 200 and local_duplicate.json()['eligible'], local_duplicate.text
        rejected = client.post(path, json=payload | {'proofs': [proofs[1], local_duplicate.json()['shipping_voucher_proof']]})
        assert rejected.status_code == 409 and 'Một dòng giỏ hàng' in rejected.json()['detail']
        raw_address = {name:value for name,value in overlapping.items() if name != 'address_id'}
        raw_address |= dict(latitude='21.04', longitude='105.86', shipping_city='Hà Nội')
        attempted = client.get('/delivery-quote', params=raw_address)
        assert attempted.status_code == 200 and 'shipping_voucher_proof' not in attempted.json()
        for actor_id, expected_status in [(1, 403), (3, 403), (4, 403), (5, 409)]:
            actor[0] = actor_id
            assert client.post(path, json=payload).status_code == expected_status
        with sessions() as db:
            assert db.scalar(select(Order.id)) is None and db.scalar(select(Payment.id)) is None
            assert db.scalar(text('SELECT count(*) FROM mixed_voucher_plans')) == 0
            assert db.execute(text("""
                SELECT has_table_privilege('flower_commercial_api', 'public.shipping_voucher_preview_policies', 'SELECT'),
                       has_table_privilege('flower_commercial_api', 'public.shipping_voucher_preview_policies', 'INSERT')
            """)).one() == (True, False)
    finally:
        actor[0] = 2


@pytest.mark.parametrize(('funding', 'shop_id', 'discount', 'expected_net'), [
    ('PLATFORM_FUNDED', None, 2_000, 7_003),
    ('SELLER_FUNDED', 1, 9_003, 0),
])
def test_local_shipping_preview_rounds_driver_entitlement_from_whole_tariff(
        shipping_voucher_target, monkeypatch, funding, shop_id, discount, expected_net):
    client, sessions, _, internal, _, _ = shipping_voucher_target
    monkeypatch.setattr(settings, 'shipping_voucher_preview_enabled', True)
    monkeypatch.setattr(settings, 'driver_earning_rate', Decimal('0.8'))
    monkeypatch.setattr(settings, 'parcel_pricing', ParcelPricing(
        version='fractional-driver-fixture', max_mass_g=2_000, max_length_mm=1_000,
        max_width_mm=1_000, max_height_mm=1_000, volumetric_mm3_per_gram=100_000,
        included_grams=700, step_grams=100, standard_step_fee_vnd=3, express_step_fee_vnd=5,
    ))
    with sessions.begin() as db:
        db.execute(text("""
            INSERT INTO public.shipping_voucher_preview_policies
            (code, version, funding_source, fulfillment, shop_id, destination_codes, starts_at, ends_at, fixed_vnd)
            VALUES ('SHIP-LOCAL-ROUND', 'shipping-test-v1', :funding, '{INTERNAL}', :shop_id, '{01}',
                    now()-interval '1 day', now()+interval '1 day', :discount)
        """), {'funding': funding, 'shop_id': shop_id, 'discount': discount})

    quote = client.get('/delivery-quote', params=internal_params(internal))
    assert quote.status_code == 200 and quote.json()['eligible'], quote.text
    # Two-km Express is 15,000. One 5 VND packing step gives 9,003 VND at the Standard 60% rate.
    assert Decimal(quote.json()['total_fee']) == 9_003
    proof = quote.json()['shipping_voucher_proof']
    response = client.post('/orders/mixed/shipping-voucher-preview', json={
        'voucher_code': 'SHIP-LOCAL-ROUND', 'proofs': [proof],
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['status'] == 'PREVIEW_ONLY'
    assert result['total_shipping_discount_vnd'] == discount
    group, = result['groups']
    assert group['original_shipping_vnd'] == 9_003
    assert group['driver_entitlement_vnd'] == 7_202
    assert group['customer_shipping_vnd'] == expected_net
    assert group['platform_funded_vnd'] == (discount if funding == 'PLATFORM_FUNDED' else 0)
    assert group['seller_funded_vnd'] == (discount if funding == 'SELLER_FUNDED' else 0)
    with sessions() as db:
        assert db.scalar(select(Order.id)) is None
        assert db.scalar(select(Payment.id)) is None


@pytest.mark.parametrize('budgeted', [False, True])
def test_shipping_voucher_holds_one_last_use_and_releases_expired_or_cancelled(request, monkeypatch, budgeted):
    from app.services import shipping_voucher_preview

    client, sessions, _, internal, external, *_ = request.getfixturevalue(
        'shipping_order_target' if budgeted else 'shipping_voucher_target')
    with sessions.begin() as db:
        if budgeted:
            db.execute(text("""
                INSERT INTO shipping_voucher_preview_policies
                    (code,version,funding_source,fulfillment,starts_at,ends_at,percentage_bps,usage_limit,
                     budget_vnd,issued_by,issued_at,max_discount_vnd,min_subtotal_vnd)
                VALUES ('SHIP-HOLD','shipping-test-v1','PLATFORM_FUNDED','{EXTERNAL}',
                        now()-interval '1 hour',now()+interval '1 hour',5000,10,10001,1,clock_timestamp(),10001,1)
            """))
        else:
            db.execute(text("""
                INSERT INTO shipping_voucher_preview_policies
                    (code, version, funding_source, fulfillment, starts_at, ends_at, fixed_vnd, usage_limit)
                VALUES ('SHIP-HOLD','shipping-test-v1','PLATFORM_FUNDED','{EXTERNAL,INTERNAL}',
                        now()-interval '1 hour',now()+interval '1 hour',10001,1)
            """))
        db.add(User(id=4, role='CUSTOMER', full_name='Khách TEST thứ hai', email='shipping-race@example.invalid',
                    password_hash='TEST no login'))
        db.flush()
        cart = Cart(user_id=4)
        db.add(cart)
        db.flush()
        lines = [CartItem(cart_id=cart.id, product_id=1, variant_id=variant, quantity=1) for variant in (1, 2)]
        db.add_all(lines)
        db.flush()
        second_ids = [line.id for line in lines]
        for i in (1, 2):
            a = db.get(CustomerAddress, i)
            db.add(CustomerAddress(id=i+2, customer_id=4, recipient_name=a.recipient_name,
                recipient_phone=a.recipient_phone, address=a.address, city=a.city, district=a.district,
                latitude=a.latitude, longitude=a.longitude))
    monkeypatch.setattr(settings, 'shipping_voucher_preview_enabled', True)
    monkeypatch.setattr(settings, 'commercial_pilot_customer_ids', {2, 4})
    monkeypatch.setattr(routes, 'payos_checkout_available', lambda db, customer_id: customer_id in {2, 4})

    def header_actor(x_test_actor: int = Header()):
        with sessions() as db:
            return db.get(User, x_test_actor)

    client.app.dependency_overrides[current_user] = header_actor
    def headers(i):
        return {'X-Test-Actor': str(i)}

    def payload(i, local, carrier):
        inside = client.get('/delivery-quote', params=internal_params(local), headers=headers(i))
        outside = client.post('/orders/external/quote', json=carrier, headers=headers(i))
        assert inside.status_code == outside.status_code == 200, [inside.text, outside.text]
        proofs = [r.json()['shipping_voucher_proof'] for r in (inside, outside)]
        result = client.post('/orders/mixed/shipping-voucher-preview', json={'voucher_code': 'SHIP-HOLD', 'proofs': proofs},
                             headers=headers(i)).json()
        return dict(hold_id=str(uuid4()), voucher_code='SHIP-HOLD', proofs=proofs,
                    expected_discounts_vnd={f"{r['shop_id']}:{r['fulfillment']}":r['shipping_discount_vnd'] for r in result['groups']})

    path = '/orders/mixed/shipping-voucher-holds'
    first = payload(2, internal, external)
    second = payload(4, internal | {'address_id': 4, 'cart_item_ids': [second_ids[1]]},
        external | {'address_id': 3, 'cart_item_ids': [second_ids[0]]})
    monkeypatch.setattr(settings, 'shipping_voucher_hold_enabled', False)
    assert client.post(path, json=first, headers=headers(2)).status_code == 503
    monkeypatch.setattr(settings, 'shipping_voucher_hold_enabled', True)
    barrier = Barrier(2, timeout=10)
    def reserve(actor, plan):
        barrier.wait()
        return client.post(path, json=plan, headers=headers(actor))

    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(reserve, i, data) for i,data in ((2,first),(4,second))]
        results = [future.result(timeout=20) for future in calls]
    assert sorted(r.status_code for r in results) == [201, 409], [r.text for r in results]
    if budgeted:
        assert 'ngân sách' in next(response.json()['detail'] for response in results if response.status_code == 409)
    winner, loser = ((2, first), (4, second)) if results[0].status_code == 201 else ((4, second), (2, first))
    actor, plan = winner
    location = f"{path}/{plan['hold_id']}"
    assert client.get(location, headers=headers(loser[0])).status_code == 404
    state = client.get(location, headers=headers(actor))
    assert state.status_code == 200 and state.json()['total_shipping_discount_vnd'] == 10001
    assert len(state.json()['groups']) == (1 if budgeted else 2) and state.json()['status'] == 'HELD'
    replay = client.post(path, json=plan | {'proofs': plan['proofs'][::-1]}, headers=headers(actor))
    assert replay.status_code == 200 and replay.json() == state.json()
    assert client.post(f'{location}/cancel', headers=headers(actor)).json()['status'] == 'RELEASED'
    assert client.post(path, json=plan, headers=headers(actor)).status_code == 409
    if budgeted:
        with pytest.raises(DBAPIError, match='quoted policy allocation'), sessions.begin() as db:
            db.execute(text("""
                INSERT INTO public.shipping_voucher_holds (id,customer_id,code,request_hash,allocation,quote_basis,
                     discount_vnd,created_at,expires_at)
                SELECT :new_id,customer_id,code,request_hash,allocation,
                       (SELECT jsonb_agg(CASE WHEN q->>'fulfillment'='EXTERNAL'
                           THEN jsonb_set(q,'{gross_goods_vnd}','0') ELSE q END)
                        FROM jsonb_array_elements(quote_basis) q),
                       discount_vnd,clock_timestamp(),clock_timestamp()+interval '1 minute'
                FROM public.shipping_voucher_holds WHERE id=:old_id
            """), {'new_id': str(uuid4()), 'old_id': plan['hold_id']})
    else:
        with pytest.raises(DBAPIError, match='requires READ COMMITTED'), sessions.begin() as db:
            db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'))
            db.execute(text("""
                INSERT INTO public.shipping_voucher_holds (id,customer_id,code,request_hash,allocation,
                     discount_vnd,created_at,expires_at)
                SELECT :new_id,customer_id,code,request_hash,allocation,discount_vnd,clock_timestamp(),clock_timestamp()+interval '1 minute'
                FROM public.shipping_voucher_holds WHERE id=:source_id
            """), {'new_id': str(uuid4()), 'source_id': plan['hold_id']})
        with pytest.raises(DBAPIError, match='allocation does not reconcile'), sessions.begin() as db:
            db.execute(text("""
                INSERT INTO public.shipping_voucher_holds (id,customer_id,code,request_hash,allocation,
                     discount_vnd,created_at,expires_at)
                SELECT :new_id,customer_id,code,request_hash,allocation,1,clock_timestamp(),clock_timestamp()+interval '1 minute'
                FROM public.shipping_voucher_holds WHERE id=:source_id
            """), {'new_id': str(uuid4()), 'source_id': plan['hold_id']})
    with monkeypatch.context() as short:
        short.setattr(shipping_voucher_preview, 'HOLD_TTL', timedelta(milliseconds=100))
        expired_actor, expired_plan = loser
        assert client.post(path, json=expired_plan, headers=headers(expired_actor)).status_code == 201
    with sessions.begin() as db:
        db.execute(text('SELECT pg_sleep(0.14)'))
    assert client.get(f"{path}/{expired_plan['hold_id']}", headers=headers(expired_actor)).json()['status'] == 'EXPIRED'
    assert client.post(path, json=plan | {'hold_id': str(uuid4())}, headers=headers(actor)).status_code == 201
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM public.shipping_voucher_holds')) == 3
        assert db.scalar(select(Order.id)) is None and db.scalar(select(Payment.id)) is None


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
    assert unresolved.status_code == 409 and 'đối soát payOS' in unresolved.json()['detail']
    with sessions() as db:
        assert db.get(Order, oid).status == 'PENDING_PAYMENT'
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
