"""Reserve and reconcile customer wallet funding using the shared collection ledger."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.models import Seller, User
from app.services.payos import PayOSCheckout, valid_frontend_origin
from app.services.payos_description import WALLET_PREFIX, payment_description, payment_lookup_fields
from app.services.payos_orders import BUSINESS_TZ, LINK_LIFETIME, reconciliation_available
from app.services.payment_providers import PaymentIntent, PaymentObservation, PaymentProtocolError, PaymentStatus
from app.services.wallet_service import get_or_create_wallet, record_payos_funding_credit


MIN_AMOUNT = 10_000
MAX_AMOUNT = 1_000_000
OPEN = ('UNKNOWN', 'PENDING', 'REVIEW')


def schema_exists(db):
    return db.get_bind().dialect.name == 'postgresql' and db.scalar(text(
        "SELECT to_regclass('public.customer_wallet_fundings') IS NOT NULL"
    ))


def can_create(db, user):
    if not (user.status == 'ACTIVE' and settings.commercial_live and settings.commercial_payos_wallet_funding_enabled
            and not settings.recovery_mode and not settings.demo_read_only and reconciliation_available()
            and valid_frontend_origin(settings.payos_frontend_origin) and schema_exists(db)):
        return False
    if user.role == 'SELLER':
        return (settings.commercial_payos_seller_funding_enabled
                and db.scalar(select(Seller.verification_status).where(Seller.user_id == user.id)) == 'VERIFIED')
    return (user.role == 'CUSTOMER'
            and (settings.commercial_public_payos_enabled or user.id in settings.payos_pilot_customer_ids))


def gateway(funding_id, role='CUSTOMER'):
    page = '/seller?tab=finance&' if role == 'SELLER' else '/wallet?'
    url = f'{settings.payos_frontend_origin}{page}funding={funding_id}'
    return PayOSCheckout(settings.payos_client_id.get_secret_value(), settings.payos_api_key.get_secret_value(),
                         settings.payos_checksum_key.get_secret_value(), url, description_prefix=WALLET_PREFIX[role])


def intent_of(row):
    return PaymentIntent(str(row['reference']), str(row['id']), row['amount_vnd'], row['provider_link_id'],
                         int(row['expires_at'].timestamp()))


def funding(db, funding_id, customer_id=None, *, lock=False):
    query = "SELECT * FROM public.customer_wallet_fundings WHERE id = :id"
    if customer_id is not None:
        query += " AND customer_id = :customer"
    if lock:
        query += " FOR UPDATE"
    return db.execute(text(query), {'id': funding_id, 'customer': customer_id}).mappings().one_or_none()


def funding_by_code(db, code):
    return db.execute(text("""
        SELECT * FROM public.customer_wallet_fundings WHERE reference = :code FOR UPDATE
    """), {'code': code}).mappings().one_or_none()


def recent(db, customer_id):
    return db.execute(text("""
        SELECT * FROM public.customer_wallet_fundings WHERE customer_id = :id
        ORDER BY (status IN ('UNKNOWN', 'PENDING', 'REVIEW')) DESC, created_at DESC LIMIT 10
    """), {'id': customer_id}).mappings().all()


def reserved_customer_funds(db):
    return db.scalar(text("""
        SELECT COALESCE((
                 SELECT SUM(w.balance) FROM public.wallets w JOIN public.users u ON u.id = w.user_id
                 WHERE u.role = 'CUSTOMER'
             ), 0)
             + COALESCE((
                 SELECT SUM(f.amount_vnd) FROM public.customer_wallet_fundings f
                 JOIN public.users u ON u.id = f.customer_id
                 WHERE u.role = 'CUSTOMER' AND f.status IN ('UNKNOWN', 'PENDING', 'REVIEW')
             ), 0)
    """))


def capacity_limit(db, user):
    if user.role != 'CUSTOMER' or not settings.commercial_public_checkout_enabled:
        return MAX_AMOUNT
    # Preserve capacity for cash already held in Customer wallets and open links.
    cap = settings.commercial_pilot_total_vnd or 0
    used = db.scalar(text("SELECT COALESCE(SUM(total_amount), 0) FROM public.orders")) + reserved_customer_funds(db)
    return max(0, min(MAX_AMOUNT, int(cap - used)))


def reserve(db, customer_id, idempotency_key, amount):
    # User and wallet locks serialize key checks, open attempts and daily exposure.
    wallet = get_or_create_wallet(db, customer_id, lock=True)
    previous = db.execute(text("""
        SELECT * FROM public.customer_wallet_fundings WHERE customer_id = :customer AND idempotency_key = :key
    """), {'customer': customer_id, 'key': idempotency_key}).mappings().one_or_none()
    if previous is not None:
        if previous['amount_vnd'] != amount:
            raise HTTPException(409, 'Số tiền khác yêu cầu nạp ban đầu.')
        return previous, False
    if not wallet.is_active or wallet.balance + amount > Decimal("999999999999.99"):
        raise HTTPException(409, 'Ví chưa thể nhận khoản nạp này.')
    pending = db.execute(text("""
        SELECT * FROM public.customer_wallet_fundings WHERE customer_id = :customer
          AND status IN ('UNKNOWN', 'PENDING', 'REVIEW')
    """), {'customer': customer_id}).mappings().one_or_none()
    if pending is not None:
        raise HTTPException(409, 'Hãy kiểm tra giao dịch nạp đang chờ trước khi tạo giao dịch mới.')
    if settings.commercial_public_checkout_enabled:
        db.execute(text("SELECT pg_advisory_xact_lock(414914069, 1)"))
        limit = capacity_limit(db, wallet.user)
        if amount > limit:
            raise HTTPException(409, 'Số tiền vượt hạn mức nạp còn lại của đợt mở ví.')
    now = datetime.now(timezone.utc)
    midnight = now.astimezone(BUSINESS_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    used, attempts = db.execute(text("""
        SELECT COALESCE(SUM(amount_vnd) FILTER (WHERE status = 'PAID'), 0), COUNT(*)
        FROM public.customer_wallet_fundings WHERE customer_id = :customer AND created_at >= :midnight
    """), {'customer': customer_id, 'midnight': midnight}).one()
    if used + amount > MAX_AMOUNT or attempts >= 20:
        raise HTTPException(409, 'Đã đạt hạn mức nạp ví trong ngày.')
    row = db.execute(text("""
        INSERT INTO public.customer_wallet_fundings
            (id, customer_id, idempotency_key, provider, reference, amount_vnd, status, expires_at)
        VALUES (:id, :customer, :key, 'PAYOS', nextval('public.external_payos_order_code'), :amount, 'UNKNOWN', :expires)
        RETURNING *
    """), {'id': uuid4(), 'customer': customer_id, 'key': idempotency_key, 'amount': amount,
           'expires': now + LINK_LIFETIME}).mappings().one()
    payment_description(row['reference'], WALLET_PREFIX[wallet.user.role])
    return row, True


def view(db, row, *, role=None):
    prefix = WALLET_PREFIX.get(role or db.scalar(select(User.role).where(User.id == row['customer_id'])))
    review = db.scalar(text("""
        SELECT EXISTS (SELECT 1 FROM public.external_payment_receipts
            WHERE wallet_funding_id = :id AND disposition = 'REVIEW')
    """), {'id': row['id']})
    live_link = (not review and row['status'] == 'PENDING' and row['provider_link_id']
                 and row['expires_at'] > datetime.now(timezone.utc) and not settings.recovery_mode)
    return {
        'id': str(row['id']), 'provider': row['provider'], 'amount_vnd': row['amount_vnd'],
        'status': row['status'], 'requires_review': review or row['status'] == 'REVIEW',
        'checkout_url': f"https://pay.payos.vn/web/{row['provider_link_id']}" if live_link else None,
        'qr_payload': row['qr_payload'] if live_link else None,
        'created_at': row['created_at'], 'expires_at': row['expires_at'],
        **(payment_lookup_fields(row['reference'], prefix, row['qr_payload']) if prefix else {}),
    }


def _change(db, row, *, status, link=None, qr=None, ledger_id=None):
    if row['provider_link_id'] and link not in (None, row['provider_link_id']):
        raise PaymentProtocolError('Conflicting payOS wallet link ID')
    db.execute(text("""
        UPDATE public.customer_wallet_fundings SET status = :status,
            provider_link_id = COALESCE(:link, provider_link_id), qr_payload = COALESCE(:qr, qr_payload),
            ledger_id = COALESCE(:ledger, ledger_id), updated_at = CURRENT_TIMESTAMP WHERE id = :id
    """), {'id': row['id'], 'status': status, 'link': link, 'qr': qr, 'ledger': ledger_id})


def store_link(db, row, hosted):
    status = 'PENDING' if row['status'] == 'UNKNOWN' else row['status']
    _change(db, row, status=status, link=hosted.provider_link_id, qr=hosted.qr_payload)


def record_receipt(db, row, transaction_id, amount, disposition):
    values = {'id': row['id'], 'tx': transaction_id, 'amount': amount, 'disposition': disposition}
    added = db.scalar(text("""
        INSERT INTO public.external_payment_receipts
            (provider, transaction_id, wallet_funding_id, amount_vnd, disposition)
        VALUES ('PAYOS', :tx, :id, :amount, :disposition)
        ON CONFLICT (provider, transaction_id) DO NOTHING RETURNING wallet_funding_id
    """), values)
    if added is not None:
        return True
    existing = db.execute(text("""
        SELECT wallet_funding_id, amount_vnd, disposition FROM public.external_payment_receipts
        WHERE provider = 'PAYOS' AND transaction_id = :tx
    """), values).one()
    if (existing.wallet_funding_id != row['id'] or existing.amount_vnd != amount
            or existing.disposition != disposition):
        raise PaymentProtocolError('Conflicting payOS wallet funding receipt')
    return False


def apply_observation(db, row, result: PaymentObservation):
    status, link = result.status, result.provider_link_id
    if row['provider_link_id'] and link != row['provider_link_id']:
        raise PaymentProtocolError('Mismatched payOS wallet funding link')
    if status != PaymentStatus.PAID:
        if row['status'] in ('UNKNOWN', 'PENDING') and status != PaymentStatus.UNKNOWN:
            _change(db, row, status=status.value, link=link)
        return
    amount = row['amount_vnd']
    if not result.transaction_id or not link:
        raise PaymentProtocolError('Paid funding requires a payOS link and transaction')
    if row['status'] == 'PAID':
        prior = db.scalar(text("""
            SELECT transaction_id FROM public.external_payment_receipts
            WHERE wallet_funding_id = :id AND disposition = 'APPLIED'
        """), {'id': row['id']})
        if prior != result.transaction_id:
            record_receipt(db, row, result.transaction_id, amount, 'REVIEW')
        return
    if db.scalar(text("""
        SELECT EXISTS (SELECT 1 FROM public.external_payment_receipts
        WHERE wallet_funding_id = :id AND disposition = 'REVIEW')
    """), {'id': row['id']}):
        raise PaymentProtocolError('Funding requires manual reconciliation')
    if not record_receipt(db, row, result.transaction_id, amount, 'APPLIED'):
        raise PaymentProtocolError('Wallet credit is inconsistent with its receipt')
    owner = db.get(User, row['customer_id'])
    if owner.role == 'SELLER':
        from app.services.seller_finance_service import credit_payos_funding

        ledger = credit_payos_funding(db, owner.id, Decimal(amount), str(row['id']))
    elif owner.role == 'CUSTOMER':
        ledger = record_payos_funding_credit(db, owner.id, Decimal(amount), str(row['id']))
    else:
        raise PaymentProtocolError('Wallet owner role cannot receive a funding credit')
    _change(db, row, status='PAID', link=link, ledger_id=ledger.id)
