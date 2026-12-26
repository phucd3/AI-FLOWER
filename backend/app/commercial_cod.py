"""Service/deployment fence for prospective COD. Does not alter DB ACL/schema.

The release checkpoint fixes both UTC activation and the order-ID watermark.
Old/missing provenance and every non-COD order fail closed. No caller-supplied
payment description, timestamp, amount or user identifier establishes eligibility.
"""
from datetime import datetime, timezone
from fastapi import HTTPException
from sqlalchemy import select, text
from app.config import settings


def guarded():
    return settings.commercial_live and settings.commercial_operational_guard_enabled


def enabled():
    return (guarded() and settings.commercial_checkout_enabled and settings.commercial_cod_checkout_enabled
            and not settings.recovery_mode and not settings.demo_read_only
            and settings.commercial_cod_new_orders_from is not None
            and datetime.now(timezone.utc) >= settings.commercial_cod_new_orders_from)


def order_allowed(db, order_id, *, include_creating=True):
    if not enabled() or db.get_bind().dialect.name != 'postgresql':
        return False
    start, floor = settings.commercial_cod_new_orders_from, settings.commercial_cod_after_order_id
    if start is None or floor is None or order_id is None or order_id <= floor:
        return False
    if include_creating and order_id in db.info.get('cod_creating_orders', set()):
        return True  # Only the server checkout sets this; before_commit verifies the stored contract.
    row = db.execute(text("""
        SELECT o.created_at, p.method, x.data_mode, x.source, x.money_version,
               timezone('UTC', clock_timestamp()) AS now_utc
        FROM public.orders o JOIN public.payments p ON p.order_id=o.id
        JOIN public.commercial_order_origin x ON x.order_id=o.id WHERE o.id=:id
    """), {'id':order_id}).one_or_none()
    return _stored_order_allowed(row, start)


def _stored_order_allowed(row, start):
    if row is None or row.created_at is None or row.method != 'COD' or row.money_version != 1:
        return False
    sources = {'TEST'} if settings.commercial_data_mode == 'TEST' else {'LIVE_OWNER_PILOT','LIVE_CUSTOMER'}
    created = row.created_at.replace(tzinfo=timezone.utc) if row.created_at.tzinfo is None else row.created_at
    now = row.now_utc.replace(tzinfo=timezone.utc) if row.now_utc.tzinfo is None else row.now_utc
    return (row.data_mode == settings.commercial_data_mode and row.source in sources
            and start <= created <= now)


def allowed_orders(db, order_ids):
    """Read-only batch of the same persisted contract as order_allowed.

    Never accepts checkout's transient creating-order exception. This is for
    list projections only; mutation handlers retain their existing recheck.
    """
    if not enabled() or db.get_bind().dialect.name != 'postgresql':
        return set()
    start, floor = settings.commercial_cod_new_orders_from, settings.commercial_cod_after_order_id
    if start is None or floor is None:
        return set()
    ids = list({value for value in order_ids if value is not None and value > floor})
    if not ids:
        return set()
    from sqlalchemy import bindparam
    rows = db.execute(text("""
        SELECT o.id, o.created_at, p.method, x.data_mode, x.source, x.money_version,
               timezone('UTC', clock_timestamp()) AS now_utc
        FROM public.orders o JOIN public.payments p ON p.order_id=o.id
        JOIN public.commercial_order_origin x ON x.order_id=o.id WHERE o.id IN :ids
    """).bindparams(bindparam('ids', expanding=True)), {'ids': ids})
    return {row.id for row in rows if _stored_order_allowed(row, start)}


def require_order(db, order_id):
    if guarded() and not order_allowed(db, order_id):
        raise HTTPException(409, 'Hồ sơ ngoài phạm vi COD mới; giữ nguyên để đối soát.')


def resource_order(db, kind, resource_id):
    from app.models import Delivery, DeliveryEvent, DeliveryJob, Order, OrderItem, SellerOrder
    if kind == 'order':
        return resource_id
    if kind == 'item':
        return db.scalar(select(OrderItem.order_id).where(OrderItem.id == resource_id))
    stmt = select(SellerOrder.order_id)
    if kind == 'parcel':
        stmt = stmt.where(SellerOrder.id == resource_id)
    else:
        stmt = stmt.join(Delivery, Delivery.seller_order_id == SellerOrder.id).join(
            DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
        if kind == 'job':
            stmt = stmt.where(DeliveryJob.id == resource_id)
        elif kind == 'report':
            stmt = stmt.join(DeliveryEvent, DeliveryEvent.delivery_job_id == DeliveryJob.id).where(DeliveryEvent.id == resource_id)
        else:
            return None
    return db.scalar(stmt)


def require_resource(db, kind, resource_id):
    if guarded():
        require_order(db, resource_order(db, kind, resource_id))


def require_fulfillment_order(db, order_id):
    if not guarded():
        return
    from app.services import limited_payos

    if order_id is not None and limited_payos.fulfillment_order.get() == order_id:
        with db.no_autoflush:
            if limited_payos.paid_fulfillment_allowed(db, order_id,
                                                       review_return=limited_payos.review_return_only.get()):
                db.info['payos_pilot_fulfillment_order_id'] = order_id
                return
    require_order(db, order_id)


def require_fulfillment_resource(db, kind, resource_id):
    if guarded():
        with db.no_autoflush:
            require_fulfillment_order(db, resource_order(db, kind, resource_id))


def require_finance_closed():
    if guarded():
        raise HTTPException(403, 'Chức năng ví, hoàn tiền hoặc chi tiền này chưa được mở.')


def require_positive_parcels(remaining):
    if guarded():
        totals = {}
        for shop, amount in remaining.values():
            totals[shop] = totals.get(shop, 0) + amount
        if any(amount <= 0 for amount in totals.values()):
            raise HTTPException(409, 'COD hiện yêu cầu tiền hàng mỗi kiện lớn hơn 0đ. Hãy bỏ voucher giảm hết tiền hàng hoặc điều chỉnh giỏ hàng.')


def require_activation(db):
    if not enabled() or db.get_bind().dialect.name != 'postgresql':
        raise HTTPException(503, 'COD chưa đến thời điểm mở hoặc thiếu cổng an toàn.')
    now = db.scalar(text("SELECT timezone('UTC', clock_timestamp())"))
    if now.replace(tzinfo=timezone.utc) < settings.commercial_cod_new_orders_from:
        raise HTTPException(503, 'COD chưa đến thời điểm mở.')
