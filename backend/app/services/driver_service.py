from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from math import ceil

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app import commercial_cod
from app.models import (Delivery, DeliveryEvent, DeliveryJob, DeliveryPhoto, DispatchRouteClaim,
                        DriverEarning, DriverProfile,
                        Order, SellerOrder, Shop, User, MIN_DELIVERY_PHOTOS)
from app.services.location_service import calculate_distance_km, estimate_eta
from app.services.driver_wallet import credit_prepaid_delivery
from app.services.dispatch_service import dispatch_score
from app.services import commercial_money, dispatch_cutoff
from app.services.delivery_job_status import ROUTING_REVIEW, TERMINAL_JOB_STATUSES
from app.services.delivery_service import DELIVERY_SLA, delivery_sla_window
from app.services.seller_pickup import for_delivery, pickup_coordinates
from app.services.routing_location_service import (
    approval_revision, created_routing_proof, is_payos_delivery, legacy_attestation,
    original_pickup_revision, verified_payos_route,
)
from app.services.order_state_service import aggregate_order_status
from app.services.delivery_attempts import current_photo, current_pickup_photo, express_outside_window, pending_cancellation, pending_cancellation_clause, photo_bytes_available, rescheduled_express
from app.services.road_distance_service import MotorcycleRouteProvider, get_road_distance_km, RoadDistanceError, RoadDistanceProvider

ACTIVE_JOB_STATUSES = {
    "DRIVER_ASSIGNED", "DRIVER_ACCEPTED", "DRIVER_TO_SHOP", "ARRIVED_AT_SHOP",
    "PICKED_UP", "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER", "RETURN_PENDING",
}
ASSIGNMENT_TIMEOUT = timedelta(minutes=2)
OTP_TTL = timedelta(hours=24)
MAX_OTP_ATTEMPTS = 5
STANDARD_MAX_PARCELS = 3
STANDARD_ROUTE_BUFFER_MINUTES = 15
ROUTE_PLAN_TTL = timedelta(minutes=1)
ROUTE_RETRY_INTERVAL = timedelta(minutes=1)


def _utcnow() -> datetime:
    # Database timestamps are currently naive UTC throughout this backend.
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _lock_driver(db: Session, driver: DriverProfile) -> DriverProfile:
    return db.scalar(select(DriverProfile).where(DriverProfile.id == driver.id)
                     .with_for_update().execution_options(populate_existing=True)) or driver

TRANSITIONS = {
    "CREATED": {"SEARCHING_DRIVER", "CANCELLED", "EXPIRED"},
    "SEARCHING_DRIVER": {"DRIVER_ASSIGNED", "CANCELLED", "EXPIRED"},
    "DRIVER_ASSIGNED": {"DRIVER_ACCEPTED", "SEARCHING_DRIVER", "CANCELLED", "EXPIRED"},
    "DRIVER_ACCEPTED": {"DRIVER_TO_SHOP", "SEARCHING_DRIVER", "CANCELLED"},
    "DRIVER_TO_SHOP": {"ARRIVED_AT_SHOP", "CANCELLED"},
    "ARRIVED_AT_SHOP": {"PICKED_UP", "CANCELLED"},
    "PICKED_UP": {"DRIVER_TO_CUSTOMER"},
    "DRIVER_TO_CUSTOMER": {"ARRIVED_AT_CUSTOMER"},
    "ARRIVED_AT_CUSTOMER": {"DELIVERED", "RETURN_PENDING"},
    "RETURN_PENDING": {"FAILED"},
    "DELIVERED": set(), "CANCELLED": set(), "FAILED": set(), "EXPIRED": set(),
}


class DriverWorkflowError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 409):
        self.code = code
        self.message = message
        self.status_code = status_code


def record_transition(db: Session, job: DeliveryJob, target: str, actor_user_id: int | None,
                      event_type: str | None = None, metadata: dict | None = None) -> DeliveryEvent:
    commercial_cod.require_fulfillment_resource(db, 'job', job.id)
    source = job.status
    from app.services import limited_payos

    review_return = (limited_payos.review_return_only.get() and event_type == 'PAYOS_REVIEW_RETURN_STARTED'
                     and source == 'DRIVER_TO_CUSTOMER' and target == 'RETURN_PENDING')
    if target not in TRANSITIONS.get(source, set()) and not review_return:
        raise DriverWorkflowError("INVALID_TRANSITION", f"Cannot transition delivery job from {source} to {target}")
    # Assignment alone cannot stop an issued offer or an Admin override.
    if (settings.commercial_live and target in ((ACTIVE_JOB_STATUSES - {"RETURN_PENDING"}) | {"DELIVERED"})
            and pending_cancellation(db, job)):
        raise DriverWorkflowError("PENDING_CANCELLATION", "Kiện đang chờ hủy và đối soát hoàn tiền; không thể tiếp tục giao.")
    job.status = target
    job.updated_at = _utcnow()
    event = DeliveryEvent(
        delivery_id=job.delivery_id, delivery_job_id=job.id,
        event_type=event_type or target, from_status=source, to_status=target,
        actor_user_id=actor_user_id, metadata_json=metadata or {},
    )
    db.add(event)
    return event


def _otp_for(job: DeliveryJob, secret: str | None = None) -> str:
    assert job.otp_expires_at is not None
    # Preserve the historical naive-datetime conversion until the deployment
    # timezone used for existing OTPs has been confirmed.
    expires = int(job.otp_expires_at.timestamp())
    message = f"delivery-otp:{job.id}:{expires}".encode()
    key = secret if secret is not None else settings.delivery_otp_secret.get_secret_value()
    digest = hmac.new(key.encode(), message, hashlib.sha256).digest()
    return f"{int.from_bytes(digest[:4], 'big') % 1_000_000:06d}"


def _matching_delivery_otp(job: DeliveryJob) -> str:
    if not job.otp_hash:
        raise DriverWorkflowError("OTP_NOT_READY", "Delivery OTP is not available", 409)
    secrets_to_try = (
        settings.delivery_otp_secret.get_secret_value(),
        settings.delivery_otp_legacy_secret.get_secret_value(),
    )
    for secret in secrets_to_try:
        code = _otp_for(job, secret)
        candidate_hash = hashlib.sha256(code.encode()).hexdigest()
        if hmac.compare_digest(candidate_hash, job.otp_hash):
            return code
    raise DriverWorkflowError("OTP_KEY_MISMATCH", "Delivery OTP is unavailable", 409)


def _set_delivery_otp(job: DeliveryJob, ttl: timedelta = OTP_TTL) -> None:
    job.otp_expires_at = _utcnow() + ttl
    code = _otp_for(job)
    job.otp_hash = hashlib.sha256(code.encode()).hexdigest()
    job.otp_attempts = 0


def ensure_delivery_job(db: Session, delivery: Delivery, actor_user_id: int | None = None,
                        *, pickup_revision: str | None = None, destination_revision: str | None = None,
                        routing_address_id: int | None = None, enroll_cutoff: bool = False) -> DeliveryJob:
    if delivery.delivery_type=='EXTERNAL' or delivery.seller_order and delivery.seller_order.fulfillment_method=='EXTERNAL':
        from fastapi import HTTPException
        raise HTTPException(409,'Kiện qua hãng không được tạo nhiệm vụ Driver nội bộ.')
    job = db.scalar(select(DeliveryJob).where(DeliveryJob.delivery_id == delivery.id).with_for_update())
    if job:
        return job
    job = DeliveryJob(delivery_id=delivery.id, status="CREATED")
    db.add(job)
    db.flush()
    proof = {"source": "checkout", "pickup_revision": pickup_revision, "destination_revision": destination_revision,
             "sla_started_at": delivery.sla_started_at.isoformat() if delivery.sla_started_at else None,
             "sla_deadline_at": delivery.sla_deadline_at.isoformat() if delivery.sla_deadline_at else None}
    if enroll_cutoff:
        proof[dispatch_cutoff.POLICY_MARKER] = True
    if routing_address_id is not None:
        proof.update(address_id=routing_address_id, shop_id=delivery.shop_id)
    db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type="CREATED",
                         from_status=None, to_status="CREATED", actor_user_id=actor_user_id,
                         metadata_json=proof))
    return job


def _distance_km(driver: DriverProfile, pickup_coordinates) -> float | None:
    lat, lng = driver.current_lat, driver.current_lng
    shop_lat, shop_lng = pickup_coordinates
    if None in (lat, lng, shop_lat, shop_lng):
        return None
    return calculate_distance_km(float(lat), float(lng), float(shop_lat), float(shop_lng))


def standard_sla_window(delivery: Delivery) -> tuple[datetime | None, datetime | None]:
    starts, ends = delivery.sla_started_at, delivery.sla_deadline_at
    if delivery.delivery_type not in {"STANDARD", "SCHEDULED"}:
        return starts, ends
    order = delivery.seller_order.order if delivery.seller_order else None
    confirmed = order.confirmed_at if order else None
    if not confirmed:
        return starts, ends
    # Repair the original confirmation-based clock for open scheduled deliveries.
    # Keep an explicitly set window and all closed job history intact.
    old_clock = (starts, ends) == (confirmed, confirmed + DELIVERY_SLA)
    open_delivery = delivery.status not in {"DELIVERED", "FAILED", "CANCELLED", "EXPIRED", "RETURN_PENDING"}
    if starts is None or (settings.commercial_live and old_clock and open_delivery):
        return delivery_sla_window(
            confirmed, delivery.delivery_type, commercial_live=settings.commercial_live,
            delivery_date=getattr(delivery, "delivery_date", None), time_slot=getattr(delivery, "time_slot", None),
        )
    return starts, ends


def _ensure_standard_sla(delivery: Delivery) -> bool:
    delivery.sla_started_at, delivery.sla_deadline_at = standard_sla_window(delivery)
    return delivery.sla_deadline_at is not None


def _travel_minutes(origin, destination, provider: RoadDistanceProvider, departure=None) -> int:
    if isinstance(provider, MotorcycleRouteProvider):
        if origin == destination:
            return 0
        return ceil(provider.route(*origin, *destination, departure_at=departure).duration_seconds / 60)
    distance = get_road_distance_km(*origin, *destination, provider=provider)
    return estimate_eta(float(distance), settings.delivery_average_speed_kmh).travel_minutes


def _route_minutes(driver: DriverProfile, jobs: list[DeliveryJob], now: datetime,
                   road_provider: RoadDistanceProvider | None) -> dict[int, int] | None:
    """Conservative full-route ETA from directed road legs; unavailable data fails closed."""
    legs = _route_legs(driver, jobs)
    return _estimate_legs(legs, now, road_provider) if legs is not None else None


def _route_legs(driver, jobs):
    if driver.current_lat is None or driver.current_lng is None:
        return None
    origin = (Decimal(str(driver.current_lat)), Decimal(str(driver.current_lng)))
    stops = []
    for job in jobs:
        delivery = job.delivery
        if not delivery or not delivery.shop or delivery.recipient_latitude is None or delivery.recipient_longitude is None:
            return None
        pickup = None
        if job.status not in {"PICKED_UP", "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER", "RETURN_PENDING"}:
            lat, lon = pickup_coordinates(delivery)
            if lat is None or lon is None:
                return None
            pickup = (Decimal(str(lat)), Decimal(str(lon)))
        destination = (Decimal(str(delivery.recipient_latitude)), Decimal(str(delivery.recipient_longitude)))
        phase = "WAITING" if job.status in {"CREATED", "SEARCHING_DRIVER"} else job.status
        stops.append((job.id, phase, pickup, destination))
    return origin, tuple(stops)


def _estimate_legs(legs, now, road_provider):
    cursor, stops = legs
    if not road_provider or not stops:
        return None
    elapsed = 0
    arrivals: dict[int, int] = {}
    try:
        for job_id, _, pickup, destination in stops:
            if pickup is not None:
                elapsed += _travel_minutes(cursor, pickup, road_provider, now + timedelta(minutes=elapsed)) + settings.delivery_preparation_minutes
                cursor = pickup
            elapsed += _travel_minutes(cursor, destination, road_provider, now + timedelta(minutes=elapsed))
            arrivals[job_id] = elapsed
            cursor = destination
    except (RoadDistanceError, ValueError):
        return None
    return arrivals


def plan_standard_route(db: Session, driver: DriverProfile, candidate: DeliveryJob, now: datetime,
                        road_provider: RoadDistanceProvider | None = None) -> dict[int, int] | None:
    active = db.scalars(select(DeliveryJob).options(joinedload(DeliveryJob.delivery).joinedload(Delivery.shop),
                                                       joinedload(DeliveryJob.delivery).joinedload(Delivery.seller_order).joinedload(SellerOrder.order))
                        .where(DeliveryJob.driver_id == driver.id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES))
                        .order_by(DeliveryJob.id)).all()
    if candidate.id not in {row.id for row in active}:
        active.append(candidate)
    if len(active) > STANDARD_MAX_PARCELS or any(row.status == "RETURN_PENDING" for row in active):
        return None
    # Route in earliest-deadline order so looser deadlines cannot make an earlier promise late.
    for row in active:
        if not row.delivery:
            return None
        if row.delivery.delivery_type in {"STANDARD", "SCHEDULED"} and not _ensure_standard_sla(row.delivery):
            return None
    active.sort(key=lambda row: (row.delivery.sla_deadline_at or datetime.max, row.id))
    if isinstance(road_provider, MotorcycleRouteProvider):
        if not all(dispatch_pickup_verified(db, row, row.delivery)
                   for row in sorted(active, key=lambda row: (row.delivery.shop_id, row.id))):
            return None
    etas = _route_minutes(driver, active, now, road_provider)
    if etas is None:
        return None
    for row in active:
        if row.delivery.delivery_type not in {"STANDARD", "SCHEDULED"}:
            continue
        completion = now + timedelta(minutes=etas[row.id] + STANDARD_ROUTE_BUFFER_MINUTES)
        if completion > row.delivery.sla_deadline_at:
            return None
    return etas


def dispatch_pickup_verified(db, job, delivery, *, lock=True):
    if job.status in {"PICKED_UP", "DRIVER_TO_CUSTOMER", "ARRIVED_AT_CUSTOMER"}:
        return True
    if not delivery or job.picked_up_at:
        return False
    if is_payos_delivery(delivery):
        if delivery.status == ROUTING_REVIEW or delivery.seller_order.order.payment.status != "PAID":
            return False
        attestation = legacy_attestation(db, job.id)
        proof = attestation.metadata_json if attestation else created_routing_proof(db, job.id)
        return verified_payos_route(db, delivery, proof, lock=lock)
    shop_query = select(Shop).where(Shop.id == delivery.shop_id).execution_options(populate_existing=True)
    shop = db.scalar(shop_query.with_for_update(read=True) if lock else shop_query)
    revision = approval_revision(db, "shop", shop, lock=lock)
    from app.models import RoutingLocationApproval

    pinned = for_delivery(delivery, db)
    original = original_pickup_revision(db, job.id)
    if pinned:
        approval = db.get(RoutingLocationApproval, ("shop", delivery.shop_id), populate_existing=True)
        return bool(approval and not approval.review_required and original == pinned["revision"])
    if not revision:
        return False
    if original:
        return original == revision
    evidence = legacy_attestation(db, job.id)
    proof = evidence.metadata_json if evidence else {}
    return bool(proof.get("destination_revision") and proof.get("pickup_revision") == revision)


@dataclass(frozen=True)
class PreparedDispatch:
    driver_id: int
    legs: tuple
    deadlines: tuple
    calculated_at: datetime
    etas: dict[int, int]


def _live_dispatch_inputs(db, job, driver, *, lock=False):
    active = db.scalars(select(DeliveryJob).options(
        joinedload(DeliveryJob.delivery).joinedload(Delivery.shop),
        joinedload(DeliveryJob.delivery).joinedload(Delivery.seller_order).joinedload(SellerOrder.order),
    ).where(DeliveryJob.driver_id == driver.id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES))).all()
    if db.info.get('payos_pilot_fulfillment_order_id') is not None and active:
        return None  # A paid pilot cannot update the route of another delivery.
    if (len(active) >= STANDARD_MAX_PARCELS or driver.status not in {"AVAILABLE", "BUSY"}
            or not job.delivery or job.delivery.provider == "GRABEXPRESS" or any(not row.delivery for row in active)):
        return None
    jobs = [job, *active]
    if not any(row.delivery.delivery_type in {"STANDARD", "SCHEDULED"} for row in jobs):
        jobs = [job]
    deadlines = {}
    for row in jobs:
        if row.status == "RETURN_PENDING":
            return None
        if row.delivery.delivery_type in {"STANDARD", "SCHEDULED"}:
            if not _ensure_standard_sla(row.delivery):
                return None
            deadlines[row.id] = row.delivery.sla_deadline_at
        elif rescheduled_express(row) and row.delivery.sla_deadline_at:
            deadlines[row.id] = row.delivery.sla_deadline_at
    for row in sorted(jobs, key=lambda item: (item.delivery.shop_id, item.id)):
        if not dispatch_pickup_verified(db, row, row.delivery, lock=lock):
            return None
    jobs.sort(key=lambda row: (deadlines.get(row.id, datetime.max), row.id))
    legs = _route_legs(driver, jobs)
    return (legs, tuple(sorted(deadlines.items()))) if legs is not None else None


def prepare_live_dispatch(db, job, driver, provider):
    if settings.commercial_live and pending_cancellation(db, job):
        db.rollback()
        return None
    commercial_cod.require_fulfillment_resource(db, 'job', job.id)
    driver_id = driver.id
    inputs = _live_dispatch_inputs(db, job, driver)
    # This entry point owns a read phase. No ORM object crosses the network boundary.
    db.rollback()
    if inputs is None:
        return None
    legs, deadlines = inputs
    now = _utcnow()
    etas = _estimate_legs(legs, now, provider)
    if etas is None:
        return None
    return PreparedDispatch(driver_id, legs, deadlines, now, etas)


def _assign_locked_driver(db: Session, job: DeliveryJob, driver: DriverProfile, actor_user_id: int | None,
                          road_provider: RoadDistanceProvider | None = None, *, prepared=None) -> bool:
    commercial_cod.require_fulfillment_resource(db, 'job', job.id)
    delivery = db.scalar(select(Delivery).options(
        joinedload(Delivery.shop), joinedload(Delivery.seller_order).joinedload(SellerOrder.order)
    ).where(Delivery.id == job.delivery_id).with_for_update(of=Delivery).execution_options(populate_existing=True))
    if delivery and getattr(delivery, "provider", None) == "GRABEXPRESS":
        return False
    if is_payos_delivery(delivery) and not isinstance(road_provider, MotorcycleRouteProvider):
        return False
    standard = bool(delivery and delivery.delivery_type in {"STANDARD", "SCHEDULED"})
    active = int(db.scalar(select(func.count(DeliveryJob.id)).where(DeliveryJob.driver_id == driver.id,
                              DeliveryJob.status.in_(ACTIVE_JOB_STATUSES))) or 0)
    if db.info.get('payos_pilot_fulfillment_order_id') is not None and active:
        return False
    if active and settings.payos_limited_live_fulfillment_enabled:
        from app.services import limited_payos

        if limited_payos.verified_database(db) and db.scalar(text("""
            SELECT EXISTS (SELECT FROM public.limited_live_payos_pilot lp
              JOIN public.seller_orders s ON s.order_id=lp.order_id
              JOIN public.deliveries d ON d.seller_order_id=s.id
              JOIN public.delivery_jobs j ON j.delivery_id=d.id
              WHERE j.driver_id=:driver_id AND j.id<>:job_id AND j.status=ANY(:active_statuses))
        """), {'driver_id': driver.id, 'job_id': job.id, 'active_statuses': sorted(ACTIVE_JOB_STATUSES)}):
            return False
    if active >= STANDARD_MAX_PARCELS or (driver.status not in {"AVAILABLE", "BUSY"}):
        return False
    route = None
    active_standard = bool(db.scalar(select(DeliveryJob.id).join(Delivery, Delivery.id == DeliveryJob.delivery_id).where(
        DeliveryJob.driver_id == driver.id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES),
        Delivery.delivery_type.in_(["STANDARD", "SCHEDULED"])).limit(1)))
    now = _utcnow()
    if settings.commercial_live and (express_outside_window(job, now) or pending_cancellation(db, job)
                                     or dispatch_cutoff.dispatch_closed(delivery, now)):
        return False
    if isinstance(road_provider, MotorcycleRouteProvider):
        if (not prepared or prepared.driver_id != driver.id or now - prepared.calculated_at > ROUTE_PLAN_TTL
                or _live_dispatch_inputs(db, job, driver, lock=True) != (prepared.legs, prepared.deadlines)):
            return False
        route = prepared.etas
        if any(now + timedelta(minutes=route[job_id] + STANDARD_ROUTE_BUFFER_MINUTES) > deadline
               for job_id, deadline in prepared.deadlines):
            return False
    elif standard or active_standard:
        if standard:
            _ensure_standard_sla(delivery)
        route = plan_standard_route(db, driver, job, _utcnow(), road_provider)
        if route is None:
            return False
    # A route computation can outlive the dispatch cutoff. Recheck using a fresh clock.
    assigned_at = _utcnow()
    window = dispatch_cutoff.policy_window(delivery)
    eta = (route.get(job.id) if route else delivery.eta_max) if window else None
    if (dispatch_cutoff.dispatch_closed(delivery, assigned_at)
            or (window and eta is not None
                and assigned_at + timedelta(minutes=eta + STANDARD_ROUTE_BUFFER_MINUTES) > window[2])):
        return False
    job.driver_id = driver.id
    job.assigned_at = assigned_at
    job.route_eta_minutes = route.get(job.id) if route else None
    job.route_eta_at = job.assigned_at + timedelta(minutes=job.route_eta_minutes) if job.route_eta_minutes is not None else None
    driver.status = "BUSY"
    if not job.otp_hash:
        _set_delivery_otp(job)
    record_transition(db, job, "DRIVER_ASSIGNED", actor_user_id,
                      event_type="DRIVER_ASSIGNED", metadata={"driver_id": driver.id, "route_eta_minutes": job.route_eta_minutes,
                      "route_job_ids": sorted(route) if route else [job.id], "sla_deadline_at": delivery.sla_deadline_at.isoformat() if standard and delivery.sla_deadline_at else None})
    if delivery:
        delivery.status = "DRIVER_ASSIGNED"
        delivery.driver_name = driver.full_name
        delivery.driver_phone = driver.phone
    if route:
        for existing in db.scalars(select(DeliveryJob).where(DeliveryJob.id.in_(route.keys()))).all():
            eta = route[existing.id]
            existing.route_eta_minutes = eta
            existing.route_eta_at = job.assigned_at + timedelta(minutes=eta)
            if existing.id != job.id:
                db.add(DeliveryEvent(delivery_id=existing.delivery_id, delivery_job_id=existing.id,
                    event_type="ROUTE_REPLANNED", from_status=existing.status, to_status=existing.status,
                    actor_user_id=actor_user_id, metadata_json={"added_job_id": job.id, "route_eta_minutes": eta,
                    "sla_deadline_at": existing.delivery.sla_deadline_at.isoformat() if existing.delivery.sla_deadline_at else None}))
    return True


def _dispatch_candidates(db, job, *, lock=False):
    delivery = db.scalar(select(Delivery).options(joinedload(Delivery.shop)).where(Delivery.id == job.delivery_id))
    rejected = set(job.rejected_driver_ids or [])
    query = select(DriverProfile).where(
        DriverProfile.status.in_(["AVAILABLE", "BUSY"]), DriverProfile.id.notin_(rejected or {-1})
    )
    if lock:
        query = query.with_for_update(skip_locked=True)
    candidates = db.scalars(query).all()
    ranked = []
    for profile in candidates:
        active_count = db.scalar(select(func.count(DeliveryJob.id)).where(
            DeliveryJob.driver_id == profile.id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES)
        )) or 0
        if int(active_count) >= STANDARD_MAX_PARCELS:
            continue
        distance = _distance_km(profile, pickup_coordinates(delivery))
        # Real-coordinate candidates rank ahead of fallback candidates. Among
        # located drivers, weighted distance/workload/rating determines score.
        score = dispatch_score(distance, int(active_count), float(profile.rating or 0))
        ranked.append((*score, profile.id, profile))
    ranked.sort(key=lambda item: item[:-1])
    return [row[-1] for row in ranked]


def dispatch_job(db: Session, job: DeliveryJob, actor_user_id: int | None = None,
                 road_provider: RoadDistanceProvider | None = None) -> DriverProfile | None:
    commercial_cod.require_fulfillment_resource(db, 'job', job.id)
    if db.info.get('payos_pilot_fulfillment_order_id') is not None:
        return job.driver  # Manual Admin assignment only for the approved paid pilot.
    if job.status != "SEARCHING_DRIVER":
        return job.driver
    if (dispatch_cutoff.dispatch_closed(job.delivery)
            or (settings.commercial_live and pending_cancellation(db, job))):
        return None
    if isinstance(road_provider, MotorcycleRouteProvider):
        # SEARCHING_DRIVER is durable work. A background pass will prepare
        # the network-dependent route after the caller commits this state.
        return None
    candidates = _dispatch_candidates(db, job, lock=True)
    if not candidates:
        return None
    driver = candidates[0]
    return driver if _assign_locked_driver(db, job, driver, actor_user_id, road_provider) else None


def process_live_dispatch(db, provider):
    """Claim one durable dispatch per pass and release locks before computing its route."""
    if commercial_cod.guarded():
        return None
    now = _utcnow()
    candidates = select(DeliveryJob).outerjoin(DispatchRouteClaim).where(
        DeliveryJob.status == "SEARCHING_DRIVER",
        ~DeliveryJob.delivery.has(Delivery.provider == "GRABEXPRESS"),
        or_(DispatchRouteClaim.retry_after.is_(None), DispatchRouteClaim.retry_after <= now),
    )
    if settings.commercial_live:
        # Reject a held parcel before committing a route claim and let the next
        # eligible job proceed, rather than repeatedly selecting the held one.
        candidates = candidates.where(~DeliveryJob.delivery.has(
            pending_cancellation_clause(Delivery.seller_order_id)))
    job = db.scalar(candidates.order_by(DispatchRouteClaim.retry_after.asc().nulls_first(), DeliveryJob.id).limit(1)
                    .with_for_update(of=DeliveryJob, skip_locked=True))
    if job is None:
        db.rollback()
        return None
    job_id = job.id
    claim = db.get(DispatchRouteClaim, job_id)
    # A READ COMMITTED statement can see the earlier side-table snapshot
    # after a competing claim commits. Recheck it while holding the job lock.
    if claim is not None and claim.retry_after > now:
        db.rollback()
        return None
    if claim is None:
        db.add(DispatchRouteClaim(job_id=job_id, retry_after=now + ROUTE_RETRY_INTERVAL))
    else:
        claim.retry_after = now + ROUTE_RETRY_INTERVAL
    db.commit()

    job = db.get(DeliveryJob, job_id)
    if job is None or job.status != "SEARCHING_DRIVER" or dispatch_cutoff.dispatch_closed(job.delivery):
        db.rollback()
        return None
    candidates = _dispatch_candidates(db, job)
    if not candidates:
        db.rollback()
        return None
    prepared = prepare_live_dispatch(db, job, candidates[0], provider)
    if prepared is None:
        return None
    if settings.commercial_live:
        dispatch_cutoff.lock_order_for_job(db, job_id)
    job = db.scalar(select(DeliveryJob).where(DeliveryJob.id == job_id).with_for_update()
                    .execution_options(populate_existing=True))
    driver = db.scalar(select(DriverProfile).where(DriverProfile.id == prepared.driver_id).with_for_update())
    if (job is None or job.status != "SEARCHING_DRIVER" or driver is None
            or prepared.driver_id in (job.rejected_driver_ids or ())
            or not _assign_locked_driver(db, job, driver, None, provider, prepared=prepared)):
        db.rollback()
        return None
    db.commit()
    return job_id


def begin_driver_search(db: Session, job: DeliveryJob, actor_user_id: int | None,
                        road_provider: RoadDistanceProvider | None = None) -> DriverProfile | None:
    if (job.delivery and (job.delivery.provider == "GRABEXPRESS" or dispatch_cutoff.dispatch_closed(job.delivery))
            or (settings.commercial_live and pending_cancellation(db, job))):
        return None
    if job.status == "CREATED":
        record_transition(db, job, "SEARCHING_DRIVER", actor_user_id)
    return dispatch_job(db, job, actor_user_id, road_provider)


def reassign_timed_out_jobs(db: Session, road_provider: RoadDistanceProvider | None = None) -> int:
    if commercial_cod.guarded():
        return 0
    cutoff = _utcnow() - ASSIGNMENT_TIMEOUT
    expired_offer = (DeliveryJob.status == "DRIVER_ASSIGNED", DeliveryJob.assigned_at < cutoff,
                     ~DeliveryJob.delivery.has(Delivery.provider == "GRABEXPRESS"))
    query = select(DeliveryJob).where(*expired_offer)
    if settings.commercial_live:
        orders = db.scalars(
            select(Order.id).join(SellerOrder, SellerOrder.order_id == Order.id)
            .join(Delivery, Delivery.seller_order_id == SellerOrder.id)
            .join(DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
            .where(*expired_offer).order_by(Order.id).with_for_update(of=Order, skip_locked=True)
        ).all()
        if not orders:
            return 0
        query = (query.join(Delivery, Delivery.id == DeliveryJob.delivery_id)
                 .join(SellerOrder, SellerOrder.id == Delivery.seller_order_id)
                 .where(SellerOrder.order_id.in_(orders)))
    jobs = db.scalars(query.with_for_update(of=DeliveryJob, skip_locked=True)
                      .execution_options(populate_existing=True)).all()
    reassigned = 0
    for job in jobs:
        if dispatch_cutoff.dispatch_closed(job.delivery):
            continue
        if job.driver:
            locked_driver = _lock_driver(db, job.driver)
            active = db.scalar(select(func.count(DeliveryJob.id)).where(DeliveryJob.driver_id == job.driver_id,
                                        DeliveryJob.id != job.id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES))) or 0
            if locked_driver.status == "BUSY":
                locked_driver.status = "BUSY" if active else "AVAILABLE"
            rejected = list(job.rejected_driver_ids or [])
            if job.driver_id not in rejected:
                rejected.append(job.driver_id)
            job.rejected_driver_ids = rejected
        job.driver_id = None
        if job.delivery:
            job.delivery.driver_name = None
            job.delivery.driver_phone = None
        record_transition(db, job, "SEARCHING_DRIVER", None, event_type="ASSIGNMENT_TIMEOUT")
        if dispatch_job(db, job, road_provider=road_provider) is not None:
            reassigned += 1
        elif job.delivery:
            job.delivery.status = "WAITING_FOR_DRIVER"
        # A following timeout can share this driver; persist in this transaction
        # before selecting that driver again with populate_existing.
        db.flush()
    return reassigned


def accept_job(db: Session, job: DeliveryJob, driver: DriverProfile, actor_user_id: int) -> None:
    commercial_cod.require_fulfillment_resource(db, 'job', job.id)
    if job.driver_id != driver.id or job.status != "DRIVER_ASSIGNED":
        raise DriverWorkflowError("JOB_NOT_ASSIGNED", "This job is not assigned to this driver", 404)
    accepted_at = _utcnow()
    window = dispatch_cutoff.policy_window(job.delivery)
    eta = (job.route_eta_minutes if job.route_eta_minutes is not None else job.delivery.eta_max) if window else None
    if dispatch_cutoff.dispatch_closed(job.delivery, accepted_at):
        raise DriverWorkflowError(dispatch_cutoff.REASON, "Đã đến hạn dừng nhận kiện giao này.")
    if (window and eta is not None
            and accepted_at + timedelta(minutes=eta + STANDARD_ROUTE_BUFFER_MINUTES) > window[2]):
        raise DriverWorkflowError("DELIVERY_ETA_OUT_OF_WINDOW", "Tuyến giao không còn đủ thời gian để đến đúng hạn.")
    record_transition(db, job, "DRIVER_ACCEPTED", actor_user_id)
    job.accepted_at = accepted_at
    record_transition(db, job, "DRIVER_TO_SHOP", actor_user_id)
    if job.delivery:
        job.delivery.status = "DRIVER_ASSIGNED"


def reject_job(db: Session, job: DeliveryJob, driver: DriverProfile, actor_user_id: int,
               road_provider: RoadDistanceProvider | None = None) -> DriverProfile | None:
    if job.driver_id != driver.id or job.status != "DRIVER_ASSIGNED":
        raise DriverWorkflowError("JOB_NOT_ASSIGNED", "This job is not assigned to this driver", 404)
    driver = _lock_driver(db, driver)
    rejected = list(job.rejected_driver_ids or [])
    if driver.id not in rejected:
        rejected.append(driver.id)
    job.rejected_driver_ids = rejected
    active = db.scalar(select(func.count(DeliveryJob.id)).where(DeliveryJob.driver_id == driver.id,
                                DeliveryJob.id != job.id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES))) or 0
    driver.status = "BUSY" if active else "AVAILABLE"
    job.driver_id = None
    job.assigned_at = None
    if job.delivery:
        job.delivery.driver_name = None
        job.delivery.driver_phone = None
    record_transition(db, job, "SEARCHING_DRIVER", actor_user_id, event_type="DRIVER_REJECTED")
    return dispatch_job(db, job, actor_user_id, road_provider)


def complete_job(db: Session, job: DeliveryJob, driver: DriverProfile, actor_user_id: int, otp: str) -> None:
    """Legacy OTP-based completion — kept for backward compatibility only."""
    commercial_cod.require_fulfillment_resource(db, 'job', job.id)
    if job.driver_id != driver.id:
        raise DriverWorkflowError("JOB_NOT_ASSIGNED", "This job is not assigned to this driver", 404)
    if job.status != "ARRIVED_AT_CUSTOMER":
        raise DriverWorkflowError("INVALID_TRANSITION", "Driver must arrive at the customer before completion")
    if not job.otp_expires_at or _utcnow() >= job.otp_expires_at:
        raise DriverWorkflowError("OTP_EXPIRED", "Delivery OTP has expired", 410)
    if job.otp_attempts >= MAX_OTP_ATTEMPTS:
        raise DriverWorkflowError("OTP_LOCKED", "Too many incorrect OTP attempts", 429)
    _matching_delivery_otp(job)
    supplied = hashlib.sha256((otp or "").encode()).hexdigest()
    if not hmac.compare_digest(supplied, job.otp_hash):
        job.otp_attempts += 1
        if job.otp_attempts >= MAX_OTP_ATTEMPTS:
            raise DriverWorkflowError("OTP_LOCKED", "OTP attempts are exhausted; report a failed delivery and return the flowers.", 429)
        raise DriverWorkflowError("OTP_INVALID", "Delivery OTP is incorrect", 400)
    complete_job_with_photos(db, job, driver, actor_user_id)


def _photo_phase_from_events(job: DeliveryJob, photo: DeliveryPhoto) -> str:
    for event in job.events or []:
        metadata = event.metadata_json or {}
        if event.event_type == "PHOTO_UPLOADED" and metadata.get("photo_id") == photo.id:
            phase = metadata.get("phase")
            if phase in {"PICKUP", "DELIVERY", "FAILED_CALL", "RETURN_TO_SHOP"}:
                return phase
    if job.picked_up_at and photo.uploaded_at:
        return "PICKUP" if photo.uploaded_at <= job.picked_up_at else "DELIVERY"
    return "PICKUP" if job.status == "ARRIVED_AT_SHOP" else "LEGACY"


def count_job_photos(db: Session, job: DeliveryJob, phase: str) -> int:
    photos = db.scalars(select(DeliveryPhoto).where(DeliveryPhoto.delivery_job_id == job.id)).all()
    current = current_pickup_photo if phase == "PICKUP" else current_photo
    return sum(1 for photo in photos if current(job, photo) and _photo_phase_from_events(job, photo) == phase
               and (not settings.commercial_live or photo_bytes_available(photo)))


def complete_job_with_photos(db: Session, job: DeliveryJob, driver: DriverProfile, actor_user_id: int) -> None:
    """Photo-based delivery completion (replaces OTP requirement)."""
    commercial_cod.require_fulfillment_resource(db, 'job', job.id)
    if job.driver_id != driver.id:
        raise DriverWorkflowError("JOB_NOT_ASSIGNED", "This job is not assigned to this driver", 404)
    if job.status == "DELIVERED":
        raise DriverWorkflowError("ALREADY_DELIVERED", "This delivery job is already completed", 409)
    if job.status != "ARRIVED_AT_CUSTOMER":
        raise DriverWorkflowError("INVALID_TRANSITION", "Driver must arrive at the customer before completion")
    pickup_count = count_job_photos(db, job, "PICKUP")
    if pickup_count < MIN_DELIVERY_PHOTOS:
        raise DriverWorkflowError("INSUFFICIENT_PICKUP_PHOTOS", "Cần đủ ảnh pickup trước khi hoàn tất.", 422)
    photo_count = count_job_photos(db, job, "DELIVERY")
    if photo_count < MIN_DELIVERY_PHOTOS:
        raise DriverWorkflowError(
            "INSUFFICIENT_PHOTOS",
            f"Phải tải lên ít nhất {MIN_DELIVERY_PHOTOS} ảnh xác nhận giao hàng trước khi hoàn tất. "
            f"Hiện có: {photo_count}/{MIN_DELIVERY_PHOTOS}.",
            422,
        )
    _finalize_delivery(db, job, driver, actor_user_id, event_type="DELIVERED_WITH_PHOTO")


def _finalize_delivery(db: Session, job: DeliveryJob, driver: DriverProfile,
                       actor_user_id: int, event_type: str = "DELIVERED") -> None:
    """Shared delivery finalization logic used by both OTP and photo flows."""
    driver = _lock_driver(db, driver)
    if job.delivery and settings.commercial_live and job.delivery.delivery_type in {"STANDARD", "SCHEDULED"}:
        _ensure_standard_sla(job.delivery)
    record_transition(db, job, "DELIVERED", actor_user_id, event_type=event_type)
    job.delivered_at = _utcnow()
    if job.delivery and job.delivery.sla_deadline_at:
        delivery = job.delivery
        delivery.sla_delivered_at = job.delivered_at
        delivery.sla_breached = job.delivered_at > delivery.sla_deadline_at
        if delivery.sla_breached:
            db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id,
                event_type="SLA_BREACHED", from_status="ARRIVED_AT_CUSTOMER", to_status="DELIVERED",
                actor_user_id=actor_user_id, metadata_json={"sla_started_at": delivery.sla_started_at.isoformat() if delivery.sla_started_at else None,
                "sla_deadline_at": delivery.sla_deadline_at.isoformat(), "delivered_at": job.delivered_at.isoformat(),
                "minutes_late": int((job.delivered_at - delivery.sla_deadline_at).total_seconds() // 60)}))
    active = db.scalar(select(func.count(DeliveryJob.id)).where(DeliveryJob.driver_id == driver.id,
                                DeliveryJob.id != job.id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES))) or 0
    driver.status = "BUSY" if active else "AVAILABLE"
    driver.total_deliveries = (driver.total_deliveries or 0) + 1
    if job.delivery:
        delivery = job.delivery
        delivery.status = "DELIVERED"
        seller_order = delivery.seller_order
        order = seller_order.order if seller_order else None
        if seller_order:
            seller_order.status = "DELIVERED"
            statuses = [row.status for row in db.scalars(select(SellerOrder).where(SellerOrder.order_id == seller_order.order_id)).all()]
            aggregate = aggregate_order_status(statuses)
            if order and aggregate:
                order.status = aggregate
        from app.services import local_shipping_vouchers

        shipping = local_shipping_vouchers.snapshot(db, seller_order.id) if seller_order else None
        if shipping is None:
            fee = Decimal(delivery.delivery_fee or 0)
            raw_amount = fee * settings.driver_earning_rate
            payment = order.payment if order and settings.commercial_live else None
            if payment and payment.method == "PAYOS" and commercial_money.uses_whole_vnd(db, order.id):
                amount = commercial_money.round_amount(raw_amount, commercial_money.VND)
            else:
                amount = raw_amount.quantize(commercial_money.LEGACY_UNIT)
        else:
            if delivery.delivery_fee != shipping["customer_shipping_vnd"]:
                raise DriverWorkflowError("CASH_FREIGHT_MISMATCH", "Số tiền thu hộ chưa khớp cước đã xác nhận.", 409)
            fee = Decimal(shipping["original_shipping_vnd"])
            amount = Decimal(shipping["driver_entitlement_vnd"])
        # Idempotent: skip if earning record already exists (e.g., double-submit)
        existing = db.scalar(select(DriverEarning).where(DriverEarning.delivery_job_id == job.id))
        if not existing:
            earning = DriverEarning(delivery_job_id=job.id, driver_id=driver.id, delivery_fee=fee,
                                    driver_amount=amount, platform_amount=fee - amount, status="PENDING")
            db.add(earning)
            driver.total_earnings = Decimal(driver.total_earnings or 0) + amount
            if settings.commercial_live and (shipping is None or local_shipping_vouchers.prepaid(shipping)):
                db.flush()
                credit_prepaid_delivery(db, earning.id)


def report_failed_delivery(db: Session, job: DeliveryJob, driver: DriverProfile, actor_user_id: int,
                           reason_code: str, contact_outcome: str) -> None:
    commercial_cod.require_fulfillment_resource(db, 'job', job.id)
    if job.driver_id != driver.id:
        raise DriverWorkflowError("JOB_NOT_ASSIGNED", "This job is not assigned to this driver", 404)
    if job.status != "ARRIVED_AT_CUSTOMER":
        raise DriverWorkflowError("INVALID_TRANSITION", "A failed delivery can only be reported at the recipient location")
    evidence_count = count_job_photos(db, job, "FAILED_CALL")
    if evidence_count < 1:
        raise DriverWorkflowError("FAILED_CALL_PHOTO_REQUIRED", "Tải lên ít nhất một ảnh bằng chứng liên hệ trước khi báo giao thất bại.", 422)
    record_transition(
        db, job, "RETURN_PENDING", actor_user_id, event_type="FAILED_DELIVERY_RETURN_STARTED",
        metadata={"reason_code": reason_code, "contact_outcome": contact_outcome, "call_photo_count": evidence_count},
    )
    if job.delivery:
        job.delivery.status = "RETURN_PENDING"


def begin_payos_review_return(db: Session, job: DeliveryJob, driver: DriverProfile, actor_user_id: int) -> None:
    from app.services import limited_payos

    commercial_cod.require_fulfillment_resource(db, 'job', job.id)
    if not (limited_payos.review_return_only.get() and commercial_cod.guarded()
            and db.info.get('payos_pilot_fulfillment_order_id') is not None):
        raise DriverWorkflowError("PAYOS_REVIEW_REQUIRED", "Đơn này chưa có yêu cầu đối soát trả về shop.", 403)
    if job.driver_id != driver.id:
        raise DriverWorkflowError("JOB_NOT_ASSIGNED", "Không tìm thấy chuyến giao.", 404)
    if job.status == 'RETURN_PENDING':
        return
    if job.status not in {'DRIVER_TO_CUSTOMER', 'ARRIVED_AT_CUSTOMER'} or not job.picked_up_at:
        raise DriverWorkflowError("INVALID_TRANSITION", "Chuyến chưa ở chặng có thể bàn giao về shop.")
    record_transition(db, job, 'RETURN_PENDING', actor_user_id, event_type='PAYOS_REVIEW_RETURN_STARTED')
    job.delivery.status = 'RETURN_PENDING'


def complete_failed_return(db: Session, job: DeliveryJob, driver: DriverProfile, actor_user_id: int) -> None:
    commercial_cod.require_fulfillment_resource(db, 'job', job.id)
    if job.driver_id != driver.id:
        raise DriverWorkflowError("JOB_NOT_ASSIGNED", "This job is not assigned to this driver", 404)
    if job.status != "RETURN_PENDING":
        raise DriverWorkflowError("INVALID_TRANSITION", "This job is not waiting for a return to the shop")
    driver = _lock_driver(db, driver)
    return_photo_count = count_job_photos(db, job, "RETURN_TO_SHOP")
    if return_photo_count < 1:
        raise DriverWorkflowError("RETURN_PHOTO_REQUIRED", "Tải lên ít nhất một ảnh bàn giao hoa tại shop trước khi hoàn tất.", 422)
    record_transition(
        db, job, "FAILED", actor_user_id, event_type="FAILED_DELIVERY_RETURNED",
        metadata={"return_photo_count": return_photo_count},
    )
    delivery = job.delivery
    if delivery:
        delivery.status = "FAILED"
        seller_order = delivery.seller_order
        if seller_order:
            seller_order.status = "FAILED"
            order = seller_order.order
            if order:
                statuses = [row.status for row in db.scalars(select(SellerOrder).where(SellerOrder.order_id == order.id)).all()]
                aggregate = aggregate_order_status(statuses)
                if aggregate:
                    order.status = aggregate
    other_active = db.scalar(
        select(DeliveryJob.id).where(
            DeliveryJob.driver_id == driver.id,
            DeliveryJob.id != job.id,
            DeliveryJob.status.in_(ACTIVE_JOB_STATUSES | {"DRIVER_ASSIGNED"}),
        ).limit(1)
    )
    if not other_active:
        driver.status = "AVAILABLE"


def customer_otp(job: DeliveryJob) -> str:
    if not job.otp_hash or not job.otp_expires_at:
        raise DriverWorkflowError("OTP_NOT_READY", "OTP will be available after a driver accepts", 409)
    if _utcnow() >= job.otp_expires_at:
        raise DriverWorkflowError("OTP_EXPIRED", "Delivery OTP has expired", 410)
    return _matching_delivery_otp(job)
