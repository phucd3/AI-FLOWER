"""Recovery phases for the guarded disposable PostgreSQL runner."""
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import sys

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from app import main
from app.auth import create_token
from app.database import SessionLocal, engine
from app.models import (
    Delivery, DeliveryEvent, DeliveryJob, DriverProfile, GrabWebhookEvent,
    Order, SellerOrder, Shop, User, Wallet, WalletTransaction,
)
from app.services.driver_service import _utcnow
from app.services.wallet_service import topup_wallet
from audit_legacy_delivery import audit
from safety import install_write_guard, verify_target
from test_financial_release_gate import RouteFixture, _fixture


CALLBACK = "/api/v1/webhooks/grabexpress"
BOOKING = "disposable-recovery-booking"
EVENT_ID = "disposable-after-checkpoint"
ORDER_CODES = ("RECOVERY-INTERNAL", "RECOVERY-CALLBACK")
DELTA_FILE = "after-checkpoint.json"


def _order(db, code):
    return db.scalar(select(Order).where(Order.order_code == code))


def _delivery(db, code):
    return _order(db, code).seller_orders[0].delivery


def seed():
    (buyer_id,), operator_id, driver_id, _, shop_id = _fixture([0])
    with SessionLocal.begin() as db:
        shop = db.get(Shop, shop_id)
        job = None
        for code in ORDER_CODES:
            order = Order(order_code=code, customer_id=buyer_id, total_amount=100,
                          shipping_address="Fixture address", recipient_name="Fixture",
                          recipient_phone="0900000000", requested_delivery_date=date.today())
            db.add(order)
            db.flush()
            parcel = SellerOrder(order_id=order.id, shop_id=shop.id, seller_id=shop.seller_id,
                                 status="READY", subtotal=100)
            delivery = Delivery(seller_order=parcel, shop_id=shop.id, recipient_name="Fixture",
                                recipient_phone="0900000000", address="Fixture address", delivery_date=date.today(),
                                time_slot="10:00-11:00", delivery_fee=0, delivery_type="EXPRESS",
                                status="DRIVER_ASSIGNED")
            db.add(delivery)
            db.flush()
            if code == ORDER_CODES[0]:
                driver = db.get(DriverProfile, driver_id)
                driver.status = "BUSY"
                job = DeliveryJob(delivery_id=delivery.id, driver_id=driver_id, status="DRIVER_ASSIGNED",
                                  assigned_at=_utcnow() - timedelta(minutes=3))
                db.add(job)
                db.flush()
                db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type="CREATED",
                                     actor_user_id=operator_id, to_status="CREATED", metadata_json={}))
            else:
                delivery.provider = "GRABEXPRESS"
                delivery.provider_delivery_id = BOOKING
        assert job is not None
        job_id = job.id
    report = audit(os.environ["DATABASE_URL"], limit=100)
    assert {"job_id": job_id, "phase": "before_pickup", "review_recorded": False} in report["sample"]
    bookings = audit(os.environ["DATABASE_URL"], limit=100, grab_bookings=True)
    assert any(row["provider_delivery_id"] == BOOKING and row["phase"] == "active"
               for row in bookings["open_bookings"])


def _send_callback(client, *, invalid_signature=False):
    body = json.dumps({"eventId": EVENT_ID, "deliveryID": BOOKING, "status": "PICKED_UP"}).encode()
    signature = "0" * 64 if invalid_signature else hmac.new(
        main.settings.grab_webhook_secret.get_secret_value().encode(), body, sha256
    ).hexdigest()
    return client.post(CALLBACK, content=body, headers={"Grab-Webhook-Signature": signature})


def after_checkpoint():
    with SessionLocal.begin() as db:
        buyer_id = _order(db, ORDER_CODES[0]).customer_id
        entry = topup_wallet(db, buyer_id, Decimal("25"), "Disposable recovery delta", "recovery-fixture")
        db.flush()
        delta = {"wallet_transaction_id": entry.id, "amount": str(entry.amount), "callback_id": EVENT_ID}
    assert _send_callback(TestClient(main.app)).json()["message"] == "processed"
    Path(DELTA_FILE).write_text(json.dumps(delta), encoding="utf-8")


def verify_reopened():
    delta = json.loads(Path(DELTA_FILE).read_text(encoding="utf-8"))
    with SessionLocal() as db:
        internal = _delivery(db, ORDER_CODES[0])
        internal_job_id = internal.job.id
        assert internal.job.status == "DRIVER_ASSIGNED"
        assert _delivery(db, ORDER_CODES[1]).status == "DRIVER_ASSIGNED"
        assert db.get(WalletTransaction, delta["wallet_transaction_id"]) is None
        buyer = internal.seller_order.order.customer_id
        assert db.scalar(select(Wallet.balance).where(Wallet.user_id == buyer)) == 0
        assert not db.get(GrabWebhookEvent, f"id:{delta['callback_id']}")
        headers = {"Authorization": "Bearer " + create_token(db.get(User, buyer))}

    main.settings.recovery_mode = True
    with TestClient(main.app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 503
        assert client.get("/api/v1/wallet/me", headers=headers).status_code == 503
        image = client.get("/media/release-restore-product.png")
        assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
        response = _send_callback(client)
        assert response.status_code == 503 and response.headers["Retry-After"] == "60"
    with SessionLocal() as db:
        assert db.get(DeliveryJob, internal_job_id).status == "DRIVER_ASSIGNED"
        assert not db.get(GrabWebhookEvent, f"id:{EVENT_ID}")

    # Reconcile the independently captured synthetic transaction before reopening.
    # Retry its original operation key twice to demonstrate idempotent recovery.
    amount = Decimal(delta["amount"])
    assert amount == 25
    reconciled = []
    for _ in range(2):
        with SessionLocal.begin() as db:
            entry = topup_wallet(db, buyer, amount, "Disposable recovery delta", "recovery-fixture")
            db.flush()
            reconciled.append(entry.id)
    assert reconciled[0] == reconciled[1]
    main.settings.recovery_mode = False
    main.configured_road_provider = lambda _settings: RouteFixture()
    main._expire_driver_offers()
    main._expire_driver_offers()
    main._cleanup_location_history()
    client = TestClient(main.app)
    assert client.get("/ready").status_code == 200
    assert _send_callback(client, invalid_signature=True).status_code == 401
    assert _send_callback(client).json()["message"] == "processed"
    assert _send_callback(client).json()["message"] == "duplicate"
    with SessionLocal() as db:
        assert _delivery(db, ORDER_CODES[1]).status == "PICKED_UP"
        assert db.get(DeliveryJob, internal_job_id).status == "SEARCHING_DRIVER"
        assert db.scalar(select(func.count(DeliveryEvent.id)).where(
            DeliveryEvent.delivery_job_id == internal_job_id, DeliveryEvent.event_type == "ASSIGNMENT_TIMEOUT"
        )) == 1
        assert db.scalar(select(func.count(GrabWebhookEvent.event_key)).where(
            GrabWebhookEvent.event_key == f"id:{EVENT_ID}"
        )) == 1
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == buyer))
        assert wallet.balance == amount
        assert db.scalar(select(func.count(WalletTransaction.id)).where(
            WalletTransaction.wallet_id == wallet.id
        )) == 1
    print("PASS restored recovery gate, reconciled one post-checkpoint wallet transaction, one worker expiry and one signed callback")


if __name__ == "__main__":
    verify_target()
    install_write_guard(engine)
    main.settings.grab_webhook_secret = SecretStr(os.environ["RECOVERY_DRILL_SIGNING_KEY"])
    {"seed": seed, "after-checkpoint": after_checkpoint, "verify": verify_reopened}[sys.argv[1]]()
