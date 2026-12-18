"""Immutable Commercial TEST shipping voucher allocation for internal COD."""

from decimal import Decimal
from json import dumps

from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.services import shipping_voucher_preview
from app.services.commercial_money import VND, round_amount
from app.services.shipping_regions import province_code


def installed(db):
    if (not settings.commercial_live or settings.commercial_data_mode != 'TEST'
            or db.get_bind().dialect.name != 'postgresql'):
        return False
    schema = db.scalar(text("""
        SELECT to_regclass('public.local_shipping_voucher_allocations') IS NOT NULL
           AND to_regclass('public.local_shipping_voucher_releases') IS NOT NULL
           AND to_regclass('public.local_shipping_funding_events') IS NOT NULL
           AND to_regclass('public.commercial_provenance') IS NOT NULL
    """))
    return schema and db.scalar(text("""
        SELECT count(*)=1 AND bool_and(data_mode='TEST') FROM public.commercial_provenance
    """))


def available(db):
    return (settings.mixed_checkout_available and settings.shipping_voucher_preview_enabled
            and settings.shipping_voucher_hold_enabled and not settings.financial_ledger_w03_test_enabled
            and installed(db))


def require_checkout(db):
    if not available(db):
        raise HTTPException(409, 'Voucher cước COD nội thành chưa khả dụng trên đích này.')


def _lock_code(db, code):
    db.execute(text('SELECT pg_advisory_xact_lock(414914059,hashtext(:code))'), {'code': code})


def allocation(db, *, hold_id, customer_id, shop_id, lines, gross_goods, gross_fee, city, service_date, lock=False):
    if hold_id is None:
        return None
    require_checkout(db)
    shipping_voucher_preview.require_hold_schema(db)
    key = {'hold': hold_id, 'customer': customer_id, 'shop': shop_id}
    code = db.scalar(text("""
        SELECT h.code FROM public.shipping_voucher_holds h
        JOIN public.shipping_voucher_preview_policies p ON p.code=h.code
        WHERE h.id=:hold AND h.customer_id=:customer AND p.fulfillment=ARRAY['INTERNAL']
          AND p.issued_by IS NOT NULL
    """), key)
    if code is None:
        raise HTTPException(404, 'Không tìm thấy voucher cước nội thành đã phát hành cho phiên này.')
    if lock:
        _lock_code(db, code)
    held = shipping_voucher_preview._held_row(db, customer_id, hold_id)
    if not held or held['status'] != 'HELD':
        raise HTTPException(409, 'Giữ chỗ voucher cước đã hết hạn hoặc đã được hủy.')
    group = next((row for row in held['allocation']
                  if row['shop_id'] == shop_id and row['fulfillment'] == 'INTERNAL'), None)
    if group is None:
        raise HTTPException(409, 'Voucher cước không áp dụng cho nhóm này.')
    rate = settings.driver_earning_rate
    if (group['cart_item_ids'] != sorted(item.id for item in lines)
            or group['gross_goods_vnd'] != gross_goods or group['original_shipping_vnd'] != gross_fee
            or group['destination'] != province_code(city) or group['service_date'] != service_date.isoformat()
            or group.get('driver_earning_rate') != shipping_voucher_preview.driver_rate_snapshot()
            or group['driver_entitlement_vnd'] != round_amount(Decimal(gross_fee) * rate, VND)):
        raise HTTPException(409, 'Báo giá cước hoặc các dòng hàng đã thay đổi.')
    if db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.local_shipping_voucher_allocations WHERE hold_id=:hold AND shop_id=:shop)
    """), key):
        raise HTTPException(409, 'Nhóm voucher cước đã tạo đơn.')
    return group | {'voucher_code': code, 'hold_id': str(hold_id)}


def attach(db, snapshot, order, parcel):
    from app.services import local_shipping_funding

    require_checkout(db)
    db.execute(text("""
        INSERT INTO public.local_shipping_voucher_allocations(hold_id,shop_id,order_id,parcel_id,snapshot)
        VALUES (:hold,:shop,:order,:parcel,CAST(:snapshot AS jsonb))
    """), {'hold': snapshot['hold_id'], 'shop': parcel.shop_id, 'order': order.id, 'parcel': parcel.id,
           'snapshot': dumps(snapshot)})
    if snapshot['seller_funded_vnd']:
        local_shipping_funding.reserve(db, parcel, snapshot['seller_funded_vnd'])


def snapshots_by_parcel(db, parcel_ids):
    if not parcel_ids or not installed(db):
        return {}
    return dict(db.execute(text("""
        SELECT parcel_id,snapshot FROM public.local_shipping_voucher_allocations WHERE parcel_id=ANY(:ids)
    """), {'ids': list(parcel_ids)}).all())


def snapshot(db, parcel_id):
    return snapshots_by_parcel(db, [parcel_id]).get(parcel_id)


def order_snapshot(db, order_id):
    if not installed(db):
        return None
    return db.scalar(text("""
        SELECT snapshot FROM public.local_shipping_voucher_allocations WHERE order_id=:id
    """), {'id': order_id})


def release_pre_handoff(db, order):
    from app.services import local_shipping_funding

    if not installed(db):
        return
    allocation_row = db.execute(text("""
        SELECT parcel_id,snapshot FROM public.local_shipping_voucher_allocations WHERE order_id=:id
    """), {'id': order.id}).one_or_none()
    if allocation_row is None:
        return
    data = allocation_row.snapshot
    _lock_code(db, data['voucher_code'])
    if not db.scalar(text('SELECT public.local_shipping_voucher_can_release(:id)'), {'id': order.id}):
        return
    released = db.scalar(text("""
        INSERT INTO public.local_shipping_voucher_releases(order_id) VALUES (:id)
        ON CONFLICT DO NOTHING RETURNING order_id
    """), {'id': order.id})
    if released is not None and data['seller_funded_vnd']:
        local_shipping_funding.release(db, allocation_row.parcel_id)
    db.execute(text("""
        INSERT INTO public.shipping_voucher_closed_requests(customer_id,hold_id)
        SELECT h.customer_id,h.id FROM public.shipping_voucher_holds h WHERE h.id=:hold
          AND NOT EXISTS(SELECT FROM public.shipping_voucher_effective_groups g WHERE g.hold_id=h.id
            AND (g.order_id IS NULL AND NOT g.closed OR g.order_id IS NOT NULL AND NOT g.released))
        ON CONFLICT DO NOTHING
    """), {'hold': data['hold_id']})
