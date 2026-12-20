"""Mixed-tender freight scope against real preview, hold, quote and SQL budget guards."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.models import Cart, CartItem, ProductVariant
from app.services import shipping_voucher_preview
from test_catalog_verified_sales_search import catalog
from test_external_checkout import checkout
from test_external_claims import claims
from test_external_finance import carrier_finance, confirmed
from test_external_lifecycle import lifecycle
from test_external_refund_postgres import funded_checkout
from test_external_shipping_tariffs import freight
from test_external_stock_issue import stock
from test_local_shipping_checkout_pg import local_target
from test_mixed_voucher_reservations_pg import (
    admin_decision_windows, internal_params, mixed_voucher_target, shipping_order_target, shipping_voucher_target,
)
from test_prepaid_driver_payos_pg import prepaid_driver_target, prepaid_voucher_target


PREVIEW = '/orders/mixed/shipping-voucher-preview'
HOLD = '/orders/mixed/shipping-voucher-holds'


@pytest.mark.parametrize(('method', 'funding'), [
    ('COD', 'SELLER_FUNDED'), ('PAYOS', 'SELLER_FUNDED'),
    ('COD', 'PLATFORM_FUNDED'), ('PAYOS', 'PLATFORM_FUNDED'),
])
def test_mixed_tender_respects_shipping_voucher_scope(prepaid_voucher_target, funded_checkout, method, funding):
    client, sessions, actor, internal = prepaid_voucher_target
    now = datetime.now(timezone.utc)
    other_method = 'PAYOS' if method == 'COD' else 'COD'
    actor[0] = 2
    params = internal_params(internal) | {'payment_method': method}
    matching = client.get('/delivery-quote', params=params)
    assert matching.status_code == 200, matching.text
    matching = matching.json()['shipping_voucher_proof']
    assert matching['payment_method'] == method
    with sessions.begin() as db:
        variant = db.get(ProductVariant, 3)
        variant.shipping_method = 'INTERNAL'
        cart = db.scalar(select(Cart).where(Cart.user_id == 2))
        line = CartItem(cart_id=cart.id, product_id=variant.product_id, variant_id=variant.id, quantity=1)
        db.add(line)
        db.flush()
        unrelated = shipping_voucher_preview.quote_proof(db, 2, 2, 'INTERNAL', 'Hà Nội', [line.id],
            date.fromisoformat(matching['service_date']), variant.price, Decimal(9_003),
            now + timedelta(minutes=10), payment_method=other_method)
        requoted = shipping_voucher_preview.quote_proof(db, 2, 2, 'INTERNAL', 'Hà Nội', [line.id],
            date.fromisoformat(matching['service_date']), variant.price, Decimal(9_009),
            now + timedelta(minutes=10), payment_method=method)
    code = 'MIX-LOCAL-FREIGHT'
    policy = dict(code=code, fulfillment=['INTERNAL'], payment_method=method, shop_id=1,
        funding_source=funding, starts_at=(now-timedelta(minutes=1)).isoformat(),
        ends_at=(now+timedelta(hours=1)).isoformat(), fixed_vnd=2_000, budget_vnd=2_000,
        usage_limit=1, per_customer_limit=1)
    if funding == 'SELLER_FUNDED':
        actor[0] = 3
        issued = client.post('/seller/shipping-vouchers', json=policy)
    else:
        actor[0] = 1
        issued = confirmed(funded_checkout, '/api/v1/admin/shipping-vouchers', policy)[0]
    assert issued.status_code == 201, issued.text
    actor[0] = 2
    payload = {'voucher_code': code, 'proofs': [matching, unrelated]}
    alone = client.post(PREVIEW, json=payload | {'proofs': [matching]})
    mixed = client.post(PREVIEW, json=payload)
    assert alone.status_code == mixed.status_code == 200, mixed.text
    assert alone.json() == mixed.json()
    group, = mixed.json()['groups']
    assert (group['shop_id'], group['payment_method'], group['driver_entitlement_vnd'],
            group['shipping_discount_vnd'], group['customer_shipping_vnd']) == (1, method, 7_202, 2_000, 7_003)
    assert group['seller_funded_vnd'] == (2_000 if funding == 'SELLER_FUNDED' else 0)
    assert group['platform_funded_vnd'] == (2_000 if funding == 'PLATFORM_FUNDED' else 0)
    assert client.post(PREVIEW, json=payload | {'proofs': [matching | {'payment_method': other_method}, unrelated]}).status_code == 409
    assert client.post(PREVIEW, json=payload | {'proofs': [unrelated]}).status_code == 409

    # A fresh quote for the unrelated group changes neither the preview nor the held DB allocation.
    payload['proofs'] = [matching, requoted]
    assert client.post(PREVIEW, json=payload).json() == alone.json()
    hold_id = str(uuid4())
    request = payload | {'hold_id': hold_id, 'expected_discounts_vnd': {'1:INTERNAL': 2_000}}
    assert client.post(HOLD, json=request | {'expected_discounts_vnd': {'1:INTERNAL': 1_999}}).status_code == 409
    created = client.post(HOLD, json=request)
    assert created.status_code == 201, created.text
    assert client.post(HOLD, json=request).json() == created.json()
    assert client.post(HOLD, json=request | {'proofs': [matching, unrelated]}).json() == created.json()
    with sessions() as db:
        allocation, basis = db.execute(text(
            'SELECT allocation, quote_basis FROM shipping_voucher_holds WHERE id=:id'
        ), {'id': hold_id}).one()
        assert [row['shop_id'] for row in allocation] == [1]
        assert [row['shop_id'] for row in basis] == [1]
        assert db.scalar(text('SELECT count(*) FROM orders')) == 0
        assert db.scalar(text('SELECT count(*) FROM payments')) == 0

    held = params | {'shipping_voucher_hold_id': hold_id}
    priced = client.get('/delivery-quote', params=held)
    assert priced.status_code == 200, priced.text
    assert Decimal(priced.json()['total_fee']) == 7_003
    assert client.get('/delivery-quote', params=held | {'payment_method': other_method}).status_code == 422
    released = client.post(f'{HOLD}/{hold_id}/cancel')
    assert released.status_code == 200, released.text
    assert released.json()['status'] == 'RELEASED'
    assert client.get('/delivery-quote', params=held).status_code == 409
