"""Buyer cash, driver advances and seller receipts over the disposable ASGI app."""

from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import sessionmaker

from app.api import routes
from app.auth import create_token
from app.database import get_db
from app.main import app
from app.models import (Delivery, DeliveryEvent, DeliveryJob, Order, OrderItem, Payment, Product, ProductVariant,
                        SellerOrder, Shop, WalletTransaction)
from test_full_demo_acceptance import demo_db


class Handoffs:
    def __init__(self, db, users, client):
        self.db = db
        self.client = client
        self.headers = {role: {"Authorization": "Bearer " + create_token(user)} for role, user in users.items()}
        buf = BytesIO()
        Image.new("RGB", (3, 3), color="red").save(buf, format="PNG")
        self.image = buf.getvalue()

    def order(self, parcels):
        total = sum(goods + fee for _, goods, fee, _ in parcels)
        self.db.add(Order(id=31, customer_id=1, total_amount=total, shipping_address="Test",
                          recipient_name="Fixture", recipient_phone="000", requested_delivery_date=date.today(),
                          status="CONFIRMED", payment_status="PENDING"))
        self.db.add(Payment(order_id=31, method="COD", amount=total, status="PENDING"))
        for shop, goods, fee, stage in parcels:
            parcel = SellerOrder(id=shop, shop_id=shop, seller_id=1, order_id=31,
                                 subtotal=goods, status="DELIVERED" if stage == "DELIVERED" else "CONFIRMED")
            delivery = Delivery(id=shop, seller_order_id=shop, shop_id=shop, delivery_fee=fee,
                                address="Test", recipient_name="Fixture", recipient_phone="000",
                                delivery_date=date.today(), time_slot="10:00-11:00", status=stage)
            job = DeliveryJob(id=shop, delivery_id=shop, driver_id=1, status=stage)
            self.db.add_all([parcel, delivery, job])
        self.db.commit()

    def handoff(self, kind, amount, job=1, role="driver", content=None):
        return self.client.post(f"/api/v1/drivers/jobs/{job}/cod-{kind}", headers=self.headers[role],
                                data={"amount": str(amount)},
                                files={"evidence_file": ("cash.png", self.image if content is None else content, "image/png")})

    def receipt(self, amount):
        return self.client.post("/api/v1/seller/orders/1/cod-collection/report", headers=self.headers["seller"],
                                data={"outcome": "COLLECTED", "reason_code": "FULL_AMOUNT_COLLECTED", "amount": str(amount)},
                                files={"evidence_file": ("cash.png", self.image, "image/png")})

    def review(self, report_id, approved=True):
        return self.client.post(f"/api/v1/admin/cod-collection/reports/{report_id}/review",
                                headers=self.headers["admin"], json={"approved": approved, "reason": "Reviewed fixture evidence"})

    def driver_action(self, action, **kwargs):
        return self.client.post(f"/api/v1/drivers/jobs/1/{action}", headers=self.headers["driver"], **kwargs)

    def photo(self, phase):
        return self.driver_action("photos", data={"phase": phase, "latitude": "10.79", "longitude": "106.71"},
                                  files={"file": (phase + ".png", self.image, "image/png")})

    def check_payment(self, status):
        self.db.expire_all()
        order = self.db.get(Order, 31)
        assert order.payment_status == order.payment.status == status
        assert (order.payment.paid_at is not None) == (status == "PAID")
        assert self.db.query(WalletTransaction).count() == 0


@pytest.fixture
def cash(demo_db, monkeypatch, tmp_path):
    sessions = sessionmaker(bind=demo_db["db"].get_bind())

    def session():
        with sessions() as db:
            yield db

    private = tmp_path / "delivery_photos"
    private.mkdir()
    monkeypatch.setattr(routes, "_MEDIA_DIR", private)
    monkeypatch.setattr(routes.settings, "media_root", tmp_path)
    static = next(route.app for route in app.routes if getattr(route, "path", "") == "/media")
    monkeypatch.setattr(static, "all_directories", [str(tmp_path)])
    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    # Keep the app's maintenance worker on its normal lifespan path outside this fixture.
    client = TestClient(app)
    try:
        yield Handoffs(demo_db["db"], demo_db["users"], client)
    finally:
        client.close()


def test_driver_advance_and_seller_receipt_do_not_pay_the_buyer_order(cash):
    cash.order([(1, 90, 10, "ARRIVED_AT_SHOP")])
    assert cash.handoff("advance", 100).status_code == 422
    assert cash.handoff("advance", 90, content=b"invalid").status_code == 422
    assert cash.handoff("advance", 90, role="customer").status_code == 403
    assert cash.handoff("collection", 100).status_code == 409
    assert cash.receipt(100).status_code == 422
    for _ in range(2):
        assert cash.photo("PICKUP").status_code == 201
    assert cash.driver_action("picked-up").status_code == 409

    advance = cash.handoff("advance", 90)
    assert advance.status_code == 201
    advance_id = advance.json()["report_id"]
    assert cash.handoff("advance", 90).status_code == 409
    assert cash.receipt(90).status_code == 201
    assert cash.receipt(90).status_code == 409
    reports = cash.client.get("/api/v1/admin/cod-collection/reports", headers=cash.headers["admin"]).json()
    assert {row["kind"] for row in reports} == {"DRIVER_ADVANCE", "SELLER_ADVANCE_RECEIPT"}
    for row in reports:
        assert Decimal(row["amount"]) == 90
        for role in ("customer", "driver", "seller"):
            assert cash.client.get(row["evidence_url"], headers=cash.headers[role]).status_code == 403
        evidence = cash.client.get(row["evidence_url"], headers=cash.headers["admin"])
        assert evidence.status_code == 200 and evidence.content == cash.image
        event = cash.db.get(DeliveryEvent, row["report_id"])
        private_file = Path(event.metadata_json["evidence_file_path"])
        assert private_file.is_file()
        assert cash.client.get("/media/delivery_photos/" + private_file.name).status_code == 404
        assert cash.review(row["report_id"]).status_code == 200
        cash.check_payment("PENDING")
    assert cash.review(advance_id).status_code == 409
    assert cash.driver_action("picked-up").status_code == 200
    assert cash.driver_action("arrived-customer").status_code == 200
    for _ in range(2):
        assert cash.photo("DELIVERY").status_code == 201
    assert cash.driver_action("complete", json={"latitude": 10.79, "longitude": 106.71}).status_code == 200
    cash.check_payment("PENDING")
    assert cash.handoff("collection", 90).status_code == 422
    collection = cash.handoff("collection", 100)
    assert collection.status_code == 201
    assert cash.handoff("collection", 100).status_code == 409
    report_id = collection.json()["report_id"]
    assert cash.review(report_id, approved=False).status_code == 200
    cash.check_payment("PENDING")
    retry = cash.handoff("collection", 100)
    assert retry.status_code == 201
    cash.check_payment("PENDING")
    assert cash.review(retry.json()["report_id"]).status_code == 200
    cash.check_payment("PAID")
    assert cash.review(retry.json()["report_id"]).status_code == 409
    assert cash.handoff("collection", 100).status_code == 409


def test_failed_return_cannot_record_buyer_cash_or_create_wallet_refund(cash):
    cash.order([(1, 90, 10, "ARRIVED_AT_CUSTOMER")])
    assert cash.receipt(90).status_code == 201
    assert cash.photo("FAILED_CALL").status_code == 201
    failure = cash.driver_action("failed-attempt", json={"reason_code": "RECIPIENT_UNAVAILABLE", "contact_outcome": "NO_ANSWER"})
    assert failure.status_code == 200 and failure.json()["status"] == "RETURN_PENDING"
    assert cash.handoff("collection", 100).status_code == 409
    assert cash.photo("RETURN_TO_SHOP").status_code == 201
    returned = cash.driver_action("complete-return")
    assert returned.status_code == 200 and returned.json()["status"] == "FAILED"
    assert cash.handoff("collection", 100).status_code == 409
    rows = cash.client.get("/api/v1/admin/cod-collection/reports", headers=cash.headers["admin"]).json()
    assert [row["kind"] for row in rows] == ["SELLER_ADVANCE_RECEIPT"]
    assert cash.review(rows[0]["report_id"]).status_code == 200
    refund = cash.client.post("/api/v1/admin/delivery-jobs/1/failed-return/refund",
                              headers=cash.headers["admin"], json={"reason": "Inspect buyer payment"})
    assert refund.status_code == 409
    cash.check_payment("PENDING")


def test_two_shops_pay_only_after_both_buyer_collections_are_approved(cash):
    cash.db.add(Shop(id=2, name="Second fixture shop", city="Test", seller_id=1))
    cash.order([(1, 90, 10, "DELIVERED"), (2, 45, 5, "DELIVERED")])
    first = cash.handoff("collection", 100, job=1)
    second = cash.handoff("collection", 50, job=2)
    assert first.status_code == second.status_code == 201
    cash.check_payment("PENDING")
    assert cash.review(second.json()["report_id"]).status_code == 200
    cash.check_payment("PARTIALLY_PAID")
    assert cash.review(second.json()["report_id"]).status_code == 409
    assert cash.review(first.json()["report_id"]).status_code == 200
    cash.check_payment("PAID")


@pytest.mark.parametrize("stage", ["before_pickup", "return_with_flowers", "after_return"])
def test_shop_pays_back_advance_and_assigned_driver_acknowledges_once(cash, stage):
    cash.order([(1, 90, 10, "ARRIVED_AT_SHOP")])
    assert cash.handoff("advance", 90).status_code == 201
    seller_path = "/api/v1/seller/orders/1/cod-advance-return"
    driver_path = "/api/v1/drivers/jobs/1/cod-advance-return-confirm"

    def pay(path, role, amount=90):
        return cash.client.post(path, headers=cash.headers[role], data={"amount": str(amount)},
                                files={"evidence_file": ("receipt.png", cash.image, "image/png")})

    if stage != "before_pickup":
        for _ in range(2):
            assert cash.photo("PICKUP").status_code == 201
        assert cash.driver_action("picked-up").status_code == 200
        assert cash.driver_action("arrived-customer").status_code == 200
        assert cash.photo("FAILED_CALL").status_code == 201
        assert cash.driver_action("failed-attempt", json={
            "reason_code": "RECIPIENT_UNAVAILABLE", "contact_outcome": "NO_ANSWER"}).status_code == 200
        assert pay(seller_path, "seller").status_code == 409
        assert cash.photo("RETURN_TO_SHOP").status_code == 201
        if stage == "after_return":
            assert cash.driver_action("complete-return").status_code == 200
    assert pay(seller_path, "customer").status_code == 403
    assert pay(driver_path, "driver").status_code == 409
    assert pay(seller_path, "seller", 100).status_code == 422
    recorded = pay(seller_path, "seller")
    assert recorded.status_code == 201 and recorded.json()["status"] == "AWAITING_DRIVER"
    assert pay(seller_path, "seller").status_code == 409
    assert pay(driver_path, "seller").status_code == 403
    assert pay(driver_path, "driver", 100).status_code == 422
    confirmed = pay(driver_path, "driver")
    assert confirmed.status_code == 201 and confirmed.json()["status"] == "SETTLED"
    assert pay(driver_path, "driver").status_code == 409
    order = cash.client.get("/api/v1/seller/orders", headers=cash.headers["seller"]).json()[0]
    state = order["delivery"]["job"]["cod"]
    assert state["return_confirmed"] and state["return_reported"] and not state["return_due"]
    assert Decimal(state["return_amount"]) == 90
    cash.check_payment("PENDING")
    if stage == "before_pickup":
        assert cash.client.post("/api/v1/seller/orders/1/delivery/cancel",
                                headers=cash.headers["seller"]).status_code == 200


@pytest.mark.parametrize("cancel_first", [True, False])
def test_mixed_parcels_finish_without_making_cancelled_goods_reviewable(cash, cancel_first):
    db = cash.db
    db.add(Shop(id=2, name="Second shop", seller_id=1))
    cash.order([(1, 90, 10, "ARRIVED_AT_SHOP"), (2, 45, 5, "CREATED")])
    db.add(Product(id=2, shop_id=2, name="Cancelled flowers", base_price=45))
    db.flush()
    db.add(ProductVariant(id=2, product_id=2, name="Fixture", price=45, stock_quantity=5))
    db.flush()
    db.add_all([OrderItem(order_id=31, seller_id=1, shop_id=i, product_id=i, variant_id=i,
                          product_name=f"Flowers {i}", quantity=1, unit_price=price, line_total=price)
                for i, price in [(1, 90), (2, 45)]])
    db.commit()

    def cancel_second():
        result = cash.client.post("/api/v1/seller/orders/2/delivery/cancel", headers=cash.headers["seller"])
        assert result.status_code == 200

    if cancel_first:
        cancel_second()
    assert cash.handoff("advance", 90).status_code == 201
    for _ in range(2):
        assert cash.photo("PICKUP").status_code == 201
    assert cash.driver_action("picked-up").status_code == 200
    assert cash.driver_action("arrived-customer").status_code == 200
    for _ in range(2):
        assert cash.photo("DELIVERY").status_code == 201
    assert cash.driver_action("complete", json={"latitude": 10.79, "longitude": 106.71}).status_code == 200
    if not cancel_first:
        cancel_second()
    db.expire_all()
    assert db.get(Order, 31).status == "DELIVERED"
    assert db.get(SellerOrder, 2).status == "CANCELLED"
    assert cash.client.get("/api/v1/orders/reviewable", headers=cash.headers["customer"]).json() == []
    view = cash.client.get("/api/v1/drivers/jobs/1/receipt", headers=cash.headers["driver"]).json()
    proof = view["photos"][0]
    report = cash.client.post("/api/v1/drivers/jobs/1/receipt/handoffs", headers=cash.headers["driver"],
                              json={"order_item_id": view["items"][0]["order_item_id"], "quantity": 1,
                                    "photo_id": proof["id"], "handoff_at": proof["uploaded_at"]})
    assert report.status_code == 201
    confirmation = cash.client.post(f"/api/v1/orders/31/receipt/handoffs/{report.json()['id']}/confirm",
                                    headers=cash.headers["customer"], json={"quantity": 1, "handoff_at": proof["uploaded_at"]})
    assert confirmation.json()["status"] == "VERIFIED"
    listing = cash.client.get("/api/v1/orders/reviewable", headers=cash.headers["customer"]).json()
    assert [line["product_id"] for line in listing[0]["items"]] == [1]
    denied = cash.client.post("/api/v1/products/2/reviews", headers=cash.headers["customer"],
                              json={"order_id": 31, "rating": 5})
    assert denied.status_code == 403
