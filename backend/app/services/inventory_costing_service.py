"""Proof of physical pickup, kept separate from checkout reservations."""

import json

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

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


def record_external_handoff(db, parcel, event):
    """Issue reserved physical lots against a real carrier HANDOFF, never a Driver event."""
    from fastapi import HTTPException
    from app.services.external_fulfillment import require_test
    require_test()
    if parcel.fulfillment_method != 'EXTERNAL' or event.parcel_id != parcel.id or event.action != 'HANDOFF':
        raise HTTPException(409, 'Thiếu bằng chứng bàn giao hãng của đúng kiện.')
    lines = list(db.scalars(select(OrderItem).where(OrderItem.order_id==parcel.order_id,OrderItem.shop_id==parcel.shop_id)))
    if not lines:
        raise HTTPException(409, 'Kiện chưa có dòng hàng để đối chiếu xuất kho.')
    for line in lines:
        saved=line.inventory_reservation
        if not isinstance(saved,dict) or saved.get('released') or saved.get('source') not in {'BATCH','VARIANT','PRE_ORDER'}:
            raise HTTPException(409, 'Nguồn giữ kho cần đối soát trước khi bàn giao hãng.')
        if saved['source']=='BATCH':
            booked=saved.get('lots')
            if (not isinstance(booked,list) or not booked
                    or any(not isinstance(lot,dict) or type(lot.get('batch_id')) is not int or lot['batch_id']<=0
                           or type(lot.get('quantity')) is not int or lot['quantity']<=0 for lot in booked)
                    or len({lot['batch_id'] for lot in booked})!=len(booked)
                    or sum(lot['quantity'] for lot in booked)!=line.quantity or saved.get('stock_quantity')!=line.quantity):
                raise HTTPException(409, 'Phân bổ lô giữ không khớp số lượng của dòng hàng.')
        elif saved.get('stock_quantity')!=(0 if saved['source']=='PRE_ORDER' else line.quantity):
            raise HTTPException(409, 'Số lượng giữ kho không khớp dòng hàng.')
    lots = allocation(db, parcel)
    # Legacy quantity-only inventory has no costed lots. Its cost remains unknown.
    if not lots:
        return
    if not external_issue_schema_ready(db):
        raise HTTPException(503, 'Chưa đủ schema chứng từ xuất kho cho hãng; giữ nguyên kiện để đối soát.')
    evidence = f'external-handoff:{event.id}'
    proof = confirmed(db, parcel.id)
    if proof is None:
        confirm(db, parcel.id, event.actor_id, evidence, lots)
    elif proof['allocation'] != lots or proof['evidence_ref'] != evidence:
        raise HTTPException(409, 'Phân bổ lô đã có chứng từ xuất kho khác.')
    for lot in lots:
        try:
            issued=db.execute(text("""
            INSERT INTO inventory_issues(order_item_id,batch_id,parcel_id,external_handoff_event_id,quantity,unit_cost)
            SELECT :item_id,b.id,:parcel,:event,:quantity,d.unit_cost
            FROM inventory_batches b JOIN order_items i ON i.id=:item_id AND i.variant_id=b.variant_id
            LEFT JOIN inventory_lot_details d ON d.batch_id=b.id
            WHERE b.id=:batch_id
            RETURNING order_item_id,batch_id
            """), {**lot, 'parcel': parcel.id, 'event': event.id}).first()
        except DBAPIError as error:
            if getattr(error.orig,'sqlstate',None)=='PCST1':
                db.rollback()
                raise HTTPException(409, 'Giá vốn của lô không hợp lệ; cần đối soát trước khi bàn giao hãng.') from None
            raise
        if issued is None:
            raise HTTPException(409, 'Lô giữ không còn khớp SKU; chưa ghi nhận bàn giao hãng.')


def external_issue_schema_ready(db):
    if db.get_bind().dialect.name != 'postgresql':
        return False
    if not db.scalar(text("""
        SELECT to_regclass('public.inventory_issues') IS NOT NULL
          AND to_regclass('public.inventory_lot_details') IS NOT NULL
          AND to_regclass('public.inventory_pickup_confirmations') IS NOT NULL
    """)):
        return False
    return bool(db.scalar(text("""
        SELECT EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('public.inventory_issues')
          AND attname='external_handoff_event_id' AND NOT attisdropped)
        AND EXISTS(SELECT FROM pg_constraint WHERE conrelid=to_regclass('public.inventory_issues')
          AND conname='fk_inventory_external_handoff' AND contype='f' AND convalidated
          AND confrelid=to_regclass('public.external_shipment_events'))
        AND EXISTS(SELECT FROM pg_constraint WHERE conrelid=to_regclass('public.inventory_issues')
          AND conname='ck_inventory_issue_one_handoff' AND contype='c' AND convalidated)
        AND (SELECT count(*)=6 FROM pg_trigger WHERE NOT tgisinternal AND tgenabled IN ('O','A') AND
            (tgrelid=to_regclass('public.inventory_issues') AND tgname='protect_external_inventory_issue'
             OR tgrelid=to_regclass('public.inventory_lot_details') AND tgname='protect_inventory_cost_source'
             OR tgrelid=to_regclass('public.inventory_pickup_confirmations') AND tgname='protect_inventory_cost_source'
             OR tgrelid IN (to_regclass('public.inventory_issues'),to_regclass('public.inventory_lot_details'),to_regclass('public.inventory_pickup_confirmations'))
               AND tgname='protect_inventory_cost_truncate'))
        AND has_table_privilege('flower_commercial_api','public.inventory_issues','SELECT')
        AND has_table_privilege('flower_commercial_api','public.inventory_issues','INSERT')
        AND has_table_privilege('flower_commercial_api','public.inventory_pickup_confirmations','SELECT')
        AND has_table_privilege('flower_commercial_api','public.inventory_pickup_confirmations','INSERT')
        AND has_table_privilege('flower_commercial_api','public.inventory_lot_details','SELECT')
        AND has_function_privilege('flower_commercial_api',to_regprocedure('public.protect_external_inventory_issue()'),'EXECUTE')
        AND has_function_privilege('flower_commercial_api',to_regprocedure('public.protect_inventory_cost_source()'),'EXECUTE')
        AND has_function_privilege('flower_commercial_api',to_regprocedure('public.external_stock_issue_complete(integer,integer)'),'EXECUTE')
        AND has_function_privilege('flower_commercial_api',to_regprocedure('public.require_external_issue_completion()'),'EXECUTE')
        AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.order_items')
          AND tgname='protect_external_order_item_history' AND tgenabled IN ('O','A'))
        AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.order_items')
          AND tgname='require_external_release_completion' AND tgenabled IN ('O','A') AND tgdeferrable AND tginitdeferred)
        AND EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.external_shipment_events')
          AND tgname='require_external_issue_completion' AND tgenabled IN ('O','A') AND tgdeferrable AND tginitdeferred)
        AND NOT has_table_privilege('flower_commercial_api','public.inventory_issues','UPDATE,DELETE,TRUNCATE')
        AND NOT has_table_privilege('flower_commercial_api','public.inventory_lot_details','UPDATE,DELETE,TRUNCATE')
        AND NOT has_table_privilege('flower_commercial_api','public.inventory_pickup_confirmations','UPDATE,DELETE,TRUNCATE')
    """)))
