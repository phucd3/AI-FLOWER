"""Seller-confirmed pickup and per-delivery immutable address history."""

from datetime import timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import object_session

from app.config import settings
from app.contact_validation import address_text
from app.models import Delivery, RoutingLocationApproval
from app.services.location_proof_service import issue_location_proof, location_payload_digest, store_provider_approval
from app.services.routing_location_service import approval_revision

LOCATION_FIELDS = ("address", "city", "district", "latitude", "longitude")
LOCK_DURATION = timedelta(hours=168)
COORDINATE_PRECISION = Decimal("0.0000001")


def enabled():
    return settings.commercial_live and settings.commercial_seller_pickup_confirmation_enabled


def verify_schema_ready(engine):
    with engine.connect() as connection:
        ready = connection.scalar(text("""
            SELECT to_regclass('public.shop_pickup_address_history') IS NOT NULL
               AND to_regclass('public.delivery_pickup_address') IS NOT NULL
               AND (SELECT count(*)=3 FROM pg_trigger
                    WHERE tgrelid IN (to_regclass('public.shop_pickup_address_history'),
                                      to_regclass('public.delivery_pickup_address'))
                      AND tgname IN ('shop_pickup_history_immutable','delivery_pickup_address_immutable','delivery_pickup_shop_match')
                      AND tgenabled IN ('O','A'))
               AND EXISTS (SELECT FROM pg_trigger WHERE tgrelid='public.shops'::regclass
                         AND tgname='shop_pickup_address_lock' AND tgenabled IN ('O','A'))
        """))
    if not ready:
        raise RuntimeError("Seller pickup confirmation requires its migration")


def _utc(timestamp):
    return timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None else timestamp


def lock_clock(db, shop):
    return db.execute(text("""
        SELECT clock_timestamp(), (SELECT max(confirmed_at) FROM public.shop_pickup_address_history WHERE shop_id=:id)
        """), {'id': shop.id}).one()


def projection(db, shop):
    if not enabled():
        return {}
    revision = approval_revision(db, "shop", shop)
    approval = db.get(RoutingLocationApproval, ("shop", shop.id)) if revision else None
    now, latest = lock_clock(db, shop)
    confirmed = _utc(approval.approved_at) if approval else None
    locked_since = latest or confirmed
    return dict(pickup_confirmation_enabled=True, pickup_revision=revision, pickup_confirmed_at=confirmed,
                pickup_locked_until=locked_since + LOCK_DURATION if locked_since else None, pickup_server_time=now)


def prepare_update(db, shop, data, confirmed):
    """Called with the shop row locked, before mutating its address."""
    for field in ("latitude", "longitude"):
        coordinate = data.get(field)
        if coordinate is not None:
            stored = coordinate.quantize(COORDINATE_PRECISION, rounding=ROUND_HALF_UP)
            data[field] = stored if stored else stored.copy_abs()
    changed = any(field in data and data[field] != getattr(shop, field) for field in LOCATION_FIELDS)
    valid = approval_revision(db, "shop", shop)
    if not changed and (valid or not confirmed):
        return None
    approval = db.get(RoutingLocationApproval, ("shop", shop.id))
    now, latest = lock_clock(db, shop)
    if valid and latest is None:
        latest = _utc(approval.approved_at)
    if approval and approval.review_required:
        raise HTTPException(409, "PICKUP_ADDRESS_REVIEW_REQUIRED")
    if latest and now < latest + LOCK_DURATION:
        raise HTTPException(409, {"message": "ADDRESS_CHANGE_LOCKED",
                                  "locked_until": (latest + LOCK_DURATION).isoformat()})
    if not confirmed:
        raise HTTPException(422, "PICKUP_ADDRESS_CONFIRMATION_REQUIRED")
    location = SimpleNamespace(**{key: data.get(key, getattr(shop, key)) for key in LOCATION_FIELDS})
    try:
        address_text(location.address, required=True)
        address_text(location.city)
        address_text(location.district)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    lat, lon = location.latitude, location.longitude
    if (not location.city or len(location.city.strip()) < 2 or lat is None or lon is None
            or not lat.is_finite() or not lon.is_finite() or not -90 <= lat <= 90 or not -180 <= lon <= 180
            or (lat, lon) == (0, 0)):
        raise HTTPException(422, "PICKUP_ADDRESS_OR_PIN_INVALID")
    if changed and db.scalar(text("""
        SELECT EXISTS (
            SELECT FROM public.deliveries d LEFT JOIN public.delivery_pickup_address s ON s.delivery_id=d.id
            WHERE d.shop_id=:id AND d.status NOT IN ('CANCELLED','DELIVERED','RETURNED') AND s.delivery_id IS NULL
        )
        """), {'id': shop.id}):
        raise HTTPException(409, "PICKUP_LEGACY_DELIVERY_OPEN")
    return location


def store_confirmation(db, user, shop, location):
    evidence = "seller-pickup-v1:" + location_payload_digest("shop", location)
    token = issue_location_proof(user, "shop", location, "OWNER_CONFIRMED", evidence)
    store_provider_approval(db, user, "shop", shop.id, shop, token, user_confirmed=True)
    # Raw proof writes can replace an ORM-cached approval.
    db.flush()
    db.expire_all()
    approval = db.get(RoutingLocationApproval, ("shop", shop.id))
    _store_history(db, shop, approval)


def _store_history(db, shop, approval):
    if (not approval or not shop.city or len(shop.city.strip()) < 2
            or not shop.address or len(shop.address.strip()) < 5):
        raise HTTPException(409, "PICKUP_ADDRESS_NOT_CONFIRMED")
    db.execute(text("""
        INSERT INTO public.shop_pickup_address_history
          (shop_id,revision,confirmed_at,address,city,district,latitude,longitude)
        VALUES (:shop,:revision,:confirmed,:address,:city,:district,:latitude,:longitude)
        ON CONFLICT (shop_id,revision) DO NOTHING
        """), dict(shop=shop.id, revision=approval.revision, confirmed=_utc(approval.approved_at),
                   **{key: getattr(shop, key) for key in LOCATION_FIELDS}))


def bind_delivery(db, delivery, shop, revision):
    if not enabled():
        return
    approval = db.get(RoutingLocationApproval, ("shop", shop.id), populate_existing=True)
    if not revision or not approval or approval.revision != revision or not approval_revision(db, "shop", shop):
        raise HTTPException(409, "PICKUP_ADDRESS_NOT_CONFIRMED")
    _store_history(db, shop, approval)
    db.execute(text("""
        INSERT INTO public.delivery_pickup_address (delivery_id,shop_id,revision)
        VALUES (:delivery,:shop,:revision)
        """), dict(delivery=delivery.id, shop=shop.id, revision=revision))


def for_delivery(delivery, db=None):
    if not delivery or delivery.id is None:
        return None
    if db is None:
        db = object_session(delivery)
    if not _history_available(db):
        return None
    cached = delivery.__dict__.get("_verified_pickup_snapshot")
    if cached is not None:
        return cached
    row = db.execute(text("""
        SELECT h.revision, h.address, h.city, h.district, h.latitude, h.longitude
        FROM public.delivery_pickup_address d
        JOIN public.shop_pickup_address_history h USING (shop_id,revision)
        WHERE d.delivery_id=:id AND d.shop_id=:shop
        """), {'id': delivery.id, 'shop': delivery.shop_id}).mappings().one_or_none()
    if row is not None:
        delivery.__dict__["_verified_pickup_snapshot"] = row
    return row


def projected_address(delivery):
    if not delivery or not delivery.shop:
        return None
    if isinstance(delivery, Delivery):
        snapshot = for_delivery(delivery)
        if snapshot is not None:
            return snapshot
        order = delivery.seller_order.order if delivery.seller_order else None
        if legacy_address_changed(delivery, order):
            return None
    return {key: getattr(delivery.shop, key, None) for key in LOCATION_FIELDS}


def pickup_coordinates(delivery):
    pickup = projected_address(delivery)
    return (pickup["latitude"], pickup["longitude"]) if pickup else (None, None)



def _history_available(db):
    if db is None or not settings.commercial_live or db.get_bind().dialect.name != "postgresql":
        return False
    if enabled():
        return True
    if "seller_pickup_history_available" not in db.info:
        db.info["seller_pickup_history_available"] = db.scalar(
            text("SELECT to_regclass('public.delivery_pickup_address') IS NOT NULL"))
    return db.info["seller_pickup_history_available"]


def legacy_address_changed(delivery, order):
    """Keep a later, unproven location out of older driver records."""
    if (not delivery or not order or not order.created_at
            or delivery.status not in {"CANCELLED", "DELIVERED", "RETURNED"}):
        return False
    db = object_session(delivery)
    if not _history_available(db):
        return False
    return db.scalar(text("""
        SELECT EXISTS (SELECT FROM public.shop_pickup_address_history
                       WHERE shop_id=:shop AND confirmed_at > :placed)
        """), {"shop": delivery.shop_id, "placed": _utc(order.created_at)})
