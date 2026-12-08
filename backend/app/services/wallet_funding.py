"""Reserve and reconcile customer wallet funding using the shared collection ledger."""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.production_policy import operational_guard
from app.models import User, Wallet
from app.services import financial_ledger_w03 as ledger_control, payment_policy as policy
from app.services.payos import PayOSCheckout, PayOSUnavailable
from app.services.payos_description import WALLET_PREFIX, payment_description, payment_lookup_fields
from app.services.payos_orders import LINK_LIFETIME
from app.services.payment_providers import PaymentIntent, PaymentObservation, PaymentProtocolError, PaymentStatus
from app.services.wallet_service import get_or_create_wallet, record_payos_funding_credit


OPEN = ('UNKNOWN', 'PENDING', 'REVIEW')


def schema_exists(db):
    return db.get_bind().dialect.name == 'postgresql' and db.scalar(text(
        "SELECT to_regclass('public.customer_wallet_fundings') IS NOT NULL"
    ))


def can_create(db, user):
    flags = {"CUSTOMER": settings.policy_customer_funding_enabled,
             "SELLER": settings.policy_seller_funding_enabled}
    return (flags.get(user.role, False) and policy.mock_reconciliation_available(db)
            and bool(policy.verification(db, user)))


def available_limits(db, user):
    if not can_create(db, user):
        return None, 0
    if ledger_control.active(db) and ledger_control.custody_report(db)["problems"]:
        return None, 0
    now = datetime.now(timezone.utc)
    limits = policy.limits_for(db, user, "FUNDING", "MOCK", now)
    if limits is None:
        return None, 0
    active = db.scalar(select(Wallet.is_active).where(Wallet.user_id == user.id))
    if active is False or has_open_funding(db, user.id):
        return limits, 0
    return limits, policy.headroom(limits, policy.funding_exposure(db, user, now))


def has_open_funding(db, user_id):
    if ledger_control.active(db):
        rows = db.execute(text("""
            SELECT id,status FROM public.customer_wallet_fundings WHERE customer_id=:owner
        """), {"owner":user_id}).mappings()
        return any(row["status"] in ('UNKNOWN','PENDING','REVIEW')
                   or ledger_control.unresolved_review(db, row["id"]) for row in rows)
    return db.scalar(text("""
        SELECT EXISTS (SELECT FROM public.customer_wallet_fundings f WHERE f.customer_id=:owner AND
            (f.status IN ('UNKNOWN','PENDING','REVIEW') OR EXISTS
                (SELECT FROM public.external_payment_receipts r
                 WHERE r.wallet_funding_id=f.id AND r.disposition='REVIEW')))
    """), {"owner":user_id})


def gateway(funding_id, role='CUSTOMER'):
    if settings.payment_policy_test_enabled:
        raise PayOSUnavailable('Use the injected local mock transport in W02')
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
        SELECT * FROM public.customer_wallet_fundings WHERE reference = :code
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


def reserve(db, customer_id, idempotency_key, amount):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    owner = db.scalar(select(User).where(User.id == customer_id).with_for_update()
                      .execution_options(populate_existing=True))
    if owner is None or not can_create(db, owner):
        raise HTTPException(503, 'PAYMENT_ACTION_DISABLED')
    if type(amount) is not int or not 0 < amount <= policy.TECHNICAL_MAX_VND:
        raise HTTPException(422, 'PAYMENT_AMOUNT_INVALID')
    previous = db.execute(text("""
        SELECT * FROM public.customer_wallet_fundings WHERE customer_id = :customer AND idempotency_key = :key
    """), {'customer': customer_id, 'key': idempotency_key}).mappings().one_or_none()
    if previous is not None:
        if previous['amount_vnd'] != amount:
            raise HTTPException(409, 'Số tiền khác yêu cầu nạp ban đầu.')
        return previous, False
    wallet = get_or_create_wallet(db, customer_id, lock=True)
    policy.lock_exposure(db)
    ledger_control.require_expansion(db)
    limits, maximum = available_limits(db, owner)
    if limits is None:
        raise HTTPException(409, 'PAYMENT_POLICY_REQUIRED')
    if not wallet.is_active or wallet.currency != 'VND' or not limits.min_vnd <= amount <= maximum:
        raise HTTPException(409, 'PAYMENT_POLICY_LIMIT')
    now = datetime.now(timezone.utc)
    row = db.execute(text("""
        INSERT INTO public.customer_wallet_fundings
            (id, customer_id, idempotency_key, provider, reference, amount_vnd, status, expires_at, policy_rule_ids, policy_owner_role)
        VALUES (:id, :customer, :key, 'PAYOS', nextval('public.external_payos_order_code'),
                :amount, 'UNKNOWN', :expires, CAST(:rules AS uuid[]), :role)
        RETURNING *
    """), {'id': uuid4(), 'customer': customer_id, 'key': idempotency_key, 'amount': amount,
           'expires': now + LINK_LIFETIME, 'rules':list(limits.rule_ids), 'role':owner.role}).mappings().one()
    payment_description(row['reference'], WALLET_PREFIX[owner.role])
    return row, True


def view(db, row, *, role=None):
    prefix = WALLET_PREFIX.get(role or db.scalar(select(User.role).where(User.id == row['customer_id'])))
    review = ledger_control.unresolved_review(db, row['id']) if ledger_control.active(db) else db.scalar(text("""
        SELECT EXISTS (SELECT 1 FROM public.external_payment_receipts
            WHERE wallet_funding_id = :id AND disposition = 'REVIEW')
    """), {'id': row['id']})
    live_link = (not review and row['status'] == 'PENDING' and row['provider_link_id']
                 and row['expires_at'] > datetime.now(timezone.utc) and not settings.recovery_mode
                 and not settings.demo_read_only and not operational_guard())
    return {
        'id': str(row['id']), 'provider': row['provider'], 'amount_vnd': row['amount_vnd'],
        'status': row['status'], 'requires_review': review or row['status'] == 'REVIEW',
        'checkout_url': f"https://pay.payos.vn/web/{row['provider_link_id']}" if live_link else None,
        'qr_payload': row['qr_payload'] if live_link else None,
        'created_at': row['created_at'], 'expires_at': row['expires_at'],
        **(payment_lookup_fields(row['reference'], prefix, row['qr_payload']) if prefix else {}),
    }


def _change(db, row, *, status, link=None, qr=None, ledger_id=None):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    if row['provider_link_id'] and link not in (None, row['provider_link_id']):
        raise PaymentProtocolError('Conflicting payOS wallet link ID')
    db.execute(text("""
        UPDATE public.customer_wallet_fundings SET status = :status,
            provider_link_id = COALESCE(:link, provider_link_id), qr_payload = COALESCE(:qr, qr_payload),
            ledger_id = COALESCE(:ledger, ledger_id), updated_at = CURRENT_TIMESTAMP WHERE id = :id
    """), {'id': row['id'], 'status': status, 'link': link, 'qr': qr, 'ledger': ledger_id})


def store_link(db, row, hosted):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    status = 'PENDING' if row['status'] == 'UNKNOWN' else row['status']
    _change(db, row, status=status, link=hosted.provider_link_id, qr=hosted.qr_payload)


def record_receipt(db, row, transaction_id, amount, disposition):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    ledger_control.validate_callback_binding(db, transaction_id, row['reference'], row['provider_link_id'], amount)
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


def locked_observation(db, row):
    owner = db.scalar(select(User).where(User.id == row['customer_id']).with_for_update()
                      .execution_options(populate_existing=True))
    wallet = db.scalar(select(Wallet).where(Wallet.user_id == row['customer_id']).with_for_update()
                       .execution_options(populate_existing=True))
    if policy.test_database(db):
        policy.lock_exposure(db)
    return funding(db, row['id'], row['customer_id'], lock=True), owner, wallet


def receipt_disposition(db, row, transaction_id, amount):
    previous = db.execute(text("""
        SELECT wallet_funding_id, amount_vnd, disposition FROM public.external_payment_receipts
        WHERE provider='PAYOS' AND transaction_id=:tx
    """), {'tx':transaction_id}).one_or_none()
    if previous and (previous.wallet_funding_id != row['id'] or previous.amount_vnd != amount):
        raise PaymentProtocolError('Conflicting payOS wallet funding receipt')
    return previous.disposition if previous else None


def review_locked(db, row, transaction_id, amount, link, reason, limits=None):
    if receipt_disposition(db, row, transaction_id, amount):
        return
    record_receipt(db, row, transaction_id, amount, 'REVIEW')
    ledger_control.post(db, "FUNDING_REVIEW", transaction_id, "PROVIDER_CLEARING", "REVIEW_PAYABLE",
                        amount, subject=row['customer_id'])
    if policy.test_database(db):
        db.execute(text("""
            INSERT INTO public.payment_funding_reviews(provider, transaction_id, reason, rule_ids)
            VALUES ('PAYOS', :tx, :reason, CAST(:rules AS uuid[]))
        """), {'tx':transaction_id,'reason':reason,'rules':list(limits.rule_ids) if limits else None})
    if row['status'] in ('UNKNOWN','PENDING'):
        _change(db, row, status='REVIEW', link=link)


def review_payment(db, row, transaction_id, amount):
    current, _, _ = locked_observation(db, row)
    review_locked(db, current, transaction_id, amount, current['provider_link_id'], 'AMOUNT_MISMATCH')


def apply_observation(db, row, result: PaymentObservation):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    row, owner, wallet = locked_observation(db, row)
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
    if receipt_disposition(db, row, result.transaction_id, amount):
        return
    now = datetime.now(timezone.utc)
    limits = None
    if row['status'] == 'PAID':
        reason = 'ADDITIONAL_TRANSFER'
    elif row['status'] not in ('UNKNOWN', 'PENDING') or now >= row['expires_at']:
        reason = 'LATE_OR_REVIEW'
    elif not policy.mock_reconciliation_available(db):
        reason = 'POLICY_DISABLED'
    elif ledger_control.active(db) and ledger_control.custody_report(db)["problems"]:
        reason = 'CUSTODY_REVIEW'
    elif (not policy.verification(db, owner) or owner.role != row.get('policy_owner_role')
          or wallet is None or not wallet.is_active or wallet.currency != 'VND'):
        reason = 'ACCOUNT_RESTRICTED'
    else:
        current = policy.limits_for(db, owner, "FUNDING", "MOCK", now)
        original = policy.snapshot_limits(db, row.get('policy_rule_ids'))
        limits = policy.intersect(current, original)
        exposure = policy.funding_exposure(db, owner, now, excluding=row['id'])
        reason = ('POLICY_REQUIRED' if limits is None else 'POLICY_LIMIT'
                  if not limits.min_vnd <= amount <= policy.headroom(limits, exposure) else None)
    if reason:
        review_locked(db, row, result.transaction_id, amount, link, reason, limits)
        return

    record_receipt(db, row, result.transaction_id, amount, 'APPLIED')
    if owner.role == 'SELLER':
        from app.services.seller_finance_service import credit_payos_funding

        ledger = credit_payos_funding(db, owner.id, Decimal(amount), str(row['id']))
    else:
        ledger = record_payos_funding_credit(db, owner.id, Decimal(amount), str(row['id']))
    ledger_control.post(db, "FUNDING", result.transaction_id, "PROVIDER_CLEARING",
                        "SELLER_CAPITAL" if owner.role == "SELLER" else "CUSTOMER_WALLET", amount,
                        subject=owner.id, wallet_ledger_id=ledger.id)
    _change(db, row, status='PAID', link=link, ledger_id=ledger.id)
    db.execute(text("""
        UPDATE public.customer_wallet_fundings SET policy_applied_at=:now WHERE id=:id
    """), {'id':row['id'],'now':now})
