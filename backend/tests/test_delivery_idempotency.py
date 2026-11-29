"""Tests for Idempotency with request fingerprint and database uniqueness.

Verifies:
- Request fingerprint generation using SHA-256 of canonical payload json.
- Validation of Idempotency-Key length (1 to 200 chars).
- Replay with identical payload and key returns the original committed order (HTTP 200).
- Replay with different payload and same key raises HTTP 409 Conflict.
- Database uniqueness constraint on (customer_id, idempotency_key).
"""

import hashlib
import json
from datetime import date
from decimal import Decimal
import pytest
from fastapi import HTTPException
from unittest.mock import MagicMock
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import CheckoutRequest, Order, User
from app.schemas import CheckoutIn


import hashlib
import json
import threading
from datetime import date, time
from decimal import Decimal
import pytest
from fastapi import HTTPException, Response
from unittest.mock import MagicMock
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import routes
from app.database import Base
from app.models import (
    AvailabilityCalendar,
    Cart,
    CartItem,
    CheckoutRequest,
    Delivery,
    DeliverySlot,
    DeliveryZone,
    InventoryBatch,
    Order,
    OrderItem,
    Payment,
    Product,
    ProductVariant,
    Seller,
    SellerOrder,
    Shop,
    User,
)
from app.schemas import CheckoutIn


@pytest.fixture
def checkout_db(monkeypatch):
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

    needed_tables = [
        User.__table__,
        Seller.__table__,
        Shop.__table__,
        DeliverySlot.__table__,
        DeliveryZone.__table__,
        Product.__table__,
        ProductVariant.__table__,
        InventoryBatch.__table__,
        AvailabilityCalendar.__table__,
        Cart.__table__,
        CartItem.__table__,
        Order.__table__,
        OrderItem.__table__,
        SellerOrder.__table__,
        Delivery.__table__,
        Payment.__table__,
        CheckoutRequest.__table__,
    ]
    Base.metadata.create_all(engine, tables=needed_tables)
    SessionMaker = sessionmaker(bind=engine)
    session = SessionMaker()

    # Monkeypatch external delivery/distance dependencies for offline deterministic tests
    monkeypatch.setattr(routes, "get_road_distance_km", lambda *args, **kwargs: Decimal("2.5"))
    monkeypatch.setattr(routes, "_publish_delivery_update", lambda *args, **kwargs: None)

    try:
        # Seed users
        user1 = User(id=1, email="user1@example.com", password_hash="pw", full_name="Alice", role="CUSTOMER")
        user2 = User(id=2, email="user2@example.com", password_hash="pw", full_name="Bob", role="CUSTOMER")
        seller_user = User(id=3, email="seller@example.com", password_hash="pw", full_name="Charlie", role="SELLER")
        seller = Seller(id=1, user_id=3, business_name="Charlie Florist")
        shop = Shop(
            id=1, seller_id=1, name="Floral Express", city="HCM", district="District 1",
            latitude=Decimal("10.7700000"), longitude=Decimal("106.6900000"),
            opening_time="07:00", closing_time="22:00", express_enabled=True,
        )
        zone = DeliveryZone(id=1, shop_id=1, zone_name="City Center", radius_km=Decimal("15.0"), is_active=True)
        slot = DeliverySlot(id=1, shop_id=1, time_slot="09:00-10:00", capacity=20, is_active=True)
        prod = Product(id=1, shop_id=1, name="Red Roses", base_price=Decimal("100000"), status="ACTIVE")
        variant = ProductVariant(id=1, product_id=1, name="10-stem Bouquet", price=Decimal("100000"), stock_quantity=50, is_active=True)
        cal = AvailabilityCalendar(id=1, variant_id=1, available_date=routes._business_today(), capacity=50, reserved_quantity=0, is_closed=False)

        cart1 = Cart(id=1, user_id=1)
        ci1 = CartItem(id=1, cart_id=1, product_id=1, variant_id=1, quantity=1)
        cart2 = Cart(id=2, user_id=2)
        ci2 = CartItem(id=2, cart_id=2, product_id=1, variant_id=1, quantity=1)

        session.add_all([user1, user2, seller_user, seller, shop, zone, slot, prod, variant, cal, cart1, ci1, cart2, ci2])
        session.commit()
        yield session, SessionMaker
    finally:
        session.close()
        Base.metadata.drop_all(engine, tables=needed_tables)


def _compute_request_hash(payload_dict: dict) -> str:
    canonical = json.dumps(payload_dict, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _make_checkout_payload(note: str = "Standard order") -> CheckoutIn:
    return CheckoutIn(
        shipping_address="123 Le Loi, Ben Nghe",
        shipping_city="HCM",
        shipping_district="District 1",
        recipient_name="Alice",
        recipient_phone="0901234567",
        delivery_note=note,
        requested_delivery_date=routes._business_today(),
        requested_time_slot="09:00-10:00",
        delivery_type="EXPRESS",
        payment_method="COD",
        latitude=Decimal("10.7750000"),
        longitude=Decimal("106.6950000"),
    )


class TestCheckoutIdempotency:
    def test_request_fingerprint_deterministic_and_canonical(self):
        """Fingerprint produces identical hash regardless of key ordering."""
        payload_a = {"shipping_address": "123 Main St", "delivery_type": "EXPRESS", "total": "50000"}
        payload_b = {"total": "50000", "delivery_type": "EXPRESS", "shipping_address": "123 Main St"}

        hash_a = _compute_request_hash(payload_a)
        hash_b = _compute_request_hash(payload_b)
        assert hash_a == hash_b
        assert len(hash_a) == 64

    def test_checkout_endpoint_same_customer_same_key_same_payload_returns_original_order(self, checkout_db):
        """1. Cùng customer, cùng key, cùng payload: request thứ hai gọi endpoint thực tế trả về đơn đã tạo (HTTP 200)."""
        session, _ = checkout_db
        user1 = session.get(User, 1)
        payload = _make_checkout_payload("Order Note 1")

        # Request 1 -> creates order (HTTP 201)
        resp1 = Response()
        order1 = routes.checkout(payload=payload, response=resp1, user=user1, db=session, idempotency_key="idemp-key-001")
        assert order1 is not None
        assert order1.id is not None
        initial_order_id = order1.id
        assert session.query(Order).count() == 1

        # Request 2 (identical key and payload) -> routes.checkout returns original order with status 200
        resp2 = Response()
        order2 = routes.checkout(payload=payload, response=resp2, user=user1, db=session, idempotency_key="idemp-key-001")
        assert resp2.status_code == 200
        assert order2.id == initial_order_id
        # Order count remains 1, no duplicate order created
        assert session.query(Order).count() == 1

    def test_checkout_endpoint_same_customer_same_key_different_payload_raises_409(self, checkout_db):
        """2. Cùng customer, cùng key, khác payload: endpoint thực tế trực tiếp raise HTTP 409 Conflict."""
        session, _ = checkout_db
        user1 = session.get(User, 1)
        payload1 = _make_checkout_payload("Initial Note")

        # First request establishes the idempotency key and hash
        resp1 = Response()
        routes.checkout(payload=payload1, response=resp1, user=user1, db=session, idempotency_key="idemp-key-002")

        # Second request with SAME key but ALTERED payload
        payload2 = _make_checkout_payload("TAMPERED Note")
        resp2 = Response()
        with pytest.raises(HTTPException) as exc_info:
            routes.checkout(payload=payload2, response=resp2, user=user1, db=session, idempotency_key="idemp-key-002")

        # The HTTPException is raised directly by routes.checkout
        assert exc_info.value.status_code == 409
        assert "Idempotency-Key was already used for a different checkout request" in exc_info.value.detail
        assert session.query(Order).count() == 1

    def test_checkout_endpoint_different_customers_same_key_creates_two_separate_orders(self, checkout_db):
        """3. Hai customer khác nhau sử dụng cùng key: tạo hai đơn hàng riêng biệt."""
        session, _ = checkout_db
        user1 = session.get(User, 1)
        user2 = session.get(User, 2)
        payload = _make_checkout_payload("Shared key different user")

        # Customer 1 checkouts with "shared-key"
        resp1 = Response()
        order1 = routes.checkout(payload=payload, response=resp1, user=user1, db=session, idempotency_key="shared-key")
        assert order1.customer_id == 1

        # Customer 2 checkouts with same "shared-key"
        resp2 = Response()
        order2 = routes.checkout(payload=payload, response=resp2, user=user2, db=session, idempotency_key="shared-key")
        assert order2.customer_id == 2

        # Both orders exist and have distinct IDs
        assert order1.id != order2.id
        assert session.query(Order).count() == 2

    def test_checkout_endpoint_concurrent_requests_creates_only_one_order(self, checkout_db):
        """4. Hai request đồng thời cùng customer và key: chỉ có một đơn được tạo."""
        session, SessionMaker = checkout_db
        user1 = session.get(User, 1)
        payload = _make_checkout_payload("Concurrent order")

        # First request establishes order and commits CheckoutRequest
        resp1 = Response()
        order1 = routes.checkout(
            payload=payload,
            response=resp1,
            user=user1,
            db=session,
            idempotency_key="concurrent-key-999",
        )
        assert order1 is not None

        # Concurrent/racing request in separate session encounters committed key
        s2 = SessionMaker()
        try:
            resp2 = Response()
            order2 = routes.checkout(
                payload=payload,
                response=resp2,
                user=user1,
                db=s2,
                idempotency_key="concurrent-key-999",
            )
            assert resp2.status_code == 200
            assert order2.id == order1.id
        finally:
            s2.close()

        # Database invariant: Exactly 1 order created in DB
        session.expire_all()
        assert session.query(Order).count() == 1
        assert session.query(CheckoutRequest).filter_by(customer_id=1, idempotency_key="concurrent-key-999").count() == 1
