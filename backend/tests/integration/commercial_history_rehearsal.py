"""Synthetic pre-P2 history and provider observations for the Commercial clone."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import os
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from PIL import Image
from sqlalchemy import select, text

from app.commercial_runtime import verify_provenance
from app.config import settings
from app.database import SessionLocal, engine
from app.models import (Delivery, DeliveryEvent, DeliveryJob, DeliveryPhoto, DriverProfile, FinancialCase,
                        InventoryBatch, Order, OrderItem, Payment, ProductVariant, SellerOrder, User,
                        Voucher, VoucherRedemption)
from app.services import cod_service as cod, payos_orders, seller_finance_service as finance, wallet_funding, wallet_service
from app.services.payment_providers import PaymentObservation, PaymentStatus
from app.services.payment_attempts import bind_payos_link, payos_attempt


def seed_history():
    verify_provenance(engine, "TEST")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    media = Path(os.environ["MEDIA_ROOT"])
    media.mkdir(parents=True, exist_ok=True)
    # Use the same generated PNG bytes for a public image and synthetic evidence.
    cover, proof = media / "fixture-cover.png", media / "fixture-delivery.png"
    Image.new("RGB", (8, 8), "red").save(cover)
    Image.new("RGB", (8, 8), "blue").save(proof)
    with SessionLocal.begin() as db:
        buyer = db.scalar(select(User).where(User.role == "CUSTOMER"))
        admin = db.scalar(select(User).where(User.role == "ADMIN"))
        maker = User(role="ADMIN", email="historical-maker@example.org", full_name="Historical fixture reviewer",
                     password_hash=admin.password_hash, status="ACTIVE")
        db.add(maker)
        driver = db.scalar(select(DriverProfile))
        variant = db.scalar(select(ProductVariant))
        batch = db.scalar(select(InventoryBatch).where(InventoryBatch.variant_id == variant.id))
        product = variant.product
        product.video_urls = []
        shop = product.shop
        voucher = Voucher(code="TEST-HISTORY", name="Rehearsal voucher", discount_type="FIXED", discount_value=100,
                          used_count=1, scope="SHOP", shop_id=shop.id)
        db.add(voucher)
        db.flush()
        funding, created = wallet_funding.reserve(db, buyer.id, str(uuid4()), 10000)
        assert created
        wallet_funding.apply_observation(db, funding, PaymentObservation(PaymentStatus.PAID, "TEST-funding", uuid4().hex))

        for channel in ("WALLET", "COD", "PAYOS"):
            paid = channel != "PAYOS"
            order = Order(order_code=f"TEST-HISTORY-{channel}", customer_id=buyer.id, total_amount=1100,
                          subtotal=1000 + (100 if channel == "WALLET" else 0),
                          discount_amount=100 if channel == "WALLET" else 0, delivery_fee=100,
                          voucher_code=voucher.code if channel == "WALLET" else None,
                          shipping_address="Fixture address", recipient_name="Fixture only", recipient_phone="000",
                          requested_delivery_date=now.date() + timedelta(days=1),
                          status="DELIVERED" if paid else "PENDING_PAYMENT",
                          payment_status="PAID" if paid else "PENDING")
            order.payment = Payment(method=channel, amount=1100, status=order.payment_status, paid_at=now if paid else None,
                                    transaction_code=f"TEST-{channel}" if paid else None)
            parcel = SellerOrder(order=order, seller_id=shop.seller_id, shop_id=shop.id,
                                 subtotal=1000, commission_amount=50, seller_payout=950,
                                 status="DELIVERED" if paid else "PENDING")
            db.add_all((order, parcel))
            db.flush()
            db.execute(text("INSERT INTO commercial_order_origin VALUES (:id, 'TEST', 'TEST')"), {"id": order.id})
            batch.available_quantity -= 1
            db.add(OrderItem(order_id=order.id, seller_id=shop.seller_id, shop_id=shop.id, product_id=product.id,
                             variant_id=variant.id, product_name=product.name, quantity=1, unit_price=1000,
                             line_total=1000, inventory_reservation={"source": "BATCH", "stock_quantity": 1,
                                                                     "lots": [{"batch_id": batch.id, "quantity": 1}]}))
            delivery = Delivery(seller_order=parcel, shop_id=shop.id, recipient_name="Fixture only", recipient_phone="000",
                                address="Fixture address", delivery_date=order.requested_delivery_date, delivery_type="STANDARD",
                                time_slot="17:00-18:00", delivery_fee=100, status="DELIVERED" if paid else "SCHEDULED")
            db.add(delivery)
            db.flush()
            if channel == "PAYOS":
                attempt = payos_orders.create_payos_attempt(db, attempt_id=uuid4(), order_id=order.id, amount=1100,
                                                           expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
                bind_payos_link(db, attempt, "e" * 32)
                continue
            job = DeliveryJob(delivery_id=delivery.id, driver_id=driver.id, status="DELIVERED", delivered_at=now)
            db.add(job)
            db.flush()
            if channel == "WALLET":
                db.add(VoucherRedemption(voucher_id=voucher.id, order_id=order.id, customer_id=buyer.id,
                                         code=voucher.code, discount_amount=100))
                wallet_service.pay_with_wallet(db, buyer.id, Decimal(1100), order.id)
                db.add(DeliveryPhoto(delivery_job_id=job.id, driver_id=driver.id, file_path=str(proof),
                                     original_filename=proof.name, content_type="image/png", file_size_bytes=proof.stat().st_size))
            else:
                event = DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type=cod.COLLECTION,
                                      actor_user_id=driver.user_id, to_status=job.status,
                                      metadata_json={"outcome": "COLLECTED", "amount": "1100", "seller_order_id": parcel.id})
                db.add(event)
                db.flush()
                db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type=cod.REVIEW,
                                     actor_user_id=admin.id, to_status=job.status,
                                     metadata_json={"report_event_id": event.id, "approved": True}))
            db.flush()
            finance.reconcile_parcel(db, parcel.id, admin.id, "DIRECT" if channel == "COD" else "PLATFORM",
                                     f"TEST-{channel}-settlement", Decimal(100), Decimal(1100))
            if channel == "WALLET":
                # A historical external review plus the linked buyer credit.
                from app.services import financial_reconciliation as recon
                case = recon.submit_case(db, parcel.id, "REFUND", maker.id, "TEST-history-refund", "CUSTOMER_RETURN",
                                         "TEST-refund-proof", {"goods": "100", "freight": "0", "seller_share": "95",
                                                              "channel": "WALLET", "funded_by": "PLATFORM"})
                recon.decide_case(db, case.id, admin.id, "APPLIED", "EVIDENCE_VERIFIED", "TEST-refund-proof", None, Decimal(100))
                assert db.get(FinancialCase, case.id).status == "APPLIED"


def verify_media():
    verify_provenance(engine, "TEST")
    root = Path(os.environ["MEDIA_ROOT"]).resolve()
    with SessionLocal() as db:
        proof = db.scalar(select(DeliveryPhoto))
        cover = db.scalar(select(ProductVariant)).product.image_url
        file = Path(proof.file_path).resolve()
        assert file.is_relative_to(root) and file.stat().st_size == proof.file_size_bytes
        assert cover == "/media/fixture-cover.png" and (root / Path(cover).name).is_file()


def request(path, data=None, headers=None):
    headers = {"Host": "healthcheck.railway.app" if data is None else "pilot.flower.test", **(headers or {})}
    try:
        response = urlopen(Request("http://127.0.0.1:8000" + path, data=data, headers=headers), timeout=3)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.headers


@contextmanager
def serving():
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                                "--port", "8000", "--no-access-log"])
    try:
        for _ in range(60):
            if process.poll() is not None:
                raise RuntimeError("Candidate startup exited")
            try:
                if request("/health")[0] == 200:
                    break
            except URLError:
                pass
            time.sleep(.25)
        else:
            raise RuntimeError("Candidate health endpoint did not start")
        yield
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)


def verify_startup():
    verify_provenance(engine, "TEST")
    with serving():
        assert request("/ready")[0] == (503 if settings.recovery_mode else 200)


def replay_late():
    verify_provenance(engine, "TEST")
    from app.services.payos import sign_data

    with SessionLocal() as db:
        order = db.scalar(select(Order).where(Order.order_code == "TEST-HISTORY-PAYOS"))
        attempt = payos_attempt(db, order.id)
    data = dict(orderCode=int(attempt["reference"]), amount=1100, currency="VND", paymentLinkId="e" * 32,
                code="00", reference="TEST-late")
    body = {"code": "00", "success": True, "data": data,
            "signature": sign_data(settings.payos_checksum_key.get_secret_value(), data)}
    with serving():
        expected = 503 if settings.recovery_mode else 204
        for _ in range(2):
            status, headers = request("/api/v1/payments/payos/webhook", json.dumps(body).encode(), headers={
                "Content-Type": "application/json",
                "X-Commercial-Proxy-Key": settings.commercial_proxy_secret.get_secret_value(),
                "X-Academic-Client-IP": "192.0.2.1",
            })
            assert status == expected, (status, expected)
            if settings.recovery_mode:
                assert headers["Retry-After"] == "60"
    with SessionLocal.begin() as db:
        count = db.scalar(text("SELECT count(*) FROM external_payment_receipts WHERE transaction_id='TEST-late' AND disposition='REVIEW'"))
        assert count == (0 if settings.recovery_mode else 1)
        if settings.recovery_mode:
            return
        order = db.scalar(select(Order).where(Order.order_code == "TEST-HISTORY-PAYOS"))
        assert order.payment.status == "PENDING"
        new_order = Order(order_code="TEST-WHOLE-VND", customer_id=order.customer_id, total_amount=100,
                          shipping_address="Fixture address", recipient_name="Fixture only", recipient_phone="000",
                          requested_delivery_date=order.requested_delivery_date)
        db.add(new_order)
        db.flush()
        db.execute(text("INSERT INTO commercial_order_origin VALUES (:id,'TEST','TEST',1)"), {"id": new_order.id})
