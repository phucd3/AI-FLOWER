"""Commercial voucher eligibility and budget, using existing checkout redemptions."""

import json
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select, text

from app.config import settings
from app.crm_models import CRMPolicyVersion
from app.models import Product, ProductVariant, Shop, VoucherRedemption


FIELDS = {"budget_vnd", "funded_by", "product_ids", "variant_ids", "target_segment"}


def available(db):
    return settings.commercial_live and db.get_bind().dialect.name == "postgresql"


def get_terms(db, voucher_id):
    if not available(db):
        return None
    return db.execute(text("""
        SELECT budget_vnd, funded_by, product_ids, variant_ids, target_segment, enabled
        FROM public.commercial_voucher_terms WHERE voucher_id = :id
    """), {"id": voucher_id}).mappings().one_or_none()


def save_terms(db, voucher, terms, enabled):
    if not available(db):
        raise HTTPException(422, "Điều khoản voucher này chỉ có trên Commercial")
    products = set(db.scalars(select(Product.id).where(
        Product.shop_id == voucher.shop_id, Product.id.in_(terms["product_ids"]))))
    variants = set(db.scalars(select(ProductVariant.id).join(Product).where(
        Product.shop_id == voucher.shop_id, ProductVariant.id.in_(terms["variant_ids"]))))
    if products != set(terms["product_ids"]) or variants != set(terms["variant_ids"]):
        raise HTTPException(422, "Sản phẩm hoặc SKU chưa thuộc cửa hàng của voucher")
    if terms["target_segment"] and not active_rfm(db):
        raise HTTPException(409, "Chưa có chính sách RFM đang hiệu lực")
    db.execute(text("""
        INSERT INTO public.commercial_voucher_terms
            (voucher_id, budget_vnd, funded_by, product_ids, variant_ids, target_segment, enabled)
        VALUES (:id, :budget_vnd, :funded_by, CAST(:product_ids AS jsonb), CAST(:variant_ids AS jsonb), :target_segment, :enabled)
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
    shop = db.get(Shop, voucher.shop_id)
    if not shop:
        raise HTTPException(400, "Voucher không còn áp dụng cho cửa hàng này")
    rows = _crm_customer_rows(db, customer_id=customer_id, seller_id=shop.seller_id, shop_id=shop.id)
    fact = rows[0] if rows else None
    if _crm_rfm_segment(fact, policy.policy_json) != terms["target_segment"]:
        raise HTTPException(400, "Voucher không áp dụng cho tài khoản này")


def validate_budget(db, voucher_id, amount, budget):
    # Checkout holds the Voucher row lock before counting reservations and writes
    # the redemption inside the same transaction. Quotes only preview capacity.
    reserved = db.scalar(select(func.coalesce(func.sum(VoucherRedemption.discount_amount), 0))
                         .where(VoucherRedemption.voucher_id == voucher_id))
    if Decimal(reserved) + amount > budget:
        raise HTTPException(409, "Voucher không còn đủ ngân sách cho giỏ hàng này")
