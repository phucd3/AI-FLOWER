"""Restricted Seller capital for independently approved business obligations."""
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select, text

from app.models import DeliveryJob, Seller, Shop, Voucher
from app.services import cod_failed_advance, financial_ledger_w03 as ledger, financial_reconciliation as recon
from app.services import payment_policy as policy
from app.services.wallet_service import get_or_create_wallet

ACCOUNTS = {
    "COMMISSION":"PLATFORM_FEE_RECEIVABLE", "REFUND_DEBT":"SELLER_REFUND_RECEIVABLE",
    "COD_RECOVERY":"COD_ADVANCE_RECEIVABLE", "PROMOTION_RESERVE":"PROMOTION_RESERVE", "CAPITAL_RETURN":"BANK",
}


def open_case(db, seller_id, purpose, target, amount, maker, key, reason, evidence):
    if db.get(Seller, seller_id) is None:
        raise HTTPException(404, "W03_SELLER_NOT_FOUND")
    if purpose == "CAPITAL_RETURN":
        try:
            target = str(UUID(target))
        except ValueError:
            raise HTTPException(422, "W03_ORIGINAL_FUNDING_ID_REQUIRED") from None
    elif not target.isascii() or not target.isdigit() or not 0 < int(target) <= 2**31-1:
        raise HTTPException(422, "W03_TARGET_ID_REQUIRED")
    else:
        target = str(int(target))
    values = {"id":uuid4(),"seller":seller_id,"purpose":purpose,"target":target,"amount":amount,
              "maker":maker,"key":key,"reason":reason,"evidence":evidence}
    inserted = db.execute(text("""
        INSERT INTO public.w03_seller_capital_case
            (id,seller_id,purpose,target,amount_vnd,maker_id,request_key,maker_reason,maker_evidence)
        VALUES (:id,:seller,:purpose,:target,:amount,:maker,:key,:reason,:evidence)
        ON CONFLICT (maker_id,request_key) DO NOTHING RETURNING *
    """), values).mappings().one_or_none()
    if inserted:
        return inserted
    prior = db.execute(text("""
        SELECT * FROM public.w03_seller_capital_case WHERE maker_id=:maker AND request_key=:key
    """), values).mappings().one()
    if (prior["seller_id"],prior["purpose"],prior["target"],prior["amount_vnd"],prior["maker_reason"],
            prior["maker_evidence"]) != (seller_id,purpose,target,amount,reason,evidence):
        raise HTTPException(409, "W03_IDEMPOTENCY_CONFLICT")
    return prior


def verified_capital(db, seller_user_id):
    return db.scalar(text("""
        SELECT coalesce(sum(t.amount),0) FROM public.customer_wallet_fundings f
        JOIN public.wallet_transactions t ON f.ledger_id=t.id JOIN public.wallets w ON w.id=t.wallet_id
        WHERE w.user_id=:owner AND f.customer_id=:owner AND f.policy_owner_role='SELLER'
              AND f.status='PAID' AND t.tx_type='SELLER_PAYOS_TOPUP' AND t.status='COMPLETED'
              AND t.amount=f.amount_vnd AND EXISTS (
                 SELECT FROM public.external_payment_receipts r WHERE r.wallet_funding_id=f.id
                   AND r.amount_vnd=f.amount_vnd AND (r.disposition='APPLIED' OR EXISTS (
                       SELECT FROM public.w03_funding_resolution x
                       WHERE x.provider=r.provider AND x.transaction_id=r.transaction_id
                         AND x.status='RELEASED' AND x.ledger_id=f.ledger_id)))
    """), {"owner":seller_user_id})


def spent_capital(db, user_id):
    return db.scalar(text("""
        SELECT coalesce(sum(CASE WHEN debit_account='SELLER_CAPITAL' THEN amount_vnd ELSE -amount_vnd END),0)
        FROM public.w03_journal WHERE subject_id=:owner
          AND (debit_account='SELLER_CAPITAL' OR (event='SELLER_WALLET_REFUND' AND credit_account='SELLER_CAPITAL'))
    """), {"owner":user_id})


def _previous_target(db, row):
    return db.scalar(text("""
        SELECT coalesce(sum(amount_vnd),0) FROM public.w03_seller_capital_case
        WHERE seller_id=:seller AND purpose=:purpose AND target=:target AND status='APPLIED'
    """), {"seller":row["seller_id"],"purpose":row["purpose"],"target":row["target"]})


def _source_cap(db, row, seller, parcel):
    purpose, target = row["purpose"], row["target"]
    if purpose in ("COMMISSION","REFUND_DEBT"):
        return recon.obligation(db, parcel.id, "COMMISSION" if purpose=="COMMISSION" else "REFUND")
    if purpose == "COD_RECOVERY":
        state = cod_failed_advance.summary_for_job(db, int(target))
        return Decimal(state["seller_debt"]) if state["status"] != "RECOVERY_REPORT" else 0
    if purpose == "PROMOTION_RESERVE":
        budget = db.scalar(text("""
            SELECT t.budget_vnd * (10000-d.platform_bps) / 10000
            FROM public.commercial_voucher_terms t
            JOIN public.commercial_voucher_funding_drafts d ON d.voucher_id=t.voucher_id
            JOIN public.commercial_voucher_funding_approvals a ON a.draft_id=d.id
            WHERE t.voucher_id=:target AND COALESCE(t.policy_enabled,t.enabled) AND d.funded_by=t.funded_by
            ORDER BY a.approved_at DESC,a.id DESC LIMIT 1
        """), {"target":int(target)})
        return (budget or 0) - _previous_target(db, row)
    return (db.scalar(text("""
        SELECT amount_vnd FROM public.customer_wallet_fundings
        WHERE id=CAST(:target AS uuid) AND customer_id=:owner
              AND status='PAID' AND policy_owner_role='SELLER' AND ledger_id IS NOT NULL
    """), {"target":target,"owner":seller.user_id}) or 0) - _previous_target(db, row)


def decide(db, case_id, actor, decision, verified, reason, evidence, movement=None):
    hint = db.execute(text("SELECT * FROM public.w03_seller_capital_case WHERE id=:id"),
                      {"id":case_id}).mappings().one_or_none()
    if hint is None:
        raise HTTPException(404, "W03_CAPITAL_CASE_NOT_FOUND")
    seller = db.get(Seller, hint["seller_id"])
    purpose, target = hint["purpose"], hint["target"]
    order = parcel = None
    if purpose in ("COMMISSION","REFUND_DEBT"):
        order, parcel = recon.lock_parcel(db, int(target))
    if purpose == "COD_RECOVERY":
        job = db.get(DeliveryJob, int(target))
        if job is None:
            raise HTTPException(404, "W03_CAPITAL_TARGET_NOT_FOUND")
        order, parcel = recon.lock_parcel(db, job.delivery.seller_order_id)
        db.scalar(select(DeliveryJob.id).where(DeliveryJob.id==job.id).with_for_update())
    if parcel is not None and parcel.seller_id != seller.id:
        raise HTTPException(404, "W03_CAPITAL_TARGET_NOT_FOUND")
    if purpose == "PROMOTION_RESERVE":
        voucher = db.scalar(select(Voucher).where(Voucher.id==int(target)).with_for_update())
        shop = db.get(Shop,voucher.shop_id) if voucher and voucher.shop_id else None
        if voucher is None or voucher.scope!="SHOP" or not shop or shop.seller_id!=seller.id:
            raise HTTPException(404, "W03_CAPITAL_TARGET_NOT_FOUND")
    wallet = get_or_create_wallet(db, seller.user_id, lock=True)
    policy.lock_exposure(db)
    row = db.execute(text("SELECT * FROM public.w03_seller_capital_case WHERE id=:id FOR UPDATE"),
                     {"id":case_id}).mappings().one()
    status = "APPLIED" if decision=="APPROVE" else "REJECTED"
    ref = movement.strip().lower() if movement else None
    if actor == row["maker_id"]:
        raise HTTPException(403, "W03_DISTINCT_FINANCIAL_CHECKER_REQUIRED")
    if (row["amount_vnd"] if status=="APPLIED" else None) != verified or (
        status=="APPLIED" and purpose=="CAPITAL_RETURN"
    ) != bool(ref):
        raise HTTPException(409, "W03_CAPITAL_EVIDENCE_MISMATCH")
    if row["status"] != "PENDING":
        if (row["status"],row["checker_id"],row["checker_reason"],row["checker_evidence"],row["movement_ref"]) == (
                status,actor,reason,evidence,ref):
            return row
        raise HTTPException(409, "W03_CAPITAL_DECISION_CONFLICT")
    if status=="APPLIED":
        available = verified_capital(db,seller.user_id)-spent_capital(db,seller.user_id)
        cap = _source_cap(db,row,seller,parcel)
        if not 0 < verified <= min(available,cap):
            raise HTTPException(409, "W03_CAPITAL_SOURCE_OR_OBLIGATION_LIMIT")
        if purpose=="CAPITAL_RETURN":
            ref=ledger.claim_external_proof(db,ref,"SELLER_CAPITAL_RETURN",case_id)
        else:
            if not wallet.is_active:
                raise HTTPException(409, "W03_CAPITAL_WALLET_RESTRICTED")
            policy.authorize_internal(db,seller.user_id,"WALLET_SPEND",f"seller-capital:{case_id}",verified,
                                      balance_after=available-verified)
        if purpose in ("COMMISSION","REFUND_DEBT"):
            recon.post_obligation(db,parcel.id,"COMMISSION" if purpose=="COMMISSION" else "REFUND",
                                  -Decimal(verified),f"w03-capital:{case_id}",actor)
        ledger.post(db, "SELLER_"+purpose, case_id, "SELLER_CAPITAL", ACCOUNTS[purpose], verified,
                    subject=seller.user_id, order_id=order.id if order else None,
                    parcel_id=parcel.id if parcel else None, actor=actor)
    return db.execute(text("""
        UPDATE public.w03_seller_capital_case SET status=:status,checker_id=:actor,checker_reason=:reason,
            checker_evidence=:evidence,decided_at=statement_timestamp(),movement_ref=:ref
        WHERE id=:id RETURNING *
    """), {"id":case_id,"status":status,"actor":actor,"reason":reason,"evidence":evidence,"ref":ref}).mappings().one()
