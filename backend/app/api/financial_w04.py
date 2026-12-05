"""Isolated W04 wallet read models and independently checked reimbursements."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import select, text

from app.api.financial_w03 import Amount, Evidence, ReviewDecision, admin
from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import DriverProfile, User, Wallet
from app.services import driver_wallet, financial_ledger_w03 as ledger, financial_sources_w05, order_overpayment_w041, payment_policy as policy
from app.services import review_controls_w084 as review_controls, wallet_refund_w04 as refunds

router = APIRouter()
PageSize = Annotated[int, Query(ge=1, le=50)]
Offset = Annotated[int, Query(ge=0)]


class WalletDecision(ReviewDecision):
    external_channel: Literal["BANK","CASH"] | None = None


class OpenRefund(BaseModel):
    source_kind: Literal["SELLER_CAPITAL_DEBIT", "SELLER_COMMISSION_REVENUE", "DRIVER_COD_ADVANCE", "DRIVER_FEE", "COD_SURPLUS"]
    source_id: Annotated[str, Field(min_length=1, max_length=36)]
    amount_vnd: Amount
    reason: Evidence
    evidence: Evidence


def require_w04(db, *, write=False):
    if not refunds.enabled(db):
        raise HTTPException(503, "W04_TEST_ONLY")
    if settings.finance_closure_w041_test_enabled:
        order_overpayment_w041.enabled(db)
    if settings.finance_sources_w05_test_enabled:
        financial_sources_w05.require(db)
    if write and (settings.demo_read_only or not settings.policy_refund_enabled):
        raise HTTPException(403, "W04_REFUND_ACTION_DISABLED")


def encode(value):
    return jsonable_encoder(value, custom_encoder={Decimal:str})


def page(rows, limit, offset):
    return {"items":rows[:limit],"next_offset":offset+limit if len(rows)>limit else None}


@router.get("/finance/w04/capabilities")
def capabilities(response: Response, user: User = Depends(current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    require_w04(db)
    financial_admin = user.role=="ADMIN" and user.status=="ACTIVE" and user.id in settings.financial_admin_user_ids
    writable = not settings.demo_read_only
    if financial_admin:
        review_controls.require_schema(db)
    review = review_controls.switches(db) if financial_admin else {}
    return {**review,"financial_admin":financial_admin,"read_only":settings.demo_read_only,
            "refund_enabled":writable and settings.policy_refund_enabled,
            "reconciliation_enabled":writable and settings.policy_reconciliation_enabled,
            "capital_enabled":writable and settings.policy_wallet_spending_enabled,
            "financial_closure":settings.finance_closure_w041_test_enabled,
            "financial_sources":settings.finance_sources_w05_test_enabled}


@router.get("/finance/w04/wallet")
def my_wallet(response: Response, limit: PageSize=25, offset: Offset=0,
              user: User=Depends(current_user), db=Depends(get_db)):
    require_w04(db)
    response.headers["Cache-Control"] = "no-store"
    if user.role not in ("CUSTOMER","SELLER","DRIVER"):
        raise HTTPException(403, "W04_WALLET_ROLE_REQUIRED")
    args = {"owner":user.id,"limit":limit+1,"offset":offset}
    wallet = db.scalar(select(Wallet).where(Wallet.user_id==user.id))
    limit_rows = {}
    if user.role in ("CUSTOMER","SELLER"):
        now = datetime.now(timezone.utc)
        for key, provider in (("FUNDING","MOCK"),("WALLET_SPEND","INTERNAL"),("REFUND","INTERNAL")):
            rule = policy.limits_for(db,user,key,provider,now)
            if rule:
                limit_rows[key] = {name:getattr(rule,name) for name in
                                   ("min_vnd","max_vnd","daily_vnd","monthly_vnd","balance_vnd","pending_vnd")}
    balances, extra = {}, {}
    if user.role=="CUSTOMER":
        # Wallet checkout settles atomically. No Customer wallet spending hold
        # is created by a pending funding or a pending refund.
        balances = {"customer_available":wallet.balance if wallet else 0,"customer_held":0}
        items = db.execute(text("""
            SELECT c.id,c.status,c.parcel_id,p.order_id,c.created_at,c.reviewed_at AS decided_at,
                   (c.details->>'goods')::numeric+(c.details->>'freight')::numeric AS amount_vnd,
                   c.details->>'channel' AS source_kind,c.reason_code AS reason,
                   CASE WHEN c.details->>'channel'='WALLET' OR s.case_id IS NOT NULL
                        THEN 'WALLET' ELSE 'ORIGINAL' END AS destination
            FROM public.financial_cases c JOIN public.seller_orders p ON p.id=c.parcel_id
            JOIN public.orders o ON o.id=p.order_id
            LEFT JOIN public.w03_refund_consent s ON s.case_id=c.id
            WHERE o.customer_id=:owner AND c.kind='REFUND'
            ORDER BY c.created_at DESC,c.id DESC LIMIT :limit OFFSET :offset
        """), args).mappings()
    else:
        if user.role=="DRIVER":
            driver_id = db.scalar(select(DriverProfile.id).where(DriverProfile.user_id==user.id))
            if not driver_id:
                raise HTTPException(404, "W04_DRIVER_NOT_FOUND")
            balances.update(driver_wallet.summary(db,driver_id))
            balances.update(driver_wallet.cod_custody(db,driver_id))
            balances["driver_reimbursement"] = db.scalar(text("""
                SELECT coalesce(sum(amount_vnd),0) FROM public.w03_journal
                WHERE subject_id=:owner AND credit_account='DRIVER_REIMBURSEMENT'
            """),args)
            collections = db.execute(text("""
                WITH approved AS (
                    SELECT DISTINCT ON (j.id) d.seller_order_id,
                           (e.metadata->>'amount')::numeric AS amount
                    FROM public.delivery_events e JOIN public.delivery_jobs j ON j.id=e.delivery_job_id
                    JOIN public.deliveries d ON d.id=j.delivery_id
                    WHERE j.driver_id=:driver AND e.event_type='COD_COLLECTION_REPORTED'
                      AND e.metadata->>'kind'='DRIVER_COLLECTION' AND e.metadata->>'outcome'='COLLECTED'
                      AND e.metadata->>'seller_order_id'=d.seller_order_id::text
                      AND e.metadata->>'amount' ~ '^[0-9]{1,10}([.][0-9]{1,2})?$'
                      AND EXISTS (SELECT FROM public.delivery_events review WHERE review.delivery_job_id=j.id
                          AND review.event_type='COD_COLLECTION_REVIEWED'
                          AND review.metadata->>'approved'='true' AND review.metadata->>'report_event_id'=e.id::text)
                    ORDER BY j.id,e.id DESC
                )
                SELECT sum(a.amount) AS driver_cod_verified_collection,
                       sum(a.amount) FILTER (WHERE s.seller_order_id IS NULL) AS driver_cod_handoff_review
                FROM approved a LEFT JOIN public.seller_settlements s ON s.seller_order_id=a.seller_order_id
            """),{"driver":driver_id}).mappings().one()
            balances.update(collections)
            balances["driver_earning_pending"] = db.scalar(text("""
                SELECT sum(driver_amount) FROM public.driver_earnings WHERE driver_id=:driver AND status='PENDING'
            """),{"driver":driver_id})
        else:
            from app.api.seller_finance import revenue

            balances.update(revenue(user,db))
            balances["seller_promotion_reserved"] = db.scalar(text("""
                SELECT coalesce(sum(CASE WHEN credit_account='PROMOTION_RESERVE' THEN amount_vnd ELSE -amount_vnd END),0)
                FROM public.w03_journal WHERE subject_id=:owner
                  AND (credit_account='PROMOTION_RESERVE' OR debit_account='PROMOTION_RESERVE')
            """),args)
            balances["seller_cod_debt"] = db.scalar(text("""
                SELECT sum(greatest(0,
                    (SELECT coalesce(sum(amount_vnd),0) FROM public.w03_journal
                     WHERE event='DRIVER_COD_WALLET_REFUND' AND parcel_id=p.id)
                    + (SELECT coalesce(sum((e.details->>'amount')::numeric),0)
                       FROM public.cod_failed_advance_events e JOIN public.delivery_jobs j ON j.id=e.job_id
                       JOIN public.deliveries d ON d.id=j.delivery_id
                       WHERE d.seller_order_id=p.id AND e.action='PAYMENT_VERIFY')
                    - (SELECT coalesce(sum((e.details->>'amount')::numeric),0)
                       FROM public.cod_failed_advance_events e JOIN public.delivery_jobs j ON j.id=e.job_id
                       JOIN public.deliveries d ON d.id=j.delivery_id
                       WHERE d.seller_order_id=p.id AND e.action='RECOVERY_VERIFY')
                    - (SELECT coalesce(sum(amount_vnd),0) FROM public.w03_journal
                       WHERE event='SELLER_COD_RECOVERY' AND parcel_id=p.id)))
                FROM public.seller_orders p JOIN public.sellers s ON s.id=p.seller_id WHERE s.user_id=:owner
            """),args)
            extra["capital_cases"] = [dict(r) for r in db.execute(text("""
                SELECT c.id,c.purpose,c.target,c.status,c.amount_vnd,c.created_at,c.decided_at
                FROM public.w03_seller_capital_case c JOIN public.sellers s ON s.id=c.seller_id
                WHERE s.user_id=:owner ORDER BY c.created_at DESC,c.id DESC LIMIT 25
            """),args).mappings()]
        items = db.execute(text("""
            SELECT r.id,r.status,r.parcel_id,p.order_id,r.amount_vnd,r.source_kind,r.maker_reason AS reason,
                   'WALLET' AS destination,r.created_at,r.decided_at
            FROM public.w04_wallet_refund r LEFT JOIN public.seller_orders p ON p.id=r.parcel_id
            WHERE r.beneficiary_id=:owner ORDER BY r.created_at DESC,r.id DESC LIMIT :limit OFFSET :offset
        """),args).mappings()
    return encode({"role":user.role,"wallet_active":wallet.is_active if wallet else None,
                   "balances":balances,"limits":limit_rows, "refunds":page([dict(row) for row in items],limit,offset),**extra})


@router.get("/admin/finance/w04/overview")
def overview(response: Response, user: User=Depends(current_user), db=Depends(get_db)):
    require_w04(db)
    admin(db,user)
    response.headers["Cache-Control"] = "no-store"
    review_controls.require_schema(db)
    return encode({**ledger.custody_report(db), **review_controls.counts(db)})


def admin_page(db, sql, limit, offset):
    rows = db.execute(text(sql),{"limit":limit+1,"offset":offset}).mappings()
    return encode(page([dict(row) for row in rows],limit,offset))


@router.get("/admin/finance/w04/reviews")
def reviews(response: Response, limit: PageSize=25, offset: Offset=0,
            user: User=Depends(current_user), db=Depends(get_db)):
    require_w04(db)
    admin(db,user)
    response.headers["Cache-Control"] = "no-store"
    review_controls.require_schema(db)
    closure = settings.finance_closure_w041_test_enabled
    fields = (",v.beneficiary_id,v.payer_proof,v.entitlement_proof,v.attempt_id,v.original_transaction_id,c.accepted_at"
              if closure else "")
    proof_join = ("""
        LEFT JOIN public.w041_order_receipt_proof v ON v.case_id=d.id
        LEFT JOIN public.w041_order_receipt_consent c ON c.case_id=d.id
    """ if closure else "")
    return admin_page(db,f"""
        SELECT r.provider,r.transaction_id,r.amount_vnd,r.created_at,r.wallet_funding_id AS funding_id,
               p.reason,a.order_id,f.policy_owner_role,f.policy_rule_ids,
               coalesce(d.status,'UNASSIGNED') AS status,d.id,d.action,d.maker_id,d.maker_reason,d.maker_evidence,
               d.checker_id,d.checker_reason,d.checker_evidence,d.decision_at{fields},
               {"coalesce(f.customer_id,v.beneficiary_id)" if closure else "f.customer_id"} AS review_beneficiary_id,
               {review_controls.LATEST_FIELDS}
        FROM public.external_payment_receipts r
        LEFT JOIN public.external_payment_attempts a ON a.id=r.attempt_id
        LEFT JOIN public.customer_wallet_fundings f ON f.id=r.wallet_funding_id
        LEFT JOIN public.payment_funding_reviews p ON p.provider=r.provider AND p.transaction_id=r.transaction_id
        LEFT JOIN LATERAL (
            SELECT * FROM public.w03_funding_resolution x WHERE x.provider=r.provider AND x.transaction_id=r.transaction_id
            ORDER BY x.created_at DESC,x.id DESC LIMIT 1
        ) d ON true
        {proof_join}
        {review_controls.LATEST_JOIN}
        WHERE r.disposition='REVIEW'
        ORDER BY r.created_at DESC,r.provider,r.transaction_id LIMIT :limit OFFSET :offset
    """,limit,offset)


@router.get("/admin/finance/w04/refunds")
def refund_queue(response: Response, limit: PageSize=25, offset: Offset=0,
                 user: User=Depends(current_user), db=Depends(get_db)):
    require_w04(db)
    admin(db,user)
    response.headers["Cache-Control"] = "no-store"
    w05=settings.finance_sources_w05_test_enabled
    dest="CASE WHEN r.movement_ref IS NULL THEN 'WALLET' ELSE 'ORIGINAL' END" if w05 else "'WALLET'"
    extra=",a.due_vnd,a.received_vnd,a.handed_over_vnd,a.custody,fee.amount_vnd AS original_fee_vnd" if w05 else ""
    joins=("""
        LEFT JOIN public.w05_cod_surplus a ON c.source_kind='COD_SURPLUS' AND c.source_id=a.id::text
        LEFT JOIN public.w05_driver_fee_debit fee ON c.source_kind='DRIVER_FEE' AND c.source_id=fee.id::text
    """ if w05 else "")
    return admin_page(db,f"""
        WITH cases AS (
            SELECT r.id::text,r.status,r.parcel_id,r.amount_vnd::numeric,r.source_kind,r.source_id,
                   r.beneficiary_id,r.maker_id,r.maker_reason,r.maker_evidence,r.created_at,r.checker_id,
                   r.checker_reason,r.checker_evidence,r.decided_at,{dest} AS destination
            FROM public.w04_wallet_refund r
            UNION ALL
            SELECT c.id,c.status,c.parcel_id,(c.details->>'goods')::numeric+(c.details->>'freight')::numeric,
                   'CUSTOMER_ORDER',c.details->>'channel',o.customer_id,c.submitted_by,c.reason_code,c.evidence_ref,
                   c.created_at AT TIME ZONE 'UTC',c.reviewed_by,ev.reason_code,ev.evidence_ref,c.reviewed_at AT TIME ZONE 'UTC',
                   CASE WHEN c.details->>'channel'='WALLET' OR s.case_id IS NOT NULL THEN 'WALLET' ELSE 'ORIGINAL' END
            FROM public.financial_cases c JOIN public.seller_orders p ON p.id=c.parcel_id
            JOIN public.orders o ON o.id=p.order_id
            LEFT JOIN public.w03_refund_consent s ON s.case_id=c.id
            LEFT JOIN LATERAL (
                SELECT e.reason_code,e.evidence_ref FROM public.seller_finance_events e
                WHERE e.subject_type='RECONCILE' AND e.subject_id=c.id AND e.action=c.status ORDER BY e.id DESC LIMIT 1
            ) ev ON true WHERE c.kind='REFUND'
        )
        SELECT c.*,u.role{extra} FROM cases c JOIN public.users u ON u.id=c.beneficiary_id
        {joins}
        ORDER BY (c.status='PENDING') DESC,c.created_at DESC,c.id DESC LIMIT :limit OFFSET :offset
    """,limit,offset)


@router.get("/admin/finance/w04/capital")
def capital_queue(response: Response, limit: PageSize=25, offset: Offset=0,
                  user: User=Depends(current_user), db=Depends(get_db)):
    require_w04(db)
    admin(db,user)
    response.headers["Cache-Control"] = "no-store"
    return admin_page(db,"""
        SELECT id,status,seller_id,purpose,target,amount_vnd,maker_id,maker_reason,maker_evidence,created_at,
               checker_id,checker_reason,checker_evidence,decided_at
        FROM public.w03_seller_capital_case
        ORDER BY (status='PENDING') DESC,created_at DESC,id DESC LIMIT :limit OFFSET :offset
    """,limit,offset)


@router.get("/admin/finance/w04/policies")
def policy_history(response: Response, limit: PageSize=25, offset: Offset=0,
                   user: User=Depends(current_user), db=Depends(get_db)):
    require_w04(db)
    admin(db,user)
    response.headers["Cache-Control"] = "no-store"
    return admin_page(db,"""
        SELECT id,source,operation,role,provider,currency,verification,subject_id,
          min_vnd,max_vnd,daily_vnd,monthly_vnd,balance_vnd,pending_vnd,liability_vnd,
          maker_id,checker_id,approval_reference,published_at,effective_at,expires_at
        FROM public.payment_policy_rules
        ORDER BY published_at DESC,id DESC LIMIT :limit OFFSET :offset
    """,limit,offset)


@router.post("/admin/finance/w04/refunds", status_code=201)
def open_refund(payload: OpenRefund, key: Annotated[UUID, Header(alias="Idempotency-Key")],
                user: User=Depends(current_user), db=Depends(get_db)):
    require_w04(db,write=True)
    admin(db,user)
    row = refunds.open_case(db,payload.source_kind,payload.source_id,payload.amount_vnd,user.id,key,
                            payload.reason,payload.evidence)
    view = encode(dict(row))
    db.commit()
    return view


@router.post("/admin/finance/w04/refunds/{case_id}/decision")
def decide_refund(case_id: UUID, payload: WalletDecision, user: User=Depends(current_user), db=Depends(get_db)):
    require_w04(db,write=True)
    admin(db,user)
    if (payload.movement_ref or payload.external_channel) and not settings.finance_sources_w05_test_enabled:
        raise HTTPException(422,"W04_WALLET_MOVEMENT_REFERENCE_NOT_ALLOWED")
    row = refunds.decide(db,case_id,user.id,payload.decision,payload.amount_vnd,payload.reason,payload.evidence,
                         payload.movement_ref,payload.external_channel)
    view = encode(dict(row))
    db.commit()
    return view
