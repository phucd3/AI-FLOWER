"""Admission policy for newly created Commercial orders."""

from fastapi import HTTPException
from sqlalchemy import text

from app.commercial_runtime import RUNTIME_ROLE
from app.config import settings

MIN_ORDER_PAYABLE_VND = 1000
POLICY_VERSION = "COMMERCIAL_MIN_PAYABLE_V1"


def verify_schema_ready(engine):
    with engine.connect() as connection:
        installed = connection.scalar(text("""
            SELECT to_regclass('public.commercial_order_minimum_payable') IS NOT NULL
               AND has_table_privilege(to_regclass('public.commercial_order_minimum_payable'), 'SELECT')
               AND has_table_privilege(to_regclass('public.commercial_order_minimum_payable'), 'INSERT')
               AND EXISTS (SELECT 1 FROM pg_trigger
                            WHERE tgrelid = to_regclass('public.commercial_order_origin')
                              AND tgname = 'commercial_order_minimum_payable_insert'
                              AND tgenabled IN ('O', 'A') AND tgdeferrable AND tginitdeferred)
               AND EXISTS (SELECT 1 FROM pg_trigger
                            WHERE tgrelid = to_regclass('public.commercial_order_minimum_payable')
                              AND tgname = 'commercial_order_minimum_payable_immutable'
                              AND tgenabled IN ('O', 'A'))
        """))
    if not installed:
        raise RuntimeError("Commercial checkout requires the minimum payable migration and active guards.")


def minimum_for(payment_method):
    if not settings.commercial_live:
        return None
    if payment_method == "PAYOS":
        return max(MIN_ORDER_PAYABLE_VND, settings.payos_verified_min_order_vnd or 0)
    return MIN_ORDER_PAYABLE_VND


def exact_payos_pilot_amount():
    if settings.payos_limited_live_pilot_enabled:
        return None
    floor = minimum_for("PAYOS")
    if (not settings.commercial_public_payos_enabled and floor is not None
            and floor > MIN_ORDER_PAYABLE_VND and settings.commercial_payos_max_order_vnd == floor):
        return floor
    return None


def voucher_minimum_for(payment_method):
    if payment_method == "PAYOS" and exact_payos_pilot_amount() is not None:
        return MIN_ORDER_PAYABLE_VND
    return minimum_for(payment_method)


def require_exact_payos_pilot_amount(total):
    expected = exact_payos_pilot_amount()
    if expected is not None and total != expected:
        raise HTTPException(409, {
            "message": "PAYOS_PILOT_EXACT_AMOUNT_REQUIRED", "minimum_payable_vnd": expected,
        })


def require_minimum(total, minimum):
    if minimum is not None and total < minimum:
        raise HTTPException(409, {"message": "CHECKOUT_MINIMUM_PAYABLE", "minimum_payable_vnd": minimum})


def limit_goods_discount(subtotal, net_freight, discount, minimum, *, allow_partial=True):
    if minimum is None:
        return discount
    require_minimum(subtotal + net_freight, minimum)
    budget = subtotal - max(0, minimum - net_freight)
    if discount > budget and not allow_partial:
        raise HTTPException(409, {"message": "CHECKOUT_VOUCHER_MINIMUM_CONFLICT", "minimum_payable_vnd": minimum})
    return min(discount, budget)


def quote_fields(payment_method, *, adjusted=False):
    minimum = minimum_for(payment_method)
    if minimum is None:
        return {}
    return {
        "minimum_payable_vnd": minimum,
        "minimum_payable_policy_version": POLICY_VERSION,
        "voucher_discount_adjusted": adjusted,
    }


def snapshot(db, order, payment_method, *, voucher_adjusted, goods_discount, loyalty_discount):
    minimum = minimum_for(payment_method)
    if minimum is None or db.get_bind().dialect.name != "postgresql":
        return
    installed, enforced = db.execute(text("""
        SELECT to_regclass('public.commercial_order_minimum_payable') IS NOT NULL, current_user = :runtime_role
    """), {"runtime_role": RUNTIME_ROLE}).one()
    if not installed and enforced:
        raise HTTPException(503, "CHECKOUT_MINIMUM_PAYABLE_SCHEMA_UNAVAILABLE")
    if not installed:
        # Older non-runtime fixtures exercise checkout against their own schema.
        return
    db.execute(text("""
        INSERT INTO public.commercial_order_minimum_payable
            (order_id, policy_version, minimum_vnd, payment_method, payable_vnd, goods_discount_vnd,
             loyalty_discount_vnd, net_freight_vnd, voucher_adjusted)
        VALUES (:order_id, :policy, :minimum, :method, :payable, :goods_discount,
                :loyalty_discount, :net_freight, :adjusted)
    """), {"order_id": order.id, "policy": POLICY_VERSION, "minimum": minimum, "method": payment_method,
           "payable": order.total_amount, "goods_discount": goods_discount, "loyalty_discount": loyalty_discount,
           "net_freight": order.delivery_fee, "adjusted": voucher_adjusted})
