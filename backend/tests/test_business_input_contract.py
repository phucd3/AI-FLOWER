"""Isolated write validation. Never start the cloud lifespan or call providers."""
import asyncio
from decimal import Decimal

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker

from app import schemas as s
from app.api import routes
from app.database import get_db
from app.models import (CartItem, CustomerAddress, Order, Payment, ProductVariant,
                        VoucherRedemption, WalletTransaction)
from test_full_demo_acceptance import demo_db


def address():
    return dict(recipient_name="Nguyễn An", recipient_phone="0901234567", address="123 Phố Huế")


def checkout():
    data = address()
    data["shipping_address"] = data.pop("address")
    return dict(data, requested_delivery_date=routes._business_today().isoformat())


@pytest.mark.parametrize("field,value", [
    ("recipient_name", "An 123"), ("recipient_phone", "abcdefgh"),
    ("address", "     "), ("address", "123 A\u200b"), ("address", "123 A\0"),
    ("city", "Huế\0"), ("district", "Quận 1\0"), ("note", "A\0"),
    ("address", "A"*256),
])
def test_address_input(monkeypatch, field, value):
    monkeypatch.setattr(s.settings, "app_env", "academic_demo")
    with pytest.raises(ValidationError):
        s.CustomerAddressIn(**{**address(), field: value})


@pytest.mark.parametrize("value", [True, 1.0, "1", 0, -1, 2**31])
@pytest.mark.parametrize("model,key", [(s.CheckoutIn, "address_id"), (s.AdminAssignDriverIn, "driver_id")])
def test_write_identifiers(model, key, value):
    with pytest.raises(ValidationError):
        model(**(checkout() if model is s.CheckoutIn else {}), **{key: value})


@pytest.mark.parametrize("field,value", [
    ("stock_quantity", True), ("stock_quantity", "1"), ("stock_quantity", 1.0),
    ("stock_quantity", 2**31), ("price", "1e3"), ("price", "10000000000"),
    ("price", "1.001"), ("price", "NaN"), ("price", 0), ("price", -1),
    ("price", "Infinity"), ("price", "1,000"), ("name", "   "),
])
def test_variant_input_academic(monkeypatch, field, value):
    monkeypatch.setattr(s.settings, "app_env", "academic_demo")
    with pytest.raises(ValidationError):
        s.ProductVariantIn(**{"name": "Bó 2", "price": 1, field: value})


@pytest.mark.parametrize("field,value", [
    ("name", "Bó 2\x00"), ("name", "Bó\u200b2"), ("description", "A\x00"),
    ("variants", [{"name": "A", "price": 20, "sku": "B\x00"}]),
    ("image_urls", ["image\x00"]),
])
def test_catalog_text(field, value):
    with pytest.raises(ValidationError):
        s.ProductCreateIn(**{"name": "Bó 2", "base_price": 20, field: value})


def test_valid_boundaries(monkeypatch):
    monkeypatch.setattr(s.settings, "app_env", "academic_demo")
    assert s.CustomerAddressIn(**address()).recipient_name == "Nguyễn An"
    assert s.CustomerAddressIn(**{**address(), "address": "9"*255}).address == "9"*255
    assert s.CheckoutIn(**checkout(), address_id=1).address_id == 1
    assert s.AdminAssignDriverIn(driver_id=2**31-1).driver_id == 2**31-1
    assert s.ProductVariantIn(name="Bó 2", price=Decimal("9999999999.99"), stock_quantity=0).stock_quantity == 0
    assert s.ProductOptionIn(name="Thiệp", price=0).price == 0


@pytest.mark.parametrize("case", ["name", "phone", "saved", "foreign", "blank", "long", "nul", "new_address"])
def test_academic_rejected_writes_leave_cart_and_history(demo_db, monkeypatch, case):
    db = demo_db["db"]
    buyer = demo_db["users"]["customer"]
    old = CustomerAddress(customer_id=buyer.id, **{**address(), "recipient_name": "Legacy 123"})
    db.add_all([old, CartItem(cart_id=1, product_id=1, variant_id=1, quantity=1)])
    db.commit()
    def state():
        db.expire_all()
        return ([db.query(t).count() for t in (Order, Payment, WalletTransaction, VoucherRedemption, CustomerAddress)],
                db.get(ProductVariant, 1).stock_quantity, db.query(CartItem).one().quantity, old.recipient_name)
    before = state()
    sessions = sessionmaker(bind=db.get_bind(), autoflush=False)
    def session():
        with sessions() as conn:
            yield conn
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[routes.current_user] = lambda: buyer
    monkeypatch.setattr(s.settings, "app_env", "academic_demo")
    monkeypatch.setattr(s.settings, "road_distance_provider", "simulated_demo")
    changes = {"name": dict(recipient_name="Lan 123"), "phone": dict(recipient_phone="notphone"),
               "saved": dict(address_id=old.id), "foreign": dict(address_id=old.id+1),
               "blank": dict(shipping_address=" "*5), "long": dict(shipping_address="A"*256),
               "nul": dict(shipping_address="123 B\0"), "new_address": {}}
    async def send():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as client:
            if case == "new_address":
                return await client.post("/customer/addresses", json={**address(), "address": "     "})
            return await client.post("/orders/checkout", json={**checkout(), **changes[case]},
                                     headers={"Idempotency-Key": "test-invalid-contact"})
    result = asyncio.run(send())
    assert (result.status_code, state()) == (404 if case == "foreign" else 422, before)
