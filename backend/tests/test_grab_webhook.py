"""Signed provider callbacks and parcel accounting with a disposable database."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
import hashlib
import hmac
import json
import secrets
import sqlite3
from threading import Barrier

from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.api import routes
from app.database import get_db
from app.main import app
from app.models import AvailabilityCalendar, Delivery, DeliveryEvent, GrabWebhookEvent, GrabWebhookObservation, InventoryBatch, ProductVariant, Wallet, WalletTransaction
from app.schemas import AdminAssignDriverIn, CartItemIn, CheckoutIn, WalletTopupIn
from app.services import cod_service as cod
from app.services import driver_service
from test_full_demo_acceptance import demo_db


@pytest.fixture
def callback(demo_db, monkeypatch):
    signing_value = secrets.token_hex(32)
    monkeypatch.setattr(routes.settings, "grab_webhook_secret", SecretStr(signing_value))
    sessions = sessionmaker(bind=demo_db["db"].get_bind())

    def session():
        with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    client = TestClient(app)

    def send(status, event=None, *, booking="fixture-booking", expected=200, extras=None, pretty=False, signed=True):
        fields = {"deliveryID": booking, "status": status, **(extras or {})}
        if event is not None:
            fields["eventId"] = event
        body = json.dumps(fields, indent=2 if pretty else None, sort_keys=pretty).encode()
        signature = hmac.new(signing_value.encode(), body, hashlib.sha256).hexdigest()
        result = client.post("/api/v1/webhooks/grabexpress", content=body,
                             headers={"Content-Type": "application/json", "Grab-Webhook-Signature": signature if signed else ""})
        allowed = expected if isinstance(expected, tuple) else (expected,)
        assert result.status_code in allowed, (status, event, result.status_code)
        return result.json()

    try:
        yield send
    finally:
        client.close()


def checkout(demo_db, method, booking="fixture-booking"):
    db = demo_db["db"]
    buyer = demo_db["users"]["customer"]
    if method == "WALLET":
        routes.topup_my_wallet(WalletTopupIn(amount=1000000), buyer, db)
    routes.add_cart(CartItemIn(product_id=1, variant_id=1, quantity=1), buyer, db)
    order = routes.checkout(CheckoutIn(
        recipient_name="Fixture", recipient_phone="0900000000", shipping_address="Synthetic address",
        shipping_city="Hồ Chí Minh", shipping_district="Quận 1", latitude=10.776, longitude=106.7,
        requested_delivery_date=routes._business_today(), requested_time_slot="10:00-11:00",
        payment_method=method, delivery_type="EXPRESS",
    ), Response(), buyer, db, "provider-" + booking)
    delivery = order.seller_orders[0].delivery
    delivery.provider = "GRABEXPRESS"
    delivery.provider_delivery_id = booking
    delivery.status = "WAITING_FOR_DRIVER"
    db.commit()
    return order, delivery


def test_pending_booking_lookup_exposes_only_reconciliation_identifiers(demo_db):
    db = demo_db["db"]
    order, delivery = checkout(demo_db, "COD")
    delivery.provider_delivery_id = None
    db.commit()
    with pytest.raises(HTTPException) as denied:
        routes.admin_pending_grab_bookings(0, demo_db["users"]["seller"], db)
    assert denied.value.status_code == 403
    admin = demo_db["users"]["admin"]
    parcel_id = order.seller_orders[0].id
    report = routes.admin_pending_grab_bookings(0, admin, db)
    assert report == {"items": [{"seller_order_id": parcel_id, "delivery_id": delivery.id,
                                "delivery_status": "WAITING_FOR_DRIVER",
                                "merchant_reference": f"seller-order-{parcel_id}"}], "next_after_id": None}
    assert routes.admin_pending_grab_bookings(parcel_id, admin, db)["items"] == []
    delivery.provider_delivery_id = "sandbox-fixture"
    db.commit()
    assert routes.admin_pending_grab_bookings(0, admin, db)["items"] == []


@pytest.mark.parametrize("booking_known", [True, False])
def test_legacy_booking_cannot_be_taken_over_or_cancelled_locally(demo_db, booking_known):
    db = demo_db["db"]
    order, delivery = checkout(demo_db, "WALLET")
    if not booking_known:
        delivery.provider_delivery_id = None
    parcel = order.seller_orders[0]
    job = delivery.job
    job.status = "DRIVER_ASSIGNED"
    job.assigned_at = driver_service._utcnow() - timedelta(minutes=3)
    db.commit()
    actors = demo_db["users"]
    for attempt in (
        lambda: routes.cancel_order(order.id, actors["customer"], db),
        lambda: routes.cancel_seller_order_delivery(parcel.id, actors["seller"], db),
        lambda: routes.update_seller_order(parcel.id, "PREPARING", actors["seller"], db),
        lambda: routes.admin_assign_driver(job.id, AdminAssignDriverIn(driver_id=1), actors["admin"], db),
    ):
        with pytest.raises(HTTPException, match="LEGACY_GRAB_RECONCILIATION_REQUIRED"):
            attempt()
        db.rollback()
    assert driver_service.reassign_timed_out_jobs(db) == 0
    assert job.status == "DRIVER_ASSIGNED"
    assert delivery.provider_delivery_id == ("fixture-booking" if booking_known else None)
    assert order.payment.status == "PAID" and db.get(ProductVariant, 1).stock_quantity == 99
    assert not db.query(WalletTransaction).filter_by(tx_type="REFUND").count()


def test_provider_cancellation_restores_stock_capacity_and_wallet_once(demo_db, callback):
    db = demo_db["db"]
    order, delivery = checkout(demo_db, "WALLET")
    assert db.get(ProductVariant, 1).stock_quantity == 99
    assert db.get(AvailabilityCalendar, 1).reserved_quantity == 1
    assert callback("CANCELLED", "notice-1") == {"message": "processed", "status": "CANCELLED"}
    assert callback("CANCELLED", "notice-1")["message"] == "duplicate"
    assert callback("DELIVERED", "late-completion")["message"] == "ignored"
    db.expire_all()
    assert order.status == order.seller_orders[0].status == delivery.job.status == "CANCELLED"
    assert order.payment_status == order.payment.status == "REFUNDED"
    assert db.query(WalletTransaction).filter_by(tx_type="REFUND").one().amount == order.payment.amount
    assert db.query(Wallet).one().balance == 1000000
    assert db.get(ProductVariant, 1).stock_quantity == 100
    assert db.get(AvailabilityCalendar, 1).reserved_quantity == 0
    assert db.query(DeliveryEvent).filter_by(event_type="PROVIDER_CANCELLED").count() == 1


@pytest.mark.parametrize("hold", ["open_advance", "in_transit", "unreconciled_batch"])
def test_provider_cancellation_records_one_review_with_original_financial_state(demo_db, callback, hold):
    db = demo_db["db"]
    method = "COD" if hold == "open_advance" else "WALLET"
    order, delivery = checkout(demo_db, method)
    if hold == "open_advance":
        job = delivery.job
        db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type=cod.DRIVER_ADVANCE,
                             from_status=job.status, to_status=job.status,
                             metadata_json={"outcome": "COLLECTED", "amount": str(order.seller_orders[0].subtotal)}))
    elif hold == "in_transit":
        assert callback("IN_TRANSIT", "in-transit")["status"] == "DELIVERING"
        assert callback("PICKED_UP", "late-pickup")["message"] == "ignored"
        db.expire_all()
    else:
        # Pre-v4.4 order with no surviving allocation: a full new lot is not a valid source.
        order.items[0].inventory_reservation = None
        db.add(InventoryBatch(variant_id=1, batch_code="new", expires_at=routes._business_today() + timedelta(days=5),
                              quantity=10, available_quantity=10))
    db.commit()
    before = (order.status, delivery.status, delivery.seller_order.status, delivery.job.status, order.payment.status)
    assert callback("CANCELLED", "cancel")["message"] == "reconciliation_required"
    assert callback("CANCELLED", "cancel")["message"] == "reconciliation_required"
    assert callback("CANCELLED", "retry-id")["message"] == "reconciliation_required"
    assert callback("DELIVERED", "late-delivery")["message"] == "reconciliation_required"
    db.expire_all()
    assert before == (order.status, delivery.status, delivery.seller_order.status, delivery.job.status, order.payment.status)
    assert db.query(DeliveryEvent).filter_by(event_type="PROVIDER_CANCEL_REVIEW").count() == 1
    assert db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 0
    if method == "WALLET":
        assert db.query(Wallet).one().balance == 1000000 - order.payment.amount
    assert db.get(ProductVariant, 1).stock_quantity == 99
    assert db.get(AvailabilityCalendar, 1).reserved_quantity == 1
    if hold == "unreconciled_batch":
        # A reconciled historical record identifies direct variant stock as the original source.
        order.items[0].inventory_reservation = {"source": "VARIANT", "stock_quantity": 1, "calendar_id": 1}
        db.commit()
        assert callback("CANCELLED", "cancel") == {"message": "processed", "status": "CANCELLED"}
        assert callback("CANCELLED", "cancel")["message"] == "duplicate"
        db.expire_all()
        assert order.payment.status == "REFUNDED"
        assert db.query(WalletTransaction).filter_by(tx_type="REFUND").one().amount == order.payment.amount
        assert db.query(InventoryBatch).one().available_quantity == 10
        assert db.get(ProductVariant, 1).stock_quantity == 100


def test_durable_callback_replay_conflicts_and_audit(demo_db, callback):
    db = demo_db["db"]
    order, delivery = checkout(demo_db, "COD")
    first = {"driver": {"name": "Fixture"}, "opaque": "synthetic-original"}
    assert callback("ASSIGNED", "one", extras=first)["message"] == "processed"
    assert callback("PICKED_UP", "two")["message"] == "processed"
    assert callback("ASSIGNED", "one", extras=first, pretty=True)["message"] == "duplicate"
    callback("ASSIGNED", "one", extras={**first, "opaque": "synthetic-change"}, expected=409)
    callback("CANCELLED", "one", booking="different-booking", expected=409)
    callback("IN_TRANSIT", "await-match", booking="future-booking", expected=404)
    assert callback("OTHER", "unknown", extras={"driver": {"name": "Ignored"}})["message"] == "ignored"
    assert callback("ASSIGNED", "stale")["message"] == "ignored"
    assert callback("PICKED_UP", "unchanged")["message"] == "ignored"
    assert callback("IN_TRANSIT")["message"] == "processed"
    assert callback("IN_TRANSIT", pretty=True)["message"] == "duplicate"
    assert callback("DELIVERED", "end")["status"] == "DELIVERED"
    assert callback("CANCELLED", "late")["message"] == "ignored"
    assert callback("CANCELLED", "late")["message"] == "duplicate"
    callback("DELIVERED", "unsigned", signed=False, expected=401)
    callback("OTHER", "oversize", extras={"padding": "x" * 65536}, expected=413)
    db.expire_all()
    assert delivery.driver_name == "Fixture" and delivery.status == "DELIVERED"
    assert order.payment.status != "PAID" and not db.query(WalletTransaction).filter_by(tx_type="REFUND").count()
    audit = db.scalars(select(GrabWebhookObservation).order_by(GrabWebhookObservation.id)).all()
    assert [a.disposition for a in audit] == ["APPLIED", "APPLIED", "DUPLICATE", "PAYLOAD_CONFLICT",
        "BOOKING_CONFLICT", "UNKNOWN_BOOKING", "UNKNOWN_STATUS", "STALE", "UNCHANGED", "APPLIED", "DUPLICATE",
        "APPLIED", "TERMINAL", "DUPLICATE"]
    assert audit[0].payload_digest == audit[2].payload_digest != audit[3].payload_digest
    assert audit[4].delivery_id is None and audit[4].booking_id == "different-booking"
    assert audit[9].event_key.startswith("body:") and audit[9].event_key == audit[10].event_key
    assert not {"driver_name", "driver_phone", "payload", "tracking_url", "signature"}.intersection(
        GrabWebhookObservation.__table__.columns.keys())
    _, future = checkout(demo_db, "COD", "future-booking")
    assert callback("IN_TRANSIT", "await-match", booking="future-booking")["message"] == "processed"
    db.expire_all()
    assert db.get(GrabWebhookEvent, "id:await-match").delivery_id == future.id


def test_simultaneous_callback_id_on_two_orders_is_bound_once(demo_db, callback, tmp_path, monkeypatch):
    source = demo_db["db"]
    checkout(demo_db, "WALLET", "first")
    checkout(demo_db, "COD", "second")
    path = tmp_path / "concurrent-callback.sqlite"
    with source.get_bind().connect() as conn, closing(sqlite3.connect(path)) as out:
        conn.connection.driver_connection.backup(out)
    engine = create_engine("sqlite:///" + path.as_posix())
    sessions = sessionmaker(bind=engine)

    def session():
        with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    barrier = Barrier(2)

    def concurrent_call(booking):
        barrier.wait(timeout=10)
        return callback("ASSIGNED", "racing", booking=booking, expected=(200, 409))

    try:
        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(concurrent_call, ["first", "second"]))
        assert sum(r.get("message") == "processed" for r in results) == 1
        with sessions() as db:
            audit = db.scalars(select(GrabWebhookObservation)).all()
            assert {o.disposition for o in audit} == {"APPLIED", "BOOKING_CONFLICT"} and len(audit) == 2
            event = db.get(GrabWebhookEvent, "id:racing")
            bookings = db.scalars(select(Delivery).where(Delivery.provider == "GRABEXPRESS")).all()
            assert {b.provider_delivery_id: b.status for b in bookings} == {
                b.provider_delivery_id: "DRIVER_ASSIGNED" if b.id == event.delivery_id else "WAITING_FOR_DRIVER" for b in bookings}

        def cancel_together(_):
            barrier.wait(timeout=10)
            return callback("CANCELLED", "cancel-together", booking="first")["message"]

        with ThreadPoolExecutor(2) as workers:
            assert sorted(workers.map(cancel_together, range(2))) == ["duplicate", "processed"]
        with sessions() as db:
            assert db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 1
            assert db.query(Wallet).one().balance == 1000000
            assert db.get(ProductVariant, 1).stock_quantity == 99
            assert db.get(AvailabilityCalendar, 1).reserved_quantity == 1
    finally:
        engine.dispose()


def test_callback_migration_preserves_visible_legacy_identity(demo_db, callback, tmp_path):
    from app.services.grab_webhook_log import upgrade_webhook_log
    from migrate_v4_4_reviews import migrate_copy
    db = demo_db["db"]
    order, delivery = checkout(demo_db, "COD")
    delivery.last_webhook_id = "legacy"
    db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=delivery.job.id, event_type="PROVIDER_CANCEL_REVIEW",
           from_status=delivery.job.status, to_status=delivery.job.status, metadata_json={"event_id": "older-cancel"}))
    db.commit()
    source, target = tmp_path / "old.sqlite", tmp_path / "upgraded.sqlite"
    with db.get_bind().connect() as conn, closing(sqlite3.connect(source)) as old:
        conn.connection.driver_connection.backup(old)
        old.execute("DROP TABLE grab_webhook_observations")
        old.execute("DROP TABLE grab_webhook_events")
        old.commit()
    original = hashlib.sha256(source.read_bytes()).digest()
    migrate_copy(source, target)
    with closing(sqlite3.connect(target)) as new:
        assert new.execute("SELECT event_key,booking_id,delivery_id,payload_digest,disposition FROM grab_webhook_events ORDER BY event_key").fetchall() == [
            ("id:legacy", "fixture-booking", delivery.id, None, "LEGACY"),
            ("id:older-cancel", "fixture-booking", delivery.id, None, "LEGACY")]
        assert new.execute("PRAGMA foreign_key_check").fetchall() == []
        assert new.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert hashlib.sha256(source.read_bytes()).digest() == original
    with db.get_bind().begin() as conn:
        upgrade_webhook_log(conn)
        upgrade_webhook_log(conn)
    assert callback("CANCELLED", "legacy")["message"] == "reconciliation_required"
    db.expire_all()
    assert order.status != "CANCELLED" and delivery.status == "WAITING_FOR_DRIVER"
    assert db.query(GrabWebhookObservation).one().disposition == "LEGACY_UNVERIFIED"
    assert callback("CANCELLED", "older-cancel")["message"] == "processed"
    assert callback("CANCELLED", "older-cancel")["message"] == "duplicate"


def test_provider_update_preserves_independently_assigned_local_driver_evidence(demo_db, callback):
    db = demo_db["db"]
    order, delivery = checkout(demo_db, "WALLET")
    delivery.job.driver_id = 1
    delivery.status = delivery.job.status = "DRIVER_ASSIGNED"
    db.commit()
    for status in ("DELIVERED", "CANCELLED"):
        assert callback(status, status)["message"] == "reconciliation_required"
        assert callback(status, status)["message"] == "reconciliation_required"
    db.expire_all()
    assert delivery.status == delivery.job.status == "DRIVER_ASSIGNED"
    assert order.payment.status == "PAID" and order.status != "DELIVERED"
    assert db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 0
    assert db.query(GrabWebhookObservation).filter_by(disposition="MANUAL_CONFLICT").count() == 2
