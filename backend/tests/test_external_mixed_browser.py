"""Actual Customer cart/group/quote/checkout HTTP and PostgreSQL fixture."""
import json
import os
from pathlib import Path
import threading
import time
from decimal import Decimal

import pytest
from sqlalchemy import select,func,text
from app.models import User,Seller,Shop,Cart,CartItem,ProductVariant,Order,Payment,DeliveryJob,WalletTransaction
from test_external_refund_postgres import funded_checkout
from test_external_finance import carrier_finance
from test_external_claims import claims
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight,body
from test_catalog_verified_sales_search import catalog


@pytest.mark.skipif(os.getenv('FLOWER_MIXED_BROWSER')!='1',
                   reason='Requires real Customer mixed-cart HTTP/browser bridge on admitted PostgreSQL')
def test_customer_real_mixed_cart_browser(funded_checkout):
    run_customer_mixed_browser(funded_checkout)


@pytest.mark.skipif(os.getenv('FLOWER_MIXED_BROWSER') != '1',
                    reason='Requires real Customer grouped-checkout HTTP/browser bridge on admitted PostgreSQL')
def test_customer_real_checkout_groups_browser(funded_checkout, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'mixed_checkout_enabled', True)
    run_customer_mixed_browser(funded_checkout, grouped=True)


def run_customer_mixed_browser(funded_checkout, *, grouped=False):
    import uvicorn
    from app.main import storefront_mode
    target=funded_checkout;client,sessions,_,actor,base=target
    with sessions.begin() as db:
        db.get(User,2).email='mixed-customer@example.com'
        db.add(User(id=4,full_name='Nhà bán TEST hai',email='mixed-seller@example.com',password_hash='unused',role='SELLER'))
        db.flush();db.add(Seller(id=2,user_id=4,business_name='Shop TEST hai'));db.flush()
        db.get(Shop,2).seller_id=2;db.get(ProductVariant,3).shipping_method='EXTERNAL'
        cart=db.scalar(select(Cart));db.add_all([CartItem(cart_id=cart.id,product_id=2,variant_id=3,quantity=1),
                                               CartItem(cart_id=cart.id,product_id=3,variant_id=4,quantity=1)])
    actor[0]=4
    result=client.post('/seller/shops/2/external-tariffs',json=body(origin_code='79',destination_code='79',carrier='GHN',divisor=5000))
    assert result.status_code==200,result.text
    actor[0]=2
    client.app.get('/storefront-mode')(storefront_mode)
    with sessions() as db:
        meta={'customer':2,'grouped':grouped,'voucher':'TEST-M2-FUND','shops':[{'name':db.get(Shop,i).name,'tariff':base['external_tariffs']['1'] if i==1 else result.json()['id']} for i in (1,2)],
              'dispatch':base['external_dispatch_date'],'arrival':base['requested_delivery_date'],'internal_name':'Cúc Hồng Dịu Dàng','subtotal':1600000,'freight':170000,'discount':1,'total':1769999}
    evidence=Path('/evidence')
    server=uvicorn.Server(uvicorn.Config(client.app,host='127.0.0.1',port=8188,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    try:
        deadline=time.monotonic()+15
        while not server.started:
            assert time.monotonic()<deadline;time.sleep(.05)
        (evidence/'browser-ready.json').write_text(json.dumps(meta),encoding='utf8')
        deadline=time.monotonic()+180
        while not (evidence/'browser-result.json').exists():
            assert time.monotonic()<deadline;time.sleep(.1)
        assert json.loads((evidence/'browser-result.json').read_text())['exit_code']==0
        with sessions() as db:
            orders=list(db.scalars(select(Order)));assert len(orders)==1
            order=orders[0]
            assert order.delivery_type=='EXTERNAL' and order.status=='PENDING_PAYMENT' and order.payment_status=='UNPAID'
            if grouped:
                assert order.total_amount == Decimal('899999')
                assert [p.shop_id for p in order.seller_orders] == [1]
                assert list(db.scalars(text('SELECT freight_vnd FROM external_shipments'))) == [100000]
                assert db.scalar(select(func.count()).select_from(DeliveryJob)) == 0
                assert db.scalar(select(func.count()).select_from(WalletTransaction)) == 0
                assert db.scalar(select(func.count()).select_from(Payment)) == 1
                assert sorted(db.scalars(select(CartItem.variant_id))) == [3, 4]
                assert list(db.scalars(text('SELECT platform_vnd FROM commercial_voucher_item_funding WHERE platform_vnd>0'))) == [1]
                return
            assert order.total_amount==Decimal(meta['total'])
            assert sorted(p.fulfillment_method for p in order.seller_orders)==['EXTERNAL','EXTERNAL']
            assert sorted(db.scalars(text('SELECT freight_vnd FROM external_shipments')))==[70000,100000]
            assert db.scalar(select(func.count()).select_from(DeliveryJob))==0
            assert db.scalar(select(func.count()).select_from(WalletTransaction))==0
            assert db.scalar(select(func.count()).select_from(Payment))==1
            cart=list(db.scalars(select(CartItem)));assert len(cart)==1 and cart[0].variant_id==4 and cart[0].quantity==1
            assert db.get(ProductVariant,4).stock_quantity==20
            funding=db.execute(text('SELECT order_item_id,platform_vnd FROM commercial_voucher_item_funding WHERE platform_vnd>0')).all()
            assert len(funding)==1 and funding[0].platform_vnd==1
    finally:
        server.should_exit=True;thread.join(5)
