"""Attempt history for an existing dispatch record. Old events and evidence stay addressable."""

from decimal import Decimal
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import false, select

from app.config import settings
from app.models import DriverEarning, FinancialCase, InventoryBatch, ProductVariant, SellerSettlement, Wallet, WalletTransaction
from app.services import financial_reconciliation as reconciliation
from app.services.wallet_service import total_refunded

RETRY_EVENT = "DELIVERY_RETRY_STARTED"
SCHEDULE_ACCEPTED = "INCIDENT_SCHEDULE_ACCEPTED"
ASSIGNMENT_EVENT = "DRIVER_ASSIGNED"


def attempt_marker(job):
    return max((event for event in job.events if event.event_type == RETRY_EVENT),
               key=lambda event: event.id, default=None)


def current_photo(job, photo):
    marker = attempt_marker(job)
    return marker is None or any(event.id > marker.id and event.event_type == "PHOTO_UPLOADED"
        and (event.metadata_json or {}).get("photo_id") == photo.id for event in job.events)


def current_pickup_photo(job, photo):
    if not current_photo(job, photo):
        return False
    assignment = max((event for event in job.events if event.event_type == ASSIGNMENT_EVENT),
                     key=lambda event: event.id, default=None)
    if assignment is None:
        # Older jobs have no assignment event. Preserve their timestamp boundary.
        return job.assigned_at is None or (
            photo.uploaded_at is not None and photo.uploaded_at >= job.assigned_at
        )
    driver_id = (assignment.metadata_json or {}).get("driver_id")
    if driver_id is None or driver_id != job.driver_id or photo.driver_id != driver_id:
        return False
    # The parent/job lock serializes assignment and upload. Their event IDs
    # attest that order even when host clocks differ or step backwards.
    return any(event.id > assignment.id and event.event_type == "PHOTO_UPLOADED"
               and (event.metadata_json or {}).get("photo_id") == photo.id for event in job.events)


def photo_bytes_available(photo):
    try:
        path = Path(photo.file_path).resolve()
        return (path.parent == (settings.media_root / "delivery_photos").resolve()
                and path.is_file() and path.stat().st_size == photo.file_size_bytes)
    except (OSError, RuntimeError, ValueError):
        return False


def rescheduled_express(job):
    return bool(job.delivery and job.delivery.delivery_type in {"EXPRESS", "FAST"}
                and any(event.event_type == SCHEDULE_ACCEPTED for event in job.events))


def express_outside_window(job, now):
    delivery = job.delivery
    if not delivery or delivery.delivery_type not in {"EXPRESS", "FAST"} or not delivery.sla_deadline_at:
        return False
    return now >= delivery.sla_deadline_at or bool(rescheduled_express(job) and delivery.sla_started_at
                                                  and now < delivery.sla_started_at)


def prepaid_balance(db, parcel, *, excluding=None):
    order = parcel.order
    payment = order.payment
    if (len(order.seller_orders) != 1 or not payment or payment.method not in {"PAYOS", "WALLET"}
            or payment.status != "PAID" or order.payment_status != "PAID" or not payment.paid_at
            or not payment.transaction_code or payment.amount != order.total_amount
            or payment.amount != parcel.subtotal + parcel.delivery.delivery_fee):
        raise HTTPException(409, "Cần xác minh đủ tiền của đơn trả trước một kiện")
    wallet_id = db.scalar(select(Wallet.id).where(Wallet.user_id == order.customer_id))
    if payment.method == "WALLET":
        debit = db.scalar(select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet_id, WalletTransaction.reference_id == str(order.id),
            WalletTransaction.tx_type == "PAYMENT", WalletTransaction.status == "COMPLETED"))
        if debit is None or debit.amount != payment.amount:
            raise HTTPException(409, "Bút toán trừ ví chưa khớp khoản thanh toán")
    if ((wallet_id and total_refunded(db, wallet_id, order.id)) or reconciliation.external_refunded(db, order.id)
            or any(row.id != excluding for row in reconciliation.active_cases(db, parcel.id, "REFUND"))
            or db.get(SellerSettlement, parcel.id)):
        raise HTTPException(409, "Kiện đã có hồ sơ hoàn hoặc quyết toán")
    return Decimal(payment.amount)


def check_redelivery(db, parcel, day, photo_id):
    delivery, job = parcel.delivery, parcel.delivery.job
    if parcel.status != "FAILED" or job.status != "FAILED" or delivery.provider == "GRABEXPRESS":
        raise HTTPException(409, "Chỉ giao lại kiện nội bộ đã trả về và kết thúc lần giao cũ")
    prepaid_balance(db, parcel)
    if db.scalar(select(DriverEarning.id).where(DriverEarning.delivery_job_id == job.id)):
        raise HTTPException(409, "Chuyến đã có bút toán phí giao cần đối soát")
    photo = next((item for item in job.photos if item.id == photo_id), None)
    if not photo or not current_photo(job, photo) or not any(
            event.event_type == "PHOTO_UPLOADED" and (event.metadata_json or {}).get("photo_id") == photo_id
            and event.metadata_json.get("phase") == "RETURN_TO_SHOP" for event in job.events):
        raise HTTPException(409, "Chọn ảnh bàn giao tại shop từ lần giao vừa kết thúc")
    path = Path(photo.file_path).resolve()
    if path.parent != (settings.media_root / "delivery_photos").resolve() or not path.is_file():
        raise HTTPException(409, "Không đọc được ảnh chứng từ trả hàng")
    marker = attempt_marker(job)
    if not any(event.event_type == "FAILED_DELIVERY_RETURNED" and (marker is None or event.id > marker.id)
               for event in job.events):
        raise HTTPException(409, "Thiếu nhật ký trả hàng hoàn tất")
    if not parcel.order.items:
        raise HTTPException(409, "Kiện thiếu dòng hàng để đối chiếu")
    for item in parcel.order.items:
        reservation = item.inventory_reservation
        variant = db.get(ProductVariant, item.variant_id)
        if (not variant or not isinstance(reservation, dict) or reservation.get("released")
                or reservation.get("source") not in {"VARIANT", "BATCH"}
                or reservation.get("stock_quantity") != item.quantity):
            raise HTTPException(409, "Khoản giữ của dòng hàng cần đối soát")
        if reservation["source"] == "BATCH" and sum(lot["quantity"] for lot in reservation.get("lots", [])) != item.quantity:
            raise HTTPException(409, "Số hàng theo lô giữ không khớp")
        for lot in reservation.get("lots", []):
            batch = db.get(InventoryBatch, lot["batch_id"])
            if not batch or batch.variant_id != item.variant_id or batch.status not in {"ACTIVE", "DEPLETED"} or batch.expires_at < day:
                raise HTTPException(409, "Lô đã giữ không còn phù hợp với ngày giao mới")

def pending_cancellation_clause(parcel_id):
    """Shared predicate for candidate selection and the locked decision."""
    if not reconciliation.enabled():
        return false()
    return select(FinancialCase.id).where(
        FinancialCase.parcel_id == parcel_id, FinancialCase.status == "PENDING",
        FinancialCase.kind == "REFUND",
        FinancialCase.details["cancel_unfulfilled"].as_boolean().is_(True),
    ).exists()


def pending_cancellation(db, job):
    return bool(job.delivery and reconciliation.enabled()
                and db.scalar(select(pending_cancellation_clause(job.delivery.seller_order_id))))


def can_cancel_prepaid(parcel, *, allow_partial=False):
    delivery = parcel.delivery
    job = delivery.job if delivery else None
    return bool(job and job.status in {"CREATED", "SEARCHING_DRIVER", "EXPIRED"} and not job.driver_id
                and not job.picked_up_at and delivery.provider != "GRABEXPRESS"
                and parcel.status in {"CONFIRMED", "PREPARING", "READY", "READY_FOR_PICKUP", "EXPIRED"}
                and parcel.order.payment and parcel.order.payment.method in {"PAYOS", "WALLET"}
                and (parcel.order.payment.status == "PAID" or
                     (allow_partial and parcel.order.payment.status == "PARTIALLY_REFUNDED")))


def validate_prepaid_cancellation(db, parcel, excluding, *, allow_partial=False):
    from app.models import DeliveryJob

    job = parcel.delivery.job if parcel.delivery else None
    if job:
        db.scalar(select(DeliveryJob).where(DeliveryJob.id == job.id).with_for_update()
                  .execution_options(populate_existing=True))
    if not can_cancel_prepaid(parcel,allow_partial=allow_partial):
        raise HTTPException(409, "Chỉ hủy trả trước khi kiện chưa phân công và chưa lấy hàng")
    if not allow_partial:
        return prepaid_balance(db, parcel, excluding=excluding)
    return None
