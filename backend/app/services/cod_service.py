"""Cash handoffs for one parcel. Driver advances never count as buyer receipts."""
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.models import Delivery, DeliveryEvent, DeliveryJob, SellerOrder

DRIVER_ADVANCE = "COD_DRIVER_ADVANCE"
SELLER_RECEIPT = "COD_SELLER_ADVANCE_RECEIPT"
COLLECTION = "COD_COLLECTION_REPORTED"
REVIEW = "COD_COLLECTION_REVIEWED"
RETURN_PAID = "COD_ADVANCE_RETURN_PAID"
RETURN_RECEIVED = "COD_ADVANCE_RETURN_RECEIVED"
ADMIN_RETURN_VERIFIED = "COD_ADMIN_ADVANCE_REIMBURSED"
REPORT_TYPES = (DRIVER_ADVANCE, SELLER_RECEIPT, COLLECTION)


def open_cash_handoff(job):
    """Any positive advance/receipt still awaiting settlement prevents ordinary cancellation."""
    if job is None or any(e.event_type in (RETURN_RECEIVED, ADMIN_RETURN_VERIFIED) for e in job.events):
        return False
    # A rejected proof can require resubmission. Rejection alone is not proof
    # that cash already advanced has been returned to the driver.
    return any(e.event_type in (DRIVER_ADVANCE, SELLER_RECEIPT)
               and (e.metadata_json or {}).get("outcome") == "COLLECTED"
               and Decimal(str((e.metadata_json or {}).get("amount", 0))) > 0 for e in job.events)


def collection_amount(info):
    try:
        amount = Decimal(str(info["amount"]))
        if (amount.is_finite() and 0 < amount <= Decimal("9999999999.99")
                and amount == amount.quantize(Decimal("0.01"))):
            return amount
    except (KeyError, InvalidOperation):
        pass
    raise HTTPException(409, "Cần đối soát số tiền thu của chứng từ")


def confirmed_collections(db, order_id):
    events = db.execute(select(DeliveryEvent, SellerOrder.id).join(DeliveryJob, DeliveryEvent.delivery_job_id == DeliveryJob.id)
                        .join(Delivery, DeliveryJob.delivery_id == Delivery.id)
                        .join(SellerOrder, Delivery.seller_order_id == SellerOrder.id)
                        .where(SellerOrder.order_id == order_id,
                               DeliveryEvent.event_type.in_((COLLECTION, REVIEW)))).all()
    approved = {(e.delivery_job_id, str((e.metadata_json or {}).get("report_event_id"))) for e, _ in events
                if e.event_type == REVIEW and (e.metadata_json or {}).get("approved") is True}
    amounts = {}
    for event, parcel_id in events:
        info = event.metadata_json or {}
        if (event.event_type == COLLECTION and (event.delivery_job_id, str(event.id)) in approved
                and info.get("outcome") == "COLLECTED"):
            if str(info.get("seller_order_id")) != str(parcel_id):
                raise HTTPException(409, "Cần đối soát kiện hàng của chứng từ")
            amounts[parcel_id] = amounts.get(parcel_id, Decimal("0")) + collection_amount(info)
    return amounts


def payable_amount(order):
    cancelled = sum((parcel.subtotal + (parcel.delivery.delivery_fee if parcel.delivery else 0)
                     for parcel in order.seller_orders if parcel.status == "CANCELLED"), Decimal("0"))
    return Decimal(order.payment.amount) - cancelled


def update_payment(order, collected, payable):
    """Apply verified customer cash to the amount due for the remaining parcels."""
    payment = order.payment
    if payment.status in {"REFUNDED", "PARTIALLY_REFUNDED"}:
        # A later receipt on a sibling does not reverse a prior refund.
        return
    if collected:
        payment.status = "PAID" if collected == payable else "PARTIALLY_PAID"
        payment.paid_at = (payment.paid_at or datetime.now(timezone.utc).replace(tzinfo=None)) if payment.status == "PAID" else None
        if payment.status == "PAID" and not payment.transaction_code:
            payment.transaction_code = f"COD-{uuid4().hex[:12].upper()}"
        order.payment_status = payment.status


def report_kind(event):
    if event.event_type == DRIVER_ADVANCE:
        return "DRIVER_ADVANCE"
    if event.event_type == SELLER_RECEIPT:
        return "SELLER_ADVANCE_RECEIPT"
    return (event.metadata_json or {}).get("kind", "LEGACY_COLLECTION")


def report_state(events, event_type):
    report = max((e for e in events if e.event_type == event_type), key=lambda e: e.id, default=None)
    if report is None:
        return None
    review = next((e for e in events if e.event_type == REVIEW
                   and (e.metadata_json or {}).get("report_event_id") == report.id), None)
    if review is None:
        return "PENDING"
    return "APPROVED" if review.metadata_json.get("approved") else "REJECTED"


def matched_full_advance(job, goods):
    """Latest proofs of the same current-attempt cash handoff, never two receipts."""
    from app.services.delivery_attempts import attempt_marker
    marker = attempt_marker(job)
    if goods <= 0:
        return False
    for kind in (DRIVER_ADVANCE, SELLER_RECEIPT):
        report = max((event for event in job.events if event.event_type == kind
                      and (marker is None or event.id > marker.id)),
                     key=lambda event: event.id, default=None)
        if report is None:
            return False
        info = report.metadata_json or {}
        review = max((event for event in job.events if event.event_type == REVIEW
                      and (event.metadata_json or {}).get('report_event_id') == report.id),
                     key=lambda event: event.id, default=None)
        try:
            amount = collection_amount(info)
        except HTTPException:
            return False
        if (info.get('outcome') != 'COLLECTED' or amount != goods
                or not review or (review.metadata_json or {}).get('approved') is not True):
            return False
    return True


def job_cod(job):
    delivery = job.delivery
    parcel = delivery.seller_order if delivery else None
    payment = parcel.order.payment if parcel and parcel.order else None
    if not payment or payment.method != "COD":
        return None
    goods = Decimal(parcel.subtotal or 0)
    fee = Decimal(delivery.delivery_fee or 0)
    advance = report_state(job.events, DRIVER_ADVANCE)
    collection = report_state(job.events, COLLECTION)
    returned = next((e for e in job.events if e.event_type == RETURN_PAID), None)
    confirmed = any(e.event_type in (RETURN_RECEIVED, ADMIN_RETURN_VERIFIED) for e in job.events)
    admin_paid = any(e.event_type == ADMIN_RETURN_VERIFIED for e in job.events)
    admin_review = max((e for e in job.events if e.event_type == "COD_FAILED_ADVANCE_UPDATED"),
                       key=lambda e: e.id, default=None)
    admin_managed = bool(admin_review and admin_review.metadata_json.get("action") != "REJECT")
    # The two parties can describe the same advance. Never add the two amounts.
    advance_amount = max((Decimal(str((e.metadata_json or {}).get("amount", 0))) for e in job.events
                          if e.event_type in (DRIVER_ADVANCE, SELLER_RECEIPT)), default=Decimal("0"))
    return_amount = Decimal(str(returned.metadata_json["amount"])) if returned else advance_amount
    at_shop = job.status == "ARRIVED_AT_SHOP" or (
        job.status in {"RETURN_PENDING", "FAILED"} and any(
            e.event_type == "PHOTO_UPLOADED" and (e.metadata_json or {}).get("phase") == "RETURN_TO_SHOP"
            for e in job.events))
    return {"goods_amount": str(goods), "delivery_fee": str(fee), "total": str(goods + fee),
            "advance_state": advance, "collection_state": collection, "advance_amount": str(advance_amount),
            "return_reported": returned is not None, "return_confirmed": confirmed,
            "return_amount": str(return_amount), "return_due": at_shop and return_amount > 0 and not confirmed,
            "admin_return_managed": admin_managed, "admin_return_paid": admin_paid,
            "advance_reported": advance in {"PENDING", "APPROVED"} and returned is None,
            "collection_reported": collection in {"PENDING", "APPROVED"}}
