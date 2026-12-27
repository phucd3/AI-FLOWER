"""Carrier checkout uses real isolated PostgreSQL and existing payment receipts."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
import pytest
from fastapi import HTTPException
from sqlalchemy import select,func,text
from app.api import routes
from app.api import external_shipping as shipping
from app.config import settings
from app.models import Cart,CartItem,CustomerAddress,Delivery,DeliveryJob,Order,Payment,ProductVariant,SellerOrder,User
from app.external_shipping_models import ExternalShipment
from app.services import external_fulfillment as external,payos_orders
from app.services.payment_attempts import payos_attempt
from app.services.payment_providers import PaymentObservation,PaymentStatus
from test_external_shipping_tariffs import freight,body
from test_catalog_verified_sales_search import catalog

@pytest.fixture
def checkout(freight,monkeypatch):
    client,sessions,engine,actor=freight
    if engine.dialect.name!='postgresql':pytest.skip('Carrier checkout/receipt uses actual PostgreSQL, no SQLite financial substitute')
    from test_marketplace_postgres_migrations import script
    migrations=Path(__file__).resolve().parents[1]/'migrations'
    raw_tables=['commercial_loyalty_item_discount','commercial_loyalty_parcel_discount','commercial_loyalty_checkout','crm_loyalty_order_policy',
        'external_payment_receipts','external_payment_attempts','external_checkout_schema_version']
    with sessions.begin() as db:
        db.execute(text("DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='flower_commercial_api') THEN CREATE ROLE flower_commercial_api; END IF; END $$"))
        script(db,'20261215_external_shipping_tariffs.up.sql');script(db,'20261215_external_fulfillment.up.sql')
        source=(migrations/'20261122_external_checkout.up.sql').read_text(encoding='utf-8').replace('flower_staging_api','flower_commercial_api')
        db.execute(text(source))
        source=(migrations/'20261204_commercial_loyalty_lots.up.sql').read_text(encoding='utf-8')
        db.execute(text('CREATE TABLE public.crm_loyalty_order_policy ('+source.split('CREATE TABLE public.crm_loyalty_order_policy (',1)[1].split(');',1)[0]+');'))
        script(db,'20261205_commercial_loyalty_checkout.up.sql')
        db.get(ProductVariant,1).shipping_method='EXTERNAL'
        db.add(CustomerAddress(id=1,customer_id=2,recipient_name='Khách Kiểm Thử',recipient_phone='0900000001',address='12 Đường Kiểm Thử',city='Hồ Chí Minh',district='Phường Kiểm Thử'))
        cart=Cart(user_id=2);db.add(cart);db.flush()
        db.add(CartItem(cart_id=cart.id,product_id=1,variant_id=1,quantity=1))
    for key,value in dict(commercial_checkout_enabled=True,commercial_pilot_customer_ids={2},commercial_pilot_total_vnd=10000000,
        commercial_pilot_customer_daily_vnd=5000000,commercial_payos_max_order_vnd=2000000,commercial_owner_pilot_only=False).items():monkeypatch.setattr(settings,key,value)
    # Provider/environment availability is a mocked boundary; receipt/state/SQL are real.
    monkeypatch.setattr(routes,'payos_checkout_available',lambda db,uid:uid==2)
    rate=client.post('/seller/shops/1/external-tariffs',json=body()).json()
    dispatch=external.business_date()+timedelta(days=1)
    payload=dict(address_id=1,recipient_name='Khách Kiểm Thử',recipient_phone='0900000001',shipping_address='12 Đường Kiểm Thử',
        requested_delivery_date=(dispatch+timedelta(days=2)).isoformat(),delivery_type='EXTERNAL',payment_method='PAYOS',
        external_dispatch_date=dispatch.isoformat(),external_tariffs={'1':rate['id']})
    try:yield client,sessions,engine,actor,payload
    finally:
        with sessions.begin() as db:
            for name in raw_tables:db.execute(text(f'DROP TABLE IF EXISTS public.{name}'))
            db.execute(text('DROP SEQUENCE IF EXISTS public.external_payos_order_code'))

def quote_and_checkout(target,**patch):
    client,_,_,actor,base=target;actor[0]=2
    payload=base|patch
    quote=client.post('/orders/external/quote',json=payload);assert quote.status_code==200,quote.text
    quoted=quote.json();payload|=dict(delivery_quote_token=quoted['delivery_quote_token'],expected_total=quoted['total_amount'])
    key=uuid4().hex
    order=client.post('/orders/checkout',json=payload,headers={'Idempotency-Key':key})
    assert order.status_code==201,order.text
    return order.json(),payload,key,quoted

def test_external_quote_checkout_snapshot_money_and_no_driver(checkout):
    client,sessions,_,actor,base=checkout
    data,payload,key,quote=quote_and_checkout(checkout)
    assert Decimal(data['total_amount'])==460000 and Decimal(data['delivery_fee'])==60000
    assert data['status']=='PENDING_PAYMENT' and data['requested_time_slot']==''
    assert data['seller_orders'][0]['fulfillment_method']=='EXTERNAL' and data['seller_orders'][0]['delivery'] is None
    replay=client.post('/orders/checkout',json=payload,headers={'Idempotency-Key':key})
    assert replay.status_code in (200,201) and replay.json()['id']==data['id']
    with sessions() as db:
        manifest=db.get(ExternalShipment,data['seller_orders'][0]['id'])
        assert manifest.snapshot['geometry']['mass_g']==800 and manifest.snapshot['billable_g']==4000 and manifest.freight_vnd==60000
        parcel=db.get(SellerOrder,manifest.parcel_id)
        assert parcel.commission_amount==20000 and parcel.seller_payout==380000
        assert db.get(ProductVariant,1).stock_quantity==19
        assert db.scalar(select(func.count()).select_from(Delivery))==db.scalar(select(func.count()).select_from(DeliveryJob))==0
        with pytest.raises(Exception,match='immutable'):db.execute(text('UPDATE external_shipments SET freight_vnd=1'))
        db.rollback()

def test_tariff_effectiveness_uses_same_database_clock_when_application_clock_lags(checkout, monkeypatch):
    class BehindDatabaseClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) - timedelta(minutes=5)

    monkeypatch.setattr(external, 'datetime', BehindDatabaseClock)
    order, _, _, quote = quote_and_checkout(checkout)
    assert Decimal(order['delivery_fee']) == Decimal(quote['delivery_fee']) == 60000

def test_external_checkout_refuses_cod_unowned_tariff_and_changed_packing(checkout):
    client,sessions,_,actor,base=checkout;actor[0]=2
    for method in ('COD','WALLET','DEMO'):
        assert client.post('/orders/checkout',json=base|dict(payment_method=method),headers={'Idempotency-Key':uuid4().hex}).status_code==403
    quote=client.post('/orders/external/quote',json=base).json()
    from app.models import VariantShippingProfile
    with sessions.begin() as db:db.get(VariantShippingProfile,1).mass_g=900
    result=client.post('/orders/checkout',json=base|dict(delivery_quote_token=quote['delivery_quote_token'],expected_total=quote['total_amount']),headers={'Idempotency-Key':uuid4().hex})
    assert result.status_code==409 and result.json()['detail']=='DELIVERY_QUOTE_CHANGED'
    assert client.post('/orders/external/quote',json=base|dict(external_tariffs={'1':'f'*32})).status_code==409
    with sessions() as db:assert db.scalar(select(func.count()).select_from(Order))==0 and db.get(ProductVariant,1).stock_quantity==20

def test_verified_capture_activates_once_without_driver_and_pending_cancel_releases(checkout):
    client,sessions,_,actor,_=checkout
    data,_,_,_=quote_and_checkout(checkout)
    with sessions() as db:
        order=payos_orders.lock_order(db,data['id']);attempt=payos_orders.reserve_attempt(db,order);db.commit()
    with sessions() as db:
        order=payos_orders.lock_order(db,data['id']);attempt=payos_attempt(db,order.id,lock=True)
        payos_orders.apply_observation(db,order,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-CARRIER-CAPTURE'))
        db.commit()
    with sessions() as db:
        order=payos_orders.lock_order(db,data['id']);attempt=payos_attempt(db,order.id,lock=True)
        payos_orders.apply_observation(db,order,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-CARRIER-CAPTURE'));db.commit()
        assert order.payment.status==order.payment_status=='PAID' and order.seller_orders[0].status=='CONFIRMED'
        assert db.scalar(text("SELECT count(*) FROM external_payment_receipts WHERE disposition='APPLIED'"))==1
        assert db.scalar(select(func.count()).select_from(DeliveryJob))==0

def test_unpaid_external_cancel_returns_stock_once(checkout):
    client,sessions,_,actor,_=checkout
    data,_,_,_=quote_and_checkout(checkout)
    response=client.post(f'/orders/{data["id"]}/cancel');assert response.status_code==200,response.text
    assert client.post(f'/orders/{data["id"]}/cancel').status_code==409
    with sessions() as db:assert db.get(ProductVariant,1).stock_quantity==20 and db.get(Order,data['id']).status=='CANCELLED'

def test_external_mixed_cart_requires_explicit_selection_and_keeps_internal_lines(checkout):
    client,sessions,_,actor,base=checkout;actor[0]=2
    with sessions.begin() as db:
        cart=db.scalar(select(Cart).where(Cart.user_id==2));db.add(CartItem(cart_id=cart.id,product_id=3,variant_id=4,quantity=1))
        chosen=db.scalar(select(CartItem.id).where(CartItem.cart_id==cart.id,CartItem.variant_id==1))
    assert client.post('/orders/external/quote',json=base).status_code==409
    quote_and_checkout(checkout,cart_item_ids=[chosen])
    with sessions() as db:
        remaining=db.scalars(select(CartItem)).all();assert len(remaining)==1 and remaining[0].variant_id==4

def test_two_sellers_one_external_order_captures_all_parcels_without_driver(checkout):
    from app.models import Seller,Shop
    client,sessions,_,actor,base=checkout
    with sessions.begin() as db:
        db.add(User(id=4,role='SELLER',status='ACTIVE',full_name='Seller Thứ Hai',email='seller-two@example.invalid',password_hash='TEST no login'));db.flush()
        db.add(Seller(id=2,user_id=4,business_name='Seller TEST hai'));db.flush();db.get(Shop,2).seller_id=2
        db.get(ProductVariant,3).shipping_method='EXTERNAL'
        cart=db.scalar(select(Cart).where(Cart.user_id==2));db.add(CartItem(cart_id=cart.id,product_id=2,variant_id=3,quantity=1))
    actor[0]=4
    rate=client.post('/seller/shops/2/external-tariffs',json=body(origin_code='79',destination_code='79'))
    assert rate.status_code==200,rate.text
    order,_,_,_=quote_and_checkout(checkout,external_tariffs=base['external_tariffs']|{'2':rate.json()['id']})
    assert len(order['seller_orders'])==2 and {p['seller_id'] for p in order['seller_orders']}=={1,2}
    assert Decimal(order['total_amount'])==1320000
    with sessions() as db:
        current=payos_orders.lock_order(db,order['id']);attempt=payos_orders.reserve_attempt(db,current)
        payos_orders.apply_observation(db,current,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-TWO-SHOPS'));db.commit()
        assert all(p.status=='CONFIRMED' for p in current.seller_orders)
        assert db.scalar(select(func.count()).select_from(DeliveryJob))==0

@pytest.mark.parametrize('change',['shipping','lead'])
def test_variant_wait_rechecks_shipping_and_dispatch_lead_after_seller_commit(checkout,change):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    client,sessions,engine,actor,base=checkout;actor[0]=2
    quote=client.post('/orders/external/quote',json=base).json();reached=Event()
    payload=base|dict(delivery_quote_token=quote['delivery_quote_token'],expected_total=quote['total_amount'])
    def before(_c,_cu,statement,_p,_ctx,_many):
        if 'FROM product_variants' in statement and 'FOR UPDATE' in statement:reached.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions.begin() as seller:
            variant=seller.scalar(select(ProductVariant).where(ProductVariant.id==1).with_for_update())
            if change=='shipping':variant.shipping_method='INTERNAL'
            else:variant.availability_type='PRE_ORDER';variant.minimum_preorder_days=3
            seller.flush();event.listen(engine,'before_cursor_execute',before)
            try:
                future=pool.submit(lambda:client.post('/orders/checkout',json=payload,headers={'Idempotency-Key':uuid4().hex}))
                assert reached.wait(5) and not future.done()
            finally:event.remove(engine,'before_cursor_execute',before)
        result=future.result(timeout=5);assert result.status_code==409,result.text
    with sessions() as db:assert db.scalar(select(func.count()).select_from(Order))==0

def test_stock_freshness_covers_latest_estimated_arrival_and_extreme_date_is_clean(checkout):
    from app.models import InventoryBatch
    client,sessions,_,actor,base=checkout;actor[0]=2
    # Earliest/requested arrival is two days after dispatch; quoted range ends at four.
    with sessions.begin() as db:
        db.add(InventoryBatch(variant_id=1,batch_code='TEST-FRESHNESS',quantity=2,available_quantity=2,wasted_quantity=0,status='ACTIVE',
            expires_at=datetime.fromisoformat(base['requested_delivery_date']).date()))
    response=client.post('/orders/external/quote',json=base)
    assert response.status_code==409 and 'cuối khoảng giao' in response.json()['detail']
    assert client.post('/orders/external/quote',json=base|dict(external_dispatch_date='9999-12-31')).status_code==422

def test_projected_deadline_and_tariff_owner_are_enforced_by_sql(checkout):
    client,sessions,_,actor,_=checkout
    data,_,_,_=quote_and_checkout(checkout)
    with sessions() as db:
        row=db.get(ExternalShipment,data['seller_orders'][0]['id'])
        # Changing a projection cannot rewrite an already immutable checkout.
        for field,value in [('payment_deadline',row.payment_deadline+timedelta(days=1)),('arrives_to',row.arrives_to+timedelta(days=1))]:
            with pytest.raises(Exception,match='immutable'):
                db.execute(text(f'UPDATE external_shipments SET {field}=:value WHERE parcel_id=:id'),dict(value=value,id=row.parcel_id))
            db.rollback()
        assert external.payment_deadline(db,db.get(Order,data['id']))==external.dispatch_deadline(row.dispatch_date)

def test_late_paid_capture_stays_review_and_does_not_activate_external_parcels(checkout):
    client,sessions,_,actor,_=checkout;data,_,_,_=quote_and_checkout(checkout)
    with sessions() as db:
        order=payos_orders.lock_order(db,data['id']);attempt=payos_orders.reserve_attempt(db,order);db.commit()
    with sessions() as db:
        order=payos_orders.lock_order(db,data['id'])
        db.execute(text('UPDATE external_payment_attempts SET expires_at=:past WHERE order_id=:id'),dict(past=datetime.now(timezone.utc)-timedelta(seconds=1),id=order.id))
        attempt=payos_attempt(db,order.id,lock=True)
        payos_orders.apply_observation(db,order,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-EXPIRED-CAPTURE'));db.commit()
        assert order.status=='PENDING_PAYMENT' and order.payment.status=='PENDING'
        assert db.scalar(text("SELECT disposition FROM external_payment_receipts"))=='REVIEW'

@pytest.mark.parametrize('corruption',['deadline','eta','quantity','foreign-tariff','missing-item-keys'])
def test_runtime_insert_cannot_forge_manifest_projection_or_immutable_tariff(checkout,corruption):
    from copy import deepcopy
    from app.models import OrderItem,DeliveryQuoteRedemption
    from app.external_shipping_models import ExternalShippingTariff
    from app.services.admin_accounts_service import fingerprint
    client,sessions,_,actor,_=checkout;data,_,_,_=quote_and_checkout(checkout)
    with sessions.begin() as db:
        original=db.get(Order,data['id']);source=db.get(ExternalShipment,data['seller_orders'][0]['id'])
        other=Order(customer_id=2,total_amount=460000,subtotal=400000,discount_amount=0,delivery_fee=60000,delivery_type='EXTERNAL',
            status='PENDING_PAYMENT',payment_status='UNPAID',shipping_address=original.shipping_address,recipient_name=original.recipient_name,
            recipient_phone=original.recipient_phone,requested_delivery_date=original.requested_delivery_date,requested_time_slot='')
        db.add(other);db.flush()
        parcel=SellerOrder(order_id=other.id,seller_id=1,shop_id=1,subtotal=400000,commission_amount=20000,seller_payout=380000,status='PENDING',fulfillment_method='EXTERNAL')
        db.add(parcel);db.add(Payment(order_id=other.id,method='PAYOS',status='PENDING',amount=460000));db.flush()
        db.add(OrderItem(order_id=other.id,seller_id=1,shop_id=1,product_id=1,variant_id=1,product_name='Hoa TEST',variant_name='Mẫu TEST',quantity=1,unit_price=400000,line_total=400000));db.flush()
        db.execute(text("INSERT INTO commercial_order_origin(order_id,data_mode,source,money_version) VALUES(:id,'TEST','TEST',1)"),dict(id=other.id))
        quote_id=uuid4().hex;db.add(DeliveryQuoteRedemption(quote_id=quote_id,order_id=other.id));db.flush()
        values={column.name:getattr(source,column.name) for column in ExternalShipment.__table__.columns}
        values.update(parcel_id=parcel.id,order_id=other.id,quote_id=quote_id,snapshot=deepcopy(source.snapshot))
        if corruption=='deadline':values['payment_deadline']+=timedelta(days=1)
        elif corruption=='eta':
            values['snapshot']['tariff']['eta_max_days']+=1;values['arrives_to']+=timedelta(days=1);values['snapshot']['arrives_to']=values['arrives_to'].isoformat()
        elif corruption=='quantity':values['snapshot']['items'][0]['quantity']=2
        elif corruption=='missing-item-keys':values['snapshot']['items'].append({})
        else:
            tariff=shipping.create(2,shipping.TariffIn(**body(origin_code='79',destination_code='79')),db.get(User,3),db)
            # create() owns its transaction; re-enter the same verified fixture for the probe.
            values['tariff_id']=tariff['id'];values['snapshot']['tariff']=tariff
        values['snapshot_hash']=fingerprint(values['snapshot'])
    with sessions.begin() as db:
        db.execute(text('GRANT SELECT ON ALL TABLES IN SCHEMA public TO flower_commercial_api'))
    with sessions() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'));db.add(ExternalShipment(**values))
        with pytest.raises(Exception,match='External checkout proof mismatch|External packed quantities'):db.flush()
        db.rollback()
        assert db.get(ExternalShipment,values['parcel_id']) is None

def test_two_verified_callbacks_serialize_on_parent_and_apply_capture_once(checkout):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    client,sessions,_,actor,_=checkout;data,_,_,_=quote_and_checkout(checkout)
    with sessions() as db:
        order=payos_orders.lock_order(db,data['id']);payos_orders.reserve_attempt(db,order);db.commit()
    barrier=Barrier(2)
    def callback():
        with sessions() as db:
            barrier.wait(timeout=5);order=payos_orders.lock_order(db,data['id']);attempt=payos_attempt(db,order.id,lock=True)
            payos_orders.apply_observation(db,order,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-CONCURRENT-CAPTURE'));db.commit()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(callback) for _ in range(2)]
        for future in futures:future.result(timeout=10)
    with sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM external_payment_receipts WHERE disposition='APPLIED'"))==1
        assert db.get(Order,data['id']).payment_status=='PAID'
        assert db.scalar(select(func.count()).select_from(DeliveryJob))==0

def test_last_unit_two_customers_create_one_order_without_oversell(checkout,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from fastapi import Request
    from app.auth import current_user
    client,sessions,_,actor,base=checkout
    with sessions.begin() as db:
        db.get(ProductVariant,1).stock_quantity=1
        db.add(User(id=5,role='CUSTOMER',status='ACTIVE',full_name='Khách Thứ Hai',email='buyer-two@example.invalid',password_hash='TEST no login'));db.flush()
        db.add(CustomerAddress(id=2,customer_id=5,recipient_name='Khách Thứ Hai',recipient_phone='0900000002',address='15 Đường TEST',city='Hồ Chí Minh'))
        cart=Cart(user_id=5);db.add(cart);db.flush();db.add(CartItem(cart_id=cart.id,product_id=1,variant_id=1,quantity=1))
    monkeypatch.setattr(settings,'commercial_pilot_customer_ids',{2,5});monkeypatch.setattr(routes,'payos_checkout_available',lambda db,uid:uid in {2,5})
    def fixture_user(request:Request):
        with sessions() as db:return db.get(User,int(request.headers['X-Fixture-User']))
    client.app.dependency_overrides[current_user]=fixture_user
    payloads={}
    for uid,address in [(2,1),(5,2)]:
        payload=base|dict(address_id=address)
        response=client.post('/orders/external/quote',json=payload,headers={'X-Fixture-User':str(uid)})
        assert response.status_code==200,response.text
        payloads[uid]=payload|dict(delivery_quote_token=response.json()['delivery_quote_token'],expected_total=response.json()['total_amount'])
    barrier=Barrier(2)
    def purchase(uid):
        barrier.wait(timeout=5)
        return client.post('/orders/checkout',json=payloads[uid],headers={'X-Fixture-User':str(uid),'Idempotency-Key':uuid4().hex})
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(purchase,uid) for uid in (2,5)];results=[future.result(timeout=10) for future in futures]
    assert sorted(result.status_code for result in results)==[201,409],[result.text for result in results]
    with sessions() as db:
        assert db.get(ProductVariant,1).stock_quantity==0
        assert db.scalar(select(func.count()).select_from(Order))==1

def test_customer_options_scope_and_quote_do_not_expose_internal_tariff_reason(checkout):
    client,_,_,actor,base=checkout
    assert client.get('/orders/external/options',params={'address_id':1}).status_code==403
    actor[0]=2
    assert client.get('/orders/external/capabilities').json()==dict(available=True,payment_method='PAYOS',cod=False,wallet=False)
    options=client.get('/orders/external/options',params={'address_id':1})
    assert options.status_code==200,options.text
    assert len(options.json()['shops'])==1 and options.json()['shops'][0]['eligible'] is True
    assert 'reason' not in options.text
    quote=client.post('/orders/external/quote',json=base);assert quote.status_code==200,quote.text
    assert all('reason' not in parcel['tariff'] for parcel in quote.json()['parcels'].values())
    assert client.get('/orders/external/options',params={'address_id':999999}).status_code==404
    assert client.get('/orders/external/options',params={'address_id':1,'cart_item_ids':'1,1'}).status_code==422

def test_preorder_cancel_releases_dispatch_calendar_not_arrival_calendar(checkout):
    from app.models import AvailabilityCalendar
    client,sessions,_,actor,base=checkout
    dispatch=datetime.fromisoformat(base['external_dispatch_date']).date()
    with sessions.begin() as db:
        variant=db.get(ProductVariant,1);variant.availability_type='PRE_ORDER';variant.minimum_preorder_days=1;variant.stock_quantity=0
        db.add(AvailabilityCalendar(variant_id=1,available_date=dispatch,capacity=2,reserved_quantity=0,is_closed=False,sale_mode='PRE_ORDER'))
    data,_,_,_=quote_and_checkout(checkout)
    with sessions() as db:assert db.scalar(select(AvailabilityCalendar)).reserved_quantity==1
    response=client.post(f'/orders/{data["id"]}/cancel');assert response.status_code==200,response.text
    with sessions() as db:
        assert db.scalar(select(AvailabilityCalendar)).reserved_quantity==0
        assert db.get(ProductVariant,1).stock_quantity==0

def test_internal_checkout_wait_rechecks_seller_switch_to_external(checkout,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    from app.models import Shop,DeliveryZone,DeliverySlot
    client,sessions,engine,actor,base=checkout;actor[0]=2
    with sessions.begin() as db:
        db.get(ProductVariant,1).shipping_method='BOTH'
        shop=db.get(Shop,1);shop.latitude=Decimal('21.03');shop.longitude=Decimal('105.85')
        address=db.get(CustomerAddress,1);address.city='Hà Nội';address.latitude=Decimal('21.04');address.longitude=Decimal('105.86')
        db.add(DeliveryZone(shop_id=1,zone_name='TEST',radius_km=10,is_active=True))
        db.add(DeliverySlot(shop_id=1,time_slot='17:00-18:00',capacity=5,is_active=True))
    monkeypatch.setattr(settings,'road_distance_provider','disabled');monkeypatch.setattr(settings,'delivery_calendar_enabled',False)
    monkeypatch.setattr(routes,'_shop_road_estimate',lambda *args:(Decimal(2),15))
    payload={key:value for key,value in base.items() if not key.startswith('external_')}
    payload.update(delivery_type='STANDARD',payment_method='COD',requested_time_slot='17:00-18:00')
    reached=Event()
    def before(_c,_cu,statement,_p,_ctx,_many):
        if 'FROM product_variants' in statement and 'FOR UPDATE' in statement:reached.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions.begin() as seller:
            variant=seller.scalar(select(ProductVariant).where(ProductVariant.id==1).with_for_update());variant.shipping_method='EXTERNAL';seller.flush()
            event.listen(engine,'before_cursor_execute',before)
            try:
                future=pool.submit(lambda:client.post('/orders/checkout',json=payload,headers={'Idempotency-Key':uuid4().hex}))
                assert reached.wait(5) and not future.done()
            finally:event.remove(engine,'before_cursor_execute',before)
        response=future.result(timeout=5);assert response.status_code==409,response.text
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Order))==0
        assert db.scalar(select(func.count()).select_from(DeliveryJob))==0

@pytest.mark.parametrize('attempt_present',[True,False])
def test_external_payment_view_expiry_is_a_read_only_projection(checkout,monkeypatch,attempt_present):
    client,sessions,_,actor,_=checkout;data,_,_,_=quote_and_checkout(checkout)
    with sessions() as db:
        order=payos_orders.lock_order(db,data['id']);attempt=payos_orders.reserve_attempt(db,order) if attempt_present else None;db.commit()
    with sessions() as db:
        order=db.get(Order,data['id']);deadline=external.payment_deadline(db,order)
        if attempt_present:
            baseline=datetime.now(timezone.utc)
            db.execute(text("UPDATE external_payment_attempts SET status='PENDING',expires_at=:at WHERE order_id=:id"),dict(at=baseline,id=order.id));db.commit()
            attempt=payos_attempt(db,order.id)
        else:baseline=deadline-payos_orders.LINK_LIFETIME
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return baseline if tz else baseline.replace(tzinfo=None)
        monkeypatch.setattr(payos_orders,'datetime',Clock)
        view=payos_orders.payment_view(db,order,attempt,can_create=True)
        assert view['status']=='EXPIRED' and not view['can_create'] and not view['checkout_url']
        assert order.payment.status=='PENDING' and order.payment_status=='UNPAID'

def test_cancelled_external_order_view_takes_precedence_over_pending_provider_attempt(checkout):
    client,sessions,_,actor,_=checkout;data,_,_,_=quote_and_checkout(checkout)
    with sessions() as db:
        order=payos_orders.lock_order(db,data['id']);payos_orders.reserve_attempt(db,order);db.commit()
    cancelled=client.post(f'/orders/{data["id"]}/cancel');assert cancelled.status_code==409,cancelled.text
    with sessions.begin() as db:
        order=payos_orders.lock_order(db,data['id'])
        assert order.status=='PENDING_PAYMENT' and order.payment.status=='PENDING'
        # Historical data can already contain a cancellation with an unresolved attempt.
        order.status='CANCELLED'
        order.payment_status='CANCELLED'
        order.payment.status='CANCELLED'
    with sessions() as db:
        order=db.get(Order,data['id']);attempt=payos_attempt(db,order.id)
        view=payos_orders.payment_view(db,order,attempt,can_create=True)
        assert view['status']=='CANCELLED' and not view['can_create'] and not view['checkout_url']
        assert attempt['status']=='UNKNOWN' and order.payment.status=='CANCELLED'
