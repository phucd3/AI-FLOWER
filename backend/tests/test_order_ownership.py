from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import routes
from app.models import Order, Seller, SellerOrder, User
from test_full_demo_acceptance import demo_db


class ScalarSequenceSession:
    def __init__(self, *values):
        self.values = list(values)
        self.statements = []
        self.commits = 0

    def scalar(self, statement):
        self.statements.append(statement)
        return self.values.pop(0)

    def commit(self):
        self.commits += 1


class CapturingSellerListSession:
    def __init__(self, seller):
        self.seller = seller
        self.statements = []
        self.commits = 0

    def scalar(self, statement):
        self.statements.append(statement)
        return self.seller

    def scalars(self, statement):
        self.statements.append(statement)
        return self

    def all(self):
        return []


def test_customer_reads_own_order_through_owner_scoped_service():
    customer = SimpleNamespace(id=7, role="CUSTOMER")
    order = SimpleNamespace(id=901, customer_id=7)
    db = ScalarSequenceSession(order)

    result = routes.get_order(901, customer, db)

    assert result is order
    compiled = db.statements[0].compile()
    assert "orders.customer_id" in str(compiled)
    assert 901 in compiled.params.values()
    assert 7 in compiled.params.values()
    assert db.commits == 0


@pytest.mark.parametrize("existing", [None])
def test_customer_foreign_or_missing_order_read_returns_404_without_commit(existing):
    customer = SimpleNamespace(id=7, role="CUSTOMER")
    db = ScalarSequenceSession(existing)

    with pytest.raises(HTTPException) as error:
        routes.get_order(901, customer, db)

    assert error.value.status_code == 404
    assert db.commits == 0


def test_seller_order_list_query_is_scoped_to_authenticated_seller():
    seller = SimpleNamespace(id=3)
    db = CapturingSellerListSession(seller)
    actor = SimpleNamespace(id=7, role="SELLER")

    assert routes.seller_orders(actor, db) == []

    compiled = db.statements[1].compile()
    assert "seller_orders.seller_id" in str(compiled)
    assert 3 in compiled.params.values()
    assert db.commits == 0


@pytest.fixture
def owned_parcel(demo_db):
    db = demo_db["db"]
    order = Order(customer_id=1, total_amount=100, shipping_address="Test address",
                  recipient_name="Fixture", recipient_phone="0000000000", requested_delivery_date=date.today())
    db.add(order)
    db.flush()
    parcel = SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=100, status="CONFIRMED")
    db.add(parcel)
    db.commit()
    return db, parcel, demo_db["users"]["seller"]


def test_seller_owner_reaches_transition_validation_without_mutation(owned_parcel):
    db, parcel, actor = owned_parcel
    with pytest.raises(HTTPException) as error:
        routes.update_seller_order(parcel.id, "NOT_A_STATUS", actor, db)
    assert error.value.status_code == 400
    db.rollback()
    assert parcel.status == "CONFIRMED"


def test_seller_cannot_transition_another_sellers_order(owned_parcel):
    db, parcel, _ = owned_parcel
    other = User(email="other@fixture.invalid", full_name="Fixture", role="SELLER", password_hash="unused")
    db.add(other)
    db.flush()
    db.add(Seller(user_id=other.id, business_name="Other shop"))
    db.commit()
    with pytest.raises(HTTPException) as error:
        routes.update_seller_order(parcel.id, "READY", other, db)
    assert error.value.status_code == 404
    db.rollback()
    assert parcel.status == "CONFIRMED"


def test_customer_cannot_transition_any_seller_order():
    db = ScalarSequenceSession()
    actor = SimpleNamespace(id=7, role="CUSTOMER")

    with pytest.raises(HTTPException) as error:
        routes.update_seller_order(901, "READY", actor, db)

    assert error.value.status_code == 403
    assert db.statements == []
    assert db.commits == 0
