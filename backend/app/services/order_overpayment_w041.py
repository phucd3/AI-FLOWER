"""Evidence-bound order overpayments. Receipt ownership is independent of order ownership."""
from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.models import Order, User, WalletTransaction
from app.services import financial_ledger_w03 as ledger, payment_policy as policy, wallet_refund_w04
from app.services.wallet_service import get_or_create_wallet


def enabled(db):
    if not settings.finance_closure_w041_test_enabled:
        return False
    if not wallet_refund_w04.enabled(db) or not db.scalar(text(
        "SELECT to_regclass('public.w041_order_receipt_proof') IS NOT NULL"
    )):
        raise HTTPException(503,"W041_TEST_ONLY")
    return True


def verified_capture(db, reference):
    # The independent APPLIED receipt must correspond to the capture recorded
    # in Payment. An unpaid/ambiguous order is never treated as overpaid.
    row = db.execute(text("""
        SELECT r.attempt_id, a.order_id, captured.transaction_id AS original_transaction_id
        FROM public.external_payment_receipts r
        JOIN public.external_payment_attempts a ON a.id=r.attempt_id AND a.provider=r.provider
        JOIN public.payments p ON p.order_id=a.order_id
        JOIN public.orders o ON o.id=p.order_id
        JOIN public.external_payment_attempts settled ON settled.order_id=a.order_id
            AND settled.provider=r.provider AND settled.status='PAID'
            AND p.transaction_code='PAYOS-' || settled.reference AND settled.amount_vnd=p.amount
        JOIN public.external_payment_receipts captured ON captured.attempt_id=settled.id
            AND captured.provider=settled.provider AND captured.transaction_id=settled.provider_transaction_id
            AND captured.disposition='APPLIED' AND captured.amount_vnd=p.amount
        WHERE r.provider='PAYOS' AND r.transaction_id=:ref AND r.disposition='REVIEW'
            AND captured.transaction_id<>r.transaction_id AND p.method='PAYOS' AND p.paid_at IS NOT NULL
            AND p.amount=o.total_amount AND p.status=o.payment_status
            AND p.status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')
    """),{"ref":reference}).mappings().one_or_none()
    if row is None:
        raise HTTPException(409,"W041_CAPTURE_PROVENANCE_REQUIRED")
    return row


def proposal(db, reference, action, beneficiary_id, payer_proof, right_proof, actor, key):
    from app.services import funding_resolution_w03 as resolution

    if not enabled(db) or settings.demo_read_only:
        raise HTTPException(503,"W041_TEST_ONLY")
    if payer_proof.casefold()==right_proof.casefold():
        raise HTTPException(422,"W041_SEPARATE_EVIDENCE_REQUIRED")
    if action=="RELEASE":
        owner = db.get(User,beneficiary_id)
        if not owner or owner.role!="CUSTOMER" or not policy.verification(db,owner):
            raise HTTPException(409,"W041_BENEFICIARY_NOT_VERIFIED")
    elif beneficiary_id is not None:
        raise HTTPException(422,"W041_ORIGINAL_SOURCE_ONLY")
    source = verified_capture(db,reference)
    db.scalar(select(Order.id).where(Order.id==source["order_id"]).with_for_update())
    source = verified_capture(db,reference)
    case = resolution.request(db,reference,actor,key,action,"order-overpayment",right_proof,
                              order_proof=True)
    values = {"case":case["id"],"reference":reference,"attempt":source["attempt_id"],
              "order":source["order_id"],"original":source["original_transaction_id"],
              "payer":payer_proof,"right":right_proof,"beneficiary":beneficiary_id}
    db.execute(text("""
        INSERT INTO public.w041_order_receipt_proof(case_id,provider,transaction_id,attempt_id,order_id,
                original_transaction_id,payer_proof,entitlement_proof,beneficiary_id)
        VALUES (:case,'PAYOS',:reference,:attempt,:order,:original,:payer,:right,:beneficiary)
        ON CONFLICT (case_id) DO NOTHING
    """),values)
    stored = proof(db,case["id"])
    if (stored["beneficiary_id"],stored["payer_proof"],stored["entitlement_proof"]) != (
            beneficiary_id,payer_proof,right_proof):
        raise HTTPException(409,"W03_IDEMPOTENCY_CONFLICT")
    if "evidence_version" in case:
        return case
    return resolution.verify_proposal(db,case,resolution.receipt(db,reference),actor,key,
                                      "order-overpayment",right_proof,proof=stored)


def proof(db, case_id):
    return db.execute(text("""
        SELECT p.*, c.accepted_at, c.request_key AS consent_key
        FROM public.w041_order_receipt_proof p
        LEFT JOIN public.w041_order_receipt_consent c ON c.case_id=p.case_id
        WHERE p.case_id=:id
    """),{"id":case_id}).mappings().one_or_none()


def consent(db, case_id, owner, key):
    hint = proof(db,case_id)
    if not hint or hint["beneficiary_id"]!=owner.id:
        raise HTTPException(404,"W041_REFUND_NOT_FOUND")
    db.scalar(select(Order.id).where(Order.id==hint["order_id"]).with_for_update())
    current = proof(db,case_id)
    if current["accepted_at"]:
        if current["consent_key"]==key:
            return current["accepted_at"]
        raise HTTPException(409,"W041_CONSENT_ALREADY_RECORDED")
    status = db.scalar(text("""
        SELECT status FROM public.w03_funding_resolution WHERE id=:id FOR UPDATE
    """),{"id":case_id})
    if status!="PENDING" or not policy.verification(db,owner):
        raise HTTPException(409,"W041_CONSENT_NOT_AVAILABLE")
    value = db.scalar(text("""
        INSERT INTO public.w041_order_receipt_consent(case_id,beneficiary_id,request_key)
        VALUES (:id,:owner,:key) ON CONFLICT DO NOTHING RETURNING accepted_at
    """),{"id":case_id,"owner":owner.id,"key":key})
    if value is None:
        raise HTTPException(409,"W03_IDEMPOTENCY_CONFLICT")
    return value


def checked_proof(db, case_id, source):
    row = proof(db,case_id)
    if not row or row["transaction_id"]!=source["transaction_id"]:
        raise HTTPException(409,"W041_PAYER_EVIDENCE_REQUIRED")
    captured = verified_capture(db,source["transaction_id"])
    if any(row[key]!=captured[key] for key in ("attempt_id","order_id","original_transaction_id")):
        raise HTTPException(409,"W041_CAPTURE_PROVENANCE_REQUIRED")
    return row


def lock_wallet(db, attestation):
    if not attestation["beneficiary_id"] or not attestation["accepted_at"]:
        raise HTTPException(409,"W041_BENEFICIARY_CONSENT_REQUIRED")
    return get_or_create_wallet(db,attestation["beneficiary_id"],lock=True)


def credit(db, case_id, source, attestation, wallet, actor):
    owner = db.get(User,attestation["beneficiary_id"])
    if not owner or owner.role!="CUSTOMER" or not policy.verification(db,owner) or not wallet.is_active or wallet.currency!="VND":
        raise HTTPException(409,"W041_BENEFICIARY_NOT_VERIFIED")
    ledger.require_wallet_backing(db)
    amount = source["amount_vnd"]
    reference = f"w041-review:{case_id}"
    policy.authorize_internal(db,owner.id,"REFUND",reference,amount,balance_after=wallet.balance+amount)
    wallet.balance += amount
    entry = WalletTransaction(wallet_id=wallet.id,amount=amount,balance_after=wallet.balance,status="COMPLETED",
                               tx_type="REFUND",reference_id=reference,idempotency_key=reference,
                               description="Hoàn khoản thanh toán thừa đã đối soát")
    db.add(entry)
    db.flush()
    ledger.post(db,"REVIEW_RELEASE",source["transaction_id"],"REVIEW_PAYABLE","CUSTOMER_WALLET",amount,
                subject=owner.id,order_id=attestation["order_id"],wallet_ledger_id=entry.id,actor=actor)
    return entry.id
