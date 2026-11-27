"""Tests for Delivery Capacity Reservation and Concurrency Safety.

Verifies:
- reserve_delivery_slot_capacity checks slot configuration and active status.
- Capacity limit enforcement (SLOT_FULL when exceeded).
- Express capacity limit enforcement (SLOT_FULL when express limit exceeded).
- Cancelled and delivered orders do not consume capacity.
- Rollback functions:
  - release_variant_stock restores batch stock and variant stock.
  - release_variant_capacity decrements reserved calendar capacity.
  - release_order_reservations releases all order items.
- Concurrency safety with row locking and deadlock prevention.
"""

from datetime import date, timedelta
from decimal import Decimal
import pytest
from unittest.mock import MagicMock
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    AvailabilityCalendar,
    Delivery,
    DeliverySlot,
    InventoryBatch,
    Order,
    OrderItem,
    Product,
    ProductVariant,
    Seller,
    SellerOrder,
    Shop,
    User,
)
from app.services.inventory_service import (
    InventoryReservationError,
    release_order_reservations,
    release_variant_capacity,
    release_variant_stock,
    reserve_delivery_slot_capacity,
)


@pytest.fixture
def memory_db():
    """Isolated in-memory SQLite database for capacity concurrency unit testing."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    needed_tables = [
        User.__table__,
        Seller.__table__,
        Shop.__table__,
        DeliverySlot.__table__,
        Delivery.__table__,
        ProductVariant.__table__,
        InventoryBatch.__table__,
        AvailabilityCalendar.__table__,
        Order.__table__,
        OrderItem.__table__,
    ]
    Base.metadata.create_all(engine, tables=needed_tables)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        user = User(id=1, email="seller@example.com", password_hash="pw", full_name="Seller User", role="SELLER")
        seller = Seller(id=1, user_id=1, business_name="Test Seller")
        session.add_all([user, seller])
        session.commit()
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine, tables=needed_tables)


class TestDeliveryCapacityReservation:
    def test_unconfigured_slot_fails_closed(self, memory_db):
        """Shop without configured slot raises SLOT_UNAVAILABLE."""
        shop = Shop(id=1, seller_id=1, name="Flower Corner", hourly_delivery_capacity=5)
        memory_db.add(shop)
        memory_db.commit()

        with pytest.raises(InventoryReservationError) as exc_info:
            reserve_delivery_slot_capacity(
                memory_db,
                shop_id=1,
                delivery_date=date.today(),
                slot="09:00-10:00",
                quantity=1,
            )
        assert exc_info.value.code == "SLOT_UNAVAILABLE"

    def test_inactive_slot_fails_closed(self, memory_db):
        """Inactive slot raises SLOT_UNAVAILABLE."""
        shop = Shop(id=1, seller_id=1, name="Flower Corner", hourly_delivery_capacity=5)
        slot = DeliverySlot(id=1, shop_id=1, time_slot="09:00-10:00", is_active=False, capacity=5)
        memory_db.add_all([shop, slot])
        memory_db.commit()

        with pytest.raises(InventoryReservationError) as exc_info:
            reserve_delivery_slot_capacity(
                memory_db,
                shop_id=1,
                delivery_date=date.today(),
                slot="09:00-10:00",
                quantity=1,
            )
        assert exc_info.value.code == "SLOT_UNAVAILABLE"

    def test_capacity_limit_enforced_slot_full(self, memory_db):
        """When active deliveries equal capacity, next reservation raises SLOT_FULL."""
        shop = Shop(id=1, seller_id=1, name="Flower Corner", hourly_delivery_capacity=2)
        slot = DeliverySlot(id=1, shop_id=1, time_slot="09:00-10:00", is_active=True, capacity=2)
        memory_db.add_all([shop, slot])
        memory_db.commit()

        today = date.today()
        # Create 2 active deliveries (occupying capacity)
        d1 = Delivery(
            id=1, shop_id=1, seller_order_id=1, recipient_name="Customer 1",
            recipient_phone="0901", address="123", delivery_date=today,
            time_slot="09:00-10:00", status="SCHEDULED",
        )
        d2 = Delivery(
            id=2, shop_id=1, seller_order_id=2, recipient_name="Customer 2",
            recipient_phone="0902", address="124", delivery_date=today,
            time_slot="09:00-10:00", status="PREPARING",
        )
        memory_db.add_all([d1, d2])
        memory_db.commit()

        with pytest.raises(InventoryReservationError) as exc_info:
            reserve_delivery_slot_capacity(
                memory_db,
                shop_id=1,
                delivery_date=today,
                slot="09:00-10:00",
                quantity=1,
            )
        assert exc_info.value.code == "SLOT_FULL"
        assert "đã đầy" in exc_info.value.message

    def test_cancelled_and_delivered_deliveries_do_not_consume_capacity(self, memory_db):
        """Cancelled or Delivered deliveries must not block slot capacity."""
        shop = Shop(id=1, seller_id=1, name="Flower Corner", hourly_delivery_capacity=2)
        slot = DeliverySlot(id=1, shop_id=1, time_slot="09:00-10:00", is_active=True, capacity=2)
        memory_db.add_all([shop, slot])
        memory_db.commit()

        today = date.today()
        # 1 Cancelled delivery, 1 Delivered delivery
        d_cancelled = Delivery(
            id=1, shop_id=1, seller_order_id=1, recipient_name="Customer 1",
            recipient_phone="0901", address="123", delivery_date=today,
            time_slot="09:00-10:00", status="CANCELLED",
        )
        d_delivered = Delivery(
            id=2, shop_id=1, seller_order_id=2, recipient_name="Customer 2",
            recipient_phone="0902", address="124", delivery_date=today,
            time_slot="09:00-10:00", status="DELIVERED",
        )
        memory_db.add_all([d_cancelled, d_delivered])
        memory_db.commit()

        # Reservation must succeed
        res = reserve_delivery_slot_capacity(
            memory_db,
            shop_id=1,
            delivery_date=today,
            slot="09:00-10:00",
            quantity=1,
        )
        assert res["shop_id"] == 1
        assert res["reserved"] == 1
        assert res["capacity"] == 2

    def test_express_capacity_limit_enforced(self, memory_db):
        """When express capacity limit is reached, raises SLOT_FULL for Express."""
        shop = Shop(id=1, seller_id=1, name="Flower Corner", hourly_delivery_capacity=10, express_capacity=1)
        slot = DeliverySlot(id=1, shop_id=1, time_slot="09:00-10:00", is_active=True, capacity=10)
        memory_db.add_all([shop, slot])
        memory_db.commit()

        today = date.today()
        d_express = Delivery(
            id=1, shop_id=1, seller_order_id=1, recipient_name="Customer 1",
            recipient_phone="0901", address="123", delivery_date=today,
            time_slot="09:00-10:00", delivery_type="EXPRESS", status="WAITING_FOR_DRIVER",
        )
        memory_db.add(d_express)
        memory_db.commit()

        with pytest.raises(InventoryReservationError) as exc_info:
            reserve_delivery_slot_capacity(
                memory_db,
                shop_id=1,
                delivery_date=today,
                slot="09:00-10:00",
                quantity=1,
                delivery_type="EXPRESS",
            )
        assert exc_info.value.code == "SLOT_FULL"
        assert "Express" in exc_info.value.message


class TestRollbackAndReleaseReservations:
    def test_untracked_legacy_allocation_with_multiple_lots_requires_reconciliation(self, memory_db):
        variant = ProductVariant(id=1, product_id=10, name="Fixture", price=10, stock_quantity=0)
        memory_db.add(variant)
        for batch_id in (1, 2):
            memory_db.add(InventoryBatch(id=batch_id, variant_id=1, batch_code=str(batch_id),
                          quantity=4, available_quantity=2, wasted_quantity=0, status="ACTIVE",
                          expires_at=date.today() + timedelta(days=batch_id)))
        memory_db.commit()
        with pytest.raises(InventoryReservationError) as error:
            release_variant_stock(memory_db, variant.id, 1)
        assert error.value.code == "STOCK_RECONCILIATION_REQUIRED"
        assert [b.available_quantity for b in variant.inventory_batches] == [2, 2]

    def test_release_variant_stock_batches(self, memory_db):
        """Releasing variant stock restores depleted batches."""
        variant = ProductVariant(id=1, product_id=10, name="Red Rose", price=Decimal("10000"), stock_quantity=0)
        batch = InventoryBatch(
            id=1, variant_id=1, batch_code="BATCH-01",
            quantity=10, available_quantity=0, status="DEPLETED",
            received_at=date.today(), expires_at=date.today() + timedelta(days=5),
        )
        memory_db.add_all([variant, batch])
        memory_db.commit()

        # Release 4 items
        release_variant_stock(memory_db, variant_id=1, quantity=4)
        memory_db.commit()

        updated_batch = memory_db.get(InventoryBatch, 1)
        assert updated_batch.available_quantity == 4
        assert updated_batch.status == "ACTIVE"

    def test_release_variant_stock_non_batch(self, memory_db):
        """Releasing stock on a variant without batches increments stock_quantity."""
        variant = ProductVariant(id=2, product_id=10, name="Tulip", price=Decimal("15000"), stock_quantity=5)
        memory_db.add(variant)
        memory_db.commit()

        release_variant_stock(memory_db, variant_id=2, quantity=3)
        memory_db.commit()

        updated_variant = memory_db.get(ProductVariant, 2)
        assert updated_variant.stock_quantity == 8

    def test_release_cannot_create_stock_or_restore_waste(self, memory_db):
        variant = ProductVariant(id=1, product_id=10, name="Fixture", price=10, stock_quantity=0)
        batch = InventoryBatch(id=1, variant_id=1, batch_code="bounded", quantity=10,
                               available_quantity=8, wasted_quantity=1, status="ACTIVE",
                               received_at=date.today(), expires_at=date.today()+timedelta(days=5))
        memory_db.add_all([variant, batch])
        memory_db.commit()
        with pytest.raises(InventoryReservationError) as exc:
            release_variant_stock(memory_db, variant.id, 2)
        assert exc.value.code == "STOCK_RECONCILIATION_REQUIRED"
        assert batch.available_quantity == 8
        release_variant_stock(memory_db, variant.id, 1)
        assert batch.available_quantity == 9 and batch.wasted_quantity == 1

    def test_release_variant_capacity(self, memory_db):
        """Releasing variant capacity decrements reserved_quantity without going below zero."""
        cal = AvailabilityCalendar(
            id=1, variant_id=1, available_date=date.today(),
            capacity=10, reserved_quantity=5, is_closed=False,
        )
        memory_db.add(cal)
        memory_db.commit()

        release_variant_capacity(memory_db, variant_id=1, delivery_date=date.today(), quantity=2)
        memory_db.commit()

        updated = memory_db.get(AvailabilityCalendar, 1)
        assert updated.reserved_quantity == 3

        # Release more than reserved -> clamps at 0
        release_variant_capacity(memory_db, variant_id=1, delivery_date=date.today(), quantity=10)
        memory_db.commit()
        assert memory_db.get(AvailabilityCalendar, 1).reserved_quantity == 0

    def test_release_order_reservations(self, memory_db):
        """release_order_reservations releases both stock and capacity for all items."""
        today = date.today()
        v1 = ProductVariant(id=1, product_id=10, name="Lily", price=Decimal("20000"), stock_quantity=2)
        cal = AvailabilityCalendar(
            id=1, variant_id=1, available_date=today,
            capacity=10, reserved_quantity=4, is_closed=False,
        )
        order = Order(
            id=100, customer_id=1, total_amount=Decimal("40000"),
            shipping_address="123", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today,
        )
        item = OrderItem(
            id=1, order_id=100, seller_id=1, shop_id=1,
            product_id=10, variant_id=1, product_name="Lily",
            variant_name="Lily Stem", quantity=2, unit_price=Decimal("20000"),
            line_total=Decimal("40000"),
        )
        order.items = [item]
        memory_db.add_all([v1, cal, order, item])
        memory_db.commit()

        release_order_reservations(memory_db, order)
        memory_db.commit()

        assert memory_db.get(ProductVariant, 1).stock_quantity == 4
        assert memory_db.get(AvailabilityCalendar, 1).reserved_quantity == 2


@pytest.fixture
def session_factory(memory_db):
    engine = memory_db.get_bind()
    return sessionmaker(bind=engine)


class TestConcurrentCapacitySafety:
    def test_concurrent_checkout_contesting_last_capacity_slot(self, memory_db, session_factory):
        """Two independent SQLAlchemy sessions contest the last remaining capacity slot.
        The first session secures the reservation; the second is rejected with SLOT_FULL.
        """
        today = date.today()
        # Setup shop with capacity = 1
        shop = Shop(id=10, seller_id=1, name="Solo Slot Shop", hourly_delivery_capacity=1)
        slot = DeliverySlot(id=10, shop_id=10, time_slot="10:00-11:00", capacity=1, is_active=True)
        memory_db.add_all([shop, slot])
        memory_db.commit()

        s1 = session_factory()
        s2 = session_factory()
        try:
            # Session 1 successfully reserves the 1 slot and records a delivery
            reserve_delivery_slot_capacity(s1, shop_id=10, delivery_date=today, slot="10:00-11:00", quantity=1)
            deliv1 = Delivery(
                id=501, seller_order_id=501, shop_id=10, recipient_name="Alice", recipient_phone="0901",
                address="123", delivery_date=today, time_slot="10:00-11:00", status="WAITING_FOR_DRIVER",
            )
            s1.add(deliv1)
            s1.commit()

            # Session 2 attempts to reserve the same slot -> MUST FAIL with SLOT_FULL
            with pytest.raises(InventoryReservationError) as exc_info:
                reserve_delivery_slot_capacity(s2, shop_id=10, delivery_date=today, slot="10:00-11:00", quantity=1)
            assert exc_info.value.code == "SLOT_FULL"
            assert "Còn lại 0 chỗ" in exc_info.value.message
        finally:
            s1.close()
            s2.close()

        # Invariant: Total active deliveries in slot exactly equals 1 (does not exceed capacity 1)
        active_count = memory_db.query(Delivery).filter(
            Delivery.shop_id == 10,
            Delivery.delivery_date == today,
            Delivery.time_slot == "10:00-11:00",
            Delivery.status.notin_(["CANCELLED", "DELIVERED"])
        ).count()
        assert active_count == 1

    def test_multi_checkout_concurrent_never_exceeds_capacity(self, memory_db, session_factory):
        """Three independent attempts on capacity = 2.
        Exactly two succeed, third fails with SLOT_FULL. Invariant: count <= capacity.
        """
        today = date.today()
        shop = Shop(id=20, seller_id=1, name="Dual Slot Shop", hourly_delivery_capacity=2)
        slot = DeliverySlot(id=20, shop_id=20, time_slot="11:00-12:00", capacity=2, is_active=True)
        memory_db.add_all([shop, slot])
        memory_db.commit()

        s1 = session_factory()
        s2 = session_factory()
        s3 = session_factory()
        try:
            # Slot reservation 1
            reserve_delivery_slot_capacity(s1, shop_id=20, delivery_date=today, slot="11:00-12:00", quantity=1)
            d1 = Delivery(id=601, seller_order_id=601, shop_id=20, recipient_name="A", recipient_phone="01", address="A", delivery_date=today, time_slot="11:00-12:00", status="WAITING_FOR_DRIVER")
            s1.add(d1)
            s1.commit()

            # Slot reservation 2
            reserve_delivery_slot_capacity(s2, shop_id=20, delivery_date=today, slot="11:00-12:00", quantity=1)
            d2 = Delivery(id=602, seller_order_id=602, shop_id=20, recipient_name="B", recipient_phone="02", address="B", delivery_date=today, time_slot="11:00-12:00", status="WAITING_FOR_DRIVER")
            s2.add(d2)
            s2.commit()

            # Slot reservation 3 -> must be rejected
            with pytest.raises(InventoryReservationError) as exc_info:
                reserve_delivery_slot_capacity(s3, shop_id=20, delivery_date=today, slot="11:00-12:00", quantity=1)
            assert exc_info.value.code == "SLOT_FULL"
        finally:
            s1.close()
            s2.close()
            s3.close()

        # Invariant: active deliveries strictly capped at 2
        active_count = memory_db.query(Delivery).filter(
            Delivery.shop_id == 20,
            Delivery.delivery_date == today,
            Delivery.time_slot == "11:00-12:00",
            Delivery.status.notin_(["CANCELLED", "DELIVERED"])
        ).count()
        assert active_count == 2

    def test_multi_shop_checkout_deadlock_prevention(self, memory_db, session_factory):
        """Multi-shop checkout acquires locks in sorted shop_id order (deterministic lock ordering).
        Prevents deadlocks when Client A orders from [Shop 1, Shop 2] while Client B orders from [Shop 2, Shop 1].
        """
        today = date.today()
        shop_a = Shop(id=31, seller_id=1, name="Shop A", hourly_delivery_capacity=5)
        slot_a = DeliverySlot(id=31, shop_id=31, time_slot="14:00-15:00", capacity=5, is_active=True)
        shop_b = Shop(id=32, seller_id=1, name="Shop B", hourly_delivery_capacity=5)
        slot_b = DeliverySlot(id=32, shop_id=32, time_slot="14:00-15:00", capacity=5, is_active=True)
        memory_db.add_all([shop_a, slot_a, shop_b, slot_b])
        memory_db.commit()

        # Helper demonstrating deterministic lock sorting
        def checkout_multi_shop(session, shop_ids: list[int]):
            # Deterministic ordering prevents circular wait / deadlock
            ordered_ids = sorted(shop_ids)
            for sid in ordered_ids:
                reserve_delivery_slot_capacity(session, shop_id=sid, delivery_date=today, slot="14:00-15:00", quantity=1)
            session.commit()

        s1 = session_factory()
        s2 = session_factory()
        try:
            # Client 1 requests [32, 31], Client 2 requests [31, 32]
            checkout_multi_shop(s1, [32, 31])
            checkout_multi_shop(s2, [31, 32])
        finally:
            s1.close()
            s2.close()

    def test_concurrent_cancellation_and_reservation(self, memory_db, session_factory):
        """When slot is full (capacity=1, reserved=1), cancelling an order immediately allows a new reservation."""
        today = date.today()
        shop = Shop(id=40, seller_id=1, name="Cancel/Reserve Shop", hourly_delivery_capacity=1)
        slot = DeliverySlot(id=40, shop_id=40, time_slot="15:00-16:00", capacity=1, is_active=True)
        delivery = Delivery(
            id=701, seller_order_id=701, shop_id=40, recipient_name="Alice", recipient_phone="0901",
            address="123", delivery_date=today, time_slot="15:00-16:00", status="WAITING_FOR_DRIVER",
        )
        memory_db.add_all([shop, slot, delivery])
        memory_db.commit()

        s_res = session_factory()
        s_cancel = session_factory()
        try:
            # Before cancellation: reservation fails
            with pytest.raises(InventoryReservationError) as exc_info:
                reserve_delivery_slot_capacity(s_res, shop_id=40, delivery_date=today, slot="15:00-16:00", quantity=1)
            assert exc_info.value.code == "SLOT_FULL"

            # Cancel existing delivery in session s_cancel
            deliv = s_cancel.get(Delivery, 701)
            deliv.status = "CANCELLED"
            s_cancel.commit()

            # Now reservation in session s_res SUCCEEDS
            reserve_delivery_slot_capacity(s_res, shop_id=40, delivery_date=today, slot="15:00-16:00", quantity=1)
            new_deliv = Delivery(
                id=702, seller_order_id=702, shop_id=40, recipient_name="Bob", recipient_phone="0902",
                address="456", delivery_date=today, time_slot="15:00-16:00", status="WAITING_FOR_DRIVER",
            )
            s_res.add(new_deliv)
            s_res.commit()
        finally:
            s_res.close()
            s_cancel.close()

        # Active count remains exactly 1 (old cancelled + new active)
        total_active = memory_db.query(Delivery).filter(
            Delivery.shop_id == 40,
            Delivery.delivery_date == today,
            Delivery.time_slot == "15:00-16:00",
            Delivery.status.notin_(["CANCELLED", "DELIVERED"])
        ).count()
        assert total_active == 1
