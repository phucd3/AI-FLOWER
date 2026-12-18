"""Two goods vouchers for one independent Commercial TEST carrier Order."""

import json
from dataclasses import dataclass
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select, text

from app.config import settings
from app.models import Voucher
from app.services import commercial_money, commercial_vouchers


def installed(db):
    if db.get_bind().dialect.name != "postgresql":
        return False
    count = db.scalar(text("""
        SELECT count(to_regclass(name)) FROM unnest(ARRAY[
            'public.carrier_shop_vouchers', 'public.carrier_shop_voucher_items',
            'public.carrier_shop_voucher_refunds', 'public.carrier_shop_voucher_releases'
        ]) names(name)
    """))
    if count not in (0, 4):
        raise HTTPException(503, "Dữ liệu các lớp voucher của kiện chưa đầy đủ.")
    return count == 4


def available(db):
    return (settings.mixed_checkout_available and settings.shipping_voucher_hold_enabled
            and not settings.financial_ledger_w03_test_enabled and ledger_ready(db))


def ledger_ready(db):
    return installed(db) and bool(db.scalar(text("""
        SELECT count(*) = 9
           AND has_table_privilege('flower_commercial_api','public.carrier_shop_vouchers','SELECT')
           AND has_table_privilege('flower_commercial_api','public.carrier_shop_vouchers','INSERT')
           AND has_table_privilege('flower_commercial_api','public.carrier_shop_voucher_items','SELECT')
           AND has_table_privilege('flower_commercial_api','public.carrier_shop_voucher_items','INSERT')
           AND has_table_privilege('flower_commercial_api','public.carrier_shop_voucher_releases','SELECT')
           AND has_table_privilege('flower_commercial_api','public.carrier_shop_voucher_releases','INSERT')
           AND has_table_privilege('flower_commercial_api','public.carrier_shop_voucher_refunds','SELECT')
           AND NOT has_table_privilege('flower_commercial_api','public.carrier_shop_voucher_refunds','INSERT,UPDATE,DELETE,TRUNCATE')
        FROM pg_trigger
        WHERE tgenabled IN ('O','A') AND (
            (tgrelid=to_regclass('public.carrier_shop_vouchers') AND tgname='carrier_shop_voucher_order_proof'
             AND tgfoid=to_regprocedure('public.guard_carrier_shop_voucher()') AND tgdeferrable AND tginitdeferred)
            OR (tgrelid=to_regclass('public.carrier_shop_voucher_items') AND tgname='carrier_shop_voucher_item_proof'
                AND tgfoid=to_regprocedure('public.guard_carrier_shop_voucher()') AND tgdeferrable AND tginitdeferred)
            OR (tgrelid=to_regclass('public.external_shipments') AND tgname='carrier_shop_voucher_manifest_proof'
                AND tgfoid=to_regprocedure('public.guard_carrier_shop_voucher()') AND tgdeferrable AND tginitdeferred)
            OR (tgrelid=to_regclass('public.carrier_shop_vouchers') AND tgname='carrier_shop_voucher_immutable'
                AND tgfoid=to_regprocedure('public.preserve_carrier_shop_voucher()'))
            OR (tgrelid=to_regclass('public.carrier_shop_voucher_items') AND tgname='carrier_shop_voucher_items_immutable'
                AND tgfoid=to_regprocedure('public.preserve_carrier_shop_voucher()'))
            OR (tgrelid=to_regclass('public.carrier_shop_voucher_refunds') AND tgname='carrier_shop_voucher_refunds_immutable'
                AND tgfoid=to_regprocedure('public.preserve_carrier_shop_voucher()'))
            OR (tgrelid=to_regclass('public.carrier_shop_voucher_releases') AND tgname='carrier_shop_voucher_releases_immutable'
                AND tgfoid=to_regprocedure('public.preserve_carrier_shop_voucher()'))
            OR (tgrelid=to_regclass('public.carrier_shop_voucher_releases') AND tgname='carrier_shop_voucher_release_proof'
                AND tgfoid=to_regprocedure('public.guard_carrier_shop_voucher_release()') AND tgdeferrable AND tginitdeferred)
            OR (tgrelid=to_regclass('public.financial_cases') AND tgname='carrier_shop_voucher_applied_refund'
                AND tgfoid=to_regprocedure('public.record_carrier_shop_voucher_refund()'))
        )
    """)))


def verify_saved(db, shipment):
    binding = shipment.snapshot.get("stacked_shop_voucher")
    if binding is None:
        return
    if (not isinstance(binding, dict) or type(binding.get("id")) is not int
            or type(binding.get("discount_vnd")) is not int):
        raise HTTPException(409, "Snapshot voucher của kiện không hợp lệ.")
    if not ledger_ready(db) or not db.scalar(text("""
        SELECT EXISTS (SELECT FROM public.carrier_shop_vouchers
                       WHERE parcel_id=:parcel AND order_id=:order AND voucher_id=:voucher AND discount_vnd=:discount)
    """), {"parcel": shipment.parcel_id, "order": shipment.order_id,
           "voucher": binding["id"], "discount": binding["discount_vnd"]}):
        raise HTTPException(503, "Chứng từ voucher của kiện chưa sẵn sàng để đối soát.")


@dataclass(frozen=True)
class Stack:
    shop: Voucher
    shop_lines: dict
    shop_policy: object
    primary: tuple
    adjusted: bool

    @property
    def shop_discount(self):
        return sum(self.shop_lines.values(), Decimal(0))

    def quote_binding(self):
        return {
            "id": self.shop.id, "code": self.shop.code, "discount_vnd": int(self.shop_discount),
            "funding_policy_id": self.shop_policy["id"] if self.shop_policy else None,
            "lines": {str(item): int(value) for item, value in sorted(self.shop_lines.items()) if value},
        }

    def quote_vouchers(self):
        platform, discount, *_ = self.primary
        return [
            {"scope": "SHOP", "code": self.shop.code, "discount_vnd": self.shop_discount},
            {"scope": "PLATFORM", "code": platform.code, "discount_vnd": discount},
        ]


def price(db, payload, customer_id, subtotals, lines, net_freight, price_one, *, lock=False):
    if not available(db):
        raise HTTPException(409, "Chưa mở đặt đơn giao qua hãng với hai voucher tiền hàng.")
    return price_goods(db, customer_id, payload.mixed_shop_id, payload.voucher_code, payload.platform_voucher_code,
                       subtotals, lines, net_freight, price_one, payment_method="PAYOS", lock=lock)


def price_goods(db, customer_id, shop_id, shop_code, platform_code, subtotals, lines, net_freight, price_one, *,
                payment_method, lock=False):
    if set(subtotals) != {shop_id}:
        raise HTTPException(409, "Hai voucher tiền hàng cần đúng một nhóm Shop.")
    if lock:
        codes = [shop_code.strip().upper(), platform_code.strip().upper()]
        db.scalars(select(Voucher.id).where(func.upper(Voucher.code).in_(codes))
                   .order_by(Voucher.id).with_for_update()).all()
    shop, discount, _, eligible, shop_adjusted = price_one(
        db, customer_id, shop_code, subtotals, lines=lines, mixed_shop_id=shop_id,
        net_freight=net_freight, payment_method=payment_method)
    shop_policy = commercial_vouchers.funding_policy(db, shop)
    shop_terms = commercial_vouchers.get_terms(db, shop.id)
    if ((shop_policy and shop_policy["platform_bps"] != 0)
            or (shop_terms and shop_terms["funded_by"] != "SELLER")):
        raise HTTPException(409, "Tổ hợp này cần voucher Shop do Seller tài trợ.")
    if not discount:
        raise HTTPException(409, "Voucher Shop không còn khoản giảm trong tổ hợp này.")
    covered = {item.id: gross for item, gross in lines if item.id in eligible}
    shop_lines = commercial_money.allocate_discount(covered.items(), sum(covered.values()), discount, commercial_money.VND)
    remaining = [(item, gross - shop_lines.get(item.id, 0)) for item, gross in lines]
    primary = price_one(
        db, customer_id, platform_code, {shop_id: subtotals[shop_id] - discount},
        lines=remaining, platform_preview=True, net_freight=net_freight, payment_method=payment_method)
    platform, amount, _, _, platform_adjusted = primary
    funding = commercial_vouchers.funding_policy(db, platform)
    if not amount or not funding or funding["funded_by"] != "PLATFORM" or funding["platform_bps"] != 10000:
        raise HTTPException(409, "Tổ hợp cần voucher toàn sàn có khoản giảm và nguồn tài trợ sàn đã duyệt.")
    return Stack(shop, shop_lines, shop_policy, primary, shop_adjusted or platform_adjusted)


def manifest_binding(db, stack, items):
    db.flush()
    return stack.quote_binding() | {
        "order_item_ids": {str(line): items[line].id for line, amount in stack.shop_lines.items() if amount},
    }


def snapshot(db, stack, order, parcel, items):
    terms = commercial_vouchers.funding_terms(db, stack.shop, stack.shop_policy)
    db.execute(text("""
        INSERT INTO public.carrier_shop_vouchers
            (order_id, parcel_id, voucher_id, platform_voucher_id, discount_vnd, terms)
        VALUES (:order, :parcel, :voucher, :platform, :discount, CAST(:terms AS jsonb))
    """), {"order": order.id, "parcel": parcel.id, "voucher": stack.shop.id,
           "platform": stack.primary[0].id, "discount": int(stack.shop_discount), "terms": json.dumps(terms)})
    db.execute(text("""
        INSERT INTO public.carrier_shop_voucher_items(order_id, order_item_id, cart_item_id, discount_vnd)
        VALUES (:order, :item, :line, :discount)
    """), [{"order": order.id, "item": items[line].id, "line": line, "discount": int(discount)}
           for line, discount in stack.shop_lines.items() if discount])


def active_shop(db, order_id):
    if not installed(db):
        return None
    return db.scalar(text("""
        SELECT stack.voucher_id FROM public.carrier_shop_vouchers stack
        LEFT JOIN public.carrier_shop_voucher_releases release USING (order_id)
        WHERE stack.order_id=:order AND release.order_id IS NULL
    """), {"order": order_id})


def release_shop(db, order_id, voucher):
    if voucher.used_count <= 0:
        raise HTTPException(409, "Lượt voucher Shop cần được đối soát.")
    inserted = db.scalar(text("""
        INSERT INTO public.carrier_shop_voucher_releases(order_id) VALUES (:order)
        ON CONFLICT DO NOTHING RETURNING order_id
    """), {"order": order_id})
    if inserted:
        voucher.used_count -= 1


def active_customer_uses(db, voucher_id, customer_id):
    if not installed(db):
        return 0
    return db.scalar(text("""
        SELECT count(*) FROM public.carrier_shop_vouchers stack
        JOIN public.orders o ON o.id=stack.order_id
        LEFT JOIN public.carrier_shop_voucher_releases release ON release.order_id=stack.order_id
        WHERE stack.voucher_id=:voucher AND o.customer_id=:customer AND release.order_id IS NULL
    """), {"voucher": voucher_id, "customer": customer_id})


def active_budget(db, voucher_id):
    if not installed(db):
        return 0
    return db.scalar(text("""
        SELECT COALESCE(SUM(stack.discount_vnd - COALESCE((
            SELECT SUM(refund.budget_restored_vnd)
            FROM public.carrier_shop_voucher_items item
            JOIN public.carrier_shop_voucher_refunds refund USING (order_item_id)
            WHERE item.order_id=stack.order_id
        ),0)),0)
        FROM public.carrier_shop_vouchers stack
        LEFT JOIN public.carrier_shop_voucher_releases release USING (order_id)
        WHERE stack.voucher_id=:voucher AND release.order_id IS NULL
    """), {"voucher": voucher_id})


def refund_adjustments(db, case_id):
    if not installed(db):
        return []
    return [dict(row) for row in db.execute(text("""
        SELECT stack.voucher_id, stack.terms->>'code' AS code, refund.order_item_id,
               refund.reversed_vnd, refund.budget_restored_vnd
        FROM public.carrier_shop_voucher_refunds refund
        JOIN public.carrier_shop_voucher_items item USING (order_item_id)
        JOIN public.carrier_shop_vouchers stack ON stack.order_id=item.order_id
        WHERE refund.case_id=:case ORDER BY refund.order_item_id
    """), {"case": case_id}).mappings()]


def order_vouchers(db, order):
    if not installed(db):
        return []
    saved = db.execute(text("""
        SELECT stack.terms->>'code' AS shop_code, stack.discount_vnd AS shop_discount,
               (SELECT SUM(f.platform_vnd) FROM public.commercial_voucher_item_funding f
                JOIN public.order_items i ON i.id=f.order_item_id
                WHERE i.order_id=stack.order_id AND f.voucher_id=stack.platform_voucher_id) AS platform_discount
        FROM public.carrier_shop_vouchers stack WHERE stack.order_id=:id
    """), {"id": order.id}).mappings().one_or_none()
    if not saved:
        return []
    from app.services import shipping_voucher_orders

    result = [
        {"scope": "SHOP", "code": saved["shop_code"], "discount_vnd": saved["shop_discount"]},
        {"scope": "PLATFORM", "code": order.voucher_code, "discount_vnd": saved["platform_discount"]},
    ]
    freight = shipping_voucher_orders.order_snapshot(db, order.id)
    if freight:
        result.append({"scope": "SHIPPING", "code": freight["voucher_code"],
                       "discount_vnd": freight["shipping_discount_vnd"]})
    return result
