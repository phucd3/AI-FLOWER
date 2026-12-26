"""Commercial voucher eligibility and budget, using existing checkout redemptions."""

import json
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select, text

from app.config import settings
from app.crm_models import CRMPolicyVersion
from app.models import FinancialCase, Product, ProductVariant, Shop, Voucher, VoucherRedemption
from app.services import finance_approval, mixed_voucher_reservations
from app.services.commercial_money import VND, allocate_discount, round_amount


FIELDS = {"budget_vnd", "funded_by", "product_ids", "variant_ids", "target_segment", "allow_partial_discount"}


def available(db):
    return settings.commercial_live and db.get_bind().dialect.name == "postgresql"


def academic_write_ready(db):
    return (settings.academic_seller_voucher_writes_available
            and available(db)
            and db.scalar(text("""
                SELECT CASE WHEN to_regclass('public.academic_seller_vouchers') IS NOT NULL
                        AND (SELECT count(*) FROM public.commercial_provenance) = 1
                        AND EXISTS (SELECT 1 FROM public.commercial_provenance WHERE data_mode = 'TEST')
                    THEN has_table_privilege(to_regclass('public.academic_seller_vouchers'), 'SELECT')
                        AND has_table_privilege(to_regclass('public.academic_seller_vouchers'), 'INSERT')
                        AND has_column_privilege(to_regclass('public.academic_seller_vouchers'), 'enabled', 'UPDATE')
                    ELSE false
                END
            """)) is True)


def require_academic_writer(db, user):
    if not settings.academic_seller_voucher_writes_available or user.role != "SELLER":
        raise HTTPException(403, "Chỉ nhà bán được phép quản lý voucher thử nghiệm của cửa hàng")
    if not academic_write_ready(db):
        raise HTTPException(503, "Kho voucher học thuật chưa được xác minh")


def get_terms(db, voucher_id):
    if not available(db):
        return None
    terms = db.execute(text("""
        SELECT budget_vnd, funded_by, product_ids, variant_ids, target_segment, COALESCE(policy_enabled, enabled) AS enabled,
               COALESCE((to_jsonb(terms)->>'allow_partial_discount')::boolean, false) AS allow_partial_discount
        FROM public.commercial_voucher_terms AS terms WHERE voucher_id = :id
    """), {"id": voucher_id}).mappings().one_or_none()
    if terms is None or not academic_write_ready(db):
        return terms
    active = db.scalar(text("SELECT enabled FROM public.academic_seller_vouchers WHERE voucher_id = :id"),
                       {"id": voucher_id})
    return terms if active is None else dict(terms, enabled=active, academic_activation=True)


def register_academic_voucher(db, voucher_id, active):
    db.execute(text("""
        INSERT INTO public.academic_seller_vouchers (voucher_id, enabled) VALUES (:id, :active)
    """), {"id": voucher_id, "active": active})


def set_academic_activation(db, voucher_id, active):
    changed = db.execute(text("""
        UPDATE public.academic_seller_vouchers SET enabled = :active WHERE voucher_id = :id
        RETURNING voucher_id
    """), {"id": voucher_id, "active": active}).scalar()
    if changed is None:
        raise HTTPException(404, "Không tìm thấy voucher học thuật thuộc cửa hàng")


def save_terms(db, voucher, terms, enabled):
    if not available(db):
        raise HTTPException(422, "Điều khoản voucher này chỉ có trên Commercial")
    product_query = select(Product.id).where(Product.id.in_(terms["product_ids"]))
    variant_query = select(ProductVariant.id).join(Product).where(ProductVariant.id.in_(terms["variant_ids"]))
    if voucher.scope == "SHOP":
        product_query = product_query.where(Product.shop_id == voucher.shop_id)
        variant_query = variant_query.where(Product.shop_id == voucher.shop_id)
    products = set(db.scalars(product_query))
    variants = set(db.scalars(variant_query))
    if products != set(terms["product_ids"]) or variants != set(terms["variant_ids"]):
        raise HTTPException(422, "Sản phẩm hoặc SKU chưa thuộc cửa hàng của voucher")
    if terms["target_segment"] and not active_rfm(db):
        raise HTTPException(409, "Chưa có chính sách RFM đang hiệu lực")
    allow_partial = terms.get("allow_partial_discount", False)
    if allow_partial and not db.scalar(text("SELECT to_regclass('public.commercial_order_minimum_payable')")):
        raise HTTPException(503, "Chính sách hạn mức voucher chưa sẵn sàng.")
    columns, values = (", allow_partial_discount", ", true") if allow_partial else ("", "")
    db.execute(text(f"""
        INSERT INTO public.commercial_voucher_terms
            (voucher_id, budget_vnd, funded_by, product_ids, variant_ids, target_segment, enabled, policy_enabled{columns})
        VALUES (:id, :budget_vnd, :funded_by, CAST(:product_ids AS jsonb), CAST(:variant_ids AS jsonb),
                :target_segment, false, :enabled{values})
    """), {**terms, "id": voucher.id, "enabled": enabled, "product_ids": json.dumps(terms["product_ids"]),
           "variant_ids": json.dumps(terms["variant_ids"])})


def active_rfm(db):
    return db.scalar(select(CRMPolicyVersion).where(CRMPolicyVersion.policy_type == "RFM",
        CRMPolicyVersion.status == "APPROVED").order_by(CRMPolicyVersion.version.desc()).limit(1))


def require_segment(db, voucher, terms, customer_id):
    if not terms["target_segment"]:
        return
    from app.api.commercial_mis import _crm_customer_rows, _crm_rfm_segment

    policy = active_rfm(db)
    if not policy:
        raise HTTPException(409, "Chưa có chính sách RFM đang hiệu lực")
    shop = db.get(Shop, voucher.shop_id) if voucher.scope == "SHOP" else None
    if voucher.scope == "SHOP" and not shop:
        raise HTTPException(400, "Voucher không còn áp dụng cho cửa hàng này")
    evaluated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = _crm_customer_rows(db, evaluated_at=evaluated_at, customer_id=customer_id,
                              seller_id=shop.seller_id if shop else None, shop_id=shop.id if shop else None)
    fact = rows[0] if rows else None
    if _crm_rfm_segment(fact, policy.policy_json, evaluated_at=evaluated_at) != terms["target_segment"]:
        raise HTTPException(400, "Voucher không áp dụng cho tài khoản này")


def effective_usage(db, voucher, customer_id):
    used = db.scalar(select(func.count(VoucherRedemption.id)).where(
        VoucherRedemption.voucher_id == voucher.id, VoucherRedemption.customer_id == customer_id
    )) or 0
    reserved, personal = (mixed_voucher_reservations.quota(db, voucher.id, customer_id)
                          if voucher.scope == 'PLATFORM' and mixed_voucher_reservations.schema_present(db) else (0, 0))
    if voucher.scope == "SHOP":
        from app.services import carrier_voucher_stack, local_goods_vouchers
        used += carrier_voucher_stack.active_customer_uses(db, voucher.id, customer_id)
        used += local_goods_vouchers.active_customer_uses(db, voucher.id, customer_id)
    return voucher.used_count + reserved, used + personal


def validate_budget(db, voucher_id, amount, budget):
    # Checkout holds the Voucher row lock before counting reservations and writes
    # the redemption inside the same transaction. Quotes only preview capacity.
    reserved = db.scalar(text("""
        SELECT COALESCE(SUM(r.discount_amount - COALESCE((
            SELECT SUM(a.seller_vnd + a.platform_vnd)
            FROM public.commercial_voucher_funding_refunds a
            JOIN public.commercial_voucher_item_funding f USING (order_item_id)
            JOIN public.order_items i ON i.id = f.order_item_id
            WHERE i.order_id = r.order_id AND f.voucher_id = r.voucher_id
        ), 0)), 0)
        FROM public.voucher_redemptions r WHERE r.voucher_id = :id
    """), {"id": voucher_id})
    mixed = mixed_voucher_reservations.exposure(db, voucher_id) if mixed_voucher_reservations.schema_present(db) else 0
    from app.services import carrier_voucher_stack, local_goods_vouchers
    shop_exposure = carrier_voucher_stack.active_budget(db, voucher_id) + local_goods_vouchers.active_budget(db, voucher_id)
    if Decimal(reserved) + Decimal(mixed) + Decimal(shop_exposure) + amount > budget:
        raise HTTPException(409, "Voucher không còn đủ ngân sách cho giỏ hàng này")


def allocate_funding(discounts, platform_bps):
    if type(platform_bps) is not int or not 0 <= platform_bps <= 10_000:
        raise ValueError("platform_bps must be 0–10000")
    total = sum(discounts.values(), Decimal(0))
    if not total:
        return {}
    platform = round_amount(total * platform_bps / 10_000, VND)
    allocations = allocate_discount(discounts.items(), total, platform, VND)
    return {key: (amount - allocations[key], allocations[key]) for key, amount in discounts.items()}


def funding_policy(db, voucher):
    if voucher is None or not available(db):
        return None
    return db.execute(text("""
        SELECT d.id, d.funded_by, d.platform_bps, d.commission_basis, d.refund_budget
        FROM public.commercial_voucher_funding_approvals a
        JOIN public.commercial_voucher_funding_drafts d ON a.draft_id=d.id
        WHERE d.voucher_id=:id ORDER BY a.id DESC LIMIT 1
    """), {"id": voucher.id}).mappings().one_or_none()


def approve_funding(db, voucher_id, draft_id, actor):
    voucher = db.scalar(select(Voucher).where(Voucher.id == voucher_id).with_for_update())
    draft = db.execute(text("""
        SELECT * FROM public.commercial_voucher_funding_drafts WHERE id=:draft AND voucher_id=:voucher
    """), {"draft": draft_id, "voucher": voucher_id}).mappings().one_or_none()
    if not voucher or not draft:
        raise HTTPException(404, "Không tìm thấy đề xuất tài trợ của voucher")
    terms = get_terms(db, voucher_id)
    if not terms:
        raise HTTPException(409, "Cần voucher có ngân sách trước khi duyệt")
    if finance_approval.requires_distinct(actor, draft["created_by"]):
        raise HTTPException(409, "Người duyệt phải khác người lập đề xuất")
    if voucher.scope == "PLATFORM" and draft["funded_by"] != "PLATFORM":
        raise HTTPException(409, "Voucher toàn sàn cần ngân sách toàn sàn")
    if terms["funded_by"] != "SELLER" and draft["funded_by"] != terms["funded_by"]:
        raise HTTPException(409, "Nguồn tài trợ chưa khớp với điều khoản ngân sách")
    active = funding_policy(db, voucher)
    if active and active["id"] > draft_id:
        raise HTTPException(409, "Đã có phiên bản tài trợ mới hơn được duyệt")
    db.execute(text("""
        INSERT INTO public.commercial_voucher_funding_approvals(draft_id,approved_by)
        VALUES (:draft,:actor) ON CONFLICT (draft_id) DO NOTHING
    """), {"draft": draft_id, "actor": actor})
    return dict(funding_policy(db, voucher), status="APPROVED")


def funding_terms(db, voucher, policy=None):
    terms = get_terms(db, voucher.id)
    snapshot = {
        "funded_by": "SELLER", "commission_basis": "CUSTOMER_GOODS", "refund_budget": "RETAIN",
        "scope": voucher.scope, "shop_id": voucher.shop_id, "code": voucher.code,
        "discount_type": voucher.discount_type, "discount_value": str(voucher.discount_value),
        "usage_limit": voucher.usage_limit, "per_customer_limit": voucher.per_customer_limit,
        "min_subtotal": str(voucher.min_subtotal), "max_discount": str(voucher.max_discount) if voucher.max_discount else None,
        "starts_at": voucher.starts_at.isoformat() if voucher.starts_at else None,
        "ends_at": voucher.ends_at.isoformat() if voucher.ends_at else None,
    }
    if terms:
        snapshot.update({field: terms[field] for field in FIELDS})
    if policy:
        snapshot.update(policy)
    return snapshot


def snapshot_funding(db, voucher, discounted_items, policy=None):
    if not discounted_items or not available(db):
        return
    snapshot = funding_terms(db, voucher, policy)
    bps = policy["platform_bps"] if policy else 0
    db.flush()
    db.execute(text("""
        INSERT INTO public.commercial_voucher_item_funding
            (order_item_id, voucher_id, gross_vnd, discount_vnd, seller_vnd, platform_vnd,
             commission_rate, platform_bps, terms)
        VALUES (:item, :voucher, :gross, :discount, :seller, :platform, :rate, :bps, CAST(:terms AS jsonb))
    """), [{"item": item.id, "voucher": voucher.id, "gross": int(gross), "discount": int(discount),
             "seller": int(discount - platform), "platform": int(platform), "bps": bps,
             "rate": rate, "terms": json.dumps(snapshot)} for item, gross, discount, rate, platform in discounted_items])


def refund_shares(cash, cumulative, prior_cash, seller, platform):
    """Cumulative per-source allocation closes exactly on the final dong."""
    if not 0 <= prior_cash <= cumulative <= cash or cash <= 0:
        raise ValueError("invalid line refund")
    def share(original):
        return (round_amount(Decimal(original) * cumulative / cash, VND)
                - round_amount(Decimal(original) * prior_cash / cash, VND))
    return share(seller), share(platform)


def refund_lines(db, parcel, excluding=None):
    if not available(db):
        return []
    return db.execute(text("""
        SELECT i.id, i.product_name, i.variant_name, i.quantity, i.line_total AS cash, f.seller_vnd, f.platform_vnd,
               f.terms->>'refund_budget' AS policy,
               COALESCE(adjusted.goods_vnd, 0) AS prior,
               COALESCE(adjusted.reversed, FALSE) AS funding_reversed
        FROM public.order_items i LEFT JOIN public.commercial_voucher_item_funding f ON f.order_item_id=i.id
        LEFT JOIN LATERAL (
            SELECT SUM(r.goods_vnd) AS goods_vnd, BOOL_OR(r.seller_vnd + r.platform_vnd > 0) AS reversed
            FROM public.commercial_voucher_funding_refunds r
            WHERE r.order_item_id=i.id AND r.case_id IS DISTINCT FROM :excluding
        ) adjusted ON TRUE
        WHERE i.order_id=:order AND i.shop_id=:shop ORDER BY i.id
    """), {"order": parcel.order_id, "shop": parcel.shop_id, "excluding": excluding}).mappings().all()


def _refund_plan(db, parcel, details, excluding):
    from app.services import local_goods_vouchers

    supplied = details.get("refund_lines") or []
    lines = refund_lines(db, parcel, excluding)
    local_free, _ = local_goods_vouchers.free_refund_items(db, parcel, details, excluding)
    if not local_free and not any(line["policy"] == "PRORATE_VERIFIED_LINES" for line in lines):
        if not supplied:return []
        if getattr(parcel,"fulfillment_method","INTERNAL")!="EXTERNAL":
            raise HTTPException(422, "Kiện không có chính sách hoàn ngân sách theo dòng hàng")
    goods = Decimal(details["goods"])
    free_lines = {line["id"] for line in lines if line["cash"] == 0
                  and line["policy"] == "PRORATE_VERIFIED_LINES" and not line["funding_reversed"]}
    whole_parcel_proof = details.get("cancel_unfulfilled") or (
        details.get("failed_return") and details.get("return_check_id"))
    if not goods and not supplied and not (free_lines and whole_parcel_proof):
        return []
    if db.scalar(select(FinancialCase.id).where(
            FinancialCase.parcel_id == parcel.id, FinancialCase.kind == "REFUND",
            FinancialCase.status == "PENDING",
            FinancialCase.id != excluding if excluding else True).limit(1)):
        raise HTTPException(409, "Chờ xử lý hồ sơ hoàn đang giữ phân bổ của kiện")
    remaining = {line["id"]: line["cash"] - line["prior"] for line in lines}
    full_goods = goods == sum(remaining.values())
    if supplied:
        allocation = {row["item_id"]: row["goods_vnd"] for row in supplied}
        if (len(allocation) != len(supplied) or sum(allocation.values()) != goods or
                any(item not in remaining or amount < 0 or amount > remaining[item]
                    or (amount == 0 and item not in free_lines and item not in local_free) for item, amount in allocation.items())):
            raise HTTPException(422, "Phân bổ hoàn phải khớp tiền hàng, đúng dòng trong kiện và số tiền còn lại")
    elif full_goods:
        allocation = {key: value for key, value in remaining.items() if value}
    elif sum(amount > 0 for amount in remaining.values()) == 1 and goods <= sum(remaining.values()):
        allocation = {next(key for key, value in remaining.items() if value > 0): goods}
    else:
        raise HTTPException(422, "Cần chỉ định dòng hàng và tiền hàng hoàn cho từng dòng của kiện")
    # A cash-only refund never proves that the customer returned a free item.
    # The incident flow validates cancellation/return inspection before calling us.
    if full_goods and whole_parcel_proof:
        allocation.update(dict.fromkeys(free_lines, 0))
    plan = []
    for line in lines:
        amount = allocation.get(line["id"])
        if amount is None:
            continue
        seller = platform = Decimal(0)
        if line["id"] in free_lines:
            seller, platform = line["seller_vnd"], line["platform_vnd"]
        elif line["policy"] == "PRORATE_VERIFIED_LINES":
            seller, platform = refund_shares(line["cash"], line["prior"] + amount, line["prior"],
                                             line["seller_vnd"], line["platform_vnd"])
        plan.append({"item": line["id"], "goods": amount, "seller": seller, "platform": platform})
    return plan


def preview_refund(db, parcel, details, excluding=None):
    parts = _refund_plan(db, parcel, details, excluding)
    return (sum((part["platform"] for part in parts), Decimal(0)),
            sum((part["seller"] for part in parts), Decimal(0)))


def record_refund(db, parcel, row):
    """Runs under the parent order lock in the same transaction as applying the approved refund."""
    parts = _refund_plan(db, parcel, row.details, row.id)
    if parts:
        db.execute(text("""
            INSERT INTO public.commercial_voucher_funding_refunds
                (case_id, order_item_id, goods_vnd, seller_vnd, platform_vnd)
            VALUES (:case, :item, :goods, :seller, :platform)
            ON CONFLICT (case_id, order_item_id) DO NOTHING
        """), [dict(part, case=row.id) for part in parts])
    return sum((part["platform"] for part in parts), Decimal(0))
