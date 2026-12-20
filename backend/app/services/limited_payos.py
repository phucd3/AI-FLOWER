"""Dedicated guarded LIVE payOS scope. The retained order is the one-use ticket."""

from fastapi import HTTPException
from sqlalchemy import text

from app import commercial_runtime
from app.config import settings

AMOUNT_VND = 2000


def configured() -> bool:
    return (settings.payos_limited_live_pilot_enabled and settings.commercial_live
            and settings.commercial_operational_guard_enabled and not settings.recovery_mode
            and not settings.demo_read_only)


def can_issue() -> bool:
    return (settings.payos_limited_live_create_enabled and settings.payos_limited_live_webhook_enabled
            and settings.payos_limited_live_reconcile_enabled)


def merchant_ready() -> bool:
    if (not configured() or settings.commercial_data_mode != 'LIVE'
            or not all(key.get_secret_value().strip() for key in
                       (settings.payos_client_id, settings.payos_api_key, settings.payos_checksum_key))):
        return False
    try:
        commercial_runtime.verify_environment(reuse_staging=settings.commercial_railway_reuse_staging)
    except RuntimeError:
        return False
    return True


def verified_database(db) -> bool:
    if not configured() or db.get_bind().dialect.name != 'postgresql' or settings.commercial_data_mode != 'LIVE':
        return False
    if db.scalar(text("SELECT to_regclass('public.limited_live_payos_pilot')")) is None:
        return False
    return db.scalar(text(
        "SELECT count(*)=1 AND bool_and(data_mode='LIVE') FROM public.commercial_provenance"
    )) is True


def verify_schema_ready(engine) -> None:
    with engine.connect() as connection:
        installed = connection.scalar(text("""
            SELECT has_table_privilege(to_regclass('public.limited_live_payos_pilot'), 'SELECT')
               AND has_table_privilege(to_regclass('public.limited_live_payos_pilot'), 'INSERT')
               AND NOT has_table_privilege(to_regclass('public.limited_live_payos_pilot'), 'UPDATE,DELETE,TRUNCATE,TRIGGER')
               AND NOT has_any_column_privilege(to_regclass('public.limited_live_payos_pilot'), 'UPDATE')
               AND EXISTS (SELECT 1 FROM pg_trigger
                            WHERE tgrelid=to_regclass('public.limited_live_payos_pilot')
                              AND tgname='limited_live_payos_pilot_immutable' AND tgenabled IN ('O','A'))
            """))
    if not installed:
        raise RuntimeError("Limited LIVE payOS requires the singleton migration and restricted runtime grants")


def order_allowed(db, order_id: int) -> bool:
    if not order_id or not verified_database(db):
        return False
    mode = settings.commercial_data_mode
    source = 'LIVE_OWNER_PILOT' if mode == 'LIVE' else 'TEST'
    return bool(db.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM public.limited_live_payos_pilot lp
            JOIN public.orders o ON o.id=lp.order_id
            JOIN public.payments p ON p.order_id=o.id
            WHERE lp.order_id=:order_id AND o.customer_id=lp.customer_id
              AND o.total_amount=:amount AND o.discount_amount=0 AND o.delivery_type<>'EXTERNAL'
              AND p.amount=:amount AND p.method='PAYOS'
              AND (SELECT count(*) FROM public.seller_orders s WHERE s.order_id=o.id)=1
              AND (SELECT count(*) FROM public.order_items i WHERE i.order_id=o.id)=1
              AND EXISTS (SELECT FROM public.order_items i WHERE i.order_id=o.id AND i.variant_id=lp.sku_id AND i.quantity=1)
              AND EXISTS (SELECT FROM public.commercial_order_origin x
                          WHERE x.order_id=o.id AND x.money_version=1
                            AND x.data_mode=:mode AND x.source=:source)
        )
        """), {'order_id': order_id, 'amount': AMOUNT_VND, 'mode': mode, 'source': source}))


def reconcile_order_id(db, user) -> int | None:
    if (not configured() or not settings.payos_limited_live_reconcile_enabled
            or user.role != 'ADMIN' or user.status != 'ACTIVE' or user.id not in settings.financial_admin_user_ids
            or not verified_database(db) or not merchant_ready()):
        return None
    from app.services.payment_attempts import payos_attempt, payos_schema_exists

    if not payos_schema_exists(db):
        return None
    order_id = db.scalar(text("SELECT order_id FROM public.limited_live_payos_pilot"))
    if order_allowed(db, order_id) and payos_attempt(db, order_id):
        return order_id
    return None


def checkout_customer(db, customer_id: int) -> bool:
    return (customer_id in settings.payos_pilot_customer_ids
            and customer_id in settings.commercial_owner_customer_ids
            and settings.commercial_checkout_available_for(customer_id)
            and verified_database(db))


def slot_used(db) -> bool:
    return bool(db.scalar(text("SELECT EXISTS (SELECT FROM public.limited_live_payos_pilot)")))


def register(db, order_id: int, customer_id: int) -> None:
    if (not checkout_customer(db, customer_id)
            or not can_issue()
            or order_id <= settings.payos_limited_live_after_order_id):
        raise HTTPException(409, "PAYOS_PILOT_WATERMARK")
    db.execute(text("""
        INSERT INTO public.limited_live_payos_pilot (order_id, customer_id, sku_id, watermark_order_id)
        VALUES (:order_id, :customer_id, :sku_id, :watermark)
        """), {'order_id': order_id, 'customer_id': customer_id, 'sku_id': settings.payos_pilot_sku_ids[0],
           'watermark': settings.payos_limited_live_after_order_id})


def require_single_line(items) -> None:
    if (len(items) != 1 or items[0].quantity != 1
            or items[0].variant_id not in settings.payos_pilot_sku_ids):
        raise HTTPException(409, "PAYOS_PILOT_SKU_NOT_ALLOWED")


def require_unsubsidized(*discounts_or_group_ids) -> None:
    if any(discounts_or_group_ids):
        raise HTTPException(422, 'Pilot VietQR dùng một sản phẩm nội thành, không áp dụng voucher hoặc điểm thưởng.')
