"""Authenticated order payment endpoints and the signed payOS webhook."""

from dataclasses import replace

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from uuid import UUID
from typing import Literal

from app.auth import current_user
from app.database import get_db
from app.production_policy import operational_guard
from app.models import Order, User
from app.config import settings
from app.services import finance_approval, financial_ledger_w03, limited_payos, payment_policy, payos_lookup
from app.services import wallet_funding as funding
from app.services.payment_attempts import (
    payos_attempt, payos_attempt_by_code, payos_review_required, payos_schema_exists, record_payos_receipt,
)
from app.services.payment_providers import PaymentProtocolError
from app.services.payos import MAX_BODY, PayOSAmountMismatch, PayOSUnavailable, decode_payload, order_code
from app.services.payos_description import ORDER_PREFIX, PaymentDescriptionRangeError, payment_lookup_fields
from app.services.payos_orders import (
    apply_observation, checkout_amount_allowed, checkout_available, gateway, intent_of,
    guarded_pilot_order_allowed, lock_order, payment_view, reconciliation_available, reserve_attempt, store_hosted_link,
)


router = APIRouter()


def _offline():
    return HTTPException(503, 'PAYMENT_PROVIDER_UNAVAILABLE')


def _require_ledger(db):
    if not reconciliation_available() or not payos_schema_exists(db):
        raise _offline()


def _require_order_ledger(db):
    if limited_payos.configured():
        if not (limited_payos.verified_database(db) and limited_payos.merchant_ready() and payos_schema_exists(db)):
            raise _offline()
    else:
        _require_ledger(db)


def _webhook_ready():
    if limited_payos.configured():
        return settings.payos_limited_live_webhook_enabled and limited_payos.merchant_ready()
    return reconciliation_available()


def _require_funding_reconciliation(db):
    if not payment_policy.mock_reconciliation_available(db):
        _require_ledger(db)
        if not settings.commercial_live:
            raise _offline()
    if not funding.schema_exists(db):
        raise _offline()


def _payos_order(db, order_id, customer_id=None, *, lock=True):
    if lock:
        order = lock_order(db, order_id, customer_id)
    else:
        order = db.scalar(select(Order).where(Order.id == order_id, Order.customer_id == customer_id))
    if not order or not order.payment or order.payment.method != 'PAYOS':
        raise HTTPException(404, 'Đơn thanh toán VietQR không tồn tại')
    if lock and operational_guard() and not guarded_pilot_order_allowed(db, order):
        raise HTTPException(403, 'Đơn ngoài phạm vi payOS pilot.')
    return order


def _require_customer(user):
    if user.role != 'CUSTOMER':
        raise HTTPException(403, 'Customer role required')


class WalletFundingIn(BaseModel):
    amount: int = Field(strict=True, gt=0, le=payment_policy.TECHNICAL_MAX_VND)
    idempotency_key: UUID


def _require_wallet_owner(user):
    if user.role not in ('CUSTOMER', 'SELLER'):
        raise HTTPException(403, 'Customer or Seller role required')


@router.get('/wallet/fundings')
def wallet_fundings(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_wallet_owner(user)
    response.headers['Cache-Control'] = 'no-store'
    present = (settings.commercial_live or payment_policy.test_database(db)) and funding.schema_exists(db)
    limits, maximum = funding.available_limits(db, user) if present else (None, 0)
    return {
        'available': limits is not None and maximum >= limits.min_vnd,
        'minimum_vnd': limits.min_vnd if limits else None,
        'maximum_vnd': maximum if limits else None,
        'pending_vnd': db.scalar(text("""
            SELECT coalesce(sum(amount_vnd),0) FROM public.customer_wallet_fundings
            WHERE customer_id=:uid AND status IN ('UNKNOWN','PENDING')
        """), {"uid":user.id}) if present else None,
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
    _require_funding_reconciliation(db)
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
        current = funding.funding(db, funding_id, customer_id)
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
    if operational_guard():
        # Viewing recorded liabilities does not enable provider calls or decisions.
        if not funding.schema_exists(db):
            raise _offline()
    else:
        _require_funding_reconciliation(db)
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
    _require_order_ledger(db)
    order = _payos_order(db, order_id, user.id, lock=False)
    response.headers['Cache-Control'] = 'no-store'
    eligible_order = not operational_guard() or guarded_pilot_order_allowed(db, order)
    if limited_payos.configured():
        if not eligible_order:
            raise HTTPException(403, 'Đơn ngoài phạm vi payOS pilot.')
        attempt = payos_attempt(db, order_id)
        can_create = False
        if not attempt and limited_payos.can_issue() and limited_payos.checkout_customer(db, user.id):
            try:
                limited_payos.require_link_terms(db, order_id)
            except HTTPException:
                return payment_view(db, order, None, can_create=False) | {'pilot_reapproval_required': True}
            can_create = True
        return payment_view(db, order, attempt, can_view_link=settings.payos_limited_live_webhook_enabled,
                            can_create=can_create)
    return payment_view(db, order, payos_attempt(db, order_id),
                        can_create=eligible_order and checkout_available(db, user.id))


@router.post('/orders/{order_id}/payments/payos')
def create_link(order_id: int, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_customer(user)
    customer_id = user.id
    live_pilot = limited_payos.configured()
    if live_pilot:
        _require_order_ledger(db)
    elif not checkout_available(db, customer_id):
        raise _offline()
    route_probe = None
    if live_pilot:
        from app.api.routes import limited_payos_route_probe, require_limited_payos_current_quote

        candidate = _payos_order(db, order_id, customer_id, lock=False)
        if not limited_payos.order_allowed(db, order_id):
            raise HTTPException(403, 'Đơn ngoài phạm vi payOS pilot.')
        if not payos_attempt(db, order_id):
            if not settings.payos_limited_live_create_enabled:
                raise HTTPException(403, "PAYOS_PILOT_LINK_CREATION_CLOSED")
            route_probe = limited_payos_route_probe(db, candidate, limited_payos.require_link_terms(db, order_id))
    order = _payos_order(db, order_id, customer_id)
    response.headers['Cache-Control'] = 'no-store'
    from app.services import minimum_order_payable, payos_orders

    if not live_pilot:
        minimum_order_payable.require_exact_payos_pilot_amount(order.total_amount)
    attempt = payos_attempt(db, order_id, lock=True)
    if attempt:
        return payment_view(db, order, attempt, can_create=not live_pilot,
                            can_view_link=not live_pilot or settings.payos_limited_live_webhook_enabled)
    if live_pilot:
        if not (settings.payos_limited_live_create_enabled and limited_payos.checkout_customer(db, customer_id)):
            raise HTTPException(403, "PAYOS_PILOT_LINK_CREATION_CLOSED")
        approval = limited_payos.require_link_terms(db, order_id)
        if not limited_payos.can_issue() or route_probe is None or order.status != 'PENDING_PAYMENT':
            raise HTTPException(409, limited_payos.REAPPROVAL_REQUIRED)
        require_limited_payos_current_quote(db, order, approval, route_probe)
    payos_orders.require_pilot_skus(item.variant_id for item in order.items)
    if live_pilot and settings.payos_limited_live_fulfillment_enabled and any(
        (item.inventory_reservation or {}).get('source') == 'BATCH' for item in order.items
    ):
        raise HTTPException(409, 'SKU pilot chưa được nghiệm thu xuất kho theo lô.')
    if live_pilot and settings.payos_limited_live_fulfillment_enabled and not db.scalar(text("""
        SELECT has_table_privilege(to_regclass('public.driver_wallet_credits'), 'SELECT')
           AND has_table_privilege(to_regclass('public.driver_wallet_credits'), 'INSERT')
           AND has_table_privilege(to_regclass('public.verified_driver_wallet_earnings'), 'SELECT')
    """)):
        raise HTTPException(503, 'Chưa có sổ quyền lợi tài xế cho đơn payOS.')
    minimum_order_payable.require_minimum(order.total_amount, minimum_order_payable.minimum_for("PAYOS"))
    if not live_pilot and not checkout_amount_allowed(order.total_amount):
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
    view = payment_view(db, order, attempt, can_create=not live_pilot and checkout_available(db, customer_id),
                        can_view_link=settings.payos_limited_live_webhook_enabled if live_pilot else None)
    db.commit()
    return view


def _keep_early_callback(db, adapter, body, data, intent):
    provisional = replace(intent, provider_link_id=data.get("paymentLinkId"))
    try:
        result = adapter.verify_notification(provisional, body)
        ref, amount = result.transaction_id, intent.amount_vnd
    except PayOSAmountMismatch as exc:
        ref, amount = exc.transaction_id, exc.amount_vnd
    if financial_ledger_w03.active(db):
        financial_ledger_w03.retain_callback(db, ref, data["orderCode"], provisional.provider_link_id, amount)
        db.commit()


def _receive_notification(raw: bytes, db: Session):
    mock = payment_policy.mock_reconciliation_available(db)
    if mock:
        _require_funding_reconciliation(db)
    else:
        if limited_payos.configured() and not _webhook_ready():
            raise _offline()
        _require_order_ledger(db)
    try:
        adapter = funding.gateway(None) if mock else gateway()
        body = decode_payload(raw)
        data = adapter.signed_data(body)
        code = data.get('orderCode')
        if type(code) is not int:
            raise PaymentProtocolError('Invalid webhook orderCode')
        order_code(str(code))
        hint = None if mock and not settings.financial_ledger_w03_test_enabled else payos_attempt_by_code(db, str(code))
        if hint is None:
            if operational_guard():
                from app.commercial_cod import require_finance_closed
                require_finance_closed()
            if (mock or settings.commercial_live) and funding.schema_exists(db):
                row = funding.funding_by_code(db, code)
                if row is not None:
                    if not row['provider_link_id']:
                        _keep_early_callback(db, adapter, body, data, funding.intent_of(row))
                        raise HTTPException(503, 'payOS link requires reconciliation', headers={'Retry-After': '60'})
                    try:
                        observation = adapter.verify_notification(funding.intent_of(row), body)
                    except PayOSAmountMismatch as error:
                        funding.review_payment(db, row, error.transaction_id, error.amount_vnd)
                    else:
                        funding.apply_observation(db, row, observation)
                    db.commit()
                    return
            if mock or (settings.commercial_live and settings.commercial_data_mode == "LIVE"):
                raise HTTPException(503, 'PAYMENT_REFERENCE_NOT_FOUND', headers={'Retry-After': '60'})
            return  # Preserve compatibility with sample notifications outside Commercial LIVE.
        order = _payos_order(db, hint['order_id'])
        attempt = payos_attempt_by_code(db, str(code), lock=True)
        if not attempt['provider_link_id']:
            _keep_early_callback(db, adapter, body, data, intent_of(attempt))
            raise HTTPException(503, 'payOS link requires reconciliation', headers={'Retry-After': '60'})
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
    if not payment_policy.mock_reconciliation_available(db) and not _webhook_ready():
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
    if user.role != 'ADMIN' or (settings.commercial_live and user.id not in settings.financial_admin_user_ids):
        raise HTTPException(403, 'Financial Admin role required')
    if limited_payos.configured() and not settings.payos_limited_live_reconcile_enabled:
        raise _offline()
    _require_order_ledger(db)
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


@router.get('/admin/payments/payos/pilot-recovery')
def pilot_recovery(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Find the retained pilot independently of webhook delivery and order-list pagination."""
    if user.role != 'ADMIN' or user.status != 'ACTIVE' or user.id not in settings.financial_admin_user_ids:
        raise HTTPException(403, 'Financial Admin role required')
    if not settings.payos_limited_live_reconcile_enabled or not limited_payos.configured():
        raise _offline()
    _require_order_ledger(db)
    response.headers['Cache-Control'] = 'no-store'
    order_id = limited_payos.reconcile_order_id(db, user)
    if order_id is None:
        return {'attempt': None}
    attempt = payos_attempt(db, order_id)
    if attempt is None:
        raise _offline()
    return {'attempt': {
        'order_id': order_id,
        'status': attempt['status'],
        'provider_link_bound': bool(attempt['provider_link_id']),
        'requires_review': payos_review_required(db, attempt['id']) or attempt['status'] == 'UNKNOWN',
    }}
