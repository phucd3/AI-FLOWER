"""Dedicated guarded LIVE payOS scope. The retained order is the one-use ticket."""

from contextvars import ContextVar
from datetime import datetime, timezone
import json

from fastapi import HTTPException
from sqlalchemy import text

from app import commercial_runtime
from app.config import settings

REAPPROVAL_REQUIRED = "PAYOS_PILOT_REAPPROVAL_REQUIRED"
fulfillment_order = ContextVar("payos_pilot_fulfillment_order", default=None)
review_return_only = ContextVar("payos_pilot_review_return_only", default=False)


def configured() -> bool:
    return (settings.payos_limited_live_pilot_enabled and settings.commercial_live
            and settings.commercial_operational_guard_enabled and not settings.recovery_mode
            and not settings.demo_read_only)


def fresh_approval():
    approval = settings.payos_limited_live_quote
    if approval is not None and approval.expires_at > datetime.now(timezone.utc):
        return approval
    return None


def can_issue() -> bool:
    return (fresh_approval() is not None and settings.payos_limited_live_create_enabled and settings.payos_limited_live_webhook_enabled
            and settings.payos_limited_live_reconcile_enabled)


def merchant_ready() -> bool:
    if (not configured() or settings.commercial_data_mode != 'LIVE'
            or not all(key.get_secret_value().strip() for key in
                       (settings.payos_client_id, settings.payos_api_key, settings.payos_checksum_key))):
        return False
    try:
        if settings.commercial_runtime_platform == "SELF_HOSTED":
            commercial_runtime.verify_deployment(settings)
        else:
            commercial_runtime.verify_environment(reuse_staging=settings.commercial_railway_reuse_staging)
    except RuntimeError:
        return False
    return True


def verified_database(db) -> bool:
    if not configured() or db.get_bind().dialect.name != 'postgresql' or settings.commercial_data_mode != 'LIVE':
        return False
    if not db.scalar(text("""SELECT EXISTS (SELECT FROM pg_attribute
        WHERE attrelid=to_regclass('public.limited_live_payos_pilot') AND attname='approved_quote' AND NOT attisdropped)
        """)):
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
               AND EXISTS (SELECT 1 FROM pg_constraint
                            WHERE conrelid=to_regclass('public.limited_live_payos_pilot')
                              AND conname='limited_live_payos_quote_snapshot' AND convalidated)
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
              AND o.total_amount=lp.amount_vnd AND o.discount_amount=0 AND o.delivery_type<>'EXTERNAL'
              AND p.amount=lp.amount_vnd AND p.method='PAYOS'
              AND (lp.approved_quote IS NULL OR
                   (o.subtotal=(lp.approved_quote->>'goods_vnd')::integer
                    AND o.delivery_fee=(lp.approved_quote->>'freight_vnd')::integer
                    AND o.delivery_type=lp.approved_quote->>'delivery_type'
                    AND o.requested_delivery_date::text=lp.approved_quote->>'delivery_date'
                    AND o.requested_time_slot=lp.approved_quote->>'time_slot'
                    AND EXISTS (SELECT FROM public.seller_orders s WHERE s.order_id=o.id
                                AND s.shop_id=(lp.approved_quote->>'shop_id')::integer)))
              AND (SELECT count(*) FROM public.seller_orders s WHERE s.order_id=o.id)=1
              AND (SELECT count(*) FROM public.order_items i WHERE i.order_id=o.id)=1
              AND EXISTS (SELECT FROM public.order_items i WHERE i.order_id=o.id AND i.variant_id=lp.sku_id AND i.quantity=1)
              AND EXISTS (SELECT FROM public.commercial_order_origin x
                          WHERE x.order_id=o.id AND x.money_version=1
                            AND x.data_mode=:mode AND x.source=:source)
        )
        """), {'order_id': order_id, 'mode': mode, 'source': source}))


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


def paid_fulfillment_allowed(db, order_id, *, review_return=False) -> bool:
    if not settings.payos_limited_live_fulfillment_enabled or not order_allowed(db, order_id):
        return False
    from app.services.payment_attempts import payos_schema_exists

    return payos_schema_exists(db) and bool(db.scalar(text("""
        SELECT EXISTS (
            SELECT FROM public.limited_live_payos_pilot lp
            JOIN public.orders o ON o.id=lp.order_id AND o.payment_status='PAID'
            JOIN public.payments p ON p.order_id=lp.order_id AND p.method='PAYOS'
                AND p.status='PAID' AND p.paid_at IS NOT NULL
            JOIN public.external_payment_attempts a ON a.order_id=lp.order_id
                AND a.provider='PAYOS' AND a.status='PAID' AND a.provider_link_id IS NOT NULL
                AND a.amount_vnd=lp.amount_vnd AND p.transaction_code='PAYOS-' || a.reference
            JOIN public.external_payment_receipts r ON r.provider=a.provider AND r.attempt_id=a.id
                AND r.transaction_id=a.provider_transaction_id AND r.disposition='APPLIED'
                AND r.amount_vnd=lp.amount_vnd
            WHERE lp.order_id=:id AND lp.approved_quote IS NOT NULL
              AND NOT EXISTS (SELECT FROM public.order_items i WHERE i.order_id=o.id
                  AND i.inventory_reservation->>'source'='BATCH')
              AND EXISTS (SELECT FROM public.external_payment_receipts pending
                WHERE pending.attempt_id=a.id AND pending.disposition='REVIEW') = :review_return
              AND (NOT :review_return OR EXISTS (
                  SELECT FROM public.seller_orders s
                  JOIN public.deliveries d ON d.seller_order_id=s.id
                  JOIN public.delivery_jobs j ON j.delivery_id=d.id
                  WHERE s.order_id=o.id AND j.driver_id IS NOT NULL AND j.picked_up_at IS NOT NULL
                    AND j.status IN ('DRIVER_TO_CUSTOMER','ARRIVED_AT_CUSTOMER','RETURN_PENDING','FAILED')
              ))
        )
        """), {'id': order_id, 'review_return': review_return}))


def checkout_customer(db, customer_id: int) -> bool:
    return (customer_id in settings.payos_pilot_customer_ids
            and customer_id in settings.commercial_owner_customer_ids
            and settings.commercial_checkout_available_for(customer_id)
            and verified_database(db))


def slot_used(db) -> bool:
    return bool(db.scalar(text("SELECT EXISTS (SELECT FROM public.limited_live_payos_pilot)")))


def require_terms(items, *, address_id, delivery_type, delivery_date, time_slot):
    approval = fresh_approval()
    if not approval or (address_id, delivery_type, delivery_date, time_slot) != (
        approval.address_id, approval.delivery_type, approval.delivery_date, approval.time_slot
    ):
        raise HTTPException(409, REAPPROVAL_REQUIRED)
    require_single_line(items)
    if items[0].product.shop_id != approval.shop_id or items[0].variant.shipping_method == "EXTERNAL":
        raise HTTPException(409, REAPPROVAL_REQUIRED)
    return approval


def require_route_revisions(approval, destination_revision, pickup_revisions):
    if (destination_revision != approval.destination_revision
            or pickup_revisions != {approval.shop_id: approval.pickup_revision}):
        raise HTTPException(409, REAPPROVAL_REQUIRED)


def require_totals(approval, goods, freight, total):
    if (goods, freight, total) != (approval.goods_vnd, approval.freight_vnd, approval.amount_vnd):
        raise HTTPException(409, REAPPROVAL_REQUIRED)


def require_link_terms(db, order_id):
    approval = fresh_approval()
    record = db.execute(text("""
        SELECT approved_quote, quote_expires_at FROM public.limited_live_payos_pilot WHERE order_id=:order_id
        """), {'order_id': order_id}).one_or_none()
    if (not approval or not record or record.approved_quote != approval.model_dump(mode='json')
            or record.quote_expires_at is None or record.quote_expires_at <= datetime.now(timezone.utc)):
        raise HTTPException(409, REAPPROVAL_REQUIRED)
    return approval


def register(db, order_id: int, customer_id: int, approval, quote_expires_at) -> None:
    if (not checkout_customer(db, customer_id)
            or not can_issue()
            or order_id <= settings.payos_limited_live_after_order_id):
        raise HTTPException(409, "PAYOS_PILOT_WATERMARK")
    expiry = min(quote_expires_at, approval.expires_at)
    if expiry <= datetime.now(timezone.utc):
        raise HTTPException(409, REAPPROVAL_REQUIRED)
    db.execute(text("""
        INSERT INTO public.limited_live_payos_pilot
            (order_id, customer_id, sku_id, watermark_order_id, amount_vnd, approved_quote, quote_expires_at)
        VALUES (:order_id, :customer_id, :sku_id, :watermark, :amount, CAST(:approval AS jsonb), :expiry)
        """), {'order_id': order_id, 'customer_id': customer_id, 'sku_id': settings.payos_pilot_sku_ids[0],
           'watermark': settings.payos_limited_live_after_order_id, 'amount': approval.amount_vnd,
           'approval': json.dumps(approval.model_dump(mode='json')), 'expiry': expiry})


def require_single_line(items) -> None:
    if (len(items) != 1 or items[0].quantity != 1
            or items[0].variant_id not in settings.payos_pilot_sku_ids
            or items[0].option_ids or items[0].custom_unit_price is not None):
        raise HTTPException(409, "PAYOS_PILOT_SKU_NOT_ALLOWED")


def require_unsubsidized(*discounts_or_group_ids) -> None:
    if any(discounts_or_group_ids):
        raise HTTPException(422, 'Pilot VietQR dùng một sản phẩm nội thành, không áp dụng voucher hoặc điểm thưởng.')
