"""Exercise the existing voucher and points algorithms through a two-shop TEST checkout."""
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from fastapi import Response
from sqlalchemy import select, text

from app.api import routes
from app.config import settings
from app.database import SessionLocal
from app.models import AvailabilityCalendar, Cart, CartItem, DeliverySlot, DeliveryZone, Order, Product, ProductVariant
from app.models import Seller, SellerOrder, Shop, User, Voucher
from app.schemas import CheckoutIn
from app.services import commercial_loyalty as loyalty, commercial_vouchers as vouchers, financial_sources_w05 as sources
from app.services.road_distance_service import SimulatedDemoRoadDistanceProvider

import finance_ui_w04_rehearsal as w04
import financial_ledger_w03_rehearsal as w03
import wallet_policy_w02_rehearsal as w02

POLICY='{"earn_vnd":10000,"earn_points":1,"redeem_vnd":1000,"max_redeem_percent":10,"expiry_days":365}'


def source_schema():
    for file in ("20261201_crm_core.up.sql","20261202_crm_policy_history.up.sql",
                 "20261204_commercial_loyalty_lots.up.sql","20261205_commercial_loyalty_checkout.up.sql",
                 "20261205_commercial_loyalty_refunds.up.sql"):
        w04.migrate(file)


def seed_offer():
    earned_order,_,_=w03.order_fixture(1,"WALLET")
    day=routes._business_today()
    with SessionLocal.begin() as db:
        policy_id=db.scalar(text("""
            INSERT INTO public.crm_policy_versions(policy_type,version,status,policy_json,created_by,approved_by,approved_at)
            VALUES ('LOYALTY',1,'APPROVED',CAST(:terms AS jsonb),15,16,CURRENT_TIMESTAMP) RETURNING id
        """),{"terms":POLICY})
        assert policy_id
        order=db.get(Order,earned_order)
        loyalty.snapshot_order(db,order,loyalty.active_policy(db))
        loyalty.sync_order_award(db,order)
        db.add(User(id=101,role="SELLER",status="ACTIVE",full_name="Fixture Second Seller",
                    email="w05-second-seller@example.org",password_hash="fixture"))
        seller2=Seller(user_id=101,business_name="Fixture second",verification_status="VERIFIED")
        db.add(seller2)
        db.flush()
        seller1=db.scalar(select(Seller).where(Seller.user_id==10))
        cart=db.scalar(select(Cart).where(Cart.user_id==1))
        shop_ids=[]
        for seller in (seller1,seller2):
            shop=Shop(seller_id=seller.id,name=f"Fixture W05 shop {seller.id}",city="Ho Chi Minh City",
                      district="District 1",address="Fixture",latitude=10.777,longitude=106.701,
                      opening_time="07:00",closing_time="22:00")
            db.add(shop)
            db.flush()
            shop_ids.append(shop.id)
            product=Product(shop_id=shop.id,name=f"Fixture W05 item {seller.id}",base_price=150000,status="ACTIVE")
            db.add(product)
            db.flush()
            variant=ProductVariant(product_id=product.id,name="Fixture bouquet",price=150000,stock_quantity=8,is_active=True)
            db.add_all([variant,DeliverySlot(shop_id=shop.id,time_slot="10:00-11:00",capacity=10,is_active=True),
                        DeliveryZone(shop_id=shop.id,zone_name="Fixture district",radius_km=10,is_active=True)])
            db.flush()
            db.add(AvailabilityCalendar(variant_id=variant.id,available_date=day,capacity=8,reserved_quantity=0,is_closed=False))
            db.add(CartItem(cart_id=cart.id,product_id=product.id,variant_id=variant.id,quantity=1))
        voucher=configure_voucher(db,"W05-COMBINED",shop_ids[0],seller1.id)
        return voucher.id,seller1.id


def configure_voucher(db,code,shop_id,seller_id):
    voucher=Voucher(code=code,name="Fixture W05 combined",discount_type="FIXED",
                    discount_value=20000,scope="SHOP",shop_id=shop_id,seller_id=seller_id,is_active=True)
    db.add(voucher)
    db.flush()
    db.execute(text("""
        INSERT INTO public.commercial_voucher_terms(voucher_id,budget_vnd,enabled,funded_by,product_ids,variant_ids,policy_enabled)
        VALUES (:v,200000,false,'CO_FUNDED','[]','[]',true)
    """),{"v":voucher.id})
    draft=db.scalar(text("""
        INSERT INTO public.commercial_voucher_funding_drafts(voucher_id,funded_by,platform_bps,commission_basis,
            refund_budget,created_by)
        VALUES (:v,'CO_FUNDED',2500,'CUSTOMER_GOODS','PRORATE_VERIFIED_LINES',15) RETURNING id
    """),{"v":voucher.id})
    vouchers.approve_funding(db,voucher.id,draft,16)
    return voucher


def cancel_before_delivery(api,payload,original_order,voucher_id):
    with SessionLocal.begin() as db:
        original=db.get(Order,original_order)
        voucher=db.get(Voucher,voucher_id)
        cancel_voucher=configure_voucher(db,"W05-CANCEL",voucher.shop_id,voucher.seller_id)
        cancel_voucher_id,seller_id=cancel_voucher.id,voucher.seller_id
        cart=db.scalar(select(Cart).where(Cart.user_id==1))
        for item in original.items:
            db.add(CartItem(cart_id=cart.id,product_id=item.product_id,variant_id=item.variant_id,quantity=item.quantity))
        stock_before={item.variant_id:db.get(ProductVariant,item.variant_id).stock_quantity for item in original.items}

    opened=w04.post(api,"/admin/finance/w03/seller-capital-cases",15,{"seller_id":seller_id,
        "purpose":"PROMOTION_RESERVE","target":str(cancel_voucher_id),"amount_vnd":40000,
        "reason":"fixture-cancel-reserve","evidence":"fixture-cancel-backed"},uuid4())
    assert opened.status_code==201,opened.json()
    source=opened.json()["id"]
    booked=w04.post(api,f"/admin/finance/w03/seller-capital-cases/{source}/decision",16,
        {"decision":"APPROVE","amount_vnd":40000,"reason":"fixture-cancel-reserve","evidence":"fixture-cancel-verified"})
    assert booked.status_code==200,booked.json()
    cancelled_payload=payload.model_copy(update={"voucher_code":"W05-CANCEL"})
    with SessionLocal() as db:
        order=routes.checkout(cancelled_payload,Response(),db.get(User,1),db,idempotency_key=uuid4().hex)
    for index,parcel in enumerate(order.seller_orders):
        goods,freight=int(parcel.subtotal),int(parcel.delivery.delivery_fee)
        opened=w04.post(api,f"/admin/finance/w03/parcels/{parcel.id}/refund-cases",15,
            {"kind":"REFUND","goods":goods,"freight":freight,"seller_share":0,"channel":"WALLET",
             "funded_by":"PLATFORM","cancel_unfulfilled":True,"reason":"OTHER_VERIFIED",
             "evidence_ref":"fixture-combined-cancel"},uuid4())
        assert opened.status_code==201,opened.json()
        w03.apply_refund(opened.json()["case_id"],goods+freight)
        assert w02.query("SELECT used_count FROM public.vouchers WHERE id=:id",id=cancel_voucher_id)==1-index

    assert w02.query("SELECT status FROM public.orders WHERE id=:id",id=order.id)=="CANCELLED"
    assert w02.query("SELECT count(*) FROM public.voucher_redemptions WHERE order_id=:id",id=order.id)==0
    assert w02.query("SELECT sum(amount_vnd) FROM public.w03_journal WHERE order_id=:id AND event='ORDER_REFUND'",
                     id=order.id)==order.total_amount
    assert w02.query("SELECT sum(points_quantity) FROM public.crm_loyalty_ledger WHERE order_id=:id AND entry_type='RESTORE'",
                     id=order.id)==6
    assert w02.query("SELECT count(*) FROM public.crm_loyalty_ledger WHERE order_id=:id AND entry_type='EARN'",id=order.id)==0
    for variant_id,quantity in stock_before.items():
        assert w02.query("SELECT stock_quantity FROM public.product_variants WHERE id=:id",id=variant_id)==quantity
    w03.execute("UPDATE public.vouchers SET is_active=false,used_count=1 WHERE id=:id",id=cancel_voucher_id)
    assert w04.request(api,"SELLER_CAPITAL_DEBIT",source,40000).status_code==409
    w03.execute("UPDATE public.vouchers SET used_count=0 WHERE id=:id",id=cancel_voucher_id)
    release=w04.request(api,"SELLER_CAPITAL_DEBIT",source,40000)
    assert release.status_code==201,release.json()
    assert w04.decide(api,release.json()["id"],40000).status_code==200


def exercise_discounts():
    source_schema()

    def isolated(db):
        sources.require(db)
        return True

    # Select both existing Commercial feature implementations on this
    # isolated fixture without turning on Commercial runtime or a provider.
    with patch.object(loyalty,"enabled",isolated),patch.object(vouchers,"available",isolated),patch.object(
            routes,"_road_distance_provider",return_value=SimulatedDemoRoadDistanceProvider(Decimal(3))),patch.object(
            settings,"policy_public_checkout_enabled",True):
        voucher_id,seller_id=seed_offer()
        api=w04.client()
        opened=w04.post(api,"/admin/finance/w03/seller-capital-cases",15,{"seller_id":seller_id,
            "purpose":"PROMOTION_RESERVE","target":str(voucher_id),"amount_vnd":40000,
            "reason":"fixture-combined-reserve","evidence":"fixture-seller-backed"},uuid4())
        assert opened.status_code==201,opened.json()
        source=opened.json()["id"]
        booked=w04.post(api,f"/admin/finance/w03/seller-capital-cases/{source}/decision",16,
            {"decision":"APPROVE","amount_vnd":40000,"reason":"fixture-combined-reserve","evidence":"fixture-seller-verified"})
        assert booked.status_code==200,booked.json()
        payload=CheckoutIn(recipient_name="Khách Kiểm Thử",recipient_phone="0900000001",
            shipping_address="Fixture",shipping_city="Ho Chi Minh City",shipping_district="District 1",
            latitude=Decimal("10.776"),longitude=Decimal("106.70"),payment_method="WALLET",delivery_type="STANDARD",
            requested_delivery_date=routes._business_today(),requested_time_slot="10:00-11:00",
            voucher_code="W05-COMBINED",loyalty_points=6)
        def purchase():
            with SessionLocal() as db:
                return routes.checkout(payload,Response(),db.get(User,1),db,idempotency_key=uuid4().hex)

        result,early=w02.concurrent(purchase,lambda:w04.request(api,"SELLER_CAPITAL_DEBIT",source,25000))
        assert early.status_code==409,early.json()
        assert len(result.seller_orders)==2
        w03.execute("UPDATE public.vouchers SET is_active=false WHERE id=:id",id=voucher_id)
        assert w04.request(api,"SELLER_CAPITAL_DEBIT",source,25001).status_code==409
        release=w04.request(api,"SELLER_CAPITAL_DEBIT",source,25000)
        assert release.status_code==201,release.json()
        assert w04.decide(api,release.json()["id"],25000).status_code==200
        parcels=[(p.id,p.subtotal,p.delivery.delivery_fee) for p in result.seller_orders]
        price=result.total_amount
        assert result.subtotal==300000 and result.discount_amount==26000
        with SessionLocal.begin() as db:
            order=db.get(Order,result.id)
            order.status="DELIVERED"
            for parcel in order.seller_orders:
                parcel.status=parcel.delivery.status=parcel.delivery.job.status="DELIVERED"
                parcel.delivery.job.delivered_at=loyalty.utcnow()
            loyalty.sync_order_award(db,order)
        first,goods,fee=parcels[0]
        partial=goods//2
        for parcel,goods_refund,freight in ((first,partial,0),(first,goods-partial,fee),parcels[1]):
            case=w03.refund_case(parcel,"WALLET",int(goods_refund),int(freight))
            outcome=w03.apply_refund(case,goods_refund+freight)
            assert Decimal(outcome["amount"])==goods_refund+freight
        assert w02.query("SELECT status FROM public.payments WHERE order_id=:id",id=result.id)=="REFUNDED"
        assert w02.query("SELECT sum(amount_vnd) FROM public.w03_journal WHERE order_id=:id AND event='ORDER_REFUND'",
                         id=result.id)==price
        for column,expected in (("seller_vnd",15000),("platform_vnd",5000)):
            assert w02.query(f"""
                SELECT sum(r.{column}) FROM public.commercial_voucher_funding_refunds r
                JOIN public.order_items i ON i.id=r.order_item_id WHERE i.order_id=:id
            """,id=result.id)==expected
        assert w02.query("""
            SELECT sum(points_quantity) FROM public.crm_loyalty_ledger WHERE order_id=:id AND entry_type='RESTORE'
        """,id=result.id)==6
        assert w02.query("""
            SELECT sum(CASE WHEN entry_type='EARN' THEN points_quantity WHEN entry_type='REVERSAL' THEN -points_quantity END)
            FROM public.crm_loyalty_ledger WHERE order_id=:id
        """,id=result.id)==0
        remaining=w04.request(api,"SELLER_CAPITAL_DEBIT",source,15000)
        assert remaining.status_code==201,remaining.json()
        assert w04.decide(api,remaining.json()["id"],15000).status_code==200
        w03.check_report()
        w02.passed("Co-funded checkout races reserve release; only closed unspent funds are released")
        w02.passed("Two Sellers, co-funded voucher and points: partial then full refund yields exact cash, budget and points")
        cancel_before_delivery(api,payload,result.id,voucher_id)
        w03.check_report()
        w02.passed("Two prepaid parcels cancelled: voucher quota and stock restored only at their proper scope, no points earned")
