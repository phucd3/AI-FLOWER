"""Commercial dispatch cutoff. Persist stops as delivery history and reuse parcel accounting."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import and_, or_, select

from app.config import settings
from app.models import (
    Delivery, DeliveryEvent, DeliveryJob, DriverProfile, FinancialCase, Order, Payment,
    SellerOrder, SellerSettlement, Wallet, WalletTransaction,
)

REASON = "NO_DRIVER_AVAILABLE"
POLICY_MARKER = "no_driver_policy"
STANDARD = {"STANDARD", "SCHEDULED"}
EXPRESS = {"EXPRESS", "FAST"}
WAITING = {"CREATED", "SEARCHING_DRIVER", "DRIVER_ASSIGNED"}
OPEN_PARCELS = {"PENDING", "CONFIRMED", "PREPARING", "READY", "READY_FOR_PICKUP"}


def utc_naive(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def active_from():
    start = settings.commercial_no_driver_from
    return utc_naive(start) if settings.commercial_live and not settings.recovery_mode and not settings.demo_read_only and start else None


def enrolled(order):
    start = active_from()
    return bool(start and order.created_at and utc_naive(order.created_at) >= start)


def policy_window(delivery):
    if (active_from() is None or delivery is None or delivery.provider == "GRABEXPRESS" or not delivery.sla_deadline_at
            or not delivery.seller_order or not enrolled(delivery.seller_order.order)):
        return None
    job = getattr(delivery, "job", None)
    if job and not any(event.event_type == "CREATED" and (event.metadata_json or {}).get(POLICY_MARKER) is True
                       for event in job.events):
        return None
    deadline = utc_naive(delivery.sla_deadline_at)
    if delivery.sla_started_at and utc_naive(delivery.sla_started_at) >= deadline:
        return None
    if delivery.delivery_type in STANDARD:
        warning = settings.no_driver_standard_warning_minutes
        cutoff = settings.no_driver_standard_cutoff_minutes
    elif delivery.delivery_type in EXPRESS:
        warning = settings.no_driver_express_warning_minutes
        cutoff = settings.no_driver_express_cutoff_minutes
    else:
        return None
    return deadline - timedelta(minutes=warning), deadline - timedelta(minutes=cutoff), deadline


def cutoff_reached(delivery, now=None):
    window = policy_window(delivery)
    return bool(window and utc_naive(now or now_utc()) >= window[1])


def stopped_event(job):
    if job is None or job.status not in {"EXPIRED", "CANCELLED"}:
        return None
    return next((event for event in reversed(job.events) if event.event_type == REASON), None)


def waiting(job):
    return job is None or (job.status in WAITING and not job.accepted_at and not job.picked_up_at)


def dispatch_closed(delivery, now=None):
    if not settings.commercial_live or not delivery:
        return False
    job = getattr(delivery, "job", None)
    return bool(stopped_event(job) or (waiting(job) and cutoff_reached(delivery, now)))


def projected_state(delivery):
    if not settings.commercial_live:
        return None
    job = delivery.job
    event = stopped_event(job)
    if event:
        outcome = (event.metadata_json or {}).get("outcome")
        if outcome == "REVIEW" and delivery.seller_order.status == "CANCELLED":
            refunded = any(item.event_type == "ADMIN_PREPAID_CANCELLED" for item in job.events)
            outcome = "REFUNDED" if refunded else "CANCELLED"
        return {
            "reason_code": REASON, "state": outcome, "reason": (event.metadata_json or {}).get("reason"),
        }
    window = policy_window(delivery)
    if (window and waiting(job) and delivery.seller_order.status in OPEN_PARCELS
            and now_utc() >= window[0]):
        return {"reason_code": REASON, "state": "WARNING", "cutoff_at": window[1].replace(tzinfo=timezone.utc).isoformat()}
    return None


def lock_order_for_job(db, job_id):
    return db.scalar(
        select(Order.id).join(SellerOrder, SellerOrder.order_id == Order.id)
        .join(Delivery, Delivery.seller_order_id == SellerOrder.id)
        .join(DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
        .where(DeliveryJob.id == job_id).with_for_update(of=Order)
    )


def _payment_review(db, parcel, job):
    from app.services import cod_service as cod

    order = parcel.order
    payment = order.payment
    if db.get(SellerSettlement, parcel.id):
        return "SETTLEMENT_REVIEW"
    refund_statuses = set(db.scalars(select(FinancialCase.status).where(
        FinancialCase.parcel_id == parcel.id, FinancialCase.kind == "REFUND",
        FinancialCase.status.in_({"PENDING", "APPLIED"}),
    )))
    if "PENDING" in refund_statuses:
        return "REFUND_EXISTS"
    if "APPLIED" in refund_statuses:
        return "REFUND_HISTORY_REVIEW"
    if payment.method == "COD":
        kinds = {"COD_DRIVER_ADVANCE", "COD_SELLER_ADVANCE_RECEIPT", "COD_COLLECTION_REPORTED"}
        reported = any(event.event_type in kinds and (event.metadata_json or {}).get("outcome") != "NOT_COLLECTED"
                       for event in job.events)
        if reported or payment.status not in {"PENDING", "UNPAID", "PARTIALLY_PAID"}:
            return "COD_REVIEW"
        if payment.status == "PARTIALLY_PAID":
            try:
                if cod.confirmed_collections(db, order.id).get(parcel.id, Decimal("0")):
                    return "COD_REVIEW"
            except HTTPException:
                return "COD_REVIEW"
        return None
    if payment.method == "WALLET":
        debit = db.scalar(select(WalletTransaction.id).join(Wallet).where(
            Wallet.user_id == order.customer_id, WalletTransaction.reference_id == str(order.id),
            WalletTransaction.status == "COMPLETED", WalletTransaction.tx_type == "PAYMENT",
            WalletTransaction.amount == payment.amount,
        ).limit(1))
        return None if debit and payment.status in {"PAID", "PARTIALLY_REFUNDED"} else "WALLET_REVIEW"
    if payment.method == "PAYOS":
        return "PAYOS_REFUND" if payment.status == "PAID" and order.payment_status == "PAID" else "PAYOS_CAPTURE_REVIEW"
    return "PAYMENT_REVIEW"


def _open_incident(db, job, reason):
    kind = "COD_ADVANCE" if reason == "COD_REVIEW" else "CANCEL_REFUND"
    if reason == "REFUND_EXISTS":
        # The existing pending finance case remains the authority for any movement.
        return
    if reason not in {"COD_REVIEW", "PAYOS_REFUND", "PAYOS_CAPTURE_REVIEW"}:
        kind = "REPORT"
    rejected = {event.metadata_json.get("request_id") for event in job.events
                if event.event_type == "INCIDENT_REQUEST_REVIEWED"
                and (event.metadata_json or {}).get("decision") == "REJECTED"}
    if any(event.event_type == "INCIDENT_REQUEST" and (event.metadata_json or {}).get("kind") == kind
           and event.id not in rejected for event in job.events):
        return
    db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id, event_type="INCIDENT_REQUEST",
                         from_status=job.status, to_status=job.status, actor_user_id=None,
                         metadata_json={"kind": kind, "reason": REASON, "source": "SYSTEM",
                                        "review_reason": reason}))


def _stop_locked(db, delivery, job):
    from app.api.routes import _cancel_parcel
    from app.services.driver_service import ACTIVE_JOB_STATUSES, record_transition
    from app.services.inventory_service import InventoryReservationError

    parcel = delivery.seller_order
    if (parcel.status not in OPEN_PARCELS or delivery.status in {"PICKED_UP", "DELIVERING", "RETURN_PENDING", "DELIVERED", "FAILED", "CANCELLED"}
            or not waiting(job) or not cutoff_reached(delivery)):
        return False
    if not parcel.order.payment or stopped_event(job):
        return False
    if job.driver_id:
        driver = db.scalar(select(DriverProfile).where(DriverProfile.id == job.driver_id)
                           .with_for_update().execution_options(populate_existing=True))
    else:
        driver = None
    # Recheck after any lock wait and keep the original offer in the event log.
    if not cutoff_reached(delivery) or job.status not in WAITING:
        return False
    prior_driver_id = job.driver_id
    if driver and driver.status == "BUSY" and not db.scalar(select(DeliveryJob.id).where(
        DeliveryJob.driver_id == driver.id, DeliveryJob.id != job.id,
        DeliveryJob.status.in_(ACTIVE_JOB_STATUSES),
    ).limit(1)):
        driver.status = "AVAILABLE"
    if prior_driver_id:
        job.driver_id = None
        # Relationship may have been eagerly loaded by a caller.
        job.driver = None
        delivery.driver_name = delivery.driver_phone = None
    job.assigned_at = job.route_eta_at = job.route_eta_minutes = None

    reason = _payment_review(db, parcel, job)
    if reason is None:
        try:
            with db.begin_nested():
                _cancel_parcel(db, parcel.order, parcel, None, "CANCELLED", reason=REASON)
        except InventoryReservationError:
            reason = "CANCELLATION_REVIEW"
        except HTTPException as error:
            if error.status_code != 409:
                raise
            reason = "CANCELLATION_REVIEW"
        else:
            db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type=REASON,
                                 from_status="CANCELLED", to_status="CANCELLED",
                                 metadata_json={"outcome": "REFUNDED" if parcel.order.payment.method == "WALLET" else "CANCELLED",
                                                "previous_driver_id": prior_driver_id}))
            return True
    record_transition(db, job, "EXPIRED", None, event_type=REASON,
                      metadata={"outcome": "REVIEW", "reason": reason, "previous_driver_id": prior_driver_id})
    delivery.status = "EXPIRED"
    _open_incident(db, job, reason)
    return True


def stop_due_jobs(db, on_commit, *, limit=50):
    from app.commercial_cod import guarded
    if guarded():
        return 0
    from app.services.driver_service import ensure_delivery_job

    start = active_from()
    if start is None:
        return 0
    now = now_utc()
    candidates = db.execute(
        select(Delivery.id, Order.id).select_from(Delivery)
        .join(SellerOrder, SellerOrder.id == Delivery.seller_order_id)
        .join(Order, Order.id == SellerOrder.order_id).join(Payment, Payment.order_id == Order.id)
        .outerjoin(DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
        .where(Order.created_at >= start, SellerOrder.status.in_(OPEN_PARCELS),
               or_(Delivery.provider != "GRABEXPRESS", Delivery.provider.is_(None)),
               Delivery.status.not_in({"PICKED_UP", "DELIVERING", "RETURN_PENDING", "DELIVERED", "FAILED", "CANCELLED"}),
               or_(and_(DeliveryJob.status.in_(WAITING), DeliveryJob.accepted_at.is_(None),
                        DeliveryJob.picked_up_at.is_(None),
                        DeliveryJob.events.any(and_(DeliveryEvent.event_type == "CREATED",
                            DeliveryEvent.metadata_json[POLICY_MARKER].as_boolean().is_(True)))),
                   and_(DeliveryJob.id.is_(None), Payment.method == "PAYOS", Payment.status == "PENDING")),
               or_(and_(Delivery.delivery_type.in_(STANDARD),
                        Delivery.sla_deadline_at <= now + timedelta(minutes=settings.no_driver_standard_cutoff_minutes)),
                   and_(Delivery.delivery_type.in_(EXPRESS),
                        Delivery.sla_deadline_at <= now + timedelta(minutes=settings.no_driver_express_cutoff_minutes))),
               or_(Delivery.sla_started_at.is_(None), Delivery.sla_started_at < Delivery.sla_deadline_at))
        .order_by(Delivery.sla_deadline_at, Delivery.id).limit(limit)
    ).all()
    db.rollback()
    stopped = 0
    for delivery_id, order_id in candidates:
        order = db.scalar(select(Order).where(Order.id == order_id).with_for_update(skip_locked=True))
        if order is None:
            db.rollback()
            continue
        delivery = db.get(Delivery, delivery_id, populate_existing=True)
        if delivery is None or not cutoff_reached(delivery) or delivery.seller_order.status not in OPEN_PARCELS:
            db.rollback()
            continue
        job = db.scalar(select(DeliveryJob).where(DeliveryJob.delivery_id == delivery_id)
                        .with_for_update().execution_options(populate_existing=True))
        if job is None:
            if not order.payment or order.payment.method != "PAYOS" or order.payment.status != "PENDING":
                db.rollback()
                continue
            job = ensure_delivery_job(db, delivery, enroll_cutoff=True)
            db.flush()
        if not _stop_locked(db, delivery, job):
            db.rollback()
            continue
        db.commit()
        stopped += 1
        on_commit(job)
    return stopped
