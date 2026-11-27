"""Database-unique signed callback identity and a minimized history of observations."""
from sqlalchemy import literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models import Delivery, DeliveryEvent, GrabWebhookEvent, GrabWebhookObservation


def insert_event(dialect):
    return {"sqlite": sqlite_insert, "postgresql": pg_insert}[dialect](GrabWebhookEvent)


def upgrade_webhook_log(connection):
    GrabWebhookEvent.__table__.create(connection, checkfirst=True)
    GrabWebhookObservation.__table__.create(connection, checkfirst=True)
    legacy = select(literal("id:") + Delivery.last_webhook_id, Delivery.provider_delivery_id, Delivery.id,
                    literal("LEGACY")).where(Delivery.provider == "GRABEXPRESS", Delivery.last_webhook_id.is_not(None),
                                            Delivery.provider_delivery_id.is_not(None))
    connection.execute(insert_event(connection.dialect.name).from_select(
        ["event_key", "booking_id", "delivery_id", "disposition"], legacy
    ).on_conflict_do_nothing(index_elements=["event_key"]))
    different_booking = select(Delivery.id).where(Delivery.provider == "GRABEXPRESS",
        literal("id:") + Delivery.last_webhook_id == GrabWebhookEvent.event_key,
        Delivery.provider_delivery_id != GrabWebhookEvent.booking_id).exists()
    connection.execute(GrabWebhookEvent.__table__.update().where(GrabWebhookEvent.payload_digest.is_(None),
                       different_booking).values(disposition="LEGACY_CONFLICT"))
    # Old cancellation-review records may retain an ID older than the last-webhook field.
    old_reviews = connection.execute(select(Delivery.provider_delivery_id, Delivery.id, DeliveryEvent.metadata_json)
        .join(DeliveryEvent, DeliveryEvent.delivery_id == Delivery.id).where(Delivery.provider == "GRABEXPRESS",
        Delivery.provider_delivery_id.is_not(None), DeliveryEvent.event_type == "PROVIDER_CANCEL_REVIEW"))
    for booking_id, delivery_id, metadata in old_reviews:
        event_id = (metadata or {}).get("event_id")
        if type(event_id) in (int, str) and 0 < len(str(event_id)) <= 160:
            key = "id:" + str(event_id)
            connection.execute(insert_event(connection.dialect.name).values(event_key=key, booking_id=booking_id,
                delivery_id=delivery_id, disposition="LEGACY").on_conflict_do_nothing(index_elements=["event_key"]))
            conflict = (GrabWebhookEvent.event_key == key, GrabWebhookEvent.booking_id != booking_id,
                        GrabWebhookEvent.payload_digest.is_(None))
            connection.execute(GrabWebhookEvent.__table__.update().where(*conflict).values(disposition="LEGACY_CONFLICT"))


def claim(db, event_key, booking_id, delivery_id, digest):
    stmt = insert_event(db.get_bind().dialect.name).values(event_key=event_key, booking_id=booking_id,
        delivery_id=delivery_id, payload_digest=digest, disposition="NEW").on_conflict_do_nothing(
        index_elements=["event_key"])
    db.execute(stmt)
    return db.scalar(select(GrabWebhookEvent).where(GrabWebhookEvent.event_key == event_key).with_for_update())


def cancellation_on_hold(db, delivery_id):
    return db.scalar(select(GrabWebhookEvent.event_key).where(GrabWebhookEvent.delivery_id == delivery_id,
                     GrabWebhookEvent.disposition == "CANCEL_RECONCILIATION").limit(1))


def record(db, event, booking_id, delivery_id, digest, status, disposition, *, update=True):
    if update:
        event.disposition = disposition
        event.delivery_id = delivery_id
    db.add(GrabWebhookObservation(event_key=event.event_key, booking_id=booking_id, delivery_id=delivery_id,
                                 payload_digest=digest, provider_status=status, disposition=disposition))
    db.commit()
