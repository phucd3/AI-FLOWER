"""Operations attestation bound to the stored address and exact coordinates."""
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.models import CustomerAddress, DeliveryEvent, DeliveryJob, RoutingLocationApproval, Shop
from app.services.delivery_job_status import LEGACY_ATTESTATION, NOT_PICKED_UP, ROUTING_REVIEW


def created_routing_proof(db, job_id):
    created = db.scalar(select(DeliveryEvent).where(
        DeliveryEvent.delivery_job_id == job_id, DeliveryEvent.event_type == "CREATED"
    ).order_by(DeliveryEvent.id).limit(1))
    return (created.metadata_json or {}) if created else {}


def original_pickup_revision(db, job_id):
    return created_routing_proof(db, job_id).get("pickup_revision")


def legacy_attestation(db, job_id):
    return db.scalar(select(DeliveryEvent).where(
        DeliveryEvent.delivery_job_id == job_id, DeliveryEvent.event_type == LEGACY_ATTESTATION
    ).order_by(DeliveryEvent.id.desc()).limit(1))


def is_payos_delivery(delivery):
    parcel = delivery.seller_order if delivery else None
    payment = parcel.order.payment if parcel and parcel.order else None
    return payment is not None and payment.method == "PAYOS"


def _locked_routing_location(db, model, subject_id, *, lock, customer_id=None):
    query = select(model).where(model.id == subject_id)
    if model is CustomerAddress:
        query = query.where(model.customer_id == customer_id)
    if lock:
        query = query.with_for_update(read=True)
    return db.scalar(query.execution_options(populate_existing=True))


def _destination_matches_delivery(address, delivery):
    return address is not None and (address.address, address.city, address.district,
        address.latitude, address.longitude) == (
        delivery.address, delivery.shipping_city, delivery.shipping_district,
        delivery.recipient_latitude, delivery.recipient_longitude,
    )


def verified_payos_route(db, delivery, proof, *, lock=True):
    if not proof or not proof.get("address_id") or proof.get("shop_id") != delivery.shop_id:
        return False
    address = _locked_routing_location(db, CustomerAddress, proof["address_id"], lock=lock,
                                       customer_id=delivery.seller_order.order.customer_id)
    if not _destination_matches_delivery(address, delivery):
        return False
    destination = approval_revision(db, "customer-address", address, lock=lock)
    if not destination or destination != proof.get("destination_revision"):
        return False
    shop = _locked_routing_location(db, Shop, delivery.shop_id, lock=lock)
    from app.services.seller_pickup import for_delivery

    pinned = for_delivery(delivery, db)
    if pinned:
        approval = db.get(RoutingLocationApproval, ("shop", delivery.shop_id), populate_existing=True)
        return bool(approval and not approval.review_required and pinned["revision"] == proof.get("pickup_revision"))
    pickup = approval_revision(db, "shop", shop, lock=lock)
    return bool(pickup and pickup == proof.get("pickup_revision"))


def attest_legacy_location(db, user, job_id, address_id, pickup_fingerprint, evidence_reference):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin role required")
    job = db.scalar(select(DeliveryJob).where(DeliveryJob.id == job_id).with_for_update())
    if job is None:
        raise HTTPException(404, "Delivery job not found")
    if job.status not in NOT_PICKED_UP or job.picked_up_at:
        raise HTTPException(409, "LEGACY_LOCATION_NOT_ELIGIBLE")
    delivery = job.delivery
    if not delivery or not delivery.seller_order or not delivery.seller_order.order:
        raise HTTPException(409, "LEGACY_LOCATION_NOT_ELIGIBLE")
    payos = is_payos_delivery(delivery)
    if payos and (job.status not in {"CREATED", "SEARCHING_DRIVER"}
                  or delivery.seller_order.order.payment.status != "PAID"):
        raise HTTPException(409, "LEGACY_LOCATION_NOT_ELIGIBLE")
    if not payos and original_pickup_revision(db, job.id):
        raise HTTPException(409, "LEGACY_LOCATION_NOT_ELIGIBLE")
    # Follow checkout's address-before-shop lock order.
    customer_id = delivery.seller_order.order.customer_id
    address = db.scalar(select(CustomerAddress).where(
        CustomerAddress.id == address_id, CustomerAddress.customer_id == customer_id
    ).with_for_update(read=True))
    if not _destination_matches_delivery(address, delivery):
        raise HTTPException(409, "LEGACY_DESTINATION_SNAPSHOT_MISMATCH")
    destination_revision = approval_revision(db, "customer-address", address, lock=True)
    shop = db.scalar(select(Shop).where(Shop.id == delivery.shop_id).with_for_update(read=True))
    pickup_revision = approval_revision(db, "shop", shop, lock=True)
    if (not destination_revision or not pickup_revision or location_fingerprint("shop", shop) != pickup_fingerprint
            or len(evidence_reference.strip()) < 5):
        raise HTTPException(409, "LEGACY_LOCATION_UNVERIFIED")
    data = {"pickup_revision": pickup_revision, "destination_revision": destination_revision,
            "evidence_reference": evidence_reference.strip()}
    if payos:
        data.update(address_id=address.id, shop_id=shop.id)
        if delivery.status == ROUTING_REVIEW:
            delivery.status = "WAITING_FOR_DRIVER" if delivery.delivery_type in {"FAST", "EXPRESS"} else "SCHEDULED"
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
    return approval.revision if approval and not approval.review_required and approval.fingerprint == fingerprint else None


def revoke_location_approval(db, kind, subject_id):
    approval = db.get(RoutingLocationApproval, (kind, subject_id))
    if approval and not approval.review_required:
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
    previous = db.get(RoutingLocationApproval, (kind, subject_id))
    before = {'fingerprint': previous.fingerprint if previous else None,
              'review_required': bool(previous and previous.review_required)}
    if confirmation:
        supplied, evidence = confirmation
        if not fingerprint or fingerprint != supplied or len(evidence.strip()) < 5:
            raise HTTPException(409, "ROUTING_LOCATION_CHANGED_OR_INCOMPLETE")
        db.merge(RoutingLocationApproval(
            kind=kind, subject_id=subject_id, fingerprint=fingerprint, revision=uuid4().hex,
            approved_by=user.id, evidence_reference=evidence.strip(),
            approved_at=datetime.now(timezone.utc).replace(tzinfo=None),
            review_required=False, verification_source='ADMIN', provider_evidence_hash=None,
        ))
        db.flush()
        from app.services.admin_accounts_service import append_operation_audit
        append_operation_audit(db, user.id, 'LOCATION_REVIEW',
            'SHOP' if kind == 'shop' else 'CUSTOMER_ADDRESS', subject_id,
            evidence.strip(), before, {'fingerprint': fingerprint, 'review_required': False})
        db.commit()
    if revoke:
        # Keep the risk decision on the subject instead of deleting the only
        # indication that automatic reconfirmation must remain blocked.
        approval = db.get(RoutingLocationApproval, (kind, subject_id))
        if approval is None:
            approval = RoutingLocationApproval(kind=kind, subject_id=subject_id,
                fingerprint=fingerprint or sha256(f"REVIEW:{kind}:{subject_id}".encode()).hexdigest(),
                revision=uuid4().hex, approved_by=user.id,
                evidence_reference="ADMIN_REVIEW_REQUIRED", verification_source="ADMIN")
            db.add(approval)
        approval.review_required = True
        approval.revision = uuid4().hex
        from app.services.admin_accounts_service import append_operation_audit
        append_operation_audit(db, user.id, 'LOCATION_REVOKE',
            'SHOP' if kind == 'shop' else 'CUSTOMER_ADDRESS', subject_id,
            'Admin yêu cầu rà soát lại vị trí.', before,
            {'fingerprint': fingerprint, 'review_required': True})
        db.commit()
        return {"verified": False, "review_required": True}
    current_approval = db.get(RoutingLocationApproval, (kind, subject_id))
    result = {
        "kind": kind, "id": subject_id, "address": location.address, "city": location.city,
        "district": location.district, "latitude": location.latitude, "longitude": location.longitude,
        "fingerprint": fingerprint, "verified": bool(approval_revision(db, kind, location)),
        "review_required": bool(current_approval and current_approval.review_required),
    }
    result.update(verification_source=current_approval.verification_source if current_approval else None,
                  approved_by=current_approval.approved_by if current_approval else None,
                  provider_evidence_hash=current_approval.provider_evidence_hash if current_approval else None)
    return result
