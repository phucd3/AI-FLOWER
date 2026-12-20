"""Commercial point discounts on merchandise remaining after the voucher."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import text

from app.services import commercial_loyalty as loyalty
from app.services.commercial_money import VND, allocate_discount


@dataclass
class Allocation:
    parcel_points: dict = field(default_factory=dict)
    item_vnd: dict = field(default_factory=dict)


def _shops(lines):
    shops = defaultdict(dict)
    for line, (shop, amount) in lines.items():
        shops[shop][line] = amount
    return shops


def point_limit(lines, rate, percent, available):
    goods = sum((amount for _, amount in lines.values()), Decimal(0))
    # A parcel is independently payable/refundable. Each held point must belong to one parcel.
    capacity = sum(int(sum(items.values()) // rate) for items in _shops(lines).values())
    return min(capacity, available, int(goods * percent // (100 * rate)))


def allocate(lines, points, rate):
    plan = Allocation()
    if not points:
        return plan
    shops = _shops(lines)
    capacity = {shop: sum(items.values()) // rate for shop, items in shops.items()}
    total = sum(capacity.values())
    if points > total:
        raise HTTPException(409, "Tiền hàng còn lại không đủ để phân bổ điểm")
    shares = allocate_discount(capacity.items(), total, Decimal(points), VND)
    for shop, count in shares.items():
        if count:
            plan.parcel_points[shop] = int(count)
            items = shops[shop]
            plan.item_vnd.update(allocate_discount(items.items(), sum(items.values()), count * rate, VND))
    return plan


@dataclass
class Redemption:
    policy: object = None
    points: int = 0
    rate: int = 0
    limit: int = 0
    plan: Allocation = field(default_factory=Allocation)

    @property
    def discount(self):
        return self.points * self.rate


def price(db, customer, points, lines, *, lock=False):
    if type(points) is not int or not 0 <= points <= 9_999_999_999:
        raise HTTPException(422, "Số điểm phải là số nguyên không âm")
    policy = None
    if loyalty.enabled(db):
        if lock:
            # Compatible with other checkouts, exclusive against CRM policy approval.
            db.execute(text("SELECT pg_advisory_xact_lock_shared(414914080, 1)"))
        policy = loyalty.active_policy(db)
    if policy is None:
        if points:
            raise HTTPException(409, "Chương trình điểm thưởng chưa được duyệt")
        return Redemption()
    terms = policy.policy_json
    rate = terms["redeem_vnd"]
    available = loyalty.account_from_rows(loyalty.history(db, customer), loyalty.utcnow()).available
    limit = point_limit(lines, rate, terms["max_redeem_percent"], available)
    if points > limit:
        raise HTTPException(409, f"Đơn này chỉ được đổi tối đa {limit} điểm")
    return Redemption(policy, points, rate, limit, allocate(lines, points, rate))


def reserve(db, order, redemption, parcels, items, *, capture):
    if not redemption.points:
        return
    from app.commercial_cod import require_order
    require_order(db, order.id)
    policy_id = redemption.policy.id
    db.flush()
    db.execute(text("""
        INSERT INTO public.commercial_loyalty_checkout (order_id, policy_id, points, rate_vnd, discount_vnd)
        VALUES (:order, :policy, :points, :rate, :discount)
    """), {"order": order.id, "policy": policy_id, "points": redemption.points,
           "rate": redemption.rate, "discount": redemption.discount})
    ledger = loyalty.Ledger(db, order.customer_id)
    for shop_id, points in sorted(redemption.plan.parcel_points.items()):
        parcel_id = parcels[shop_id].id
        db.execute(text("""
            INSERT INTO public.commercial_loyalty_parcel_discount (parcel_id, order_id, points, discount_vnd)
            VALUES (:parcel, :order, :points, :discount)
        """), {"parcel": parcel_id, "order": order.id, "points": points, "discount": points * redemption.rate})
        ledger.hold(order, policy_id, points, parcel_id=parcel_id)
        if capture:
            ledger.finish_hold(order, capture=True, parcel_id=parcel_id)
    db.execute(text("""
        INSERT INTO public.commercial_loyalty_item_discount (order_item_id, parcel_id, policy_id, discount_vnd, rate_vnd)
        VALUES (:item, :parcel, :policy, :discount, :rate)
    """), [{"item": items[line].id, "parcel": parcels[items[line].shop_id].id, "policy": policy_id,
            "discount": int(amount), "rate": redemption.rate}
           for line, amount in redemption.plan.item_vnd.items() if amount])


def has_redemption(db, order_id):
    return loyalty.enabled(db) and bool(db.scalar(text(
        "SELECT 1 FROM public.commercial_loyalty_checkout WHERE order_id=:order"), {"order": order_id}))


def close_parcel(db, order, parcel_id, *, capture):
    if has_redemption(db, order.id):
        from app.commercial_cod import require_order
        require_order(db, order.id)
        loyalty.Ledger(db, order.customer_id).finish_hold(order, capture=capture, parcel_id=parcel_id)
