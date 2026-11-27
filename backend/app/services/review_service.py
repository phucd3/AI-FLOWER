"""SC-06 review visibility, immutable history and canonical product aggregates."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select

from app.models import Order, Review, ReviewEvent

VISIBLE = ("ACTIVE", "RESTORED")
EDIT_WINDOW = timedelta(days=30)


def utc(value):
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def state_expression():
    current = select(ReviewEvent.state).where(ReviewEvent.review_id == Review.id).order_by(
        ReviewEvent.id.desc()).limit(1).correlate(Review).scalar_subquery()
    return func.coalesce(current, "ACTIVE")


def current_state(db, review):
    return db.scalar(select(state_expression()).select_from(Review).where(Review.id == review.id))


def trusted_handoff(db, review):
    from app.services.receipt_service import verified_product_handoff
    order = db.get(Order, review.order_id)
    if not order or order.customer_id != review.customer_id:
        return None
    return utc(verified_product_handoff(db, review.order_id, review.product_id))


def is_public_review(db, review):
    return current_state(db, review) in VISIBLE and trusted_handoff(db, review) is not None


def valid_reviews(db, product_id):
    rows = db.scalars(select(Review).where(Review.product_id == product_id, state_expression().in_(VISIBLE))
                      .order_by(Review.created_at.desc(), Review.id.desc()))
    return [review for review in rows if trusted_handoff(db, review) is not None]


def average_rating(reviews):
    if not reviews:
        return None
    total = sum(review.rating for review in reviews)
    return (Decimal(total) / len(reviews)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def rebuild_product_reviews(db, product):
    """The caller holds the Product lock and has flushed the change being counted."""
    reviews = valid_reviews(db, product.id)
    product.review_count = len(reviews)
    product.rating = average_rating(reviews)


def append_event(db, review, actor, action, old_state, state, at, handoff, reason=None, **details):
    db.add(ReviewEvent(
        review_id=review.id, actor_user_id=actor.id, action=action, state=state,
        received_at=at, recorded_at=datetime.now(timezone.utc), effective_h=handoff, reason=reason,
        changes={"from_state": old_state, "customer_id": review.customer_id, "product_id": review.product_id,
                 "order_id": review.order_id, **details},
    ))


def managed_review(db, review, actor, at):
    state = current_state(db, review)
    handoff = trusted_handoff(db, review)
    expiry = handoff + EDIT_WINDOW if handoff else None
    editable = bool(actor.role == "CUSTOMER" and review.customer_id == actor.id and state in VISIBLE
                    and expiry and at < expiry)
    return {"id": review.id, "order_id": review.order_id, "product_id": review.product_id,
            "product_name": review.product.name, "rating": review.rating, "comment": review.comment,
            "state": state, "editable": editable, "expires_at": expiry, "created_at": utc(review.created_at),
            "receipt_verified": handoff is not None, "image_ids": review.image_ids}
