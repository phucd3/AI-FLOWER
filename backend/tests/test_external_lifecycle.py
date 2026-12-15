"""Real isolated PostgreSQL lifecycle; mocked provider boundary, no carrier call."""
from uuid import uuid4
import pytest
from sqlalchemy import select,func,text
from app.models import User,Order,SellerOrder,DeliveryJob,WalletTransaction,SellerSettlement,FinancialCase
from app.admin_operations_models import OperationNotification
from app.external_shipping_models import ExternalShipmentEvent as Event
from app.services import payos_orders
from app.services.payment_providers import PaymentObservation,PaymentStatus
from app.api.external_shipping import ShipmentActionIn
from test_external_checkout import checkout,quote_and_checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog

@pytest.fixture
def lifecycle(checkout):
    from test_marketplace_postgres_migrations import script
    client,sessions,engine,actor,base=checkout
    with sessions.begin() as db:
        script(db,'20261215_marketplace_admin.up.sql');script(db,'20261215_external_lifecycle.up.sql')
        script(db,'20261215_external_lifecycle.up.sql')  # replay retains constraints and history
        # Match existing runtime reads/parent locking; do not let missing fixture grants masquerade as business rejection.
        db.execute(text('GRANT SELECT ON users,sellers,seller_orders,orders,commercial_order_origin,payments,financial_cases,order_items TO flower_commercial_api'))
        db.execute(text('GRANT UPDATE(status) ON orders TO flower_commercial_api'))
    return checkout

def setup_order(target,*,capture=True):
    data,_,_,_=quote_and_checkout(target)
    if capture:
        with target[1]() as db:
            order=payos_orders.lock_order(db,data['id']);attempt=payos_orders.reserve_attempt(db,order)
            payos_orders.apply_observation(db,order,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-LIFECYCLE-'+str(order.id)));db.commit()
    return data['id'],data['seller_orders'][0]['id']

def path(pid):return f'/orders/external/parcels/{pid}'

def action(client,pid,name,**patch):
    current=client.get(path(pid));assert current.status_code==200,current.text
    payload=dict(action=name,expected_revision=current.json()['revision'],reason='Thao tác trên fixture TEST',idempotency_key=uuid4().hex)|patch
    return client.post(path(pid)+'/events',json=payload),payload

def handoff(target,pid):
    client,_,_,actor,_=target;actor[0]=3
    for name in ('CONFIRM','PREPARE','PACK'):
        response,_=action(client,pid,name);assert response.status_code==200,response.text
    response,payload=action(client,pid,'HANDOFF',carrier='GHTK',tracking_code='TEST-'+uuid4().hex[:12].upper())
    assert response.status_code==200,response.text
    return response,payload

def test_lifecycle_reports_are_not_customer_receipt_and_inbox_is_exactly_once(lifecycle):
    client,sessions,_,actor,_=lifecycle;oid,pid=setup_order(lifecycle)
    response,payload=handoff(lifecycle,pid)
    assert response.json()['shipment']['state']=='IN_TRANSIT'
    repeat=client.post(path(pid)+'/events',json=payload);assert repeat.status_code==200 and repeat.json()['replayed']
    report,_=action(client,pid,'REPORT_DELIVERED');assert report.status_code==200,report.text
    with sessions() as db:
        assert db.get(SellerOrder,pid).status==db.get(Order,oid).status=='DELIVERING'
        assert db.scalar(select(func.count()).select_from(Event))==5
        assert db.scalar(select(func.count()).select_from(OperationNotification))==5
        assert db.scalar(select(func.count()).select_from(DeliveryJob))==0
        assert db.scalar(select(func.count()).select_from(SellerSettlement))==0
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0
        parcel=db.get(SellerOrder,pid);assert parcel.seller_confirmed_by==parcel.prepared_by==3
        assert parcel.seller_confirmed_at and parcel.prepared_at and parcel.preparation_due_at is None
    actor[0]=2;current=client.get(path(pid)).json()
    accepted,_=action(client,pid,'RECEIVE',handoff_event_id=current['handoff_event_id'],receipt_lines=current['receipt_lines'])
    assert accepted.status_code==200,accepted.text
    with sessions() as db:
        assert db.get(SellerOrder,pid).status==db.get(Order,oid).status=='DELIVERED'
        assert db.scalar(select(func.count()).select_from(SellerSettlement))==0
        notice=db.scalar(select(OperationNotification).where(OperationNotification.recipient_id==3))
        assert notice.external_event_id==accepted.json()['event_id'] and notice.audit_id is None

def test_unpaid_review_or_cancelled_order_cannot_start_lifecycle(lifecycle):
    client,sessions,_,actor,_=lifecycle;oid,pid=setup_order(lifecycle,capture=False);actor[0]=3
    response,_=action(client,pid,'CONFIRM');assert response.status_code==409
    actor[0]=2;assert client.post(f'/orders/{oid}/cancel').status_code==200
    actor[0]=3;assert action(client,pid,'CONFIRM')[0].status_code==409
    with sessions() as db:assert db.scalar(select(func.count()).select_from(Event))==0

def test_no_forged_role_or_foreign_parcel_and_no_order_status_bypass(lifecycle):
    client,sessions,_,actor,_=lifecycle;_,pid=setup_order(lifecycle)
    with sessions.begin() as db:db.add(User(id=4,role='CUSTOMER',status='ACTIVE',full_name='Khách khác',email='other@example.invalid',password_hash='TEST no login'))
    for user_id,expected in ((4,404),(1,403)):
        actor[0]=user_id;assert client.get(path(pid)).status_code==expected
        result=client.post(path(pid)+'/events',json=dict(action='CONFIRM',expected_revision=0,reason='Fixture kiểm quyền TEST',idempotency_key=uuid4().hex))
        assert result.status_code==expected
    actor[0]=2;assert action(client,pid,'CONFIRM')[0].status_code==409
    actor[0]=3
    assert action(client,pid,'RECEIVE',handoff_event_id=1,receipt_lines=[dict(order_item_id=1,quantity=1)])[0].status_code==409
    assert client.patch(f'/seller/orders/{pid}/status?status=READY').status_code==409

def test_stale_revision_replay_key_conflict_and_skipped_transition(lifecycle):
    client,_,_,actor,_=lifecycle;_,pid=setup_order(lifecycle);actor[0]=3
    assert action(client,pid,'PACK')[0].status_code==409
    result,payload=action(client,pid,'CONFIRM');assert result.status_code==200
    assert client.post(path(pid)+'/events',json=payload|dict(reason='Nội dung đã đổi TEST')).status_code==409
    assert action(client,pid,'PREPARE',expected_revision=0)[0].status_code==409
    assert client.post(path(pid)+'/events',json=payload).json()['replayed'] is True

@pytest.mark.parametrize('change',['missing','excess','foreign','wrong_handoff'])
def test_customer_receipt_must_identify_exact_handoff_and_all_quantities(lifecycle,change):
    client,sessions,_,actor,_=lifecycle;oid,pid=setup_order(lifecycle);handoff(lifecycle,pid);actor[0]=2
    current=client.get(path(pid)).json();lines=current['receipt_lines'];event=current['handoff_event_id']
    if change=='missing':lines=[]
    if change=='excess':lines=[dict(order_item_id=lines[0]['order_item_id'],quantity=2)]
    if change=='foreign':lines=[dict(order_item_id=999,quantity=1)]
    if change=='wrong_handoff':event+=100
    result,_=action(client,pid,'RECEIVE',handoff_event_id=event,receipt_lines=lines)
    assert result.status_code in (409,422),result.text
    with sessions() as db:assert db.get(Order,oid).status=='DELIVERING' and db.scalar(select(func.count()).select_from(Event))==4

def test_failure_return_and_dispute_do_not_refund_restock_or_settle(lifecycle):
    from app.models import ProductVariant
    client,sessions,_,actor,_=lifecycle;oid,pid=setup_order(lifecycle);handoff(lifecycle,pid)
    assert action(client,pid,'REPORT_FAILED')[0].status_code==200
    assert action(client,pid,'REPORT_RETURNED')[0].status_code==200
    actor[0]=2;assert action(client,pid,'RECEIVE',handoff_event_id=4,receipt_lines=[dict(order_item_id=1,quantity=1)])[0].status_code==409
    response,_=action(client,pid,'DISPUTE');assert response.status_code==200,response.text
    actor[0]=3;assert action(client,pid,'REPORT_DELIVERED')[0].status_code==409
    with sessions() as db:
        assert db.get(Order,oid).status=='DELIVERING' and db.get(ProductVariant,1).stock_quantity==19
        assert db.scalar(select(func.count()).select_from(SellerSettlement))==db.scalar(select(func.count()).select_from(WalletTransaction))==0

@pytest.mark.parametrize('patch',[dict(carrier='GHN'),dict(tracking_code='javascript:evil'),dict(tracking_code='AB'),dict(created_at='2099-01-01T00:00:00Z'),dict(receipt_lines=[dict(order_item_id=1,quantity=True)])])
def test_handoff_boundary_and_action_specific_fields(lifecycle,patch):
    client,_,_,actor,_=lifecycle;_,pid=setup_order(lifecycle);actor[0]=3
    for name in ('CONFIRM','PREPARE','PACK'):assert action(client,pid,name)[0].status_code==200
    response,_=action(client,pid,'HANDOFF',**(dict(carrier='GHTK',tracking_code='TEST-ABC123')|patch))
    assert response.status_code in (409,422)

def test_recovery_and_operational_guard_deny_every_lifecycle_writer(lifecycle,monkeypatch):
    from app.config import settings
    client,sessions,_,actor,_=lifecycle;_,pid=setup_order(lifecycle);actor[0]=3
    for key,expected in (('recovery_mode',503),('commercial_demo_read_only',503),('commercial_operational_guard_enabled',403)):
        with monkeypatch.context() as m:
            m.setattr(settings,key,True)
            capability=client.get(path(pid)).json()
            assert capability['actions']==[] and capability['business_write_allowed'] is False
            assert action(client,pid,'CONFIRM')[0].status_code==expected
    with sessions() as db:assert db.scalar(select(func.count()).select_from(Event))==0

def test_runtime_append_only_actor_receipt_and_notification_invariants(lifecycle):
    client,sessions,_,actor,_=lifecycle;_,pid=setup_order(lifecycle);handoff(lifecycle,pid)
    with sessions() as db:
        # Runtime cannot mutate/delete/truncate the journal, even outside the API.
        for command in ('UPDATE external_shipment_events SET reason=reason','DELETE FROM external_shipment_events','TRUNCATE external_shipment_events'):
            with pytest.raises(Exception,match='permission denied'):
                db.execute(text('SET LOCAL ROLE flower_commercial_api'));db.execute(text(command))
            db.rollback()
        for command in ('UPDATE external_shipment_events SET reason=reason','DELETE FROM external_shipment_events'):
            with pytest.raises(Exception,match='append-only'):db.execute(text(command))
            db.rollback()
        from test_marketplace_postgres_migrations import script
        with pytest.raises(Exception,match='history'):script(db,'20261215_external_lifecycle.down.sql')
        db.rollback()
        for fields in (dict(actor_id=2,action='REPORT_DELIVERED',state='DELIVERY_REPORTED'),dict(actor_id=3,action='CONFIRM',state='RECEIVED')):
            with pytest.raises(Exception,match='owner/role mismatch|transition invalid'):
                db.execute(text('SET LOCAL ROLE flower_commercial_api'))
                db.execute(text("INSERT INTO external_shipment_events(parcel_id,actor_id,revision,action,state,reason,idempotency_key,request_fingerprint) VALUES (:pid,:actor_id,5,:action,:state,'Fixture invalid SQL',:key,:hash)"),dict(pid=pid,key=uuid4().hex,hash='a'*64,**fields))
            db.rollback()
        event_id=db.scalar(select(Event.id).limit(1))
        with pytest.raises(Exception,match='notification'):
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.execute(text("INSERT INTO operation_notifications(external_event_id,recipient_id,title,body) VALUES(:event,3,'Cập nhật kiện','Arbitrary recipient message')"),dict(event=event_id))
        db.rollback()
        with pytest.raises(Exception,match='unread'):
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.execute(text("INSERT INTO operation_notifications(external_event_id,recipient_id,title,body,read_at) VALUES(:event,2,:title,:body,clock_timestamp())"),
                dict(event=event_id,title=f'Cập nhật kiện #{pid}',body='Shop đã xác nhận. Mở chi tiết đơn để xem lịch sử và mã vận đơn.'))
        db.rollback()

def test_notification_database_stamps_time_and_preserves_first_read_only(lifecycle):
    from app.services.admin_accounts_service import notifications,mark_read
    client,sessions,_,actor,_=lifecycle;_,pid=setup_order(lifecycle);handoff(lifecycle,pid)
    with sessions.begin() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        event=db.scalar(text("INSERT INTO external_shipment_events(parcel_id,actor_id,revision,action,state,reason,idempotency_key,request_fingerprint,created_at) VALUES (:pid,3,5,'REPORT_DELIVERED','DELIVERY_REPORTED','Fixture direct SQL',:key,:hash,'2099-01-01') RETURNING id"),dict(pid=pid,key=uuid4().hex,hash='b'*64))
        notice=db.execute(text("INSERT INTO operation_notifications(external_event_id,recipient_id,title,body,created_at) VALUES(:event,2,:title,:body,'1900-01-01') RETURNING created_at,read_at"),
            dict(event=event,title=f'Cập nhật kiện #{pid}',body='Shop báo đã giao · chờ bạn xác nhận. Mở chi tiết đơn để xem lịch sử và mã vận đơn.')).one()
        assert 2020<notice.created_at.year<2099 and notice.read_at is None
    with sessions() as db:
        buyer=db.get(User,2);result=notifications(db,buyer)
        assert result['unread']==5 and result['total']==5
        notice_id=result['items'][0]['id'];read=mark_read(db,buyer,notice_id)
        assert mark_read(db,buyer,notice_id)==read
        with pytest.raises(Exception):mark_read(db,db.get(User,3),notice_id)
        db.rollback()
        with pytest.raises(Exception,match='first read'):
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.execute(text('UPDATE operation_notifications SET read_at=clock_timestamp() WHERE id=:id'),dict(id=notice_id))
        db.rollback()

def test_full_receipt_accepts_legitimate_more_than_thousand_units(lifecycle):
    from app.models import ProductVariant,VariantShippingProfile,CartItem
    from test_external_shipping_tariffs import body
    client,sessions,_,actor,base=lifecycle
    with sessions.begin() as db:
        variant=db.get(ProductVariant,1);variant.stock_quantity=2000;variant.price=1000
        db.scalar(select(CartItem)).quantity=1001
        profile=db.get(VariantShippingProfile,1)
        for field in ('mass_g','length_mm','width_mm','height_mm'):setattr(profile,field,1)
    actor[0]=3
    tariff=client.post('/seller/shops/1/external-tariffs',json=body(service='SMALL_TEST',max_height_mm=5000))
    assert tariff.status_code==200,tariff.text
    data,_,_,_=quote_and_checkout(lifecycle,external_tariffs={'1':tariff.json()['id']})
    oid,pid=data['id'],data['seller_orders'][0]['id']
    with sessions() as db:
        order=payos_orders.lock_order(db,oid);attempt=payos_orders.reserve_attempt(db,order)
        payos_orders.apply_observation(db,order,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-1001-UNITS'));db.commit()
    handoff(lifecycle,pid);actor[0]=2
    current=client.get(path(pid)).json();assert current['receipt_lines'][0]['quantity']==1001
    result,_=action(client,pid,'RECEIVE',handoff_event_id=current['handoff_event_id'],receipt_lines=current['receipt_lines'])
    assert result.status_code==200,result.text

def test_whole_cart_over_hundred_lines_rejected_at_options_quote_checkout(lifecycle):
    from app.models import ProductVariant,VariantShippingProfile,CartItem,Cart
    client,sessions,_,actor,base=lifecycle
    with sessions.begin() as db:
        cart=db.scalar(select(Cart))
        for index in range(100,200):
            db.add(ProductVariant(id=index,product_id=1,name=f'SKU TEST {index}',price=1000,stock_quantity=20,shipping_method='EXTERNAL'))
        db.flush()
        for index in range(100,200):
            db.add(VariantShippingProfile(variant_id=index,mass_g=1,length_mm=1,width_mm=1,height_mm=1))
            db.add(CartItem(cart_id=cart.id,product_id=1,variant_id=index,quantity=1))
    actor[0]=2
    for result in (client.get('/orders/external/options?address_id=1'),client.post('/orders/external/quote',json=base),
                   client.post('/orders/checkout',json=base,headers={'Idempotency-Key':uuid4().hex})):
        assert result.status_code==409 and '100' in result.json()['detail'],result.text
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Order))==0
        assert db.get(ProductVariant,1).stock_quantity==20

def test_receipt_dispute_race_serializes_on_parent_order(lifecycle):
    from concurrent.futures import ThreadPoolExecutor
    from app.services.external_shipment_lifecycle import act
    client,sessions,_,actor,_=lifecycle;_,pid=setup_order(lifecycle);handoff(lifecycle,pid);actor[0]=2
    current=client.get(path(pid)).json()
    def run(name):
        body=dict(action=name,expected_revision=4,reason='Hai yêu cầu đồng thời TEST',idempotency_key=uuid4().hex)
        if name=='RECEIVE':body|=dict(handoff_event_id=current['handoff_event_id'],receipt_lines=current['receipt_lines'])
        with sessions() as db:
            try:return act(db,db.get(User,2),pid,ShipmentActionIn(**body))['shipment']['state']
            except Exception as error:
                from fastapi import HTTPException
                if isinstance(error,HTTPException):return error.status_code
                raise
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,['RECEIVE','DISPUTE']))
    assert results.count(409)==1 and len([r for r in results if r in ('RECEIVED','DISPUTED')])==1
    with sessions() as db:assert db.scalar(select(func.count()).select_from(Event))==5
