from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Dict, Optional


class DeliveryValidationError(Exception):
    def __init__(self, code: str, message: str, suggestion: Optional[Dict[str, str]] = None):
        self.code = code
        self.message = message
        self.suggestion = suggestion


def validate_commerce_status(shop, product, variant) -> None:
    if getattr(shop, "status", "ACTIVE") != "ACTIVE":
        raise DeliveryValidationError("SHOP_INACTIVE", "Shop hiện không hoạt động")
    if getattr(product, "status", "ACTIVE") != "ACTIVE":
        raise DeliveryValidationError("PRODUCT_UNAVAILABLE", "Sản phẩm hiện không còn được bán")
    if not getattr(variant, "is_active", True):
        raise DeliveryValidationError("VARIANT_UNAVAILABLE", "Biến thể sản phẩm hiện không còn được bán")


DEFAULT_DELIVERY_SLOTS = [
    "08:00-09:00",
    "09:00-10:00",
    "10:00-11:00",
    "11:00-12:00",
    "13:00-14:00",
    "14:00-15:00",
    "15:00-16:00",
    "16:00-17:00",
    "17:00-18:00",
    "18:00-19:00",
    "19:00-20:00",
    "20:00-21:00",
]


def normalize_slot(slot: str) -> str:
    import re
    slot = (slot or "").strip()
    match = re.fullmatch(r"(\d{2}):(\d{2})-(\d{2}):(\d{2})", slot)
    if not match:
        raise DeliveryValidationError("INVALID_SLOT", f"Slot không hợp lệ: {slot}")
    sh, sm, eh, em = map(int, match.groups())
    start, end = sh * 60 + sm, eh * 60 + em
    if sh > 23 or eh > 24 or sm > 59 or em > 59 or start >= end or end > 1440 or end - start != 60:
        raise DeliveryValidationError("INVALID_SLOT", f"Slot phải là khung 1 tiếng hợp lệ: {slot}")
    return slot


def validate_shop_delivery_hours(opening_time: str | None, closing_time: str | None, slot: str) -> None:
    normalized = normalize_slot(slot)
    if not opening_time or not closing_time:
        return
    try:
        opening = int(opening_time[:2]) * 60 + int(opening_time[3:5])
        closing = int(closing_time[:2]) * 60 + int(closing_time[3:5])
    except (TypeError, ValueError):
        raise DeliveryValidationError("INVALID_OPERATING_HOURS", "Giờ hoạt động của shop không hợp lệ")
    if opening >= closing or opening < 0 or closing > 24 * 60:
        raise DeliveryValidationError("INVALID_OPERATING_HOURS", "Giờ hoạt động của shop không hợp lệ")
    start = int(normalized[:2]) * 60 + int(normalized[3:5])
    end = int(normalized[6:8]) * 60 + int(normalized[9:11])
    if start < opening or end > closing:
        raise DeliveryValidationError("OUTSIDE_OPERATING_HOURS", f"Khung giờ {normalized} nằm ngoài giờ hoạt động của shop")


VIETNAM_TIME = timezone(timedelta(hours=7), "Asia/Ho_Chi_Minh")
DELIVERY_SLA = timedelta(minutes=120)


def delivery_sla_window(confirmed_at: datetime | None, delivery_type: str, *,
                        commercial_live: bool, delivery_date: date | None = None,
                        time_slot: str | None = None) -> tuple[datetime | None, datetime | None]:
    tracked_modes = {"STANDARD", "SCHEDULED", "EXPRESS", "FAST"} if commercial_live else {"STANDARD", "SCHEDULED"}
    if confirmed_at is None or delivery_type not in tracked_modes:
        return None, None
    if commercial_live and delivery_type in {"STANDARD", "SCHEDULED"} and delivery_date and time_slot:
        try:
            starts, ends = delivery_window(delivery_date, time_slot)
        except DeliveryValidationError:
            pass  # Some historical orders have no usable slot.
        else:
            if confirmed_at.tzinfo is None:
                return starts.replace(tzinfo=None), ends.replace(tzinfo=None)
            return starts, ends
    return confirmed_at, confirmed_at + DELIVERY_SLA


def delivery_window(delivery_date: date, time_slot: str) -> tuple[datetime, datetime]:
    slot = normalize_slot(time_slot)
    minutes = int(slot[:2]) * 60 + int(slot[3:5])
    start = (datetime.combine(delivery_date, time.min, VIETNAM_TIME) + timedelta(minutes=minutes)).astimezone(UTC)
    return start, start + timedelta(hours=1)


def compute_nearest_available_slot(capacity_map: Dict[str, int], requested_slot: str) -> Optional[str]:
    requested = requested_slot.strip()
    for slot in sorted(capacity_map, key=lambda value: int(value[:2]) * 60 + int(value[3:5])):
        if slot == requested:
            continue
        if capacity_map.get(slot, 0) > 0:
            return slot
    return None


def ensure_slot_capacity(capacity_map: Dict[str, int], slot: str) -> None:
    normalized = normalize_slot(slot)
    if capacity_map.get(normalized, 0) <= 0:
        replacement = compute_nearest_available_slot(capacity_map, normalized)
        raise DeliveryValidationError(
            "SLOT_FULL",
            f"Khung giờ {normalized} đã đầy.",
            suggestion={"replacement_slot": replacement} if replacement else None,
        )


def validate_inventory(product_variant, quantity: int) -> None:
    if quantity <= 0:
        raise DeliveryValidationError("INVALID_QUANTITY", "Số lượng phải lớn hơn 0")
    if getattr(product_variant, "stock_quantity", 0) < quantity:
        raise DeliveryValidationError("OUT_OF_STOCK", f"Không đủ tồn kho cho biến thể {product_variant.id}")


def validate_checkout(shop, product_variant, customer_address, slot: str, quantity: int, delivery_date) -> None:
    if getattr(shop, "status", "ACTIVE") != "ACTIVE":
        raise DeliveryValidationError("SHOP_INACTIVE", "Shop hiện không hoạt động")
    validate_inventory(product_variant, quantity)
    ensure_slot_capacity(getattr(shop, "capacity_by_slot", {}), slot)
