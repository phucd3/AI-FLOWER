"""Mixed cart uses approved explicit fulfillment groups and distinct payment receipts."""
from uuid import uuid4
from decimal import Decimal
from sqlalchemy import select,func,text
from app.models import User,Seller,SellerOrder,Order,SellerSettlement,WalletTransaction
from test_external_finance import carrier_finance,submit,apply,confirmed
from test_external_claims import claims,upload
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle,action,path
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog

def test_mixed_cart_explicit_external_group_finance_then_internal_checkout(carrier_finance,monkeypatch):
    from app.models import Shop,Cart,CartItem,ProductVariant,DeliveryJob
    from test_external_shipping_tariffs import body
    from app.services import external_shipment_lifecycle as lifecycle_service
    target,_=carrier_finance;client,sessions,_,actor,base=target
    with sessions.begin() as db:
        db.add(User(id=4,full_name='Nhà bán TEST thứ hai',email='second-seller@example.invalid',password_hash='TEST no login',role='SELLER'))
        db.flush();db.add(Seller(id=2,user_id=4,business_name='Nhà bán TEST thứ hai'));db.flush()
        db.get(Shop,2).seller_id=2;db.get(ProductVariant,3).shipping_method='EXTERNAL'
        db.add(CartItem(cart_id=db.scalar(select(Cart.id)),product_id=2,variant_id=3,quantity=1))
    actor[0]=4
    tariff=client.post('/seller/shops/2/external-tariffs',json=body(origin_code='79',destination_code='79',carrier='GHN',divisor=5000))
    assert tariff.status_code==200,tariff.text
    base['external_tariffs']['2']=tariff.json()['id']
    with sessions.begin() as db:
        db.add(CartItem(cart_id=db.scalar(select(Cart.id)),product_id=3,variant_id=4,quantity=1));db.flush()
        external_ids=list(db.scalars(select(CartItem.id).where(CartItem.variant_id.in_([1,3]))))
    actor[0]=2
    assert client.post('/orders/external/quote',json=base).status_code==409
    from test_external_checkout import quote_and_checkout
    from app.services import payos_orders
    from app.services.payment_providers import PaymentObservation,PaymentStatus
    data,_,_,_=quote_and_checkout(target,cart_item_ids=external_ids)
    oid,pid=data['id'],data['seller_orders'][0]['id']
    with sessions() as db:
        parent=payos_orders.lock_order(db,oid);attempt=payos_orders.reserve_attempt(db,parent)
        payos_orders.apply_observation(db,parent,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-MIXED-GROUP'));db.commit()
        remaining=db.scalar(select(CartItem));assert remaining.variant_id==4 and remaining.quantity==1

    result,_,_=submit(target,pid);assert result.status_code==201,result.text
    apply(target,result.json()['id'],460000)
    with sessions() as db:
        other=db.scalar(select(SellerOrder.id).where(SellerOrder.order_id==oid,SellerOrder.shop_id==2))
        assert db.get(Order,oid).payment_status=='PARTIALLY_REFUNDED'
        assert lifecycle_service.view(db,db.get(User,4),other)['actions']==['CONFIRM']
    actor[0]=3;assert client.get(path(other)).status_code==404
    actor[0]=4
    for name in ('CONFIRM','PREPARE','PACK'):assert action(client,other,name)[0].status_code==200
    assert action(client,other,'HANDOFF',carrier='GHN',tracking_code='TEST-MULTI-'+uuid4().hex[:10].upper())[0].status_code==200
    actor[0]=2;view=client.get(path(other)).json()
    assert action(client,other,'RECEIVE',handoff_event_id=view['handoff_event_id'],receipt_lines=view['receipt_lines'])[0].status_code==200
    actor[0]=4;doc,_=upload(target,other);actor[0]=1
    result,_,_=confirmed(target,f'/api/v1/admin/finance/settlements/{other}',dict(custody='PLATFORM',evidence_ref='external-doc:'+doc['id'],shipping_cost=65000,confirmed_amount=870000))
    assert result.status_code==200,result.text
    with sessions() as db:
        assert db.get(SellerSettlement,other).credit==830000
        assert db.get(SellerSettlement,pid) is None
        assert db.scalar(select(func.count()).select_from(DeliveryJob))==0

    # Existing explicit grouping uses separate receipts/payment policies. Do not
    # pretend this is one atomic combined Order or retry either checkout POST.
    from app.models import CustomerAddress,DeliveryZone,DeliverySlot,Delivery
    from app.config import settings
    from app.api import routes
    with sessions.begin() as db:
        shop=db.get(Shop,1);shop.latitude=Decimal('21.03');shop.longitude=Decimal('105.85')
        address=db.get(CustomerAddress,1);address.city='Hà Nội';address.latitude=Decimal('21.04');address.longitude=Decimal('105.86')
        db.add(DeliveryZone(shop_id=1,zone_name='TEST',radius_km=10,is_active=True))
        db.add(DeliverySlot(shop_id=1,time_slot='17:00-18:00',capacity=5,is_active=True))
    monkeypatch.setattr(settings,'road_distance_provider','disabled');monkeypatch.setattr(settings,'delivery_calendar_enabled',False)
    monkeypatch.setattr(routes,'_shop_road_estimate',lambda *args:(Decimal(2),15))
    actor[0]=2
    payload={key:value for key,value in base.items() if not key.startswith('external_')}
    payload.update(delivery_type='STANDARD',payment_method='COD',requested_time_slot='17:00-18:00')
    internal=client.post('/orders/checkout',json=payload,headers={'Idempotency-Key':uuid4().hex})
    assert internal.status_code==201,internal.text
    with sessions() as db:
        row=db.get(Order,internal.json()['id']);assert row.id!=oid and row.payment.method=='COD'
        assert all(p.fulfillment_method=='INTERNAL' for p in row.seller_orders)
        assert db.scalar(select(func.count()).select_from(CartItem))==0
        assert db.scalar(select(func.count()).select_from(DeliveryJob).join(Delivery,Delivery.id==DeliveryJob.delivery_id).join(SellerOrder,SellerOrder.id==Delivery.seller_order_id).where(SellerOrder.order_id==oid))==0
        assert db.get(SellerSettlement,other).credit==830000
