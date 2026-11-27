from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.auth import create_token
from app.models import DeliveryJob, DeliveryPhoto, DriverProfile, Order, OrderItem, User
from app.services import receipt_service as receipt
from test_cod_handoffs import cash
from test_full_demo_acceptance import demo_db


@pytest.fixture
def shipment(cash):
    cash.order([(1, 90, 10, "ARRIVED_AT_CUSTOMER")])
    db = cash.db
    first_time = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=35)
    db.get(Order, 31).created_at = (first_time - timedelta(days=1)).replace(tzinfo=None)
    db.get(DeliveryJob, 1).picked_up_at = (first_time - timedelta(hours=1)).replace(tzinfo=None)
    for uid, role in [(40, "ADMIN"), (41, "CUSTOMER"), (42, "DRIVER")]:
        db.add(User(id=uid, email=f"receipt-{uid}@example.invalid", full_name="Fixture", password_hash="unused", role=role))
    db.add(DriverProfile(id=42, user_id=42, full_name="Fixture", phone="00", status="AVAILABLE"))
    db.add_all([OrderItem(id=index, order_id=31, seller_id=1, shop_id=1, product_id=1, variant_id=1,
                          product_name="Fixture", quantity=quantity, unit_price=30, line_total=quantity * 30)
                for index, quantity in [(1, 2), (2, 1)]])
    db.commit()
    for uid in (40, 41, 42):
        cash.headers[str(uid)] = {"Authorization": "Bearer " + create_token(db.get(User, uid))}
    return cash, first_time


def report(cash, item, qty, at, *, role="driver", photo=None):
    if photo is None:
        uploaded = cash.photo("DELIVERY")
        assert uploaded.status_code == 201
        photo = uploaded.json()["id"]
    return cash.client.post("/api/v1/drivers/jobs/1/receipt/handoffs", headers=cash.headers[role],
                            json={"order_item_id": item, "quantity": qty, "photo_id": photo, "handoff_at": at.isoformat()})


def confirm(cash, leg, qty, at, role="customer"):
    return cash.client.post(f"/api/v1/orders/31/receipt/handoffs/{leg}/confirm", headers=cash.headers[role],
                            json={"quantity": qty, "handoff_at": at.isoformat()})


def view(cash):
    return cash.client.get("/api/v1/orders/31/receipt", headers=cash.headers["customer"]).json()


def test_split_lines_use_final_actual_time_and_allow_late_first_review(shipment):
    cash, start = shipment
    assert cash.client.get("/api/v1/orders/reviewable", headers=cash.headers["customer"]).json() == []
    assert cash.client.get("/api/v1/orders/31/receipt", headers=cash.headers["41"]).status_code == 404
    assert cash.client.get("/api/v1/drivers/jobs/1/receipt", headers=cash.headers["42"]).status_code == 404
    for index, (line, offset) in enumerate([(2, 3), (1, 1), (1, 2)]):
        actual = start + timedelta(minutes=offset)
        response = report(cash, line, 1, actual)
        assert response.status_code == 201
        leg = response.json()["id"]
        assert confirm(cash, leg, 1, actual, role="41").status_code == 404
        assert confirm(cash, leg, 1, actual).json()["status"] == "VERIFIED"
        assert confirm(cash, leg, 1, actual).json()["status"] == "VERIFIED"
        if index < 2:
            assert view(cash)["products"][0]["eligible"] is False
            assert cash.client.post("/api/v1/products/1/reviews", headers=cash.headers["customer"],
                                    json={"rating": 5, "order_id": 31}).status_code == 403
    product = view(cash)["products"][0]
    assert product["received_confirmed_at"] == (start + timedelta(minutes=3)).isoformat()
    assert product["eligible"]
    assert sum(row["verified_quantity"] for row in view(cash)["parcels"][0]["items"]) == 3
    assert cash.client.post("/api/v1/products/1/reviews", headers=cash.headers["customer"],
                            json={"rating": 5, "order_id": 31}).status_code == 201
    assert cash.client.post("/api/v1/products/1/reviews", headers=cash.headers["customer"],
                            json={"rating": 5, "order_id": 31}).status_code == 409


def test_receipt_rejects_wrong_evidence_roles_quantity_and_tampering(shipment):
    cash, at = shipment
    evidence = cash.photo("DELIVERY").json()["id"]
    assert report(cash, 1, 1, at, role="seller", photo=evidence).status_code == 403
    assert report(cash, 1, 1, at, role="42", photo=evidence).status_code == 404
    assert report(cash, 1, 1, at, photo=9999).status_code == 422
    assert report(cash, 9999, 1, at, photo=evidence).status_code == 404
    assert report(cash, 1, 3, at, photo=evidence).status_code == 422
    assert report(cash, 1, 1, at.replace(tzinfo=None), photo=evidence).status_code == 422
    assert report(cash, 1, 1, datetime.now(timezone.utc) + timedelta(hours=1), photo=evidence).status_code == 422
    leg = report(cash, 1, 1, at, photo=evidence).json()["id"]
    assert report(cash, 1, 1, at, photo=evidence).json()["id"] == leg
    assert report(cash, 1, 2, at, photo=evidence).status_code == 409
    assert cash.client.delete(f"/api/v1/drivers/jobs/1/photos/{evidence}", headers=cash.headers["driver"]).status_code == 409
    path = Path(cash.db.get(DeliveryPhoto, evidence).file_path)
    path.write_bytes(b"replacement in disposable fixture")
    assert confirm(cash, leg, 1, at).status_code == 409
    assert not view(cash)["products"][0]["eligible"]


def test_conflicts_and_corrections_keep_evidence_and_notify_only_on_deadline_change(shipment):
    cash, start = shipment
    second_actual = start + timedelta(hours=1)
    first = report(cash, 1, 2, start).json()["id"]
    assert confirm(cash, first, 1, start).json()["status"] == "CONFLICT"
    assert cash.client.get("/api/v1/admin/receipt/conflicts", headers=cash.headers["seller"]).status_code == 403
    cases = cash.client.get("/api/v1/admin/receipt/conflicts", headers=cash.headers["admin"]).json()
    assert [c["handoff"]["id"] for c in cases] == [first]
    resolution = cash.client.post(f"/api/v1/admin/receipt/handoffs/{first}/resolve", headers=cash.headers["admin"],
                                  json={"decision": "DRIVER", "reason": "Checked photo and driver record."})
    assert resolution.json()["status"] == "PENDING_BUYER"
    assert confirm(cash, first, 2, start).json()["status"] == "VERIFIED"
    second = report(cash, 2, 1, second_actual).json()["id"]
    assert confirm(cash, second, 1, second_actual + timedelta(minutes=1)).json()["status"] == "CONFLICT"
    decided = cash.client.post(f"/api/v1/admin/receipt/handoffs/{second}/resolve", headers=cash.headers["admin"],
                               json={"decision": "BUYER", "reason": "Verified buyer handoff time against photo."})
    assert decided.json()["status"] == "VERIFIED"
    original = view(cash)["products"][0]["received_confirmed_at"]
    assert original == (second_actual + timedelta(minutes=1)).isoformat()
    photo = cash.photo("DELIVERY").json()["id"]

    def correction(leg, proposed):
        response = cash.client.post(f"/api/v1/admin/receipt/handoffs/{leg}/corrections", headers=cash.headers["admin"],
                                    json={"handoff_at": proposed.isoformat(), "photo_id": photo, "reason_code": "TIME",
                                          "reason": "Checked original handoff proof."})
        assert response.status_code == 201
        return response.json()["id"]

    def decision(proposal, role, approve):
        return cash.client.post(f"/api/v1/admin/receipt/corrections/{proposal}/decision", headers=cash.headers[role],
                                json={"approved": approve, "reason": "Independent evidence review."})

    def notices(role="customer"):
        return cash.client.get("/api/v1/reviews/notifications", headers=cash.headers[role]).json()

    first_proposal = correction(first, start + timedelta(minutes=1))
    assert decision(first_proposal, "admin", True).status_code == 403
    assert decision(first_proposal, "40", True).json()["status"] == "APPROVED"
    assert not notices()
    corrected = second_actual + timedelta(minutes=4)
    refused = correction(second, corrected)
    assert decision(refused, "40", False).json()["status"] == "REJECTED"
    assert view(cash)["products"][0]["received_confirmed_at"] == original and not notices()
    accepted = correction(second, corrected)
    assert view(cash)["products"][0]["received_confirmed_at"] == original
    assert decision(accepted, "40", True).json()["status"] == "APPROVED"
    assert decision(accepted, "40", True).status_code == 409
    assert view(cash)["products"][0]["received_confirmed_at"] == corrected.isoformat()
    assert len(notices()) == 1 and not notices("41")
    assert notices()[0]["expires_at"] == (corrected + timedelta(days=30)).isoformat()
    history = view(cash)["parcels"][0]["items"][1]["handoffs"][0]
    assert history["handoff_at"] == second_actual.isoformat() and history["effective_at"] == corrected.isoformat()
    assert [p["status"] for p in history["corrections"]] == ["REJECTED", "APPROVED"]
    assert receipt.verified_product_handoff(cash.db, 31, 1) == corrected.replace(tzinfo=None)


def test_original_driver_can_propose_time_correction_only_admin_can_decide(shipment):
    cash, start = shipment
    first = report(cash, 1, 2, start).json()["id"]
    assert confirm(cash, first, 2, start).json()["status"] == "VERIFIED"
    actual = start + timedelta(hours=1)
    image = cash.photo("DELIVERY").json()["id"]
    last = report(cash, 2, 1, actual, photo=image).json()["id"]
    change = actual + timedelta(minutes=3)
    evidence = {"handoff_at": change.isoformat(), "photo_id": image,
                "reason_code": "TIME", "reason": "Original driver checked the delivery record."}
    path = f"/api/v1/drivers/jobs/1/receipt/handoffs/{last}/corrections"
    def propose(role):
        return cash.client.post(path, headers=cash.headers[role], json=evidence)
    assert propose("driver").status_code == 409
    assert confirm(cash, last, 1, actual).json()["status"] == "VERIFIED"
    assert propose("42").status_code == 404
    assert propose("customer").status_code == 403
    proposed = propose("driver")
    assert proposed.status_code == 201 and proposed.json()["status"] == "PENDING"
    assert propose("driver").status_code == 409
    assert view(cash)["products"][0]["received_confirmed_at"] == actual.isoformat()
    path = f"/api/v1/admin/receipt/corrections/{proposed.json()['id']}/decision"
    decision = {"approved": True, "reason": "Manager independently verified this request."}
    assert cash.client.post(path, headers=cash.headers["driver"], json=decision).status_code == 403
    assert cash.client.post(path, headers=cash.headers["admin"], json=decision).json()["status"] == "APPROVED"
    assert view(cash)["products"][0]["received_confirmed_at"] == change.isoformat()
    history = view(cash)["parcels"][0]["items"][1]["handoffs"][0]
    assert history["actor_id"] == history["corrections"][0]["actor_id"]
    assert history["handoff_at"] == actual.isoformat() and history["effective_at"] == change.isoformat()
    assert len(cash.client.get("/api/v1/reviews/notifications", headers=cash.headers["customer"]).json()) == 1
