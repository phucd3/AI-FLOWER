"""Driver and Financial Admin proof for verified domestic COD freight transfers."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.exc import IntegrityError

from app.auth import current_user
from app.database import get_db
from app.models import DeliveryJob
from app.services import finance_approval, local_shipping_remittance as remittance
from app.services.financial_reconciliation import can_review


router = APIRouter()
Amount = Annotated[int, Field(strict=True, gt=0, le=9_999_999_999)]
Reference = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{5,99}$")]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


class RemittanceProof(BaseModel):
    amount_vnd: Amount
    evidence_ref: Reference


class RemittanceReview(BaseModel):
    amount_vnd: Amount
    approved: bool
    reason: Reason
    report_id: Annotated[int, Field(strict=True, gt=0)] | None = None
    evidence_ref: Reference | None = None


def _owned_job(db, job_id, user, *, lock=False):
    if user.role != "DRIVER" or user.status != "ACTIVE":
        raise HTTPException(403, "Cần tài khoản Driver đang hoạt động.")
    job = db.get(DeliveryJob, job_id)
    if not job or not job.driver or job.driver.user_id != user.id or job.driver.status == "SUSPENDED":
        raise HTTPException(404, "Không tìm thấy chuyến giao.")
    return remittance.locked_job(db, job_id) if lock else job


def _admin(user):
    if user.status != "ACTIVE" or not can_review(user):
        raise HTTPException(403, "Cần Financial Admin đang hoạt động.")


def _commit(db, operation):
    try:
        result = operation()
        db.commit()
        return result
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Chứng từ đã được dùng hoặc không khớp đối soát cước.") from None


@router.get("/drivers/jobs/{job_id}/local-cod-remittance")
def driver_status(job_id: int, user=Depends(current_user), db=Depends(get_db)):
    return remittance.state(db, _owned_job(db, job_id, user))


@router.post("/drivers/jobs/{job_id}/local-cod-remittance")
def driver_report(job_id: int, payload: RemittanceProof, user=Depends(current_user), db=Depends(get_db)):
    job = _owned_job(db, job_id, user, lock=True)
    return {"report_id": _commit(db, lambda: remittance.report(
        db, job, user, amount=payload.amount_vnd, evidence_ref=payload.evidence_ref))}


@router.get("/admin/local-cod-remittance/{job_id}")
def admin_status(job_id: int, user=Depends(current_user), db=Depends(get_db)):
    _admin(user)
    return remittance.state(db, db.get(DeliveryJob, job_id), admin=True)


@router.post("/admin/local-cod-remittance/{job_id}/review", dependencies=[Depends(finance_approval.confirm_sensitive)])
def admin_review(job_id: int, payload: RemittanceReview, user=Depends(current_user), db=Depends(get_db)):
    _admin(user)
    job = remittance.locked_job(db, job_id)
    return {"review_id": _commit(db, lambda: remittance.review(
        db, job, user, amount=payload.amount_vnd, approved=payload.approved, report_id=payload.report_id,
        evidence_ref=payload.evidence_ref, reason=payload.reason))}
