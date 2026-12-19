"""Immutable Commercial TEST shipping voucher allocation for domestic Orders."""

from decimal import Decimal
from json import dumps

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.services import shipping_voucher_preview
from app.services.commercial_money import VND, round_amount
from app.services.shipping_regions import province_code

PREPAID_VERSION = 'shipping-local-prepaid-v1'


def prepaid(snapshot):
    return bool(snapshot and snapshot.get('policy_version') == PREPAID_VERSION)


def prepaid_available(db):
    from app.services import finance_approval, financial_reconciliation

    return (available(db) and finance_approval.single_admin() and financial_reconciliation.enabled()
            and bool(db.scalar(text("""
        SELECT to_regclass('public.local_shipping_payos_accounting') IS NOT NULL
           AND to_regclass('public.driver_wallet_credits') IS NOT NULL
           AND to_regclass('public.external_payment_receipts') IS NOT NULL
           AND EXISTS (SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.seller_settlements')
                AND tgname='local_shipping_payos_accounting_required' AND tgenabled IN ('O','A')
                AND tgdeferrable AND tginitdeferred)
    """))))


def prepaid_earning(db, parcel, terms):
    from app.models import DriverEarning
    from app.services.order_refund_w03 import validate_payos_receipt

    order = parcel.order
    job = parcel.delivery.job if parcel.delivery else None
    payment = order.payment
    if (not job or job.status != 'DELIVERED' or not job.delivered_at or not payment or payment.method != 'PAYOS'
            or payment.status not in {'PAID', 'PARTIALLY_REFUNDED', 'REFUNDED'} or payment.amount != order.total_amount
            or order.payment_status != payment.status or not payment.paid_at or not payment.transaction_code):
        raise HTTPException(409, 'Cần chứng từ giao hàng và thanh toán payOS để quyết toán cước.')
    validate_payos_receipt(db, order)
    earning = db.scalar(select(DriverEarning).where(DriverEarning.delivery_job_id == job.id))
    if (not earning or earning.driver_id != job.driver_id or earning.driver_amount != terms['driver_entitlement_vnd']
            or earning.delivery_fee != terms['original_shipping_vnd']):
        raise HTTPException(409, 'Quyền lợi Driver chưa khớp cước gốc.')
    credit = db.execute(text("""
        SELECT driver_id,amount,payment_method FROM public.driver_wallet_credits WHERE earning_id=:earning
    """), {'earning': earning.id}).one_or_none()
    if earning.driver_amount and credit != (earning.driver_id, earning.driver_amount, 'PAYOS'):
        raise HTTPException(409, 'Chưa ghi nhận đúng quyền lợi Driver theo chứng từ payOS.')
    return earning


def record_prepaid_settlement(db, parcel, earning):
    db.execute(text("""
        INSERT INTO public.local_shipping_payos_accounting(parcel_id,earning_id) VALUES (:parcel,:earning)
    """), {'parcel': parcel.id, 'earning': earning.id})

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


def allocation(db, *, hold_id, customer_id, shop_id, lines, gross_goods, gross_fee, city, service_date,
               payment_method='COD', lock=False):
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
    required_method = 'PAYOS' if prepaid(group) else 'COD'
    if required_method != payment_method or (required_method == 'PAYOS' and not prepaid_available(db)):
        raise HTTPException(422, f'Voucher cước nội thành này yêu cầu thanh toán {required_method}.')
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
