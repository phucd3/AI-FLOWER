"""Genuine interprovincial TEST fulfillment and settlement oracles.

The provider observation is synthetic. Pricing, HTTP, protected receipt/stock
history, settlement, ledger and MIS are real admitted PostgreSQL execution.
"""
import csv,io,json
from datetime import date,timedelta
from decimal import Decimal
from uuid import uuid4
from sqlalchemy import select,func,text
from app.models import (CartItem,CustomerAddress,Shop,ProductVariant,Order,SellerOrder,OrderItem,
    SellerSettlement,WalletTransaction,Seller,InventoryBatch,DeliveryJob)
from app.external_shipping_models import ExternalShipment
from app.services import payos_orders,seller_finance_service as finance,financial_reconciliation
from app.services.payment_providers import PaymentObservation,PaymentStatus
from test_external_finance import carrier_finance,confirmed
from test_external_claims import claims,upload
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle,action,path
from test_external_checkout import checkout,quote_and_checkout
from test_external_shipping_tariffs import freight,body
from test_catalog_verified_sales_search import catalog


def test_hcm_to_hanoi_verified_prepaid_delivery_settlement_ledger_and_mis(carrier_finance):
    assert_verified_prepaid_delivery(carrier_finance, '01', 'Hà Nội', '21.0285', '105.8542')


def test_hcm_to_danang_verified_prepaid_delivery_settlement_ledger_and_mis(carrier_finance):
    assert_verified_prepaid_delivery(carrier_finance, '48', 'Đà Nẵng', '16.0471', '108.2062')


def assert_verified_prepaid_delivery(carrier_finance, destination_code, city, latitude, longitude):
    target,batch_id=carrier_finance;client,sessions,_,actor,base=target
    # Use an existing800000VND SKU at the HCM Shop, not an invented price.
    # All edits below are synthetic fixture setup before checkout, never history.
    with sessions.begin() as db:
        shop=db.get(Shop,2);assert shop.city=='Hồ Chí Minh'
        shop.latitude=Decimal('10.7769');shop.longitude=Decimal('106.7009');shop.delivery_radius_km=1
        address=db.get(CustomerAddress,1);address.city=city
        address.latitude=Decimal(latitude);address.longitude=Decimal(longitude)
        variant=db.get(ProductVariant,3);assert variant.price==800000
        variant.shipping_method='EXTERNAL'
        cart=db.scalar(select(CartItem));cart.product_id=2;cart.variant_id=3
    actor[0]=3
    tariff=client.post('/seller/shops/2/external-tariffs',json=body(origin_code='79',destination_code=destination_code,carrier='GHN',divisor=5000))
    assert tariff.status_code==200,tariff.text
    base['external_tariffs']={'2':tariff.json()['id']}
    data,payload,key,quote=quote_and_checkout(target)
    oid=data['id'];pid=data['seller_orders'][0]['id']
    #800g physical,400x300x200mm=>24000cm3/5000=4800g.
    # ceil((4800-1000)/500)=8 extra steps;30000+8*5000=70000VND.
    assert Decimal(data['total_amount'])==870000 and Decimal(data['delivery_fee'])==70000
    with sessions() as db:
        shipment=db.get(ExternalShipment,pid)
        assert shipment.snapshot['tariff']['origin_code']=='79'
        assert shipment.snapshot['tariff']['destination_code']==destination_code
        assert shipment.snapshot['tariff']['carrier']=='GHN'
        assert shipment.snapshot['geometry']['mass_g']==800 and shipment.snapshot['billable_g']==4800
        assert shipment.freight_vnd==70000
        parcel=db.get(SellerOrder,pid)
        assert parcel.shop_id==2 and parcel.fulfillment_method=='EXTERNAL'
        assert parcel.commission_amount==40000 and parcel.seller_payout==760000
        assert db.get(ProductVariant,3).stock_quantity==19
        assert db.get(InventoryBatch,batch_id).available_quantity==20
        original_snapshot=json.dumps(shipment.snapshot,sort_keys=True)
        item=db.scalar(select(OrderItem).where(OrderItem.order_id==oid))
        original_reservation=json.dumps(item.inventory_reservation,sort_keys=True)
        assert item.inventory_reservation['source']=='VARIANT'
        order=payos_orders.lock_order(db,oid);attempt=payos_orders.reserve_attempt(db,order)
        payos_orders.apply_observation(db,order,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-REVERSE-'+str(oid)));db.commit()
        payos_orders.apply_observation(db,order,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-REVERSE-'+str(oid)));db.commit()
        assert db.scalar(text("SELECT count(*) FROM external_payment_receipts WHERE disposition='APPLIED'"))==1
    actor[0]=3
    for event in ('CONFIRM','PREPARE','PACK'):
        response,_=action(client,pid,event);assert response.status_code==200,response.text
    response,_=action(client,pid,'HANDOFF',carrier='GHN',tracking_code='TEST-REVERSE-'+uuid4().hex[:10].upper())
    assert response.status_code==200,response.text
    # Seller handoff alone must not release funds.
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    settlement_payload=dict(custody='PLATFORM',evidence_ref='external-doc:'+doc['id'],shipping_cost=65000,confirmed_amount=870000)
    denied,_,_=confirmed(target,f'/api/v1/admin/finance/settlements/{pid}',settlement_payload)
    assert denied.status_code==409,denied.text
    actor[0]=2;view=client.get(path(pid)).json()
    received,_=action(client,pid,'RECEIVE',handoff_event_id=view['handoff_event_id'],receipt_lines=view['receipt_lines'])
    assert received.status_code==200,received.text
    actor[0]=1
    settled,raw,headers=confirmed(target,f'/api/v1/admin/finance/settlements/{pid}',settlement_payload)
    assert settled.status_code==200,settled.text
    assert client.post(f'/api/v1/admin/finance/settlements/{pid}',content=raw,headers=headers).status_code==200
    with sessions() as db:
        row=db.get(SellerSettlement,pid)
        assert (row.goods,row.commission,row.shipping_charge,row.shipping_cost,row.seller_net,row.credit)==(800000,40000,70000,65000,760000,830000)
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==1
        assert db.scalar(select(func.sum(WalletTransaction.amount)))==830000
        assert finance.available(db,db.scalar(select(WalletTransaction.wallet_id)))==830000
        assert financial_reconciliation.audit_seller_ledger(db,db.get(Seller,1))['verified']
        assert db.get(Order,oid).payment_status=='PAID' and db.get(SellerOrder,pid).status=='DELIVERED'
        assert db.scalar(select(func.count()).select_from(DeliveryJob))==0
        assert db.scalar(text('SELECT count(*) FROM inventory_issues'))==0
        assert db.scalar(text('SELECT count(*) FROM inventory_movements'))==0
        assert db.get(ProductVariant,3).stock_quantity==19 and db.get(InventoryBatch,batch_id).available_quantity==20
        assert json.dumps(db.get(ExternalShipment,pid).snapshot,sort_keys=True)==original_snapshot
        assert json.dumps(db.scalar(select(OrderItem).where(OrderItem.order_id==oid)).inventory_reservation,sort_keys=True)==original_reservation
    today=date.today();query=dict(start=(today-timedelta(days=1)).isoformat(),end=(today+timedelta(days=2)).isoformat())
    report=client.get('/api/v1/admin/mis/finance',params=query)
    assert report.status_code==200,report.text
    actual=report.json();summary=actual['summary']
    assert Decimal(summary['refunds_vnd'])==0
    assert Decimal(summary['shipping_revenue_vnd'])==0
    assert Decimal(summary['platform_revenue_vnd'])==40000
    assert Decimal(summary['seller_revenue_settled_vnd'])==830000
    assert Decimal(summary['gross_profit_after_refunds_vnd'])==40000
    assert sum(Decimal(r['shipping_revenue_vnd']) for r in actual['trends'])==0
    assert sum(Decimal(r['platform_revenue_vnd']) for r in actual['trends'])==40000
    assert sum(Decimal(r['seller_net_vnd']) for r in actual['trends'])==830000
    exported=client.get('/api/v1/admin/mis/finance',params=query|dict(format='csv'))
    assert exported.status_code==200,exported.text
    rows=list(csv.DictReader(io.StringIO(exported.text.lstrip('\ufeff'))))
    assert len(rows)==1
    assert Decimal(rows[0]['Doanh thu phí giao nền tảng VND'])==0
    assert Decimal(rows[0]['Cước còn thuộc Seller VND'])==70000
    assert Decimal(rows[0]['Ghi có ví VND'])==830000
    assert Decimal(rows[0]['Lãi gộp sau điều chỉnh VND'])==40000
