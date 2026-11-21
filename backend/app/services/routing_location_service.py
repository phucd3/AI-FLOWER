"""Operations attestation bound to the stored address and exact coordinates."""
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.models import CustomerAddress, DeliveryEvent, DeliveryJob, RoutingLocationApproval, Shop
from app.services.delivery_job_status import LEGACY_ATTESTATION, NOT_PICKED_UP


def original_pickup_revision(db, job_id):
    created = db.scalar(select(DeliveryEvent).where(
        DeliveryEvent.delivery_job_id == job_id, DeliveryEvent.event_type == "CREATED"
    ).order_by(DeliveryEvent.id).limit(1))
    return (created.metadata_json or {}).get("pickup_revision") if created else None


def legacy_attestation(db, job_id):
    return db.scalar(select(DeliveryEvent).where(
        DeliveryEvent.delivery_job_id == job_id, DeliveryEvent.event_type == LEGACY_ATTESTATION
    ).order_by(DeliveryEvent.id.desc()).limit(1))


def attest_legacy_location(db, user, job_id, address_id, pickup_fingerprint, evidence_reference):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    job = db.scalar(select(DeliveryJob).where(DeliveryJob.id == job_id).with_for_update())
    if job is None:
        raise HTTPException(404, "Delivery job not found")
    if job.status not in NOT_PICKED_UP or job.picked_up_at or original_pickup_revision(db, job.id):
        raise HTTPException(409, "LEGACY_LOCATION_NOT_ELIGIBLE")
    delivery = job.delivery
    if not delivery or not delivery.seller_order or not delivery.seller_order.order:
        raise HTTPException(409, "LEGACY_LOCATION_NOT_ELIGIBLE")
    # Follow checkout's address-before-shop lock order.
    customer_id = delivery.seller_order.order.customer_id
    address = db.scalar(select(CustomerAddress).where(
        CustomerAddress.id == address_id, CustomerAddress.customer_id == customer_id
    ).with_for_update(read=True))
    if (not address or (address.address, address.city, address.district, address.latitude, address.longitude) != (
        delivery.address, delivery.shipping_city, delivery.shipping_district,
        delivery.recipient_latitude, delivery.recipient_longitude,
    )):
        raise HTTPException(409, "LEGACY_DESTINATION_SNAPSHOT_MISMATCH")
    destination_revision = approval_revision(db, "customer-address", address, lock=True)
    shop = db.scalar(select(Shop).where(Shop.id == delivery.shop_id).with_for_update(read=True))
    pickup_revision = approval_revision(db, "shop", shop, lock=True)
    if (not destination_revision or not pickup_revision or location_fingerprint("shop", shop) != pickup_fingerprint
            or len(evidence_reference.strip()) < 5):
        raise HTTPException(409, "LEGACY_LOCATION_UNVERIFIED")
    data = {"pickup_revision": pickup_revision, "destination_revision": destination_revision,
            "evidence_reference": evidence_reference.strip()}
    existing = legacy_attestation(db, job.id)
    if existing and existing.metadata_json == data:
        return {"job_id": job.id, "verified": True}
    db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type=LEGACY_ATTESTATION,
                         from_status=job.status, to_status=job.status, actor_user_id=user.id, metadata_json=data))
    db.commit()
    return {"job_id": job.id, "verified": True}


def _coordinate(value):
    # The persisted coordinates use seven fractional digits on both databases.
    return str(Decimal(str(value)).quantize(Decimal("0.0000001")))


def location_fingerprint(kind, location):
    if (location is None or not (location.address or "").strip()
            or location.latitude is None or location.longitude is None):
        return None
    return sha256(json.dumps([
        kind, location.id, location.address, location.city, location.district,
        _coordinate(location.latitude), _coordinate(location.longitude),
    ], ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def approval_revision(db, kind, location, *, lock=False):
    fingerprint = location_fingerprint(kind, location)
    if not fingerprint:
        return None
    query = select(RoutingLocationApproval).where(
        RoutingLocationApproval.kind == kind, RoutingLocationApproval.subject_id == location.id
    )
    if lock:
        query = query.with_for_update(read=True).execution_options(populate_existing=True)
    approval = db.scalar(query)
    return approval.revision if approval and approval.fingerprint == fingerprint else None


def revoke_location_approval(db, kind, subject_id):
    approval = db.get(RoutingLocationApproval, (kind, subject_id))
    if approval:
        db.delete(approval)


def review_location(db, user, kind, subject_id, *, confirmation=None, revoke=False):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    model = Shop if kind == "shop" else CustomerAddress
    query = select(model).where(model.id == subject_id)
    if confirmation or revoke:
        query = query.with_for_update()
    location = db.scalar(query)
    if not location:
        raise HTTPException(404, "Routing location not found")
    fingerprint = location_fingerprint(kind, location)
    if confirmation:
        supplied, evidence = confirmation
        if not fingerprint or fingerprint != supplied or len(evidence.strip()) < 5:
            raise HTTPException(409, "ROUTING_LOCATION_CHANGED_OR_INCOMPLETE")
        db.merge(RoutingLocationApproval(
            kind=kind, subject_id=subject_id, fingerprint=fingerprint, revision=uuid4().hex,
            approved_by=user.id, evidence_reference=evidence.strip(),
            approved_at=datetime.now(timezone.utc).replace(tzinfo=None),
        ))
        db.commit()
    if revoke:
        revoke_location_approval(db, kind, subject_id)
        db.commit()
        return {"verified": False}
    return {
        "kind": kind, "id": subject_id, "address": location.address, "city": location.city,
        "district": location.district, "latitude": location.latitude, "longitude": location.longitude,
        "fingerprint": fingerprint, "verified": bool(approval_revision(db, kind, location)),
    }
