"""Mixed cart uses approved explicit fulfillment groups and distinct payment receipts."""
from uuid import uuid4
from decimal import Decimal
import secrets
import pytest
from sqlalchemy import select,func,text
from app.models import User,Seller,SellerOrder,Order,SellerSettlement,WalletTransaction
from test_external_finance import carrier_finance,submit,apply,confirmed
from test_external_claims import claims,upload
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle,action,path
from test_external_checkout import checkout
from test_external_refund_postgres import funded_checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog


@pytest.mark.parametrize('outcome', ['PAID', 'EXPIRED', 'FAILED', 'CANCELLED', 'REFUND_AND_SETTLE'])
def test_two_carrier_payos_groups_keep_separate_payments_after_recovery(carrier_finance, monkeypatch, outcome):
    from datetime import datetime, timedelta, timezone

    from app.api import payos_routes
    from app.config import settings
    from app.models import Cart, CartItem, InventoryBatch, Payment, ProductVariant, Shop
    from app.services import payos_orders
    from app.services.payment_attempts import payos_attempt
    from app.services.payos import PayOSCheckout
    from test_external_shipping_tariffs import body
    from test_payos_checkout import create_response, signed

    target, first_batch = carrier_finance
    client, sessions, _, actor, base = target
    monkeypatch.setattr(settings, 'mixed_checkout_enabled', True)
    monkeypatch.setattr(payos_routes, 'checkout_available', lambda db, user_id: user_id == 2)
    monkeypatch.setattr(payos_routes, 'reconciliation_available', lambda: True)
    with sessions.begin() as db:
        db.add(User(id=4, full_name='Seller TEST', email='mixed-payos-seller@example.com', password_hash='fixture', role='SELLER'))
        db.flush()
        db.add(Seller(id=2, user_id=4, business_name='Seller TEST hai'))
        db.flush()
        db.get(Shop, 2).seller_id = 2
        db.get(ProductVariant, 3).shipping_method = 'EXTERNAL'
        batch = InventoryBatch(variant_id=3, batch_code='TEST-MIXED-PAYOS-LOT', quantity=20, available_quantity=20,
                               status='ACTIVE', expires_at=db.get(InventoryBatch, first_batch).expires_at)
        db.add(batch)
        db.flush()
        second_batch = batch.id
        supplier = db.scalar(text("INSERT INTO inventory_suppliers(shop_id,code,name) "
                                  "VALUES(2,'TEST_MIXED_PAYOS','Nhà cung cấp TEST') RETURNING id"))
        db.execute(text("INSERT INTO inventory_lot_details(batch_id,supplier_id,receipt_ref,unit_cost,shelf_policy) "
                        "VALUES(:batch,:supplier,'TEST-MIXED-PAYOS-RECEIPT',25000,'FEFO')"),
                   {'batch': second_batch, 'supplier': supplier})
        cart_id = db.scalar(select(Cart.id).where(Cart.user_id == 2))
        db.add(CartItem(cart_id=cart_id, product_id=2, variant_id=3, quantity=1))
        db.flush()
        first_line, second_line = db.scalars(select(CartItem.id).order_by(CartItem.variant_id)).all()

    actor[0] = 4
    rate = client.post('/seller/shops/2/external-tariffs', json=body(origin_code='79', destination_code='79', carrier='GHN'))
    assert rate.status_code == 200, rate.text
    actor[0] = 2
    requests = []
    for shop, line, tariff in ((1, first_line, base['external_tariffs']['1']), (2, second_line, rate.json()['id'])):
        payload = base | {'cart_item_ids': [line], 'mixed_shop_id': shop, 'external_tariffs': {str(shop): tariff}}
        response = client.post('/orders/external/quote', json=payload)
        assert response.status_code == 200, response.text
        quote = response.json()
        assert Decimal(quote['total_amount']) >= 1_000
        requests.append((payload | {'delivery_quote_token': quote['delivery_quote_token'], 'expected_total': quote['total_amount']},
                         {'Idempotency-Key': uuid4().hex}))

    key = secrets.token_hex(32)
    created_links = {}
    query_outcomes = {}

    def transport(method, path, data, headers):
        if method == 'POST':
            code = data['orderCode']
            assert code not in created_links
            link = uuid4().hex
            created_links[code] = (link, data['amount'])
            return create_response(key, data, link)
        assert method == 'GET'
        code = int(path.rsplit('/', 1)[-1])
        link, amount = created_links[code]
        return signed(key, dict(id=link, orderCode=code, amount=amount, amountPaid=0,
                                amountRemaining=amount, status=query_outcomes[code], transactions=[]))

    monkeypatch.setattr(payos_routes, 'gateway', lambda order_id=None: PayOSCheckout(
        'fixture', 'fixture', key, f'https://frontend.example.com/orders/{order_id}/payment' if order_id else '', transport))

    first_request, second_request = requests
    assert client.post('/orders/checkout', json=first_request[0], headers=first_request[1]).status_code == 201
    recovered = client.get('/orders/checkout/recovery', headers=first_request[1]).json()
    first_id = recovered['order_id']
    assert first_id and recovered['payment_method'] == 'PAYOS'
    first_link_path = f'/orders/{first_id}/payments/payos'
    assert client.post(first_link_path).status_code == 200
    assert client.post(first_link_path).status_code == 200
    blocked = client.post('/orders/checkout', json=second_request[0], headers=second_request[1])
    assert blocked.status_code == 409 and blocked.json()['detail'] == 'PAYOS_PENDING_ORDER_EXISTS'
    assert client.get('/orders/checkout/recovery', headers=second_request[1]).json() == {'order_id': None}
    with sessions() as db:
        assert db.scalar(select(func.count(Payment.id))) == 1
        assert db.get(CartItem, second_line).quantity == 1

    first_code, (first_link, first_amount) = next(iter(created_links.items()))
    captured = signed(key, dict(orderCode=first_code, amount=first_amount, currency='VND', paymentLinkId=first_link,
                                code='00', reference='TEST-MIXED-PREPAID-1'))
    assert client.post('/payments/payos/webhook', json=captured).status_code == 204
    second = client.post('/orders/checkout', json=second_request[0], headers=second_request[1])
    assert second.status_code == 201, second.text
    second_id = second.json()['id']
    first_parcel = client.get(f'/orders/{first_id}').json()['seller_orders'][0]['id']
    second_parcel = second.json()['seller_orders'][0]['id']
    assert second_id != first_id
    assert client.post('/orders/checkout', json=second_request[0], headers=second_request[1]).json()['id'] == second_id
    assert client.post(first_link_path).json()['status'] == 'PAID'
    second_link_path = f'/orders/{second_id}/payments/payos'
    assert client.post(second_link_path).status_code == 200
    assert client.post('/payments/payos/webhook', json=captured).status_code == 204
    assert len(created_links) == 2
    second_code = next(code for code in created_links if code != first_code)
    second_link, second_amount = created_links[second_code]
    second_paid = outcome in ('PAID', 'REFUND_AND_SETTLE')
    if second_paid:
        second_capture = signed(key, dict(orderCode=second_code, amount=second_amount, currency='VND',
                                          paymentLinkId=second_link, code='00', reference='TEST-MIXED-PREPAID-2'))
        for event in (second_capture, captured, second_capture):
            assert client.post('/payments/payos/webhook', json=event).status_code == 204
    else:
        query_outcomes[second_code] = outcome
        with sessions() as db:
            order = payos_orders.lock_order(db, second_id)
            attempt = payos_attempt(db, second_id, lock=True)
            if outcome == 'EXPIRED':
                expires = attempt['expires_at']

                class AfterExpiry(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return (expires + timedelta(seconds=1)).astimezone(tz or timezone.utc)

                with monkeypatch.context() as clock:
                    clock.setattr(payos_orders, 'datetime', AfterExpiry)
                    view = payos_orders.payment_view(db, order, attempt, can_create=True)
                    assert view['status'] == 'EXPIRED' and not view['can_create'] and view['qr_payload'] is None
            assert order.status == 'PENDING_PAYMENT'
        reconcile_url = f'/api/v1/admin/orders/{second_id}/payments/payos/reconcile'
        actor[0] = 1
        client.app.include_router(payos_routes.router, prefix='/api/v1')
        result, _, _ = confirmed(target, reconcile_url, {})
        assert result.status_code == 200, result.text
        actor[0] = 2

    if outcome == 'REFUND_AND_SETTLE':
        opened, _, _ = submit(target, first_parcel)
        assert opened.status_code == 201, opened.text
        assert Decimal(apply(target, opened.json()['id'], first_amount)[0].json()['outcome']['amount']) == first_amount
        actor[0] = 4
        for step in ('CONFIRM', 'PREPARE', 'PACK'):
            assert action(client, second_parcel, step)[0].status_code == 200
        tracking = 'TEST-MIXED-PAID-' + uuid4().hex[:10].upper()
        handed, _ = action(client, second_parcel, 'HANDOFF', carrier='GHN', tracking_code=tracking)
        assert handed.status_code == 200, handed.text
        actor[0] = 2
        receipt = client.get(path(second_parcel)).json()
        assert action(client, second_parcel, 'RECEIVE', handoff_event_id=receipt['handoff_event_id'],
                      receipt_lines=receipt['receipt_lines'])[0].status_code == 200
        actor[0] = 4
        doc, _ = upload(target, second_parcel)
        actor[0] = 1
        result, data, headers = confirmed(target, f'/api/v1/admin/finance/settlements/{second_parcel}', {
            'custody': 'PLATFORM', 'evidence_ref': 'external-doc:' + doc['id'], 'shipping_cost': 55_000,
            'confirmed_amount': second_amount,
        })
        assert result.status_code == 200, result.text
        assert client.post(f'/api/v1/admin/finance/settlements/{second_parcel}', content=data, headers=headers).status_code == 200

    with sessions() as db:
        assert db.get(Order, first_id).payment.status == ('REFUNDED' if outcome == 'REFUND_AND_SETTLE' else 'PAID')
        assert db.get(Order, first_id).total_amount == first_amount
        other = db.get(Order, second_id)
        assert other.payment.status == ('PAID' if second_paid else 'FAILED' if outcome == 'FAILED' else 'CANCELLED')
        assert other.total_amount == second_amount
        assert bool(other.items[0].inventory_reservation.get('released')) == (not second_paid)
        assert db.get(InventoryBatch, first_batch).available_quantity == (20 if outcome == 'REFUND_AND_SETTLE' else 19)
        assert db.get(InventoryBatch, second_batch).available_quantity == (19 if second_paid else 20)
        receipts = db.execute(text('SELECT amount_vnd, disposition FROM external_payment_receipts ORDER BY amount_vnd')).all()
        expected = [(first_amount, 'APPLIED')]
        if second_paid:
            expected.append((second_amount, 'APPLIED'))
        assert receipts == sorted(expected)
        if outcome == 'REFUND_AND_SETTLE':
            assert db.get(SellerSettlement, first_parcel) is None
            assert db.get(SellerSettlement, second_parcel).credit == second_amount - 40_000
            assert db.scalar(select(func.count(WalletTransaction.id))) == 1
            assert db.scalar(text('SELECT count(*) FROM public.external_refund_verifications')) == 1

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


from test_external_refund_postgres import funded_checkout


def test_two_shop_funded_mixed_cart_cancel_refund_sibling_settlement_and_mis(funded_checkout):
    from datetime import date,timedelta
    import csv,io
    from app.models import Shop,Cart,CartItem,ProductVariant,DeliveryJob,Payment,FinancialCase
    from test_external_shipping_tariffs import body
    from test_external_checkout import quote_and_checkout
    from app.services import payos_orders
    from app.services.payment_providers import PaymentObservation,PaymentStatus
    from app.services import financial_reconciliation
    target=funded_checkout;client,sessions,_,actor,base=target
    base['loyalty_points']=0
    with sessions.begin() as db:
        db.add(User(id=4,full_name='Funded second Seller',email='funded-second@example.com',password_hash='unused',role='SELLER'));db.flush()
        db.add(Seller(id=2,user_id=4,business_name='Funded second Shop'));db.flush()
        db.get(Shop,2).seller_id=2;db.get(ProductVariant,3).shipping_method='EXTERNAL'
        cart=db.scalar(select(Cart));db.add_all([CartItem(cart_id=cart.id,product_id=2,variant_id=3,quantity=1),
                                               CartItem(cart_id=cart.id,product_id=3,variant_id=4,quantity=1)])
    actor[0]=4
    tariff=client.post('/seller/shops/2/external-tariffs',json=body(origin_code='79',destination_code='79',carrier='GHN',divisor=5000))
    assert tariff.status_code==200,tariff.text
    base['external_tariffs']['2']=tariff.json()['id']
    with sessions() as db:ids=list(db.scalars(select(CartItem.id).where(CartItem.variant_id.in_([1,2,3]))))
    actor[0]=2
    # The mixed cart itself is refused; only the selected external group checks out.
    assert client.post('/orders/external/quote',json=base).status_code==409
    data,_,_,_=quote_and_checkout(target,cart_item_ids=ids)
    oid=data['id']
    with sessions() as db:
        order=payos_orders.lock_order(db,oid);attempt=payos_orders.reserve_attempt(db,order)
        assert order.total_amount==1769999
        payos_orders.apply_observation(db,order,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-FUNDED-MIXED'));db.commit()
        parcels={p.shop_id:p.id for p in order.seller_orders}
        assert len(parcels)==2
    first,second=parcels[1],parcels[2]
    # Full pre-handoff cancellation refunds net goods and ALL original freight.
    submitted,body_,key=submit(target,first,goods=799999,freight=100000)
    assert submitted.status_code==201,submitted.text
    cid=submitted.json()['id']
    assert client.post(f'/api/v1/admin/finance/parcels/{first}/reconciliation',json=body_,headers={'Idempotency-Key':key}).json()['id']==cid
    applied,raw,headers=apply(target,cid,899999)
    assert client.post(f'/api/v1/admin/finance/reconciliation/{cid}/decision',content=raw,headers=headers).status_code==200
    actor[0]=4
    for event in ('CONFIRM','PREPARE','PACK'):assert action(client,second,event)[0].status_code==200
    assert action(client,second,'HANDOFF',carrier='GHN',tracking_code='TEST-FUNDED-'+uuid4().hex[:10].upper())[0].status_code==200
    actor[0]=2;view=client.get(path(second)).json()
    assert action(client,second,'RECEIVE',handoff_event_id=view['handoff_event_id'],receipt_lines=view['receipt_lines'])[0].status_code==200
    actor[0]=4;doc,_=upload(target,second);actor[0]=1
    settled,raw,headers=confirmed(target,f'/api/v1/admin/finance/settlements/{second}',dict(custody='PLATFORM',evidence_ref='external-doc:'+doc['id'],shipping_cost=65000,confirmed_amount=870000))
    assert settled.status_code==200,settled.text
    assert client.post(f'/api/v1/admin/finance/settlements/{second}',content=raw,headers=headers).status_code==200
    with sessions() as db:
        assert db.get(Order,oid).payment_status=='PARTIALLY_REFUNDED'
        assert db.get(FinancialCase,cid).outcome['amount']=='899999.00'
        assert db.get(SellerOrder,first).status=='CANCELLED'
        assert db.get(SellerSettlement,first) is None
        row=db.get(SellerSettlement,second)
        assert (row.goods,row.commission,row.shipping_charge,row.shipping_cost,row.credit)==(800000,40000,70000,65000,830000)
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==1
        assert db.scalar(select(func.sum(WalletTransaction.amount)))==830000
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==1
        assert db.scalar(text('SELECT sum(platform_vnd) FROM commercial_voucher_funding_refunds'))==1
        assert db.scalar(select(func.count()).select_from(DeliveryJob))==0
        cart=db.scalar(select(CartItem));assert cart.variant_id==4 and cart.quantity==1
        assert db.get(ProductVariant,4).stock_quantity==20
        assert financial_reconciliation.audit_seller_ledger(db,db.get(Seller,2))['verified']
    today=date.today();query=dict(start=(today-timedelta(days=1)).isoformat(),end=(today+timedelta(days=2)).isoformat())
    actor[0]=1;response=client.get('/api/v1/admin/mis/finance',params=query)
    assert response.status_code==200,response.text
    report=response.json();summary=report['summary']
    assert Decimal(summary['refunds_vnd'])==899999
    assert Decimal(summary['shipping_revenue_vnd'])==0
    assert Decimal(summary['platform_revenue_vnd'])==40000
    assert Decimal(summary['seller_revenue_settled_vnd'])==830000
    assert Decimal(summary['gross_profit_after_refunds_vnd'])==40000
    assert sum(Decimal(r['shipping_revenue_vnd']) for r in report['trends'])==0
    assert sum(Decimal(r['platform_revenue_vnd']) for r in report['trends'])==40000
    exported=client.get('/api/v1/admin/mis/finance',params=query|dict(format='csv'))
    assert exported.status_code==200,exported.text
    rows=list(csv.DictReader(io.StringIO(exported.text.lstrip('\ufeff'))))
    assert sum(Decimal(r['Doanh thu phí giao nền tảng VND']) for r in rows)==0
    assert sum(Decimal(r['Hoàn tiền VND']) for r in rows)==899999
    assert sum(Decimal(r['Doanh thu nhà bán sau hoàn VND'] or 0) for r in rows)==830000


def test_mixed_cart_external_settlement_survives_uncollected_internal_failure(funded_checkout, monkeypatch, tmp_path):
    import base64
    from datetime import datetime, timedelta, timezone

    from app.api import routes
    from app.config import settings
    from app.models import (
        CartItem, CustomerAddress, DeliveryEvent, DeliveryJob, DeliverySlot,
        DeliveryZone, DriverEarning, DriverProfile, FinancialCase, OrderItem,
        Product, Shop, VoucherRedemption,
    )
    from app.services import financial_reconciliation, payos_orders
    from app.services.payment_providers import PaymentObservation, PaymentStatus
    from test_external_claims import image
    from test_external_checkout import quote_and_checkout
    from test_external_lifecycle import handoff

    client, sessions, _, actor, base = funded_checkout
    delivery_media = tmp_path / 'delivery_photos'
    delivery_media.mkdir()
    monkeypatch.setattr(settings, 'media_root', tmp_path)
    monkeypatch.setattr(routes, '_MEDIA_DIR', delivery_media)
    monkeypatch.setattr(settings, 'road_distance_provider', 'disabled')
    monkeypatch.setattr(settings, 'delivery_calendar_enabled', False)
    monkeypatch.setattr(routes, '_shop_road_estimate', lambda *args: (Decimal(2), 15))
    with sessions.begin() as db:
        db.add_all([
            User(id=4, full_name='Internal Seller TEST', email='internal-seller@example.invalid',
                 password_hash='unused', role='SELLER'),
            User(id=5, full_name='Internal Driver TEST', email='internal-driver@example.invalid',
                 password_hash='unused', role='DRIVER'),
        ])
        db.flush()
        local_seller = Seller(id=2, user_id=4, business_name='Internal Seller TEST')
        driver = DriverProfile(user_id=5, full_name='Internal Driver TEST', phone='0900000045', status='BUSY')
        db.add_all([local_seller, driver])
        db.flush()
        local_shop = db.get(Shop, 2)
        local_shop.seller_id = local_seller.id
        local_shop.latitude = Decimal('10.77')
        local_shop.longitude = Decimal('106.69')
        address = db.get(CustomerAddress, 1)
        address.latitude = Decimal('10.78')
        address.longitude = Decimal('106.70')
        db.get(Product, 3).shop_id = local_shop.id
        db.add_all([
            DeliveryZone(shop_id=local_shop.id, zone_name='TEST', radius_km=10, is_active=True),
            DeliverySlot(shop_id=local_shop.id, time_slot='17:00-18:00', capacity=5, is_active=True),
        ])
        cart_id = db.scalar(select(CartItem.cart_id).where(CartItem.variant_id == 1))
        local_item = CartItem(cart_id=cart_id, product_id=3, variant_id=4, quantity=1)
        db.add(local_item)
        db.flush()
        driver_id, local_item_id = driver.id, local_item.id
        carrier_item_ids = list(db.scalars(select(CartItem.id).where(CartItem.variant_id.in_([1, 2]))))

    carrier, request, carrier_key, _ = quote_and_checkout(
        funded_checkout, cart_item_ids=carrier_item_ids, loyalty_points=0,
    )
    carrier_id = carrier['id']
    carrier_parcel_id = carrier['seller_orders'][0]['id']
    assert tuple(Decimal(carrier[k]) for k in ('subtotal', 'delivery_fee', 'discount_amount', 'total_amount')) == (
        800000, 100000, 1, 899999,
    )
    actor[0] = 2
    replay = client.post('/orders/checkout', json=request, headers={'Idempotency-Key':carrier_key})
    assert replay.status_code in (200, 201) and replay.json()['id'] == carrier_id, replay.text
    local_request = {key: value for key, value in base.items() if not key.startswith('external_')}
    local_request.update(delivery_type='STANDARD', payment_method='COD', requested_time_slot='17:00-18:00',
                         cart_item_ids=[local_item_id], voucher_code=None, loyalty_points=0)
    local_headers = {'Idempotency-Key': uuid4().hex}
    local = client.post('/orders/checkout', json=local_request, headers=local_headers)
    assert local.status_code == 201, local.text
    local_id = local.json()['id']
    local_parcel_id = local.json()['seller_orders'][0]['id']
    assert local_id != carrier_id
    replay = client.post('/orders/checkout', json=local_request, headers=local_headers)
    assert replay.status_code in (200, 201) and replay.json()['id'] == local_id, replay.text

    paid = PaymentObservation(PaymentStatus.PAID, 'TEST-MIXED-ISOLATED-CAPTURE')
    with sessions.begin() as db:
        order = payos_orders.lock_order(db, carrier_id)
        original_attempt = payos_orders.reserve_attempt(db, order)
        payos_orders.apply_observation(db, order, original_attempt, paid)
        local_order = db.get(Order, local_id)
        assert local_order.payment.status == 'PENDING'
        assert local_order.payment.method == 'COD'
        assert local_order.discount_amount == 0 and local_order.subtotal == 500000
        assert local_order.payment.amount == 500000 + local_order.delivery_fee
        assert db.get(SellerOrder, local_parcel_id).fulfillment_method == 'INTERNAL'

    handoff(funded_checkout, carrier_parcel_id)
    actor[0] = 2
    view = client.get(path(carrier_parcel_id)).json()
    received, _ = action(client, carrier_parcel_id, 'RECEIVE',
                         handoff_event_id=view['handoff_event_id'], receipt_lines=view['receipt_lines'])
    assert received.status_code == 200, received.text
    actor[0] = 3
    invoice, _ = upload(funded_checkout, carrier_parcel_id)
    actor[0] = 1
    settlement_path = f'/api/v1/admin/finance/settlements/{carrier_parcel_id}'
    paid_out, raw, headers = confirmed(funded_checkout, settlement_path, {
        'custody':'PLATFORM', 'evidence_ref':'external-doc:'+invoice['id'],
        'shipping_cost':65000, 'confirmed_amount':899999,
    })
    assert paid_out.status_code == 200, paid_out.text

    # Seed an already assigned, arrived Driver attempt. Uploads and the two
    # failure/return transitions are exercised through the real guarded API.
    with sessions.begin() as db:
        local_parcel = db.get(SellerOrder, local_parcel_id)
        job = local_parcel.delivery.job or DeliveryJob(delivery_id=local_parcel.delivery.id)
        job.driver_id = driver_id
        job.status = 'ARRIVED_AT_CUSTOMER'
        job.picked_up_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)
        local_parcel.status = 'DELIVERING'
        local_parcel.delivery.status = 'IN_PROGRESS'
        local_parcel.order.status = 'DELIVERING'
        db.add(job)
        db.flush()
        job_id = job.id
    actor[0] = 5
    prefix = f'/drivers/jobs/{job_id}'
    proof = base64.b64decode(image())
    called = client.post(prefix+'/photos', data={'phase':'FAILED_CALL'}, files={'file':('call.png', proof, 'image/png')})
    assert called.status_code == 201, called.text
    failure = {'reason_code':'RECIPIENT_UNAVAILABLE', 'contact_outcome':'NO_ANSWER'}
    result = client.post(prefix+'/failed-attempt', json=failure)
    assert result.status_code == 200 and result.json()['status'] == 'RETURN_PENDING', result.text
    returned = client.post(prefix+'/photos', data={'phase':'RETURN_TO_SHOP'}, files={'file':('return.png', proof, 'image/png')})
    assert returned.status_code == 201, returned.text
    result = client.post(prefix+'/complete-return')
    assert result.status_code == 200 and result.json()['status'] == 'FAILED', result.text
    assert client.post(prefix+'/complete-return').status_code == 409
    assert client.post(prefix+'/failed-attempt', json=failure).status_code == 409

    actor[0] = 1
    denied, _, _ = confirmed(funded_checkout, f'/api/v1/admin/finance/settlements/{local_parcel_id}', {
        'custody':'PLATFORM', 'evidence_ref':'no-collected-cod-test', 'shipping_cost':0, 'confirmed_amount':500000,
    })
    assert denied.status_code == 409, denied.text
    from app.api.routes import router as storefront_router
    client.app.include_router(storefront_router, prefix='/api/v1')
    denied, _, _ = confirmed(funded_checkout, f'/api/v1/admin/delivery-jobs/{job_id}/failed-return/refund', {
        'reason':'No captured COD or refund proof on this TEST delivery',
    })
    assert denied.status_code == 409, denied.text
    assert client.post(settlement_path, content=raw, headers=headers).status_code == 200

    with sessions.begin() as db:
        order = payos_orders.lock_order(db, carrier_id)
        attempt = payos_orders.payos_attempt(db, order.id, lock=True)
        assert attempt is not None
        payos_orders.apply_observation(db, order, attempt, paid)
        assert (order.status, order.payment.status) == ('DELIVERED', 'PAID')
        local_order = db.get(Order, local_id)
        assert (local_order.status, local_order.payment.status) == ('FAILED', 'PENDING')
        assert local_order.payment.paid_at is None
        assert db.get(SellerSettlement, local_parcel_id) is None
        assert db.get(SellerOrder, carrier_parcel_id).delivery is None
        settled = db.get(SellerSettlement, carrier_parcel_id)
        # The parcel records customer goods net of the 1 VND voucher.
        # Its platform funding is restored for Seller payout before commission.
        assert (settled.goods, settled.commission, settled.shipping_charge, settled.shipping_cost, settled.credit) == (
            799999, 40000, 100000, 65000, 860000,
        )
        assert db.scalar(select(func.count()).select_from(Order)) == 2
        assert db.scalar(select(func.count()).select_from(DeliveryJob)) == 1
        assert db.scalar(select(func.count()).select_from(DriverEarning)) == 0
        transitions = db.scalars(select(DeliveryEvent.event_type).where(
            DeliveryEvent.delivery_job_id == job_id,
            DeliveryEvent.event_type.in_(['FAILED_DELIVERY_RETURN_STARTED', 'FAILED_DELIVERY_RETURNED']),
        ).order_by(DeliveryEvent.id)).all()
        assert transitions == ['FAILED_DELIVERY_RETURN_STARTED', 'FAILED_DELIVERY_RETURNED']
        assert db.scalar(select(func.count()).select_from(FinancialCase)) == 0
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications')) == 0
        assert db.scalar(text("SELECT count(*) FROM external_payment_receipts WHERE disposition='APPLIED'")) == 1
        assert db.scalar(select(func.count()).select_from(VoucherRedemption)) == 1
        assert db.scalar(text('SELECT sum(platform_vnd) FROM commercial_voucher_item_funding')) == 1
        assert db.scalar(select(func.count()).select_from(WalletTransaction)) == 1
        assert db.get(WalletTransaction, settled.ledger_id).amount == 860000
        assert financial_reconciliation.audit_seller_ledger(db, db.get(Seller, 1))['verified']
        assert db.scalars(select(OrderItem.variant_id).where(OrderItem.order_id == local_id)).all() == [4]
        assert db.scalar(select(func.count()).select_from(CartItem)) == 0

    now = datetime.now(timezone.utc).date()
    report = client.get('/api/v1/admin/mis/finance', params={
        'start':(now-timedelta(days=1)).isoformat(), 'end':(now+timedelta(days=2)).isoformat(),
    })
    assert report.status_code == 200, report.text
    data = report.json()
    by_order = {row['order_id']:row for row in data['rows']}
    assert by_order[local_id]['revenue_stage'] == 'EXCLUDED'
    assert by_order[local_id]['ledger_id'] is None
    assert Decimal(by_order[local_id]['external_receipts_vnd']) == 0
    assert by_order[carrier_id]['revenue_stage'] == 'SETTLED'
    assert by_order[carrier_id]['ledger_status'] == 'MATCHED'
    assert Decimal(by_order[carrier_id]['platform_marketing_cost_vnd']) == 1
    summary = data['summary']
    for field, expected in {
        'collected_vnd':899999, 'paid_goods_after_refunds_vnd':799999,
        'seller_revenue_settled_vnd':860000, 'platform_revenue_vnd':40000,
        'platform_shipping_settled_vnd':0, 'refunds_vnd':0, 'gross_profit_after_refunds_vnd':39999,
    }.items():
        assert Decimal(summary[field]) == expected, (field, summary[field])


def test_mixed_checkout_recovers_committed_external_and_retries_only_out_of_stock_internal_group(checkout, monkeypatch):
    from app.api import routes
    from app.config import settings
    from app.models import CartItem, CheckoutRequest, CustomerAddress, DeliverySlot, DeliveryZone, Payment, Product, ProductVariant, Shop

    client, sessions, _, actor, external_payload = checkout
    actor[0] = 2
    with sessions.begin() as db:
        external_item = db.scalar(select(CartItem).where(CartItem.variant_id == 1))
        external_item_id = external_item.id
        internal_item = CartItem(cart_id=external_item.cart_id, product_id=3, variant_id=4, quantity=1)
        db.add(internal_item)
        db.get(ProductVariant, 4).stock_quantity = 0
        shop = db.get(Shop, 2)
        db.get(Product, 3).shop_id = shop.id
        shop.latitude, shop.longitude = Decimal('10.77'), Decimal('106.69')
        address = db.get(CustomerAddress, 1)
        address.latitude, address.longitude = Decimal('10.78'), Decimal('106.70')
        db.add_all([
            DeliveryZone(shop_id=shop.id, zone_name='TEST', radius_km=10, is_active=True),
            DeliverySlot(shop_id=shop.id, time_slot='17:00-18:00', capacity=5, is_active=True),
        ])
        db.flush()
        internal_item_id = internal_item.id
    monkeypatch.setattr(settings, 'road_distance_provider', 'disabled')
    monkeypatch.setattr(settings, 'delivery_calendar_enabled', False)
    monkeypatch.setattr(routes, '_shop_road_estimate', lambda *args: (Decimal(2), 15))

    def recovery(headers):
        response = client.get('/orders/checkout/recovery', headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    external_request = external_payload | {'cart_item_ids': [external_item_id]}
    external_quote = client.post('/orders/external/quote', json=external_request)
    assert external_quote.status_code == 200, external_quote.text
    quote = external_quote.json()
    external_request |= {'delivery_quote_token': quote['delivery_quote_token'], 'expected_total': quote['total_amount']}
    external_key = {'Idempotency-Key': uuid4().hex}
    # Simulate an ACK discarded after commit. Recover with the original key rather
    # than submit another group or read the first checkout result.
    assert client.post('/orders/checkout', json=external_request, headers=external_key).status_code == 201
    recovered = recovery(external_key)
    external_order_id = recovered['order_id']
    assert external_order_id and recovered['payment_method'] == 'PAYOS'

    internal_request = {key: value for key, value in external_payload.items() if not key.startswith('external_')}
    internal_request.update(
        cart_item_ids=[internal_item_id], delivery_type='STANDARD',
        payment_method='COD', requested_time_slot='17:00-18:00',
    )
    internal_key = {'Idempotency-Key': uuid4().hex}
    rejected = client.post('/orders/checkout', json=internal_request, headers=internal_key)
    assert rejected.status_code == 400, rejected.text
    assert 'only has 0 item(s) left' in rejected.json()['detail']
    assert recovery(internal_key) == {'order_id': None}
    assert recovery(external_key) == recovered

    with sessions.begin() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 1
        assert db.scalar(select(func.count()).select_from(Payment)) == 1
        assert db.get(Order, external_order_id).status == 'PENDING_PAYMENT'
        assert db.get(ProductVariant, 1).stock_quantity == 19
        assert db.get(CartItem, internal_item_id).quantity == 1
        db.get(ProductVariant, 4).stock_quantity = 1

    retry = client.post('/orders/checkout', json=internal_request, headers=internal_key)
    assert retry.status_code == 201, retry.text
    internal_order = retry.json()
    assert internal_order['id'] != external_order_id
    assert recovery(internal_key) == {'order_id': internal_order['id'], 'payment_method': 'COD'}
    duplicate = client.post('/orders/checkout', json=internal_request, headers=internal_key)
    assert duplicate.status_code == 200 and duplicate.json()['id'] == internal_order['id']
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(CheckoutRequest)) == 2
        assert db.scalar(select(func.count()).select_from(Payment)) == 2
        assert db.scalar(select(func.count()).select_from(CartItem)) == 0
        assert db.get(ProductVariant, 1).stock_quantity == 19
        assert db.get(ProductVariant, 4).stock_quantity == 0
        assert db.get(Order, external_order_id).status == 'PENDING_PAYMENT'
    assert recovery(external_key) == recovered


def test_mixed_checkout_same_shop_quotes_are_isolated_and_required(funded_checkout, monkeypatch):
    from app.api import routes
    from app.config import settings
    from app.models import CartItem, CustomerAddress, DeliverySlot, DeliveryZone, Payment, ProductVariant, Shop, Voucher

    client, sessions, _, actor, fixture_input = funded_checkout
    base = {key: value for key, value in fixture_input.items() if key not in {'voucher_code', 'loyalty_points'}}
    actor[0] = 2
    with sessions.begin() as db:
        carrier = db.scalar(select(CartItem).where(CartItem.variant_id == 1))
        parcel_ids = [carrier.id]
        shop = db.get(Shop, 1)
        shop.latitude, shop.longitude = Decimal('21.03'), Decimal('105.85')
        local_id = db.scalar(select(CartItem.id).where(CartItem.variant_id == 2))
        db.get(ProductVariant, 2).shipping_method = 'INTERNAL'
        db.add_all([CustomerAddress(id=2, customer_id=2, recipient_name='Khách Kiểm Thử',
                    recipient_phone='0900000001', address='14 Đường Kiểm Thử', city=shop.city,
                    latitude=Decimal('21.04'), longitude=Decimal('105.86')),
                    DeliveryZone(shop_id=1, zone_name='TEST', radius_km=10, is_active=True),
                    DeliverySlot(shop_id=1, time_slot='17:00-18:00', capacity=5, is_active=True),
                    Voucher(code='MIXED-PLATFORM-TEST', name='Phạm vi toàn sàn TEST',
                            discount_type='FIXED', discount_value=1000, scope='PLATFORM'),
                    Voucher(code='MIXED-SHOP-TEST', name='Voucher Shop TEST',
                            discount_type='FIXED', discount_value=1000, scope='SHOP', shop_id=1)])

    monkeypatch.setattr(settings, 'road_distance_provider', 'disabled')
    monkeypatch.setattr(settings, 'delivery_calendar_enabled', False)
    monkeypatch.setattr(routes, '_shop_road_estimate', lambda *args: (Decimal(2), 15))
    external = base | {'mixed_shop_id': 1, 'cart_item_ids': parcel_ids}
    internal = {key:value for key,value in base.items() if not key.startswith('external_')}
    internal |= dict(address_id=2,mixed_shop_id=1, cart_item_ids=[local_id], delivery_type='STANDARD',
                     payment_method='COD', requested_time_slot='17:00-18:00')
    quote_params = dict(address_id=internal['address_id'], delivery_type='STANDARD',
                        delivery_date=internal['requested_delivery_date'],
                        time_slot=internal['requested_time_slot'], cart_item_ids=str(local_id), mixed_shop_id=1)
    assert client.post('/orders/external/quote', json=external).status_code == 403
    assert client.get('/delivery-quote', params=quote_params).status_code == 403
    monkeypatch.setattr(settings, 'mixed_checkout_enabled', True)
    assert client.post('/orders/external/quote', json=external | {'mixed_shop_id':2}).status_code == 409
    assert client.get('/delivery-quote', params=quote_params | {'cart_item_ids':str(parcel_ids[0])}).status_code == 409
    denied = client.post('/orders/external/quote', json=external | {'voucher_code':'MIXED-PLATFORM-TEST'})
    assert denied.status_code == 409 and 'Voucher toàn sàn' in denied.json()['detail']
    assert client.get('/delivery-quote', params=quote_params | {'voucher_code':'MIXED-PLATFORM-TEST'}).status_code == 409
    assert client.post('/vouchers/validate', params=quote_params | {'code':'MIXED-PLATFORM-TEST'}).status_code == 409
    local_key = {'Idempotency-Key':uuid4().hex}
    response = client.post('/orders/checkout', json=internal, headers=local_key)
    assert response.status_code == 409 and response.json()['detail'] == 'DELIVERY_QUOTE_CHANGED'
    local_quote = client.get('/delivery-quote', params=quote_params)
    assert local_quote.status_code == 200 and local_quote.json()['eligible'], local_quote.text
    local_quote = local_quote.json()
    shop_discount = client.post('/vouchers/validate', params=quote_params | {'code':'MIXED-SHOP-TEST'})
    assert shop_discount.status_code == 200, shop_discount.text
    shop_discount = shop_discount.json()
    assert Decimal(shop_discount['discount_amount']) == 1000
    carrier_quote = client.post('/orders/external/quote', json=external)
    assert carrier_quote.status_code == 200, carrier_quote.text
    carrier_quote = carrier_quote.json()
    assert local_quote['quote_expires_at'] and carrier_quote['quote_expires_at']
    wrong_quote = internal | dict(expected_total=local_quote['total_amount'],
                                  delivery_quote_token=carrier_quote['delivery_quote_token'])
    assert client.post('/orders/checkout', json=wrong_quote, headers=local_key).status_code == 409
    carrier_key = {'Idempotency-Key':uuid4().hex}
    external |= dict(expected_total=carrier_quote['total_amount'], delivery_quote_token=carrier_quote['delivery_quote_token'])
    internal |= dict(voucher_code='MIXED-SHOP-TEST', expected_total=shop_discount['total'],
                     delivery_quote_token=shop_discount['delivery_quote']['delivery_quote_token'])
    committed = [client.post('/orders/checkout', json=external, headers=carrier_key),
                 client.post('/orders/checkout', json=internal, headers=local_key)]
    assert [r.status_code for r in committed] == [201,201], [r.text for r in committed]
    assert client.post('/orders/checkout', json=internal, headers=local_key).status_code == 200
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 2
        payments = {row.method:row for row in db.scalars(select(Payment))}
        assert payments['PAYOS'].amount == Decimal(carrier_quote['total_amount'])
        assert payments['COD'].amount == Decimal(local_quote['total_amount']) - 1000
        assert payments['PAYOS'].status == payments['COD'].status == 'PENDING'
