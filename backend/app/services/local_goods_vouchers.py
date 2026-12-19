"""The second goods voucher on a single domestic COD parcel on Commercial TEST."""

import json

from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.services import carrier_voucher_stack, commercial_vouchers


def installed(db):
    return (settings.commercial_live and settings.commercial_data_mode == "TEST"
            and db.get_bind().dialect.name == "postgresql" and db.scalar(text("""
                SELECT to_regclass('public.local_shop_vouchers') IS NOT NULL
            """)))


def available(db):
    from app.services import financial_reconciliation
    from app.services import local_shipping_vouchers, local_shipping_remittance

    if not (financial_reconciliation.enabled() and local_shipping_vouchers.available(db)
            and local_shipping_remittance.available(db) and installed(db)):
        return False
    return db.scalar(text("""
        SELECT NOT EXISTS (
            SELECT FROM (VALUES
                ('local_shipping_funding_events','local_shipping_funding_emit_ledger',false),
                ('local_shipping_funding_events','local_shipping_funding_events_append_only',false),
                ('wallet_transactions','local_shipping_funding_match_wallet_entry',true),
                ('local_shipping_voucher_allocations','local_shipping_voucher_attach',false),
                ('local_shipping_voucher_allocations','local_shipping_voucher_order_facts',true),
                ('local_shipping_voucher_allocations','local_shipping_voucher_immutable',false),
                ('local_shipping_voucher_releases','local_shipping_voucher_release_facts',true),
                ('local_shop_vouchers','local_shop_voucher_order_proof',true),
                ('local_shop_voucher_items','local_shop_voucher_item_proof',true),
                ('local_shop_voucher_releases','local_shop_voucher_release_proof',true),
                ('financial_cases','local_shop_voucher_applied_refund',false),
                ('local_shipping_cod_transfers','local_shipping_cod_transfer_check',false),
                ('local_shipping_cod_accounting','local_shipping_cod_accounting_check',false),
                ('seller_settlements','local_shipping_cod_accounting_required',true)
            ) guard(relation_name,trigger_name,deferred)
            WHERE NOT EXISTS (
                SELECT FROM pg_trigger t
                WHERE t.tgrelid=to_regclass('public.' || guard.relation_name)
                  AND t.tgname=guard.trigger_name AND t.tgenabled IN ('O','A')
                  AND (NOT guard.deferred OR (t.tgdeferrable AND t.tginitdeferred))
            )
        )
    """))


def price(db, customer_id, shop_id, shop_code, platform_code, subtotals, lines, net_freight, price_one, *,
          payment_method='COD', lock=False):
    if not available(db):
        raise HTTPException(409, "Chưa mở tổ hợp voucher COD nội thành trên TEST.")
    return carrier_voucher_stack.price_goods(
        db, customer_id, shop_id, shop_code, platform_code, subtotals, lines, net_freight, price_one,
        payment_method=payment_method, lock=lock,
    )


def snapshot(db, stack, order, parcel, items):
    terms = commercial_vouchers.funding_terms(db, stack.shop, stack.shop_policy)
    db.flush()
    db.execute(text("""
        INSERT INTO public.local_shop_vouchers
            (order_id, parcel_id, voucher_id, platform_voucher_id, discount_vnd, terms)
        VALUES (:order, :parcel, :voucher, :platform, :discount, CAST(:terms AS jsonb))
    """), {"order": order.id, "parcel": parcel.id, "voucher": stack.shop.id,
           "platform": stack.primary[0].id, "discount": int(stack.shop_discount), "terms": json.dumps(terms)})
    db.execute(text("""
        INSERT INTO public.local_shop_voucher_items(order_id, order_item_id, cart_item_id, discount_vnd)
        VALUES (:order, :item, :line, :discount)
    """), [{"order": order.id, "item": items[line].id, "line": line, "discount": int(discount)}
           for line, discount in stack.shop_lines.items() if discount])


def active_shop(db, order_id):
    if not installed(db):
        return None
    return db.scalar(text("""
        SELECT stack.voucher_id FROM public.local_shop_vouchers stack
        LEFT JOIN public.local_shop_voucher_releases release USING (order_id)
        WHERE stack.order_id=:order AND release.order_id IS NULL
    """), {"order": order_id})


def release_shop(db, order_id, voucher):
    if voucher.used_count <= 0:
        raise HTTPException(409, "Lượt voucher Shop cần được đối soát.")
    if db.scalar(text("""
        INSERT INTO public.local_shop_voucher_releases(order_id) VALUES (:order)
        ON CONFLICT DO NOTHING RETURNING order_id
    """), {"order": order_id}):
        voucher.used_count -= 1


def active_customer_uses(db, voucher_id, customer_id):
    if not installed(db):
        return 0
    return db.scalar(text("""
        SELECT count(*) FROM public.local_shop_vouchers stack
        JOIN public.orders o ON o.id=stack.order_id
        LEFT JOIN public.local_shop_voucher_releases release USING (order_id)
        WHERE stack.voucher_id=:voucher AND o.customer_id=:customer AND release.order_id IS NULL
    """), {"voucher": voucher_id, "customer": customer_id})


def active_budget(db, voucher_id):
    if not installed(db):
        return 0
    return db.scalar(text("""
        SELECT coalesce(sum(stack.discount_vnd-coalesce((
            SELECT sum(adj.budget_vnd) FROM public.local_shop_voucher_items item
            JOIN public.local_shop_voucher_adjustments adj USING (order_item_id) WHERE item.order_id=stack.order_id
        ),0)),0) FROM public.local_shop_vouchers stack
        LEFT JOIN public.local_shop_voucher_releases release USING (order_id)
        WHERE stack.voucher_id=:voucher AND release.order_id IS NULL
    """), {"voucher": voucher_id})


def refund_adjustments(db, case_id):
    if not installed(db):
        return []
    return [dict(row) for row in db.execute(text("""
        SELECT stack.voucher_id, stack.terms->>'code' AS code, adj.order_item_id,
               adj.reversed_vnd, adj.budget_vnd AS budget_restored_vnd
        FROM public.local_shop_voucher_adjustments adj
        JOIN public.local_shop_voucher_items item USING (order_item_id)
        JOIN public.local_shop_vouchers stack ON stack.order_id=item.order_id
        WHERE adj.case_id=:case ORDER BY adj.order_item_id
    """), {"case": case_id}).mappings()]


def free_refund_items(db, parcel, details, excluding=None):
    free_requests = {row["item_id"]: row.get("quantity") for row in details.get("refund_lines", [])
                     if row["goods_vnd"] == 0}
    if not free_requests or not installed(db):
        return set(), 0
    rows = db.execute(text("""
        SELECT item.id,item.quantity,detail.discount_vnd
        FROM public.local_shop_vouchers stack
        JOIN public.local_shop_voucher_items detail USING (order_id)
        JOIN public.order_items item ON item.id=detail.order_item_id
        WHERE stack.parcel_id=:parcel AND item.id=ANY(:items) AND item.line_total=0
          AND NOT EXISTS (
            SELECT FROM public.local_shop_voucher_adjustments adj WHERE adj.order_item_id=item.id
            AND adj.case_id IS DISTINCT FROM :excluding
          )
    """), {"parcel": parcel.id, "items": list(free_requests), "excluding": excluding}).all()
    if any(free_requests[row.id] != row.quantity for row in rows):
        raise HTTPException(422, "Cần đủ số lượng đã hoàn của dòng hàng miễn phí trên hồ sơ.")
    return {row.id for row in rows}, sum(row.discount_vnd for row in rows)


def order_vouchers(db, order):
    from app.services import local_shipping_vouchers

    freight = local_shipping_vouchers.order_snapshot(db, order.id)
    if not freight:
        return []
    saved = db.execute(text("""
        SELECT stack.terms->>'code' AS shop_code, stack.discount_vnd AS shop_discount,
               (SELECT sum(f.platform_vnd) FROM public.commercial_voucher_item_funding f
                JOIN public.order_items i ON i.id=f.order_item_id
                WHERE i.order_id=stack.order_id AND f.voucher_id=stack.platform_voucher_id) AS platform_discount
        FROM public.local_shop_vouchers stack WHERE stack.order_id=:id
    """), {"id": order.id}).mappings().one_or_none() if installed(db) else None
    goods = []
    if saved:
        goods = [
            {"scope": "SHOP", "code": saved["shop_code"], "discount_vnd": saved["shop_discount"]},
            {"scope": "PLATFORM", "code": order.voucher_code, "discount_vnd": saved["platform_discount"]},
        ]
    return goods + [{"scope": "SHIPPING", "code": freight["voucher_code"],
                    "discount_vnd": freight["shipping_discount_vnd"]}]
