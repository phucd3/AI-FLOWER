"""Conservative release of settled, source-attributed Seller promotion reserves."""
from fastapi import HTTPException
from sqlalchemy import text


def unused(db, voucher, source_id, principal):
    # Caller holds the Voucher row lock also used by checkout. An active
    # campaign can take on new obligations and is not eligible for releases.
    if voucher is None or voucher.is_active:
        raise HTTPException(409,"W04_PROMOTION_ALLOCATION_REVIEW")
    values={"voucher":voucher.id,"code":voucher.code,"shop":voucher.shop_id,"ref":source_id}
    row=db.execute(text("""
        WITH allocations AS (
            SELECT i.order_id,sum(f.discount_vnd) discount,
                sum(f.seller_vnd) seller,
                bool_and(i.shop_id=:shop) same_shop,
                sum(coalesce(a.seller,0)) reversed,
                bool_and(coalesce(a.seller,0)<=f.seller_vnd) within_funding
            FROM public.commercial_voucher_item_funding f JOIN public.order_items i ON i.id=f.order_item_id
            LEFT JOIN LATERAL (
                SELECT sum(r.seller_vnd) seller FROM public.commercial_voucher_funding_refunds r
                JOIN public.financial_cases c ON c.id=r.case_id AND c.status='APPLIED'
                WHERE r.order_item_id=i.id
            ) a ON true
            WHERE f.voucher_id=:voucher GROUP BY i.order_id
        ), redemptions AS (
            SELECT order_id,discount_amount FROM public.voucher_redemptions WHERE voucher_id=:voucher
        )
        SELECT count(*) FILTER (WHERE a.order_id IS NULL OR p.id IS NULL OR o.voucher_code IS DISTINCT FROM :code
                   OR NOT a.same_shop OR NOT a.within_funding
                   OR (r.order_id IS NULL AND NOT (o.status='CANCELLED' AND p.status='REFUNDED' AND a.seller=a.reversed))
                   OR (r.order_id IS NOT NULL AND a.discount<>r.discount_amount)
                   OR (o.status='CANCELLED' AND a.seller<>a.reversed)) invalid,
               count(r.order_id) AS redemptions,
               coalesce(sum(a.seller-a.reversed) FILTER (WHERE p.status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')),0) consumed,
               coalesce(sum(a.seller-a.reversed) FILTER (WHERE p.status NOT IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')),0) committed
        FROM allocations a FULL JOIN redemptions r USING (order_id)
        LEFT JOIN public.orders o ON o.id=coalesce(a.order_id,r.order_id)
        LEFT JOIN public.payments p ON p.order_id=o.id
    """),values).mappings().one()
    if row["invalid"] or voucher.used_count!=row["redemptions"]:
        raise HTTPException(409,"W04_PROMOTION_ALLOCATION_REVIEW")
    reserve=db.execute(text("""
        SELECT coalesce(sum(j.amount_vnd),0) AS total,
               coalesce(sum(j.amount_vnd) FILTER (WHERE (j.created_at,j.source_ref)<(orig.created_at,orig.source_ref)),0) AS earlier
        FROM public.w03_journal j JOIN public.w03_seller_capital_case c ON c.id::text=j.source_ref
        JOIN public.w03_journal orig ON orig.event='SELLER_PROMOTION_RESERVE' AND orig.source_ref=:ref
        WHERE j.event='SELLER_PROMOTION_RESERVE' AND c.target=CAST(:voucher AS text) AND c.status='APPLIED'
    """),values).mappings().one()
    exposure=row["consumed"]+row["committed"]
    if exposure>reserve["total"]:
        raise HTTPException(409,"W04_PROMOTION_ALLOCATION_REVIEW")
    return principal-min(principal,max(0,exposure-reserve["earlier"]))
