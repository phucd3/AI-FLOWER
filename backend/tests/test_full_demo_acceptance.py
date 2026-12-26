"""AI FLOWER – Full Demo Acceptance End-to-End Test Suite.

Exercises every user journey required by the Project Owner for the Final Demo:
1. Customer:
   - View wallet & topup simulation
   - Add product to cart
   - Checkout with WALLET payment method & EXPRESS delivery
   - Order confirmation and delivery tracking
   - Order cancellation and automatic WALLET refund
   - Check transaction history
2. Seller:
   - View seller orders
   - View & manage shop delivery zones
3. Driver:
   - View assigned delivery jobs
   - Driver status toggle (AVAILABLE / OFFLINE)
4. Admin:
   - Admin authorization check
   - Dashboard operational summary
   - View delivery jobs & assign driver
   - Progress delivery job status to PICKED_UP & DELIVERED
   - Audit customer wallets & transaction ledger
   - List platform orders, users, and shops
"""

from datetime import date, timedelta
from decimal import Decimal
import asyncio
import secrets
import httpx2
import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import routes
from app.auth import hash_password
from app.database import Base
from app.models import (
    AvailabilityCalendar,
    Cart,
    CartItem,
    CustomerAddress,
    Delivery,
    DeliveryJob,
    DeliverySlot,
    DeliveryZone,
    DriverProfile,
    InventoryBatch,
    Order,
    OrderItem,
    Payment,
    Product,
    ProductOption,
    ProductVariant,
    Seller,
    SellerOrder,
    Shop,
    User,
    Voucher,
    VoucherRedemption,
    Wallet,
    WalletTransaction,
)
from app.schemas import (
    AdminAssignDriverIn,
    AdminJobStatusIn,
    CartItemIn,
    CheckoutIn,
    DeliveryZoneIn,
    DriverStatusIn,
    VoucherCreateIn,
    WalletTopupIn,
)


@pytest.fixture
def demo_db(monkeypatch):
    """Set up isolated in-memory database and seed essential records."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with engine.connect() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS delivery_jobs (
                id INTEGER PRIMARY KEY,
                delivery_id INTEGER NOT NULL UNIQUE,
                driver_id INTEGER,
                status VARCHAR(32) NOT NULL DEFAULT 'CREATED',
                assigned_at DATETIME,
                accepted_at DATETIME,
                picked_up_at DATETIME,
                delivered_at DATETIME,
                route_eta_minutes INTEGER,
                route_eta_at DATETIME,
                rejected_driver_ids TEXT DEFAULT '[]' NOT NULL,
                otp_hash VARCHAR(64),
                otp_expires_at DATETIME,
                otp_attempts INTEGER DEFAULT 0 NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
        """)
        conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS delivery_events (
                id INTEGER PRIMARY KEY,
                delivery_id INTEGER NOT NULL,
                delivery_job_id INTEGER NOT NULL,
                event_type VARCHAR(40) NOT NULL,
                from_status VARCHAR(32),
                to_status VARCHAR(32) NOT NULL,
                actor_user_id INTEGER,
                metadata TEXT DEFAULT '{}',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
        """)
        conn.commit()

    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = TestingSession()

    today = routes._business_today()
    cust = User(id=1, email="customer@example.com", password_hash=hash_password("password123"), full_name="Alice Customer", role="CUSTOMER", status="ACTIVE")
    seller_user = User(id=2, email="seller@example.com", password_hash=hash_password("password123"), full_name="Bob Seller", role="SELLER", status="ACTIVE")
    driver_user = User(id=3, email="driver@example.com", password_hash=hash_password("driver123"), full_name="David Driver", role="DRIVER", status="ACTIVE")
    admin_user = User(id=99, email="admin@example.com", password_hash=hash_password("admin123"), full_name="Root Admin", role="ADMIN", status="ACTIVE")

    seller = Seller(id=1, user_id=2, business_name="Bloom House Floral")
    shop = Shop(
        id=1, seller_id=1, code="SHOP-BLOOM-001", name="Bloom House", city="Hồ Chí Minh", district="Quận 1",
        latitude=Decimal("10.7739"), longitude=Decimal("106.7042"), opening_time="07:00", closing_time="21:00",
        delivery_radius_km=Decimal("15.0"), hourly_delivery_capacity=10, express_enabled=True,
    )
    slot = DeliverySlot(id=1, shop_id=1, time_slot="10:00-11:00", capacity=10, is_active=True)
    zone = DeliveryZone(id=1, shop_id=1, zone_name="Q1 Zone", radius_km=Decimal("10.0"), is_active=True)
    driver = DriverProfile(id=1, user_id=3, full_name="David Driver", phone="0911223344", vehicle_type="MOTORBIKE", vehicle_number="59A-123.45", status="AVAILABLE")

    prod = Product(id=1, shop_id=1, name="Red Ecuador Roses", base_price=Decimal("200000"), status="ACTIVE")
    var = ProductVariant(id=1, product_id=1, name="Bouquet of 10", price=Decimal("200000"), stock_quantity=100, is_active=True)
    cal = AvailabilityCalendar(id=1, variant_id=1, available_date=today, capacity=50, reserved_quantity=0, is_closed=False)
    cart = Cart(id=1, user_id=1)

    session.add_all([cust, seller_user, driver_user, admin_user, seller, shop, slot, zone, driver, prod, var, cal, cart])
    session.commit()

    monkeypatch.setattr(routes, "get_road_distance_km", lambda *args, **kwargs: Decimal("3.5"))

    yield {
        "db": session,
        "users": {"customer": cust, "seller": seller_user, "driver": driver_user, "admin": admin_user},
        "shop": shop,
        "driver": driver,
    }
    session.close()


def test_contact_writes_via_asgi_preserve_legacy_reads_and_checkout_state(demo_db, monkeypatch):
    from app.auth import create_token
    from app.database import get_db
    from app.main import app
    from app.models import EmailOtp

    db = demo_db["db"]
    buyer, admin = (demo_db["users"][role] for role in ("customer", "admin"))
    legacy = CustomerAddress(customer_id=buyer.id, recipient_name="Legacy 123", recipient_phone="letters1",
                             address="Historic synthetic address")
    order = Order(customer_id=buyer.id, recipient_name="Legacy 123", recipient_phone="letters1",
                  shipping_address=legacy.address, total_amount=100, requested_delivery_date=routes._business_today())
    db.add_all([legacy, order, CartItem(cart_id=1, product_id=1, variant_id=1, quantity=1)])
    db.commit()
    address_id, order_id = legacy.id, order.id
    before = [db.query(model).count() for model in (Order, Payment, EmailOtp, User, WalletTransaction, VoucherRedemption)]
    stock = db.get(ProductVariant, 1).stock_quantity
    sessions = sessionmaker(bind=db.get_bind(), autoflush=False)

    def disposable_session():
        with sessions() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, disposable_session)
    monkeypatch.setattr(routes.settings, "road_distance_provider", "simulated_demo")
    auth = {"Authorization": f"Bearer {create_token(buyer)}"}
    admin_auth = {"Authorization": f"Bearer {create_token(admin)}"}
    transport = httpx2.ASGITransport(app=app, client=("127.0.0.1", 12345))

    async def requests():
        async with httpx2.AsyncClient(transport=transport, base_url="http://fixture/api/v1/") as client:
            for _ in range(2):
                invalid = await client.post("auth/register", json={"full_name": "Fixture 🌹123", "email": "contact@example.org",
                                                                    "password": "fixture-password"})
                assert invalid.status_code == 422
            assert (await client.put("auth/me", headers=auth, json={"full_name": "Lan 123"})).status_code == 422
            assert (await client.put("auth/me", headers=auth, json={"full_name": "  Anne-Marie  O’Connor  "})).json()["full_name"] == "Anne-Marie O’Connor"
            assert (await client.get("auth/me", headers=auth)).status_code == 200
            invalid_driver = await client.post("admin/drivers", headers=admin_auth, json={
                "email": "driver-contact@example.org", "password": "fixture-password", "full_name": "Fixture Driver", "phone": "abcdefgh",
            })
            assert invalid_driver.status_code == 422
            change = await client.put(f"customer/addresses/{address_id}", headers=auth, json={
                "recipient_name": "Fixture 123", "recipient_phone": "0901234567", "address": legacy.address
            })
            assert change.status_code == 422
            assert (await client.get("customer/addresses", headers=auth)).json()[0]["recipient_phone"] == "letters1"
            assert (await client.get(f"orders/{order_id}", headers=auth)).json()["recipient_name"] == "Legacy 123"
            payload = {"address_id": address_id, "recipient_name": "Nguyễn An", "recipient_phone": "0901234567",
                       "shipping_address": legacy.address, "requested_delivery_date": routes._business_today().isoformat()}
            for _ in range(2):
                bad = await client.post("orders/checkout", headers={**auth, "Idempotency-Key": "invalid-contact"}, json=payload)
                assert bad.status_code == 422 and "sổ địa chỉ" in bad.json()["detail"]
            inline = await client.post("orders/checkout", headers=auth,
                                       json={**payload, "address_id": None, "recipient_phone": "abcdefgh"})
            assert inline.status_code == 422
    asyncio.run(requests())
    db.expire_all()
    assert [db.query(model).count() for model in (Order, Payment, EmailOtp, User, WalletTransaction, VoucherRedemption)] == before
    assert db.get(ProductVariant, 1).stock_quantity == stock and db.query(CartItem).count() == 1


def test_commercial_checkout_uses_whole_vnd_for_catalog_line_and_voucher(demo_db, monkeypatch):
    db = demo_db["db"]
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    db.get(ProductVariant, 1).price = Decimal("10000.50")
    item = CartItem(cart_id=1, product_id=1, variant_id=1, quantity=3)
    voucher = Voucher(code="WHOLE-VND", name="TEST", discount_type="PERCENTAGE",
                      discount_value=Decimal("10.00"))
    db.add_all((item, voucher))
    db.commit()
    _, _, gross, _ = routes._checkout_line(db, item)
    assert gross == Decimal("30002")
    _, discount, _, _ = routes._checkout_voucher(db, 1, voucher.code, {1: gross})
    assert discount == Decimal("3000")
    assert routes._checkout_total(gross, Decimal("8000"), discount) == Decimal("35002")
    voucher.max_discount = Decimal("500.60")
    assert routes._checkout_voucher(db, 1, voucher.code, {1: gross})[1] == Decimal("500")
    with pytest.raises(HTTPException, match="CHECKOUT_TOTAL_INVALID"):
        routes._checkout_total(gross, Decimal("8000.10"), discount)


def test_commercial_whole_vnd_allocation_properties():
    from itertools import product

    from app.services import commercial_money

    for weights in product(range(5), repeat=3):
        subtotal = sum(weights)
        if not subtotal:
            continue
        lines = [(index, Decimal(weight)) for index, weight in enumerate(weights, start=1)]
        for total in range(subtotal + 1):
            shares = commercial_money.allocate_discount(lines, Decimal(subtotal), Decimal(total), Decimal(1))
            assert sum(shares.values()) == total
            assert all(0 <= shares[key] <= gross and commercial_money.is_whole(shares[key]) for key, gross in lines)
            assert shares == commercial_money.allocate_discount(reversed(lines), Decimal(subtotal), Decimal(total), Decimal(1))


def test_checkout_commission_and_payout_sum_to_parcel_subtotal(demo_db):
    db, customer = demo_db["db"], demo_db["users"]["customer"]
    db.get(ProductVariant, 1).price = Decimal("0.10")
    db.add(CartItem(cart_id=1, product_id=1, variant_id=1, quantity=1))
    db.commit()
    order = routes.checkout(CheckoutIn(
        recipient_name="Alice Customer", recipient_phone="0911223344",
        shipping_address="123 Test Street", latitude="10.78", longitude="106.70",
        requested_delivery_date=routes._business_today(), requested_time_slot="10:00-11:00",
        payment_method="COD",
    ), Response(), customer, db, "commission-half-cent")
    parcel, = order.seller_orders
    assert parcel.subtotal == Decimal("0.10")
    assert parcel.commission_amount == Decimal("0.01")
    assert parcel.seller_payout == Decimal("0.09")


def test_checkout_rejects_negative_line_before_netting_it_with_other_items(demo_db):
    db = demo_db["db"]
    item = CartItem(cart_id=1, product_id=1, variant_id=1, quantity=1,
                    custom_unit_price=Decimal("-1"))
    db.add(item)
    db.flush()
    with pytest.raises(HTTPException) as error:
        routes._checkout_line(db, item)
    assert error.value.status_code == 409


def test_checkout_rejects_stale_line_prices_even_when_cart_total_matches(demo_db, monkeypatch):
    db, customer = demo_db["db"], demo_db["users"]["customer"]
    monkeypatch.setattr(routes.settings, "delivery_calendar_enabled", True)
    first = CartItem(cart_id=1, product_id=1, variant_id=1, quantity=1, custom_unit_price=Decimal("80000"))
    second = CartItem(cart_id=1, product_id=1, variant_id=1, quantity=1, custom_unit_price=Decimal("20000"))
    db.add_all((first, second))
    db.commit()
    payload = CheckoutIn(
        recipient_name="Alice Customer", recipient_phone="0911223344",
        shipping_address="123 Test Street", latitude="10.78", longitude="106.70",
        requested_delivery_date=routes._business_today() + timedelta(days=1), requested_time_slot="10:00-11:00",
        payment_method="COD",
    )
    quote = routes.delivery_quote(delivery_date=payload.requested_delivery_date, time_slot=payload.requested_time_slot,
                                  latitude=payload.latitude, longitude=payload.longitude, user=customer, db=db)
    assert quote["delivery_quote_token"], quote["reason"]
    first.custom_unit_price += Decimal("5000")
    second.custom_unit_price -= Decimal("5000")
    db.commit()
    payload.expected_total = quote["total_amount"]
    payload.delivery_quote_token = quote["delivery_quote_token"]
    with pytest.raises(HTTPException) as error:
        routes.checkout(payload, Response(), customer, db, "stale-line-prices")
    assert error.value.detail == "DELIVERY_QUOTE_CHANGED"
    assert db.query(Order).count() == 0


@pytest.mark.parametrize("fields", [
    {"discount_type": "PERCENTAGE", "discount_value": "100.01"},
    {"discount_value": "12.345"},
    {"start_unused": True},
    {"starts_at": "2027-01-02T00:00:00+07:00", "ends_at": "2027-01-01T00:00:00+07:00"},
    {"scope": "PLATFORM", "shop_id": 1},
    {"usage_limit": 2, "per_customer_limit": 3},
    {"code": "   "},
])
def test_voucher_rejects_invalid_terms_before_persistence(fields):
    from pydantic import ValidationError

    defaults = {"code": "AUDIT-TERMS", "name": "Điều khoản TEST", "discount_type": "FIXED", "discount_value": "10"}
    with pytest.raises(ValidationError):
        VoucherCreateIn(**(defaults | fields))


def test_admin_voucher_cannot_reference_missing_shop(demo_db):
    db, admin = demo_db["db"], demo_db["users"]["admin"]
    with pytest.raises(HTTPException) as error:
        routes.create_voucher(VoucherCreateIn(code="AUDIT-SHOP", name="Điều khoản TEST",
            discount_type="FIXED", discount_value="10", scope="SHOP", shop_id=123456), user=admin, db=db)
    assert error.value.status_code == 404
    assert db.query(Voucher).count() == 0


def test_commercial_voucher_budget_and_sku_require_explicit_funding():
    from pydantic import ValidationError

    base = {"code": "BUDGET-SKU", "name": "Voucher TEST", "discount_type": "FIXED",
            "discount_value": "5000", "scope": "SHOP", "shop_id": 1}
    terms = VoucherCreateIn(**base, budget_vnd=10000, variant_ids=[3], funded_by="SELLER")
    assert terms.budget_vnd == 10000 and terms.variant_ids == [3]
    with pytest.raises(ValidationError):
        VoucherCreateIn(**base, budget_vnd=10000)
    with pytest.raises(ValidationError):
        VoucherCreateIn(**base, budget_vnd=10000, funded_by="SELLER", variant_ids=[3, 3])


def test_voucher_funding_preserves_each_item_and_the_order_sum():
    from itertools import product
    from decimal import ROUND_HALF_UP
    from app.services.commercial_vouchers import allocate_funding

    for totals, ratio in product(product(range(4), repeat=3), (0, 1, 3333, 5000, 9999, 10000)):
        if not sum(totals):
            continue
        discounts = {index: Decimal(value) for index, value in enumerate(totals)}
        shares = allocate_funding(discounts, ratio)
        assert all(seller >= 0 and platform >= 0 and seller + platform == discounts[key]
                   for key, (seller, platform) in shares.items())
        assert sum(platform for _, platform in shares.values()) == (
            Decimal(sum(totals) * ratio) / 10000).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        assert shares == allocate_funding(dict(reversed(list(discounts.items()))), ratio)


def test_voucher_cannot_reserve_quota_for_a_discount_rounded_to_zero(demo_db):
    db = demo_db["db"]
    voucher = Voucher(code="NO-BENEFIT", name="Điều khoản TEST", discount_type="PERCENTAGE",
                      discount_value=Decimal("0.01"))
    db.add(voucher)
    db.commit()
    with pytest.raises(HTTPException) as error:
        routes._checkout_voucher(db, 1, voucher.code, {1: Decimal("0.01")})
    assert error.value.status_code == 400 and voucher.used_count == 0


def test_voucher_discount_properties_across_decimal_boundaries(demo_db):
    db = demo_db["db"]
    voucher = Voucher(code="PROPERTY-TERMS", name="Điều khoản TEST", discount_type="FIXED",
                      discount_value=Decimal("0.01"))
    db.add(voucher)
    db.commit()
    cent = Decimal("0.01")
    for discount_type, values in (("FIXED", ("0.01", "0.50", "100000")),
                                  ("PERCENTAGE", ("0.01", "12.50", "99.99", "100"))):
        voucher.discount_type = discount_type
        for value in values:
            voucher.discount_value = Decimal(value)
            for subtotal_cents in (1, 2, 3, 25, 49, 50, 51, 99, 100, 101, 1000001):
                subtotal = cent * subtotal_cents
                for cap in (None, Decimal("0.03"), Decimal("1.01")):
                    voucher.max_discount = cap
                    raw = voucher.discount_value
                    if discount_type == "PERCENTAGE":
                        raw *= subtotal / 100
                    if raw < cent / 2:
                        with pytest.raises(HTTPException):
                            routes._voucher_discount(voucher, 1, subtotal, {1}, db)
                    else:
                        discount = routes._voucher_discount(voucher, 1, subtotal, {1}, db)
                        assert cent <= discount <= subtotal and discount % cent == 0
                        assert cap is None or discount <= cap


def test_zero_payable_order_does_not_hold_stock_or_voucher(demo_db, monkeypatch):
    db, customer = demo_db["db"], demo_db["users"]["customer"]
    db.add(CartItem(cart_id=1, product_id=1, variant_id=1, quantity=1))
    voucher = Voucher(code="ZERO-PAYABLE", name="Điều khoản TEST", discount_type="FIXED",
                      discount_value=Decimal("200000"))
    db.add(voucher)
    db.commit()
    monkeypatch.setattr(routes, "quote_parcel_fees", lambda _type, distances: {shop_id: 0 for shop_id in distances})
    payload = CheckoutIn(
        recipient_name="Alice Customer", recipient_phone="0911223344",
        shipping_address="123 Test Street", latitude="10.78", longitude="106.70",
        requested_delivery_date=routes._business_today() + timedelta(days=1), requested_time_slot="10:00-11:00",
        payment_method="COD", voucher_code=voucher.code,
    )
    with pytest.raises(HTTPException) as error:
        routes.checkout(payload, Response(), customer, db, "zero-payable")
    assert error.value.detail == "CHECKOUT_TOTAL_INVALID"
    assert db.query(Order).count() == 0 and db.query(VoucherRedemption).count() == 0
    assert db.get(ProductVariant, 1).stock_quantity == 100 and voucher.used_count == 0


class TestFullDemoAcceptance:
    def test_password_change_and_reset_revoke_other_sessions(self, demo_db, monkeypatch):
        from datetime import datetime, timezone
        from fastapi.testclient import TestClient
        from app.main import app
        from app.database import get_db
        from app.models import EmailOtp

        db, user = demo_db["db"], demo_db["users"]["customer"]
        sessions = sessionmaker(bind=db.get_bind(), autoflush=False)
        def connection():
            with sessions() as session:
                yield session
        monkeypatch.setitem(app.dependency_overrides, get_db, connection)
        email = user.email
        with TestClient(app) as client:
            def headers(token):
                return {"Authorization": "Bearer " + token}
            def login(password):
                response = client.post("/api/v1/auth/login", json={"username": email, "password": password})
                assert response.status_code == 200
                return response.json()["access_token"]
            old = login("password123")
            resp = client.post("/api/v1/auth/change-password", headers=headers(old),
                               json={"current_password": "password123", "new_password": "FixtureChanged42"})
            assert resp.status_code == 200
            changed = resp.json()["access_token"]
            assert client.get("/api/v1/auth/me", headers=headers(old)).status_code == 401
            assert client.get("/api/v1/auth/me", headers=headers(changed)).status_code == 200
            with sessions.begin() as session:
                for code in ("123456", "987654"):
                    session.add(EmailOtp(email=email, purpose="RESET_PASSWORD", code_hash=routes._otp_hash(code),
                                         expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=2)))
            def reset(code):
                return client.post("/api/v1/auth/reset-password", json={
                    "email": email, "code": code, "new_password": "FixtureRecovered42"})
            assert reset("987654").status_code == 200
            assert reset("987654").status_code == reset("123456").status_code == 400
            assert client.get("/api/v1/auth/me", headers=headers(changed)).status_code == 401
            assert client.get("/api/v1/auth/me", headers=headers(login("FixtureRecovered42"))).status_code == 200

    @pytest.mark.parametrize("source", ["VARIANT", "BATCH", "PRE_ORDER"])
    def test_same_variant_options_retain_stock_source_on_cancel(self, demo_db, source):
        db, buyer = demo_db["db"], demo_db["users"]["customer"]
        day = routes._business_today()
        variant = db.get(ProductVariant, 1)
        variant.stock_quantity = 0 if source == "BATCH" else 5
        variant.availability_type = "PRE_ORDER" if source == "PRE_ORDER" else "IN_STOCK"
        option = ProductOption(product_id=1, name="Fixture ribbon", price=5)
        db.add(option)
        if source == "BATCH":
            for index, size in enumerate([1, 5], start=1):
                db.add(InventoryBatch(id=index, variant_id=1, batch_code=str(index), quantity=size,
                                      available_quantity=size, expires_at=day + timedelta(days=index)))
        db.commit()
        for options in ([], [option.id]):
            routes.add_cart(CartItemIn(product_id=1, variant_id=1, quantity=2, option_ids=options), buyer, db)
        body = CheckoutIn(recipient_name="Fixture Buyer", recipient_phone="0900000000", shipping_address="Fixture",
                          shipping_city="Hồ Chí Minh", shipping_district="Quận 1", latitude=10.776, longitude=106.7,
                          requested_delivery_date=day, requested_time_slot="10:00-11:00",
                          payment_method="COD", delivery_type="EXPRESS")
        if source == "VARIANT":
            variant.stock_quantity = 3
            db.commit()
            with pytest.raises(HTTPException) as insufficient:
                routes.checkout(body, Response(), buyer, db, "stock-retry")
            assert insufficient.value.status_code == 409
            assert variant.stock_quantity == 3 and db.query(Order).count() == 0
            assert db.get(AvailabilityCalendar, 1).reserved_quantity == 0
            variant.stock_quantity = 5
            db.commit()
        order = routes.checkout(body, Response(), buyer, db, "stock-retry")
        items = sorted(order.items, key=lambda row: row.id)
        assert len(items) == 2 and all(item.inventory_reservation["source"] == source for item in items)
        assert db.get(AvailabilityCalendar, 1).reserved_quantity == 4
        if source == "BATCH":
            assert sorted(sum((item.inventory_reservation["lots"] for item in items), []),
                          key=lambda row: (row["batch_id"], row["quantity"])) == [
                {"batch_id": 1, "quantity": 1}, {"batch_id": 2, "quantity": 1}, {"batch_id": 2, "quantity": 2}]
            first = db.get(InventoryBatch, 1)
            # Exercise an expired lot under either host or Vietnam date.
            first.expires_at = min(date.today(), day) - timedelta(days=1)
            db.commit()
        elif source == "VARIANT":
            assert variant.stock_quantity == 1
            # A later receipt into a new lot cannot change this order's source.
            db.add(InventoryBatch(variant_id=1, batch_code="later", quantity=7, available_quantity=7,
                                  expires_at=day + timedelta(days=1)))
            db.commit()
        routes.cancel_order(order.id, buyer, db)
        assert all(item.inventory_reservation["released"] for item in items)
        assert db.get(AvailabilityCalendar, 1).reserved_quantity == 0
        if source == "BATCH":
            assert first.wasted_quantity == 1 and first.available_quantity == 0
            assert db.get(InventoryBatch, 2).available_quantity == 5 and variant.stock_quantity == 0
        else:
            assert variant.stock_quantity == 5

    @pytest.mark.parametrize("last_actor", ["customer", "other_shop"])
    def test_two_shop_cancellation_refunds_goods_and_carrier_charge_once(self, demo_db, monkeypatch, last_actor):
        from app.services.road_distance_service import get_road_distance_km

        db, actors = demo_db["db"], demo_db["users"]
        monkeypatch.setattr(routes.settings, "app_env", "demo")
        monkeypatch.setattr(routes.settings, "road_distance_provider", "simulated_demo")
        monkeypatch.setattr(routes, "get_road_distance_km", get_road_distance_km)
        day = routes._business_today()
        other = User(email="other.shop@example.com", password_hash="unused", full_name="Shop Fixture", role="SELLER")
        db.add(other)
        db.flush()
        operator = Seller(user_id=other.id, business_name="Second Fixture")
        db.add(operator)
        db.flush()
        shop = Shop(seller_id=operator.id, name="Second Fixture", city="Hồ Chí Minh", district="Quận 1",
                    latitude=10.774, longitude=106.704, opening_time="07:00", closing_time="21:00",
                    delivery_fee=99999, express_fee=99999, express_enabled=True)
        db.add(shop)
        db.flush()
        item = Product(shop_id=shop.id, name="Second bouquet", base_price=200000, status="ACTIVE")
        db.add(item)
        db.flush()
        variant = ProductVariant(product_id=item.id, name="Second variant", price=200000, stock_quantity=10)
        voucher = Voucher(code="ROUND-CENT", name="Fixture", discount_type="FIXED", discount_value=Decimal("1.01"))
        db.add_all([variant, voucher, DeliverySlot(shop_id=shop.id, time_slot="10:00-11:00", is_active=True),
                    DeliveryZone(shop_id=shop.id, zone_name="Fixture", radius_km=10)])
        db.commit()
        buyer = actors["customer"]
        routes.topup_my_wallet(WalletTopupIn(amount=1000000), buyer, db)
        for product_id, variant_id in ((1, 1), (item.id, variant.id)):
            routes.add_cart(CartItemIn(product_id=product_id, variant_id=variant_id, quantity=1), buyer, db)
        preview = routes.validate_voucher(voucher.code, user=buyer, db=db, delivery_type="EXPRESS",
                                          delivery_date=day, time_slot="10:00-11:00", latitude=Decimal("10.776"),
                                          longitude=Decimal("106.7"), shipping_city="Hồ Chí Minh")
        assert preview["total"] == Decimal("429998.99") and voucher.used_count == 0
        with pytest.raises(HTTPException) as missing_tariff:
            routes.validate_voucher(voucher.code, user=buyer, db=db)
        assert missing_tariff.value.status_code == 503
        checkout = CheckoutIn(
            recipient_name="Fixture Buyer", recipient_phone="0900000000", shipping_address="Synthetic address",
            shipping_city="Hồ Chí Minh", shipping_district="Quận 1", latitude=10.776, longitude=106.7,
            requested_delivery_date=day, requested_time_slot="10:00-11:00", payment_method="WALLET",
            delivery_type="EXPRESS", voucher_code=voucher.code,
        )
        with monkeypatch.context() as pilot:
            pilot.setattr(routes, 'payos_checkout_available', lambda *_: True)
            with pytest.raises(HTTPException, match='PAYOS_SINGLE_SHOP_PILOT') as payos_refused:
                routes.checkout(checkout.model_copy(update={'payment_method': 'PAYOS'}),
                                Response(), buyer, db, 'two-shop-payos')
            assert payos_refused.value.status_code == 409
        db.rollback()
        assert db.query(Order).count() == 0 and db.query(CartItem).count() == 2
        assert voucher.used_count == 0
        order = routes.checkout(checkout, Response(), buyer, db, "two-shop")
        first, second = sorted(order.seller_orders, key=lambda row: row.shop_id)
        assert first.subtotal + second.subtotal == Decimal("399998.99")
        assert first.delivery.delivery_fee == second.delivery.delivery_fee == 15000
        assert order.payment.amount == preview["total"]
        assert first.seller_payout == first.subtotal - first.commission_amount
        with pytest.raises(HTTPException) as denied:
            routes.cancel_seller_order_delivery(second.id, actors["seller"], db)
        assert denied.value.status_code in {403, 404}
        db.rollback()
        routes.update_seller_order(first.id, "CANCELLED", actors["seller"], db)
        expected = first.subtotal + 15000
        assert order.payment.status == order.payment_status == "PARTIALLY_REFUNDED"
        assert db.query(WalletTransaction).filter_by(tx_type="REFUND").one().amount == expected
        with pytest.raises(HTTPException) as repeated:
            routes.cancel_seller_order_delivery(first.id, actors["seller"], db)
        assert repeated.value.status_code == 409
        db.rollback()
        if last_actor == "customer":
            routes.cancel_order(order.id, buyer, db)
        else:
            routes.cancel_seller_order_delivery(second.id, other, db)
        assert order.status == "CANCELLED" and order.payment_status == order.payment.status == "REFUNDED"
        assert db.query(Wallet).filter_by(user_id=buyer.id).one().balance == 1000000
        refunds = db.query(WalletTransaction).filter_by(tx_type="REFUND").all()
        assert len(refunds) == 2 and sum(row.amount for row in refunds) == order.payment.amount
        assert db.get(ProductVariant, 1).stock_quantity == 100 and variant.stock_quantity == 10
        assert db.query(VoucherRedemption).count() == 0 and voucher.used_count == 0

    def test_customer_commerce_through_asgi(self, demo_db, monkeypatch):
        """Walk the demo API with real JSON, auth, isolated sessions and the demo tariff."""
        from app.database import get_db
        from app.main import app
        from app.services.road_distance_service import get_road_distance_km

        sessions = sessionmaker(bind=demo_db["db"].get_bind(), autoflush=False)

        def disposable_session():
            with sessions() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_db, disposable_session)
        monkeypatch.setattr(routes.settings, "app_env", "demo")
        monkeypatch.setattr(routes.settings, "demo_otp_sink_enabled", True)
        monkeypatch.setattr(routes.settings, "road_distance_provider", "simulated_demo")
        monkeypatch.setattr(routes, "get_road_distance_km", get_road_distance_km)
        account = {"email": "commerce.fixture@example.com", "password": secrets.token_urlsafe(24)}
        transport = httpx2.ASGITransport(app=app, client=("127.0.0.1", 12345))

        async def journey():
            async with httpx2.AsyncClient(transport=transport, base_url="http://fixture/api/v1/") as client:
                assert (await client.get("cart")).status_code == 401
                response = await client.post("auth/register", json={**account, "full_name": "Commerce Fixture"})
                assert response.status_code == 202
                lookup = await client.post("auth/demo/otp", json={"email": account["email"]})
                assert lookup.status_code == 200
                verified = await client.post("auth/verify-email", json={"email": account["email"], "code": lookup.json()["code"]})
                assert verified.status_code == 200
                login = await client.post("auth/login", json={"username": account["email"], "password": account["password"]})
                assert login.status_code == 200
                client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
                assert (await client.get("auth/me")).json()["role"] == "CUSTOMER"
                assert (await client.get("admin/summary")).status_code == 403
                assert (await client.get("products", params={"q": "Roses"})).json()[0]["id"] == 1
                assert (await client.post("wishlist/1")).status_code == 201
                assert (await client.get("wishlist")).json()["product_ids"] == [1]
                conversation = await client.post("conversations", json={"shop_id": 1})
                assert conversation.status_code == 201
                cid = conversation.json()["id"]
                message = await client.post(f"conversations/{cid}/messages", json={"content": "Bó hoa này có hoa hồng không?"})
                assert message.status_code == 201
                assert len((await client.get(f"conversations/{cid}/messages")).json()) == 1
                funding = {"amount": 1000000, "idempotency_key": "commerce-deposit"}
                first = await client.post("wallet/topup", json=funding)
                replay = await client.post("wallet/topup", json=funding)
                assert first.status_code == replay.status_code == 200
                assert first.json()["id"] == replay.json()["id"]
                assert (await client.post("cart/items", json={"product_id": 1, "variant_id": 1, "quantity": 2})).status_code == 200
                assert Decimal(str((await client.get("cart")).json()["total"])) == 400000
                body = {
                    "recipient_name": "Commerce Fixture", "recipient_phone": "0900000000",
                    "shipping_address": "Synthetic address", "shipping_city": "Hồ Chí Minh", "shipping_district": "Quận 1",
                    "latitude": 10.776, "longitude": 106.7, "requested_delivery_date": routes._business_today().isoformat(),
                    "requested_time_slot": "10:00-11:00", "payment_method": "WALLET", "delivery_type": "EXPRESS",
                }
                headers = {"Idempotency-Key": "commerce-checkout"}
                placed = await client.post("orders/checkout", json=body, headers=headers)
                assert placed.status_code == 201
                order = placed.json()
                assert order["payment_status"] == "PAID" and Decimal(str(order["total_amount"])) == 415000
                again = await client.post("orders/checkout", json=body, headers=headers)
                assert again.status_code == 200 and again.json()["id"] == order["id"]
                changed = await client.post("orders/checkout", json={**body, "delivery_note": "changed"}, headers=headers)
                assert changed.status_code == 409
                oid = order["id"]
                assert len((await client.get(f"orders/{oid}/delivery")).json()["deliveries"]) == 1
                assert (await client.get("cart")).json()["items"] == []
                assert (await client.post(f"orders/{oid}/cancel")).json()["payment_status"] == "REFUNDED"
                assert (await client.post(f"orders/{oid}/cancel")).status_code == 409
                ledger = (await client.get("wallet/transactions")).json()
                assert sorted(row["tx_type"] for row in ledger) == ["PAYMENT", "REFUND", "TOPUP"]
                assert Decimal(str((await client.get("wallet/me")).json()["balance"])) == 1000000
                return cid

        cid = asyncio.run(journey())
        with sessions() as session:
            assert session.query(Order).count() == 1
            assert session.get(ProductVariant, 1).stock_quantity == 100
            assert session.get(AvailabilityCalendar, 1).reserved_quantity == 0
            for role in ("admin", "driver"):
                actor = session.get(User, demo_db["users"][role].id)
                for read in (lambda: routes.conversations(actor, session), lambda: routes._conversation_access(cid, actor, session)):
                    with pytest.raises(HTTPException) as denied:
                        read()
                    assert denied.value.status_code == 403

    def test_customer_journey_wallet_checkout_and_refund(self, demo_db):
        """Customer views wallet, tops up, orders with WALLET payment, and cancels for refund."""
        db = demo_db["db"]
        cust = demo_db["users"]["customer"]
        today = routes._business_today()

        # 1. Initial wallet should be 0 VND
        w = routes.get_my_wallet(user=cust, db=db)
        assert w.balance == Decimal("0.00")

        # 2. Top-up wallet with 1,000,000 VND
        topup_payload = WalletTopupIn(amount=Decimal("1000000"), description="Nạp tiền Demo", idempotency_key="DEMO-TOPUP-1")
        topup_res = routes.topup_my_wallet(payload=topup_payload, user=cust, db=db)
        assert topup_res.balance_after == Decimal("1000000.00")

        # Verify wallet balance
        w_after = routes.get_my_wallet(user=cust, db=db)
        assert w_after.balance == Decimal("1000000.00")

        # 3. Add item to cart
        cart_payload = CartItemIn(product_id=1, variant_id=1, quantity=1)
        routes.add_cart(payload=cart_payload, user=cust, db=db)

        # 4. Checkout using WALLET and EXPRESS delivery
        checkout_payload = CheckoutIn(
            recipient_name="Alice Customer",
            recipient_phone="0901234567",
            shipping_address="123 Le Loi, Ben Nghe, Q1",
            shipping_city="Hồ Chí Minh",
            shipping_district="Quận 1",
            latitude=Decimal("10.7760"),
            longitude=Decimal("106.7000"),
            requested_delivery_date=today,
            requested_time_slot="10:00-11:00",
            payment_method="WALLET",
            delivery_type="EXPRESS",
        )
        order = routes.checkout(payload=checkout_payload, response=Response(), user=cust, db=db, idempotency_key="CHECKOUT-KEY-1")
        assert order.status == "CONFIRMED"
        assert order.payment_status == "PAID"
        total_spent = order.total_amount

        # 5. Verify wallet balance debited
        w_post_order = routes.get_my_wallet(user=cust, db=db)
        assert w_post_order.balance == Decimal("1000000.00") - total_spent

        # 6. Delivery tracking for customer
        deliveries_data = routes.get_order_deliveries(order_id=order.id, user=cust, db=db)
        assert deliveries_data["delivery_type"] == "EXPRESS"
        assert len(deliveries_data["deliveries"]) >= 1

        # 7. Customer cancels order -> automatic refund to wallet
        cancelled_order = routes.cancel_order(order_id=order.id, user=cust, db=db)
        assert cancelled_order.status == "CANCELLED"
        assert cancelled_order.payment_status == "REFUNDED"

        # 8. Verify wallet balance fully restored to 1,000,000 VND
        w_refunded = routes.get_my_wallet(user=cust, db=db)
        assert w_refunded.balance == Decimal("1000000.00")

        # 9. View wallet transaction history
        txs = routes.get_wallet_transactions(user=cust, db=db)
        assert len(txs) == 3
        types = [t.tx_type for t in txs]
        assert "TOPUP" in types
        assert "PAYMENT" in types
        assert "REFUND" in types

    def test_seller_journey_orders_and_zones(self, demo_db):
        """Seller views incoming shop orders and manages delivery zones."""
        db = demo_db["db"]
        seller_user = demo_db["users"]["seller"]

        # 1. View seller orders
        orders = routes.seller_orders(user=seller_user, db=db)
        assert isinstance(orders, list)

        # 2. View shop delivery zones
        zones = routes.seller_delivery_zones(user=seller_user, db=db)
        assert len(zones) >= 1

        # 3. Create a new delivery zone
        new_zone = routes.create_seller_delivery_zone(
            payload=DeliveryZoneIn(zone_name="District 3 Fast", radius_km=Decimal("6.5"), pricing_modifier=Decimal("1.0")),
            user=seller_user,
            db=db,
        )
        assert new_zone.zone_name == "District 3 Fast"
        assert new_zone.radius_km == Decimal("6.5")

        # 4. List now contains both zones
        updated_zones = routes.seller_delivery_zones(user=seller_user, db=db)
        assert len(updated_zones) == 2

    def test_driver_journey_status_and_jobs(self, demo_db):
        """Driver views jobs and toggles online/offline availability."""
        db = demo_db["db"]
        driver_user = demo_db["users"]["driver"]

        # 1. View assigned jobs
        jobs = routes.driver_jobs(user=driver_user, db=db)
        assert isinstance(jobs, list)

        # 2. Toggle status to BUSY / OFFLINE
        updated = routes.driver_update_status(
            payload=DriverStatusIn(status="OFFLINE"),
            user=driver_user,
            db=db,
        )
        assert updated["status"] == "OFFLINE"

        # 3. Toggle back to AVAILABLE
        updated_back = routes.driver_update_status(
            payload=DriverStatusIn(status="AVAILABLE"),
            user=driver_user,
            db=db,
        )
        assert updated_back["status"] == "AVAILABLE"

    def test_admin_journey_full_control_panel(self, demo_db):
        """Admin accesses overview metrics, delivery jobs, driver assignments, and wallet audits."""
        db = demo_db["db"]
        admin = demo_db["users"]["admin"]
        cust = demo_db["users"]["customer"]

        # 1. Summary overview
        summary = routes.admin_summary(user=admin, db=db)
        assert "total_orders" in summary
        assert "total_users" in summary

        # 2. Create an order with delivery job
        topup_payload = WalletTopupIn(amount=Decimal("500000"), description="Admin test topup", idempotency_key="ADM-TOPUP-1")
        routes.topup_my_wallet(payload=topup_payload, user=cust, db=db)
        routes.add_cart(payload=CartItemIn(product_id=1, variant_id=1, quantity=1), user=cust, db=db)
        order = routes.checkout(
            payload=CheckoutIn(
                recipient_name="Customer One",
                recipient_phone="0901234567",
                shipping_address="456 Nguyen Hue, Q1",
                shipping_city="Hồ Chí Minh",
                shipping_district="Quận 1",
                latitude=Decimal("10.7740"),
                longitude=Decimal("106.7030"),
                requested_delivery_date=routes._business_today(),
                requested_time_slot="10:00-11:00",
                payment_method="WALLET",
                delivery_type="EXPRESS",
            ),
            response=Response(),
            user=cust,
            db=db,
            idempotency_key="ADM-CHK-1",
        )

        # 3. Admin lists delivery jobs
        jobs = routes.admin_list_delivery_jobs(user=admin, db=db)
        assert len(jobs) >= 1
        job_id = jobs[0]["id"]

        # 4. Admin assigns driver 1 to job
        assigned = routes.admin_assign_driver(
            job_id=job_id,
            payload=AdminAssignDriverIn(driver_id=1),
            user=admin,
            db=db,
        )
        assert assigned["status"] == "DRIVER_ASSIGNED"
        assert assigned["driver_id"] == 1

        # 5. Admin status route cannot bypass the Driver evidence workflow.
        for target in ("PICKED_UP", "DELIVERED"):
            with pytest.raises(HTTPException) as blocked:
                routes.admin_update_job_status(
                    job_id=job_id,
                    payload=AdminJobStatusIn(status=target, reason="Test must not bypass Driver evidence"),
                    user=admin,
                    db=db,
                )
            assert blocked.value.status_code == 409
        assert db.get(DeliveryJob, job_id).status == "DRIVER_ASSIGNED"

        # 6. Admin audits wallets & transactions
        wallets = routes.admin_list_wallets(user=admin, db=db)
        assert len(wallets) >= 1
        assert any(w.user_id == cust.id for w in wallets)

        txs = routes.admin_list_wallet_transactions(user=admin, db=db)
        assert len(txs) >= 2

        # 7. Admin lists users, shops, orders
        users = routes.admin_list_users(user=admin, db=db)
        assert len(users) >= 4

        shops = routes.admin_list_shops(user=admin, db=db)
        assert len(shops) >= 1

        orders = routes.admin_list_orders(user=admin, db=db)
        assert len(orders) >= 1

    @pytest.mark.parametrize(('method', 'status_code', 'detail'), [
        ('QR_BANKING', 503, 'PAYMENT_PROVIDER_UNAVAILABLE'),
        ('PAYOS', 503, 'PAYMENT_PROVIDER_UNAVAILABLE'),
        ('MOMO', 400, 'UNSUPPORTED_PAYMENT_METHOD'),
        ('VNPAY', 400, 'UNSUPPORTED_PAYMENT_METHOD'),
    ])
    def test_unconfigured_payment_rejects_before_inventory_or_route(self, demo_db, monkeypatch, method, status_code, detail):
        db, buyer = demo_db["db"], demo_db["users"]["customer"]
        routes.add_cart(CartItemIn(product_id=1, variant_id=1, quantity=1), buyer, db)
        order_count = db.query(Order).count()
        stock = db.get(ProductVariant, 1).stock_quantity
        monkeypatch.setattr(routes.settings, "road_distance_provider", "vietmap")
        monkeypatch.setattr(routes, "_road_distance_provider", lambda: pytest.fail("Unexpected routing call"))
        payload = CheckoutIn(recipient_name="Fixture buyer", recipient_phone="0900000000",
                             shipping_address="Synthetic address", requested_delivery_date=routes._business_today(),
                             requested_time_slot="10:00-11:00", payment_method=method)
        with pytest.raises(HTTPException, match=detail) as error:
            routes.checkout(payload, Response(), buyer, db, "missing-provider")
        assert error.value.status_code == status_code
        assert db.get(ProductVariant, 1).stock_quantity == stock
        assert db.query(Order).count() == order_count
        assert db.query(CartItem).count() == 1

    def test_historical_external_payment_uses_reconciliation_instructions(self):
        from app.models import Payment

        payment = Payment(method="QR_BANKING", status="PENDING", transaction_code="historical-reference")
        assert payment.payment_reference == "historical-reference"
        assert payment.instructions == "Giao dịch đang chờ đối soát. Liên hệ hỗ trợ nếu bạn đã chuyển tiền."
        payment.status = "PAID"
        assert payment.instructions is None

    def test_payos_checkout_reserves_once_without_delivery_job_or_wallet_write(self, demo_db, monkeypatch):
        db, buyer = demo_db["db"], demo_db["users"]["customer"]
        monkeypatch.setattr(routes, 'payos_checkout_available', lambda *_: True)
        routes.add_cart(CartItemIn(product_id=1, variant_id=1, quantity=1), buyer, db)
        stock = db.get(ProductVariant, 1).stock_quantity
        wallet_entries = db.query(WalletTransaction).count()
        payload = CheckoutIn(recipient_name='Fixture', recipient_phone='0901234567',
                             shipping_address='Fixture address', shipping_city='Hồ Chí Minh',
                             shipping_district='Quận 1', latitude=Decimal('10.7760'), longitude=Decimal('106.7000'),
                             requested_delivery_date=routes._business_today() + timedelta(days=1), requested_time_slot='10:00-11:00',
                             payment_method='PAYOS', delivery_type='EXPRESS')
        order = routes.checkout(payload, Response(), buyer, db, 'payos-checkout-key')
        repeated = routes.checkout(payload, Response(), buyer, db, 'payos-checkout-key')
        assert order.id == repeated.id and db.query(Order).count() == 1
        assert order.status == 'PENDING_PAYMENT' and order.payment.method == 'PAYOS'
        assert order.seller_orders[0].delivery.job is None
        assert db.get(ProductVariant, 1).stock_quantity == stock - 1
        assert db.query(WalletTransaction).count() == wallet_entries

    def test_configured_routing_quote_is_recomputed_before_committing_checkout(self, demo_db, monkeypatch):
        from datetime import datetime, timedelta, timezone
        from app.schemas import CustomerAddressIn
        from app.services.driver_service import begin_driver_search, process_live_dispatch
        from app.services.road_distance_service import MotorcycleRoute, RoadDistanceError
        from app.services.routing_location_service import approval_revision, location_fingerprint, review_location
        from app.models import CustomerAddress, DeliveryEvent, DeliveryJob, DeliveryPhoto, DispatchRouteClaim, DriverProfile, Shop
        from app.schemas import AdminJobStatusIn

        db, buyer = demo_db["db"], demo_db["users"]["customer"]

        class RouteFixture:
            distance = Decimal(2000)
            calls = 0
            unavailable = False

            def route(self, *coordinates, departure_at=None):
                assert not db.in_transaction()
                self.calls += 1
                if self.unavailable:
                    raise RoadDistanceError("ROUTE_NOT_FOUND")
                return MotorcycleRoute(coordinates[:2], coordinates[2:], self.distance,
                                       Decimal(780), "VIETMAP", datetime.now(timezone.utc))

        provider = RouteFixture()
        monkeypatch.setattr(routes.settings, "road_distance_provider", "vietmap")
        monkeypatch.setattr(routes, "_road_distance_provider", lambda: provider)
        routes.add_cart(CartItemIn(product_id=1, variant_id=1, quantity=1), buyer, db)
        address = CustomerAddress(customer_id=buyer.id, recipient_name="Fixture Buyer",
                                  recipient_phone="0900000000", address="Synthetic address",
                                  city="Hồ Chí Minh", latitude=Decimal("10.776"), longitude=Decimal("106.7"))
        db.add(address)
        db.commit()
        base = dict(address_id=address.id)
        shop = db.get(Shop, 1)
        shop.address = "Synthetic pickup address"
        db.commit()
        day = routes._business_today() + timedelta(days=1)
        slot = "10:00-11:00"
        unverified = routes.delivery_quote(delivery_type="EXPRESS", delivery_date=day, time_slot=slot,
                                          user=buyer, db=db, **base)
        assert unverified["reason"] == "DESTINATION_UNVERIFIED"
        assert unverified["fee"] is None and provider.calls == 0
        operator = demo_db["users"]["admin"]
        with pytest.raises(HTTPException) as denied:
            review_location(db, buyer, "shop", shop.id,
                            confirmation=(location_fingerprint("shop", shop), "fixture review"))
        assert denied.value.status_code == 403
        for kind, location in (("shop", shop), ("customer-address", address)):
            review_location(db, operator, kind, location.id,
                            confirmation=(location_fingerprint(kind, location), "fixture review"))
        order_count = db.query(Order).count()
        quote = routes.delivery_quote(delivery_type="EXPRESS", delivery_date=day, time_slot=slot, user=buyer, db=db, **base)
        assert quote["eligible"] and quote["estimated_minutes"] == 13
        payload = CheckoutIn(recipient_name="Fixture Buyer", recipient_phone="0900000000",
                             shipping_address="Synthetic address", requested_delivery_date=day,
                             requested_time_slot=slot, payment_method="COD", delivery_type="EXPRESS",
                             delivery_quote_token=quote["delivery_quote_token"],
                             expected_total=Decimal("215000"), **base)
        fields = CustomerAddressIn.model_validate(address, from_attributes=True).model_dump()
        edit = CustomerAddressIn(**{**fields, "address": "Changed address at the same coordinates"})
        routes.update_customer_address(address.id, edit, buyer, db)
        with pytest.raises(HTTPException, match="DESTINATION_UNVERIFIED"):
            routes.checkout(payload, Response(), buyer, db, "signed-quote")
        db.rollback()
        routes.update_customer_address(address.id, CustomerAddressIn(**fields), buyer, db)
        assert approval_revision(db, "customer-address", address) is None
        review_location(db, operator, "customer-address", address.id,
                        confirmation=(location_fingerprint("customer-address", address), "new fixture review"))
        with pytest.raises(HTTPException, match="DELIVERY_QUOTE_CHANGED"):
            routes.checkout(payload, Response(), buyer, db, "signed-quote")
        db.rollback()
        quote = routes.delivery_quote(delivery_type="EXPRESS", delivery_date=day, time_slot=slot, user=buyer, db=db, **base)
        payload.delivery_quote_token = quote["delivery_quote_token"]
        provider.distance = Decimal(4000)
        with pytest.raises(HTTPException, match="DELIVERY_QUOTE_CHANGED") as changed:
            routes.checkout(payload, Response(), buyer, db, "signed-quote")
        assert changed.value.status_code == 409
        db.rollback()
        assert db.query(Order).count() == order_count
        assert db.query(CartItem).count() == 1
        provider.distance = Decimal(2000)
        payload.expected_total = 1
        with pytest.raises(HTTPException, match="CHECKOUT_TOTAL_CHANGED"):
            routes.checkout(payload, Response(), buyer, db, "signed-quote")
        db.rollback()
        payload.expected_total = Decimal("215000")
        order = routes.checkout(payload, Response(), buyer, db, "signed-quote")
        assert (order.delivery_fee, order.delivery_eta_min) == (quote["fee"], 13)
        assert order.seller_orders[0].delivery.eta_min == 13
        with pytest.raises(HTTPException, match="Cart is empty"):
            routes.checkout(payload, Response(), buyer, db, "different-attempt")
        db.rollback()
        assert db.query(Order).count() == order_count + 1
        routes.add_cart(CartItemIn(product_id=1, variant_id=1, quantity=1), buyer, db)
        with pytest.raises(HTTPException, match="DELIVERY_QUOTE_CHANGED"):
            routes.checkout(payload, Response(), buyer, db, "recreated-cart")
        db.rollback()
        assert db.query(Order).count() == order_count + 1

        job = db.query(DeliveryJob).filter_by(delivery_id=order.seller_orders[0].delivery.id).one()
        driver = db.get(DriverProfile, 1)
        driver.current_lat, driver.current_lng = Decimal("10.77"), Decimal("106.70")
        assert begin_driver_search(db, job, operator.id, provider) is None
        db.commit()
        job_id = job.id
        provider.unavailable = True
        assert process_live_dispatch(db, provider) is None
        calls = provider.calls
        assert process_live_dispatch(db, provider) is None
        assert provider.calls == calls
        provider.unavailable = False
        db.get(DispatchRouteClaim, job_id).retry_after = datetime(2000, 1, 1)
        # Evidence from a previous assignment precedes the new assignment event.
        old_upload_time = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)
        for _ in range(2):
            photo = DeliveryPhoto(delivery_job_id=job.id, driver_id=driver.id, file_path="fixture-old-pickup.png",
                                  original_filename="fixture-old-pickup.png", content_type="image/png",
                                  file_size_bytes=1, uploaded_at=old_upload_time)
            db.add(photo)
            db.flush()
            db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type="PHOTO_UPLOADED",
                                 to_status="ARRIVED_AT_SHOP", metadata_json={"phase": "PICKUP", "photo_id": photo.id}))
        db.commit()
        assert process_live_dispatch(db, provider) == job_id
        assert job.route_eta_minutes == 26 + routes.settings.delivery_preparation_minutes
        job.status = "ARRIVED_AT_SHOP"
        db.commit()
        with pytest.raises(HTTPException, match="ảnh pickup hợp lệ") as old_photos:
            routes.admin_update_job_status(job.id, AdminJobStatusIn(status="PICKED_UP", reason="fixture reason"), operator, db)
        assert old_photos.value.status_code == 422
        db.rollback()
        review_location(db, operator, "shop", shop.id, revoke=True)
        with pytest.raises(HTTPException, match="Địa chỉ lấy hàng cần được vận hành xác minh lại"):
            routes.driver_picked_up(job.id, demo_db["users"]["driver"], db)
        with pytest.raises(HTTPException, match="xác minh điểm lấy hàng"):
            routes.admin_update_job_status(job.id, AdminJobStatusIn(status="PICKED_UP", reason="fixture reason"), operator, db)
        db.rollback()
        assert job.status == "ARRIVED_AT_SHOP"
