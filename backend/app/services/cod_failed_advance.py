"""Recording of reviewed external COD reimbursement and recovery. No payment initiation."""

import json
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings

ZERO = Decimal("0")
TABLE = "public.cod_failed_advance_events"


def enabled(db):
    from app.services import payment_policy

    test = settings.financial_ledger_w03_test_enabled and payment_policy.test_database(db)
    return ((settings.commercial_live or test) and not settings.recovery_mode
            and db.get_bind().dialect.name == "postgresql"
            and db.scalar(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": TABLE}))


def events(db, job_id):
    return list(db.execute(text("""
        SELECT id, action, actor_id, request_key, reference, details, created_at
        FROM cod_failed_advance_events WHERE job_id=:job ORDER BY id
    """), {"job": job_id}).mappings())


def summary(rows):
    request = next((row for row in reversed(rows) if row["action"] == "REQUEST"), None)
    rows = [row for row in rows if request and row["id"] >= request["id"]]
    action = rows[-1]["action"] if rows else None
    payment = next((row for row in rows if row["action"] == "PAYMENT_VERIFY"), None)
    recovery = sum((Decimal(row["details"]["amount"]) for row in rows
                    if row["action"] == "RECOVERY_VERIFY"), ZERO)
    principal = Decimal(request["details"]["principal"]) if request else ZERO
    return {
        "status": action or "ELIGIBLE",
        "principal": str(principal),
        "admin_paid_driver": str(Decimal(payment["details"].get("amount", principal)) if payment else ZERO),
        "seller_debt": str(Decimal(payment["details"].get("amount", principal)) - recovery if payment else ZERO),
        "seller_recovered": str(recovery),
        "events": rows,
    }


def summary_for_job(db, job_id, rows=None):
    result = summary(events(db, job_id) if rows is None else rows)
    if settings.financial_ledger_w03_test_enabled:
        used = db.scalar(text("""
            SELECT coalesce(sum(j.amount_vnd),0) FROM public.w03_journal j
            JOIN public.w03_seller_capital_case c ON c.id::text=j.source_ref
            WHERE j.event='SELLER_COD_RECOVERY' AND c.target=:target
        """), {"target":str(job_id)})
        wallet = wallet_reimbursed(db, job_id)
        if wallet:
            result["driver_wallet_reimbursed"] = str(wallet)
            if result["status"] == "APPROVE" and wallet == Decimal(result["principal"]):
                result["status"] = "WALLET_REIMBURSED"
        result["seller_recovered"] = str(Decimal(result["seller_recovered"]) + used)
        result["seller_debt"] = str(Decimal(result["seller_debt"]) + wallet - used)
    return result


def wallet_reimbursed(db, job_id):
    if not db.scalar(text("SELECT to_regclass('public.w04_wallet_refund') IS NOT NULL")):
        return ZERO
    return db.scalar(text("""
        SELECT coalesce(sum(amount_vnd),0) FROM public.w04_wallet_refund
        WHERE source_kind='DRIVER_COD_ADVANCE' AND source_id=:job AND status='APPLIED'
    """), {"job":str(job_id)})


def direct_return_blocked(db, job_id):
    if not enabled(db):
        return False
    return summary(events(db, job_id))["status"] not in {"ELIGIBLE", "REJECT"}


def local_freight_references_active(db):
    return (settings.commercial_live and settings.commercial_data_mode == "TEST"
            and db.get_bind().dialect.name == "postgresql"
            and db.scalar(text("SELECT to_regclass('public.local_shipping_cod_transfers') IS NOT NULL")))


def exclude_duplicate_reference(db, reference, case_id=None, *, payout=False):
    if not reference:
        return
    reference = reference.lower()
    failed_advance = enabled(db)
    local_freight = local_freight_references_active(db)
    if failed_advance or local_freight:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:reference,734895))"), {"reference": reference})
        if db.scalar(text("SELECT EXISTS (SELECT 1 FROM seller_withdrawals WHERE lower(payout_reference)=:ref)"),
                     {"ref": reference}) or (
            db.scalar(text("SELECT to_regclass('public.driver_withdrawals') IS NOT NULL"))
            and db.scalar(text("SELECT EXISTS (SELECT 1 FROM public.driver_withdrawals WHERE lower(payout_reference)=:ref)"),
                          {"ref": reference})
        ):
            raise HTTPException(409, "Mã giao dịch đã dùng cho yêu cầu rút tiền")
        if failed_advance and (case_id or payout) and db.scalar(text(
            "SELECT EXISTS (SELECT 1 FROM cod_failed_advance_events WHERE reference=:reference)"
        ), {"reference": reference}):
            raise HTTPException(409, "Mã giao dịch đã dùng cho hồ sơ hoàn ứng")
        if local_freight and db.scalar(text("""SELECT EXISTS (
            SELECT FROM public.local_shipping_cod_transfers WHERE evidence_ref=:reference
            AND action IN ('APPROVED','SUPPORT_PAID')
        )"""), {"reference": reference}):
            raise HTTPException(409, "Mã giao dịch đã dùng cho đối soát cước nội thành")
    if settings.financial_ledger_w03_test_enabled and db.scalar(text(
        "SELECT EXISTS(SELECT FROM public.w03_external_proof WHERE movement_ref=:ref)"
    ), {"ref":reference}):
        raise HTTPException(409, "Mã giao dịch đã dùng cho hồ sơ W03")
    if case_id is None and db.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM financial_cases WHERE lower(movement_ref)=:reference)"
    ), {"reference": reference}):
        raise HTTPException(409, "Mã giao dịch đã dùng cho hồ sơ đối soát")


def append(db, job_id, actor_id, key, action, reference, details):
    from app.commercial_cod import require_resource
    require_resource(db, 'job', job_id)
    exclude_duplicate_reference(db, reference)
    event = db.execute(text("""
        INSERT INTO cod_failed_advance_events(job_id,actor_id,request_key,action,reference,details)
        VALUES (:job,:actor,:key,:action,:reference,CAST(:details AS jsonb))
        ON CONFLICT DO NOTHING RETURNING id
    """), {"job": job_id, "actor": actor_id, "key": key, "action": action,
           "reference": reference, "details": json.dumps(details)}).scalar_one_or_none()
    if event is None:
        raise HTTPException(409, "Mã giao dịch hoặc khóa yêu cầu đã được sử dụng")
    return event
