"""Genuine carrier handoff issues reserved lots once, with immutable cost proof."""
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import pytest
from sqlalchemy import select,func,text
from app.models import InventoryBatch,OrderItem,SellerOrder,DeliveryEvent,DeliveryJob,WalletTransaction,SellerSettlement
from app.external_shipping_models import ExternalShipmentEvent as Event
from app.admin_operations_models import OperationNotification
from app.services.inventory_costing_service import external_issue_schema_ready
from test_external_lifecycle import lifecycle,setup_order,action,handoff,path
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog

@pytest.fixture
def stock(lifecycle):
    from test_marketplace_postgres_migrations import script
    client,sessions,_,actor,base=lifecycle
    raw=['inventory_issues','inventory_pickup_confirmations','inventory_movements','inventory_lot_details','inventory_suppliers','inventory_period_expenses']
    try:
        with sessions.begin() as db:
            script(db,'20261130_inventory_costing_test.up.sql');script(db,'20261130_inventory_verified_issue.up.sql')
            # Simulate existing broad bootstrap grants; the final migration must revoke dangerous source writes.
            db.execute(text('GRANT SELECT,INSERT,UPDATE,DELETE,TRUNCATE ON inventory_issues,inventory_pickup_confirmations,inventory_lot_details TO flower_commercial_api'))
            script(db,'20261215_external_stock_issue.up.sql');script(db,'20261215_external_stock_issue.up.sql')
            db.execute(text('GRANT SELECT ON inventory_batches TO flower_commercial_api'))
            batch=InventoryBatch(variant_id=1,batch_code='CARRIER-TEST-LOT',quantity=20,available_quantity=20,status='ACTIVE',
                received_at=datetime.now(timezone.utc).replace(tzinfo=None),expires_at=datetime.fromisoformat(base['external_dispatch_date']).date()+timedelta(days=10))
            db.add(batch);db.flush();bid=batch.id
            supplier=db.scalar(text("INSERT INTO inventory_suppliers(shop_id,code,name) VALUES(1,'CARRIER_TEST','Nhà cung cấp TEST') RETURNING id"))
            db.execute(text("INSERT INTO inventory_lot_details(batch_id,supplier_id,receipt_ref,unit_cost,shelf_policy) VALUES(:bid,:supplier,'CARRIER-RECEIPT',25000,'FEFO')"),dict(bid=bid,supplier=supplier))
            assert external_issue_schema_ready(db)
        yield lifecycle,bid
    finally:
        with sessions.begin() as db:
            for name in raw:db.execute(text('DROP TABLE IF EXISTS '+name))

def packed(target):
    oid,pid=setup_order(target);client,_,_,actor,_=target;actor[0]=3
    for name in ('CONFIRM','PREPARE','PACK'):assert action(client,pid,name)[0].status_code==200
    return oid,pid

def assert_unchanged(sessions,pid,bid):
    with sessions() as db:
        assert db.get(SellerOrder,pid).status=='READY'
        assert db.scalar(select(func.count()).select_from(Event))==3
        assert db.scalar(select(func.count()).select_from(OperationNotification))==3
        assert db.scalar(text('SELECT count(*) FROM inventory_pickup_confirmations'))==db.scalar(text('SELECT count(*) FROM inventory_issues'))==0
        assert db.get(InventoryBatch,bid).available_quantity==19
        assert db.scalar(select(func.count()).select_from(DeliveryJob))==0

def test_real_handoff_records_exact_lot_cost_and_replay_does_not_issue_twice(stock):
    target,bid=stock;client,sessions,_,actor,_=target;_,pid=setup_order(target)
    response,payload=handoff(target,pid);event_id=response.json()['event_id']
    assert client.post(path(pid)+'/events',json=payload).json()['replayed'] is True
    with sessions() as db:
        row=db.execute(text('SELECT * FROM inventory_issues')).mappings().one()
        assert row['pickup_event_id'] is None and row['external_handoff_event_id']==event_id
        assert row['batch_id']==bid and row['quantity']==1 and row['unit_cost']==25000
        assert db.get(InventoryBatch,bid).available_quantity==19
        assert db.scalar(text('SELECT count(*) FROM inventory_pickup_confirmations'))==1
        assert db.scalar(select(func.count()).select_from(DeliveryEvent))==db.scalar(select(func.count()).select_from(DeliveryJob))==0
        assert db.scalar(select(func.count()).select_from(SellerSettlement))==db.scalar(select(func.count()).select_from(WalletTransaction))==0

def test_uncosted_physical_lot_stays_unknown_in_issue_snapshot(lifecycle):
    from test_marketplace_postgres_migrations import script
    # Use the same actual DDL/flow; no fake cost or financial receipt.
    client,sessions,_,actor,base=lifecycle
    names=['inventory_issues','inventory_pickup_confirmations','inventory_movements','inventory_lot_details','inventory_suppliers','inventory_period_expenses']
    try:
        with sessions.begin() as db:
            for name in ('20261130_inventory_costing_test.up.sql','20261130_inventory_verified_issue.up.sql','20261215_external_stock_issue.up.sql'):script(db,name)
            db.add(InventoryBatch(variant_id=1,batch_code='UNKNOWN-COST',quantity=20,available_quantity=20,status='ACTIVE',expires_at=datetime.fromisoformat(base['external_dispatch_date']).date()+timedelta(days=10)))
        _,pid=setup_order(lifecycle);handoff(lifecycle,pid)
        with sessions.begin() as db:
            assert db.execute(text('SELECT unit_cost,pickup_event_id,external_handoff_event_id FROM inventory_issues')).one()==(None,None,4)
            # Later cost discovery is append-only; it must not rewrite the issue or strand genuine customer receipt.
            supplier=db.scalar(text("INSERT INTO inventory_suppliers(shop_id,code,name) VALUES(1,'LATE_TEST','Chứng từ đến muộn TEST') RETURNING id"))
            batch=db.scalar(select(InventoryBatch.id))
            db.execute(text("INSERT INTO inventory_lot_details(batch_id,supplier_id,receipt_ref,unit_cost,shelf_policy) VALUES(:batch,:supplier,'LATE-COST',25000,'FEFO')"),dict(batch=batch,supplier=supplier))
        actor[0]=2;current=client.get(path(pid)).json()
        assert 'RECEIVE' in current['actions'] and current['receipt_blocked_reason'] is None
        received,_=action(client,pid,'RECEIVE',handoff_event_id=current['handoff_event_id'],receipt_lines=current['receipt_lines'])
        assert received.status_code==200,received.text
        with sessions() as db:assert db.scalar(text('SELECT unit_cost FROM inventory_issues')) is None
    finally:
        with sessions.begin() as db:
            for name in names:db.execute(text('DROP TABLE IF EXISTS '+name))

@pytest.mark.parametrize('corruption',['empty','missing','released','excess','duplicate','missing_batch','foreign_variant'])
def test_bad_allocation_aborts_handoff_atomically(stock,corruption):
    target,bid=stock;client,sessions,_,actor,_=target;_,pid=packed(target)
    with sessions.begin() as db:
        # Historical corruption fixture only; current runtime must be unable to perform these rewrites.
        db.execute(text('ALTER TABLE order_items DISABLE TRIGGER protect_external_order_item_history'))
        db.execute(text('ALTER TABLE order_items DISABLE TRIGGER require_external_release_completion'))
        item=db.scalar(select(OrderItem));saved=dict(item.inventory_reservation)
        if corruption=='empty':saved['lots']=[]
        if corruption=='missing':saved.pop('lots')
        if corruption=='released':saved['released']=True
        if corruption=='excess':saved['lots']=[dict(batch_id=bid,quantity=2)]
        if corruption=='duplicate':saved['lots']=[dict(batch_id=bid,quantity=1),dict(batch_id=bid,quantity=1)]
        if corruption=='missing_batch':saved['lots']=[dict(batch_id=999999,quantity=1)]
        if corruption=='foreign_variant':
            foreign=InventoryBatch(variant_id=3,batch_code='FOREIGN-LOT',quantity=2,available_quantity=2,status='ACTIVE',expires_at=datetime.now(timezone.utc).date()+timedelta(days=30));db.add(foreign);db.flush()
            saved['lots']=[dict(batch_id=foreign.id,quantity=1)]
        item.inventory_reservation=saved
        db.flush()
        db.execute(text('ALTER TABLE order_items ENABLE TRIGGER protect_external_order_item_history'))
        db.execute(text('ALTER TABLE order_items ENABLE TRIGGER require_external_release_completion'))
    response,_=action(client,pid,'HANDOFF',carrier='GHTK',tracking_code='TEST-'+uuid4().hex[:12].upper())
    assert response.status_code==409,response.text
    assert_unchanged(sessions,pid,bid)

@pytest.mark.parametrize('prerequisite',['column','trigger','cost_trigger','truncate_trigger','acl','select','insert','execute','completion_trigger','completion_function'])
def test_partial_schema_or_mutable_proof_hides_handoff_and_rejects_direct_post(stock,prerequisite):
    target,bid=stock;client,sessions,_,actor,_=target;_,pid=packed(target)
    with sessions.begin() as db:
        if prerequisite=='column':db.execute(text('ALTER TABLE inventory_issues DROP COLUMN external_handoff_event_id'))
        if prerequisite=='trigger':db.execute(text('ALTER TABLE inventory_issues DISABLE TRIGGER protect_external_inventory_issue'))
        if prerequisite=='cost_trigger':db.execute(text('ALTER TABLE inventory_lot_details DISABLE TRIGGER protect_inventory_cost_source'))
        if prerequisite=='truncate_trigger':db.execute(text('ALTER TABLE inventory_pickup_confirmations DISABLE TRIGGER protect_inventory_cost_truncate'))
        if prerequisite=='acl':db.execute(text('GRANT UPDATE ON inventory_pickup_confirmations TO flower_commercial_api'))
        if prerequisite=='select':db.execute(text('REVOKE SELECT ON inventory_lot_details FROM flower_commercial_api'))
        if prerequisite=='insert':db.execute(text('REVOKE INSERT ON inventory_issues FROM flower_commercial_api'))
        if prerequisite=='execute':db.execute(text('REVOKE EXECUTE ON FUNCTION protect_external_inventory_issue() FROM flower_commercial_api'))
        if prerequisite=='completion_trigger':db.execute(text('ALTER TABLE external_shipment_events DISABLE TRIGGER require_external_issue_completion'))
        if prerequisite=='completion_function':db.execute(text('DROP FUNCTION public.external_stock_issue_complete(integer,integer)'))
    capability=client.get(path(pid)).json()
    assert 'HANDOFF' not in capability['actions'] and capability['handoff_blocked_reason']
    response,_=action(client,pid,'HANDOFF',carrier='GHTK',tracking_code='TEST-'+uuid4().hex[:12].upper())
    assert response.status_code==503,response.text
    assert_unchanged(sessions,pid,bid)

def test_runtime_and_owner_cannot_rewrite_or_truncate_cost_allocation_and_issue(stock):
    from test_marketplace_postgres_migrations import script
    target,_=stock;client,sessions,_,_,_=target;_,pid=setup_order(target);handoff(target,pid)
    with sessions() as db:
        for table,column in [('inventory_issues','quantity'),('inventory_pickup_confirmations','evidence_ref'),('inventory_lot_details','unit_cost')]:
            for query in (f'UPDATE {table} SET {column}={column}',f'DELETE FROM {table}',f'TRUNCATE {table} CASCADE'):
                with pytest.raises(Exception,match='permission denied'):
                    db.execute(text('SET LOCAL ROLE flower_commercial_api'));db.execute(text(query))
                db.rollback()
                with pytest.raises(Exception,match='append-only'):
                    db.execute(text(query))
                db.rollback()
        with pytest.raises(Exception,match='history'):script(db,'20261215_external_stock_issue.down.sql')
        db.rollback()

def test_runtime_cannot_forge_handoff_cost_quantity_or_internal_proof(stock):
    target,bid=stock;_,sessions,_,_,_=target;_,pid=setup_order(target);handoff(target,pid)
    with sessions() as db:
        item=db.scalar(select(OrderItem))
        for patch,expected in ((dict(quantity=2),'quantity/cost'),(dict(cost=0),'quantity/cost'),
                (dict(event=1),'Genuine external handoff'),(dict(event=None),'External inventory cannot'),
                (dict(pickup=999),'Genuine external handoff')):
            values=dict(item=item.id,batch=bid,pid=pid,event=4,pickup=None,quantity=1,cost=25000)|patch
            with pytest.raises(Exception,match=expected):
                db.execute(text('SET LOCAL ROLE flower_commercial_api'))
                db.execute(text('INSERT INTO inventory_issues(order_item_id,batch_id,parcel_id,pickup_event_id,external_handoff_event_id,quantity,unit_cost) VALUES(:item,:batch,:pid,:pickup,:event,:quantity,:cost)'),values)
            db.rollback()
        assert db.scalar(text('SELECT count(*) FROM inventory_issues'))==1

def test_existing_internal_issue_keeps_real_driver_source(stock):
    from test_catalog_verified_sales_search import sale
    target,bid=stock;_,sessions,_,_,_=target
    with sessions.begin() as db:
        _,_,parcels=sale(db,((1,1,1),));parcel,_,job,_=parcels[0]
        item=db.scalar(select(OrderItem).where(OrderItem.order_id==parcel.order_id))
        event=db.scalar(select(DeliveryEvent).where(DeliveryEvent.delivery_job_id==job.id).order_by(DeliveryEvent.id))
        db.execute(text("INSERT INTO inventory_pickup_confirmations(parcel_id,actor_id,evidence_ref,allocation) VALUES(:pid,3,'INTERNAL-PROOF','[]')"),dict(pid=parcel.id))
        db.execute(text('INSERT INTO inventory_issues(order_item_id,batch_id,parcel_id,pickup_event_id,quantity,unit_cost) VALUES(:item,:batch,:pid,:event,1,25000)'),dict(item=item.id,batch=bid,pid=parcel.id,event=event.id))
        assert db.execute(text('SELECT pickup_event_id,external_handoff_event_id FROM inventory_issues')).one()==(event.id,None)

@pytest.mark.parametrize('partial',[False,True])
def test_direct_runtime_handoff_cannot_commit_zero_or_partial_issue_proof(stock,partial):
    import json
    from app.models import CartItem
    target,bid=stock;_,sessions,_,_,base=target
    if partial:
        with sessions.begin() as db:
            first=db.get(InventoryBatch,bid);first.quantity=first.available_quantity=1
            next_batch=InventoryBatch(variant_id=1,batch_code='SECOND-ISSUE-LOT',quantity=19,available_quantity=19,status='ACTIVE',
                expires_at=datetime.fromisoformat(base['external_dispatch_date']).date()+timedelta(days=11))
            db.add(next_batch);db.flush()
            supplier=db.scalar(text('SELECT supplier_id FROM inventory_lot_details LIMIT 1'))
            db.execute(text("INSERT INTO inventory_lot_details(batch_id,supplier_id,receipt_ref,unit_cost,shelf_policy) VALUES(:bid,:supplier,'SECOND-LOT',30000,'FEFO')"),dict(bid=next_batch.id,supplier=supplier))
            db.scalar(select(CartItem)).quantity=2
    _,pid=packed(target)
    with pytest.raises(Exception,match='complete immutable stock issue proof'):
        with sessions.begin() as db:
            from app.services.inventory_costing_service import allocation
            lots=allocation(db,db.get(SellerOrder,pid))
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            eid=db.scalar(text("INSERT INTO external_shipment_events(parcel_id,actor_id,revision,action,state,reason,carrier,tracking_code,idempotency_key,request_fingerprint) VALUES(:pid,3,4,'HANDOFF','IN_TRANSIT','Fixture direct SQL','GHTK','DEFERRED-TEST',:key,:hash) RETURNING id"),dict(pid=pid,key=uuid4().hex,hash='a'*64))
            if partial:
                assert len(lots)==2
                db.execute(text('INSERT INTO inventory_pickup_confirmations(parcel_id,actor_id,evidence_ref,allocation) VALUES(:pid,3,:evidence,CAST(:lots AS jsonb))'),dict(pid=pid,evidence=f'external-handoff:{eid}',lots=json.dumps(lots)))
                db.execute(text('INSERT INTO inventory_issues(order_item_id,batch_id,parcel_id,external_handoff_event_id,quantity,unit_cost) VALUES(:item,:batch,:pid,:eid,1,25000)'),dict(item=lots[0]['item_id'],batch=bid,pid=pid,eid=eid))
    with sessions() as db:
        assert db.get(SellerOrder,pid).status=='READY'
        assert db.scalar(select(func.count()).select_from(Event))==3
        assert db.scalar(text('SELECT count(*) FROM inventory_issues'))==db.scalar(text('SELECT count(*) FROM inventory_pickup_confirmations'))==0

def test_nonfinite_historical_cost_blocks_handoff_without_rewriting_history(stock):
    target,bid=stock;client,sessions,_,_,_=target;_,pid=packed(target)
    # Simulate old source data on this disposable fixture; restore protection before exercising the API.
    with sessions.begin() as db:
        db.execute(text('ALTER TABLE inventory_lot_details DISABLE TRIGGER protect_inventory_cost_source'))
        db.execute(text("UPDATE inventory_lot_details SET unit_cost='NaN' WHERE batch_id=:bid"),dict(bid=bid))
        db.execute(text('ALTER TABLE inventory_lot_details ENABLE TRIGGER protect_inventory_cost_source'))
    response,_=action(client,pid,'HANDOFF',carrier='GHTK',tracking_code='TEST-NONFINITE')
    assert response.status_code==409,response.text
    assert_unchanged(sessions,pid,bid)
    with sessions() as db:assert str(db.scalar(text('SELECT unit_cost FROM inventory_lot_details')))=='NaN'

def test_older_unproven_handoff_stays_readable_and_cannot_complete_receipt(stock):
    from app.models import Order
    target,bid=stock;client,sessions,_,actor,_=target;oid,pid=packed(target)
    # Model a prior TEST revision's handoff without manufacturing stock/cost evidence.
    with sessions.begin() as db:
        db.execute(text('ALTER TABLE external_shipment_events DISABLE TRIGGER require_external_issue_completion'))
        eid=db.scalar(text("INSERT INTO external_shipment_events(parcel_id,actor_id,revision,action,state,reason,carrier,tracking_code,idempotency_key,request_fingerprint) VALUES(:pid,3,4,'HANDOFF','IN_TRANSIT','Older TEST fixture report','GHTK','OLD-UNPROVEN',:key,:hash) RETURNING id"),dict(pid=pid,key=uuid4().hex,hash='c'*64))
        db.get(SellerOrder,pid).status=db.get(Order,oid).status='DELIVERING'
    with sessions.begin() as db:db.execute(text('ALTER TABLE external_shipment_events ENABLE TRIGGER require_external_issue_completion'))
    actor[0]=2;capability=client.get(path(pid)).json()
    assert 'RECEIVE' not in capability['actions'] and 'DISPUTE' in capability['actions'] and capability['receipt_blocked_reason']
    response,_=action(client,pid,'RECEIVE',handoff_event_id=eid,receipt_lines=capability['receipt_lines'])
    assert response.status_code==409,response.text
    with sessions() as db:
        assert db.get(SellerOrder,pid).status=='DELIVERING'
        assert db.scalar(select(func.count()).select_from(Event))==4
        assert db.scalar(text('SELECT count(*) FROM inventory_issues'))==0

def test_runtime_cannot_rewrite_or_remove_original_external_reservations(stock):
    target,bid=stock;_,sessions,_,_,_=target;_,pid=packed(target)
    with sessions.begin() as db:db.execute(text('GRANT INSERT,UPDATE,DELETE ON order_items TO flower_commercial_api'))
    with sessions() as db:
        queries=["UPDATE order_items SET inventory_reservation=json_build_object('source','VARIANT','stock_quantity',quantity)",
            "UPDATE order_items SET inventory_reservation=json_build_object('source','PRE_ORDER','stock_quantity',0)",
            'UPDATE order_items SET quantity=quantity+1','DELETE FROM order_items',
            "INSERT INTO order_items SELECT (jsonb_populate_record(NULL::public.order_items,to_jsonb(i)||jsonb_build_object('id',999999))).* FROM order_items i"]
        for query in queries:
            with pytest.raises(Exception,match='immutable'):
                db.execute(text('SET LOCAL ROLE flower_commercial_api'));db.execute(text(query))
            db.rollback()
    assert_unchanged(sessions,pid,bid)

def test_runtime_cannot_move_internal_line_into_existing_external_manifest(stock):
    from test_catalog_verified_sales_search import sale
    target,_=stock;_,sessions,_,_,_=target;oid,_=packed(target)
    with sessions.begin() as db:
        internal,_,_=sale(db,((1,1,1),))
        line=db.scalar(select(OrderItem).where(OrderItem.order_id==internal.id));line_id=line.id
        db.execute(text('GRANT UPDATE ON order_items TO flower_commercial_api'))
    with sessions() as db:
        with pytest.raises(Exception,match='immutable'):
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.execute(text('UPDATE order_items SET order_id=:external WHERE id=:line'),dict(external=oid,line=line_id))
        db.rollback()
        assert db.get(OrderItem,line_id).order_id!=oid

@pytest.mark.parametrize('fake_cancel',[False,True,'spoof_order_status'])
def test_released_flag_requires_real_pre_handoff_cancel_and_paid_refund_evidence(stock,fake_cancel):
    target,bid=stock;_,sessions,_,_,_=target;_,pid=packed(target)
    with sessions.begin() as db:db.execute(text('GRANT UPDATE ON order_items TO flower_commercial_api'))
    with pytest.raises(Exception,match='full original-payment refund|cancelled parcel before handoff'):
        with sessions.begin() as db:
            if fake_cancel:db.get(SellerOrder,pid).status='CANCELLED';db.flush()
            if fake_cancel=='spoof_order_status':
                from app.models import Order
                db.get(Order,db.get(SellerOrder,pid).order_id).payment_status='CANCELLED';db.flush()
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.execute(text("UPDATE order_items SET inventory_reservation=(inventory_reservation::jsonb||jsonb_build_object('released',true))::json"))
    assert_unchanged(sessions,pid,bid)

def test_unpaid_batch_cancel_releases_original_lots_once_without_changing_allocation(stock):
    target,bid=stock;client,sessions,_,actor,_=target;oid,pid=setup_order(target,capture=False)
    with sessions() as db:before=dict(db.scalar(select(OrderItem)).inventory_reservation)
    actor[0]=2;cancel=client.post(f'/orders/{oid}/cancel');assert cancel.status_code==200,cancel.text
    assert client.post(f'/orders/{oid}/cancel').status_code==409
    with sessions() as db:
        assert db.scalar(select(OrderItem)).inventory_reservation==before|{'released':True}
        assert db.get(InventoryBatch,bid).available_quantity==20 and db.get(SellerOrder,pid).status=='CANCELLED'
