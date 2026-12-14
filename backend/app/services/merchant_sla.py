"""Owner-approved merchant deadlines, snapshotted only for newly enrolled parcels.

A system/payment CONFIRMED status is not evidence of the Seller's acknowledgement.
Missing legacy enrollment never creates a deadline during reads.
"""
from datetime import timezone, timedelta
from app.services.delivery_service import delivery_window, DeliveryValidationError

POLICY = 'MERCHANT_60_60_V1'

def utc_naive(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value

def enroll(parcel):
    parcel.operations_policy = POLICY

def activate(parcel, delivery, at):
    if getattr(parcel,'operations_policy',None) != POLICY or getattr(parcel,'operations_activated_at',None):
        return
    parcel.operations_activated_at = utc_naive(at)
    parcel.confirmation_due_at = utc_naive(at) + timedelta(minutes=60)
    # Express/FAST delivery has no approved preparation lead-time policy.
    # Its elapsed delivery SLA is not a booked delivery window.
    if delivery and delivery.delivery_type in {'STANDARD','SCHEDULED'} and delivery.delivery_date and delivery.time_slot:
        try:
            starts,_ = delivery_window(delivery.delivery_date,delivery.time_slot)
        except (DeliveryValidationError,ValueError,TypeError):
            return
        parcel.preparation_due_at = utc_naive(starts) - timedelta(minutes=60)

def acknowledge(parcel, status, at, actor_id):
    if getattr(parcel,'operations_policy',None) != POLICY or not getattr(parcel,'operations_activated_at',None):
        return False
    if type(actor_id) is not int or actor_id<=0: raise ValueError("Seller acknowledgement needs an actor")
    changed=False
    if status in ('CONFIRMED','PREPARING','READY') and not parcel.seller_confirmed_at:
        parcel.seller_confirmed_at=utc_naive(at);parcel.seller_confirmed_by=actor_id;changed=True
    if status == 'READY' and not parcel.prepared_at:
        parcel.prepared_at=utc_naive(at);parcel.prepared_by=actor_id;changed=True
    return changed

def projection(parcel, at):
    if getattr(parcel,'operations_policy',None) != POLICY:
        return dict(due_at=None,due_status='UNKNOWN',deadline_kind=None,deadline_note='Đơn lịch sử chưa có mốc SLA được xác minh.')
    if not parcel.operations_activated_at:
        return dict(due_at=None,due_status='AWAITING_PAYMENT',deadline_kind=None,deadline_note='Chưa bắt đầu SLA Shop khi chưa đủ điều kiện thanh toán.')
    if parcel.status in ('READY','DELIVERING','DELIVERED','CANCELLED','FAILED'):
        return dict(due_at=None,due_status='NOT_APPLICABLE',deadline_kind=None,deadline_note=None)
    kind='CONFIRMATION' if not parcel.seller_confirmed_at else 'PREPARATION'
    deadline=parcel.confirmation_due_at if kind=='CONFIRMATION' else parcel.preparation_due_at
    return dict(due_at=deadline,due_status='UNKNOWN' if deadline is None else 'OVERDUE' if utc_naive(at)>deadline else 'WITHIN_DEADLINE',
                deadline_kind=kind,deadline_note='Chưa có chính sách chuẩn bị theo khung giao hợp lệ cho kiện này.' if deadline is None else None)
