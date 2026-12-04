"""Customer consent bound to a single existing order refund obligation."""
from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.models import FinancialCase, SellerFinanceEvent, User
from app.services import cod_service, financial_ledger_w03 as ledger, payment_policy as policy


def destination(db, details, case_id=None):
    if details["channel"] == "WALLET":
        return "WALLET"
    if case_id and ledger.active(db) and db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.w03_refund_consent WHERE case_id=:id)
    """), {"id":case_id}):
        return "WALLET"
    return "ORIGINAL"


def consent(db, order_id, case_id, owner_id, key):
    from app.services import financial_reconciliation as reconciliation

    hint = db.get(FinancialCase, case_id)
    if hint is None or hint.kind != "REFUND":
        raise HTTPException(404, "W03_ORDER_REFUND_NOT_FOUND")
    order, parcel = reconciliation.lock_parcel(db, hint.parcel_id)
    if order.id != order_id or order.customer_id != owner_id:
        raise HTTPException(404, "W03_ORDER_REFUND_NOT_FOUND")
    current = db.get(FinancialCase, case_id, populate_existing=True)
    prior = db.execute(text("""
        SELECT request_key,accepted_at FROM public.w03_refund_consent WHERE case_id=:id
    """), {"id":case_id}).mappings().one_or_none()
    if prior:
        if prior["request_key"] == key:
            return prior["accepted_at"]
        raise HTTPException(409, "W03_REFUND_DESTINATION_LOCKED")
    if (current.status != "PENDING" or current.details["channel"] not in ("COD","PAYOS")
            or not policy.verification(db, db.get(User, owner_id))
            or db.scalar(select(SellerFinanceEvent.id).where(
                SellerFinanceEvent.subject_type == "RECONCILE", SellerFinanceEvent.subject_id == case_id,
                SellerFinanceEvent.action == "APPROVED"
            ))):
        raise HTTPException(409, "W03_REFUND_DESTINATION_UNAVAILABLE")
    reconciliation.validate_refund(db, order, parcel, current.details, excluding=case_id)
    validate_external_source(db, order, parcel, current.details)
    timestamp = db.scalar(text("""
        INSERT INTO public.w03_refund_consent(case_id,customer_id,request_key)
        VALUES (:id,:owner,:key) ON CONFLICT DO NOTHING RETURNING accepted_at
    """), {"id":case_id,"owner":owner_id,"key":key})
    if timestamp is None:
        raise HTTPException(409, "W03_IDEMPOTENCY_CONFLICT")
    return timestamp


def validate_external_source(db, order, parcel, details):
    payment = order.payment
    if details["funded_by"] != "PLATFORM" or not payment or payment.method != details["channel"]:
        raise HTTPException(409, "W03_REFUND_SOURCE_NOT_BACKED")
    if payment.method == "PAYOS":
        if not settings.w03_payos_wallet_refunds_test_enabled:
            raise HTTPException(409, "W03_PAYOS_WALLET_DESTINATION_DISABLED")
        validate_payos_receipt(db, order)
    elif payment.method == "COD":
        if not settings.w03_cod_wallet_refunds_test_enabled:
            raise HTTPException(409, "W03_COD_WALLET_DESTINATION_DISABLED")
        # Receipt proves collection. Platform custody is required separately.
        if (cod_service.confirmed_collections(db, order.id).get(parcel.id, 0) <= 0
                or not db.scalar(text("""
                    SELECT EXISTS (SELECT FROM public.seller_settlements
                                   WHERE seller_order_id=:parcel AND custody='PLATFORM')
                """), {"parcel":parcel.id})):
            raise HTTPException(409, "W03_COD_PLATFORM_CUSTODY_REQUIRED")


def validate_payos_receipt(db, order):
    payment = order.payment
    if not db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.external_payment_attempts a
          JOIN public.external_payment_receipts r ON r.attempt_id=a.id AND r.provider=a.provider
          WHERE a.order_id=:order_id AND a.provider='PAYOS' AND a.status='PAID'
            AND r.disposition='APPLIED' AND r.transaction_id=a.provider_transaction_id
            AND r.amount_vnd=:paid AND a.amount_vnd=:paid
            AND 'PAYOS-' || a.reference=:code)
    """), {"order_id":order.id,"paid":payment.amount,"code":payment.transaction_code}):
        raise HTTPException(409, "W03_REFUND_RECEIPT_NOT_VERIFIED")
