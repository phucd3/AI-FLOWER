"""Authenticated order payment endpoints and the signed payOS webhook."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from uuid import UUID
from typing import Literal

from app.auth import current_user
from app.database import get_db
from app.models import User
from app.config import settings
from app.services import finance_approval, payos_lookup
from app.services import wallet_funding as funding
from app.services.payment_attempts import payos_attempt, payos_attempt_by_code, payos_schema_exists, record_payos_receipt
from app.services.payment_providers import PaymentProtocolError
from app.services.payos import MAX_BODY, PayOSAmountMismatch, PayOSUnavailable, decode_payload, order_code
from app.services.payos_description import ORDER_PREFIX, PaymentDescriptionRangeError, payment_lookup_fields
from app.services.payos_orders import (
    apply_observation, checkout_amount_allowed, checkout_available, gateway, intent_of, lock_order, payment_view,
    reconciliation_available, reserve_attempt, store_hosted_link,
)


router = APIRouter()


def _offline():
    return HTTPException(503, 'PAYMENT_PROVIDER_UNAVAILABLE')


def _require_ledger(db):
    if not reconciliation_available() or not payos_schema_exists(db):
        raise _offline()


def _payos_order(db, order_id, customer_id=None):
    order = lock_order(db, order_id, customer_id)
    if not order or not order.payment or order.payment.method != 'PAYOS':
        raise HTTPException(404, 'Đơn thanh toán VietQR không tồn tại')
    return order


def _require_customer(user):
    if user.role != 'CUSTOMER':
        raise HTTPException(403, 'Customer role required')


class WalletFundingIn(BaseModel):
    amount: int = Field(strict=True, ge=funding.MIN_AMOUNT, le=funding.MAX_AMOUNT)
    idempotency_key: UUID


def _require_wallet_owner(user):
    if user.role not in ('CUSTOMER', 'SELLER'):
        raise HTTPException(403, 'Customer or Seller role required')


@router.get('/wallet/fundings')
def wallet_fundings(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_wallet_owner(user)
    response.headers['Cache-Control'] = 'no-store'
    present = settings.commercial_live and funding.schema_exists(db)
    available = present and funding.can_create(db, user)
    maximum = funding.capacity_limit(db, user) if available else funding.MAX_AMOUNT
    return {
        'available': available and maximum >= funding.MIN_AMOUNT,
        'minimum_vnd': funding.MIN_AMOUNT,
        'maximum_vnd': maximum,
        'fundings': [{**funding.view(db, row, role=user.role), 'request_key': row['idempotency_key']}
                     for row in funding.recent(db, user.id)] if present else [],
    }


@router.post('/wallet/fundings')
def create_wallet_funding(
    payload: WalletFundingIn, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db),
):
    _require_wallet_owner(user)
    if not funding.can_create(db, user):
        raise _offline()
    response.headers['Cache-Control'] = 'no-store'
    try:
        row, created = funding.reserve(db, user.id, payload.idempotency_key, payload.amount)
    except PaymentDescriptionRangeError:
        db.rollback()
        raise HTTPException(503, 'PAYOS_REFERENCE_RANGE') from None
    if not created:
        return funding.view(db, row)
    intent, funding_id = funding.intent_of(row), row['id']
    user_id, role = user.id, user.role
    db.commit()
    try:
        hosted = funding.gateway(funding_id, role).create(intent)
    except (PayOSUnavailable, PaymentProtocolError):
        response.status_code = 202
        return funding.view(db, funding.funding(db, funding_id, user_id))
    current = funding.funding(db, funding_id, user_id, lock=True)
    funding.store_link(db, current, hosted)
    view = funding.view(db, funding.funding(db, funding_id, user_id))
    db.commit()
    return view


def _reconcile_wallet_funding(funding_id, response, db, customer_id=None):
    _require_ledger(db)
    if not settings.commercial_live or not funding.schema_exists(db):
        raise _offline()
    response.headers['Cache-Control'] = 'no-store'
    row = funding.funding(db, funding_id, customer_id)
    if row is None:
        raise HTTPException(404, 'Không tìm thấy giao dịch nạp ví.')
    if row['status'] == 'PAID':
        return funding.view(db, row)
    intent = funding.intent_of(row)
    db.rollback()
    try:
        result = funding.gateway(funding_id).query(intent)
        current = funding.funding(db, funding_id, customer_id, lock=True)
        funding.apply_observation(db, current, result)
        view = funding.view(db, funding.funding(db, funding_id, customer_id))
        db.commit()
        return view
    except (PayOSUnavailable, PaymentProtocolError):
        db.rollback()
        raise HTTPException(409, 'Chưa thể xác nhận giao dịch nạp. Hãy kiểm tra lại hoặc liên hệ hỗ trợ.') from None


@router.post('/wallet/fundings/{funding_id}/reconcile')
def reconcile_wallet_funding(funding_id: UUID, response: Response,
                             user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_wallet_owner(user)
    return _reconcile_wallet_funding(funding_id, response, db, user.id)


@router.post('/admin/wallet/fundings/{funding_id}/reconcile', dependencies=[Depends(finance_approval.confirm_sensitive)])
def admin_reconcile_wallet_funding(funding_id: UUID, response: Response,
                                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != 'ADMIN' or user.id not in settings.financial_admin_user_ids:
        raise HTTPException(403, 'Financial Admin role required')
    return _reconcile_wallet_funding(funding_id, response, db)


@router.get('/admin/wallet/fundings')
def admin_wallet_fundings(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != 'ADMIN' or user.id not in settings.financial_admin_user_ids:
        raise HTTPException(403, 'Financial Admin role required')
    _require_ledger(db)
    if not settings.commercial_live or not funding.schema_exists(db):
        raise _offline()
    response.headers['Cache-Control'] = 'no-store'
    rows = db.execute(text("""
        SELECT f.id, f.customer_id AS user_id, u.role, f.amount_vnd, f.status, f.created_at,
               EXISTS (SELECT FROM public.external_payment_receipts r
                       WHERE r.wallet_funding_id = f.id AND r.disposition='REVIEW') AS requires_review
        FROM public.customer_wallet_fundings f JOIN public.users u ON u.id=f.customer_id
        ORDER BY (f.status IN ('UNKNOWN','PENDING','REVIEW')
                  OR EXISTS (SELECT FROM public.external_payment_receipts r
                             WHERE r.wallet_funding_id = f.id AND r.disposition='REVIEW')) DESC,
                 f.created_at DESC LIMIT 50
    """)).mappings().all()
    return [dict(row) for row in rows]


class PayOSLookupIn(BaseModel):
    kind: Literal['code', 'order', 'bank', 'account']
    value: str = Field(min_length=1, max_length=128)


@router.post('/admin/payments/payos/lookup')
def admin_payos_lookup(payload: PayOSLookupIn, response: Response,
                       user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != 'ADMIN' or user.id not in settings.financial_admin_user_ids:
        raise HTTPException(403, 'Financial Admin role required')
    if not settings.commercial_live or not payos_schema_exists(db):
        raise _offline()
    response.headers['Cache-Control'] = 'no-store'
    try:
        return payos_lookup.lookup(db, payload.kind, payload.value, include_funding=funding.schema_exists(db))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get('/payments/payos/availability')
def availability(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    return {'available': user.role == 'CUSTOMER' and checkout_available(db, user.id)}


@router.get('/orders/{order_id}/payments/payos')
def get_status(order_id: int, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer(user)
    _require_ledger(db)
    order = _payos_order(db, order_id, user.id)
    response.headers['Cache-Control'] = 'no-store'
    return payment_view(db, order, payos_attempt(db, order_id), can_create=checkout_available(db, user.id))


@router.post('/orders/{order_id}/payments/payos')
def create_link(order_id: int, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer(user)
    customer_id = user.id
    if not checkout_available(db, customer_id):
        raise _offline()
    order = _payos_order(db, order_id, customer_id)
    response.headers['Cache-Control'] = 'no-store'
    attempt = payos_attempt(db, order_id, lock=True)
    if attempt:
        return payment_view(db, order, attempt, can_create=True)
    if not checkout_amount_allowed(order.total_amount):
        raise HTTPException(409, "PAYOS_PILOT_AMOUNT_LIMIT")
    try:
        intent = intent_of(reserve_attempt(db, order))
    except PaymentDescriptionRangeError:
        db.rollback()
        raise HTTPException(503, 'PAYOS_REFERENCE_RANGE') from None
    except PaymentProtocolError:
        raise HTTPException(409, 'Đơn hàng hoặc khung giao không còn phù hợp để tạo link VietQR') from None
    db.commit()  # Persist the only orderCode before attempting the provider POST.
    try:
        hosted = gateway(order_id).create(intent)
    except (PayOSUnavailable, PaymentProtocolError):
        response.status_code = 202
        return {'status': 'UNKNOWN', 'can_create': False, 'checkout_url': None,
                'qr_payload': None, 'requires_review': True,
                **payment_lookup_fields(intent.reference, ORDER_PREFIX, None)}

    order = _payos_order(db, order_id, customer_id)
    attempt = store_hosted_link(db, order, hosted)
    view = payment_view(db, order, attempt, can_create=checkout_available(db, customer_id))
    db.commit()
    return view


def _receive_notification(raw: bytes, db: Session):
    _require_ledger(db)
    adapter = gateway()
    try:
        body = decode_payload(raw)
        data = adapter.signed_data(body)
        code = data.get('orderCode')
        if type(code) is not int:
            raise PaymentProtocolError('Invalid webhook orderCode')
        order_code(str(code))
        hint = payos_attempt_by_code(db, str(code))
        if hint is None:
            if settings.commercial_live and funding.schema_exists(db):
                row = funding.funding_by_code(db, code)
                if row is not None:
                    if not row['provider_link_id']:
                        raise HTTPException(503, 'payOS link requires reconciliation')
                    try:
                        observation = adapter.verify_notification(funding.intent_of(row), body)
                    except PayOSAmountMismatch as error:
                        funding.record_receipt(db, row, error.transaction_id, error.amount_vnd, 'REVIEW')
                    else:
                        funding.apply_observation(db, row, observation)
                    db.commit()
            return  # A signed sample with no matching payment is also valid.
        order = _payos_order(db, hint['order_id'])
        attempt = payos_attempt_by_code(db, str(code), lock=True)
        if not attempt['provider_link_id']:
            raise HTTPException(503, 'payOS link requires reconciliation')
        try:
            observation = adapter.verify_notification(intent_of(attempt), body)
        except PayOSAmountMismatch as error:
            record_payos_receipt(db, attempt, error.transaction_id, 'REVIEW', amount_vnd=error.amount_vnd)
        else:
            apply_observation(db, order, attempt, observation)
        db.commit()
    except PaymentProtocolError:
        db.rollback()
        raise HTTPException(400, 'Invalid or unmatched payOS notification') from None


@router.post('/payments/payos/webhook', status_code=204)
async def webhook(request: Request, db: Session = Depends(get_db)):
    if not reconciliation_available():
        raise _offline()
    if request.headers.get('content-type', '').partition(';')[0].strip().lower() != 'application/json':
        raise HTTPException(415, 'Expected JSON')
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise HTTPException(413, 'Notification too large')
        raw.extend(chunk)
    await run_in_threadpool(_receive_notification, bytes(raw), db)
    return Response(status_code=204)


@router.post('/admin/orders/{order_id}/payments/payos/reconcile', dependencies=[Depends(finance_approval.confirm_sensitive)])
def reconcile(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role != 'ADMIN':
        raise HTTPException(403, 'Admin role required')
    _require_ledger(db)
    _payos_order(db, order_id)
    attempt = payos_attempt(db, order_id, lock=True)
    if not attempt:
        raise HTTPException(404, 'No payOS attempt')
    intent = intent_of(attempt)
    db.rollback()  # Network IO must not hold the order lock.
    try:
        observation = gateway().query(intent)
        order = _payos_order(db, order_id)
        current = payos_attempt(db, order_id, lock=True)
        if not current or current['id'] != attempt['id']:
            raise PaymentProtocolError('PayOS attempt changed')
        apply_observation(db, order, current, observation)
        db.commit()
    except (PayOSUnavailable, PaymentProtocolError):
        db.rollback()
        raise HTTPException(409, 'Kết quả payOS chưa đủ để xác nhận. Cần đối soát thủ công.') from None
    order = _payos_order(db, order_id)
    return payment_view(db, order, payos_attempt(db, order_id), can_create=False)
