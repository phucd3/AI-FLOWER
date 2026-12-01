"""Currency boundary for Commercial orders created under the whole VND policy."""

from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings

VND = Decimal("1")
LEGACY_UNIT = Decimal("0.01")
MAX_ORDER_AMOUNT = Decimal("9999999999")


def quantum():
    return VND if settings.commercial_live else LEGACY_UNIT


def round_amount(amount: Decimal, unit: Decimal) -> Decimal:
    return amount.quantize(unit, rounding=ROUND_HALF_UP)


def discount_amount(amount: Decimal, ceiling: Decimal, unit: Decimal) -> Decimal:
    # Round the calculated benefit, but never round a configured cap up.
    return min(round_amount(amount, unit), ceiling.quantize(unit, rounding=ROUND_DOWN))


def allocate_discount(lines, subtotal: Decimal, discount: Decimal, unit: Decimal):
    """Allocate by stable line ID using rounded cumulative shares."""
    running = allocated = Decimal(0)
    shares = {}
    for item_id, gross in sorted(lines):
        running += gross
        cumulative = round_amount(discount * running / subtotal, unit)
        shares[item_id] = cumulative - allocated
        allocated = cumulative
    return shares


def is_whole(amount: Decimal) -> bool:
    return amount.is_finite() and amount == amount.to_integral_value()


def commission_base(customer_goods, platform_voucher, loyalty_by_line, eligible_voucher_lines, policy):
    if policy and policy["commission_basis"] == "SELLER_GOODS_BEFORE_COMMISSION":
        return customer_goods + platform_voucher + sum(amount for line, amount in loyalty_by_line.items()
                                                       if line in eligible_voucher_lines)
    return customer_goods


def uses_whole_vnd(db, order_id):
    if not settings.commercial_live or db.get_bind().dialect.name != "postgresql":
        return False
    version = db.scalar(text(
        "SELECT money_version FROM public.commercial_order_origin WHERE order_id = :order"
    ), {"order": order_id})
    return version == 1


def require_whole_for_order(db, order_id, *amounts):
    if any(not is_whole(amount) for amount in amounts) and uses_whole_vnd(db, order_id):
        raise HTTPException(422, "Số tiền phải là số nguyên VND theo chính sách của đơn này")
