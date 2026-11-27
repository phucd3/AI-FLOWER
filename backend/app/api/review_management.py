"""Authenticated review editing and administrator moderation."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user
from app.database import get_db
from app.models import Product, Review, User
from app.services import review_service as service


def server_time():
    return datetime.now(timezone.utc)


class TimedRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def receive(request):
            # Timestamp at application ingress, before JSON decoding, auth and lock waits.
            request.state.review_received_at = server_time()
            return await handle(request)
        return receive


router = APIRouter(route_class=TimedRoute)


class ReviewEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    rating: int | None = Field(default=None, strict=True, ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def require_edit(self):
        if not self.model_fields_set or ("rating" in self.model_fields_set and self.rating is None):
            raise ValueError("Cần điểm hợp lệ hoặc nội dung đánh giá")
        return self


class ModerationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["HIDE", "DISABLE", "DELETE", "RESTORE", "RECOVER", "REJECT_RECOVERY"]
    reason: str = Field(min_length=1, max_length=500)
    mistaken_deletion_approved: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def require_approval(self):
        if self.mistaken_deletion_approved != (self.action == "RECOVER"):
            raise ValueError("Cần phê duyệt rõ ràng cho việc khôi phục đánh giá bị xóa nhầm")
        return self


def check_role(user, role):
    if user.role != role:
        raise HTTPException(403, "Tài khoản không có quyền thực hiện thao tác này")


def lock_review(db, review_id, customer_id=None):
    from app.services.receipt_service import lock_order_for_receipt
    target = select(Review.order_id, Review.product_id).where(Review.id == review_id)
    if customer_id is not None:
        target = target.where(Review.customer_id == customer_id)
    link = db.execute(target).one_or_none()
    if link is None:
        raise HTTPException(404, "Không tìm thấy đánh giá")
    lock_order_for_receipt(db, link.order_id)
    product = db.scalar(select(Product).where(Product.id == link.product_id).with_for_update())
    review = db.scalar(select(Review).where(Review.id == review_id).with_for_update())
    if not product or not review or (customer_id is not None and review.customer_id != customer_id):
        raise HTTPException(404, "Không tìm thấy đánh giá")
    return review, product


def list_rows(db, stmt, actor, request, offset, limit):
    rows = db.scalars(stmt.options(selectinload(Review.product)).order_by(Review.id.desc()).offset(offset).limit(limit))
    return [service.managed_review(db, review, actor, request.state.review_received_at) for review in rows]


@router.get("/reviews/me")
def my_reviews(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db),
               limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    check_role(user, "CUSTOMER")
    return list_rows(db, select(Review).where(Review.customer_id == user.id), user, request, offset, limit)


@router.get("/admin/reviews")
def admin_reviews(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db),
                  limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    check_role(user, "ADMIN")
    return list_rows(db, select(Review), user, request, offset, limit)


def require_editable_review(db, user, review_id, received_at):
    check_role(user, "CUSTOMER")
    review, _ = lock_review(db, review_id, user.id)
    state = service.current_state(db, review)
    handoff = service.trusted_handoff(db, review)
    if state not in service.VISIBLE or not handoff or received_at >= handoff + service.EDIT_WINDOW:
        raise HTTPException(409, "Đánh giá chưa đủ điều kiện, đã hết hạn hoặc đang bị hạn chế")
    return review


def apply_review_edit(db, user, review_id, payload, received_at):
    review = require_editable_review(db, user, review_id, received_at)
    state = service.current_state(db, review)
    handoff = service.trusted_handoff(db, review)
    old = {"rating": review.rating, "comment": review.comment}
    if "rating" in payload.model_fields_set:
        review.rating = payload.rating
    if "comment" in payload.model_fields_set:
        review.comment = payload.comment or None
    service.append_event(db, review, user, "EDIT", state, state, received_at, handoff, before=old,
                         after={"rating": review.rating, "comment": review.comment})
    db.flush()
    service.rebuild_product_reviews(db, review.product)
    return review


@router.patch("/reviews/{review_id}")
def edit_review(review_id: int, payload: ReviewEdit, request: Request,
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    at = request.state.review_received_at
    review = apply_review_edit(db, user, review_id, payload, at)
    result = service.managed_review(db, review, user, at)
    db.commit()
    return result


@router.post("/admin/reviews/{review_id}/moderate")
def moderate_review(review_id: int, payload: ModerationInput, request: Request,
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    check_role(user, "ADMIN")
    review, product = lock_review(db, review_id)
    old = service.current_state(db, review)
    transitions = {
        "HIDE": (service.VISIBLE, "HIDDEN"), "DISABLE": (service.VISIBLE, "DISABLED"),
        "DELETE": (("ACTIVE", "RESTORED", "HIDDEN", "DISABLED"), "DELETED"),
        "RESTORE": (("HIDDEN", "DISABLED"), "RESTORED"),
        "RECOVER": (("DELETED",), "RESTORED"), "REJECT_RECOVERY": (("DELETED",), "DELETED"),
    }
    allowed, state = transitions[payload.action]
    if old not in allowed:
        raise HTTPException(409, "Quyết định không phù hợp với trạng thái hiện tại của đánh giá")
    handoff = service.trusted_handoff(db, review)
    if payload.action == "RECOVER" and not handoff:
        raise HTTPException(409, "Cần xác thực đơn mua ban đầu trước khi khôi phục đánh giá đã xóa")
    at = request.state.review_received_at
    service.append_event(db, review, user, payload.action, old, state, at, handoff, reason=payload.reason,
                         mistaken_deletion_approved=payload.mistaken_deletion_approved)
    db.flush()
    service.rebuild_product_reviews(db, product)
    result = service.managed_review(db, review, user, at)
    db.commit()
    return result
