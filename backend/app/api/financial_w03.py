"""W03 API contracts. These routes are unavailable outside isolated TEST."""
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.api.seller_finance import CaseDecisionIn, RefundCaseIn, _apply_finance_decision
from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import Order, SellerOrder, User
from app.services import financial_reconciliation as order_recon, payment_policy
from app.services import financial_ledger_w03 as ledger, funding_resolution_w03 as resolution, order_refund_w03
from app.services import review_controls_w084 as review_controls, seller_capital_w03

router = APIRouter()
Evidence = Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{8,100}$")]
Amount = Annotated[int, Field(gt=0, le=2**63 - 1, strict=True)]


class OpenReview(BaseModel):
    transaction_id: Annotated[str, Field(min_length=4, max_length=128)]
    action: Literal["RELEASE", "RETURN"]
    reason: Evidence
    evidence: Evidence


class ReviewDecision(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    amount_vnd: Amount | None = None
    reason: Evidence
    evidence: Evidence
    movement_ref: Evidence | None = None


class FundingDecision(ReviewDecision):
    evidence_version: Annotated[int, Field(gt=0, le=2**31-1, strict=True)] | None = None


class ReviewVerification(BaseModel):
    expected_version: Annotated[int, Field(gt=0, le=2**31-1, strict=True)] | None
    beneficiary_id: Annotated[int, Field(gt=0, le=2**31-1, strict=True)] | None
    amount_vnd: Amount
    reason: Evidence
    evidence: Evidence


def require_enabled(db):
    if not ledger.active(db) or settings.recovery_mode:
        raise HTTPException(503, "W03_TEST_ONLY")


def admin(db, user):
    require_enabled(db)
    if user.role != "ADMIN" or user.status != "ACTIVE" or user.id not in settings.financial_admin_user_ids:
        raise HTTPException(403, "W03_FINANCIAL_ADMIN_REQUIRED")


def review_view(row):
    return {key:row[key] for key in (
        "id","action","status","maker_id","maker_reason","maker_evidence","created_at",
        "checker_id","checker_reason","checker_evidence","decision_at","ledger_id","evidence_version",
        "verifier_id","verified_at","expires_at","decided_evidence_version"
    )}


@router.get("/admin/finance/w03/reconciliation")
def reconciliation(user: User = Depends(current_user), db=Depends(get_db)):
    admin(db, user)
    return jsonable_encoder(ledger.custody_report(db), custom_encoder={Decimal:str})


@router.get("/admin/finance/w03/funding-reviews")
def funding_reviews(limit: Annotated[int, Query(ge=1, le=100)] = 50,
                    offset: Annotated[int, Query(ge=0)] = 0, user: User = Depends(current_user), db=Depends(get_db)):
    admin(db, user)
    review_controls.require_schema(db)
    return {"items":[dict(row) for row in db.execute(text(f"""
        SELECT r.transaction_id,r.amount_vnd,r.created_at,r.wallet_funding_id AS funding_id,a.order_id,
               coalesce(p.reason,CASE WHEN a.order_id IS NOT NULL THEN 'ORDER_PAYMENT_REVIEW' END) AS reason,
               d.id AS case_id,coalesce(d.status,'UNASSIGNED') AS status,{review_controls.LATEST_FIELDS}
        FROM public.external_payment_receipts r
        LEFT JOIN public.external_payment_attempts a ON a.id=r.attempt_id
        LEFT JOIN public.payment_funding_reviews p ON p.provider=r.provider AND p.transaction_id=r.transaction_id
        LEFT JOIN public.w03_funding_resolution d ON d.provider=r.provider AND d.transaction_id=r.transaction_id
              AND d.status <> 'REJECTED'
        {review_controls.LATEST_JOIN}
        WHERE r.disposition='REVIEW'
        ORDER BY r.created_at DESC,r.transaction_id DESC LIMIT :limit OFFSET :offset
    """), {"limit":limit,"offset":offset}).mappings()]}


@router.post("/admin/finance/w03/funding-reviews", status_code=201)
def open_funding_review(payload: OpenReview, key: Annotated[UUID, Header(alias="Idempotency-Key")],
                        user: User = Depends(current_user), db=Depends(get_db)):
    admin(db, user)
    row = resolution.request(db, payload.transaction_id, user.id, key, payload.action, payload.reason, payload.evidence)
    db.commit()
    return review_view(row)


@router.post("/admin/finance/w03/funding-reviews/{case_id}/decision")
def decide_funding_review(case_id: UUID, payload: FundingDecision, user: User = Depends(current_user), db=Depends(get_db)):
    admin(db, user)
    row = resolution.decide(db, case_id, user.id, payload.decision, payload.amount_vnd, payload.reason,
                            payload.evidence, payload.movement_ref, evidence_version=payload.evidence_version)
    db.commit()
    return review_view(row)


@router.post("/admin/finance/w03/funding-reviews/{case_id}/verifications", status_code=201)
def reverify_funding_review(case_id: UUID, payload: ReviewVerification, key: Annotated[UUID, Header(alias="Idempotency-Key")],
                            user: User = Depends(current_user), db=Depends(get_db)):
    admin(db,user)
    row = resolution.reverify(db,case_id,user.id,key,payload.expected_version,payload.beneficiary_id,
                              payload.amount_vnd,payload.reason,payload.evidence)
    db.commit()
    return review_view(row)


@router.post("/orders/{order_id}/refund-cases/{case_id}/wallet-consent")
def consent_wallet_refund(order_id: int, case_id: str, key: Annotated[UUID, Header(alias="Idempotency-Key")],
                          user: User = Depends(current_user), db=Depends(get_db)):
    require_enabled(db)
    if user.role != "CUSTOMER" or user.status != "ACTIVE":
        raise HTTPException(403, "W03_CUSTOMER_REQUIRED")
    accepted = order_refund_w03.consent(db, order_id, case_id, user.id, key)
    db.commit()
    return {"case_id":case_id,"destination":"WALLET","accepted_at":accepted}


@router.get("/orders/{order_id}/refund-cases")
def order_refunds(order_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    require_enabled(db)
    if user.role != "CUSTOMER" or not db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.orders WHERE id=:id AND customer_id=:owner)
    """), {"id":order_id,"owner":user.id}):
        raise HTTPException(404, "W03_ORDER_REFUND_NOT_FOUND")
    rows = db.execute(text("""
        SELECT c.id,c.parcel_id,c.status,c.created_at,c.reviewed_at,c.details,c.outcome,s.accepted_at
        FROM public.financial_cases c JOIN public.seller_orders p ON p.id=c.parcel_id
        LEFT JOIN public.w03_refund_consent s ON s.case_id=c.id
        WHERE p.order_id=:id AND c.kind='REFUND' ORDER BY c.created_at DESC,c.id
    """), {"id":order_id}).mappings()
    return {"items":[{
        **(_customer_refund_details(db, order_id, user, row) if settings.finance_ui_w04_test_enabled else {}),
        "case_id":row["id"],"parcel_id":row["parcel_id"],"status":row["status"],
        "amount_vnd":str(Decimal(row["details"]["goods"])+Decimal(row["details"]["freight"])),
        "payment_method":row["details"]["channel"],
        "destination":"WALLET" if row["accepted_at"] or row["details"]["channel"]=="WALLET" else "ORIGINAL",
        "wallet_ledger_id":(row["outcome"] or {}).get("buyer_ledger_id"),
        "created_at":row["created_at"],"reviewed_at":row["reviewed_at"],
    } for row in rows]}


def _customer_refund_details(db, order_id, user, row):
    details, outcome = row["details"], row["outcome"] or {}
    consent = False
    if (settings.policy_refund_enabled and not settings.demo_read_only and user.status=="ACTIVE"
            and row["status"]=="PENDING" and not row["accepted_at"] and details["channel"] in ("PAYOS","COD")
            and payment_policy.verification(db,user)):
        try:
            order_refund_w03.validate_external_source(db,db.get(Order,order_id),
                                                     db.get(SellerOrder,row["parcel_id"]),details)
            consent = not db.scalar(text("""
                SELECT EXISTS(SELECT FROM public.seller_finance_events
                              WHERE subject_type='RECONCILE' AND subject_id=:id AND action='APPROVED')
            """),{"id":row["id"]})
        except HTTPException:
            pass
    points = outcome.get("points_subsidy_reversed_vnd")
    subsidy = outcome.get("platform_subsidy_reversed_vnd")
    return {"consent_available":consent,"goods_vnd":details["goods"],"freight_vnd":details["freight"],
            "received_vnd":outcome.get("amount") if row["status"]=="APPLIED" else None,
            "platform_voucher_adjustment_vnd":str(Decimal(subsidy)-Decimal(points)) if points is not None and subsidy is not None else None,
            "loyalty_adjustment_vnd":points}


class SellerCapitalRequest(BaseModel):
    seller_id: Annotated[int, Field(gt=0, strict=True)]
    purpose: Literal["COMMISSION", "REFUND_DEBT", "COD_RECOVERY", "PROMOTION_RESERVE", "CAPITAL_RETURN"]
    target: Annotated[str, Field(min_length=1, max_length=100)]
    amount_vnd: Amount
    reason: Evidence
    evidence: Evidence


def capital_view(row):
    return {key:row[key] for key in (
        "id","seller_id","purpose","target","amount_vnd","status","maker_id","maker_reason","maker_evidence",
        "created_at","checker_id","checker_reason","checker_evidence","decided_at"
    )}


@router.post("/admin/finance/w03/seller-capital-cases", status_code=201)
def open_seller_capital(payload: SellerCapitalRequest, key: Annotated[UUID, Header(alias="Idempotency-Key")],
                        user: User = Depends(current_user), db=Depends(get_db)):
    admin(db, user)
    row = seller_capital_w03.open_case(db, payload.seller_id, payload.purpose, payload.target, payload.amount_vnd,
                                       user.id, key, payload.reason, payload.evidence)
    db.commit()
    return capital_view(row)


@router.post("/admin/finance/w03/seller-capital-cases/{case_id}/decision")
def decide_seller_capital(case_id: UUID, payload: ReviewDecision, user: User=Depends(current_user), db=Depends(get_db)):
    admin(db, user)
    row = seller_capital_w03.decide(db,case_id,user.id,payload.decision,payload.amount_vnd,payload.reason,
                                    payload.evidence,payload.movement_ref)
    db.commit()
    return capital_view(row)

class OrderRefundRequest(RefundCaseIn):
    cancel_unfulfilled: bool = False


@router.post("/admin/finance/w03/parcels/{parcel_id}/refund-cases", status_code=201)
def open_order_refund(parcel_id: int, payload: OrderRefundRequest,
                      key: Annotated[UUID, Header(alias="Idempotency-Key")],
                      user: User = Depends(current_user), db=Depends(get_db)):
    admin(db, user)
    details = payload.model_dump(exclude={"kind","reason","evidence_ref"}, mode="json")
    if not details["cancel_unfulfilled"]:
        details.pop("cancel_unfulfilled")
    if not details["refund_lines"]:
        details.pop("refund_lines")
    case = order_recon.submit_case(db,parcel_id,"REFUND",user.id,str(key),payload.reason,payload.evidence_ref,details)
    db.commit()
    return {"case_id":case.id,"status":case.status,"parcel_id":parcel_id}


@router.post("/admin/finance/w03/order-refunds/{case_id}/decision")
def decide_order_refund(case_id: str, payload: CaseDecisionIn, user: User = Depends(current_user), db=Depends(get_db)):
    admin(db, user)
    from app.models import FinancialCase

    case = db.get(FinancialCase, case_id)
    if case is None or case.kind!="REFUND":
        raise HTTPException(404, "W03_ORDER_REFUND_NOT_FOUND")
    case = _apply_finance_decision(db,case_id,payload,user.id,payload.verified_amount)
    db.commit()
    return {"case_id":case.id,"status":case.status,"outcome":case.outcome}


@router.get("/admin/finance/w03/callback-inbox")
def callback_inbox(limit: Annotated[int, Query(ge=1, le=100)] = 50,
                   user: User=Depends(current_user), db=Depends(get_db)):
    admin(db,user)
    items = db.execute(text("""
        SELECT i.transaction_id,i.order_code,i.amount_vnd,i.recorded_at
        FROM public.w03_callback_inbox i
        WHERE NOT EXISTS (SELECT FROM public.external_payment_receipts r
                          WHERE r.provider=i.provider AND r.transaction_id=i.transaction_id AND r.amount_vnd=i.amount_vnd)
        ORDER BY i.recorded_at DESC,i.transaction_id LIMIT :limit
    """), {"limit":limit}).mappings()
    return {"items":[dict(row) for row in items]}
