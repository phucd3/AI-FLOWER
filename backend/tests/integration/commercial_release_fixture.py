"""Fixtures valid only on the disposable commercial TEST database."""

import os
import re
import runpy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from threading import Barrier

from app.api import onboarding
from app.auth import hash_password
from app.commercial_runtime import pilot_capacity_available, verify_provenance
from app.config import settings
from app.database import SessionLocal, engine
from app.models import Cart, Category, DeliverySlot, DeliveryZone, DriverProfile, InventoryBatch, Order, Product, ProductVariant, Seller, Shop, User


def guard():
    if not settings.commercial_live or settings.commercial_data_mode != "TEST":
        raise RuntimeError("A commercial test fixture cannot run outside TEST")
    verify_provenance(engine, "TEST")


def seed():
    guard()
    with SessionLocal.begin() as db:
        for role in ("CUSTOMER", "SELLER", "DRIVER"):
            db.add(User(full_name=f"Fixture {role}", role=role, email=f"{role.lower()}@example.org",
                        password_hash=hash_password(os.environ[f"FIXTURE_{role}_PASSWORD"]),
                        status="ACTIVE", email_verified_at=datetime.now(timezone.utc).replace(tzinfo=None)))
        db.flush()
        # Mirror the cart created by real Customer registration/onboarding.
        db.add(Cart(user_id=1))
        db.add(DriverProfile(user_id=3, full_name="Fixture Driver", phone="0900000001", vehicle_type="MOTORBIKE",
                             status="AVAILABLE", current_lat=Decimal("10.773"), current_lng=Decimal("106.70"),
                             location_updated_at=datetime.now(timezone.utc).replace(tzinfo=None)))
        seller = Seller(user_id=2, business_name="Fixture Seller", verification_status="VERIFIED")
        shop = Shop(seller=seller, name="Fixture Flower Shop", address="Fixture pickup", city="Hồ Chí Minh", district="Quận 1",
                    latitude=Decimal("10.774"), longitude=Decimal("106.70"), delivery_radius_km=12,
                    express_radius_km=8, opening_time="07:00", closing_time="21:00")
        product = Product(shop=shop, category=Category(name="Fixture Flowers"), name="Fixture Rose", base_price=180000,
                          image_url="/media/fixture-cover.png", video_urls=["/media/fixture-product.webm"])
        variant = ProductVariant(product=product, sku="TEST-ROSE", name="Fixture bouquet", price=180000, stock_quantity=10)
        db.add_all([DeliverySlot(shop=shop, time_slot="17:00-18:00", capacity=10),
                    DeliveryZone(shop=shop, zone_name="Fixture Zone", radius_km=12, pricing_modifier=1),
                    InventoryBatch(variant=variant, batch_code="TEST-ROSE", quantity=10, available_quantity=10,
                                   expires_at=datetime.now(timezone.utc).date().replace(year=2099))])
    seed_media()


def seed_media():
    """Public synthetic product media only; never read or copy a LIVE volume."""
    import struct
    import zlib

    guard()
    media = settings.media_root.resolve()
    media.mkdir(parents=True, exist_ok=True)
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
    pixels = (b'\x00' + bytes((157, 92, 101)) * 80) * 120
    image = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!IIBBBBB', 80, 120, 8, 2, 0, 0, 0))
    image += chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b'')
    (media / 'fixture-cover.png').write_bytes(image)
    video = Path('/fixture-product.webm')
    if video.is_file():
        (media / 'fixture-product.webm').write_bytes(video.read_bytes())


def prove_password_recovery():
    from secrets import token_urlsafe
    from threading import Lock

    from fastapi import HTTPException, Response
    from sqlalchemy import select

    from app.api import routes
    from app.models import EmailOtp
    from app.schemas import ResetPasswordIn

    guard()
    address = "qa02-recovery@example.org"
    previous, next_password = token_urlsafe(24), token_urlsafe(24)
    sent = []
    guard_mail = Lock()

    def send(email, code, purpose):
        assert email == address and purpose == "RESET_PASSWORD"
        with guard_mail:
            sent.append(code)

    routes.send_otp_email = send
    with SessionLocal.begin() as db:
        db.add(User(email=address, full_name="Fixture Recovery", role="CUSTOMER", status="ACTIVE",
                    password_hash=hash_password(previous), session_version="before"))

    def concurrently(operation):
        barrier = Barrier(2)

        def synchronized():
            barrier.wait(timeout=5)
            with SessionLocal() as db:
                return operation(db)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = [executor.submit(synchronized) for _ in range(2)]
            return [result.result(timeout=10) for result in results]

    def send_request(db):
        response = Response()
        result = routes.forgot_password(address, response, db)
        return response.status_code, response.headers["Retry-After"], result

    first, second = concurrently(send_request)
    assert first == second and len(sent) == 1 and first[0] == 200

    payload = ResetPasswordIn(email=address, code=sent[0], new_password=next_password,
                              confirm_password=next_password)

    def verify_request(db):
        try:
            routes.reset_password(payload, db)
            return 200
        except HTTPException as exc:
            return exc.status_code

    assert sorted(concurrently(verify_request)) == [200, 400]
    with SessionLocal() as db:
        records = db.scalars(select(EmailOtp).where(EmailOtp.email == address)).all()
        assert len(records) == 1 and records[0].attempts == 1 and records[0].consumed_at
        user = db.scalar(select(User).where(User.email == address))
        assert user.session_version != "before"
    print("PASS QA-02 PostgreSQL concurrent recovery sends one OTP and consumes it once")


def prove_seller_inventory():
    from fastapi import HTTPException
    from sqlalchemy import select, text

    from app.api import inventory_costing as costing, routes
    from app.schemas import DirectStockIn, ProductUpdateIn

    guard()
    with SessionLocal.begin() as db:
        shop = db.scalar(select(Shop).order_by(Shop.id).limit(1))
        shop_id, seller_id = shop.id, shop.seller.user_id
        product = Product(shop_id=shop_id, name="QA05 Stock", base_price=200000)
        stock = ProductVariant(product=product, name="Fixture direct", sku="QA05-DIRECT", price=200000, stock_quantity=10)
        lot_variant = ProductVariant(product=product, name="Fixture lot", sku="QA05-LOT", price=200000, stock_quantity=0)
        db.add_all([stock, lot_variant])
        db.flush()
        product_id, variant_id, lot_variant_id = product.id, stock.id, lot_variant.id

    # The form snapshot predates the reservation. Invoke exactly the same
    # reservation function used inside checkout, under a separate transaction.
    old_form = ProductUpdateIn(name="QA05 Stock", description="Metadata only", base_price=200000, variants=[
        {"id": variant_id, "name": "Fixture direct", "sku": "QA05-DIRECT", "price": 200000, "stock_quantity": 10},
        {"id": lot_variant_id, "name": "Fixture lot", "sku": "QA05-LOT", "price": 200000},
    ])
    allocation = {}
    with SessionLocal.begin() as db:
        routes.reserve_variant_stock(db, variant_id, 3, allocation=allocation)
    assert allocation["source"] == "VARIANT"
    with SessionLocal() as db:
        routes.update_seller_product(product_id, old_form, db.get(User, seller_id), db)
        assert db.get(ProductVariant, variant_id).stock_quantity == 7

    def race(operation, values):
        barrier = Barrier(len(values))

        def call(value):
            with SessionLocal() as db:
                user = db.get(User, seller_id)
                barrier.wait(timeout=10)
                try:
                    return operation(db, user, value)
                except HTTPException as error:
                    db.rollback()
                    return error.status_code
        with ThreadPoolExecutor(max_workers=len(values)) as executor:
            return list(executor.map(call, values))

    adjustments = race(lambda db, user, value: routes.adjust_direct_stock(
        variant_id, DirectStockIn(expected_quantity=7, quantity=value), user, db), [6, 8])
    assert adjustments.count(409) == 1
    with SessionLocal() as db:
        assert db.get(ProductVariant, variant_id).stock_quantity in {6, 8}
        vendor = costing.save_supplier(shop_id, "QA05", costing.SupplierIn(code="QA05", name="Fixture Vendor"),
                                       db.get(User, seller_id), db)["id"]

    receipt = costing.ReceiptIn(variant_id=lot_variant_id, supplier_id=vendor, code="QA05", quantity=5,
                                unit_cost="12.50", received_on=routes._business_today(), policy="LONG_LIFE", evidence="QA05 receipt")
    approvals = race(lambda db, user, body: costing.receive(shop_id, body, "qa05-receipt-key", user, db), [receipt, receipt])
    assert approvals[0]["id"] == approvals[1]["id"]
    with SessionLocal() as db:
        batch = db.scalar(select(InventoryBatch).where(InventoryBatch.variant_id == lot_variant_id))
        batch_id = batch.id
        assert batch.quantity == batch.available_quantity == 5

    changes = race(lambda db, user, key: costing.adjust(shop_id, batch_id, costing.AdjustmentIn(
        action="COUNT_OUT", quantity=3, evidence="Fixture check " + key), key, user, db), ["qa05-out-one", "qa05-out-two"])
    assert changes.count(409) == 1
    with SessionLocal() as db:
        batch = db.get(InventoryBatch, batch_id)
        assert batch.quantity == batch.available_quantity == 2
        proof = db.execute(text("""SELECT d.unit_cost, COUNT(m.id)
            FROM inventory_lot_details d JOIN inventory_movements m ON m.batch_id=d.batch_id
            WHERE d.batch_id=:id GROUP BY d.unit_cost"""), {"id": batch_id}).one()
        assert proof == (Decimal("12.50"), 2)
        try:
            costing.receive(shop_id, receipt.model_copy(update={"code": "DIFFERENT"}), "qa05-receipt-key", db.get(User, seller_id), db)
        except HTTPException as error:
            assert error.status_code == 409
        else:
            raise AssertionError("Existing receipt key accepted a different lot")
    from app.services.inventory_service import release_variant_stock

    # Keep the old objects strongly referenced across a second transaction's
    # stock change. A locked SELECT must refresh the ORM identity map as well.
    with SessionLocal() as old, SessionLocal() as writer:
        stale_batch = old.get(InventoryBatch, batch_id)
        assert stale_batch.available_quantity == 2
        user = writer.get(User, seller_id)
        costing.adjust(shop_id, batch_id, costing.AdjustmentIn(
            action="COUNT_OUT", quantity=1, evidence="Recount before reservation"), "qa05-recount-one", user, writer)
        lot_allocation = {}
        routes.reserve_variant_stock(old, lot_variant_id, 1, allocation=lot_allocation)
        assert stale_batch.available_quantity == 0
        old.commit()

        assert stale_batch.available_quantity == 0
        costing.adjust(shop_id, batch_id, costing.AdjustmentIn(
            action="COUNT_IN", quantity=4, evidence="Recount before release"), "qa05-recount-two", user, writer)
        release_variant_stock(old, lot_variant_id, 1, lot_allocation)
        old.commit()
        assert stale_batch.available_quantity == 5

        stale_variant = old.get(ProductVariant, variant_id)
        current_quantity = stale_variant.stock_quantity
        second_allocation = {}
        routes.reserve_variant_stock(writer, variant_id, 2, allocation=second_allocation)
        writer.commit()
        release_variant_stock(old, variant_id, 3, allocation)
        assert stale_variant.stock_quantity == current_quantity + 1
        release_variant_stock(old, variant_id, 2, second_allocation)
        old.commit()
        assert stale_variant.stock_quantity == current_quantity + 3

    print("PASS QA-05 PostgreSQL stale form keeps 10→7, competing writes, refresh under lock and unit cost")


def install():
    from app.api import address_search
    from app.api import routes
    from app.services.payos import PayOSCheckout
    from app.services.road_distance_service import MotorcycleRoute
    guard()
    provider_type = runpy.run_path(str(Path(__file__).with_name('mock_payos_fixture.py')))['FixturePayOSProvider']
    provider = provider_type(settings.payos_checksum_key.get_secret_value(),
                             settings.payos_client_id.get_secret_value(), settings.payos_api_key.get_secret_value())
    def payos_request(self, method, suffix='', payload=None):
        return provider.transport(method, '/v2/payment-requests'+suffix, payload,
                                  {'x-client-id':self.client_id,'x-api-key':self.api_key})
    PayOSCheckout._request = payos_request

    def mail(email, code, _purpose):
        if email not in {"browser-pilot@example.org", "pending-seller@example.org", "pending-driver@example.org",
                         "outside-checkout@example.org"}:
            raise AssertionError("Unexpected fixture recipient")
        Path("/tmp/fixture-commercial-otp").write_text(code, encoding="ascii")

    onboarding.send_otp_email = mail
    runpy.run_path(str(Path(__file__).with_name("social_provider_fixture.py")))

    def location_lookup(path, _key, _params):
        if path == "autocomplete":
            return [{"display": "Fixture delivery location", "ref_id": "auto:fixture"}]
        if path == "place":
            if _params["refid"] == "vm:WARD:hanoi":
                return {"address": "Phường Đại Mỗ, Nam Từ Liêm, Thành phố Hà Nội, Đại Mỗ, Hà Nội",
                        "ward": "Đại Mỗ", "district": "Nam Từ Liêm", "city": "Hà Nội",
                        "lat": 21.0, "lng": 105.8}
            return {"address": "Fixture delivery gate", "ward": "Quận 1", "city": "Hồ Chí Minh",
                    "district": "Quận 1", "lat": 10.79, "lng": 106.70}
        if path == "reverse":
            if _params["lat"] > 20:
                return [{"name": "Phường Đại Mỗ", "distance": 0.6,
                         "boundaries": [{"type": 0, "name": "Hà Nội"}, {"type": 1, "name": "Nam Từ Liêm"},
                                        {"type": 2, "full_name": "Phường Đại Mỗ"}]}]
            return [{"name": "Fixture delivery point", "display": "Fixture delivery point, Quận 1, Hồ Chí Minh",
                     "ref_id": "geocode:fixture", "distance": 0.6,
                     "boundaries": [{"type": 0, "name": "Hồ Chí Minh"},
                                    {"type": 1, "name": "Quận 1"},
                                    {"type": 2, "name": "Quận 1"}]}]
        raise AssertionError("Unexpected fixture VIETMAP endpoint")

    address_search.vietmap_lookup = location_lookup

    class RouteFixture:
        def route(self, *coordinates, departure_at=None):
            return MotorcycleRoute(coordinates[:2], coordinates[2:], Decimal(2000), Decimal(780), "VIETMAP", datetime.now(timezone.utc))

    routes._road_distance_provider = RouteFixture

    # Explicit mock-provider controls, installed only by this TEST harness.
    # They produce signed external notifications; business writes still go
    # through the real webhook over Caddy, never through a ledger shortcut.
    from fastapi import APIRouter, Depends, HTTPException
    from app.auth import current_user
    from app.main import api_app
    provider_router = APIRouter(prefix='/api/v1/_test/payos')
    def operator(user):
        guard()
        if user.role != 'ADMIN' or user.id not in settings.financial_admin_user_ids:
            raise HTTPException(403,'Financial Admin TEST required')
    @provider_router.get('/links')
    def links(user: User = Depends(current_user)):
        operator(user)
        return {'mock':True,'links':provider.snapshot()}
    @provider_router.post('/links/{reference}/paid')
    def paid(reference: int, new_transfer: bool = False, user: User = Depends(current_user)):
        operator(user)
        try:
            body = provider.notification(reference, new_transfer=new_transfer)
        except KeyError:
            raise HTTPException(404,'Unknown TEST provider link') from None
        return {'mock':True,'callback_path':'/api/v1/payments/payos/webhook','body':body}
    api_app.include_router(provider_router)



def make_driver_available_for_manual_dispatch():
    guard()
    with SessionLocal.begin() as db:
        driver = db.get(DriverProfile, 1)
        assert driver is not None and driver.status == "OFFLINE"
        # Keep the job waiting and make the recorded GPS current for Admin assignment.
        driver.status = "AVAILABLE"
        driver.location_updated_at = datetime.now(timezone.utc).replace(tzinfo=None)


def prove_exposure():
    guard()
    barrier = Barrier(2)
    with SessionLocal.begin() as db:
        customers = [User(full_name="Exposure fixture", email=f"exposure-{i}@example.org", role="CUSTOMER", password_hash="unused")
                     for i in range(2)]
        db.add_all(customers)
        db.flush()
        ids = [customer.id for customer in customers]

    def place(customer_id):
        with SessionLocal.begin() as db:
            barrier.wait(timeout=10)
            amount = Decimal("60")
            if not pilot_capacity_available(db, amount, customer_id, base + 100, 100):
                return False
            db.add(Order(customer_id=customer_id, total_amount=amount, shipping_address="Fixture", recipient_name="Fixture",
                         recipient_phone="0000000000", requested_delivery_date=datetime.now(timezone.utc).date(), status="CANCELLED"))
            return True

    from sqlalchemy import func, select

    with SessionLocal.begin() as db:
        base = db.scalar(select(func.coalesce(func.sum(Order.total_amount), 0)))
    with ThreadPoolExecutor(max_workers=2) as threads:
        assert sorted(threads.map(place, ids)) == [False, True]
    with SessionLocal.begin() as db:
        assert not pilot_capacity_available(db, Decimal("41"), ids[0], base + 100, 100)
        assert not pilot_capacity_available(db, Decimal("51"), ids[1], base + 1_000, 50)
    print("PASS PostgreSQL locks serialize concurrent exposures and cancelled orders do not recycle capacity")


def prove_driver_wallet():
    from types import SimpleNamespace
    from uuid import uuid4
    from fastapi import HTTPException
    from sqlalchemy import select, text
    from app.models import DriverEarning, WalletTransaction
    from app.services import driver_wallet
    from app.services.payment_attempts import create_payos_attempt, record_payos_receipt
    from app.services.wallet_service import get_or_create_wallet

    guard()
    with SessionLocal() as db:
        admin_id = db.scalar(select(User.id).where(User.role == "ADMIN").order_by(User.id))
        earning = db.scalars(select(DriverEarning)).one()
        driver, order = earning.driver, earning.job.delivery.seller_order.order
        assert order.payment.method == "COD"
        driver_wallet.credit_prepaid_delivery(db, earning.id)
        assert driver_wallet.summary(db, driver.id)["available"] == 0

        def rejected(status, operation):
            try:
                operation()
            except HTTPException as error:
                assert error.status_code == status, error.detail
            else:
                raise AssertionError("Unexpected acceptance")

        for method in ("WALLET", "PAYOS"):
            savepoint = db.begin_nested()
            earning.driver_amount = Decimal(60000)
            order.payment.method = method
            assert order.payment.status == "PAID"
            if method == "WALLET":
                wallet = get_or_create_wallet(db, order.customer_id)
                order.payment.transaction_code = f"WALLET-{order.id}"
                db.add(WalletTransaction(wallet_id=wallet.id, amount=order.payment.amount, balance_after=0,
                                         tx_type="PAYMENT", status="COMPLETED", reference_id=str(order.id)))
            else:
                attempt = create_payos_attempt(db, attempt_id=uuid4(), order_id=order.id,
                                               amount=order.payment.amount, expires_at=datetime.now(timezone.utc))
                db.execute(text("""
                    UPDATE public.external_payment_attempts SET status='PAID', provider_transaction_id='fixture-driver-payment'
                    WHERE id=:id
                """), {"id": attempt["id"]})
                record_payos_receipt(db, attempt, "fixture-driver-payment", "APPLIED")
                order.payment.transaction_code = f"PAYOS-{attempt['reference']}"
            db.flush()
            driver_wallet.credit_prepaid_delivery(db, earning.id)
            driver_wallet.credit_prepaid_delivery(db, earning.id)
            assert driver_wallet.summary(db, driver.id)["available"] == Decimal(60000)
            bank = db.scalar(text("""
                INSERT INTO public.driver_bank_accounts (driver_id, bank_code, last_four, encrypted_details, verified_at, verified_by)
                VALUES (:driver,'VCB','4321',:encrypted, CURRENT_TIMESTAMP,:admin) RETURNING id
            """), {"driver": driver.id, "encrypted": b"disposable-fixture", "admin": admin_id})
            rejected(422, lambda: driver_wallet.create_withdrawal(db, driver, bank, 49999, "low-amount", driver.user_id))
            withdrawal = driver_wallet.create_withdrawal(db, driver, bank, 50000, "withdrawal-key", driver.user_id)
            assert driver_wallet.create_withdrawal(db, driver, bank, 50000, "withdrawal-key", driver.user_id).id == withdrawal.id
            rejected(409, lambda: driver_wallet.create_withdrawal(db, driver, bank, 50000, "second-key", driver.user_id))
            assert driver_wallet.summary(db, driver.id)["available"] == Decimal(10000)
            for status in ("APPROVED", "PROCESSING"):
                driver_wallet.review(db, withdrawal.id, admin_id, SimpleNamespace(
                    status=status, evidence_ref=None, reason=None, amount=None, beneficiary_last_four=None))
            terms = SimpleNamespace(status="PAID", evidence_ref="fixture-bank-transfer", reason=None,
                                    amount=50000, beneficiary_last_four="4321")
            # Commercial TEST runs SINGLE_ADMIN: the only Admin must be able
            # to confirm the payout with evidence; do not create a fake reviewer.
            assert driver_wallet.review(db, withdrawal.id, admin_id, terms).status == "PAID"
            data = driver_wallet.summary(db, driver.id)
            assert data["available"] == Decimal(10000) and data["reserved"] == 0 and data["withdrawn"] == Decimal(50000)
            savepoint.rollback()
    print("PASS Driver wallet: COD excluded, WALLET and payOS credited once, withdrawal floor and SINGLE_ADMIN payout confirmation")

def seed_rc_catalog():
    guard()
    import json

    seed = runpy.run_path(str(Path(__file__).with_name("test_catalog_qa10_postgres.py")))["seed_catalog"]
    shops = {}
    with SessionLocal.begin() as db:
        for size in (1000, 10000):
            owner = User(email=f"rc-catalog-{size}@example.org", full_name="Catalog Fixture",
                         role="SELLER", password_hash="unused", status="ACTIVE")
            shop = Shop(seller=Seller(user=owner, business_name="Catalog Fixture"),
                        name=f"HTTP catalog fixture {size}", status="ACTIVE")
            db.add(shop)
            db.flush()
            seed(db, shop.id, size)
            shops[size] = shop.id
    print(json.dumps(shops), flush=True)
