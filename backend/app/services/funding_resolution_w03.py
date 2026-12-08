"""Dual-control decisions for verified incoming money awaiting allocation."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.models import Order

from app.services import financial_ledger_w03 as ledger, payment_policy as policy, review_controls_w084 as controls
from app.services import wallet_funding as funding
from app.services.wallet_service import record_payos_funding_credit


def receipt(db, reference, *, lock=False):
    suffix = " FOR UPDATE OF r" if lock else ""
    row = db.execute(text("""
        SELECT r.transaction_id,r.amount_vnd,r.wallet_funding_id,
               coalesce(f.customer_id,o.customer_id) AS customer_id,a.order_id,r.created_at,
               a.id AS attempt_id,a.reference,a.provider_link_id,a.status AS attempt_status,o.payment_status
        FROM public.external_payment_receipts r
        LEFT JOIN public.customer_wallet_fundings f ON f.id=r.wallet_funding_id
        LEFT JOIN public.external_payment_attempts a ON a.id=r.attempt_id
        LEFT JOIN public.orders o ON o.id=a.order_id
        WHERE r.provider='PAYOS' AND r.disposition='REVIEW' AND r.transaction_id=:ref
    """ + suffix), {"ref":reference}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "W03_FUNDING_RECEIPT_NOT_FOUND")
    return row


def request(db, reference, actor, key, action, reason, evidence, *, order_proof=False):
    controls.require_intake(db)
    source = receipt(db, reference, lock=True)
    controls.require_admins(db, actor)
    if not source["wallet_funding_id"] and not order_proof:
        if settings.finance_closure_w041_test_enabled:
            raise HTTPException(409,"W041_PAYER_EVIDENCE_REQUIRED")
        if action != "RETURN":
            raise HTTPException(409, "W03_LATE_ORDER_RECEIPT_RETURN_ONLY")
    previous = db.execute(text("""
        SELECT * FROM public.w03_funding_resolution WHERE maker_id=:actor AND request_key=:key
    """), {"actor":actor, "key":key}).mappings().one_or_none()
    if previous:
        if (previous["transaction_id"],previous["action"],previous["maker_reason"],previous["maker_evidence"]) == (
            reference,action,reason,evidence
        ):
            return controls.describe(previous, controls.latest(db,previous["id"]))
        raise HTTPException(409, "W03_IDEMPOTENCY_CONFLICT")
    row = db.execute(text("""
        INSERT INTO public.w03_funding_resolution
            (id,provider,transaction_id,action,request_key,maker_id,maker_reason,maker_evidence)
        VALUES (:id,'PAYOS',:ref,:action,:key,:actor,:reason,:evidence)
        ON CONFLICT DO NOTHING RETURNING *
    """), {"id":uuid4(),"ref":reference,"action":action,"key":key,"actor":actor,"reason":reason,
           "evidence":evidence}).mappings().one_or_none()
    if row is None:
        raise HTTPException(409, "W03_REVIEW_ALREADY_OPEN_OR_RESOLVED")
    if order_proof:
        return row  # W04.1 seals the proposal only after storing ownership evidence.
    return verify_proposal(db,row,source,actor,key,reason,evidence)


def verify_proposal(db, row, source, actor, key, reason, evidence, *, proof=None, previous=None):
    intent = funding.funding(db,source["wallet_funding_id"]) if source["wallet_funding_id"] else None
    facts = controls.fingerprint(source,intent,proof)
    verification = controls.append(db,row["id"],actor,key,reason,evidence,facts,previous=previous)
    return controls.describe(row,verification)


def reverify(db, case_id, actor, key, expected_version, beneficiary_id, amount, reason, evidence):
    controls.require_intake(db)
    row = db.execute(text("""
        SELECT * FROM public.w03_funding_resolution WHERE id=:id FOR UPDATE
    """), {"id":case_id}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404,"W03_REVIEW_CASE_NOT_FOUND")
    if row["status"] != "PENDING":
        raise HTTPException(409,"W03_REVIEW_DECISION_CONFLICT")
    controls.require_admins(db,actor)
    source = receipt(db,row["transaction_id"])
    proof = None
    if not source["wallet_funding_id"] and settings.finance_closure_w041_test_enabled:
        from app.services import order_overpayment_w041 as overpayment

        proof = overpayment.checked_proof(db,case_id,source)
    owner = proof["beneficiary_id"] if proof is not None else source["customer_id"] if source["wallet_funding_id"] else None
    if (beneficiary_id, amount) != (owner, source["amount_vnd"]):
        raise HTTPException(409,"W03_REVIEW_EVIDENCE_MISMATCH")
    previous = controls.latest(db,case_id)
    # A replay of the same renewal returns the original version, never refreshes its TTL.
    replay = db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.w084_review_verification WHERE case_id=:id AND request_key=:key)
    """), {"id":case_id,"key":key})
    if not replay and expected_version != (previous["version"] if previous else None):
        raise HTTPException(409,"W084_REVIEW_EVIDENCE_VERSION_CHANGED")
    return verify_proposal(db,row,source,actor,key,reason,evidence,proof=proof,previous=previous)


def _release(db, source, current, owner, wallet, actor):
    from app.services.seller_finance_service import credit_payos_funding

    if (wallet is None or not wallet.is_active or wallet.currency != "VND" or
            not policy.verification(db, owner) or owner.role != current.get("policy_owner_role")
            or current["ledger_id"] or source["amount_vnd"] != current["amount_vnd"]):
        raise HTTPException(409, "W03_REVIEW_RELEASE_NOT_ELIGIBLE")
    ledger.require_wallet_backing(db)
    now = datetime.now(timezone.utc)
    limits = policy.intersect(policy.limits_for(db, owner, "FUNDING", "MOCK", now),
                              policy.snapshot_limits(db, current.get("policy_rule_ids")))
    exposure = policy.funding_exposure(db, owner, now, excluding=current["id"])
    amount = source["amount_vnd"]
    exposure = replace(exposure, liability=max(0, exposure.liability - amount))
    if limits is None or not limits.min_vnd <= amount <= policy.headroom(limits, exposure):
        raise HTTPException(409, "W03_REVIEW_POLICY_LIMIT")
    if owner.role == "SELLER":
        entry = credit_payos_funding(db, owner.id, Decimal(amount), str(current["id"]))
        destination = "SELLER_CAPITAL"
    else:
        entry = record_payos_funding_credit(db, owner.id, Decimal(amount), str(current["id"]))
        destination = "CUSTOMER_WALLET"
    ledger.post(db, "REVIEW_RELEASE", source["transaction_id"], "REVIEW_PAYABLE", destination, amount,
                subject=owner.id, wallet_ledger_id=entry.id, actor=actor)
    db.execute(text("""
        UPDATE public.customer_wallet_fundings SET status='PAID',ledger_id=:entry,
            policy_applied_at=:now,updated_at=:now WHERE id=:id
    """), {"id":current["id"],"entry":entry.id,"now":now})
    return entry.id


def decide(db, case_id, actor, decision, amount, reason, evidence, movement=None, *, evidence_version=None):
    controls.require_intake(db)
    hint = db.execute(text("""
        SELECT transaction_id,action FROM public.w03_funding_resolution WHERE id=:id
    """), {"id":case_id}).one_or_none()
    if hint is None:
        raise HTTPException(404, "W03_REVIEW_CASE_NOT_FOUND")
    if decision == "APPROVE":
        controls.require_decision(db,hint.action)
    source = receipt(db, hint.transaction_id)
    current = owner = wallet = attestation = None
    if source["wallet_funding_id"]:
        current, owner, wallet = funding.locked_observation(db, funding.funding(db, source["wallet_funding_id"]))
    else:
        db.scalar(select(Order.id).where(Order.id==source["order_id"]).with_for_update())
        if settings.finance_closure_w041_test_enabled and decision=="APPROVE":
            from app.services import order_overpayment_w041 as overpayment

            if not overpayment.enabled(db):
                raise HTTPException(503,"W041_TEST_ONLY")
            attestation = overpayment.checked_proof(db,case_id,source)
            if hint.action=="RELEASE":
                wallet = overpayment.lock_wallet(db,attestation)
        policy.lock_exposure(db)
    row = db.execute(text("""
        SELECT * FROM public.w03_funding_resolution WHERE id=:id FOR UPDATE
    """), {"id":case_id}).mappings().one()
    source = receipt(db,hint.transaction_id)
    target = "REJECTED" if decision == "REJECT" else "RELEASED" if row["action"] == "RELEASE" else "RETURNED"
    ref = movement.strip().lower() if movement else None
    expected_amount = None if target == "REJECTED" else source["amount_vnd"]
    verification = controls.latest(db,case_id)
    verifier = verification["verifier_id"] if verification else row["maker_id"]
    if actor == verifier:
        raise HTTPException(403, "W03_DISTINCT_FINANCIAL_CHECKER_REQUIRED")
    if expected_amount != amount or (target == "RETURNED") != bool(ref):
        raise HTTPException(409, "W03_REVIEW_EVIDENCE_MISMATCH")
    if row["status"] != "PENDING":
        controls.require_admins(db,actor)
        if (row["status"],row["checker_id"],row["checker_reason"],row["checker_evidence"],row["movement_ref"],
                row["decided_evidence_version"]) == (target,actor,reason,evidence,ref,evidence_version
        ):
            return controls.describe(row,verification)
        raise HTTPException(409, "W03_REVIEW_DECISION_CONFLICT")
    controls.require_admins(db,verifier,actor)
    if decision == "APPROVE":
        controls.require_current(db,verification,evidence_version)
        if controls.fingerprint(source,current,attestation) != verification["fingerprint"]:
            raise HTTPException(409,"W084_REVIEW_SOURCE_CHANGED")
        if evidence.casefold() == verification["evidence"].casefold():
            raise HTTPException(409,"W084_INDEPENDENT_CHECKER_EVIDENCE_REQUIRED")
    elif evidence_version != (verification["version"] if verification else None):
        raise HTTPException(409,"W084_REVIEW_EVIDENCE_VERSION_CHANGED")
    if attestation is not None and evidence.casefold() in {
            attestation["payer_proof"].casefold(),attestation["entitlement_proof"].casefold()}:
        raise HTTPException(409,"W041_CHECKER_EVIDENCE_REQUIRED")
    with db.begin_nested():
        entry_id = None
        if target == "RELEASED":
            if current is not None:
                entry_id = _release(db,source,current,owner,wallet,actor)
            elif attestation is not None:
                entry_id = overpayment.credit(db,case_id,source,attestation,wallet,actor)
            else:
                raise HTTPException(409,"W03_LATE_ORDER_RECEIPT_RETURN_ONLY")
        elif target == "RETURNED":
            ref = ledger.claim_external_proof(db, ref, "REVIEW_RETURN", case_id)
            ledger.post(db, "REVIEW_RETURN", hint.transaction_id, "REVIEW_PAYABLE", "BANK", amount,
                        subject=None if attestation is not None else source["customer_id"], order_id=source["order_id"], actor=actor)
        result = db.execute(text("""
            UPDATE public.w03_funding_resolution SET status=:status,checker_id=:checker,checker_reason=:reason,
                checker_evidence=:evidence,decision_at=clock_timestamp(),movement_ref=:ref,ledger_id=:entry,
                decided_evidence_version=:version
            WHERE id=:id RETURNING *
        """), {"id":case_id,"status":target,"checker":actor,"reason":reason,"evidence":evidence,
               "ref":ref,"entry":entry_id,"version":evidence_version}).mappings().one()
        if target == "RETURNED" and current and current["status"] == "REVIEW" and not ledger.unresolved_review(db, current["id"]):
            db.execute(text("""
                UPDATE public.customer_wallet_fundings SET status='CANCELLED',updated_at=statement_timestamp() WHERE id=:id
            """), {"id":current["id"]})
        if decision=="APPROVE":
            # Recheck after transactional writes. A stop committed before this lock
            # aborts them, and once locked a stop is ordered after this decision.
            controls.require_decision(db,row["action"],lock=True)
            controls.require_admins(db,verifier,actor)
            controls.require_current(db,verification,evidence_version)
    return controls.describe(result,verification)
