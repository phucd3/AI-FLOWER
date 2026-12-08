"""W03 transaction integration against a disposable W02 PostgreSQL fixture."""
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Response
from sqlalchemy import select, text

from app.api import financial_w03, payos_routes, routes
from app.auth import current_user
from app.config import settings
from app.database import SessionLocal, engine, get_db
from app.models import (AvailabilityCalendar, Cart, CartItem, Delivery, DeliveryEvent, DeliveryJob, DeliverySlot,
                        DeliveryZone, DriverEarning, DriverProfile, Order, Payment, Product, ProductVariant, Seller,
                        SellerOrder, SellerSettlement, Shop, User, Voucher)
from app.schemas import CheckoutIn
from app.services import cod_failed_advance, driver_wallet, financial_ledger_w03 as ledger
from app.services import financial_reconciliation as recon, seller_finance_service, wallet_funding
from app.services.wallet_service import pay_with_wallet
from app.services.payos import PayOSUnavailable, sign_data

import wallet_policy_w02_rehearsal as w02

UP = "20261205_financial_ledger_w03_test.up.sql"
DOWN = "20261205_financial_ledger_w03_test.down.sql"


def execute(sql, **params):
    with engine.begin() as conn:
        return conn.execute(text(sql), params).rowcount


def custody(amount):
    execute("""INSERT INTO public.w03_custody_checkpoint(id,bank_vnd,provider_vnd,transit_vnd,driver_cash_vnd,
            observed_at,valid_until,maker_id,checker_id,evidence_ref)
            VALUES (:id,:bank,0,0,0,statement_timestamp(),statement_timestamp()+interval '1 hour',
            15,16,'fixture-bank-checkpoint')""", id=uuid4(), bank=amount)


def client():
    app = FastAPI()
    app.include_router(payos_routes.router)
    app.include_router(financial_w03.router)
    app.dependency_overrides.update({current_user:w02.actor,get_db:w02.guarded_db})
    return w02.LocalASGIClient(app)


def post(api, path, actor, payload, key=None):
    headers = {"X-Fixture-Actor":str(actor)}
    if key:
        headers["Idempotency-Key"] = str(key)
    return api.post(path,headers=headers,json=payload)


def request_case(api, reference, action, actor=15):
    return post(api,"/admin/finance/w03/funding-reviews",actor,
                {"transaction_id":reference,"action":action,"reason":"fixture-request","evidence":"fixture-statement"},uuid4())


def resolve(api, case_id, actor, decision="APPROVE", amount=1_400_000, movement=None):
    version = w02.query("SELECT max(version) FROM public.w084_review_verification WHERE case_id=:id",id=case_id)
    return post(api,f"/admin/finance/w03/funding-reviews/{case_id}/decision",actor,
                {"decision":decision,"amount_vnd":amount,"reason":"fixture-checked",
                 "evidence":"fixture-bank-proof","movement_ref":movement,
                 "evidence_version":version})


def expect_http(code, fn):
    try:
        fn()
    except HTTPException as exc:
        assert exc.status_code == code, (exc.status_code,exc.detail)
        return exc
    raise AssertionError("Expected HTTP rejection")


def order_fixture(owner, method, total=100_000, split=False):
    with SessionLocal.begin() as db:
        shop = db.scalar(select(Shop).limit(1))
        if shop is None:
            seller = db.scalar(select(Seller).where(Seller.user_id==10))
            shop = Shop(seller=seller,name="Fixture refunds",city="TEST",address="Fixture")
            db.add(shop)
            db.flush()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        order = Order(customer_id=owner,total_amount=total,subtotal=total+20_000,discount_amount=30_000,delivery_fee=10_000,
                      shipping_address="Fixture",recipient_name="Fixture",recipient_phone="000",
                      requested_delivery_date=now.date(),status="DELIVERED",
                      payment_status="PAID" if method!="COD" else "PENDING")
        db.add(order)
        db.flush()
        sizes = [(40_000,5_000),(50_000,5_000)] if split else [(total-10_000,10_000)]
        parcels=[]
        for index, (goods, freight) in enumerate(sizes):
            assigned_shop = shop
            if index:
                assigned_shop = Shop(seller_id=shop.seller_id,name="Fixture second parcel",city="TEST",address="Fixture")
                db.add(assigned_shop)
            parcel = SellerOrder(order=order,seller_id=shop.seller_id,shop=assigned_shop,subtotal=goods,
                                 commission_amount=0,seller_payout=goods,status="DELIVERED")
            parcels.append(parcel)
            delivery=Delivery(seller_order=parcel,shop=assigned_shop,recipient_name="Fixture",recipient_phone="000",
                              address="Fixture",delivery_date=now.date(),time_slot="10:00-11:00",
                              delivery_type="STANDARD",delivery_fee=freight,status="DELIVERED")
            db.add(DeliveryJob(delivery=delivery,status="DELIVERED",delivered_at=now))
        payment=Payment(order_id=order.id,method=method,amount=total,status=order.payment_status,
                        paid_at=now if method!="COD" else None,
                        transaction_code=f"FIXTURE-{order.id}" if method=="WALLET" else None)
        db.add(payment)
        db.flush()
        if method == "WALLET":
            pay_with_wallet(db,owner,Decimal(total),order.id)
        if method == "PAYOS":
            attempt_id=uuid4()
            ref=db.scalar(text("SELECT nextval('public.external_payos_order_code')"))
            bank_ref=f"fixture-capture-{order.id}"
            db.execute(text("""
                INSERT INTO public.external_payment_attempts(id,order_id,provider,amount_vnd,status,reference,
                    idempotency_key,provider_request_id,provider_transaction_id,expires_at)
                VALUES (:id,:order,'PAYOS',:amount,'PAID',:ref,:key,:key,:bank,now()+interval '10 minutes')
            """), {"id":attempt_id,"order":order.id,"amount":total,"ref":str(ref),"key":str(attempt_id),"bank":bank_ref})
            db.execute(text("""INSERT INTO public.external_payment_receipts(provider,transaction_id,attempt_id,
                amount_vnd,disposition) VALUES('PAYOS',:bank,:id,:amount,'APPLIED')"""),
                {"id":attempt_id,"amount":total,"bank":bank_ref})
            payment.transaction_code=f"PAYOS-{ref}"
        return order.id, parcels[0].id, payment.id


def refund_case(parcel_id, channel, goods, freight):
    with SessionLocal.begin() as db:
        row=recon.submit_case(db,parcel_id,"REFUND",15,uuid4().hex,"CUSTOMER_RETURN","fixture-return-proof",
            {"goods":str(goods),"freight":str(freight),"seller_share":"0","channel":channel,"funded_by":"PLATFORM"})
        return row.id


def apply_refund(case_id, amount, movement_ref=None):
    with SessionLocal.begin() as db:
        row=recon.decide_case(db,case_id,16,"APPLIED","EVIDENCE_VERIFIED","fixture-bank-proof",
                              movement_ref,Decimal(amount))
        return row.outcome


def check_report():
    with SessionLocal() as db:
        report=ledger.custody_report(db)
    assert report["journal_debit_vnd"]==report["journal_credit_vnd"]
    assert report["known_net_vnd"]==sum(report["liabilities"].values())
    return report


def seller_capital_tests(api):
    for file in ("20261130_cod_failed_advance.up.sql","20261203_commercial_voucher_terms.up.sql",
                 "20261204_commercial_voucher_funding.up.sql","20261205_commercial_voucher_approvals.up.sql"):
        with engine.begin() as conn:
            w02.sql_file(conn,file)
    w02.publish(role="SELLER",op="WALLET_SPEND")
    funding_id=w02.create(api,10,1_600_000)
    assert w02.notify(api,funding_id,"W03SELLER001").status_code==204
    _,cod_parcel,_=order_fixture(1,"COD")
    job_id=w02.query("SELECT j.id FROM public.delivery_jobs j JOIN public.deliveries d ON d.id=j.delivery_id WHERE d.seller_order_id=:id",id=cod_parcel)
    with SessionLocal.begin() as db:
        seller=db.scalar(select(Seller).where(Seller.user_id==10))
        seller_id=seller.id
        recon.post_obligation(db,cod_parcel,"COMMISSION",Decimal(120_000),"fixture-fee",15)
        recon.post_obligation(db,cod_parcel,"REFUND",Decimal(180_000),"fixture-debt",15)
        cod_failed_advance.append(db,job_id,15,"w03-cod-request","REQUEST",None,{"principal":"360000"})
        cod_failed_advance.append(db,job_id,16,"w03-cod-payment","PAYMENT_VERIFY",None,{"amount":"360000"})
        shop=db.get(SellerOrder,cod_parcel).shop
        voucher=Voucher(code="W03-TEST",name="Fixture voucher",discount_type="FIXED",discount_value=1000,scope="SHOP",
                        shop_id=shop.id,seller_id=seller.id)
        db.add(voucher)
        db.flush()
        voucher_id=voucher.id
        db.execute(text("""
            INSERT INTO public.commercial_voucher_terms(voucher_id,budget_vnd,enabled,funded_by,product_ids,variant_ids,policy_enabled)
            VALUES (:v,125000,false,'SELLER','[]','[]',true)
        """), {"v":voucher_id})
        draft=db.scalar(text("""
            INSERT INTO public.commercial_voucher_funding_drafts(voucher_id,funded_by,platform_bps,commission_basis,
                refund_budget,created_by)
            VALUES (:v,'SELLER',0,'CUSTOMER_GOODS','RETAIN',15) RETURNING id
        """), {"v":voucher_id})
        db.execute(text("INSERT INTO public.commercial_voucher_funding_approvals(draft_id,approved_by) VALUES (:d,16)"),
                   {"d":draft})

    def capital_case(purpose,target,amount):
        response=post(api,"/admin/finance/w03/seller-capital-cases",15,
                      {"seller_id":seller_id,"purpose":purpose,"target":str(target),"amount_vnd":amount,
                       "reason":"fixture-case","evidence":"fixture-seller-proof"},uuid4())
        assert response.status_code==201, response.json()
        return response.json()["id"]

    def decide_capital(case,amount,movement=None,actor=16):
        return post(api,f"/admin/finance/w03/seller-capital-cases/{case}/decision",actor,
                    {"decision":"APPROVE","amount_vnd":amount,"reason":"fixture-checked",
                     "evidence":"fixture-bank-proof","movement_ref":movement})

    commission=capital_case("COMMISSION",cod_parcel,120_000)
    assert decide_capital(commission,120_000,actor=15).status_code==403
    assert decide_capital(commission,120_000).status_code==200
    assert decide_capital(capital_case("COMMISSION",cod_parcel,100),100).status_code==409
    assert decide_capital(capital_case("REFUND_DEBT",cod_parcel,180_000),180_000).status_code==200
    assert decide_capital(capital_case("COD_RECOVERY",job_id,160_000),160_000).status_code==200
    assert decide_capital(capital_case("PROMOTION_RESERVE",voucher_id,125_000),125_000).status_code==200
    assert decide_capital(capital_case("PROMOTION_RESERVE","0"+str(voucher_id),100),100).status_code==409
    assert decide_capital(capital_case("CAPITAL_RETURN",funding_id,100_000),100_000,"fixture-capital-return").status_code==200
    with SessionLocal() as db:
        seller=db.get(Seller,seller_id)
        assert recon.obligation(db,cod_parcel,"COMMISSION")==recon.obligation(db,cod_parcel,"REFUND")==0
        assert Decimal(cod_failed_advance.summary_for_job(db,job_id)["seller_debt"])==200_000
        summary=seller_finance_service.seller_summary(db,seller)
        assert Decimal(summary["restricted_funding"])==915_000 and Decimal(summary["available"])==0
    assert check_report()["liabilities"]["seller_promotion_reserved"]==125_000
    w02.passed("Seller capital provenance, commission, refund debt, COD recovery, promo reserve and separate return")


def driver_and_cod_tests(api):
    order_id,parcel_id,payment_id=order_fixture(2,"COD")
    prepaid,prepaid_parcel,_=order_fixture(2,"WALLET")
    with SessionLocal.begin() as db:
        profile=DriverProfile(user_id=11,full_name="Fixture Driver",phone="0900000011",status="AVAILABLE")
        db.add(profile)
        db.flush()
        driver_id=profile.id
        parcel=db.get(SellerOrder,parcel_id)
        job=parcel.delivery.job
        job.driver_id=driver_id
        collection=DeliveryEvent(delivery_id=parcel.delivery.id,delivery_job_id=job.id,event_type="COD_COLLECTION_REPORTED",
                to_status="DELIVERED",actor_user_id=11,metadata_json={"outcome":"COLLECTED","amount":"100000",
                "seller_order_id":parcel.id,"kind":"DRIVER_COLLECTION"})
        db.add(collection)
        db.flush()
        assert driver_wallet.cod_custody(db,driver_id)["reported_collection_pending_vnd"]==100_000
        db.add(DeliveryEvent(delivery_id=parcel.delivery.id,delivery_job_id=job.id,event_type="COD_COLLECTION_REVIEWED",
                             to_status="DELIVERED",actor_user_id=15,metadata_json={"approved":True,
                             "report_event_id":collection.id}))
        paid=db.get(Payment,payment_id)
        paid.status=parcel.order.payment_status="PAID"
        paid.paid_at=datetime.now(timezone.utc).replace(tzinfo=None)
        paid.transaction_code="fixture-cod-delivered"
        db.add(SellerSettlement(seller_order_id=parcel_id,goods=90000,commission=0,shipping_charge=10000,
                 shipping_cost=10000,seller_net=90000,credit=0,custody="PLATFORM",evidence_ref="fixture-cod-handoff",
                 reviewed_by=15))
        cod_earning=DriverEarning(delivery_job_id=job.id,driver_id=driver_id,delivery_fee=10000,
                                  driver_amount=9000,platform_amount=1000)
        db.add(cod_earning)
        prepaid_job=db.get(SellerOrder,prepaid_parcel).delivery.job
        prepaid_job.driver_id=driver_id
        prepaid_job.status="FAILED"
        prepaid_fee=DriverEarning(delivery_job_id=prepaid_job.id,driver_id=driver_id,delivery_fee=10000,
                                 driver_amount=9000,platform_amount=1000)
        db.add(prepaid_fee)
        db.flush()
        driver_wallet.credit_prepaid_delivery(db,cod_earning.id)
        driver_wallet.credit_prepaid_delivery(db,prepaid_fee.id)
        assert driver_wallet.summary(db,driver_id)["available"]==0
        prepaid_job.status="DELIVERED"
        db.flush()
        driver_wallet.credit_prepaid_delivery(db,prepaid_fee.id)
        driver_wallet.credit_prepaid_delivery(db,prepaid_fee.id)
        assert driver_wallet.summary(db,driver_id)["available"]==9000
    case=refund_case(parcel_id,"COD",30_000,0)
    assert post(api,f"/orders/{order_id}/refund-cases/{case}/wallet-consent",2,None,uuid4()).status_code==200
    assert apply_refund(case,30_000)["refund_destination"]=="WALLET"
    check_report()
    w02.passed("COD collection segregated from Driver credit, fail then deliver, and COD wallet consent")


def early_callback_tests(api):
    class Timeout(w02.MockCollection):
        def create(self, _intent):
            raise PayOSUnavailable("synthetic timeout")

        def query(self, _intent):
            raise PayOSUnavailable("synthetic provider disconnect")

    with patch.object(wallet_funding,"gateway",return_value=Timeout()):
        response=w02.request(api,8,1_400_000)
        assert response.status_code==202
        funding_id=response.json()["id"]
        query=post(api,f"/wallet/fundings/{funding_id}/reconcile",8,None)
        assert query.status_code==409
    ref=w02.query("SELECT reference FROM public.customer_wallet_fundings WHERE id=:id",id=funding_id)
    link="a"*32
    event={"orderCode":ref,"amount":1_400_000,"paymentLinkId":link,"code":"00","currency":"VND","reference":"W03EARLY001"}
    payload={"code":"00","success":True,"data":event,"signature":"0"*64}
    assert api.post("/payments/payos/webhook",json=payload).status_code==400
    assert w02.query("SELECT count(*) FROM public.w03_callback_inbox")==0
    payload["signature"]=sign_data(w02.MOCK_SIGNATURE_KEY,event)
    for _ in range(2):
        assert api.post("/payments/payos/webhook",json=payload).status_code==503
    assert check_report()["liabilities"]["unmatched_callback_payable"]==1_400_000
    assert w02.query("SELECT count(*) FROM public.w03_callback_inbox")==1
    execute("UPDATE public.customer_wallet_fundings SET provider_link_id=:link,status='PENDING' WHERE id=:id",
            link=link,id=funding_id)
    assert api.post("/payments/payos/webhook",json=payload).status_code==204
    report=check_report()
    assert report["liabilities"]["unmatched_callback_payable"]==0
    assert report["liabilities"]["review_payable"]==1_400_000
    assert w02.query("SELECT count(*) FROM public.external_payment_receipts WHERE transaction_id='W03EARLY001'")==1
    w02.passed("Provider timeout and bad signature; out-of-order callback retained once and reclassified once")


def late_order_receipt(api):
    order_id,_,payment_id=order_fixture(1,"PAYOS")
    ref=w02.query("SELECT reference FROM public.external_payment_attempts WHERE order_id=:id",id=order_id)
    link="b"*32
    execute("UPDATE public.external_payment_attempts SET provider_link_id=:link WHERE order_id=:id",link=link,id=order_id)
    event={"orderCode":int(ref),"amount":100_000,"paymentLinkId":link,"code":"00","currency":"VND",
           "reference":"W03LATEORDER"}
    data={"code":"00","success":True,"data":event,"signature":sign_data(w02.MOCK_SIGNATURE_KEY,event)}
    assert api.post("/payments/payos/webhook",json=data).status_code==204
    assert request_case(api,"W03LATEORDER","RELEASE").status_code==409
    case=request_case(api,"W03LATEORDER","RETURN").json()
    approved=resolve(api,case["id"],16,amount=100_000,movement="fixture-late-order-original")
    assert approved.status_code==200
    assert w02.query("SELECT status FROM public.payments WHERE id=:id",id=payment_id)=="PAID"
    assert w02.query("SELECT count(*) FROM public.w03_journal WHERE source_ref='W03LATEORDER' AND event='REVIEW_RETURN'")==1
    check_report()
    w02.passed("Additional order capture returned against original proof without changing the paid order")

def settlement_concurrency():
    order_id,parcel_id,_=order_fixture(1,"WALLET")
    def settle():
        with SessionLocal.begin() as db:
            row=seller_finance_service.reconcile_parcel(db,parcel_id,16,"PLATFORM","fixture-settlement",
                                                         Decimal(10_000),Decimal(100_000))
            return row.ledger_id
    first,second=w02.concurrent(settle,settle)
    assert first==second
    assert w02.query("SELECT count(*) FROM public.w03_journal WHERE order_id=:id AND event='SELLER_SETTLEMENT'",id=order_id)==1
    assert w02.query("SELECT credit FROM public.seller_settlements WHERE seller_order_id=:id",id=parcel_id)==90_000
    check_report()
    w02.passed("Concurrent Seller settlement replays one verified posting")

def checkout_atomicity():
    with SessionLocal.begin() as db:
        shop=db.scalar(select(Shop).limit(1))
        shop.latitude,shop.longitude=Decimal("10.7769"),Decimal("106.7009")
        shop.opening_time,shop.closing_time="07:00","22:00"
        shop.city,shop.district="Ho Chi Minh City","District 1"
        product=Product(shop_id=shop.id,name="Fixture checkout",base_price=Decimal(100_000),status="ACTIVE")
        db.add(product)
        db.flush()
        variant=ProductVariant(product_id=product.id,name="Fixture bouquet",price=Decimal(100_000),stock_quantity=5,is_active=True)
        cart=Cart(user_id=1)
        db.add_all([variant,cart,DeliverySlot(shop_id=shop.id,time_slot="10:00-11:00",capacity=5,is_active=True),
                    DeliveryZone(shop_id=shop.id,zone_name="Q1",radius_km=Decimal(10),is_active=True)])
        db.flush()
        variant_id=variant.id
        db.add(CartItem(cart_id=cart.id,product_id=product.id,variant_id=variant.id,quantity=1))
        db.add(AvailabilityCalendar(variant_id=variant.id, available_date=routes._business_today(),
                                   capacity=5,reserved_quantity=0,is_closed=False))
    payload=CheckoutIn(recipient_name="Fixture",recipient_phone="0900000001",
                       shipping_address="Fixture",shipping_city="Ho Chi Minh City",shipping_district="District 1",
                       latitude=Decimal("10.7760"),longitude=Decimal("106.7000"),
                       requested_delivery_date=routes._business_today(),requested_time_slot="10:00-11:00",
                       payment_method="WALLET",delivery_type="EXPRESS")
    count=w02.query("SELECT count(*) FROM public.orders")
    original_balance=w02.query("SELECT balance FROM public.wallets WHERE user_id=1")
    original_post=ledger.post
    key=uuid4().hex

    def fault(db,event,*args,**kwargs):
        original_post(db,event,*args,**kwargs)
        if event=="ORDER_SPEND":
            raise RuntimeError("fixture transaction interruption")

    def checkout():
        with SessionLocal() as db:
            return routes.checkout(payload,Response(),db.get(User,1),db,idempotency_key=key).id

    with patch.object(settings,"policy_public_checkout_enabled",True), patch.object(
            routes,"get_road_distance_km",return_value=Decimal(3)):
        try:
            with patch.object(ledger,"post",side_effect=fault):
                checkout()
        except RuntimeError as exc:
            assert str(exc)=="fixture transaction interruption"
        else:
            raise AssertionError("Expected interruption after wallet and journal writes")
        assert w02.query("SELECT count(*) FROM public.orders")==count
        assert w02.query("SELECT stock_quantity FROM public.product_variants WHERE id=:v",v=variant_id)==5
        assert w02.query("SELECT balance FROM public.wallets WHERE user_id=1")==original_balance
        assert w02.query("SELECT count(*) FROM public.cart_items")==1
        order_ids=w02.concurrent(checkout,checkout)
    assert order_ids[0]==order_ids[1]
    assert w02.query("SELECT count(*) FROM public.orders")==count+1
    assert w02.query("SELECT stock_quantity FROM public.product_variants WHERE id=:v",v=variant_id)==4
    assert w02.query("SELECT count(*) FROM public.payments WHERE order_id=:id",id=order_ids[0])==1
    assert w02.query("SELECT count(*) FROM public.w03_journal WHERE event='ORDER_SPEND' AND order_id=:id",id=order_ids[0])==1
    assert w02.query("SELECT balance FROM public.wallets WHERE user_id=1")<original_balance
    check_report()
    w02.passed("Actual PostgreSQL checkout: crash rolls back inventory, order, wallet and journal; concurrent retry posts once")


def main():
    assert settings.financial_ledger_w03_test_enabled
    w02.prepare()
    for revision in (UP,DOWN,UP):
        with engine.begin() as conn:
            w02.sql_file(conn,revision)
    assert w02.query("SELECT NOT has_table_privilege('flower_commercial_api','public.w03_custody_checkpoint','INSERT,UPDATE,DELETE')")
    w02.passed("W03 PostgreSQL up/down/up and privileged custody ACL")
    with engine.begin() as conn:
        w02.sql_file(conn,"20261205_review_controls_w084_test.up.sql")
        conn.exec_driver_sql("UPDATE public.w084_review_control SET release_enabled=true,return_enabled=true")
    api=client()
    w02.publish()
    w02.publish(role="SELLER")
    w02.publish(op="REFUND")
    w02.publish(op="WALLET_SPEND")
    assert w02.request(api,1,1_400_000).status_code==409
    custody(20_000_000)
    first=w02.create(api,1,1_400_000)
    with patch.object(settings,"policy_customer_funding_enabled",False):
        assert w02.notify(api,first,"W03REF001").status_code==204
        assert w02.notify(api,first,"W03REF001").status_code==204
    assert w02.query("SELECT balance FROM public.wallets WHERE user_id=1")==1_400_000
    assert check_report()["known_net_vnd"]==1_400_000
    w02.passed("W03 capture with new funding closed and matched debit/credit")

    second=w02.create(api,2,1_400_000)
    execute("UPDATE public.customer_wallet_fundings SET expires_at=now()-interval '1 second' WHERE id=:id",id=second)
    custody(0)
    assert w02.request(api,3,1_400_000).status_code==409
    assert w02.notify(api,second,"W03REF002").status_code==204
    assert check_report()["liabilities"]["review_payable"]==1_400_000
    assert request_case(api,"W03REF002","RELEASE",1).status_code==403
    options=w02.concurrent(lambda:request_case(api,"W03REF002","RELEASE"),lambda:request_case(api,"W03REF002","RETURN"))
    assert sorted(r.status_code for r in options)==[201,409]
    chosen=next(r.json() for r in options if r.status_code==201)
    assert resolve(api,chosen["id"],15).status_code==403
    if chosen["action"]=="RETURN":
        assert resolve(api,chosen["id"],16,decision="REJECT",amount=None).status_code==200
        chosen=request_case(api,"W03REF002","RELEASE").json()
    assert resolve(api,chosen["id"],16).status_code==409
    custody(20_000_000)
    execute("UPDATE public.wallets SET is_active=false WHERE user_id=2")
    assert resolve(api,chosen["id"],16).status_code==409
    execute("UPDATE public.wallets SET is_active=true WHERE user_id=2")
    decisions=w02.concurrent(lambda:resolve(api,chosen["id"],16),lambda:resolve(api,chosen["id"],16))
    assert [r.status_code for r in decisions]==[200,200], [r.json().get("detail") for r in decisions]
    assert w02.query("SELECT count(*) FROM public.w03_journal WHERE event='REVIEW_RELEASE' AND source_ref='W03REF002'")==1
    w02.try_conflict(lambda:execute("UPDATE public.w03_funding_resolution SET checker_reason='not-allowed' WHERE id=:id",
                                    id=chosen["id"]))
    assert check_report()["liabilities"]["review_payable"]==0
    w02.passed("Review intake during shortfall, dual control, release race and bank backing")

    third=w02.create(api,3,1_400_000)
    assert w02.notify(api,third,"W03REF003",amount=1_300_000).status_code==204
    case=request_case(api,"W03REF003","RETURN").json()
    assert resolve(api,case["id"],16,amount=1_300_000,movement="W03REF001").status_code==409
    assert resolve(api,case["id"],16,amount=1_300_000,movement="fixture-return-003").status_code==200
    assert w02.query("SELECT balance FROM public.wallets WHERE user_id=3")==0
    assert check_report()["liabilities"]["review_payable"]==0
    w02.passed("Wrong amount remains obligation until externally evidenced return; reused proof rejected")

    order_id,parcel_id,payment_id=order_fixture(1,"WALLET")
    partial=refund_case(parcel_id,"WALLET",30_000,0)
    with SessionLocal.begin() as db:
        db.execute(text("UPDATE public.wallets SET is_active=false WHERE user_id=1"))
    assert expect_http(409,lambda:apply_refund(partial,30_000))
    assert w02.query("SELECT status FROM public.financial_cases WHERE id=:id",id=partial)=="PENDING"
    execute("UPDATE public.wallets SET is_active=true WHERE user_id=1")
    first_apply,second_apply=w02.concurrent(lambda:apply_refund(partial,30_000),lambda:apply_refund(partial,30_000))
    assert first_apply["buyer_ledger_id"]==second_apply["buyer_ledger_id"]
    assert w02.query("""SELECT count(*) FROM public.w03_journal WHERE event='ORDER_REFUND' AND
        order_id=:oid AND parcel_id=:parcel AND payment_id=:pid AND refund_case_id=:case""",
        oid=order_id,parcel=parcel_id,pid=payment_id,case=partial)==1
    assert expect_http(409,lambda:refund_case(parcel_id,"WALLET",60_001,10_000))
    remainder=refund_case(parcel_id,"WALLET",60_000,10_000)
    assert apply_refund(remainder,70_000)["refund_destination"]=="WALLET"
    assert w02.query("SELECT balance FROM public.wallets WHERE user_id=1")==1_400_000
    assert w02.query("SELECT status FROM public.payments WHERE id=:id",id=payment_id)=="REFUNDED"
    check_report()
    w02.passed("Locked wallet preserves pending refund; partial and full refund atomic, concurrent and linked")

    order_id,parcel_id,payment_id=order_fixture(1,"PAYOS")
    wallet_refund=refund_case(parcel_id,"PAYOS",40_000,0)
    url=f"/orders/{order_id}/refund-cases/{wallet_refund}/wallet-consent"
    assert post(api,url,2,None,uuid4()).status_code==404
    with patch.object(settings,"w03_payos_wallet_refunds_test_enabled",False):
        assert post(api,url,1,None,uuid4()).status_code==409
    consent_key=uuid4()
    assert post(api,url,1,None,consent_key).status_code==200
    assert post(api,url,1,None,consent_key).status_code==200
    assert expect_http(409,lambda:apply_refund(wallet_refund,40_000,"fixture-external-refund"))
    assert apply_refund(wallet_refund,40_000)["refund_destination"]=="WALLET"
    original=refund_case(parcel_id,"PAYOS",50_000,10_000)
    assert apply_refund(original,60_000,"fixture-external-refund")["refund_destination"]=="ORIGINAL"
    assert w02.query("SELECT status FROM public.payments WHERE id=:id",id=payment_id)=="REFUNDED"
    _,unpaid_cod,_=order_fixture(1,"COD")
    assert expect_http(409,lambda:refund_case(unpaid_cod,"COD",100,0))
    check_report()
    w02.passed("Customer-consented payOS refund, mixed channels cap once, no refund for unpaid COD")

    split_order,first_parcel,split_payment=order_fixture(2,"WALLET",split=True)
    second_parcel=w02.query("SELECT id FROM public.seller_orders WHERE order_id=:o AND id<>:p",
                            o=split_order,p=first_parcel)
    assert expect_http(409,lambda:refund_case(first_parcel,"WALLET",40_001,5000))
    one=refund_case(first_parcel,"WALLET",40_000,5000)
    two=refund_case(second_parcel,"WALLET",50_000,5000)
    assert len(w02.concurrent(lambda:apply_refund(one,45_000),lambda:apply_refund(two,55_000)))==2
    assert w02.query("SELECT status FROM public.payments WHERE id=:id",id=split_payment)=="REFUNDED"
    assert w02.query("SELECT sum(amount_vnd) FROM public.w03_journal WHERE order_id=:id AND event='ORDER_REFUND'",id=split_order)==100_000
    w02.passed("Two parcels share paid ceiling, refund cash excludes discounts and keeps allocated freight")
    seller_capital_tests(api)
    driver_and_cod_tests(api)
    checkout_atomicity()
    settlement_concurrency()
    late_order_receipt(api)
    early_callback_tests(api)
    def migrate_down():
        with engine.begin() as conn:
            w02.sql_file(conn,DOWN)
    w02.try_conflict(migrate_down)
    w02.passed("W03 down refuses after evidence and postings")
    report=check_report()
    print("W03 synthetic final ledger", {"net_vnd":str(report["known_net_vnd"]),
          "bank_vnd":str(report["custody"]["bank_vnd"]),"gap_vnd":str(report["gap_vnd"]),
          "review_vnd":str(report["liabilities"]["review_payable"]),
          "paired_vnd":str(report["journal_debit_vnd"]),"problems":report["problems"]},flush=True)


if __name__=="__main__":
    with patch.object(wallet_funding,"gateway",w02.mock_gateway), patch.object(settings,"financial_admin_user_ids",{15,16}):
        main()
