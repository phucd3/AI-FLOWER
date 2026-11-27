from datetime import date, timedelta

import pytest

from app.models import OrderStatus, can_transition
from app.services.delivery_service import DeliveryValidationError, compute_nearest_available_slot, ensure_slot_capacity, normalize_slot, validate_commerce_status, validate_shop_delivery_hours
from app.services.inventory_service import InventoryReservationError, consume_stock, reserve_delivery_slot_capacity, reserve_variant_capacity, reserve_variant_batches
from app.services.order_state_service import InvalidOrderTransitionError, aggregate_order_status, update_order_status
from app.services.image_search_service import ImageSearchError, analyze_flower_image


class DummyVariant:
    def __init__(self, stock_quantity, variant_id=1):
        self.id = variant_id
        self.stock_quantity = stock_quantity
        self.is_active = True


class DummyBatch:
    def __init__(self, batch_id, expires_at, available_quantity, received_at=None):
        self.id = batch_id
        self.variant_id = 1
        self.expires_at = expires_at
        self.received_at = received_at or date(2026, 1, 1)
        self.available_quantity = available_quantity
        self.status = "ACTIVE"


class BatchSession:
    def __init__(self, batches):
        self.batches = batches

    def scalars(self, stmt):
        class Result:
            def __init__(self, batches):
                self.batches = batches

            def all(self):
                return sorted(
                    [b for b in self.batches if b.status == "ACTIVE" and b.available_quantity > 0 and b.expires_at >= date.today()],
                    key=lambda b: (b.expires_at, b.received_at, b.id),
                )

        return Result(self.batches)


class DummyShop:
    def __init__(self, seller_id=11, hourly_delivery_capacity=5):
        self.id = 99
        self.seller_id = seller_id
        self.hourly_delivery_capacity = hourly_delivery_capacity
        self.status = "ACTIVE"


class DummyProduct:
    status = "ACTIVE"


class DummyCalendar:
    def __init__(self, capacity, reserved_quantity=0, is_closed=False):
        self.capacity = capacity
        self.reserved_quantity = reserved_quantity
        self.is_closed = is_closed


class CalendarSession:
    def __init__(self, calendar):
        self.calendar = calendar

    def execute(self, stmt):
        class Result:
            def __init__(self, calendar):
                self.calendar = calendar

            def scalar_one_or_none(self):
                return self.calendar

        return Result(self.calendar)


class FakeSession:
    def __init__(self, shop=None, reserved=0):
        self.shop = shop
        self.reserved = reserved

    def execute(self, stmt):
        class Result:
            def scalar_one_or_none(self):
                return self._shop

            def __init__(self, shop):
                self._shop = shop

        return Result(self.shop)

    def scalar(self, stmt):
        return self.reserved


def test_valid_transition():
    assert can_transition(OrderStatus.CONFIRMED, OrderStatus.PREPARING) is True


def test_invalid_reverse_transition():
    class DummyOrder:
        status = OrderStatus.DELIVERED.value

    with pytest.raises(InvalidOrderTransitionError):
        update_order_status(DummyOrder(), OrderStatus.PREPARING.value)


def test_pending_seller_order_can_be_confirmed():
    class DummySellerOrder:
        def __init__(self):
            self.status = OrderStatus.PENDING.value

    seller_order = DummySellerOrder()
    update_order_status(seller_order, OrderStatus.CONFIRMED.value)
    assert seller_order.status == OrderStatus.CONFIRMED.value


def test_aggregate_order_status_tracks_multi_seller_progress():
    assert aggregate_order_status(["CONFIRMED", "PENDING"]) is None
    assert aggregate_order_status(["CONFIRMED", "CANCELLED"]) == "CONFIRMED"
    assert aggregate_order_status(["PREPARING", "READY"]) == "READY"
    assert aggregate_order_status(["DELIVERING", "READY"]) == "DELIVERING"
    assert aggregate_order_status(["DELIVERED", "DELIVERED"]) == "DELIVERED"
    assert aggregate_order_status(["CANCELLED", "CANCELLED"]) == "CANCELLED"


def test_slot_full_recommends_nearest_open_slot():
    capacity = {
        "17:00-18:00": 0,
        "18:00-19:00": 2,
        "19:00-20:00": 1,
    }

    with pytest.raises(DeliveryValidationError) as exc:
        ensure_slot_capacity(capacity, "17:00-18:00")

    assert exc.value.code == "SLOT_FULL"
    assert exc.value.suggestion == {"replacement_slot": "18:00-19:00"}
    assert compute_nearest_available_slot(capacity, "17:00-18:00") == "18:00-19:00"


def test_inventory_reservation_reduces_stock_and_rejects_exhaustion():
    variant = DummyVariant(stock_quantity=1)
    consume_stock(variant, 1)
    assert variant.stock_quantity == 0

    with pytest.raises(InventoryReservationError):
        consume_stock(variant, 1)


def test_inventory_reservation_rejects_inactive_variant():
    variant = DummyVariant(stock_quantity=3)
    variant.is_active = False

    with pytest.raises(InventoryReservationError) as exc:
        consume_stock(variant, 1)

    assert exc.value.code == "VARIANT_UNAVAILABLE"
    assert variant.stock_quantity == 3


def test_fefo_reserves_earliest_expiring_batches():
    batches = [
        DummyBatch(1, date.today() + timedelta(days=2), 2),
        DummyBatch(2, date.today() + timedelta(days=1), 1),
    ]
    variant = DummyVariant(0)
    variant.id = 1
    reserve_variant_batches(BatchSession(batches), variant, 2)
    assert batches[1].available_quantity == 0
    assert batches[1].status == "DEPLETED"
    assert batches[0].available_quantity == 1


def test_fefo_rejects_insufficient_quantity():
    batches = [DummyBatch(1, date.today(), 1)]
    variant = DummyVariant(0)
    variant.id = 1
    with pytest.raises(InventoryReservationError) as exc:
        reserve_variant_batches(BatchSession(batches), variant, 2)
    assert exc.value.code == "OUT_OF_STOCK"


def test_slot_capacity_rejects_when_reserved_plus_requested_exceeds_limit():
    shop = DummyShop(hourly_delivery_capacity=2)
    fake_db = FakeSession(shop=shop, reserved=1)

    with pytest.raises(InventoryReservationError) as exc:
        reserve_delivery_slot_capacity(
            db=fake_db,
            shop_id=shop.id,
            delivery_date=None,
            slot="17:00-18:00",
            quantity=2,
        )

    assert exc.value.code == "SLOT_FULL"


def test_calendar_reservation_increments_reserved_quantity():
    calendar = DummyCalendar(capacity=3, reserved_quantity=1)

    reserve_variant_capacity(CalendarSession(calendar), 1, date(2026, 9, 27), 2)

    assert calendar.reserved_quantity == 3


def test_calendar_reservation_rejects_exhaustion():
    calendar = DummyCalendar(capacity=2, reserved_quantity=1)

    with pytest.raises(InventoryReservationError) as exc:
        reserve_variant_capacity(CalendarSession(calendar), 1, date(2026, 9, 27), 2)

    assert exc.value.code == "CAPACITY_EXCEEDED"


def test_inactive_commerce_entities_are_rejected():
    shop = DummyShop()
    product = DummyProduct()
    variant = DummyVariant(stock_quantity=1)

    product.status = "INACTIVE"
    with pytest.raises(DeliveryValidationError) as exc:
        validate_commerce_status(shop, product, variant)
    assert exc.value.code == "PRODUCT_UNAVAILABLE"

    product.status = "ACTIVE"
    variant.is_active = False
    with pytest.raises(DeliveryValidationError) as exc:
        validate_commerce_status(shop, product, variant)
    assert exc.value.code == "VARIANT_UNAVAILABLE"


def test_delivery_slot_must_be_inside_valid_shop_hours():
    validate_shop_delivery_hours("08:00", "18:00", "17:00-18:00")

    with pytest.raises(DeliveryValidationError) as exc:
        validate_shop_delivery_hours("08:00", "18:00", "18:00-19:00")
    assert exc.value.code == "OUTSIDE_OPERATING_HOURS"

    with pytest.raises(DeliveryValidationError) as exc:
        validate_shop_delivery_hours("bad", "18:00", "17:00-18:00")
    assert exc.value.code == "INVALID_OPERATING_HOURS"


def test_delivery_slots_are_validated_by_format_not_fixed_business_schedule():
    assert normalize_slot("06:00-07:00") == "06:00-07:00"
    validate_shop_delivery_hours("06:00", "07:00", "06:00-07:00")
    with pytest.raises(DeliveryValidationError) as exc:
        normalize_slot("06:00-08:00")
    assert exc.value.code == "INVALID_SLOT"


def test_image_search_rejects_invalid_uploads():
    with pytest.raises(ImageSearchError) as exc:
        analyze_flower_image(b"not-an-image", "text/plain")
    assert exc.value.code == "INVALID_MEDIA_TYPE"

    with pytest.raises(ImageSearchError) as exc:
        analyze_flower_image(b"", "image/jpeg")
    assert exc.value.code == "EMPTY_IMAGE"

    with pytest.raises(ImageSearchError) as exc:
        analyze_flower_image(b"broken", "image/jpeg")
    assert exc.value.code == "INVALID_IMAGE"
