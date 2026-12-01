from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import routes
from app.schemas import CartItemQuantityIn


@pytest.fixture(autouse=True)
def stub_cart_row_lock(monkeypatch):
    # These unit fakes exercise cart rules. Writer locking is exercised on PostgreSQL.
    monkeypatch.setattr(routes, "_lock_cart_writer", lambda db, customer_id: None)


class CartSession:
    def __init__(self, item, cart):
        self.item = item
        self.cart = cart
        self.commits = 0

    def scalar(self, _statement):
        return self.item

    def get(self, model, _id):
        return self.cart

    def commit(self):
        self.commits += 1


class AddCartSession:
    def __init__(self, *, product, variant, cart_items=None):
        self.product = product
        self.variant = variant
        self.cart_items = cart_items or []
        self.commits = 0
        self.added = []

    def scalar(self, statement):
        statement_text = str(statement)
        if "carts" in statement_text:
            return SimpleNamespace(id=5, user_id=7)
        if "products" in statement_text:
            return self.product
        if "product_variants" in statement_text:
            return self.variant
        return None

    def get(self, model, _id):
        if model is routes.Product:
            return self.product
        if model is routes.ProductVariant:
            return self.variant
        return None

    def scalars(self, statement):
        self.statement = statement
        return self

    def all(self):
        return self.cart_items

    def add(self, value):
        self.added.append(value)

    def commit(self):
        self.commits += 1


def _objects(*, customer_id=7, stock=4, availability="IN_STOCK"):
    variant = SimpleNamespace(availability_type=availability, stock_quantity=stock)
    product = SimpleNamespace(shop=SimpleNamespace(status="ACTIVE"), status="ACTIVE")
    cart = SimpleNamespace(user_id=customer_id)
    item = SimpleNamespace(id=11, cart_id=5, quantity=1, product=product, variant=variant)
    return item, cart


def test_customer_can_set_cart_quantity_within_stock(monkeypatch):
    item, cart = _objects(stock=4)
    db = CartSession(item, cart)
    monkeypatch.setattr(routes, "validate_commerce_status", lambda *_args: None)

    result = routes.update_cart_item(11, CartItemQuantityIn(quantity=3), SimpleNamespace(id=7, role="CUSTOMER"), db)

    assert result == {"message": "updated", "quantity": 3}
    assert item.quantity == 3
    assert db.commits == 1


def test_cart_quantity_rejects_other_customer_and_over_stock(monkeypatch):
    item, cart = _objects(customer_id=8, stock=4)
    db = CartSession(item, cart)
    monkeypatch.setattr(routes, "validate_commerce_status", lambda *_args: None)
    with pytest.raises(HTTPException) as error:
        routes.update_cart_item(11, CartItemQuantityIn(quantity=2), SimpleNamespace(id=7, role="CUSTOMER"), db)
    assert error.value.status_code == 403

    cart.user_id = 7
    with pytest.raises(HTTPException) as error:
        routes.update_cart_item(11, CartItemQuantityIn(quantity=5), SimpleNamespace(id=7, role="CUSTOMER"), db)
    assert error.value.status_code == 409
    assert item.quantity == 1
    assert db.commits == 0


def test_cart_quantity_rejects_non_customer_and_non_positive_quantity():
    with pytest.raises(ValidationError):
        CartItemQuantityIn(quantity=0)
    item, cart = _objects()
    with pytest.raises(HTTPException) as error:
        routes.update_cart_item(11, CartItemQuantityIn(quantity=2), SimpleNamespace(id=7, role="SELLER"), CartSession(item, cart))
    assert error.value.status_code == 403


def test_cart_quantity_rejects_inactive_product_without_mutation():
    item, cart = _objects()
    item.product.status = "INACTIVE"
    item.product.shop.status = "ACTIVE"
    item.variant.is_active = True
    db = CartSession(item, cart)

    with pytest.raises(HTTPException) as error:
        routes.update_cart_item(11, CartItemQuantityIn(quantity=2), SimpleNamespace(id=7, role="CUSTOMER"), db)

    assert error.value.status_code == 409
    assert item.quantity == 1
    assert db.commits == 0


def test_cart_quantity_rejects_unavailable_variant_without_mutation():
    item, cart = _objects()
    item.variant.is_active = False
    db = CartSession(item, cart)

    with pytest.raises(HTTPException) as error:
        routes.update_cart_item(11, CartItemQuantityIn(quantity=2), SimpleNamespace(id=7, role="CUSTOMER"), db)

    assert error.value.status_code == 409
    assert item.quantity == 1
    assert db.commits == 0


def test_cart_quantity_rejects_missing_item_without_commit():
    class MissingItemSession:
        commits = 0

        def scalar(self, _statement):
            return None

    with pytest.raises(HTTPException) as error:
        routes.update_cart_item(
            901,
            CartItemQuantityIn(quantity=2),
            SimpleNamespace(id=7, role="CUSTOMER"),
            MissingItemSession(),
        )

    assert error.value.status_code == 404


def test_add_cart_rejects_quantity_above_stock_without_commit(monkeypatch):
    item, cart = _objects(stock=4)
    product = item.product
    variant = item.variant
    product.id = 21
    variant.id = 31
    variant.product_id = product.id
    item.option_ids = []
    item.custom_unit_price = None
    db = AddCartSession(product=product, variant=variant, cart_items=[item])
    monkeypatch.setattr(routes, "validate_commerce_status", lambda *_args: None)

    with pytest.raises(HTTPException) as error:
        routes.add_cart(
            routes.CartItemIn(product_id=21, variant_id=31, quantity=4, option_ids=[]),
            SimpleNamespace(id=7, role="CUSTOMER"),
            db,
        )

    assert error.value.status_code == 409
    assert item.quantity == 1
    assert db.commits == 0


def test_add_cart_merges_within_stock(monkeypatch):
    item, cart = _objects(stock=4)
    product = item.product
    variant = item.variant
    product.id = 21
    variant.id = 31
    variant.product_id = product.id
    item.option_ids = []
    item.custom_unit_price = None
    db = AddCartSession(product=product, variant=variant, cart_items=[item])
    monkeypatch.setattr(routes, "validate_commerce_status", lambda *_args: None)

    result = routes.add_cart(
        routes.CartItemIn(product_id=21, variant_id=31, quantity=2, option_ids=[]),
        SimpleNamespace(id=7, role="CUSTOMER"),
        db,
    )

    assert result == {"message": "added", "cart_item_id": item.id}
    assert item.quantity == 3
    assert db.commits == 1
