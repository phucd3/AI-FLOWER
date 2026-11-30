from datetime import date
from decimal import Decimal
from types import SimpleNamespace as Row

import jwt

from app.services import delivery_quote_service as quotes


def test_quote_binds_customer_cart_location_and_each_parcel_fee():
    shop = Row(id=5, latitude=Decimal("21.02"), longitude=Decimal("105.852"))
    item = Row(id=4, quantity=1, variant_id=3, product_id=2, option_ids=[8], product=Row(shop=shop))
    order_date = date(2030, 1, 1)
    secret = "isolated-test-key-for-signed-quote"
    destination = (Decimal("21.03"), Decimal("105.855"))
    digest = quotes.delivery_quote_digest(1, None, destination, "STANDARD", order_date, "10:00-11:00", [item], {5: 9000})
    token = quotes.issue_delivery_quote(digest, secret)
    same_price = quotes.delivery_quote_digest(1, None, destination, "STANDARD", order_date, "10:00-11:00", [item], {5: Decimal("9000.00")})
    quote_id = quotes.verified_delivery_quote_id(token, same_price, secret)
    assert quote_id
    second_token = quotes.issue_delivery_quote(digest, secret)
    assert quote_id != quotes.verified_delivery_quote_id(second_token, same_price, secret)
    assert not quotes.verified_delivery_quote_id(token, digest, "another-isolated-test-quote-key")
    for customer, point, fee in ((2, destination, 9000), (1, (Decimal("21.05"), destination[1]), 9000), (1, destination, 12000)):
        different = quotes.delivery_quote_digest(customer, None, point, "STANDARD", order_date, "10:00-11:00", [item], {5: fee})
        assert not quotes.verified_delivery_quote_id(token, different, secret)
    item.quantity = 2
    changed_cart = quotes.delivery_quote_digest(1, None, destination, "STANDARD", order_date, "10:00-11:00", [item], {5: 9000})
    assert not quotes.verified_delivery_quote_id(token, changed_cart, secret)


def test_expired_missing_and_invalid_quotes_are_rejected():
    secret = "isolated-test-key-for-signed-quote"
    expired = jwt.encode({"digest": "test", "exp": 1, "jti": "expired-quote"},
                         quotes._quote_signing_key(secret), algorithm="HS256")
    for token in (None, "", "invalid", expired):
        assert not quotes.verified_delivery_quote_id(token, "test", secret)


def test_quote_for_an_old_loyalty_policy_cannot_be_reused():
    key = "isolated-test-key-for-signed-quote"
    args = (1, None, (None, None), "STANDARD", date(2030, 1, 1), "17:00-18:00", [], {})
    first = quotes.delivery_quote_digest(*args, loyalty_policy_id=5)
    token = quotes.issue_delivery_quote(first, key)
    assert not quotes.verified_delivery_quote_id(token, quotes.delivery_quote_digest(*args, loyalty_policy_id=6), key)
