"""TEST routes for payer verification and explicit consent on a received surplus."""
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.api.financial_w03 import Evidence, admin, review_view
from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import User
from app.services import financial_sources_w05, order_overpayment_w041 as service

router = APIRouter()
Key = Annotated[UUID, Header(alias="Idempotency-Key")]


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: Annotated[str, Field(min_length=4,max_length=128)]
    action: Literal["RELEASE","RETURN"]
    beneficiary_id: Annotated[int, Field(gt=0,le=2**31-1,strict=True)] | None = None
    payer_proof: Evidence
    entitlement_proof: Evidence


def allow(db, response, *, write=False):
    if not service.enabled(db) or (write and settings.demo_read_only):
        raise HTTPException(503,"W041_TEST_ONLY")
    response.headers["Cache-Control"] = "no-store"


@router.post("/admin/finance/w041/order-overpayments",status_code=201)
def proposal(payload: Proposal,key: Key,response: Response,user: User=Depends(current_user),db=Depends(get_db)):
    allow(db,response,write=True)
    admin(db,user)
    row = service.proposal(db,payload.transaction_id,payload.action,payload.beneficiary_id,
                           payload.payer_proof,payload.entitlement_proof,user.id,key)
    db.commit()
    return review_view(row)


@router.get("/finance/w041/order-overpayments")
def beneficiary_cases(response: Response,user: User=Depends(current_user),db=Depends(get_db)):
    allow(db,response)
    if user.role!="CUSTOMER":
        raise HTTPException(403,"W041_BENEFICIARY_NOT_VERIFIED")
    extra = """
        UNION ALL
        SELECT f.id,CASE WHEN f.status='APPLIED' THEN CASE WHEN f.movement_ref IS NULL THEN 'RELEASED' ELSE 'RETURNED' END
                         ELSE f.status END,f.amount_vnd,f.created_at,f.decided_at,s.accepted_at,'COD'
        FROM public.w04_wallet_refund f LEFT JOIN public.w05_cod_refund_consent s ON s.case_id=f.id
        WHERE f.source_kind='COD_SURPLUS' AND f.beneficiary_id=:owner
    """ if settings.finance_sources_w05_test_enabled else ""
    if extra:
        financial_sources_w05.require(db)
    rows = db.execute(text(f"""
        SELECT d.id,d.status,r.amount_vnd,d.created_at,d.decision_at,c.accepted_at,'PAYOS' AS channel
        FROM public.w041_order_receipt_proof p
        JOIN public.w03_funding_resolution d ON d.id=p.case_id
        JOIN public.external_payment_receipts r ON r.provider=p.provider AND r.transaction_id=p.transaction_id
        LEFT JOIN public.w041_order_receipt_consent c ON c.case_id=d.id
        WHERE p.beneficiary_id=:owner
        {extra}
        ORDER BY created_at DESC,id DESC LIMIT 50
    """),{"owner":user.id}).mappings()
    return {"items":[dict(row) for row in rows],"consent_enabled":settings.policy_refund_enabled and not settings.demo_read_only}


@router.post("/finance/w041/order-overpayments/{case_id}/consent")
def accept(case_id: UUID,key: Key,response: Response,user: User=Depends(current_user),db=Depends(get_db)):
    allow(db,response,write=True)
    if user.role!="CUSTOMER" or not settings.policy_refund_enabled:
        raise HTTPException(403,"W041_CONSENT_NOT_AVAILABLE")
    accepted = service.consent(db,case_id,user,key)
    db.commit()
    return {"case_id":case_id,"accepted_at":accepted}


@router.post("/finance/w05/cod-surpluses/{case_id}/consent")
def accept_cod(case_id: UUID,key: Key,response: Response,user: User=Depends(current_user),db=Depends(get_db)):
    allow(db,response,write=True)
    if user.role!="CUSTOMER" or not settings.policy_refund_enabled:
        raise HTTPException(403,"W041_CONSENT_NOT_AVAILABLE")
    accepted=financial_sources_w05.consent(db,case_id,user,key)
    db.commit()
    return {"case_id":case_id,"accepted_at":accepted}


class ProvenanceReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: Literal["DRIVER_FEE","PARTIAL_PROMOTION","COD_OVERPAYMENT","OTHER_SELLER_CHARGE"]
    source_ref: Evidence
    reason: Evidence
    evidence: Evidence


@router.get("/admin/finance/w041/provenance-reviews")
def provenance_queue(response: Response,user: User=Depends(current_user),db=Depends(get_db)):
    allow(db,response)
    admin(db,user)
    rows = db.execute(text("""
        SELECT id,source_kind,source_ref,maker_id,reason,evidence,created_at,'REVIEW' AS status
        FROM public.w041_provenance_review ORDER BY created_at DESC,id LIMIT 50
    """)).mappings()
    return {"items":[dict(row) for row in rows]}


@router.post("/admin/finance/w041/provenance-reviews",status_code=201)
def report_provenance(payload: ProvenanceReport,key: Key,response: Response,
                      user: User=Depends(current_user),db=Depends(get_db)):
    allow(db,response,write=True)
    admin(db,user)
    data = {**payload.model_dump(),"id":uuid4(),"maker":user.id,"key":key}
    row = db.execute(text("""
        INSERT INTO public.w041_provenance_review(id,source_kind,source_ref,maker_id,request_key,reason,evidence)
        VALUES (:id,:source_kind,lower(:source_ref),:maker,:key,:reason,:evidence)
        ON CONFLICT DO NOTHING RETURNING id
    """),data).scalar_one_or_none()
    if row is None:
        prior = db.execute(text("""
            SELECT id,source_kind,source_ref,reason,evidence FROM public.w041_provenance_review
            WHERE maker_id=:maker AND request_key=:key
        """),data).one_or_none()
        if prior is None or tuple(prior)[1:]!=(payload.source_kind,payload.source_ref.lower(),payload.reason,payload.evidence):
            raise HTTPException(409,"W041_PROVENANCE_REPORT_ALREADY_EXISTS")
        row = prior.id
    db.commit()
    return {"id":row,"status":"REVIEW"}
