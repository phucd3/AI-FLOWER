from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import routes
from app.models import Product, Shop
from app.schemas import CartItemIn
from test_full_demo_acceptance import demo_db


def test_catalog_finds_vietnamese_accented_and_unaccented_queries(demo_db):
    db = demo_db["db"]
    product = db.get(Product, 1)
    product.name = "Bó hồng dành tặng mẹ"
    db.flush()
    for query in ("HỒNG mẹ", "  hong   me "):
        assert 1 in [row.id for row in routes.products(q=query, db=db)]
    assert routes.products(q="%%", db=db) == []


def test_inactive_shop_is_absent_from_public_storefront(demo_db):
    db = demo_db["db"]
    db.get(Shop, 1).status = "INACTIVE"
    db.commit()
    assert 1 not in [shop["id"] for shop in routes.shops(db=db)]
    for read in (routes.shop_detail, routes.product, routes.product_reviews, routes.product_review_summary):
        with pytest.raises(HTTPException) as error:
            read(1, db=db)
        assert error.value.status_code == 404


def test_review_statistics_do_not_infer_praise_from_negated_text(demo_db, monkeypatch):
    reviews = [SimpleNamespace(comment="Không tươi, không hài lòng", rating=2),
               SimpleNamespace(comment="Đẹp nhưng giao trễ", rating=4)]
    monkeypatch.setattr(routes.review_service, "valid_reviews", lambda *_: reviews)
    report = routes.product_review_summary(1, db=demo_db["db"])
    assert report["review_count"] == 2
    assert report["average_rating"] == 3
    assert report["highlights"] == []
    assert "AI" not in report["summary"]


def test_cart_mutation_identifies_original_line_after_merge(demo_db):
    db = demo_db["db"]
    customer = demo_db["users"]["customer"]
    payload = CartItemIn(product_id=1, variant_id=1, quantity=1)
    first = routes.add_cart(payload, customer, db)
    second = routes.add_cart(payload, customer, db)
    assert first["cart_item_id"] > 0
    assert second["cart_item_id"] == first["cart_item_id"]
