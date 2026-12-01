from decimal import Decimal

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError

from app.api import routes
from app.models import (
    AvailabilityCalendar, CartItem, CheckoutRequest, Order, Payment, ProductVariant,
    User, VoucherRedemption, Wallet, WalletTransaction,
)
from app.schemas import CartItemIn, CartItemQuantityIn, CheckoutIn
from test_full_demo_acceptance import demo_db


@pytest.mark.parametrize("value", [True, False, 0, -1, 1.0, 1.5, "1", 2147483648])
def test_quantity_schema_rejects_coercion_and_overflow(value):
    with pytest.raises(ValidationError):
        CartItemQuantityIn(quantity=value)
    with pytest.raises(ValidationError):
        CartItemIn(product_id=1, variant_id=1, quantity=value)


def test_id_and_quantity_boundary_use_postgres_integer():
    assert CartItemQuantityIn(quantity=2147483647).quantity == 2147483647
    for fields in ({"product_id": True}, {"variant_id": "1"}, {"option_ids": [0]}, {"option_ids": [2147483648]}):
        with pytest.raises(ValidationError):
            CartItemIn(**({"product_id": 1, "variant_id": 1} | fields))


@pytest.mark.parametrize("raw", ["", " ", ",", "1,", "1,,2", "1e2", "0", "-2", "2147483648"])
def test_explicit_selection_never_means_whole_cart(raw):
    with pytest.raises(HTTPException) as error:
        routes._parse_cart_item_ids(raw)
    assert error.value.status_code == 400


def test_omitted_selection_preserves_legacy_contract():
    assert routes._parse_cart_item_ids(None) is None
    assert routes._parse_cart_item_ids("1, 2,1") == {1, 2}


def test_accumulated_preorder_cart_quantity_cannot_overflow(demo_db):
    db = demo_db["db"]
    customer = demo_db["users"]["customer"]
    db.get(ProductVariant, 1).availability_type = "PRE_ORDER"
    first = routes.add_cart(CartItemIn(product_id=1, variant_id=1, quantity=2147483647), customer, db)
    with pytest.raises(HTTPException) as error:
        routes.add_cart(CartItemIn(product_id=1, variant_id=1, quantity=1), customer, db)
    assert error.value.status_code == 409
    db.rollback()
    assert db.get(CartItem, first["cart_item_id"]).quantity == 2147483647
    assert db.query(Order).count() == db.query(WalletTransaction).count() == 0


def test_wallet_recovery_after_commit_is_read_only_and_scoped(demo_db):
    db = demo_db["db"]
    customer = demo_db["users"]["customer"]
    db.add(Wallet(user_id=customer.id, balance=Decimal("900000")))
    db.add(User(email="other-qa04@example.org", full_name="Fixture Customer", role="CUSTOMER", status="ACTIVE", password_hash="unused"))
    db.commit()
    other = db.query(User).filter_by(email="other-qa04@example.org").one()
    key = "fixture-checkout-qa04"
    assert routes.checkout_recovery(Response(), key, customer, db) == {"order_id": None}
    line = routes.add_cart(CartItemIn(product_id=1, variant_id=1, quantity=2), customer, db)["cart_item_id"]
    body = dict(recipient_name="Alice Customer", recipient_phone="0901234567",
                latitude=Decimal("10.775"), longitude=Decimal("106.706"),
                shipping_address="12 Nguyễn Huệ", shipping_city="Hồ Chí Minh", shipping_district="Quận 1",
                requested_delivery_date=routes._business_today(), requested_time_slot="10:00-11:00",
                delivery_type="STANDARD", payment_method="WALLET", cart_item_ids=[line])
    order = routes.checkout(CheckoutIn(**body), Response(), customer, db, key)
    assert db.get(CartItem, line) is None
    wallet = db.query(Wallet).filter_by(user_id=customer.id).one()
    assert wallet.balance == Decimal("900000") - order.total_amount
    assert db.query(Payment).one().amount == order.total_amount
    assert db.query(WalletTransaction).count() == 1

    def state():
        db.expire_all()
        return (tuple(db.query(model).count() for model in (Order, Payment, WalletTransaction, VoucherRedemption, CheckoutRequest)),
                wallet.balance, db.get(ProductVariant, 1).stock_quantity,
                db.get(AvailabilityCalendar, 1).reserved_quantity)

    before = state()
    response = Response()
    assert routes.checkout_recovery(response, key, customer, db) == {"order_id": order.id, "payment_method": "WALLET"}
    assert response.headers["cache-control"] == "no-store"
    assert routes.checkout_recovery(Response(), key, other, db) == {"order_id": None}
    replay = Response()
    assert routes.checkout(CheckoutIn(**body), replay, customer, db, key).id == order.id
    assert replay.status_code == 200
    assert state() == before
