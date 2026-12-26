from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_, Date, case, cast, func, literal_column, select, text

from app.models import AvailabilityCalendar, Delivery, DeliverySlot, InventoryBatch, ProductVariant, Shop
from app.services.delivery_service import VIETNAM_TIME


def business_date(instant=None):
    return (instant or datetime.now(timezone.utc)).astimezone(VIETNAM_TIME).date()


def has_open_variant_orders(db, variant_id):
    from app.models import OrderItem, SellerOrder

    # Failed parcels can still return stock or be delivered again.
    return db.scalar(select(OrderItem.id).join(SellerOrder, (
        SellerOrder.order_id == OrderItem.order_id
    ) & (SellerOrder.shop_id == OrderItem.shop_id)).where(
        OrderItem.variant_id == variant_id,
        SellerOrder.status.not_in(("DELIVERED", "CANCELLED")),
    ).limit(1)) is not None


def require_batch_transition(db, variant):
    if db.scalar(select(InventoryBatch.id).where(InventoryBatch.variant_id == variant.id).limit(1)):
        return
    if variant.stock_quantity or has_open_variant_orders(db, variant.id):
        raise InventoryReservationError(
            "DIRECT_STOCK_REMAINS", "Cần xử lý tồn trực tiếp và các đơn đang mở trước khi chuyển sang quản lý theo lô."
        )


class InventoryReservationError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message


def consume_stock(variant: Any, quantity: int) -> Any:
    if quantity <= 0:
        raise InventoryReservationError("INVALID_QUANTITY", "Số lượng phải lớn hơn 0")
    if not getattr(variant, "is_active", True):
        raise InventoryReservationError("VARIANT_UNAVAILABLE", "Biến thể sản phẩm hiện không còn được bán")
    if getattr(variant, "stock_quantity", 0) < quantity:
        raise InventoryReservationError("OUT_OF_STOCK", f"Không đủ tồn kho cho biến thể {getattr(variant, 'id', 'unknown')}")
    variant.stock_quantity -= quantity
    return variant


def validate_sale_date(variant, sale_date, expires_at, *, today=None):
    today = today or business_date()
    if variant.availability_type == 'SAME_DAY':
        if sale_date is None or sale_date < today or sale_date > expires_at:
            raise InventoryReservationError('INVALID_SALE_DATE','Chọn ngày bán chưa qua và không sau hạn dùng cho lô hoa trong ngày.')
    elif sale_date is not None:
        raise InventoryReservationError('INVALID_SALE_DATE','Ngày bán của lô chỉ áp dụng cho SKU hoa trong ngày.')


def batch_sale_eligible(batch, variant, on_date, *, today=None):
    today = today or business_date()
    sale_day = getattr(batch,'sale_date',None)
    return (batch.status == 'ACTIVE' and batch.expires_at >= on_date
            and (sale_day == today if getattr(variant,'availability_type',None)=='SAME_DAY'
                 else sale_day is None or sale_day == today))


def batch_sale_clause(variant, *, today=None):
    today = today or business_date()
    return (InventoryBatch.sale_date == today if getattr(variant,'availability_type',None)=='SAME_DAY'
            else or_(InventoryBatch.sale_date.is_(None), InventoryBatch.sale_date == today))


def sellable_stock(variant, on_date: date):
    batches = getattr(variant, "inventory_batches", ())
    if batches:
        return sum(batch.available_quantity for batch in batches
                   if batch_sale_eligible(batch,variant,on_date))
    return 0 if getattr(variant,'availability_type',None)=='SAME_DAY' else variant.stock_quantity


def reserve_variant_stock(db, variant_id: int, quantity: int, required_date: date | None = None, *, allocation=None):
    if db is None:
        raise InventoryReservationError(
            "DB_REQUIRED",
            "Database session là bắt buộc để kiểm tra tồn kho.",
        )

    variant = db.execute(
        select(ProductVariant)
        .where(ProductVariant.id == variant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not variant:
        raise InventoryReservationError("VARIANT_NOT_FOUND", "Biến thể không tồn tại")
    from app.config import settings
    if settings.commercial_live and required_date is not None:
        earliest = business_date() + timedelta(days=max(variant.minimum_preorder_days or 0,variant.preparation_time_days or 0))
        if required_date < earliest:
            raise InventoryReservationError('DELIVERY_DATE_CHANGED','Ngày giao không còn đáp ứng ngày bán hoặc thời gian chuẩn bị. Hãy chọn lại ngày giao.')
    if not variant.is_active:
        raise InventoryReservationError("VARIANT_UNAVAILABLE", "Biến thể sản phẩm hiện không còn được bán")
    if quantity <= 0:
        raise InventoryReservationError("INVALID_QUANTITY", "Số lượng phải lớn hơn 0")
    if variant.availability_type in {"PRE_ORDER","MADE_TO_ORDER"}:
        if allocation is not None:
            allocation.update(source="PRE_ORDER", stock_quantity=0)
        return variant
    if variant.availability_type == "SAME_DAY" or (db.scalar(select(func.count(InventoryBatch.id)).where(InventoryBatch.variant_id == variant_id)) or 0):
        lots = []
        reserve_variant_batches(db, variant, quantity, required_date=required_date, lots=lots)
        if allocation is not None:
            allocation.update(source="BATCH", stock_quantity=quantity, lots=lots)
    else:
        consume_stock(variant, quantity)
        # The next cart line can reload this same locked row with autoflush disabled.
        if allocation is not None:
            allocation.update(source="VARIANT", stock_quantity=quantity)
    db.flush()
    return variant


def reserve_variant_batches(db, variant: ProductVariant, quantity: int, required_date: date | None = None, *, lots=None):
    if quantity <= 0:
        raise InventoryReservationError("INVALID_QUANTITY", "Số lượng phải lớn hơn 0")
    earliest_usable_date = required_date or business_date()
    order = (InventoryBatch.expires_at.asc(), InventoryBatch.received_at.asc(), InventoryBatch.id.asc())
    try:
        dialect = db.get_bind().dialect.name
    except (AttributeError, TypeError):
        dialect = None
    if dialect == "postgresql" and db.scalar(text(
            "SELECT to_regclass('public.inventory_lot_details') IS NOT NULL")):
        # Fresh flowers use FEFO. Preserved/silk lots use FIFO; legacy lots with
        # no costing metadata retain the prior FEFO behavior.
        policy = literal_column(
            "(SELECT shelf_policy FROM public.inventory_lot_details "
            "WHERE batch_id = inventory_batches.id)"
        )
        long_life = policy == "LONG_LIFE"
        policy_day = case((long_life, cast(InventoryBatch.received_at, Date)),
                          else_=InventoryBatch.expires_at)
        order = (
            case((long_life, 1), else_=0).asc(),
            policy_day.asc(),
            InventoryBatch.received_at.asc(),
            InventoryBatch.id.asc(),
        )
    batches = db.scalars(
        select(InventoryBatch)
        .where(
            InventoryBatch.variant_id == variant.id,
            InventoryBatch.status == "ACTIVE",
            InventoryBatch.expires_at >= earliest_usable_date,
            batch_sale_clause(variant),
            InventoryBatch.available_quantity > 0,
        )
        .order_by(*order)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    remaining = quantity
    for batch in batches:
        taken = min(batch.available_quantity, remaining)
        batch.available_quantity -= taken
        if lots is not None and taken:
            lots.append({"batch_id": batch.id, "quantity": taken, **({"sale_date": batch.sale_date.isoformat()} if getattr(batch,'sale_date',None) else {})})
        remaining -= taken
        if batch.available_quantity == 0:
            batch.status = "DEPLETED"
        if remaining == 0:
            return batches
    raise InventoryReservationError(
        "OUT_OF_STOCK",
        f"Không đủ tồn kho theo lô cho biến thể {variant.id}",
    )


def reserve_variant_capacity(db, variant_id: int, delivery_date: date, quantity: int = 1):
    if db is None:
        raise InventoryReservationError(
            "DB_REQUIRED",
            "Database session là bắt buộc để kiểm tra capacity.",
        )
    if quantity <= 0:
        raise InventoryReservationError("INVALID_QUANTITY", "Số lượng phải lớn hơn 0")

    from app.config import settings
    variant=None
    if settings.commercial_live:
        variant=db.get(ProductVariant,variant_id,with_for_update=True,populate_existing=True)
        if variant is None:raise InventoryReservationError('VARIANT_NOT_FOUND','Không tìm thấy SKU để giữ công suất.')
    calendar = db.execute(
        select(AvailabilityCalendar)
        .where(
            AvailabilityCalendar.variant_id == variant_id,
            AvailabilityCalendar.available_date == delivery_date,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if not calendar:
        from app.config import settings
        if settings.commercial_live:
            variant = db.get(ProductVariant,variant_id)
            if variant and variant.availability_type in {'PRE_ORDER','MADE_TO_ORDER'}:
                raise InventoryReservationError('CALENDAR_MISSING','Shop chưa xác nhận công suất cho ngày giao này.')
        return None
    if variant:
        recorded_mode=getattr(calendar,'sale_mode',None)
        if (variant.availability_type=='MADE_TO_ORDER' and recorded_mode!='MADE_TO_ORDER') or recorded_mode and recorded_mode!=variant.availability_type:
            raise InventoryReservationError('CALENDAR_MISSING','Shop cần xác nhận công suất cho đúng hình thức bán của SKU.')
    if calendar.is_closed or calendar.capacity - calendar.reserved_quantity < quantity:
        raise InventoryReservationError("CAPACITY_EXCEEDED", "Capacity của ngày giao hàng đã đầy")
    calendar.reserved_quantity += quantity
    return calendar


def reserve_delivery_slot_capacity(db, shop_id: int, delivery_date: date, slot: str, quantity: int = 1, delivery_type: str = "STANDARD"):
    if db is None:
        raise InventoryReservationError(
            "DB_REQUIRED",
            "Database session là bắt buộc để kiểm tra khả năng giao hàng.",
        )

    shop = db.execute(
        select(Shop).where(Shop.id == shop_id).with_for_update()
    ).scalar_one_or_none()
    if not shop:
        raise InventoryReservationError("SHOP_NOT_FOUND", "Shop không tồn tại")

    configured = db.execute(select(DeliverySlot).where(DeliverySlot.shop_id == shop.id, DeliverySlot.time_slot == slot).with_for_update()).scalar_one_or_none()
    # Legacy/fake sessions used by callers that only expose Shop have no slot
    # rows; production PostgreSQL always has seeded rows for active shops.
    legacy_session = configured is not None and not isinstance(configured, DeliverySlot)
    if legacy_session:
        configured = None
    if configured is None and not legacy_session:
        raise InventoryReservationError("SLOT_UNAVAILABLE", "Khung giờ này không được cấu hình hoặc đã tắt cho shop")
    if configured is not None and not configured.is_active:
        raise InventoryReservationError("SLOT_UNAVAILABLE", "Khung giờ này không được cấu hình hoặc đã tắt cho shop")

    capacity = int((configured.capacity if configured else None) or getattr(shop, "hourly_delivery_capacity", 5) or 5)
    reserved = db.scalar(
        select(func.count(Delivery.id))
        .where(
            Delivery.shop_id == shop.id,
            Delivery.delivery_date == delivery_date,
            Delivery.time_slot == slot,
            Delivery.status.notin_(["CANCELLED", "DELIVERED"]),
        )
    ) or 0

    if reserved + quantity > capacity:
        raise InventoryReservationError(
            "SLOT_FULL",
            f"Khung giờ {slot} đã đầy. Còn lại {max(capacity - reserved, 0)} chỗ.",
        )
    if delivery_type == "EXPRESS":
        express_reserved = db.scalar(select(func.count(Delivery.id)).where(
            Delivery.shop_id == shop.id, Delivery.delivery_date == delivery_date,
            Delivery.delivery_type == "EXPRESS", Delivery.status.notin_(["CANCELLED", "DELIVERED"])
        )) or 0
        if express_reserved + quantity > int(getattr(shop, "express_capacity", 5) or 5):
            raise InventoryReservationError("SLOT_FULL", "Đã đạt công suất giao Express của shop")
    return {"shop_id": shop.id, "reserved": reserved + quantity, "capacity": capacity}


def reserved_item_available(db, item, variant, delivery_date):
    """The pilot owns its reservation, including the last unit in a lot."""
    reservation = item.inventory_reservation or {}
    if reservation.get("released") or item.quantity != 1:
        return False
    earliest = business_date() + timedelta(days=max(variant.minimum_preorder_days or 0, variant.preparation_time_days or 0))
    if not variant.is_active or delivery_date < earliest:
        return False
    source = reservation.get("source")
    preorder = variant.availability_type in {"PRE_ORDER", "MADE_TO_ORDER"}
    calendar_id = reservation.get("calendar_id")
    if calendar_id is not None:
        calendar = db.get(AvailabilityCalendar, calendar_id, with_for_update={"read": True}, populate_existing=True)
        if (not calendar or calendar.variant_id != variant.id or calendar.available_date != delivery_date
                or calendar.is_closed or not 1 <= calendar.reserved_quantity <= calendar.capacity
                or (calendar.sale_mode is not None and calendar.sale_mode != variant.availability_type)
                or (variant.availability_type == "MADE_TO_ORDER" and calendar.sale_mode != variant.availability_type)):
            return False
    if preorder:
        return source == "PRE_ORDER" and calendar_id is not None
    if reservation.get("stock_quantity") != 1:
        return False
    if source == "VARIANT":
        return variant.availability_type != "SAME_DAY"
    lots = reservation.get("lots") or []
    if source != "BATCH" or len(lots) != 1 or lots[0].get("quantity") != 1:
        return False
    lot = db.get(InventoryBatch, lots[0].get("batch_id"), with_for_update={"read": True}, populate_existing=True)
    if not lot or lot.variant_id != variant.id or lot.status not in {"ACTIVE", "DEPLETED"} or lot.expires_at < delivery_date:
        return False
    return (variant.availability_type != "SAME_DAY"
            or lot.sale_date is not None and lot.sale_date.isoformat() == lots[0].get("sale_date"))


def reconciliation_error():
    return InventoryReservationError("STOCK_RECONCILIATION_REQUIRED", "Cần đối soát nguồn tồn kho trước khi hủy đơn.")


def release_variant_stock(db, variant_id: int, quantity: int, allocation=None):
    """Return only stock actually reserved by this line."""
    if db is None or quantity <= 0:
        return
    variant = db.scalar(select(ProductVariant).where(ProductVariant.id == variant_id)
                        .with_for_update().execution_options(populate_existing=True))
    if not variant:
        raise reconciliation_error()
    if allocation is None:
        # Older MTO orders consumed physical stock; only new explicit source
        # snapshots can establish that there are no physical units to return.
        if variant.availability_type == "PRE_ORDER":
            return
        batches = db.scalars(select(InventoryBatch).where(InventoryBatch.variant_id == variant_id)
                             .order_by(InventoryBatch.id).with_for_update()).all()
        if len(batches) > 1:
            raise reconciliation_error()
        if not batches:
            variant.stock_quantity += quantity
            db.flush()
            return
        lots = [{"batch_id": batches[0].id, "quantity": quantity}]
    else:
        source = allocation.get("source")
        reserved = allocation.get("stock_quantity")
        if source == "PRE_ORDER" and reserved == 0:
            return
        if reserved != quantity:
            raise reconciliation_error()
        if source == "VARIANT":
            variant.stock_quantity += quantity
            db.flush()
            return
        if source != "BATCH":
            raise reconciliation_error()
        lots = allocation.get("lots")
    if not isinstance(lots, list) or not lots:
        raise reconciliation_error()
    amounts = {}
    for lot in lots:
        if not isinstance(lot, dict):
            raise reconciliation_error()
        batch_id, amount = lot.get("batch_id"), lot.get("quantity")
        if type(batch_id) is not int or batch_id in amounts or type(amount) is not int or amount <= 0:
            raise reconciliation_error()
        amounts[batch_id] = amount
    if sum(amounts.values()) != quantity:
        raise reconciliation_error()
    batches = db.scalars(select(InventoryBatch).where(InventoryBatch.variant_id == variant_id,
                         InventoryBatch.id.in_(amounts)).order_by(InventoryBatch.id)
                         .with_for_update().execution_options(populate_existing=True)).all()
    if len(batches) != len(amounts):
        raise reconciliation_error()
    for batch in batches:
        room = batch.quantity - batch.available_quantity - (batch.wasted_quantity or 0)
        if room < amounts[batch.id] or batch.status not in {"ACTIVE", "DEPLETED", "EXPIRED", "WASTED", "SALE_CLOSED"}:
            raise reconciliation_error()
    for batch in batches:
        amount = amounts[batch.id]
        if batch.expires_at < business_date() or batch.status in {"EXPIRED", "WASTED"}:
            batch.wasted_quantity = (batch.wasted_quantity or 0) + amount
        else:
            batch.available_quantity += amount
            if getattr(batch,'sale_date',None) and batch.sale_date < business_date():
                # Return physical units without relisting a closed sale or
                # silently converting still-fresh flowers into financial waste.
                batch.status = 'SALE_CLOSED'
            elif batch.status == "DEPLETED":
                batch.status = "ACTIVE"
    # Another item in this order may release into the same lot before commit.
    db.flush()


def release_variant_capacity(db, variant_id: int, delivery_date: date, quantity: int = 1):
    """Rollback reserved availability calendar capacity for a variant."""
    if db is None or quantity <= 0:
        return
    calendar = db.execute(
        select(AvailabilityCalendar)
        .where(
            AvailabilityCalendar.variant_id == variant_id,
            AvailabilityCalendar.available_date == delivery_date,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if calendar:
        calendar.reserved_quantity = max(0, calendar.reserved_quantity - quantity)


def _require_inventory_release_order(db, order_id):
    from app.commercial_cod import require_order
    from app.services.payos_orders import guarded_pilot_order_id_allowed

    # Only the validated pre-payment pilot cancellation owns this transaction scope.
    if db.info.get('payos_pilot_cancel_order_id') != order_id or not guarded_pilot_order_id_allowed(db, order_id):
        require_order(db, order_id)


def release_item_reservation(db, item, delivery_date):
    _require_inventory_release_order(db, item.order_id)
    allocation = item.inventory_reservation
    if isinstance(allocation,dict) and 'calendar_date' in allocation:
        try:delivery_date=date.fromisoformat(allocation['calendar_date'])
        except (TypeError,ValueError):raise reconciliation_error() from None
    if allocation is not None and not isinstance(allocation, dict):
        raise reconciliation_error()
    if allocation is not None and allocation.get("released"):
        return
    release_variant_stock(db, item.variant_id, item.quantity, allocation)
    if allocation is None:
        if delivery_date:
            release_variant_capacity(db, item.variant_id, delivery_date, item.quantity)
        return
    if "calendar_id" not in allocation:
        raise reconciliation_error()
    if allocation["calendar_id"] is not None:
        calendar = db.scalar(select(AvailabilityCalendar).where(
            AvailabilityCalendar.id == allocation["calendar_id"], AvailabilityCalendar.variant_id == item.variant_id,
            AvailabilityCalendar.available_date == delivery_date).with_for_update())
        if calendar is None or calendar.reserved_quantity < item.quantity:
            raise reconciliation_error()
        calendar.reserved_quantity -= item.quantity
    item.inventory_reservation = {**allocation, "released": True}


def release_order_reservations(db, order, previously_cancelled_shops=()) -> None:
    """Release inventory and calendar reservations for all items of an order."""
    if not order or not getattr(order, "items", None):
        return
    _require_inventory_release_order(db, order.id)
    delivery_date = getattr(order, "requested_delivery_date", None)
    for item in order.items:
        if item.shop_id in previously_cancelled_shops:
            continue
        release_item_reservation(db, item, delivery_date)

