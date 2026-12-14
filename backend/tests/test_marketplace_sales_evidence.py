"""Delivered history with missing proof stays unknown on every public surface."""
import pytest
from sqlalchemy import select
from app.models import Payment
from test_catalog_verified_sales_search import catalog, sale


@pytest.mark.parametrize('gap', ['missing_payment', 'pending_payment', 'unpaid_order', 'refunded_payment'])
def test_completed_history_without_complete_payment_is_unknown_not_zero(catalog, gap):
    client, sessions, _ = catalog
    with sessions.begin() as db:
        order, payment, parcels = sale(db)
        if gap == 'missing_payment':
            db.delete(payment)
        elif gap == 'pending_payment':
            payment.status = 'PENDING'
        elif gap == 'unpaid_order':
            order.payment_status = 'UNPAID'
        else:
            payment.status = order.payment_status = 'REFUNDED'
    for path in ['/products/1', '/products', '/shops/1']:
        body = client.get(path).json()
        product = (body if path == '/products/1' else
                   next(row for row in (body['products']+body.get('featured_products', [])
                                        if isinstance(body, dict) else body) if row['id'] == 1))
        assert product['sold_quantity'] is None
        assert product['sold_quantity_status'] == 'UNAVAILABLE'
        assert product['variants'][0]['sold_quantity'] is None
    with sessions.begin() as db:
        sale(db, ((1, 1, 1),))
    product = client.get('/products/1').json()
    assert product['sold_quantity'] == 1 and product['sold_quantity_status'] == 'PARTIAL'


def test_no_completed_history_is_confirmed_zero(catalog):
    client, _, _ = catalog
    product = client.get('/products/1').json()
    assert product['sold_quantity'] == 0 and product['sold_quantity_status'] == 'NONE'
