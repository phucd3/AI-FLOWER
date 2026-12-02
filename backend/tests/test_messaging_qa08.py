import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api import routes
from app.models import Conversation, ProductOption, ProductVariant
from app.schemas import QuoteCreateIn
from test_full_demo_acceptance import demo_db


@pytest.mark.parametrize("price", ["-500000", "12.5", "1e6", "abc123", "10000000000"])
def test_commercial_quote_rejects_invalid_money(demo_db, monkeypatch, price):
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    with pytest.raises((ValidationError, HTTPException)):
        quote(demo_db, price)


def quote(fixture, price=150000, quantity=1, option_ids=()):
    db, users = fixture["db"], fixture["users"]
    conv = Conversation(customer_id=users["customer"].id, shop_id=1)
    db.add(conv)
    db.commit()
    return routes.create_product_quote(conv.id, QuoteCreateIn(
        product_id=1, variant_id=1, unit_price=price, quantity=quantity, option_ids=list(option_ids),
    ), users["seller"], db)


def test_accept_new_line_and_replay_returns_same_line(demo_db):
    db, customer = demo_db["db"], demo_db["users"]["customer"]
    msg = quote(demo_db)
    result = routes.accept_quote(msg.conversation_id, msg.id, customer, db)
    assert isinstance(result["cart_item_id"], int)
    line = db.get(routes.CartItem, result["cart_item_id"])
    assert line.custom_unit_price == 150000 and line.quantity == 1
    assert routes.accept_quote(msg.conversation_id, msg.id, customer, db) == result
    assert line.quantity == 1


def test_accept_checks_live_stock_before_marking_quote(demo_db):
    db, customer = demo_db["db"], demo_db["users"]["customer"]
    msg = quote(demo_db)
    db.get(ProductVariant, 1).stock_quantity = 0
    db.commit()
    with pytest.raises(HTTPException) as error:
        routes.accept_quote(msg.conversation_id, msg.id, customer, db)
    assert error.value.status_code == 409
    assert db.get(routes.Message, msg.id).quote_status == "PENDING"


def test_quote_cannot_merge_past_stock_or_reprice_after_acceptance(demo_db):
    db, customer = demo_db["db"], demo_db["users"]["customer"]
    option = ProductOption(product_id=1, name="Thiệp TEST", price=10000)
    db.add(option)
    variant = db.get(ProductVariant, 1)
    variant.stock_quantity = 5
    db.commit()
    msg = quote(demo_db, quantity=3, option_ids=[option.id])
    result = routes.accept_quote(msg.conversation_id, msg.id, customer, db)
    line = db.get(routes.CartItem, result["cart_item_id"])
    assert routes._checkout_line(db, line)[1:3] == (150000, 450000)

    followup = routes.create_product_quote(msg.conversation_id, QuoteCreateIn(
        product_id=1, variant_id=1, unit_price=150000, quantity=3, option_ids=[option.id],
    ), demo_db["users"]["seller"], db)
    with pytest.raises(HTTPException) as error:
        routes.accept_quote(msg.conversation_id, followup.id, customer, db)
    assert error.value.status_code == 409
    db.rollback()
    assert line.quantity == 3

    option.price += 5000
    db.commit()
    with pytest.raises(HTTPException) as error:
        routes._checkout_line(db, line)
    assert error.value.status_code == 409
    assert db.get(routes.Message, followup.id).quote_status == "PENDING"
