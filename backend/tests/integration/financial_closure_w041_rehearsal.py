"""W04.1 rehearsal on W04 disposable PostgreSQL and signed mock receipts."""
from contextlib import ExitStack
from decimal import Decimal
from sys import argv
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from sqlalchemy import select, text

from app.api import financial_closure_w041, financial_w03, payos_routes, routes
from app.auth import current_user, hash_password
from app.config import settings
from app.database import SessionLocal, get_db
from app.models import Cart, Seller, SellerOrder
from app.services import financial_ledger_w03 as ledger, financial_reconciliation as recon
from app.services import seller_finance_service as seller_finance, wallet_funding
from app.services.payos import sign_data

import finance_ui_w04_rehearsal as w04
import financial_ledger_w03_rehearsal as w03
import wallet_policy_w02_rehearsal as w02

UP="20261205_financial_closure_w041_test.up.sql"
DOWN="20261205_financial_closure_w041_test.down.sql"
PROPOSE="/admin/finance/w041/order-overpayments"
CONSENT="/finance/w041/order-overpayments"


def setup():
    assert settings.finance_closure_w041_test_enabled
    with patch.object(settings,"finance_closure_w041_test_enabled",False):
        w04.main()
    for file in (UP,DOWN,UP):
        w04.migrate(file)
    assert w02.query("SELECT NOT has_table_privilege('flower_commercial_api','public.w041_order_receipt_proof','UPDATE,DELETE')")
    w02.passed("W04.1 up/down/up after W04 history and immutable payer proof ACL")


def review_client():
    app=FastAPI()
    for router in (financial_closure_w041.router,financial_w03.router,payos_routes.router):
        app.include_router(router)
    app.dependency_overrides.update({current_user:w02.actor,get_db:w02.guarded_db})
    return w02.LocalASGIClient(app)


def signed_surplus(api, reference, *, paid=True):
    order,parcel,payment=w03.order_fixture(1,"PAYOS")
    code=w02.query("SELECT reference FROM public.external_payment_attempts WHERE order_id=:id",id=order)
    link=uuid4().hex
    w03.execute("UPDATE public.external_payment_attempts SET provider_link_id=:link WHERE order_id=:id",link=link,id=order)
    data={"orderCode":int(code),"paymentLinkId":link,"code":"00","amount":55_000,"currency":"VND","reference":reference}
    body={"code":"00","success":True,"data":data,"signature":sign_data(w02.MOCK_SIGNATURE_KEY,data)}
    assert api.post("/payments/payos/webhook",json=body).status_code==204
    assert api.post("/payments/payos/webhook",json=body).status_code==204
    assert w02.query("SELECT count(*) FROM public.external_payment_receipts WHERE transaction_id=:ref AND disposition='REVIEW'",
                     ref=reference)==1
    if not paid:
        w03.execute("UPDATE public.payments SET status='PENDING' WHERE id=:id",id=payment)
        w03.execute("UPDATE public.orders SET payment_status='PENDING' WHERE id=:id",id=order)
    return order,parcel,payment


def propose(api,ref,beneficiary=2,key=None):
    body={"transaction_id":ref,"beneficiary_id":beneficiary,"action":"RELEASE" if beneficiary else "RETURN",
          "payer_proof":"fixture-bank-payer","entitlement_proof":"fixture-right-to-refund"}
    return w03.post(api,PROPOSE,15,body,key or uuid4())


def customer_balance(owner):
    return w02.query("SELECT balance FROM public.wallets WHERE user_id=:id",id=owner)


def overpayments():
    api=review_client()
    bearer=lambda actor: {"X-Fixture-Actor":str(actor)}
    ref="W041-OTHER-PAYER"
    order,_,payment=signed_surplus(api,ref)
    payer_before,buyer_before=customer_balance(2),customer_balance(1)
    with SessionLocal() as db:
        before=ledger.custody_report(db)
    assert w03.request_case(api,ref,"RELEASE").status_code==409
    assert w03.request_case(api,ref,"RETURN").status_code==409
    key=uuid4()
    created=propose(api,ref,key=key)
    assert created.status_code==201,created.json()
    case=created.json()["id"]
    assert propose(api,ref,key=key).json()["id"]==case
    assert propose(api,ref,beneficiary=3,key=key).status_code==409
    assert w03.resolve(api,case,16,amount=55_000).status_code==409
    assert api.get(CONSENT,headers=bearer(1)).json()["items"]==[]
    assert len(api.get(CONSENT,headers=bearer(2)).json()["items"])==1
    assert w03.post(api,CONSENT+"/"+case+"/consent",1,None,uuid4()).status_code==404
    consent_key=uuid4()
    assert w03.post(api,CONSENT+"/"+case+"/consent",2,None,consent_key).status_code==200
    assert w03.post(api,CONSENT+"/"+case+"/consent",2,None,consent_key).status_code==200
    assert w03.resolve(api,case,15,amount=55_000).status_code==403
    w03.execute("UPDATE public.wallets SET is_active=false WHERE user_id=2")
    assert w03.resolve(api,case,16,amount=55_000).status_code==409
    assert customer_balance(2)==payer_before
    w03.execute("UPDATE public.wallets SET is_active=true WHERE user_id=2")
    replay=w02.concurrent(lambda:w03.resolve(api,case,16,amount=55_000),
                          lambda:w03.resolve(api,case,16,amount=55_000))
    assert [r.status_code for r in replay]==[200,200],[r.json() for r in replay]
    assert customer_balance(2)==payer_before+55_000 and customer_balance(1)==buyer_before
    assert w02.query("SELECT status FROM public.payments WHERE id=:id",id=payment)=="PAID"
    assert w02.query("SELECT count(*) FROM public.w03_journal WHERE order_id=:id AND event='REVIEW_RELEASE'",id=order)==1
    with SessionLocal() as db:
        after=ledger.custody_report(db)
    assert after["known_net_vnd"]==before["known_net_vnd"]
    assert before["liabilities"]["review_payable"]-after["liabilities"]["review_payable"]==55_000

    ref="W041-UNKNOWN-PAYER"
    signed_surplus(api,ref)
    assert w03.request_case(api,ref,"RETURN").status_code==409
    assert w02.query("SELECT count(*) FROM public.w03_funding_resolution WHERE transaction_id=:ref",ref=ref)==0
    assert w02.query("SELECT count(*) FROM public.external_payment_receipts WHERE transaction_id=:ref AND disposition='REVIEW'",
                     ref=ref)==1
    assert propose(api,ref,beneficiary=10).status_code==409
    ref="W041-REFUND-ORIGINAL"
    signed_surplus(api,ref)
    original=propose(api,ref,beneficiary=None)
    assert original.status_code==201,original.json()
    result=w03.resolve(api,original.json()["id"],16,amount=55_000,movement="w041-original-bank-proof")
    assert result.status_code==200,result.json()
    assert w02.query("SELECT subject_id FROM public.w03_journal WHERE event='REVIEW_RETURN' AND source_ref=:ref",ref=ref) is None
    assert customer_balance(1)==buyer_before and customer_balance(2)==payer_before+55_000
    ref="W041-AMBIGUOUS-CAPTURE"
    signed_surplus(api,ref,paid=False)
    assert propose(api,ref).status_code==409
    w02.passed("Signed extra receipt: unrelated verified payer, transfer rights and consent, duplicate/concurrent/locked and original path")


def unverified_charges():
    api=review_client()
    path="/admin/finance/w041/provenance-reviews"
    body={"source_kind":"DRIVER_FEE","source_ref":"fixture-driver-deduction",
          "reason":"missing-original-debit","evidence":"fixture-fee-claim-only"}
    with SessionLocal() as db:
        before=ledger.custody_report(db)
    key=uuid4()
    assert w03.post(api,path,10,body,key).status_code==403
    assert w03.post(api,path,15,{**body,"amount_vnd":30000},key).status_code==422
    created=w03.post(api,path,15,body,key)
    assert created.status_code==201 and created.json()["status"]=="REVIEW"
    assert w03.post(api,path,15,body,key).json()==created.json()
    assert w03.post(api,path,15,{**body,"source_ref":"FIXTURE-DRIVER-DEDUCTION"},uuid4()).status_code==409
    assert api.get(path,headers={"X-Fixture-Actor":"1"}).status_code==403
    assert api.get(path,headers={"X-Fixture-Actor":"16"}).json()["items"][0]["id"]==created.json()["id"]
    with SessionLocal() as db:
        assert ledger.custody_report(db)==before
    w02.passed("Unproven fees stay in REVIEW without creating a wallet credit or an obligation")


def settled_commission():
    order,parcel,_=w03.order_fixture(1,"WALLET")
    with SessionLocal.begin() as db:
        row=db.get(SellerOrder,parcel)
        row.commission_amount=5000
        row.seller_payout=row.subtotal-5000
        db.flush()
        seller_finance.reconcile_parcel(db,parcel,16,"PLATFORM",f"fixture-platform-fee-{parcel}",Decimal(10_000),Decimal(100_000))
    return order,parcel


def commission():
    _,parcel=settled_commission()
    api=w04.client()
    before=w04.wallet(api,10)["balances"]
    assert w04.request(api,"SELLER_COMMISSION_REVENUE",parcel,5001).status_code==409
    first=w04.request(api,"SELLER_COMMISSION_REVENUE",parcel,3000)
    assert first.status_code==201,first.json()
    case=first.json()["id"]
    assert w04.decide(api,case,3000,actor=15).status_code==403
    assert w04.decide(api,case,3000).status_code==200
    assert w04.decide(api,case,3000).status_code==200
    rest=w04.request(api,"SELLER_COMMISSION_REVENUE",parcel,2000)
    assert rest.status_code==201,rest.json()
    assert w04.decide(api,rest.json()["id"],2000).status_code==200
    after=w04.wallet(api,10)["balances"]
    assert Decimal(after["available"])==Decimal(before["available"])+5000
    assert after["restricted_funding"]==before["restricted_funding"]
    assert after["recognized_net"]==before["recognized_net"]
    assert Decimal(after["reconciliation_difference"])==0
    with SessionLocal() as db:
        seller=db.scalar(select(Seller).where(Seller.user_id==10))
        report=recon.audit_seller_ledger(db,seller)
        assert report["verified"],report
    assert w04.request(api,"SELLER_COMMISSION_REVENUE",parcel,1).status_code==409
    w02.try_conflict(lambda:w04.migrate(DOWN))
    w03.check_report()
    w02.passed("Commission provenance, partials, separate Seller revenue and ledger verification")


def serve(configure=None):
    import uvicorn
    from app.main import api_app
    from app.services.road_distance_service import SimulatedDemoRoadDistanceProvider

    # Fixture-only sandbox. The HTTP relay reaches only this namespace's loopback.
    # Workers are out of scope here. The production FastAPI routes/middleware
    # and authentication are used without internal endpoint substitution.
    w03.execute("UPDATE public.users SET password_hash=:hash,email='actor-' || id || '@example.org' WHERE id IN (1,2,10,11,12,15,16)",
                hash=hash_password("w041-disposable-browser"))
    with SessionLocal.begin() as db:
        db.add(Cart(user_id=12))
    signed_surplus(review_client(),"W041-BROWSER-PAYER")
    settled_commission()
    w04.cod_fixture()
    w03.order_fixture(12,"PAYOS")
    w03.order_fixture(12,"COD")
    served_app=configure(api_app) if configure else api_app
    print("W041 browser fixture ready",flush=True)
    with patch.object(settings,"policy_public_checkout_enabled",True), patch.object(
            routes,"_road_distance_provider",return_value=SimulatedDemoRoadDistanceProvider(Decimal(3))):
        uvicorn.run(served_app,host="127.0.0.1",port=8000,lifespan="off",access_log=False)


if __name__=="__main__":
    with ExitStack() as stack:
        for obj,name,value in ((wallet_funding,"gateway",w02.mock_gateway),
                               (settings,"financial_admin_user_ids",{15,16}),
                               (settings,"seller_finance_enabled",True),
                               (settings,"financial_reconciliation_enabled",True)):
            stack.enter_context(patch.object(obj,name,value))
        setup()
        overpayments()
        commission()
        unverified_charges()
        if "--serve" in argv:
            serve()
