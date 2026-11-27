"""Append-only, per-line handoff evidence and verified per-product receipt time."""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.models import DeliveryEvent, Order, Product, Review

HANDOFF = "RECEIPT_DRIVER_HANDOFF"
CONFIRM = "RECEIPT_BUYER_CONFIRM"
RESOLVE = "RECEIPT_ADMIN_RESOLVE"
PROPOSE = "RECEIPT_CORRECTION_PROPOSE"
DECIDE = "RECEIPT_CORRECTION_DECIDE"
TYPES = (HANDOFF, CONFIRM, RESOLVE, PROPOSE, DECIDE)


def utc_text(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def expiry(timestamp):
    return utc_text(datetime.fromisoformat(timestamp) + timedelta(days=30)) if timestamp else None


def occurrence(value, job):
    if value.tzinfo is None:
        raise HTTPException(422, "Cần ghi rõ múi giờ của thời điểm bàn giao.")
    instant = value.astimezone(timezone.utc)
    start = max((datetime.fromisoformat(utc_text(t)) for t in (job.delivery.seller_order.order.created_at,
                                                               job.assigned_at) if t is not None), default=None)
    if instant > datetime.now(timezone.utc) or (start and instant < start):
        raise HTTPException(422, "Thời điểm bàn giao nằm ngoài khoảng thời gian của chuyến.")
    return utc_text(instant)


def lock_order_for_receipt(db, order_id):
    if db.get_bind().dialect.name == "sqlite":
        try:
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        except SQLAlchemyError as exc:
            db.rollback()
            raise HTTPException(409, "Đang cập nhật đơn hàng. Vui lòng thử lại.") from exc
    return db.scalar(select(Order).where(Order.id == order_id).with_for_update())


def append_event(db, job, actor, kind, metadata):
    row = DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type=kind,
                        from_status=job.status, to_status=job.status, actor_user_id=actor.id,
                        created_at=datetime.now(timezone.utc).replace(tzinfo=None), metadata_json=metadata)
    db.add(row)
    db.flush()
    return row


def handoffs(events):
    """Fold the immutable event stream, retaining reports, confirmations and decisions."""
    result = {}
    for event in sorted(events, key=lambda e: e.id):
        if event.event_type not in TYPES:
            continue
        entry = {**event.metadata_json, "id": event.id, "actor_id": event.actor_user_id,
                 "recorded_at": utc_text(event.created_at), "type": event.event_type}
        if event.event_type == HANDOFF:
            result[event.id] = {**entry, "status": "PENDING_BUYER", "confirmation": None, "decision": None,
                                "verified_quantity": 0, "effective_at": None, "corrections": [], "history": [entry]}
            continue
        leg = result.get(entry["handoff_id"])
        if not leg:
            continue
        leg["history"].append(entry)
        if event.event_type in (CONFIRM, RESOLVE):
            key = "confirmation" if event.event_type == CONFIRM else "decision"
            leg[key] = entry
            leg.update(status=entry["status"], verified_quantity=entry["verified_quantity"],
                       effective_at=entry.get("effective_at"))
        elif event.event_type == PROPOSE:
            leg["corrections"].append({**entry, "status": "PENDING"})
        elif event.event_type == DECIDE:
            proposal = next(p for p in leg["corrections"] if p["id"] == entry["proposal_id"])
            proposal.update(status="APPROVED" if entry["approved"] else "REJECTED", decision=entry)
            if entry["approved"]:
                leg["effective_at"] = proposal["handoff_at"]
    return result


def job_handoffs(db, job_id):
    return handoffs(db.scalars(select(DeliveryEvent).where(
        DeliveryEvent.delivery_job_id == job_id, DeliveryEvent.event_type.in_(TYPES)
    )).all())


def verified_products(db, order):
    """All ordered units of this product, including units split across variants, must match."""
    eligible = {}
    parcels = {so.shop_id: so for so in order.seller_orders}
    by_line = {}
    jobs = [so.delivery.job.id for so in parcels.values() if so.delivery and so.delivery.job]
    if jobs:
        evidence = handoffs(db.scalars(select(DeliveryEvent).where(
            DeliveryEvent.delivery_job_id.in_(jobs), DeliveryEvent.event_type.in_(TYPES)
        )).all())
        for leg in evidence.values():
            if leg["status"] == "VERIFIED":
                by_line.setdefault(leg["order_item_id"], []).append(leg)
    for item in order.items:
        parcel = parcels.get(item.shop_id)
        legs = by_line.get(item.id, [])
        full = (parcel is not None and item.quantity > 0
                and sum(leg["verified_quantity"] for leg in legs) == item.quantity)
        times = eligible.setdefault(item.product_id, [])
        times.append(max(leg["effective_at"] for leg in legs) if full else None)
    return {pid: max(datetime.fromisoformat(t).astimezone(timezone.utc).replace(tzinfo=None) for t in times)
            for pid, times in eligible.items() if all(times)}


def verified_product_handoff(db, order_id, product_id):
    order = db.get(Order, order_id)
    return verified_products(db, order).get(product_id) if order else None


def refresh_existing_review(db, order_id, product_id):
    if db.scalar(select(Review.id).where(Review.order_id == order_id, Review.product_id == product_id).limit(1)):
        from app.services.review_service import rebuild_product_reviews
        product = db.scalar(select(Product).where(Product.id == product_id).with_for_update())
        rebuild_product_reviews(db, product)
