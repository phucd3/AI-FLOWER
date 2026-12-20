"""Seller pickup policy exercised through guarded API on disposable PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.api import routes
from app.config import settings
from app.models import Cart, CartItem, Delivery, Order, RoutingLocationApproval, Shop
from app.services.seller_pickup import for_delivery
from test_bl312_guarded_payos_pg import create, guarded_payos
from test_catalog_verified_sales_search import catalog
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_limited_live_payos_pg import REAL_PARCEL_FARES, REAL_TARIFF, limited_live_payos, quote, quote_response
from test_marketplace_postgres_migrations import script
from test_minimum_order_payable_pg import minimum_schema

MIGRATION = '20261224_seller_verified_pickup'


@pytest.fixture
def pickup_target(limited_live_payos, monkeypatch):
    client_for, sessions, request, *_ = limited_live_payos
    with sessions.begin() as db:
        script(db, '20261129_provider_location_verification.up.sql')
        script(db, '20261215_owner_confirmed_location.up.sql')
        script(db, f'{MIGRATION}.up.sql')
        db.delete(db.get(RoutingLocationApproval, ('shop', 1)))
    flags = {
        'commercial_seller_pickup_confirmation_enabled': True,
        'commercial_pilot_total_vnd': 5_000_000,
        'commercial_pilot_customer_daily_vnd': 5_000_000,
    }
    for name, value in flags.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(routes, 'quote_delivery_fee', REAL_TARIFF)
    monkeypatch.setattr(routes, 'quote_parcel_fees', REAL_PARCEL_FARES)
    payload = {'name': 'Vườn Đỏ', 'address': '12 Đường Lấy Hoa TEST', 'city': 'Hồ Chí Minh',
               'district': 'Quận 1', 'latitude': '21.0300000', 'longitude': '105.8500000'}
    try:
        yield client_for, sessions, request | {'payment_method': 'COD'}, payload
    finally:
        with sessions.begin() as db:
            # This fixture owns the temporary DB and its synthetic rows.
            db.execute(text('DROP TRIGGER shop_pickup_address_lock ON public.shops'))
            db.execute(text('DROP FUNCTION public.enforce_shop_pickup_address_lock()'))
            db.execute(text('DROP TABLE public.delivery_pickup_address, public.shop_pickup_address_history'))
            db.execute(text('DROP FUNCTION public.deny_pickup_history_changes()'))
            db.execute(text('DROP FUNCTION public.check_delivery_pickup_shop()'))
            db.execute(text('DROP FUNCTION public.consume_routing_location_proof(text,timestamptz)'))
            db.execute(text('DROP TABLE public.routing_location_proof_uses'))


def confirmed(client, payload):
    return client.put('seller/shop', json=payload | {'pickup_address_confirmed': True})


def test_seller_confirmation_unlocks_quote_and_serializes_seven_day_lock(pickup_target):
    client_for, sessions, request, payload = pickup_target
    seller, customer = client_for(3), client_for()
    before = quote_response(customer, request).json()
    assert not before['eligible'] and before['reason'] == 'PICKUP_UNVERIFIED'
    assert seller.put('seller/shop', json=payload).status_code == 422
    assert confirmed(customer, payload).status_code == 403
    assert confirmed(seller, payload | {'latitude': 'NaN'}).status_code == 422
    assert seller.put('seller/shop?shop_id=999999', json=payload | {'pickup_address_confirmed': True}).status_code == 404
    assert seller.get('seller/shop?shop_id=999999').status_code == 404
    assert confirmed(seller, payload | {'latitude': '91'}).status_code == 422
    assert confirmed(seller, payload | {'latitude': '0', 'longitude': '0'}).status_code == 422
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(
            lambda change: confirmed(client_for(3), payload | change),
            ({'latitude': '21.03000005'}, {'latitude': '21.03100005', 'address': '14 Đường Lấy Hoa TEST'}),
        ))
    assert sorted(reply.status_code for reply in replies) == [200, 409]
    current = next(reply.json() for reply in replies if reply.status_code == 200)
    assert current['routing_verified'] and current['routing_verification_source'] == 'OWNER_CONFIRMED'
    assert current['pickup_confirmed_at'] and current['pickup_locked_until']
    with sessions.begin() as db:
        assert db.scalar(text('SELECT count(*) FROM public.shop_pickup_address_history')) == 1
        observed = db.execute(text('SELECT confirmed_at FROM public.shop_pickup_address_history')).scalar_one()
    saved = client_for(3).get('seller/shop').json()
    assert saved['pickup_revision'] == current['pickup_revision'] and saved['pickup_locked_until'] == current['pickup_locked_until']
    same = {key: current[key] for key in payload}
    raw_latitude = '21.03000005' if current['address'] == payload['address'] else '21.03100005'
    replay = confirmed(seller, same | {'latitude': raw_latitude}).json()
    assert replay['pickup_locked_until'] == current['pickup_locked_until']
    with sessions.begin() as db:
        assert db.scalar(text('SELECT confirmed_at FROM public.shop_pickup_address_history')) == observed
    rejected = seller.put('seller/shop', json=same | {'longitude': '105.851'})
    assert rejected.status_code == 409 and rejected.json()['detail']['message'] == 'ADDRESS_CHANGE_LOCKED'
    standard = quote(customer, request)
    assert standard['eligible'], standard
    assert Decimal(standard['total_fee']) == 9000


def test_seller_after_168_hours_keeps_order_pickup_snapshot(pickup_target):
    client_for, sessions, request, payload = pickup_target
    seller, customer = client_for(3), client_for()
    accepted = confirmed(seller, payload)
    assert accepted.status_code == 200, accepted.text
    quoted = quote(customer, request)
    order_result = create(customer, request | {'expected_total': quoted['total_amount'],
                                               'delivery_quote_token': quoted['delivery_quote_token']})
    assert order_result.status_code == 201, order_result.text
    order_id = order_result.json()['id']
    with sessions.begin() as db:
        # Move this synthetic clock marker to the eligibility boundary. Disable
        # the immutable history trigger only under the disposable fixture owner.
        db.execute(text('ALTER TABLE public.shop_pickup_address_history DISABLE TRIGGER shop_pickup_history_immutable'))
        db.execute(text("UPDATE public.shop_pickup_address_history SET confirmed_at=clock_timestamp()-interval '168 hours'"))
        db.execute(text('ALTER TABLE public.shop_pickup_address_history ENABLE TRIGGER shop_pickup_history_immutable'))
        order = db.get(Order, order_id)
        delivery_id = order.seller_orders[0].delivery.id
        assert for_delivery(db.get(Delivery, delivery_id), db)['address'] == payload['address']
    next_address = payload | {'address': '16 Đường Lấy Hoa TEST', 'longitude': '105.852'}
    changed = confirmed(seller, next_address)
    assert changed.status_code == 200, changed.text
    assert changed.json()['pickup_revision'] != accepted.json()['pickup_revision']
    with sessions.begin() as db:
        delivery = db.get(Delivery, delivery_id)
        pickup = for_delivery(delivery, db)
        assert (pickup['address'], pickup['longitude']) == (payload['address'], Decimal('105.85'))
        assert delivery.shop_longitude == Decimal('105.85')
        assert delivery.delivery_fee == Decimal(quoted['total_fee'])
        assert db.get(Shop,1).address == next_address['address']
        assert db.scalar(text('SELECT count(*) FROM public.shop_pickup_address_history')) == 2
        cart = db.scalar(select(Cart).where(Cart.user_id == 2))
        db.add(CartItem(cart_id=cart.id, product_id=1, variant_id=1, quantity=1))
    next_quote = quote(customer, request)
    second = create(customer, request | {'expected_total': next_quote['total_amount'],
                                         'delivery_quote_token': next_quote['delivery_quote_token']})
    assert second.status_code == 201, second.text
    with sessions() as db:
        new_delivery = db.get(Order, second.json()['id']).seller_orders[0].delivery
        assert for_delivery(new_delivery, db)['address'] == next_address['address']
        assert new_delivery.shop_longitude == Decimal('105.852')



def test_seller_confirmation_uses_database_coordinate_representation(pickup_target):
    client_for, sessions, _, payload = pickup_target
    seller = client_for(3)
    accepted = confirmed(seller, payload | {"latitude": "-0.00000004"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["routing_verified"]
    saved = seller.get("seller/shop").json()
    assert saved["routing_verified"] and Decimal(saved["latitude"]) == 0
    assert not Decimal(saved["latitude"]).is_signed()
    with sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM public.shop_pickup_address_history")) == 1
