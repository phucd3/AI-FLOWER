"""Pure helpers for the admin summary's paid-completion cohort.

These helpers deliberately do not access the database or infer a currency.
"""

from collections import Counter
from decimal import Decimal, InvalidOperation

VERIFIED_PAID_STATUS = "PAID"
EXPECTED_UNPAID_STATUS = "UNPAID"
EXPECTED_PENDING_STATUS = "PENDING"
COMPLETED_ORDER_STATUS = "DELIVERED"


def classify_payment_pair(order_payment_status, payment_status):
    """Return VERIFIED_PAID, EXPECTED_PENDING, or REVIEW for the two status fields."""
    order_state = (order_payment_status or "").upper()
    payment_state = (payment_status or "").upper()
    if order_state == VERIFIED_PAID_STATUS and payment_state == VERIFIED_PAID_STATUS:
        return "VERIFIED_PAID"
    if order_state == EXPECTED_UNPAID_STATUS and payment_state == EXPECTED_PENDING_STATUS:
        return "EXPECTED_PENDING"
    return "REVIEW"


def completed_paid_order_ids(order_rows):
    """Select delivered orders whose Order and Payment statuses both say PAID."""
    return tuple(
        row["order_id"]
        for row in order_rows
        if row.get("order_id") is not None
        and (row.get("order_status") or "").upper() == COMPLETED_ORDER_STATUS
        and classify_payment_pair(
            row.get("order_payment_status"), row.get("payment_status")
        )
        == "VERIFIED_PAID"
    )


def calculate_monetary_metrics(order_rows, expected_currency_code=None):
    """Calculate gross order totals and AOV only for one explicitly known currency.

    Order rows must already be restricted to the intended completed-paid cohort.
    Missing or inconsistent amount/currency data suppresses both values.
    """
    unavailable = {
        "available": False,
        "currency_code": None,
        "gmv": None,
        "average_order_value": None,
        "order_count": len(order_rows),
        "reason": None,
    }
    if not expected_currency_code:
        unavailable["reason"] = "CURRENCY_UNCONFIRMED"
        return unavailable
    if not order_rows:
        return {
            "available": True,
            "currency_code": expected_currency_code,
            "gmv": Decimal("0"),
            "average_order_value": None,
            "order_count": 0,
            "reason": None,
        }

    seen_ids = set()
    amounts = []
    for row in order_rows:
        order_id = row.get("order_id")
        if order_id is None or order_id in seen_ids:
            unavailable["reason"] = "MISSING_OR_DUPLICATE_ORDER_ID"
            return unavailable
        seen_ids.add(order_id)
        if row.get("currency_code") != expected_currency_code:
            unavailable["reason"] = "MISSING_OR_MIXED_CURRENCY"
            return unavailable
        try:
            amount = Decimal(str(row.get("amount")))
        except (InvalidOperation, TypeError, ValueError):
            unavailable["reason"] = "MISSING_OR_INVALID_AMOUNT"
            return unavailable
        if not amount.is_finite() or amount < 0:
            unavailable["reason"] = "MISSING_OR_INVALID_AMOUNT"
            return unavailable
        amounts.append(amount)

    gmv = sum(amounts, Decimal("0"))
    return {
        "available": True,
        "currency_code": expected_currency_code,
        "gmv": gmv,
        "average_order_value": gmv / len(amounts),
        "order_count": len(amounts),
        "reason": None,
    }


def aggregate_top_products(item_rows, eligible_order_ids, limit=5):
    """Aggregate quantities by product ID; return None if an eligible row is unsafe."""
    eligible_ids = set(eligible_order_ids) if eligible_order_ids is not None else None
    quantities = {}
    names = {}
    for row in item_rows:
        if eligible_ids is not None and row.get("order_id") not in eligible_ids:
            continue
        product_id = row.get("product_id")
        product_name = (row.get("product_name") or "").strip()
        try:
            quantity = Decimal(str(row.get("quantity")))
        except (InvalidOperation, TypeError, ValueError):
            return None
        if (
            product_id is None
            or not product_name
            or not quantity.is_finite()
            or quantity <= 0
            or quantity != quantity.to_integral_value()
        ):
            return None
        quantities[product_id] = quantities.get(product_id, 0) + int(quantity)
        names.setdefault(product_id, Counter())[product_name] += 1

    ordered = sorted(quantities, key=lambda pid: (-quantities[pid], str(pid)))[:limit]
    return [
        {
            "product_id": product_id,
            "product_name": min(
                names[product_id],
                key=lambda name: (-names[product_id][name], name),
            ),
            "quantity": quantities[product_id],
        }
        for product_id in ordered
    ]
