"""Commercial W05 isolated rehearsal. Source records and money are synthetic TEST data."""
from contextlib import ExitStack
from contextvars import ContextVar
from decimal import Decimal
from sys import argv
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text

from app.auth import hash_password
from app.config import settings
from app.database import SessionLocal
from app.models import DeliveryEvent, DriverEarning, DriverProfile, OrderItem, Product, ProductVariant, SellerOrder, Voucher, VoucherRedemption
from app.services import cod_service as cod, driver_wallet, financial_ledger_w03 as ledger
from app.services import financial_sources_w05 as sources, wallet_funding

import finance_ui_w04_rehearsal as w04
import financial_closure_w041_rehearsal as w041
import financial_ledger_w03_rehearsal as w03
import wallet_policy_w02_rehearsal as w02

UP="20261205_financial_sources_w05_test.up.sql"
DOWN="20261205_financial_sources_w05_test.down.sql"


def prepare():
    baseline_prepare=w02.prepare
    with patch.object(settings,"finance_sources_w05_test_enabled",False), patch.object(
            w02,"prepare",lambda:baseline_prepare(include_crm=False)):
        w041.setup()
        w041.overpayments()
        w041.commission()
        w041.unverified_charges()
    for revision in (UP,DOWN,UP):
        w04.migrate(revision)
    assert w02.query("""
        SELECT NOT has_table_privilege('flower_commercial_api','public.w05_driver_fee_debit','INSERT,UPDATE,DELETE')
           AND NOT has_table_privilege('flower_commercial_api','public.w05_cod_surplus','INSERT,UPDATE,DELETE')
    """)
    w02.passed("W05 guarded up/down/up over populated W04.1; runtime cannot invent evidence")


def fee_fixture():
    order,parcel_id=w041.settled_commission()
    with SessionLocal.begin() as db:
        profile=db.scalar(select(DriverProfile).where(DriverProfile.user_id==11))
        job=db.get(SellerOrder,parcel_id).delivery.job
        job.driver_id=profile.id
        earning=DriverEarning(delivery_job_id=job.id,driver_id=profile.id,delivery_fee=10000,
                              driver_amount=9000,platform_amount=1000)
        db.add(earning)
        db.flush()
        driver_wallet.credit_prepaid_delivery(db,earning.id)
        reference=db.scalar(text("""
            INSERT INTO public.w05_driver_fee_debit(earning_id,driver_id,job_id,parcel_id,amount_vnd,payee,
                                                     maker_id,checker_id,debit_proof)
            VALUES (:earning,:driver,:job,:parcel,3500,'PLATFORM',15,16,:proof) RETURNING id
        """),{"earning":earning.id,"driver":profile.id,"job":job.id,"parcel":parcel_id,"proof":f"fixture-fee-{parcel_id}"})
        sources.record_driver_debit(db,reference)
        sources.record_driver_debit(db,reference)
        return order,parcel_id,reference


def triple_refund():
    order,parcel,fee=fee_fixture()
    api=w04.client()
    assert w04.request(api,"DRIVER_FEE",2**31-1,100).status_code==409
    seller_before=w04.wallet(api,10)["balances"]
    driver_before=w04.wallet(api,11)["balances"]
    buyer_before=w041.customer_balance(1)
    merit=w04.request(api,"DRIVER_FEE",fee,3501)
    assert merit.status_code==409,merit.json()
    f=w04.request(api,"DRIVER_FEE",fee,2000).json()["id"]
    s=w04.request(api,"SELLER_COMMISSION_REVENUE",parcel,3000).json()["id"]
    c=w03.refund_case(parcel,"WALLET",10000,0)
    assert w04.decide(api,f,2000,actor=15).status_code==403
    result=w02.concurrent(lambda:w03.apply_refund(c,10000),
                          lambda:w02.concurrent(lambda:w04.decide(api,s,3000),lambda:w04.decide(api,f,2000)))
    assert result[0]["refund_destination"]=="WALLET"
    assert [reply.status_code for reply in result[1]]==[200,200],[reply.json() for reply in result[1]]
    assert w04.decide(api,f,2000).status_code==200
    assert w041.customer_balance(1)==buyer_before+10000
    seller_after=w04.wallet(api,10)["balances"]
    driver_after=w04.wallet(api,11)["balances"]
    assert Decimal(seller_after["available"])==Decimal(seller_before["available"])+3000
    assert seller_after["restricted_funding"]==seller_before["restricted_funding"]
    assert Decimal(driver_after["available"])==Decimal(driver_before["available"])+2000
    assert driver_after["driver_reimbursement"]==driver_before["driver_reimbursement"]
    assert w02.query("""
        SELECT count(*) FROM public.w03_journal WHERE order_id=:id
        AND event IN ('ORDER_REFUND','DRIVER_FEE_REFUND','SELLER_WALLET_REFUND')
    """,id=order)==3
    assert w04.request(api,"DRIVER_FEE",fee,1501).status_code==409
    w03.check_report()
    w02.passed("Three concurrent, independently approved refunds on the same parcel, linked Driver debit and no replay")


def cod_fixture():
    with SessionLocal.begin() as db:
        info=db.execute(text("""
            SELECT s.seller_order_id AS parcel,e.id AS report
            FROM public.seller_settlements s JOIN public.seller_orders p ON p.id=s.seller_order_id
            JOIN public.payments payment ON payment.order_id=p.order_id AND payment.method='COD'
            JOIN public.deliveries d ON d.seller_order_id=p.id JOIN public.delivery_jobs j ON j.delivery_id=d.id
            JOIN public.delivery_events e ON e.delivery_job_id=j.id AND e.event_type='COD_COLLECTION_REPORTED'
            ORDER BY e.id LIMIT 1
        """)).one()
        source=db.scalar(text("""
            INSERT INTO public.w05_cod_surplus(report_event_id,parcel_id,beneficiary_id,due_vnd,received_vnd,handed_over_vnd,
               custody,collection_proof,handoff_proof,entitlement_proof,maker_id,checker_id)
            VALUES (:report,:parcel,1,100000,120000,120000,'PLATFORM','fixture-cod-tender','fixture-cod-platform',
                   'fixture-cod-payer-owner',15,16) RETURNING id
        """),{"report":info.report,"parcel":info.parcel})
        sources.record_cod_surplus(db,source)
        sources.record_cod_surplus(db,source)
        return source


def cod_refund():
    source=cod_fixture()
    api=w04.client()
    holder=w041.review_client()
    assert w04.request(api,"COD_SURPLUS",2**31-1,100).status_code==409
    baseline=w03.check_report()["liabilities"]["cod_surplus_pending"]
    assert baseline==20000
    before=w041.customer_balance(1)
    wrong=w041.customer_balance(2)
    case=w04.request(api,"COD_SURPLUS",source,12000).json()["id"]
    assert w04.decide(api,case,12000).status_code==409
    endpoint="/finance/w05/cod-surpluses/"+case+"/consent"
    assert w03.post(holder,endpoint,2,None,uuid4()).status_code==404
    assert w03.post(holder,endpoint,1,None,uuid4()).status_code==200
    assert w04.decide(api,case,12000).status_code==200
    assert w041.customer_balance(1)==before+12000 and w041.customer_balance(2)==wrong
    assert w04.request(api,"COD_SURPLUS",source,8001).status_code==409
    batch=w04.request(api,"COD_SURPLUS",source,3000).json()["id"]
    path=w04.REFUNDS+"/"+batch+"/decision"
    body={"decision":"APPROVE","amount_vnd":3000,"reason":"fixture-checked","evidence":"fixture-cod-return",
          "movement_ref":"fixture-cod-returned-cash","external_channel":"CASH"}
    assert w04.post(api,path,16,body).status_code==200
    assert w04.post(api,path,16,body).status_code==200
    assert w04.post(api,path,16,{**body,"external_channel":"BANK"}).status_code==409
    bank=w04.request(api,"COD_SURPLUS",source,5000)
    assert bank.status_code==201,bank.json()
    bank_path=w04.REFUNDS+"/"+bank.json()["id"]+"/decision"
    bank_details={**body,"amount_vnd":5000,"external_channel":"BANK"}
    assert w04.post(api,bank_path,16,bank_details).status_code==409
    assert w04.post(api,bank_path,16,{**bank_details,"movement_ref":"fixture-cod-returned-bank"}).status_code==200
    assert w04.request(api,"COD_SURPLUS",source,1).status_code==409
    assert w03.check_report()["liabilities"]["cod_surplus_pending"]==0
    w02.passed("COD due vs actual and handoff, different entitled payer, wallet/cash/bank shared cap and movement replay denial")


def promo_fixture():
    paid,p1,_=w03.order_fixture(2,"WALLET")
    held,p2,_=w03.order_fixture(2,"COD")
    with SessionLocal.begin() as db:
        first=db.get(SellerOrder,p1)
        voucher=Voucher(code="W05-PARTIAL",name="Fixture W05",discount_type="FIXED",discount_value=1000,
                         scope="SHOP",shop_id=first.shop_id,seller_id=first.seller_id,is_active=True,used_count=2)
        db.add(voucher)
        db.flush()
        product=Product(shop_id=first.shop_id,name='Fixture W05 promotion',base_price=90000,status='ACTIVE')
        db.add(product)
        db.flush()
        variant=ProductVariant(product_id=product.id,name='Fixture W05 promotion',price=90000,stock_quantity=4,is_active=True)
        db.add(variant)
        db.flush()
        for order,parcel,discount,seller in ((paid,p1,40000,30000),(held,p2,15000,10000)):
            buyer=db.get(SellerOrder,parcel)
            buyer.order.voucher_code=voucher.code
            item=OrderItem(order_id=order,seller_id=buyer.seller_id,shop_id=buyer.shop_id,product_id=variant.product_id,
                variant_id=variant.id,product_name="Fixture",variant_name="Fixture",quantity=1,unit_price=90000,line_total=90000)
            db.add(item)
            db.add(VoucherRedemption(voucher_id=voucher.id,customer_id=2,order_id=order,code=voucher.code,discount_amount=discount))
            db.flush()
            db.execute(text("""
                INSERT INTO public.commercial_voucher_item_funding(order_item_id,voucher_id,gross_vnd,discount_vnd,
                     seller_vnd,platform_vnd,commission_rate,platform_bps,terms)
                VALUES (:i,:v,90000,:discount,:seller,:platform,0,2500,'{"refund_budget":"PRORATE_VERIFIED_LINES"}')
            """),{"i":item.id,"v":voucher.id,"discount":discount,"seller":seller,"platform":discount-seller})
        db.execute(text("""
            INSERT INTO public.commercial_voucher_terms(voucher_id,budget_vnd,enabled,funded_by,product_ids,variant_ids,policy_enabled)
            VALUES (:v,140000,false,'SELLER','[]','[]',true)
        """),{"v":voucher.id})
        draft=db.scalar(text("""
            INSERT INTO public.commercial_voucher_funding_drafts(voucher_id,funded_by,platform_bps,commission_basis,
                refund_budget,created_by)
            VALUES (:v,'SELLER',0,'CUSTOMER_GOODS','PRORATE_VERIFIED_LINES',15) RETURNING id
        """),{"v":voucher.id})
        db.execute(text("INSERT INTO public.commercial_voucher_funding_approvals(draft_id,approved_by) VALUES (:d,16)"),{"d":draft})
        return voucher.id,first.seller_id


def promo_release():
    voucher,seller=promo_fixture()
    api=w04.client()
    opening=w04.post(api,"/admin/finance/w03/seller-capital-cases",15,
                     {"seller_id":seller,"purpose":"PROMOTION_RESERVE","target":str(voucher),"amount_vnd":100000,
                      "reason":"fixture-reserve","evidence":"fixture-reserve-source"},uuid4())
    assert opening.status_code==201,opening.json()
    source=opening.json()["id"]
    status=w04.post(api,f"/admin/finance/w03/seller-capital-cases/{source}/decision",16,
                    {"decision":"APPROVE","amount_vnd":100000,"reason":"fixture-reserve","evidence":"fixture-reserve-proof"})
    assert status.status_code==200,status.json()
    assert w04.request(api,"SELLER_CAPITAL_DEBIT",source,60000).status_code==409
    w03.execute("UPDATE public.vouchers SET is_active=false WHERE id=:id",id=voucher)
    assert w04.request(api,"SELLER_CAPITAL_DEBIT",source,60001).status_code==409
    rows=w02.concurrent(lambda:w04.request(api,"SELLER_CAPITAL_DEBIT",source,60000),
                        lambda:w04.request(api,"SELLER_CAPITAL_DEBIT",source,60000))
    assert sorted(r.status_code for r in rows)==[201,409]
    accepted=next(r for r in rows if r.status_code==201)
    before=w04.wallet(api,10)["balances"]
    assert w04.decide(api,accepted.json()["id"],60000).status_code==200
    after=w04.wallet(api,10)["balances"]
    assert Decimal(after["restricted_funding"])==Decimal(before["restricted_funding"])+60000
    assert after["available"]==before["available"]
    w02.try_conflict(lambda:w03.execute("UPDATE public.vouchers SET is_active=true WHERE id=:id",id=voucher))
    w03.check_report()
    w02.passed("Promotion source 100000, consumed 30000, committed 10000, concurrent release capped at 60000")


def inject_checkout_failure(app):
    """Harness only. Never installed by runtime or on a non-disposable DB."""
    fail=ContextVar("w05_fixture_rollback",default=False)
    original=ledger.post

    async def fixture_fault(scope,receive,send):
        path=scope.get("path","")
        requested=(path=="/api/v1/orders/checkout" or
                   (path.startswith("/api/v1/admin/finance/w04/refunds/") and path.endswith("/decision")))
        requested=requested and (b"x-w05-fixture-fault",b"rollback") in scope.get("headers",[])
        token=fail.set(requested)
        try:
            return await app(scope,receive,send)
        finally:
            fail.reset(token)

    def interrupted(db,event,*args,**kwargs):
        original(db,event,*args,**kwargs)
        if fail.get() and event in {"ORDER_SPEND","DRIVER_FEE_REFUND"}:
            raise HTTPException(503,"W05_FIXTURE_INTERRUPTED_BEFORE_COMMIT")

    ledger.post=interrupted
    return fixture_fault


if __name__=="__main__":
    with ExitStack() as stack:
        for obj,name,value in ((wallet_funding,"gateway",w02.mock_gateway),
                               (settings,"financial_admin_user_ids",{15,16}),
                               (settings,"seller_finance_enabled",True),
                               (settings,"financial_reconciliation_enabled",True)):
            stack.enter_context(patch.object(obj,name,value))
        restored="--serve-restored" in argv
        if restored:
            # The W06 launcher restores the fixture into an isolated new cluster first.
            sources_guard = w02.query("SELECT data_mode FROM public.commercial_provenance")
            assert sources_guard=="TEST" and settings.finance_sources_w05_test_enabled
            assert w02.query("SELECT count(*) FROM public.w05_cod_surplus")>0
        else:
            prepare()
            triple_refund()
            cod_refund()
            promo_release()
            from finance_discount_w05_rehearsal import exercise_discounts

            exercise_discounts()
            w02.try_conflict(lambda:w04.migrate(DOWN))
        if restored or "--serve" in argv:
            fee_fixture()
            w041.serve(configure=inject_checkout_failure)
