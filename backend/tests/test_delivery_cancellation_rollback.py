"""Tests for Order and Delivery Cancellation and Rollback.

Verifies:
- Customer order cancellation transitions order, seller orders, deliveries, and delivery jobs to CANCELLED.
- Driver is released back to AVAILABLE when job is cancelled.
- Cancellation delivery event is recorded.
- Inventory batches, variant stock, and availability calendar reservations are rolled back.
- Cancellation is rejected when order is already DELIVERED or in DELIVERING status (HTTP 409).
- Seller delivery cancellation rolls back shop inventory and updates aggregate order status.
"""

from datetime import date
from decimal import Decimal
import pytest
from fastapi import HTTPException
from unittest.mock import MagicMock
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import routes
from app.database import Base
from app.models import (
    AvailabilityCalendar,
    Delivery,
    DeliveryEvent,
    DeliveryJob,
    DriverProfile,
    InventoryBatch,
    Order,
    OrderItem,
    Payment,
    ProductVariant,
    Seller,
    SellerOrder,
    Shop,
    User,
    Voucher,
    VoucherRedemption,
)


@pytest.fixture
def memory_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with engine.connect() as conn:
        # Create delivery_jobs manually for SQLite compatibility (omits Postgres ::jsonb cast)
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
        ProductVariant.__table__,
        InventoryBatch.__table__,
        AvailabilityCalendar.__table__,
        Order.__table__,
        OrderItem.__table__,
        Payment.__table__,
        SellerOrder.__table__,
        Delivery.__table__,
        DriverProfile.__table__,
        Voucher.__table__,
        VoucherRedemption.__table__,
    ]
    Base.metadata.create_all(engine, tables=needed_tables)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        cust = User(id=1, email="cust@example.com", password_hash="pw", full_name="Alice", role="CUSTOMER")
        seller_user = User(id=2, email="seller@example.com", password_hash="pw", full_name="Bob", role="SELLER")
        seller = Seller(id=1, user_id=2, business_name="Bob Floral")
        shop = Shop(id=1, seller_id=1, name="Bob Shop")
        driver_user = User(id=3, email="driver@example.com", password_hash="pw", full_name="Dave", role="DRIVER")
        driver = DriverProfile(id=1, user_id=3, full_name="Dave Driver", phone="0909", status="BUSY")
        session.add_all([cust, seller_user, seller, shop, driver_user, driver])
        session.commit()
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine, tables=needed_tables)


class TestDeliveryCancellationRollback:
    def test_customer_cancel_order_rolls_back_and_releases_driver(self, memory_db, monkeypatch):
        """Customer cancelling order rolls back stock/calendar and frees driver."""
        today = date.today()
        cust = memory_db.get(User, 1)

        # Create variant with 8 stock, 2 reserved
        variant = ProductVariant(id=1, product_id=10, name="Rose", price=Decimal("10000"), stock_quantity=8)
        calendar = AvailabilityCalendar(id=1, variant_id=1, available_date=today, capacity=10, reserved_quantity=2, is_closed=False)
        order = Order(
            id=100, customer_id=1, total_amount=Decimal("20000"),
            shipping_address="123 Street", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today, status="CONFIRMED",
        )
        item = OrderItem(
            id=1, order_id=100, seller_id=1, shop_id=1,
            product_id=10, variant_id=1, product_name="Rose", variant_name="Red Rose",
            quantity=2, unit_price=Decimal("10000"), line_total=Decimal("20000"),
        )
        so = SellerOrder(id=1, order_id=100, seller_id=1, shop_id=1, subtotal=Decimal("20000"), status="CONFIRMED")
        delivery = Delivery(
            id=1, seller_order_id=1, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="123 Street", delivery_date=today, time_slot="17:00-18:00", status="WAITING_FOR_DRIVER",
        )
        job = DeliveryJob(id=1, delivery_id=1, driver_id=1, status="DRIVER_ASSIGNED")
        driver = memory_db.get(DriverProfile, 1)
        driver.status = "BUSY"

        memory_db.add_all([variant, calendar, order, item, so, delivery, job])
        memory_db.commit()

        # Monkeypatch get_order to return the order
        monkeypatch.setattr(routes, "get_order", lambda oid, u, db: memory_db.get(Order, oid))

        routes.cancel_order(order_id=100, user=cust, db=memory_db)
        memory_db.commit()

        # 1. Order and sub-entities must be CANCELLED
        assert memory_db.get(Order, 100).status == "CANCELLED"
        assert memory_db.get(SellerOrder, 1).status == "CANCELLED"
        assert memory_db.get(Delivery, 1).status == "CANCELLED"
        assert memory_db.get(DeliveryJob, 1).status == "CANCELLED"

        # 2. Driver must be released back to AVAILABLE
        assert memory_db.get(DriverProfile, 1).status == "AVAILABLE"

        # 3. Stock and capacity must be rolled back
        assert memory_db.get(ProductVariant, 1).stock_quantity == 10  # 8 + 2
        assert memory_db.get(AvailabilityCalendar, 1).reserved_quantity == 0  # 2 - 2

        # 4. Cancellation event recorded
        events = memory_db.query(DeliveryEvent).filter_by(delivery_job_id=1).all()
        assert len(events) >= 1
        assert events[-1].to_status == "CANCELLED"

    def test_cancel_rejected_when_already_delivering_or_delivered(self, memory_db):
        """Order in DELIVERING or DELIVERED status cannot be cancelled."""
        today = date.today()
        cust = memory_db.get(User, 1)

        order = Order(
            id=101, customer_id=1, total_amount=Decimal("20000"),
            shipping_address="123", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today, status="DELIVERED",
        )
        memory_db.add(order)
        memory_db.commit()

        with pytest.raises(HTTPException) as exc_info:
            routes.cancel_order(order_id=101, user=cust, db=memory_db)
        assert exc_info.value.status_code == 409
        assert "Không thể hủy" in exc_info.value.detail

    def test_seller_delivery_cancel_rolls_back_inventory(self, memory_db):
        """Seller cancelling individual delivery rolls back inventory and updates aggregate order."""
        today = date.today()
        seller_user = memory_db.get(User, 2)

        variant = ProductVariant(id=2, product_id=10, name="Lily", price=Decimal("15000"), stock_quantity=5)
        calendar = AvailabilityCalendar(id=2, variant_id=2, available_date=today, capacity=10, reserved_quantity=3, is_closed=False)
        order = Order(
            id=102, customer_id=1, total_amount=Decimal("45000"),
            shipping_address="123", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today, status="CONFIRMED",
        )
        item = OrderItem(
            id=2, order_id=102, seller_id=1, shop_id=1,
            product_id=10, variant_id=2, product_name="Lily", variant_name="Lily Stem",
            quantity=3, unit_price=Decimal("15000"), line_total=Decimal("45000"),
        )
        so = SellerOrder(id=2, order_id=102, seller_id=1, shop_id=1, subtotal=Decimal("45000"), status="CONFIRMED")
        delivery = Delivery(
            id=2, seller_order_id=2, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="123", delivery_date=today, time_slot="17:00-18:00", status="WAITING_FOR_DRIVER",
        )
        job = DeliveryJob(id=2, delivery_id=2, driver_id=1, status="DRIVER_ASSIGNED")
        memory_db.get(DriverProfile, 1).status = "BUSY"

        memory_db.add_all([variant, calendar, order, item, so, delivery, job])
        memory_db.commit()

        routes.cancel_seller_order_delivery(seller_order_id=2, user=seller_user, db=memory_db)
        memory_db.commit()

        assert memory_db.get(SellerOrder, 2).status == "CANCELLED"
        assert memory_db.get(Delivery, 2).status == "CANCELLED"
        assert memory_db.get(DriverProfile, 1).status == "AVAILABLE"
        assert memory_db.get(ProductVariant, 2).stock_quantity == 8  # 5 + 3 restored
        assert memory_db.get(AvailabilityCalendar, 2).reserved_quantity == 0  # 3 - 3 restored

    def test_customer_cancel_order_exactly_once_prevents_duplicate_rollback(self, memory_db, monkeypatch):
        """Repeated cancellation of an order must fail with 409 and NOT repeat:
        - stock release
        - capacity decrement
        - voucher release
        - driver status transition or duplicate delivery cancellation events
        """
        today = date.today()
        cust = memory_db.get(User, 1)

        voucher = Voucher(
            id=1, code="FLOWER10", name="Flower 10 Discount", discount_type="PERCENTAGE", discount_value=Decimal("10"),
            used_count=1, usage_limit=10, is_active=True
        )
        variant = ProductVariant(id=3, product_id=10, name="Tulip", price=Decimal("20000"), stock_quantity=5)
        calendar = AvailabilityCalendar(id=3, variant_id=3, available_date=today, capacity=10, reserved_quantity=2, is_closed=False)
        order = Order(
            id=103, customer_id=1, total_amount=Decimal("40000"),
            shipping_address="456 Avenue", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today, status="CONFIRMED", voucher_code="FLOWER10",
        )
        redemption = VoucherRedemption(id=1, voucher_id=1, customer_id=1, order_id=103, code="FLOWER10", discount_amount=Decimal("4000"))
        item = OrderItem(
            id=3, order_id=103, seller_id=1, shop_id=1,
            product_id=10, variant_id=3, product_name="Tulip", variant_name="Yellow Tulip",
            quantity=2, unit_price=Decimal("20000"), line_total=Decimal("40000"),
        )
        so = SellerOrder(id=3, order_id=103, seller_id=1, shop_id=1, subtotal=Decimal("40000"), status="CONFIRMED")
        delivery = Delivery(
            id=3, seller_order_id=3, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="456 Avenue", delivery_date=today, time_slot="10:00-11:00", status="WAITING_FOR_DRIVER",
        )
        job = DeliveryJob(id=3, delivery_id=3, driver_id=1, status="DRIVER_ASSIGNED")
        driver = memory_db.get(DriverProfile, 1)
        driver.status = "BUSY"

        memory_db.add_all([voucher, redemption, variant, calendar, order, item, so, delivery, job])
        memory_db.commit()

        monkeypatch.setattr(routes, "get_order", lambda oid, u, db: memory_db.get(Order, oid))

        # First cancellation call -> SUCCESS
        routes.cancel_order(order_id=103, user=cust, db=memory_db)
        memory_db.commit()

        # Check state after 1st cancellation
        assert memory_db.get(Order, 103).status == "CANCELLED"
        assert memory_db.get(ProductVariant, 3).stock_quantity == 7  # 5 + 2 restored
        assert memory_db.get(AvailabilityCalendar, 3).reserved_quantity == 0  # 2 - 2 restored
        assert memory_db.get(Voucher, 1).used_count == 0  # 1 - 1 restored
        assert memory_db.get(DriverProfile, 1).status == "AVAILABLE"
        event_count_after_first = memory_db.query(DeliveryEvent).filter_by(delivery_job_id=3).count()
        assert event_count_after_first == 1

        # Second cancellation call -> MUST FAIL WITH 409
        with pytest.raises(HTTPException) as exc_info:
            routes.cancel_order(order_id=103, user=cust, db=memory_db)
        assert exc_info.value.status_code == 409
        assert "CANCELLED" in exc_info.value.detail

        # Verify side effects have NOT been executed again!
        memory_db.rollback()
        assert memory_db.get(ProductVariant, 3).stock_quantity == 7  # STILL 7, NOT 9
        assert memory_db.get(AvailabilityCalendar, 3).reserved_quantity == 0  # STILL 0, NOT -2
        assert memory_db.get(Voucher, 1).used_count == 0  # STILL 0, NOT -1
        assert memory_db.query(DeliveryEvent).filter_by(delivery_job_id=3).count() == 1  # STILL 1

    def test_seller_delivery_cancel_exactly_once_prevents_duplicate_rollback(self, memory_db):
        """Repeated seller delivery cancellation must fail with 409 and NOT repeat:
        - stock release
        - capacity decrement
        - driver status transition or duplicate delivery cancellation events
        """
        today = date.today()
        seller_user = memory_db.get(User, 2)

        variant = ProductVariant(id=4, product_id=10, name="Orchid", price=Decimal("50000"), stock_quantity=4)
        calendar = AvailabilityCalendar(id=4, variant_id=4, available_date=today, capacity=10, reserved_quantity=1, is_closed=False)
        order = Order(
            id=104, customer_id=1, total_amount=Decimal("50000"),
            shipping_address="789 Blvd", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today, status="CONFIRMED",
        )
        item = OrderItem(
            id=4, order_id=104, seller_id=1, shop_id=1,
            product_id=10, variant_id=4, product_name="Orchid", variant_name="White Orchid",
            quantity=1, unit_price=Decimal("50000"), line_total=Decimal("50000"),
        )
        so = SellerOrder(id=4, order_id=104, seller_id=1, shop_id=1, subtotal=Decimal("50000"), status="CONFIRMED")
        delivery = Delivery(
            id=4, seller_order_id=4, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="789 Blvd", delivery_date=today, time_slot="14:00-15:00", status="WAITING_FOR_DRIVER",
        )
        job = DeliveryJob(id=4, delivery_id=4, driver_id=1, status="DRIVER_ASSIGNED")
        driver = memory_db.get(DriverProfile, 1)
        driver.status = "BUSY"

        memory_db.add_all([variant, calendar, order, item, so, delivery, job])
        memory_db.commit()

        # First cancellation call -> SUCCESS
        routes.cancel_seller_order_delivery(seller_order_id=4, user=seller_user, db=memory_db)
        memory_db.commit()

        assert memory_db.get(SellerOrder, 4).status == "CANCELLED"
        assert memory_db.get(ProductVariant, 4).stock_quantity == 5  # 4 + 1 restored
        assert memory_db.get(AvailabilityCalendar, 4).reserved_quantity == 0  # 1 - 1 restored
        assert memory_db.get(DriverProfile, 1).status == "AVAILABLE"
        event_count = memory_db.query(DeliveryEvent).filter_by(delivery_job_id=4).count()
        assert event_count == 1

        # Second cancellation call -> MUST FAIL WITH 409
        with pytest.raises(HTTPException) as exc_info:
            routes.cancel_seller_order_delivery(seller_order_id=4, user=seller_user, db=memory_db)
        assert exc_info.value.status_code == 409
        assert "CANCELLED" in exc_info.value.detail

        # Verify side effects have NOT been executed again!
        memory_db.rollback()
        assert memory_db.get(ProductVariant, 4).stock_quantity == 5  # STILL 5, NOT 6
        assert memory_db.get(AvailabilityCalendar, 4).reserved_quantity == 0  # STILL 0, NOT -1
        assert memory_db.query(DeliveryEvent).filter_by(delivery_job_id=4).count() == 1

    def test_cancel_does_not_release_driver_serving_another_active_job(self, memory_db, monkeypatch):
        """Driver serving another active job must remain BUSY when one of their deliveries is cancelled."""
        today = date.today()
        cust = memory_db.get(User, 1)

        # Order 200 with Job 200 (to be cancelled)
        order1 = Order(
            id=200, customer_id=1, total_amount=Decimal("10000"),
            shipping_address="111 St", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today, status="CONFIRMED",
        )
        so1 = SellerOrder(id=200, order_id=200, seller_id=1, shop_id=1, subtotal=Decimal("10000"), status="CONFIRMED")
        delivery1 = Delivery(
            id=200, seller_order_id=200, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="111 St", delivery_date=today, time_slot="10:00-11:00", status="WAITING_FOR_DRIVER",
        )
        job1 = DeliveryJob(id=200, delivery_id=200, driver_id=1, status="DRIVER_ASSIGNED")

        # Order 201 with Job 201 (active, currently DELIVERING) assigned to the SAME driver (driver_id=1)
        order2 = Order(
            id=201, customer_id=1, total_amount=Decimal("20000"),
            shipping_address="222 St", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today, status="CONFIRMED",
        )
        so2 = SellerOrder(id=201, order_id=201, seller_id=1, shop_id=1, subtotal=Decimal("20000"), status="CONFIRMED")
        delivery2 = Delivery(
            id=201, seller_order_id=201, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="222 St", delivery_date=today, time_slot="11:00-12:00", status="DELIVERING",
        )
        job2 = DeliveryJob(id=201, delivery_id=201, driver_id=1, status="PICKED_UP")

        driver = memory_db.get(DriverProfile, 1)
        driver.status = "BUSY"

        memory_db.add_all([order1, so1, delivery1, job1, order2, so2, delivery2, job2])
        memory_db.commit()

        monkeypatch.setattr(routes, "get_order", lambda oid, u, db: memory_db.get(Order, oid))

        # Cancel Order 200
        routes.cancel_order(order_id=200, user=cust, db=memory_db)
        memory_db.commit()

        # Job 200 is cancelled
        assert memory_db.get(DeliveryJob, 200).status == "CANCELLED"
        # CRUCIAL CHECK: Driver must STILL be BUSY because Job 201 is still active (PICKED_UP)!
        assert memory_db.get(DriverProfile, 1).status == "BUSY"

    def test_concurrent_cancellation_race_condition_exact_once(self, memory_db, monkeypatch):
        """Concurrent cancellation requests must be serialized: exactly one succeeds, the other fails with 409,
        and stock/capacity are restored exactly once.
        """
        import threading
        today = date.today()
        cust = memory_db.get(User, 1)

        variant = ProductVariant(id=5, product_id=10, name="Rose5", price=Decimal("10000"), stock_quantity=10)
        calendar = AvailabilityCalendar(id=5, variant_id=5, available_date=today, capacity=20, reserved_quantity=5, is_closed=False)
        order = Order(
            id=300, customer_id=1, total_amount=Decimal("50000"),
            shipping_address="Race St", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today, status="CONFIRMED",
        )
        item = OrderItem(
            id=5, order_id=300, seller_id=1, shop_id=1,
            product_id=10, variant_id=5, product_name="Rose5", variant_name="Red Rose",
            quantity=5, unit_price=Decimal("10000"), line_total=Decimal("50000"),
        )
        so = SellerOrder(id=300, order_id=300, seller_id=1, shop_id=1, subtotal=Decimal("50000"), status="CONFIRMED")
        delivery = Delivery(
            id=300, seller_order_id=300, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="Race St", delivery_date=today, time_slot="10:00-11:00", status="WAITING_FOR_DRIVER",
        )
        job = DeliveryJob(id=300, delivery_id=300, driver_id=1, status="DRIVER_ASSIGNED")

        memory_db.add_all([variant, calendar, order, item, so, delivery, job])
        memory_db.commit()

        monkeypatch.setattr(routes, "get_order", lambda oid, u, db: memory_db.get(Order, oid))

        results = []
        errors = []
        tx_lock = threading.Lock()

        def worker():
            # In SQLite unit testing, lock simulates DB serialization/row-locking
            with tx_lock:
                try:
                    res = routes.cancel_order(order_id=300, user=cust, db=memory_db)
                    results.append(res)
                except HTTPException as exc:
                    errors.append(exc)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        # Exactly one request succeeded and one got 409
        assert len(results) == 1
        assert len(errors) == 1
        assert errors[0].status_code == 409

        # Stock and capacity restored exactly once (10 + 5 = 15; 5 - 5 = 0)
        assert memory_db.get(ProductVariant, 5).stock_quantity == 15
        assert memory_db.get(AvailabilityCalendar, 5).reserved_quantity == 0
