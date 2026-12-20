"""Commercial TEST shipping voucher preview and pre-checkout quota holds."""

from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.services import shipping_voucher_pricing as pricing
from app.services.commercial_money import VND, is_whole, round_amount
from app.services.delivery_quote_service import issue_delivery_quote, verified_delivery_quote_id
from app.services.mixed_voucher_reservations import stable_hash
from app.services.shipping_regions import province_code


HOLD_TTL = timedelta(minutes=30)


def available(db):
    if (not settings.shipping_voucher_preview_enabled or not settings.mixed_checkout_available
            or db.get_bind().dialect.name != 'postgresql'):
        return False
    return db.scalar(text("SELECT to_regclass('public.shipping_voucher_preview_policies') IS NOT NULL"))


def policy_payment_method(policy):
    from app.services import local_shipping_vouchers

    if 'INTERNAL' not in policy.methods:
        return None
    return 'PAYOS' if policy.version == local_shipping_vouchers.PREPAID_VERSION else 'COD'


def _quote_digest(customer_id, details, *, payment_method=None):
    if details['group']['fulfillment'] == 'INTERNAL':
        if payment_method is not None:
            return stable_hash(['shipping-voucher-preview-local-v2', customer_id, details,
                                driver_rate_snapshot(), payment_method])
        return stable_hash(['shipping-voucher-preview-local-v1', customer_id, details, driver_rate_snapshot()])
    return stable_hash(['shipping-voucher-preview-v1', customer_id, details])


def driver_rate_snapshot():
    return format(settings.driver_earning_rate.normalize(), 'f')


def quote_proof(db, customer_id, shop_id, fulfillment, city, cart_item_ids, service_date, subtotal, freight, expires_at,
                *, payment_method=None):
    if shop_id is None or not available(db):
        return None
    destination = province_code(city)
    if not destination or not is_whole(Decimal(subtotal)) or not is_whole(Decimal(freight)):
        return None
    bound_method = payment_method if fulfillment == 'INTERNAL' else None
    driver = (round_amount(freight * settings.driver_earning_rate, VND)
              if fulfillment == 'INTERNAL' else Decimal(0))
    group = pricing.ShippingQuoteGroup(shop_id, fulfillment, destination, int(subtotal), int(freight), int(driver))
    details = {'group': asdict(group), 'cart_item_ids': sorted(cart_item_ids), 'service_date': service_date.isoformat()}
    token = issue_delivery_quote(_quote_digest(customer_id, details, payment_method=bound_method),
                                 settings.jwt_secret.get_secret_value(), expires_at=expires_at)
    return {**details, 'token': token, **({'payment_method': bound_method} if bound_method is not None else {})}


def _verified_groups(customer_id, proofs):
    groups = []
    seen_groups = set()
    seen_items = set()
    for proof in proofs:
        if proof.payment_method is not None and proof.group.fulfillment != 'INTERNAL':
            raise HTTPException(422, 'Phương thức thanh toán trong báo giá chỉ áp dụng cho giao nội thành.')
        details = {'group': proof.group.model_dump(), 'cart_item_ids': sorted(proof.cart_item_ids),
                   'service_date': proof.service_date.isoformat()}
        if not verified_delivery_quote_id(
            proof.token, _quote_digest(customer_id, details, payment_method=proof.payment_method),
            settings.jwt_secret.get_secret_value(),
        ):
            raise HTTPException(409, 'Cần báo giá cước còn hiệu lực cho đúng tài khoản và nhóm.')
        key = (proof.group.shop_id, proof.group.fulfillment)
        if key in seen_groups:
            raise HTTPException(409, 'Nhóm giao bị lặp trong phiên checkout.')
        seen_groups.add(key)
        items = set(proof.cart_item_ids)
        if len(items) != len(proof.cart_item_ids) or seen_items & items:
            raise HTTPException(409, 'Một dòng giỏ hàng chỉ thuộc một nhóm giao trong phép tính voucher cước.')
        seen_items.update(items)
        groups.append(pricing.ShippingQuoteGroup(**details['group']))
    return groups


def _require_policy_payment_method(db, policy, proofs):
    from app.services import local_shipping_vouchers

    required = policy_payment_method(policy)
    if required is None:
        return None
    internal_proofs = [proof for proof in proofs if proof.group.fulfillment == 'INTERNAL']
    if not internal_proofs:
        return required
    if required == 'PAYOS' and not local_shipping_vouchers.prepaid_available(db):
        raise HTTPException(409, 'Voucher cước payOS nội thành chưa khả dụng trên TEST.')
    for proof in internal_proofs:
        if (required == 'PAYOS' and proof.payment_method != 'PAYOS') or (
            proof.payment_method is not None and proof.payment_method != required
        ):
            raise HTTPException(422, f'Voucher cước nội thành này yêu cầu thanh toán {required}.')
    return required


def _policy_basis(db, policy, proofs, groups):
    scoped = [proof for proof in proofs if pricing.shipping_group_eligible(policy, proof.group)]
    required = policy_payment_method(policy)
    compatible = [
        proof for proof in scoped
        if proof.group.fulfillment != 'INTERNAL' or required is None
        or proof.payment_method == required or (required == 'COD' and proof.payment_method is None)
    ]
    # If no group qualifies, keep the actionable wrong-payment error for a scoped group.
    _require_policy_payment_method(db, policy, compatible or scoped)
    keys = {(proof.group.shop_id, proof.group.fulfillment) for proof in compatible}
    return compatible, [group for group in groups if (group.shop_id, group.fulfillment) in keys], required


def _policy(db, code):
    row = db.execute(text("""
        SELECT version, funding_source, fulfillment, shop_id, customer_id, destination_codes,
               starts_at, ends_at, min_subtotal_vnd, max_discount_vnd, fixed_vnd, percentage_bps,
               usage_limit, per_customer_limit
        FROM public.shipping_voucher_preview_policies WHERE code=:code
    """), {'code': code}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, 'Không tìm thấy voucher cước.')
    policy_data = dict(row)
    limits = (policy_data.pop('usage_limit'), policy_data.pop('per_customer_limit'))
    policy_data['methods'] = frozenset(policy_data.pop('fulfillment'))
    policy_data['destinations'] = frozenset(policy_data.pop('destination_codes'))
    try:
        policy = pricing.ShippingVoucherPolicy(**policy_data)
    except ValueError as error:
        raise HTTPException(503, 'Điều khoản voucher cước chưa hợp lệ.') from error
    return policy, limits


def _allocation(policy, groups, customer_id, now):
    try:
        allocations = pricing.allocate_shipping_voucher(policy, groups, customer_id=customer_id,
                                                         at=now)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return {
        'status': 'PREVIEW_ONLY',
        'total_shipping_discount_vnd': sum(item.shipping_discount_vnd for item in allocations),
        'groups': [{**asdict(item.quote), 'policy_version': item.policy_version, 'funding_source': item.funding_source,
            'platform_funded_vnd': item.platform_funded_vnd, 'seller_funded_vnd': item.seller_funded_vnd,
            'shipping_discount_vnd': item.shipping_discount_vnd, 'customer_shipping_vnd': item.customer_shipping_vnd,
            'seller_freight_entitlement_vnd': item.seller_freight_entitlement_vnd} for item in allocations],
    }


def preview(db, customer_id, code, proofs):
    if not available(db):
        raise HTTPException(503, 'Xem trước voucher cước chỉ khả dụng trên Commercial TEST đã chuẩn bị.')
    groups = _verified_groups(customer_id, proofs)
    policy, _ = _policy(db, code)
    _, groups, required_method = _policy_basis(db, policy, proofs, groups)
    calculated = _allocation(policy, groups, customer_id, db.scalar(text('SELECT clock_timestamp()')))
    if required_method is not None:
        calculated['groups'] = [
            group | {'payment_method': required_method} if group['fulfillment'] == 'INTERNAL' else group
            for group in calculated['groups']
        ]
    return calculated | {'voucher': {
        'code': code, 'discount_type': 'FIXED' if policy.fixed_vnd is not None else 'PERCENTAGE',
        'discount_value': policy.fixed_vnd if policy.fixed_vnd is not None else Decimal(policy.percentage_bps) / 100,
        'max_discount': policy.max_discount_vnd, 'min_subtotal': policy.min_subtotal_vnd, 'ends_at': policy.ends_at,
        'fulfillment': sorted(policy.methods), 'destinations': sorted(policy.destinations),
        **({'payment_method': required_method} if required_method is not None else {}),
    }}


def require_hold_schema(db):
    if not settings.shipping_voucher_hold_enabled or not available(db) or not db.scalar(text("""
        SELECT to_regclass('public.shipping_voucher_holds') IS NOT NULL
           AND to_regclass('public.shipping_voucher_closed_requests') IS NOT NULL
           AND (SELECT count(*)=1 AND bool_and(data_mode='TEST') FROM public.commercial_provenance)
    """)):
        raise HTTPException(503, 'Giữ lượt voucher cước chỉ khả dụng trên Commercial TEST đã chuẩn bị.')


def _held_row(db, customer_id, hold_id):
    return db.execute(text("""
        SELECT h.code, h.request_hash, h.allocation, h.discount_vnd, h.expires_at,
             CASE WHEN c.hold_id IS NOT NULL THEN 'RELEASED'
                  WHEN h.expires_at <= clock_timestamp() THEN 'EXPIRED' ELSE 'HELD' END status
        FROM public.shipping_voucher_holds h LEFT JOIN public.shipping_voucher_closed_requests c
          ON (h.customer_id,h.id)=(c.customer_id,c.hold_id)
        WHERE h.id=:hold_id AND h.customer_id=:customer_id
    """), {'hold_id': hold_id, 'customer_id': customer_id}).mappings().one_or_none()


def _closed(db, customer_id, hold_id):
    return db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.shipping_voucher_closed_requests WHERE customer_id=:customer_id AND hold_id=:hold_id)
    """), {'hold_id': hold_id, 'customer_id': customer_id})


def _view(hold_id, row):
    from app.services import local_shipping_vouchers

    groups = [
        group | {'payment_method': 'PAYOS' if local_shipping_vouchers.prepaid(group) else 'COD'}
        if group.get('fulfillment') == 'INTERNAL' else group
        for group in row['allocation']
    ]
    return {'hold_id': hold_id, 'code': row['code'], 'status': row['status'], 'expires_at': row['expires_at'],
            'total_shipping_discount_vnd': row['discount_vnd'], 'groups': groups}


def read_hold(db, customer_id, hold_id):
    row = _held_row(db, customer_id, hold_id)
    if row:
        return _view(hold_id, row)
    if _closed(db, customer_id, hold_id):
        return {'hold_id': hold_id, 'status': 'RELEASED'}
    raise HTTPException(404, 'Không tìm thấy phiên giữ lượt voucher cước.')


def create_hold(db, customer_id, payload, *, verify_cart):
    from json import dumps

    hold_id = str(payload.hold_id)
    code = payload.voucher_code
    proofs = sorted(payload.proofs, key=lambda proof: (proof.group.shop_id, proof.group.fulfillment))

    def binding_for(bound_proofs):
        return stable_hash([code, payload.expected_discounts_vnd, [
            (proof.group.model_dump(), sorted(proof.cart_item_ids), proof.service_date.isoformat(),
             *([] if proof.payment_method is None else [proof.payment_method])) for proof in bound_proofs]])

    def expected_group_proofs(candidates):
        return [proof for proof in candidates
                if f'{proof.group.shop_id}:{proof.group.fulfillment}' in payload.expected_discounts_vnd]

    if _closed(db, customer_id, hold_id):
        raise HTTPException(409, 'Phiên giữ lượt voucher cước đã đóng.')
    existing = _held_row(db, customer_id, hold_id)
    if existing:
        # Old holds bound all groups. New holds bind only the confirmed allocation.
        if existing['request_hash'] not in {binding_for(proofs), binding_for(expected_group_proofs(proofs))}:
            raise HTTPException(409, 'Phiên giữ lượt voucher cước đã dùng dữ liệu khác.')
        return _view(hold_id, existing), False

    # Same lock for every Customer contending for a code. A hash collision
    # only serializes two unrelated codes; the quota query still uses the code.
    groups = _verified_groups(customer_id, proofs)
    policy, limits = _policy(db, code)
    scoped_proofs, groups, _ = _policy_basis(db, policy, proofs, groups)
    if scoped_proofs:
        verify_cart(scoped_proofs)
    db.execute(text('SELECT pg_advisory_xact_lock(414914059, hashtext(:code))'), {'code': code})
    _verified_groups(customer_id, proofs)
    now = db.scalar(text('SELECT clock_timestamp()'))
    calculated = _allocation(policy, groups, customer_id, now)
    rows = calculated['groups']
    proof_by_group = {(proof.group.shop_id, proof.group.fulfillment): proof for proof in scoped_proofs}
    for row in rows:
        proof = proof_by_group[row['shop_id'], row['fulfillment']]
        row.update(cart_item_ids=sorted(proof.cart_item_ids), service_date=proof.service_date.isoformat())
        if row['fulfillment'] == 'INTERNAL':
            row['driver_earning_rate'] = driver_rate_snapshot()
    amounts = {f"{row['shop_id']}:{row['fulfillment']}": row['shipping_discount_vnd'] for row in rows}
    if amounts != payload.expected_discounts_vnd:
        raise HTTPException(409, 'Phần giảm cước đã thay đổi. Hãy kiểm tra lại báo giá.')
    binding = binding_for(expected_group_proofs(scoped_proofs))
    total, personal = db.execute(text("""
        SELECT count(*), count(*) FILTER (WHERE h.customer_id=:customer_id)
        FROM public.shipping_voucher_holds h LEFT JOIN public.shipping_voucher_closed_requests c
          ON (h.customer_id,h.id)=(c.customer_id,c.hold_id)
        WHERE h.code=:code AND h.expires_at>:now AND c.hold_id IS NULL
    """), {'code': code, 'customer_id': customer_id, 'now': now}).one()
    if total >= limits[0] or personal >= limits[1]:
        raise HTTPException(409, 'Voucher cước đã hết lượt giữ chỗ.')
    from app.services import local_shipping_vouchers, shipping_voucher_orders
    order_schema = shipping_voucher_orders.installed(db)
    if order_schema:
        budget = db.execute(text("""
            SELECT p.budget_vnd,e.active_uses,e.customer_uses,e.reserved_vnd+e.used_vnd exposure
            FROM public.shipping_voucher_preview_policies p
            CROSS JOIN LATERAL public.shipping_voucher_exposure(p.code,:customer_id) e WHERE p.code=:code
        """), {'code': code, 'customer_id': customer_id}).one()
        if budget.budget_vnd is not None and any(row['fulfillment'] == 'INTERNAL' for row in rows):
            local_shipping_vouchers.require_checkout(db)
        if budget.active_uses >= limits[0] or budget.customer_uses >= limits[1]:
            raise HTTPException(409, 'Voucher cước đã hết lượt giữ chỗ.')
        if budget.budget_vnd is not None and budget.exposure + calculated['total_shipping_discount_vnd'] > budget.budget_vnd:
            raise HTTPException(409, 'Voucher cước không còn đủ ngân sách.')
    held_ids = db.scalars(text("""
        SELECT CAST(item.value AS integer) FROM public.shipping_voucher_holds h
        LEFT JOIN public.shipping_voucher_closed_requests c ON (h.customer_id,h.id)=(c.customer_id,c.hold_id)
        CROSS JOIN LATERAL jsonb_array_elements(h.allocation) AS g(value)
        CROSS JOIN LATERAL jsonb_array_elements_text(g.value->'cart_item_ids') AS item(value)
        WHERE h.customer_id=:customer_id AND h.expires_at>:now AND c.hold_id IS NULL
    """), {'customer_id': customer_id, 'now': now})
    if set(held_ids) & {line for row in rows for line in row['cart_item_ids']}:
        raise HTTPException(409, 'Dòng hàng đã được giữ ưu đãi cước ở một phiên khác.')
    proof_columns, proof_values = (', quote_basis', ', CAST(:basis AS jsonb)') if order_schema else ('', '')
    created = db.scalar(text(f"""
        INSERT INTO public.shipping_voucher_holds (id, customer_id, code, request_hash, allocation,
             discount_vnd, created_at, expires_at{proof_columns})
        VALUES (:id, :customer_id, :code, :hash, CAST(:allocation AS jsonb), :discount, :now, :expires_at{proof_values})
        ON CONFLICT DO NOTHING RETURNING id
    """), {'id': hold_id, 'customer_id': customer_id, 'code': code, 'hash': binding, 'allocation': dumps(rows),
           'discount': calculated['total_shipping_discount_vnd'], 'now': now, 'expires_at': min(now + HOLD_TTL, policy.ends_at),
           'basis': dumps([asdict(group) for group in groups])})
    if created is None:
        raise HTTPException(409, 'Định danh phiên giữ lượt không khả dụng.')
    return read_hold(db, customer_id, hold_id), True


def close_hold(db, customer_id, hold_id):
    row = _held_row(db, customer_id, hold_id)
    if row:
        db.execute(text('SELECT pg_advisory_xact_lock(414914059, hashtext(:code))'), {'code': row['code']})
    db.execute(text("""
        INSERT INTO public.shipping_voucher_closed_requests (customer_id, hold_id)
        VALUES (:customer_id, :hold_id) ON CONFLICT DO NOTHING
    """), {'customer_id': customer_id, 'hold_id': hold_id})
    return read_hold(db, customer_id, hold_id)
