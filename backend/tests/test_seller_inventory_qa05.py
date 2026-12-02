from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError

from app.api import routes
from app.api.inventory_costing import ReceiptIn
from app.models import InventoryBatch, ProductVariant
from app.schemas import CartItemIn, CheckoutIn, InventoryBatchIn, ProductCreateIn, ProductUpdateIn
from app.services.inventory_service import InventoryReservationError, sellable_stock
from test_full_demo_acceptance import demo_db


def payload(**patch):
    return dict(name="Hoa TEST", description="Đã sửa", base_price=200000,
                variants=[dict(id=1, name="Mẫu TEST", price=200000, stock_quantity=10)]) | patch


def test_old_product_form_does_not_restore_stock_after_checkout(demo_db, monkeypatch):
    db = demo_db["db"]
    seller = demo_db["users"]["seller"]
    customer = demo_db["users"]["customer"]
    variant = db.get(ProductVariant, 1)
    variant.stock_quantity = 10
    db.commit()
    old = ProductUpdateIn(**payload())
    line = routes.add_cart(CartItemIn(product_id=1, variant_id=1, quantity=3), customer, db)["cart_item_id"]
    order = routes.checkout(CheckoutIn(
        recipient_name="Alice Customer", recipient_phone="0901234567", shipping_address="12 Nguyễn Huệ",
        shipping_city="Hồ Chí Minh", shipping_district="Quận 1", latitude=Decimal("10.775"),
        longitude=Decimal("106.706"), requested_delivery_date=routes._business_today(), requested_time_slot="10:00-11:00",
        delivery_type="STANDARD", payment_method="COD", cart_item_ids=[line],
    ), Response(), customer, db, "fixture-qa05-stock")
    assert order.items[0].inventory_reservation["source"] == "VARIANT"
    assert variant.stock_quantity == 7
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    routes.update_seller_product(1, old, seller, db)
    assert variant.stock_quantity == 7
    from app.schemas import DirectStockIn

    with pytest.raises(HTTPException) as refused:
        routes.adjust_direct_stock(1, DirectStockIn(expected_quantity=10, quantity=9), seller, db)
    assert refused.value.status_code == 409
    db.rollback()
    with pytest.raises(HTTPException) as refused:
        routes.update_seller_product(1, ProductUpdateIn(**payload(variants=[{
            **payload()["variants"][0], "availability_type": "PRE_ORDER",
        }])), seller, db)
    assert refused.value.status_code == 409


def test_catalog_rejects_duplicate_ids_and_unknown_category(demo_db, monkeypatch):
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    db = demo_db["db"]
    seller = demo_db["users"]["seller"]
    for fields in ({"variants": payload()["variants"] * 2}, {"category_id": 2147483647}, {"options": [{"id": 123, "name": "Thiệp TEST", "price": 0}]}):
        with pytest.raises(HTTPException) as refused:
            routes.update_seller_product(1, ProductUpdateIn(**payload(**fields)), seller, db)
        assert refused.value.status_code == 422
        db.rollback()


def test_batch_transition_preserves_direct_stock_and_local_expiry(demo_db, monkeypatch):
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    db = demo_db["db"]
    seller = demo_db["users"]["seller"]
    variant = db.get(ProductVariant, 1)
    from app.schemas import DirectStockIn

    today = routes._business_today()
    batch = InventoryBatchIn(batch_code="  QA05  ", expires_at=today, quantity=3)
    with pytest.raises(InventoryReservationError):
        routes.create_inventory_batch(1, batch, seller, db)
    db.rollback()
    assert variant.stock_quantity == 100
    routes.adjust_direct_stock(1, DirectStockIn(expected_quantity=100, quantity=0), seller, db)
    row = routes.create_inventory_batch(1, batch, seller, db)
    assert row.batch_code == "QA05"
    assert sellable_stock(variant, today) == 3
    assert sellable_stock(variant, today + timedelta(days=1)) == 0
    assert db.query(InventoryBatch).count() == 1


def test_vietnam_business_date_boundary():
    from app.services.inventory_service import business_date

    before = datetime(2026, 12, 2, 16, 59, 59, tzinfo=timezone.utc)
    assert business_date(before) == date(2026, 12, 2)
    assert business_date(before + timedelta(seconds=1)) == date(2026, 12, 3)


@pytest.mark.parametrize("patch", [
    {"name": "  "}, {"base_price": "10000000000"}, {"category_id": "1"},
    {"variants": [{"name":"Mẫu", "price":100, "stock_quantity":True}]},
    {"variants": [{"name":"Mẫu", "price":100, "daily_capacity":0}]},
    {"variants": [{"name":"Mẫu", "price":100, "availability_type":"OTHER"}]},
    {"options": [{"name":" ", "price":0}]},
])
def test_commercial_catalog_schema_bounds(patch, monkeypatch):
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    with pytest.raises(ValidationError):
        ProductCreateIn(**payload(**patch))


def test_costing_rejects_coerced_quantity():
    with pytest.raises(ValidationError):
        ReceiptIn(variant_id=1, supplier_id=1, code="QA05", quantity=True, unit_cost="2.50",
                  received_on=routes._business_today(), policy="LONG_LIFE", evidence="QA05")
