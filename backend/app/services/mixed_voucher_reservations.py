"""Append-only voucher plans, serialized by the existing Voucher row lock."""

from dataclasses import dataclass
from datetime import timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.models import Voucher


PLAN_TTL = timedelta(minutes=30)


def schema_present(db):
    if not settings.commercial_live or settings.commercial_data_mode != 'TEST' or db.get_bind().dialect.name != 'postgresql':
        return False
    footprints = db.execute(text("""
        SELECT to_regclass('public.' || name) IS NOT NULL FROM unnest(ARRAY[
            'mixed_voucher_plans', 'mixed_voucher_groups', 'mixed_voucher_orders', 'mixed_voucher_cancellations',
            'mixed_voucher_closed_requests'
        ]) AS name
    """)).scalars().all()
    if any(footprints) and not all(footprints):
        raise HTTPException(503, 'Dữ liệu giữ lượt voucher theo nhóm chưa sẵn sàng.')
    return all(footprints)


def require_test(db):
    if not settings.mixed_checkout_available or not schema_present(db):
        raise HTTPException(503, 'Giữ lượt voucher theo nhóm chỉ khả dụng trên Commercial TEST.')


def stable_hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()


def policy_hash(voucher, terms, funding):
    fields = ('id', 'code', 'scope', 'shop_id', 'discount_type', 'discount_value', 'max_discount',
              'min_subtotal', 'starts_at', 'ends_at', 'is_active', 'usage_limit', 'per_customer_limit')
    policy_terms = dict(terms)
    if policy_terms.get("allow_partial_discount") is False:
        policy_terms.pop("allow_partial_discount")
    return stable_hash([{field: getattr(voucher, field) for field in fields}, policy_terms, dict(funding)])


def snapshot_line(item, amount):
    return {'id': item.id, 'product_id': item.product_id, 'variant_id': item.variant_id,
            'quantity': item.quantity, 'option_ids': sorted(item.option_ids or ()), 'gross_vnd': int(amount)}


def eligibility_digest(customer_id, shop_id, fulfillment, service_date, lines, *, pricing=None):
    items = [snapshot_line(item, amount) for item, amount in sorted(lines, key=lambda row: row[0].id)]
    binding = ['mixed-voucher-eligibility-v1', customer_id, shop_id, fulfillment, service_date, items]
    if pricing is not None:
        binding.append(pricing)
    return stable_hash(binding)


@dataclass(frozen=True)
class GroupVoucher:
    plan_id: str
    shop_id: int
    fulfillment: str
    voucher: Voucher
    discount_vnd: Decimal
    line_discounts: dict[int, Decimal]
    eligible_line_ids: set[int]
    minimum_payable_adjusted: bool

    @property
    def key(self):
        return {'plan_id': self.plan_id, 'shop_id': self.shop_id, 'fulfillment': self.fulfillment}


def quota(db, voucher_id, customer_id):
    """Effective leases globally and effective uses plus leases for this Customer."""
    weight = db.execute(text("""
        WITH effective AS (
            SELECT p.customer_id, EXISTS (SELECT FROM public.mixed_voucher_orders a WHERE a.plan_id=p.id) applied
            FROM public.mixed_voucher_plans p
            WHERE p.voucher_id=:voucher_id AND EXISTS (
                SELECT FROM public.mixed_voucher_groups g
                LEFT JOIN public.mixed_voucher_cancellations c USING (plan_id, shop_id, fulfillment)
                WHERE g.plan_id=p.id AND c.plan_id IS NULL
                    AND (p.expires_at > statement_timestamp() OR EXISTS (
                        SELECT FROM public.mixed_voucher_orders a WHERE a.plan_id=p.id))
            )
        )
        SELECT count(*) FILTER (WHERE NOT applied), count(*) FILTER (WHERE customer_id=:customer_id)
        FROM effective
    """), {'voucher_id': voucher_id, 'customer_id': customer_id}).one()
    return tuple(weight)


def exposure(db, voucher_id):
    """Held and applied VND, reduced by verified funding reversals on applied orders."""
    return db.scalar(text("""
        SELECT coalesce(sum(g.discount_vnd - coalesce((
            SELECT sum(r.seller_vnd + r.platform_vnd)
            FROM public.commercial_voucher_funding_refunds r
            JOIN public.commercial_voucher_item_funding f USING (order_item_id)
            JOIN public.order_items i ON i.id=f.order_item_id
            WHERE i.order_id=a.order_id AND f.voucher_id=p.voucher_id
        ), 0)), 0)
        FROM public.mixed_voucher_plans p
        JOIN public.mixed_voucher_groups g ON g.plan_id=p.id
        LEFT JOIN public.mixed_voucher_orders a USING (plan_id, shop_id, fulfillment)
        LEFT JOIN public.mixed_voucher_cancellations c USING (plan_id, shop_id, fulfillment)
        WHERE p.voucher_id=:voucher_id AND c.plan_id IS NULL
            AND (a.plan_id IS NOT NULL OR p.expires_at > statement_timestamp())
    """), {'voucher_id': voucher_id})


def existing_plan(db, plan_id, customer_id):
    plan = db.execute(text("""
        SELECT * FROM public.mixed_voucher_plans WHERE id=:plan_id
    """), {'plan_id': plan_id}).mappings().one_or_none()
    if plan and plan['customer_id'] != customer_id:
        raise HTTPException(404, 'Không tìm thấy phiên voucher.')
    return plan


def request_closed(db, plan_id, customer_id):
    return db.scalar(text("""
        SELECT EXISTS (SELECT FROM public.mixed_voucher_closed_requests WHERE plan_id=:plan_id AND customer_id=:customer_id)
    """), {'plan_id': plan_id, 'customer_id': customer_id})


def require_no_overlap(db, customer_id, line_ids):
    active = db.scalar(text("""
        SELECT EXISTS (
            SELECT FROM public.mixed_voucher_plans p JOIN public.mixed_voucher_groups g ON g.plan_id=p.id
            LEFT JOIN public.mixed_voucher_orders a USING (plan_id, shop_id, fulfillment)
            LEFT JOIN public.mixed_voucher_cancellations c USING (plan_id, shop_id, fulfillment)
            CROSS JOIN LATERAL jsonb_array_elements(g.cart_snapshot) line
            WHERE p.customer_id=:customer_id AND p.expires_at > statement_timestamp()
                AND c.plan_id IS NULL AND a.plan_id IS NULL AND CAST(line->>'id' AS integer)=ANY(:line_ids))
    """), {'customer_id': customer_id, 'line_ids': list(line_ids)})
    if active:
        raise HTTPException(409, 'Dòng hàng đã có ưu đãi đang giữ trong phiên khác.')


def plan_view(db, plan):
    rows = db.execute(text("""
        SELECT g.shop_id, g.fulfillment, g.discount_vnd, a.order_id, c.plan_id IS NOT NULL cancelled
        FROM public.mixed_voucher_groups g LEFT JOIN public.mixed_voucher_orders a USING (plan_id, shop_id, fulfillment)
        LEFT JOIN public.mixed_voucher_cancellations c USING (plan_id, shop_id, fulfillment)
        WHERE g.plan_id=:plan_id ORDER BY g.shop_id, g.fulfillment
    """), {'plan_id': plan['id']}).mappings()
    return {'plan_id': str(plan['id']), 'code': db.scalar(select(Voucher.code).where(Voucher.id == plan['voucher_id'])),
            'discount_vnd': plan['discount_vnd'], 'expires_at': plan['expires_at'],
            'groups': [dict(row) for row in rows]}


def create_plan(db, *, plan_id, customer_id, voucher, terms, funding, groups, request_hash, discount_vnd):
    now = db.scalar(text('SELECT clock_timestamp()'))
    expires = now + PLAN_TTL
    if voucher.ends_at is not None:
        expires = min(expires, voucher.ends_at.replace(tzinfo=timezone.utc))
    if expires <= now:
        raise HTTPException(409, 'Voucher đã hết hạn.')
    inserted = db.scalar(text("""
        INSERT INTO public.mixed_voucher_plans
            (id, customer_id, voucher_id, request_hash, policy_hash, discount_vnd, created_at, expires_at)
        VALUES (:plan_id, :customer_id, :voucher_id, :request_hash, :policy_hash, :discount, :now, :expires)
        ON CONFLICT DO NOTHING RETURNING id
    """), {'plan_id': plan_id, 'customer_id': customer_id, 'voucher_id': voucher.id, 'request_hash': request_hash,
           'policy_hash': policy_hash(voucher, terms, funding), 'discount': discount_vnd, 'now': now, 'expires': expires})
    if inserted is None:
        raise HTTPException(409, 'Định danh phiên voucher đã được dùng.')
    db.execute(text("""
        INSERT INTO public.mixed_voucher_groups (plan_id, shop_id, fulfillment, discount_vnd, cart_snapshot)
        VALUES (:plan_id, :shop_id, :fulfillment, :discount_vnd, CAST(:cart_snapshot AS jsonb))
    """), [{**group, 'plan_id': plan_id, 'cart_snapshot': json.dumps(group['cart_snapshot'])} for group in groups])
    return plan_view(db, existing_plan(db, plan_id, customer_id))


def load_group(db, *, plan_id, customer_id, shop_id, fulfillment, lines, lock):
    from app.services import commercial_vouchers

    require_test(db)
    plan = existing_plan(db, plan_id, customer_id)
    if plan is None:
        raise HTTPException(404, 'Không tìm thấy phiên voucher.')
    query = select(Voucher).where(Voucher.id == plan['voucher_id']).execution_options(populate_existing=True)
    voucher = db.scalar(query.with_for_update() if lock else query)
    group = db.execute(text("""
        SELECT g.cart_snapshot, g.discount_vnd, a.order_id, c.plan_id IS NOT NULL cancelled,
               p.expires_at <= clock_timestamp() expired
        FROM public.mixed_voucher_groups g JOIN public.mixed_voucher_plans p ON p.id=g.plan_id
        LEFT JOIN public.mixed_voucher_orders a USING (plan_id, shop_id, fulfillment)
        LEFT JOIN public.mixed_voucher_cancellations c USING (plan_id, shop_id, fulfillment)
        WHERE g.plan_id=:plan_id AND g.shop_id=:shop_id AND g.fulfillment=:fulfillment
    """), {'plan_id': plan_id, 'shop_id': shop_id, 'fulfillment': fulfillment}).mappings().one_or_none()
    if not group or group['expired'] or group['cancelled'] or group['order_id'] is not None:
        raise HTTPException(409, 'Nhóm voucher đã hết hạn, đã hủy hoặc đã tạo đơn.')
    terms = commercial_vouchers.get_terms(db, voucher.id)
    funding = commercial_vouchers.funding_policy(db, voucher)
    if not terms or not terms['enabled'] or not funding or policy_hash(voucher, terms, funding) != plan['policy_hash']:
        raise HTTPException(409, 'Điều khoản voucher đã thay đổi. Hãy kiểm tra lại ưu đãi.')
    commercial_vouchers.require_segment(db, voucher, terms, customer_id)
    discounts = {row['id']: Decimal(row['discount_vnd']) for row in group['cart_snapshot'] if row['discount_vnd']}
    eligible_line_ids = {row['id'] for row in group['cart_snapshot'] if row['eligible']}
    current = [snapshot_line(item, amount) | {'discount_vnd': int(discounts.get(item.id, 0)),
                                              'eligible': item.id in eligible_line_ids}
               for item, amount in sorted(lines, key=lambda row: row[0].id)]
    adjusted_lines = {row['id'] for row in group['cart_snapshot'] if row.get('minimum_payable_adjusted') is True}
    for row in current:
        if row['id'] in adjusted_lines:
            row['minimum_payable_adjusted'] = True
    if current != group['cart_snapshot'] or sum(discounts.values()) != group['discount_vnd']:
        raise HTTPException(409, 'Dòng hàng hoặc giá trong nhóm voucher đã thay đổi.')
    return GroupVoucher(str(plan_id), shop_id, fulfillment, voucher, Decimal(group['discount_vnd']), discounts,
                        eligible_line_ids, bool(adjusted_lines))


def attach_order(db, allocation, order_id):
    first = not db.scalar(text('SELECT EXISTS (SELECT FROM public.mixed_voucher_orders WHERE plan_id=:plan_id)'), allocation.key)
    try:
        db.execute(text("""
            INSERT INTO public.mixed_voucher_orders (plan_id, shop_id, fulfillment, order_id)
            VALUES (:plan_id, :shop_id, :fulfillment, :order_id)
        """), allocation.key | {'order_id': order_id})
    except IntegrityError as error:
        if getattr(getattr(error.orig, 'diag', None), 'constraint_name', None) != 'mixed_voucher_attached_before_expiry':
            raise
        raise HTTPException(409, 'Phiên voucher đã hết hạn. Vui lòng kiểm tra lại tổng tiền.') from None
    if first:
        allocation.voucher.used_count += 1


def cancel_group(db, voucher, key):
    """Called under Voucher lock after the caller proves cancellation eligibility."""
    inserted = db.scalar(text("""
        INSERT INTO public.mixed_voucher_cancellations (plan_id, shop_id, fulfillment)
        VALUES (:plan_id, :shop_id, :fulfillment) ON CONFLICT DO NOTHING RETURNING 1
    """), key)
    if not inserted:
        return
    used, remaining = db.execute(text("""
        SELECT EXISTS (SELECT FROM public.mixed_voucher_orders WHERE plan_id=:plan_id), EXISTS (
            SELECT FROM public.mixed_voucher_groups g LEFT JOIN public.mixed_voucher_cancellations c
                USING (plan_id, shop_id, fulfillment)
            WHERE g.plan_id=:plan_id AND c.plan_id IS NULL)
    """), key).one()
    if used and not remaining:
        if voucher.used_count <= 0:
            raise HTTPException(409, 'Số lượt voucher cần được đối soát.')
        voucher.used_count -= 1


def cancel_unordered(db, plan_id, customer_id):
    plan = existing_plan(db, plan_id, customer_id)
    if plan is None:
        db.execute(text("""
            INSERT INTO public.mixed_voucher_closed_requests (customer_id, plan_id)
            VALUES (:customer_id, :plan_id) ON CONFLICT DO NOTHING
        """), {'customer_id': customer_id, 'plan_id': plan_id})
        return {'plan_id': plan_id, 'status': 'CANCELLED_UNCOMMITTED'}
    voucher = db.scalar(select(Voucher).where(Voucher.id == plan['voucher_id']).with_for_update()
                        .execution_options(populate_existing=True))
    groups = db.execute(text("""
        SELECT g.plan_id, g.shop_id, g.fulfillment FROM public.mixed_voucher_groups g
        LEFT JOIN public.mixed_voucher_orders a USING (plan_id, shop_id, fulfillment)
        LEFT JOIN public.mixed_voucher_cancellations c USING (plan_id, shop_id, fulfillment)
        WHERE g.plan_id=:plan_id AND a.plan_id IS NULL AND c.plan_id IS NULL
        ORDER BY g.shop_id, g.fulfillment
    """), {'plan_id': plan_id}).mappings().all()
    for group in groups:
        cancel_group(db, voucher, dict(group))
    return plan_view(db, plan)


def release_cancelled_order(db, order_id):
    if not schema_present(db):
        return
    record = db.execute(text("""
        SELECT a.plan_id, a.shop_id, a.fulfillment, p.voucher_id
        FROM public.mixed_voucher_orders a JOIN public.mixed_voucher_plans p ON p.id=a.plan_id
        WHERE a.order_id=:order_id
    """), {'order_id': order_id}).mappings().one_or_none()
    if record:
        voucher = db.scalar(select(Voucher).where(Voucher.id == record['voucher_id']).with_for_update()
                            .execution_options(populate_existing=True))
        cancel_group(db, voucher, dict(record))


def has_bound_order(db, order_id):
    return schema_present(db) and db.scalar(text("""
        SELECT EXISTS (SELECT FROM public.mixed_voucher_orders WHERE order_id=:order_id)
    """), {'order_id': order_id})
