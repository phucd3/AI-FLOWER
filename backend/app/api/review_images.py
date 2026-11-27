"""Review photo uploads commit with their review. Access follows current review visibility."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.api import routes
from app.api.review_management import ReviewEdit, TimedRoute, apply_review_edit
from app.auth import current_user
from app.database import get_db
from app.models import Review, ReviewImage, User
from app.schemas import ReviewCreateIn
from app.services import review_service

router = APIRouter(route_class=TimedRoute)
MAX_IMAGES = 5
MAX_BYTES = 5 * 1024 * 1024


async def _read_images_form(request: Request, *, editing: bool):
    if request.headers.get("content-type", "").split(";")[0].lower() != "multipart/form-data":
        raise HTTPException(415, "Cần gửi biểu mẫu ảnh")

    async def bounded_stream():
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > MAX_IMAGES * MAX_BYTES + 65536:
                raise MultiPartException("Tổng dung lượng ảnh vượt giới hạn")
            yield chunk

    try:
        form = await MultiPartParser(request.headers, bounded_stream(), max_files=MAX_IMAGES,
                                     max_fields=6, max_part_size=10000).parse()
    except MultiPartException as exc:
        raise HTTPException(422, "Biểu mẫu không hợp lệ hoặc vượt giới hạn 5 ảnh") from exc
    try:
        fields = {"rating", "comment", "images"} | ({"original_ids", "keep_ids"} if editing else {"order_id"})
        if set(form) - fields or any(len(form.getlist(key)) > 1 for key in fields - {"images"}):
            raise HTTPException(422, "Biểu mẫu có trường ngoài phạm vi hoặc bị lặp")
        try:
            rating = int(form["rating"])
            comment = form.get("comment") or None
            if editing:
                payload = ReviewEdit(rating=rating, comment=comment)
                def ids(key):
                    raw = form[key]
                    values = [int(part) for part in raw.split(",")] if raw else []
                    if len(values) > MAX_IMAGES or len(set(values)) != len(values) or any(i < 1 for i in values):
                        raise ValueError("invalid image list")
                    return set(values)
                original, keep = ids("original_ids"), ids("keep_ids")
                if not keep <= original:
                    raise ValueError("unknown retained image")
            else:
                payload = ReviewCreateIn(order_id=int(form["order_id"]), rating=rating, comment=comment)
                original, keep = set(), set()
        except (KeyError, AttributeError, TypeError, ValueError) as exc:
            raise HTTPException(422, "Điểm sao, nội dung hoặc danh sách ảnh không hợp lệ") from exc
        files = form.getlist("images")
        if len(keep) + len(files) > MAX_IMAGES:
            raise HTTPException(422, "Mỗi đánh giá được dùng tối đa 5 ảnh")
        images = []
        for file in files:
            if not isinstance(file, UploadFile) or (file.size is not None and file.size > MAX_BYTES):
                raise HTTPException(422, "Mỗi ảnh tối đa 5 MB")
            data = await file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise HTTPException(422, "Mỗi ảnh tối đa 5 MB")
            media_type, _ = routes._validated_photo(data, file.filename or "", file.content_type or "")
            images.append(ReviewImage(media_type=media_type, content=data))
        return payload, original, keep, images
    finally:
        await form.close()


async def _write(request, db, user, *, product_id=None, review_id=None):
    if user.role != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng được gửi ảnh đánh giá")
    editing = review_id is not None
    payload, original, keep, images = await _read_images_form(request, editing=editing)
    at = request.state.review_received_at
    if editing:
        review = apply_review_edit(db, user, review_id, payload, at)
        if set(review.image_ids) != original:
            raise HTTPException(409, "Danh sách ảnh đã thay đổi. Hãy tải lại đánh giá.")
    else:
        review = routes.create_review_record(product_id, payload, user, db)
    review.images[:] = [img for img in review.images if img.id in keep] + images
    db.flush()
    state = review_service.current_state(db, review)
    review_service.append_event(db, review, user, "IMAGES_UPDATED", state, state, at,
                                review_service.trusted_handoff(db, review), before_image_ids=sorted(original),
                                after_image_ids=review.image_ids)
    result = review_service.managed_review(db, review, user, at)
    db.commit()
    return result


@router.post("/products/{product_id}/reviews/with-images", status_code=201)
async def create_with_images(product_id: int, request: Request, user: User = Depends(current_user),
                             db: Session = Depends(get_db)):
    return await _write(request, db, user, product_id=product_id)


@router.patch("/reviews/{review_id}/with-images")
async def edit_with_images(review_id: int, request: Request, user: User = Depends(current_user),
                           db: Session = Depends(get_db)):
    return await _write(request, db, user, review_id=review_id)


def _photo(db, review_id, image_id, actor=None):
    review = db.get(Review, review_id)
    if review is None:
        raise HTTPException(404, "Không tìm thấy ảnh")
    privileged = actor is not None and (actor.role == "ADMIN" or
                                        (actor.role == "CUSTOMER" and actor.id == review.customer_id))
    if not privileged and not review_service.is_public_review(db, review):
        raise HTTPException(404, "Không tìm thấy ảnh")
    image = db.scalar(select(ReviewImage).where(ReviewImage.id == image_id, ReviewImage.review_id == review_id))
    if image is None:
        raise HTTPException(404, "Không tìm thấy ảnh")
    return Response(content=image.content, media_type=image.media_type,
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/reviews/{review_id}/images/{image_id}")
def public_review_image(review_id: int, image_id: int, db: Session = Depends(get_db)):
    return _photo(db, review_id, image_id)


@router.get("/reviews/{review_id}/images/{image_id}/preview")
def managed_review_image(review_id: int, image_id: int, user: User = Depends(current_user),
                         db: Session = Depends(get_db)):
    return _photo(db, review_id, image_id, user)
