"""Synthetic pre-P2 history and provider observations for the Commercial clone."""

from contextlib import contextmanager
from csv import DictReader
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.cookies import SimpleCookie
from io import BytesIO, StringIO
import json
from pathlib import Path
import os
import runpy
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from uuid import uuid4

import jwt

from PIL import Image
from sqlalchemy import select, text

from app.auth import ACADEMIC_SESSION, SESSION_HEADER
from app.commercial_runtime import verify_provenance
from app.config import settings
from app.database import SessionLocal, engine
from app.models import (Cart, Delivery, DeliveryEvent, DeliveryJob, DeliveryPhoto, DriverProfile, FinancialCase,
                        InventoryBatch, Order, OrderItem, Payment, ProductVariant, SellerOrder, User,
                        Voucher, VoucherRedemption, Wallet, WalletTransaction)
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
def serving(*, mock_providers=False, trace_ai=False):
    if mock_providers:
        setup = 'runpy.run_path("/fixtures/commercial_release_fixture.py")["install"](); '
        if trace_ai:
            setup += 'runpy.run_path("/fixtures/rc_clone_finance.py")["install_ai_fixture"](); '
        command = ["-c", "import runpy, uvicorn; " + setup +
                   'uvicorn.run("app.main:app", host="127.0.0.1", port=8000, access_log=False)']
    else:
        command = ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--no-access-log"]
    process = subprocess.Popen([sys.executable, *command])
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


def verify_upgraded_wallet_checkout():
    """Read legacy orders, then checkout and cancel on the very same restored database."""
    verify_provenance(engine, "TEST")
    from app.api.routes import _business_today

    def call(path, expected, *, method="GET", data=None, auth=None, extra=None):
        headers = {
            "Host": "pilot.flower.test", "Origin": "https://pilot.flower.test",
            "Content-Type": "application/json",
            "X-Commercial-Proxy-Key": settings.commercial_proxy_secret.get_secret_value(),
            "X-Academic-Client-IP": "192.0.2.1", **(auth or {}), **(extra or {}),
        }
        body = data
        if data is not None and not isinstance(data, bytes):
            body = json.dumps(data).encode()
        try:
            response = urlopen(Request("http://127.0.0.1:8000/api/v1" + path, data=body,
                                       headers=headers, method=method), timeout=8)
        except HTTPError as error:
            response = error
        with response:
            assert response.status == expected, f"qa11_http={response.status}/{expected}"
            payload = response.read()
            if not payload:
                return None, response.headers
            if response.headers.get_content_type() == "text/csv":
                return payload.decode("utf-8-sig"), response.headers
            return json.loads(payload), response.headers

    def login(role, email=None, password=None):
        _, headers = call("/auth/login", 204, method="POST", data={
            "username": email or role.lower() + "@example.org", "password": password or os.environ[f"FIXTURE_{role}_PASSWORD"],
        })
        session = {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}
        profile, meta = call("/auth/me", 200, auth=session)
        assert profile["role"] == role
        session[SESSION_HEADER] = meta[SESSION_HEADER]
        return session

    with SessionLocal.begin() as db:
        buyer = db.scalar(select(User).where(User.email == "customer@example.org"))
        assert buyer.id in settings.commercial_pilot_customer_ids
        buyer_id = buyer.id
        legacy = {row.order_code: row.id for row in db.scalars(
            select(Order).where(Order.order_code.like("TEST-HISTORY-%"))
        )}
        assert len(legacy) == 3
        variant = db.scalar(select(ProductVariant).where(ProductVariant.sku == "TEST-ROSE"))
        product_id, variant_id, shop_id = variant.product_id, variant.id, variant.product.shop_id
        batch = db.scalar(select(InventoryBatch).where(InventoryBatch.variant_id == variant_id))
        batch_id, stock_before = batch.id, batch.available_quantity
        assert stock_before == 7
        if not db.scalar(select(Cart.id).where(Cart.user_id == buyer.id)):
            db.add(Cart(user_id=buyer.id))
        funding, created = wallet_funding.reserve(db, buyer.id, str(uuid4()), 250000)
        assert created
        wallet_funding.apply_observation(db, funding, PaymentObservation(
            PaymentStatus.PAID, "TEST-QA11-funding", uuid4().hex))
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == buyer.id))
        wallet_id = wallet.id
        assert wallet.balance == 259000

    with serving(mock_providers=True):
        customer = login("CUSTOMER")
        admin = login("ADMIN")
        seller = login("SELLER")
        driver = login("DRIVER")
        historical_amounts = {}
        for code, order_id in legacy.items():
            old, _ = call(f"/orders/{order_id}", 200, auth=customer)
            assert old["order_code"] == code and Decimal(old["total_amount"]) == 1100
            historical_amounts[code] = Decimal(old["total_amount"])
        call(f"/orders/{legacy['TEST-HISTORY-WALLET']}", 401)
        call(f"/orders/{legacy['TEST-HISTORY-WALLET']}", 404, auth=seller)
        call(f"/orders/{legacy['TEST-HISTORY-WALLET']}", 404, auth=driver)
        day = _business_today()
        report_path = "/admin/mis/finance?" + urlencode({
            "start": (day - timedelta(days=1)).isoformat(), "end": (day + timedelta(days=1)).isoformat(),
            "source": "TEST",
        })
        call(report_path, 403, auth=customer)

        private_input = "fixture-rejected-input"
        validation, _ = call("/drivers/wallet/withdrawals", 422, auth=driver, method="POST",
                             data={"bank_account_id": 1, "amount": private_input},
                             extra={"Idempotency-Key": str(uuid4())})
        assert private_input not in json.dumps(validation)
        image = BytesIO()
        Image.new("RGB", (8, 8), "red").save(image, format="PNG")
        boundary = "qa11-verified-upload"
        multipart = {"Content-Type": f"multipart/form-data; boundary={boundary}"}

        def upload_body(file):
            return (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="qa11.png"\r\n'
                    'Content-Type: image/png\r\n\r\n').encode() + file + f"\r\n--{boundary}--\r\n".encode()

        call("/seller/product-image", 200, method="POST", auth=seller,
             data=upload_body(image.getvalue()), extra=multipart)
        # Complete a real multipart request above the per-file cap but below
        # the envelope cap, then exercise early rejection without a giant write.
        call("/seller/product-image", 413, method="POST", auth=seller,
             data=upload_body(b"0" * (5 * 1024 * 1024 + 1)), extra=multipart)
        call("/seller/product-image", 413, method="POST", auth=seller, extra={
            **multipart, "Content-Length": str(6 * 1024 * 1024 + 1), "Expect": "100-continue",
        })
        shop_path = f"/admin/routing-locations/shop/{shop_id}"
        location, _ = call(shop_path, 200, auth=admin)
        call(shop_path, 200, auth=admin, method="PUT", data={
            "fingerprint": location["fingerprint"], "evidence_reference": "QA11 TEST only",
        })
        place, _ = call("/locations/address-place", 200, auth=customer, method="POST", data={"ref_id": "auto:fixture"})
        address, _ = call("/customer/addresses", 201, auth=customer, method="POST", data={
            "recipient_name": "Fixture Recipient", "recipient_phone": "0900000002",
            **{key: place[key] for key in ("address", "city", "district", "latitude", "longitude",
                                           "location_verification_token")},
            "location_verification_confirmed": True,
        })
        call("/cart/items", 200, auth=customer, method="POST", data={
            "product_id": product_id, "variant_id": variant_id, "quantity": 1,
        })
        date = (day + timedelta(days=2)).isoformat()
        query = urlencode({"address_id": address["id"], "delivery_date": date, "delivery_type": "STANDARD"})
        quote, _ = call("/delivery-quote?" + query, 200, auth=customer)
        assert quote["eligible"] and Decimal(quote["total_amount"]) == 189000
        checkout = {
            "address_id": address["id"], "recipient_name": address["recipient_name"],
            "recipient_phone": address["recipient_phone"], "shipping_address": address["address"],
            "shipping_city": address["city"], "shipping_district": address["district"],
            "requested_delivery_date": date, "requested_time_slot": "17:00-18:00",
            "delivery_type": "STANDARD", "payment_method": "WALLET",
            "delivery_quote_token": quote["delivery_quote_token"], "expected_total": quote["total_amount"],
        }
        intent = {"Idempotency-Key": str(uuid4())}
        order, _ = call("/orders/checkout", 201, auth=customer, method="POST", data=checkout, extra=intent)
        replay, _ = call("/orders/checkout", 200, auth=customer, method="POST", data=checkout, extra=intent)
        order_id = order["id"]
        assert replay["id"] == order_id and order["payment"]["status"] == "PAID"
        with SessionLocal() as db:
            assert db.get(InventoryBatch, batch_id).available_quantity == 6
            assert db.get(Wallet, wallet_id).balance == 70000

        cancel = f"/orders/{order_id}/cancel"
        call(cancel, 403, method="POST", auth=seller)
        cancelled, _ = call(cancel, 200, method="POST", auth=customer)
        assert cancelled["status"] == "CANCELLED"
        call(cancel, 409, method="POST", auth=customer)

        dashboard, _ = call(report_path, 200, auth=admin)
        export, _ = call(report_path + "&format=csv", 200, auth=admin)
        rows = dashboard["rows"]
        assert {row["order_id"] for row in rows} == {*legacy.values(), order_id}
        codes = {row["seller_order_id"]: (row["order_code"], Decimal(row["goods_vnd"])) for row in rows}
        exported = {int(row["Mã kiện"]): (row["Mã đơn"], Decimal(row["GMV VND"]))
                    for row in DictReader(StringIO(export))}
        assert exported == codes

        # Expiry and current account state must be enforced even for a real session.
        token = SimpleCookie(customer["Cookie"])[ACADEMIC_SESSION].value
        secret = settings.jwt_secret.get_secret_value()
        claims = jwt.decode(token, secret, algorithms=["HS256"])
        expired = jwt.encode({**claims, "exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
                             secret, algorithm="HS256")
        call("/wallet/me", 401, auth={"Cookie": f"{ACADEMIC_SESSION}={expired}"})
        with SessionLocal.begin() as db:
            db.get(User, buyer_id).status = "LOCKED"
        call("/wallet/me", 401, auth=customer)
        with SessionLocal.begin() as db:
            db.get(User, buyer_id).status = "ACTIVE"

    with SessionLocal() as db:
        fresh = db.get(Order, order_id)
        assert fresh.customer_id == buyer_id and fresh.total_amount == 189000
        assert fresh.subtotal == 180000 and fresh.delivery_fee == 9000 and fresh.discount_amount == 0
        assert len(fresh.seller_orders) == len(fresh.items) == 1
        assert fresh.seller_orders[0].subtotal == fresh.items[0].line_total == 180000
        assert fresh.payment.amount == 189000 and fresh.payment.status == "REFUNDED"
        assert db.get(Wallet, wallet_id).balance == 259000
        assert db.get(InventoryBatch, batch_id).available_quantity == stock_before
        tx = db.execute(select(WalletTransaction.tx_type, WalletTransaction.amount, WalletTransaction.balance_after)
                        .where(WalletTransaction.wallet_id == wallet_id,
                               WalletTransaction.reference_id == str(order_id))
                        .order_by(WalletTransaction.id)).all()
        assert tx == [("PAYMENT", 189000, 70000), ("REFUND", 189000, 259000)]
        assert db.execute(text("SELECT data_mode,source,money_version FROM commercial_order_origin WHERE order_id=:id"),
                          {"id": order_id}).one() == ("TEST", "TEST", 1)
        assert {code: db.get(Order, oid).total_amount for code, oid in legacy.items()} == historical_amounts

    if os.getenv("FINAL_RC_CLOSURE") == "1":
        with serving(mock_providers=True, trace_ai=True):
            runpy.run_path("/fixtures/rc_clone_finance.py")["run"](call, login, address, date, checkout)
