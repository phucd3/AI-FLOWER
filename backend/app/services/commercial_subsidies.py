"""Read checkout promotion snapshots by parcel, keeping buyer cash separate."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import text

from app.services.commercial_vouchers import available
from app.services.commercial_money import VND, round_amount


@dataclass(frozen=True)
class Funding:
    voucher_seller: Decimal = Decimal(0)
    voucher_platform: Decimal = Decimal(0)
    points_platform: Decimal = Decimal(0)

    @property
    def platform(self):
        return self.voucher_platform + self.points_platform

    @property
    def discount(self):
        return self.voucher_seller + self.platform


def for_parcels(db, parcel_ids):
    if not parcel_ids or not available(db):
        return {}
    rows = db.execute(text("""
        SELECT p.id, COALESCE(SUM(v.seller_vnd),0), COALESCE(SUM(v.platform_vnd),0),
               COALESCE(SUM(l.discount_vnd),0)
        FROM seller_orders p
        JOIN order_items i ON i.order_id=p.order_id AND i.shop_id=p.shop_id
        LEFT JOIN commercial_voucher_item_funding v ON v.order_item_id=i.id
        LEFT JOIN commercial_loyalty_item_discount l ON l.order_item_id=i.id
        WHERE p.id = ANY(:ids) GROUP BY p.id
    """), {"ids": list(parcel_ids)})
    totals = {pid: Funding(seller, platform, points) for pid, seller, platform, points in rows}
    from app.services import carrier_voucher_stack, local_goods_vouchers
    if carrier_voucher_stack.installed(db):
        for parcel, shop_discount in db.execute(text("""
            SELECT parcel_id, discount_vnd FROM public.carrier_shop_vouchers WHERE parcel_id=ANY(:ids)
        """), {"ids": list(parcel_ids)}):
            current = totals.get(parcel, Funding())
            totals[parcel] = Funding(current.voucher_seller + shop_discount, current.voucher_platform, current.points_platform)
    if local_goods_vouchers.installed(db):
        for parcel, shop_discount in db.execute(text("""
            SELECT parcel_id, discount_vnd FROM public.local_shop_vouchers WHERE parcel_id=ANY(:ids)
        """), {"ids": list(parcel_ids)}):
            current = totals.get(parcel, Funding())
            totals[parcel] = Funding(current.voucher_seller + shop_discount, current.voucher_platform, current.points_platform)
    return totals


def recovered(case):
    return Decimal((case.outcome or {}).get("platform_subsidy_reversed_vnd", 0))


def commission_relief(case):
    return Decimal((case.outcome or {}).get("subsidy_commission_relief_vnd", 0))


def snapshot_commission(db, parcel_id, rate, voucher, points):
    db.execute(text("""
        INSERT INTO commercial_parcel_subsidy_commission(parcel_id,rate,taxable_voucher,taxable_points)
        VALUES (:parcel,:rate,:voucher,:points)
    """), {"parcel": parcel_id, "rate": rate, "voucher": voucher, "points": points})


def refund_commission(db, parcel, prior_cases, voucher_reversed, points_reversed):
    """Release the original commission attributable to recalled taxable funding."""
    row = db.execute(text("""
        SELECT c.rate,c.taxable_voucher,c.taxable_points,p.discount_vnd
        FROM commercial_parcel_subsidy_commission c
        LEFT JOIN commercial_loyalty_parcel_discount p ON p.parcel_id=c.parcel_id
        WHERE c.parcel_id=:parcel
    """), {"parcel":parcel.id}).one_or_none()
    if not row:
        return Decimal(0)
    rate, voucher, points, all_points = row
    previous = sum((Decimal((case.outcome or {}).get("points_subsidy_reversed_vnd", 0)) for case in prior_cases), Decimal(0))
    previous_voucher = sum((recovered(case) for case in prior_cases), Decimal(0)) - previous

    def remaining_commission(voucher_refund, point_refund):
        points_returned = round_amount(Decimal(points) * point_refund / all_points, VND) if all_points else 0
        base = parcel.subtotal + voucher - voucher_refund + points - points_returned
        return round_amount(base * rate / 100, VND)

    return (remaining_commission(previous_voucher, previous)
            - remaining_commission(previous_voucher + voucher_reversed, previous + points_reversed))
