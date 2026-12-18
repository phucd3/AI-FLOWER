"""Actual Customer cart/group/quote/checkout HTTP and PostgreSQL fixture."""
import json
import os
from pathlib import Path
import threading
import time
from decimal import Decimal

import pytest
from sqlalchemy import select,func,text
from app.models import User,Seller,Shop,Cart,CartItem,ProductVariant,Order,Payment,DeliveryJob,WalletTransaction,Voucher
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


@pytest.mark.skipif(os.getenv('FLOWER_MIXED_BROWSER') != '1',
                    reason='Requires real Customer voucher reservation HTTP/browser bridge on admitted PostgreSQL')
def test_customer_real_mixed_voucher_browser(funded_checkout, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'mixed_checkout_enabled', True)
    run_customer_mixed_browser(funded_checkout, grouped=True, shared_voucher=True)


@pytest.mark.skipif(os.getenv('FLOWER_SHIP_PREVIEW_BROWSER') not in {'chrome', 'edge'},
                    reason='Requires actual Chrome or Edge and admitted PostgreSQL')
def test_customer_real_shipping_preview_browser(funded_checkout, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'mixed_checkout_enabled', True)
    monkeypatch.setattr(settings, 'shipping_voucher_preview_enabled', True)
    three_vouchers = os.getenv('FLOWER_THREE_VOUCHER_BROWSER') == '1'
    shipping_order = three_vouchers or os.getenv('FLOWER_SHIP_ORDER_BROWSER') == '1'
    monkeypatch.setattr(settings, 'shipping_voucher_hold_enabled', shipping_order)
    run_customer_mixed_browser(funded_checkout, grouped=True,
                               shipping_preview=os.environ['FLOWER_SHIP_PREVIEW_BROWSER'], shipping_order=shipping_order,
                               stacked=three_vouchers or os.getenv('FLOWER_STACKED_VOUCHER_BROWSER') == '1',
                               three_vouchers=three_vouchers)


def run_customer_mixed_browser(funded_checkout, *, grouped=False, shared_voucher=False, shipping_preview=None,
                               shipping_order=False, stacked=False, three_vouchers=False):
    import uvicorn
    from app.main import storefront_mode
    target=funded_checkout;client,sessions,_,actor,base=target
    with sessions.begin() as db:
        db.get(User,2).email='mixed-customer@example.com'
        if shipping_order:
            db.get(User,1).email='shipping-admin@example.com'
            db.get(User,3).email='shipping-seller@example.com'
        db.add(User(id=4,full_name='Nhà bán TEST hai',email='mixed-seller@example.com',password_hash='unused',role='SELLER'))
        db.flush();db.add(Seller(id=2,user_id=4,business_name='Shop TEST hai'));db.flush()
        db.get(Shop,2).seller_id=2;db.get(ProductVariant,3).shipping_method='EXTERNAL'
        cart=db.scalar(select(Cart));db.add_all([CartItem(cart_id=cart.id,product_id=2,variant_id=3,quantity=1),
                                               CartItem(cart_id=cart.id,product_id=3,variant_id=4,quantity=1)])
        if shared_voucher or shipping_preview:
            from test_marketplace_postgres_migrations import script
            db.execute(text('CREATE TABLE public.commercial_provenance (data_mode text NOT NULL)'))
            db.execute(text("INSERT INTO public.commercial_provenance VALUES ('TEST')"))
        if shared_voucher or stacked:
            script(db, '20261217_mixed_voucher_checkout_test.up.sql')
            voucher = db.scalar(select(Voucher).where(Voucher.code=='TEST-M2-FUND'))
            voucher.scope, voucher.shop_id, voucher.discount_value, voucher.usage_limit = 'PLATFORM', None, 3, 1
            if stacked:
                voucher.discount_value = 30000
                db.add(Voucher(code='SHOP-STACK-TEST',name='Voucher Shop tổng hợp TEST',scope='SHOP',shop_id=1,
                    discount_type='FIXED',discount_value=50000,min_subtotal=0,is_active=True,
                    usage_limit=1,per_customer_limit=1))
            db.execute(text("UPDATE commercial_voucher_terms SET product_ids='[1,2]'"))
        if shipping_preview:
            script(db, '20261217_shipping_voucher_preview_test.up.sql')
            if shipping_order:
                script(db, '20261217_shipping_voucher_orders_test.up.sql')
                script(db, '20261217_shipping_voucher_settlement_test.up.sql')
                if three_vouchers:
                    script(db, '20261218_carrier_voucher_stack_test.up.sql')
            else:
                db.execute(text("""
                    INSERT INTO shipping_voucher_preview_policies
                      (code,version,funding_source,fulfillment,starts_at,ends_at,fixed_vnd)
                    VALUES ('SHIP-TEST','shipping-test-v1','PLATFORM_FUNDED','{EXTERNAL}',
                        now()-interval '1 day',now()+interval '1 day',20000)
                """))
    actor[0]=4
    result=client.post('/seller/shops/2/external-tariffs',json=body(origin_code='79',destination_code='79',carrier='GHN',divisor=5000))
    assert result.status_code==200,result.text
    actor[0]=2
    client.app.get('/storefront-mode')(storefront_mode)
    if shipping_order:
        from fastapi import Header
        from app.api.routes import router
        from app.auth import current_user

        def fixture_actor(x_shipping_test_actor: int = Header()):
            if x_shipping_test_actor not in (1, 2, 3):
                raise ValueError('Unknown isolated browser fixture identity')
            with sessions() as db:
                return db.get(User, x_shipping_test_actor)

        client.app.include_router(router, prefix='/api/v1')
        client.app.dependency_overrides[current_user] = fixture_actor

    with sessions() as db:
        meta={'customer':2,'grouped':grouped,'shared_voucher':shared_voucher,'shipping_preview':shipping_preview,'shipping_order':shipping_order,'stacked':stacked,'voucher':'TEST-M2-FUND','shops':[{'name':db.get(Shop,i).name,'tariff':base['external_tariffs']['1'] if i==1 else result.json()['id']} for i in (1,2)],
              'dispatch':base['external_dispatch_date'],'arrival':base['requested_delivery_date'],'internal_name':'Cúc Hồng Dịu Dàng','subtotal':1600000,'freight':170000,'discount':1,'total':1769999}
        if stacked:
            meta['stack_excluded'] = [row.product.name for row in db.scalars(
                select(CartItem).where(CartItem.variant_id.in_((3,4))))]
            meta['three_vouchers'] = three_vouchers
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
            if shipping_order:
                order = db.scalar(select(Order))
                assert order is not None and order.delivery_fee == 80000
                if three_vouchers:
                    assert db.scalars(select(Order.id)).one() == order.id
                    payment = db.scalars(select(Payment)).one()
                    assert order.status == 'PENDING_PAYMENT' and order.payment_status == 'UNPAID'
                    assert payment.method == 'PAYOS' and payment.status == 'PENDING'
                    assert payment.amount == order.total_amount == 800000
                    assert order.subtotal == 800000 and order.discount_amount == 80000
                    assert db.execute(text('SELECT code,discount_amount FROM voucher_redemptions')).one() == (
                        'TEST-M2-FUND', 30000)
                    assert db.execute(text("SELECT terms->>'code',discount_vnd FROM carrier_shop_vouchers")).one() == (
                        'SHOP-STACK-TEST', 50000)
                    assert db.scalar(text('SELECT sum(discount_vnd) FROM carrier_shop_voucher_items')) == 50000
                    assert db.scalar(text('SELECT sum(platform_vnd) FROM commercial_voucher_item_funding')) == 30000
                    assert db.scalar(text('SELECT count(*) FROM public.mixed_voucher_orders')) == 0
                else:
                    assert db.scalar(select(Payment.amount)) == order.total_amount == (850000 if stacked else 880000)
                if stacked and not three_vouchers:
                    assert order.discount_amount == 30000
                    assert db.scalar(text('SELECT count(*) FROM public.mixed_voucher_orders')) == 1
                    assert db.scalar(text('SELECT sum(platform_vnd) FROM public.commercial_voucher_item_funding')) == 30000
                allocation = db.execute(text('SELECT snapshot FROM public.shipping_voucher_order_allocations')).scalar_one()
                assert (allocation['original_shipping_vnd'], allocation['platform_funded_vnd'],
                        allocation['seller_freight_entitlement_vnd']) == (100000,20000,100000)
                assert db.execute(text('SELECT code,issued_by FROM public.shipping_voucher_preview_policies ORDER BY code')).all() == [
                    ('SHIP-SELLER',3), ('SHIP-TEST',1)]
                assert db.scalar(select(DeliveryJob.id)) is None
                assert db.scalar(select(WalletTransaction.id)) is None
                return
            if shipping_preview:
                assert db.scalar(select(Order.id)) is None
                assert db.scalar(select(Payment.id)) is None
                assert db.scalar(select(WalletTransaction.id)) is None
                return
            orders=list(db.scalars(select(Order)));assert len(orders)==1
            order=orders[0]
            assert order.delivery_type=='EXTERNAL' and order.status=='PENDING_PAYMENT' and order.payment_status=='UNPAID'
            if shared_voucher:
                assert order.total_amount == Decimal('899998') and order.discount_amount == Decimal(2)
                assert db.scalar(select(Voucher.used_count).where(Voucher.code=='TEST-M2-FUND')) == 1
                assert db.scalar(text('SELECT count(*) FROM public.mixed_voucher_orders')) == 1
                assert db.scalar(text('SELECT count(*) FROM public.mixed_voucher_cancellations')) == 1
                assert db.scalar(text('SELECT sum(platform_vnd) FROM public.commercial_voucher_item_funding')) == 2
                assert sorted(db.scalars(select(CartItem.variant_id))) == [3, 4]
                return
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
        if shipping_preview:
            with sessions.begin() as db:
                if three_vouchers:
                    db.execute(text('DROP TRIGGER carrier_shop_voucher_applied_refund ON public.financial_cases'))
                    db.execute(text('DROP TRIGGER carrier_shop_voucher_manifest_proof ON public.external_shipments'))
                    db.execute(text('DROP TABLE carrier_shop_voucher_releases, carrier_shop_voucher_refunds, '
                                    'carrier_shop_voucher_items, carrier_shop_vouchers'))
                    db.execute(text('DROP FUNCTION record_carrier_shop_voucher_refund(), guard_carrier_shop_voucher(), '
                                    'preserve_carrier_shop_voucher(), guard_carrier_shop_voucher_release()'))
                if shipping_order:
                    from test_mixed_voucher_reservations_pg import drop_shipping_order_fixture
                    drop_shipping_order_fixture(db)
                db.execute(text('DROP TABLE public.shipping_voucher_holds, public.shipping_voucher_closed_requests, '
                                'public.shipping_voucher_preview_policies' + ('' if stacked else ', public.commercial_provenance')))
                db.execute(text('DROP FUNCTION public.protect_shipping_voucher_preview_policy(), public.verify_shipping_voucher_hold()'))
        if shared_voucher or stacked:
            with sessions.begin() as db:
                db.execute(text('DROP TABLE public.mixed_voucher_cancellations, public.mixed_voucher_orders, '
                                'public.mixed_voucher_groups, public.mixed_voucher_plans, public.mixed_voucher_closed_requests, '
                                'public.commercial_provenance'))
                db.execute(text('DROP FUNCTION public.protect_mixed_voucher_history(), public.verify_mixed_voucher_totals(), '
                                'public.verify_mixed_voucher_order(), public.verify_mixed_voucher_cancellation(), '
                                'public.lock_mixed_voucher_lifecycle()'))
