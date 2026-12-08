"""Proof of physical pickup, kept separate from checkout reservations."""

import json

from sqlalchemy import select, text

from app.config import settings
from app.models import OrderItem


def enabled(db):
    return (settings.commercial_live and not settings.recovery_mode and db.get_bind().dialect.name == "postgresql"
            and db.scalar(text("SELECT to_regclass('public.inventory_issues') IS NOT NULL AND to_regclass('public.cod_failed_advance_events') IS NOT NULL")))


def allocation(db, parcel):
    lines = db.scalars(select(OrderItem).where(OrderItem.order_id == parcel.order_id,
                      OrderItem.shop_id == parcel.shop_id).order_by(OrderItem.id)).all()
    result = []
    for line in lines:
        reservation = line.inventory_reservation or {}
        if reservation.get("source") != "BATCH" or reservation.get("released"):
            continue
        for lot in sorted(reservation["lots"], key=lambda value: value["batch_id"]):
            result.append({"item_id": line.id, "batch_id": lot["batch_id"], "quantity": lot["quantity"]})
    return result


def confirmed(db, parcel_id):
    return db.execute(text("""
        SELECT allocation, evidence_ref FROM inventory_pickup_confirmations WHERE parcel_id=:parcel
    """), {"parcel": parcel_id}).mappings().first()


def confirm(db, parcel_id, actor_id, evidence, lots):
    from app.commercial_cod import require_resource
    require_resource(db, 'parcel', parcel_id)
    db.execute(text("""
        INSERT INTO inventory_pickup_confirmations(parcel_id,actor_id,evidence_ref,allocation)
        VALUES (:parcel,:actor,:evidence,CAST(:allocation AS jsonb))
    """), {"parcel": parcel_id, "actor": actor_id, "evidence": evidence, "allocation": json.dumps(lots)})


def record_pickup(db, parcel, event):
    from app.commercial_cod import require_order
    if parcel is not None:
        require_order(db, parcel.order_id)
    if not parcel or not enabled(db):
        return
    proof = confirmed(db, parcel.id)
    if proof is None:
        return
    db.flush()
    lots = allocation(db, parcel)
    if proof["allocation"] != lots:
        return
    for lot in lots:
        db.execute(text("""
            INSERT INTO inventory_issues(order_item_id,batch_id,parcel_id,pickup_event_id,quantity,unit_cost)
            SELECT :item_id,b.id,:parcel,:event,:quantity,d.unit_cost
            FROM inventory_batches b JOIN order_items i ON i.id=:item_id AND i.variant_id=b.variant_id
            LEFT JOIN inventory_lot_details d ON d.batch_id=b.id
            WHERE b.id=:batch_id
            ON CONFLICT (order_item_id,batch_id) DO NOTHING
        """), {**lot, "parcel": parcel.id, "event": event.id})
