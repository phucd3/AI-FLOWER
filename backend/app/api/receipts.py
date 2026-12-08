from datetime import datetime
import hashlib
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import settings
from app.services import finance_approval
from app.database import get_db
from app.models import Delivery, DeliveryEvent, DeliveryJob, DeliveryPhoto, DriverProfile, Order, OrderItem, SellerOrder, User
from app.services import receipt_service as receipt

router = APIRouter()
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)]


class DriverReport(BaseModel):
    order_item_id: int = Field(gt=0)
    quantity: int = Field(gt=0, strict=True)
    photo_id: int = Field(gt=0)
    handoff_at: datetime


class BuyerConfirmation(BaseModel):
    quantity: int = Field(ge=0, strict=True)
    handoff_at: datetime | None = None


class Resolution(BaseModel):
    decision: Literal["DRIVER", "BUYER", "REJECT"]
    reason: Reason


class Correction(BaseModel):
    handoff_at: datetime
    photo_id: int = Field(gt=0)
    reason_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    reason: Reason


class Decision(BaseModel):
    approved: bool
    reason: Reason


def require(user, role):
    if user.role != role:
        raise HTTPException(403, "Không có quyền thực hiện thao tác này.")


def job_for(db, job_id, *, lock=False):
    if lock:
        order_id = select(SellerOrder.order_id).join(Delivery).join(DeliveryJob).where(DeliveryJob.id == job_id)
        receipt.lock_order_for_receipt(db, order_id.scalar_subquery())
    job = db.get(DeliveryJob, job_id)
    if not job:
        raise HTTPException(404, "Không tìm thấy chuyến giao.")
    return job


def owned_job(db, job_id, user, *, lock=False):
    require(user, "DRIVER")
    job = job_for(db, job_id, lock=lock)
    driver = db.scalar(select(DriverProfile).where(DriverProfile.user_id == user.id))
    if not driver or driver.status == "SUSPENDED" or driver.id != job.driver_id:
        raise HTTPException(404, "Không tìm thấy chuyến giao.")
    return job


def event_job(db, event_id, kind):
    target = db.scalar(select(DeliveryEvent.delivery_job_id).where(
        DeliveryEvent.id == event_id, DeliveryEvent.event_type == kind))
    if not target:
        raise HTTPException(404, "Không tìm thấy chứng từ.")
    return job_for(db, target, lock=True)


def line_items(job):
    parcel = job.delivery.seller_order
    return [item for item in parcel.order.items if item.shop_id == parcel.shop_id]


def photos(db, job):
    # Legacy photo timestamps alone cannot establish that the image documents handoff.
    source = {event.metadata_json.get("photo_id") for event in job.events if
              event.event_type == "PHOTO_UPLOADED" and (event.metadata_json or {}).get("phase") == "DELIVERY"
              and job.driver and event.actor_user_id == job.driver.user_id}
    return [photo for photo in db.scalars(select(DeliveryPhoto).where(
        DeliveryPhoto.delivery_job_id == job.id, DeliveryPhoto.driver_id == job.driver_id
    )).all() if photo.id in source and photo.uploaded_at and
        (not job.assigned_at or photo.uploaded_at >= job.assigned_at)]


def evidence_photo(db, job, photo_id):
    match = next((p for p in photos(db, job) if p.id == photo_id), None)
    if not match:
        raise HTTPException(422, "Cần ảnh giao hàng của tài xế được phân công trong chuyến này.")
    path = Path(match.file_path).resolve()
    if path.parent != (settings.media_root / "delivery_photos").resolve():
        raise HTTPException(409, "Không tìm thấy tệp bằng chứng riêng tư.")
    try:
        with path.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
    except OSError:
        raise HTTPException(409, "Không đọc được bằng chứng bàn giao.") from None
    return match, digest


def parcel_view(db, job):
    legs = list(receipt.job_handoffs(db, job.id).values())
    items = []
    for item in line_items(job):
        handoffs = [leg for leg in legs if leg["order_item_id"] == item.id]
        items.append({"order_item_id": item.id, "product_id": item.product_id, "product_name": item.product_name,
                      "quantity": item.quantity, "verified_quantity": sum(h["verified_quantity"] for h in handoffs),
                      "handoffs": handoffs})
    return {"job_id": job.id, "status": job.status, "order_id": job.delivery.seller_order.order_id, "items": items,
            "photos": [{"id": p.id, "uploaded_at": receipt.utc_text(p.uploaded_at),
                        "content_url": f"/api/v1/delivery-photos/{p.id}/content"} for p in photos(db, job)]}


def save(db, job, user, kind, metadata, status, *, product=None):
    from app.commercial_cod import require_resource
    require_resource(db, 'job', job.id)
    row = receipt.append_event(db, job, user, kind, metadata)
    if product is not None:
        receipt.refresh_existing_review(db, job.delivery.seller_order.order_id, product)
    result = {"id": row.id, "status": status}
    db.commit()
    return result


@router.get("/drivers/jobs/{job_id}/receipt")
def driver_view(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return parcel_view(db, owned_job(db, job_id, user))


@router.get("/orders/{order_id}/receipt")
def buyer_view(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require(user, "CUSTOMER")
    order = db.get(Order, order_id)
    if not order or order.customer_id != user.id:
        raise HTTPException(404, "Không tìm thấy đơn hàng.")
    verified = receipt.verified_products(db, order)
    return {"order_id": order.id, "parcels": [parcel_view(db, so.delivery.job) for so in order.seller_orders
                                              if so.delivery and so.delivery.job],
            "products": [{"product_id": pid, "received_confirmed_at": receipt.utc_text(verified.get(pid)),
                          "eligible": pid in verified} for pid in sorted({i.product_id for i in order.items})]}


@router.post("/drivers/jobs/{job_id}/receipt/handoffs", status_code=201)
def driver_report(job_id: int, report: DriverReport, user: User = Depends(current_user), db: Session = Depends(get_db)):
    job = owned_job(db, job_id, user, lock=True)
    if job.status not in {"ARRIVED_AT_CUSTOMER", "DELIVERED"} or job.delivery.seller_order.status in {"CANCELLED", "FAILED"}:
        raise HTTPException(409, "Cần đến điểm nhận trước khi ghi bàn giao.")
    item = next((i for i in line_items(job) if i.id == report.order_item_id), None)
    if not item:
        raise HTTPException(404, "Không tìm thấy dòng sản phẩm trong chuyến giao.")
    photo, digest = evidence_photo(db, job, report.photo_id)
    actual = receipt.occurrence(report.handoff_at, job)
    legs = [h for h in receipt.job_handoffs(db, job.id).values() if h["order_item_id"] == item.id]
    for leg in legs:
        if leg["photo_id"] == photo.id:
            if (leg["quantity"], leg["handoff_at"]) == (report.quantity, actual):
                return {"id": leg["id"], "status": leg["status"]}
            raise HTTPException(409, "Ảnh đã được dùng cho lần bàn giao khác của dòng này.")
    allocated = sum(leg["verified_quantity"] if leg["status"] == "VERIFIED" else leg["quantity"]
                    for leg in legs if leg["status"] != "REJECTED")
    if report.quantity > item.quantity - allocated:
        raise HTTPException(422, "Số lượng bàn giao vượt số lượng còn lại.")
    return save(db, job, user, receipt.HANDOFF, {"order_item_id": item.id, "quantity": report.quantity,
                "photo_id": photo.id, "photo_sha256": digest, "photo_recorded_at": receipt.utc_text(photo.uploaded_at),
                "handoff_at": actual}, "PENDING_BUYER")


@router.post("/orders/{order_id}/receipt/handoffs/{handoff_id}/confirm")
def confirm(order_id: int, handoff_id: int, data: BuyerConfirmation, user: User = Depends(current_user),
            db: Session = Depends(get_db)):
    require(user, "CUSTOMER")
    job = event_job(db, handoff_id, receipt.HANDOFF)
    parcel = job.delivery.seller_order
    if parcel.order_id != order_id or parcel.order.customer_id != user.id:
        raise HTTPException(404, "Không tìm thấy chứng từ.")
    if parcel.status in {"FAILED", "CANCELLED"}:
        raise HTTPException(409, "Kiện hàng đã hủy hoặc giao thất bại.")
    leg = receipt.job_handoffs(db, job.id)[handoff_id]
    if data.quantity and data.handoff_at is None:
        raise HTTPException(422, "Cần thời điểm thực nhận cho số lượng đã nhận.")
    actual = receipt.occurrence(data.handoff_at, job) if data.handoff_at else None
    prior = leg["confirmation"]
    if prior and (prior["quantity"], prior["handoff_at"]) == (data.quantity, actual) and leg["status"] != "PENDING_BUYER":
        return {"id": prior["id"], "status": leg["status"]}
    if leg["status"] != "PENDING_BUYER":
        raise HTTPException(409, "Chứng từ đã được xác nhận hoặc đang chờ đối soát.")
    if evidence_photo(db, job, leg["photo_id"])[1] != leg["photo_sha256"]:
        raise HTTPException(409, "Tệp bằng chứng không còn khớp với bản bàn giao.")
    item = db.get(OrderItem, leg["order_item_id"])
    if data.quantity > item.quantity:
        raise HTTPException(422, "Số lượng khách nhận vượt số lượng đặt.")
    matched = (data.quantity, actual) == (leg["quantity"], leg["handoff_at"])
    status = "VERIFIED" if matched else "CONFLICT"
    return save(db, job, user, receipt.CONFIRM, {"handoff_id": handoff_id, "handoff_at": actual,
                "quantity": data.quantity, "verified_quantity": data.quantity if matched else 0,
                "effective_at": actual if matched else None, "status": status}, status, product=item.product_id)


@router.get("/admin/receipt/jobs/{job_id}")
def admin_view(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require(user, "ADMIN")
    return parcel_view(db, job_for(db, job_id))


@router.get("/admin/receipt/conflicts")
def conflicts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require(user, "ADMIN")
    candidates = db.scalars(select(DeliveryEvent.delivery_job_id).where(
        DeliveryEvent.event_type.in_((receipt.CONFIRM, receipt.PROPOSE))).distinct()).all()
    cases = []
    for job_id in candidates:
        parcel = parcel_view(db, job_for(db, job_id))
        for item in parcel["items"]:
            for leg in item["handoffs"]:
                if leg["status"] == "CONFLICT" or any(p["status"] == "PENDING" for p in leg["corrections"]):
                    cases.append({"order_id": parcel["order_id"], "job_id": job_id,
                                  "order_item_id": item["order_item_id"], "product_name": item["product_name"],
                                  "handoff": leg})
    return cases


@router.post("/admin/receipt/handoffs/{handoff_id}/resolve")
def resolve(handoff_id: int, data: Resolution, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require(user, "ADMIN")
    job = event_job(db, handoff_id, receipt.HANDOFF)
    legs = receipt.job_handoffs(db, job.id)
    leg = legs[handoff_id]
    if data.decision != "REJECT" and job.delivery.seller_order.status in {"FAILED", "CANCELLED"}:
        raise HTTPException(409, "Kiện hàng đã hủy hoặc giao thất bại.")
    if leg["status"] != "CONFLICT":
        raise HTTPException(409, "Chứng từ không có mâu thuẫn cần xử lý.")
    if data.decision != "REJECT" and evidence_photo(db, job, leg["photo_id"])[1] != leg["photo_sha256"]:
        raise HTTPException(409, "Tệp bằng chứng không còn khớp với bản bàn giao.")
    selected = leg["confirmation"] if data.decision == "BUYER" else leg
    quantity = selected["quantity"] if data.decision != "REJECT" else 0
    item = db.get(OrderItem, leg["order_item_id"])
    reserved = sum(other["verified_quantity"] if other["status"] == "VERIFIED" else other["quantity"]
                   for other in legs.values() if other["id"] != leg["id"] and other["order_item_id"] == item.id
                   and other["status"] != "REJECTED")
    if quantity > item.quantity - reserved:
        raise HTTPException(422, "Số lượng đối soát vượt số lượng còn lại.")
    if not quantity:
        status = "REJECTED"
    elif quantity > leg["confirmation"]["quantity"]:
        status = "PENDING_BUYER"
    else:
        status = "VERIFIED"
    return save(db, job, user, receipt.RESOLVE, {"handoff_id": handoff_id, "decision": data.decision,
                "reason": data.reason, "status": status, "verified_quantity": quantity if status == "VERIFIED" else 0,
                "effective_at": selected["handoff_at"] if status == "VERIFIED" else None}, status, product=item.product_id)


@router.post("/admin/receipt/handoffs/{handoff_id}/corrections", status_code=201)
def propose(handoff_id: int, data: Correction, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require(user, "ADMIN")
    job = event_job(db, handoff_id, receipt.HANDOFF)
    return propose_for_job(db, job, user, handoff_id, data)


@router.post("/drivers/jobs/{job_id}/receipt/handoffs/{handoff_id}/corrections", status_code=201)
def driver_propose(job_id: int, handoff_id: int, data: Correction, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    job = owned_job(db, job_id, user, lock=True)
    return propose_for_job(db, job, user, handoff_id, data)


def propose_for_job(db, job, user, handoff_id, data):
    leg = receipt.job_handoffs(db, job.id).get(handoff_id)
    if not leg or user.role == "DRIVER" and leg["actor_id"] != user.id:
        raise HTTPException(404, "Không tìm thấy chứng từ.")
    if leg["status"] != "VERIFIED" or any(p["status"] == "PENDING" for p in leg["corrections"]):
        raise HTTPException(409, "Chỉ đề xuất điều chỉnh chứng từ đã xác minh và chưa có đề xuất chờ duyệt.")
    photo, digest = evidence_photo(db, job, data.photo_id)
    actual = receipt.occurrence(data.handoff_at, job)
    if actual == leg["effective_at"]:
        raise HTTPException(422, "Thời điểm đề xuất trùng thời điểm hiện tại.")
    return save(db, job, user, receipt.PROPOSE, {"handoff_id": handoff_id, "handoff_at": actual,
                "old_handoff_at": leg["effective_at"], "photo_id": photo.id, "photo_sha256": digest, "reason_code": data.reason_code,
                "reason": data.reason}, "PENDING")


@router.post("/admin/receipt/corrections/{proposal_id}/decision", dependencies=[Depends(finance_approval.confirm_sensitive)])
def decide(proposal_id: int, data: Decision, user: User = Depends(current_user), db: Session = Depends(get_db)):
    require(user, "ADMIN")
    job = event_job(db, proposal_id, receipt.PROPOSE)
    proposal = db.get(DeliveryEvent, proposal_id)
    leg = receipt.job_handoffs(db, job.id)[proposal.metadata_json["handoff_id"]]
    pending = next(p for p in leg["corrections"] if p["id"] == proposal_id)
    if finance_approval.requires_distinct(user.id, pending["actor_id"]):
        raise HTTPException(403, "Cần quản trị viên thứ hai duyệt điều chỉnh.")
    if pending["status"] != "PENDING" or pending["old_handoff_at"] != leg["effective_at"]:
        raise HTTPException(409, "Đề xuất đã được xử lý hoặc chứng từ đã thay đổi.")
    if data.approved and evidence_photo(db, job, pending["photo_id"])[1] != pending["photo_sha256"]:
        raise HTTPException(409, "Tệp bằng chứng điều chỉnh đã thay đổi.")
    product_id = db.get(OrderItem, leg["order_item_id"]).product_id
    parent_id = job.delivery.seller_order.order_id
    previous = receipt.utc_text(receipt.verified_product_handoff(db, parent_id, product_id))
    row = receipt.append_event(db, job, user, receipt.DECIDE, {"handoff_id": leg["id"], "proposal_id": proposal_id,
                               "approved": data.approved, "reason": data.reason, "old_product_h": previous,
                               "old_expires_at": receipt.expiry(previous)})
    current = receipt.utc_text(receipt.verified_product_handoff(db, parent_id, product_id))
    notify = data.approved and previous != current
    row.metadata_json = {**row.metadata_json, "new_product_h": current, "new_expires_at": receipt.expiry(current),
                         "buyer_notification": "IN_ACCOUNT" if notify else "NO_RIGHT_OR_DEADLINE_CHANGE"}
    if notify:
        item = db.get(OrderItem, leg["order_item_id"])
        receipt.append_event(db, job, user, "RECEIPT_BUYER_NOTICE", {"buyer_id": job.delivery.seller_order.order.customer_id,
                             "product_id": product_id, "product_name": item.product_name, "order_id": parent_id,
                             "change": "Đã điều chỉnh thời hạn chỉnh sửa đánh giá", "old_expires_at": receipt.expiry(previous),
                             "expires_at": receipt.expiry(current), "decision_id": row.id})
    result = {"id": row.id, "status": "APPROVED" if data.approved else "REJECTED"}
    db.commit()
    return result


@router.get("/reviews/notifications")
def notifications(user: User = Depends(current_user), db: Session = Depends(get_db)):
    require(user, "CUSTOMER")
    notices = db.scalars(select(DeliveryEvent).join(Delivery, Delivery.id == DeliveryEvent.delivery_id)
                         .join(SellerOrder).join(Order).where(Order.customer_id == user.id,
                         DeliveryEvent.event_type == "RECEIPT_BUYER_NOTICE").order_by(DeliveryEvent.id.desc())).all()
    return [{**row.metadata_json, "id": row.id, "created_at": receipt.utc_text(row.created_at)} for row in notices]
