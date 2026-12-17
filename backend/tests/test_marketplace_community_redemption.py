"""Two independent followers can save a voucher; only one can buy its last use."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import Request
from sqlalchemy import text

from app.api import routes
from app.auth import current_user
from app.config import settings
from app.models import Cart, CartItem, CustomerAddress, User, Voucher
from test_marketplace_community import community
from test_external_refund_postgres import funded_checkout
from test_external_finance import carrier_finance
from test_external_claims import claims
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog


def test_two_followers_can_save_but_only_one_redeems_last_use(community, monkeypatch):
    target, voucher_id = community
    client, sessions, _, _, base = target
    with sessions.begin() as db:
        db.add(User(id=4, full_name='Second Customer', email='second-customer@example.com',
                    password_hash='unused', role='CUSTOMER'))
        db.flush()
        db.add(CustomerAddress(id=4, customer_id=4, recipient_name='Khách Thử Hai',
                               recipient_phone='0900000002', address='12 Đường Kiểm Thử',
                               city='Hồ Chí Minh', district='Phường Kiểm Thử'))
        cart = Cart(user_id=4)
        db.add(cart)
        db.flush()
        db.add(CartItem(cart_id=cart.id, product_id=1, variant_id=1, quantity=1))
        db.get(Voucher, voucher_id).usage_limit = 1
    monkeypatch.setattr(settings, 'commercial_pilot_customer_ids', {2, 4})
    monkeypatch.setattr(routes, 'payos_checkout_available', lambda db, uid: uid in (2, 4))

    def actor(request: Request):
        user_id = int(request.headers['X-Test-Actor'])
        assert user_id in (1, 2, 4)
        with sessions() as db:
            return db.get(User, user_id)

    client.app.dependency_overrides[current_user] = actor
    header = lambda user_id: {'X-Test-Actor': str(user_id)}
    publication = f'/api/v1/marketplace/vouchers/{voucher_id}/publication'
    save = f'/api/v1/marketplace/vouchers/{voucher_id}/save'
    assert client.post(publication, headers=header(1), json={'followers_only': True}).status_code == 200
    for user_id in (2, 4):
        assert client.put('/api/v1/marketplace/shops/1/follow', headers=header(user_id)).status_code == 200
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda uid: client.put(save, headers=header(uid)), (2, 4)))
    assert all(response.status_code == 200 for response in responses)
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM marketplace_customer_vouchers')) == 2
        assert db.scalar(text('SELECT count(*) FROM voucher_redemptions')) == 0
    quoted = {}
    for user_id in (2, 4):
        prepared = base | {'address_id': user_id if user_id == 4 else 1, 'loyalty_points': 0}
        quote = client.post('/orders/external/quote', headers=header(user_id), json=prepared)
        assert quote.status_code == 200, quote.text
        quote = quote.json()
        quoted[user_id] = prepared | {'delivery_quote_token': quote['delivery_quote_token'],
                                      'expected_total': quote['total_amount']}
    barrier = Barrier(2, timeout=10)

    def place_order(user_id):
        barrier.wait()
        return client.post('/orders/checkout', json=quoted[user_id],
                           headers=header(user_id) | {'Idempotency-Key': uuid4().hex})

    with ThreadPoolExecutor(max_workers=2) as pool:
        orders = list(pool.map(place_order, (2, 4)))
    assert [result.status_code for result in orders].count(201) == 1, [r.text for r in orders]
    loser = next(result for result in orders if result.status_code != 201)
    assert loser.status_code in (400, 409), loser.text
    assert 'hết lượt' in loser.text, loser.text
    with sessions() as db:
        assert db.get(Voucher, voucher_id).used_count == 1
        assert db.scalar(text('SELECT count(*) FROM orders')) == 1
        assert db.scalar(text('SELECT count(*) FROM voucher_redemptions')) == 1
        assert db.scalar(text('SELECT sum(platform_vnd) FROM commercial_voucher_item_funding')) == 1
        assert db.scalar(text('SELECT count(*) FROM wallet_transactions')) == 0


@pytest.mark.parametrize('product_ids,variant_ids', [('[3]', '[]'), ('[]', '[4]')])
def test_saved_follower_voucher_rejects_ineligible_cart_lines(community, product_ids, variant_ids):
    target, voucher_id = community
    client, sessions, _, actor, base = target
    with sessions.begin() as db:
        db.execute(text('UPDATE commercial_voucher_terms SET product_ids=CAST(:products AS jsonb), '
                        'variant_ids=CAST(:variants AS jsonb) WHERE voucher_id=:id'),
                   {'products': product_ids, 'variants': variant_ids, 'id': voucher_id})
    actor[0] = 1
    publication = f'/api/v1/marketplace/vouchers/{voucher_id}/publication'
    assert client.post(publication, json={'followers_only': True}).status_code == 200
    actor[0] = 2
    assert client.put('/api/v1/marketplace/shops/1/follow').status_code == 200
    assert client.put(f'/api/v1/marketplace/vouchers/{voucher_id}/save').status_code == 200
    result = client.post('/orders/external/quote', json=base)
    assert result.status_code == 400, result.text
    assert 'không tạo khoản giảm giá' in result.text
    with sessions() as db:
        assert db.get(Voucher, voucher_id).used_count == 0
        for table in ('orders', 'voucher_redemptions', 'commercial_voucher_item_funding'):
            assert db.scalar(text(f'SELECT count(*) FROM {table}')) == 0
