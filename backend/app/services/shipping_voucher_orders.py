"""Commercial TEST order attachment and policy issuance for shipping vouchers."""

from json import dumps

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.models import Seller, SellerFinanceEvent, Shop, User
from app.services import shipping_voucher_preview
from app.services.mixed_voucher_reservations import stable_hash
from app.services.shipping_regions import PROVINCES, province_code


def installed(db):
    return (settings.commercial_live and settings.commercial_data_mode == 'TEST'
            and db.get_bind().dialect.name == 'postgresql' and db.scalar(text("""
                SELECT to_regclass('public.shipping_voucher_order_allocations') IS NOT NULL
            """)))


def require_orders(db):
    shipping_voucher_preview.require_hold_schema(db)
    if not installed(db):
        raise HTTPException(503, 'Schema voucher cước cho đơn hàng TEST chưa sẵn sàng.')


def issue(db, user, payload, *, expected_source):
    from app.services import local_shipping_vouchers
    from app.services.financial_reconciliation import can_review
    from app.services.seller_finance_service import event

    require_orders(db)
    if payload.fulfillment == ['INTERNAL']:
        local_shipping_vouchers.require_checkout(db)
        if payload.payment_method == 'PAYOS' and not local_shipping_vouchers.prepaid_available(db):
            raise HTTPException(409, 'Voucher cước payOS nội thành chưa khả dụng trên TEST.')
    elif payload.fulfillment != ['EXTERNAL']:
        raise HTTPException(409, 'Chọn một phương thức giao hàng cho voucher cước.')
    elif payload.payment_method is not None:
        raise HTTPException(422, 'Điều khoản phương thức thanh toán chỉ áp dụng cho voucher nội thành.')
    identity = db.execute(select(User.role, User.status, User.session_version)
                           .where(User.id == user.id).with_for_update()).one_or_none()
    expected_role = 'ADMIN' if expected_source == 'PLATFORM_FUNDED' else 'SELLER'
    if identity is None or tuple(identity) != (expected_role, 'ACTIVE', user.session_version):
        raise HTTPException(403, 'Tài khoản không có quyền phát hành voucher cước.')
    if payload.funding_source != expected_source or (expected_role == 'ADMIN' and not can_review(user)):
        raise HTTPException(403, 'Nguồn tài trợ không thuộc quyền của tài khoản này.')
    if expected_role == 'SELLER':
        owned = db.scalar(select(Shop.id).join(Seller).where(Shop.id == payload.shop_id,
                          Seller.user_id == user.id, Shop.status == 'ACTIVE').with_for_update(read=True))
        if owned is None:
            raise HTTPException(403, 'Shop không thuộc tài khoản Seller đang hoạt động.')
    if payload.shop_id is not None and db.get(Shop, payload.shop_id) is None:
        raise HTTPException(404, 'Không tìm thấy Shop áp dụng voucher cước.')
    if payload.customer_id is not None:
        if expected_role != 'ADMIN':
            raise HTTPException(403, 'Seller chỉ có thể phát hành voucher cước theo Shop.')
        if not db.scalar(select(User.id).where(User.id == payload.customer_id, User.role == 'CUSTOMER', User.status == 'ACTIVE')):
            raise HTTPException(404, 'Không tìm thấy Customer đang hoạt động.')
    if set(payload.destination_codes) - PROVINCES.keys():
        raise HTTPException(422, 'Khu vực voucher cước không hợp lệ.')
    db.execute(text('SELECT pg_advisory_xact_lock(414914059,hashtext(:code))'), {'code': payload.code})
    event_key = stable_hash(payload.code)[:32]
    terms = payload.model_dump(mode='json')
    if payload.payment_method in (None, 'COD'):
        terms.pop('payment_method')
    fingerprint = stable_hash(terms)
    previous = db.execute(text("""
        SELECT code,version,funding_source,shop_id,budget_vnd,issued_at FROM public.shipping_voucher_preview_policies
        WHERE code=:code
    """), {'code': payload.code}).mappings().one_or_none()
    if previous is not None:
        recorded = db.scalar(select(SellerFinanceEvent.id).where(SellerFinanceEvent.subject_type == 'SHIP_VOUCHER',
            SellerFinanceEvent.subject_id == event_key, SellerFinanceEvent.action == 'ISSUED',
            SellerFinanceEvent.actor_id == user.id, SellerFinanceEvent.evidence_ref == fingerprint))
        if recorded is None:
            raise HTTPException(409, 'Mã voucher cước đã tồn tại.')
        return dict(previous)
    if payload.ends_at <= db.scalar(text('SELECT clock_timestamp()')):
        raise HTTPException(422, 'Hạn kết thúc phải ở tương lai.')
    timing = {'starts_at': payload.starts_at, 'ends_at': payload.ends_at}
    data = payload.model_dump(exclude={'starts_at', 'ends_at'}) | timing
    result = db.execute(text("""
        INSERT INTO public.shipping_voucher_preview_policies
            (code,version,funding_source,fulfillment,shop_id,customer_id,destination_codes,starts_at,ends_at,
             min_subtotal_vnd,max_discount_vnd,fixed_vnd,percentage_bps,usage_limit,per_customer_limit,issued_by,issued_at,budget_vnd)
        VALUES (:code,:version,:funding_source,:fulfillment,:shop_id,:customer_id,:destination_codes,:starts_at,:ends_at,
             :min_subtotal_vnd,:max_discount_vnd,:fixed_vnd,:percentage_bps,:usage_limit,:per_customer_limit,:actor,clock_timestamp(),:budget_vnd)
        ON CONFLICT DO NOTHING RETURNING code,version,funding_source,shop_id,budget_vnd,issued_at
    """), data | {'actor': user.id, 'fulfillment': sorted(payload.fulfillment), 'version': (
        local_shipping_vouchers.PREPAID_VERSION if payload.payment_method == 'PAYOS' else 'shipping-v1'
    )}).mappings().one_or_none()
    if result is None:
        raise HTTPException(409, 'Mã voucher cước đã tồn tại.')
    event(db, user.id, 'SHIP_VOUCHER', event_key, 'ISSUED', evidence=fingerprint, reason=expected_source)
    return dict(result)


def financial_summary(db, user, code):
    from app.services import local_shipping_vouchers
    from app.services.financial_reconciliation import can_review

    require_orders(db)
    if not can_review(user):
        raise HTTPException(403, 'Cần quyền Admin tài chính.')
    row = db.execute(text("""
        SELECT p.code,p.funding_source,p.budget_vnd,e.active_uses,e.reserved_vnd,e.used_vnd,
               p.fulfillment=ARRAY['INTERNAL'] AS internal,
               coalesce(g.released_vnd,0) released_vnd,
               coalesce(g.awaiting_payment_vnd,0) awaiting_payment_vnd,
               coalesce(g.awaiting_settlement_vnd,0) awaiting_settlement_vnd,
               coalesce(g.settled_vnd,0) settled_vnd
        FROM public.shipping_voucher_preview_policies p
        CROSS JOIN LATERAL public.shipping_voucher_exposure(p.code,NULL) e
        LEFT JOIN LATERAL (
            SELECT sum(a.discount_vnd) FILTER (WHERE a.released OR
                       (a.order_id IS NULL AND (a.closed OR a.expires_at<=clock_timestamp()))) released_vnd,
                   sum(a.discount_vnd) FILTER (WHERE NOT a.released AND st.seller_order_id IS NULL
                       AND pay.status NOT IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')) awaiting_payment_vnd,
                   sum(a.discount_vnd) FILTER (WHERE NOT a.released AND st.seller_order_id IS NULL
                       AND pay.status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')) awaiting_settlement_vnd,
                   sum(a.discount_vnd) FILTER (WHERE NOT a.released AND st.seller_order_id IS NOT NULL) settled_vnd
            FROM public.shipping_voucher_effective_groups a
            LEFT JOIN public.payments pay ON pay.order_id=a.order_id
            LEFT JOIN public.seller_settlements st ON st.seller_order_id=a.parcel_id
            WHERE a.code=p.code
        ) g ON true
        WHERE p.code=:code AND p.issued_by IS NOT NULL
    """), {'code': code}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, 'Không tìm thấy voucher cước đã phát hành.')
    summary = dict(row)
    if summary.pop('internal') and local_shipping_vouchers.installed(db):
        local_funding = db.execute(text("""
            WITH used AS (
                SELECT a.parcel_id, (a.snapshot->>'shipping_discount_vnd')::bigint AS discount_vnd,
                       a.snapshot->>'funding_source' AS source
                FROM public.local_shipping_voucher_allocations a
                JOIN public.shipping_voucher_holds h ON h.id=a.hold_id
                LEFT JOIN public.local_shipping_voucher_releases release ON release.order_id=a.order_id
                WHERE h.code=:code AND release.order_id IS NULL
            ), confirmed AS (
                SELECT coalesce(sum(CASE WHEN u.source='PLATFORM_FUNDED'
                           AND c.outcome->>'local_shipping_platform_reversed_vnd' =
                               c.details->>'local_shipping_platform_reversed_vnd'
                           AND c.outcome->>'local_shipping_platform_reversed_vnd' ~ '^[0-9]{1,12}$'
                           THEN (c.outcome->>'local_shipping_platform_reversed_vnd')::bigint ELSE 0 END),0)
                           AS platform_reversed_vnd,
                       coalesce(sum(e.amount_vnd) FILTER (WHERE u.source='SELLER_FUNDED'),0)
                           AS seller_reversed_vnd
                FROM used u JOIN public.financial_cases c ON c.parcel_id=u.parcel_id
                    AND c.kind='REFUND' AND c.status='APPLIED' AND c.reviewed_by IS NOT NULL
                LEFT JOIN public.local_shipping_funding_events e ON e.parcel_id=u.parcel_id
                    AND e.case_id=c.id AND e.kind='REVERSAL'
            )
            SELECT platform_reversed_vnd AS local_platform_reversed_vnd,
                   seller_reversed_vnd AS local_seller_reversed_vnd,
                   (SELECT coalesce(sum(discount_vnd),0) FROM used) -
                       platform_reversed_vnd - seller_reversed_vnd AS local_net_funding_vnd
            FROM confirmed
        """), {'code': code}).mappings().one()
        summary.update(local_funding)
    return summary


def allocation(db, payload, customer_id, lines, gross_goods, gross_fee, *, lock=False):
    if payload.shipping_voucher_hold_id is None:
        return None
    require_orders(db)
    if payload.delivery_type != 'EXTERNAL' or settings.financial_ledger_w03_test_enabled:
        raise HTTPException(409, 'Phương thức này chưa được nghiệm thu quyết toán voucher cước.')
    if not db.scalar(text("""
        SELECT EXISTS(SELECT FROM pg_proc WHERE oid=to_regprocedure('public.protect_external_finance()')
            AND strpos(prosrc,'FROM public.shipping_voucher_order_allocations WHERE parcel_id=pid')>0)
    """)):
        raise HTTPException(503, 'Guard quyết toán voucher cước chưa sẵn sàng trên TEST.')
    key = {'hold': payload.shipping_voucher_hold_id, 'customer': customer_id}
    row = db.execute(text("""
        SELECT h.code,p.issued_by FROM public.shipping_voucher_holds h
        JOIN public.shipping_voucher_preview_policies p ON p.code=h.code
        WHERE h.id=:hold AND h.customer_id=:customer
    """), key).one_or_none()
    if not row or row.issued_by is None:
        raise HTTPException(404, 'Không tìm thấy voucher cước đã phát hành cho phiên này.')
    if lock:
        db.execute(text('SELECT pg_advisory_xact_lock(414914059,hashtext(:code))'), {'code': row.code})
    active = shipping_voucher_preview._held_row(db, customer_id, payload.shipping_voucher_hold_id)
    if not active or active['status'] != 'HELD':
        raise HTTPException(409, 'Giữ chỗ voucher cước đã hết hạn hoặc đã được hủy.')
    groups = [group for group in active['allocation']
              if group['shop_id'] == payload.mixed_shop_id and group['fulfillment'] == 'EXTERNAL']
    if len(groups) != 1:
        raise HTTPException(409, 'Voucher cước không áp dụng cho nhóm này.')
    group, = groups
    if (group['cart_item_ids'] != sorted(ci.id for ci in lines) or group['gross_goods_vnd'] != gross_goods
            or group['original_shipping_vnd'] != gross_fee or group['destination'] != province_code(payload.shipping_city)
            or group['service_date'] != payload.external_dispatch_date.isoformat()):
        raise HTTPException(409, 'Báo giá hoặc các dòng hàng của voucher cước đã thay đổi.')
    used = db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.shipping_voucher_order_allocations WHERE hold_id=:hold AND shop_id=:shop AND fulfillment='EXTERNAL')
    """), key | {'shop': payload.mixed_shop_id})
    if used:
        raise HTTPException(409, 'Nhóm voucher cước đã tạo đơn.')
    return group | {'voucher_code': row.code, 'hold_id': payload.shipping_voucher_hold_id}


def attach(db, snapshot, order, parcel):
    db.execute(text("""
        INSERT INTO public.shipping_voucher_order_allocations(hold_id,shop_id,fulfillment,order_id,parcel_id,snapshot)
        VALUES (:hold_id,:shop_id,:fulfillment,:order_id,:parcel_id,CAST(:snapshot AS jsonb))
    """), {**snapshot, 'order_id': order.id, 'parcel_id': parcel.id, 'snapshot': dumps(snapshot)})


def order_snapshot(db, order_id):
    if not installed(db):
        return None
    return db.scalar(text('SELECT snapshot FROM public.shipping_voucher_order_allocations WHERE order_id=:id'), {'id': order_id})


def snapshots_by_parcel(db, parcel_ids):
    if not parcel_ids or not installed(db):
        return {}
    return dict(db.execute(text("""
        SELECT a.parcel_id,a.snapshot FROM public.shipping_voucher_order_allocations a
        WHERE a.parcel_id=ANY(:ids)
    """), {'ids': list(parcel_ids)}).all())


def release_pre_handoff(db, order):
    if order.delivery_type != 'EXTERNAL' or not (snapshot := order_snapshot(db, order.id)):
        return
    db.execute(text('SELECT pg_advisory_xact_lock(414914059,hashtext(:code))'), {'code': snapshot['voucher_code']})
    db.execute(text("""
        INSERT INTO public.shipping_voucher_order_releases(order_id) VALUES (:order_id) ON CONFLICT DO NOTHING
    """), {'order_id': order.id})
    db.execute(text("""
        INSERT INTO public.shipping_voucher_closed_requests(customer_id,hold_id)
        SELECT h.customer_id,h.id FROM public.shipping_voucher_holds h WHERE h.id=:hold
          AND NOT EXISTS(SELECT FROM public.shipping_voucher_effective_groups g WHERE g.hold_id=h.id
            AND (g.order_id IS NULL AND NOT g.closed OR g.order_id IS NOT NULL AND NOT g.released))
        ON CONFLICT DO NOTHING
    """), {'hold': snapshot['hold_id']})
