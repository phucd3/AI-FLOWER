"""W04 against the populated W03 PostgreSQL TEST rehearsal and mock collection."""
from decimal import Decimal
from unittest.mock import PropertyMock, patch
from uuid import uuid4

from fastapi import FastAPI
from sqlalchemy import select, text

from app.api import financial_w03, financial_w04, routes
from app.auth import current_user, hash_password
from app.config import Settings, settings
from app.database import SessionLocal, engine, get_db
from app.demo_read_only import DemoReadOnlyMiddleware
from app.models import DeliveryEvent, DeliveryPhoto, SellerOrder
from app.services import cod_failed_advance as advance, cod_service as cod, wallet_funding
from app.services import financial_ledger_w03 as ledger, financial_reconciliation as recon

import financial_ledger_w03_rehearsal as w03
import wallet_policy_w02_rehearsal as w02

UP = "20261205_finance_ui_w04_test.up.sql"
DOWN = "20261205_finance_ui_w04_test.down.sql"
ROOT = "/api/v1"
ADMIN = "/admin/finance/w04"
REFUNDS = ADMIN + "/refunds"


def migrate(filename):
    with engine.begin() as conn:
        w02.sql_file(conn, filename)


def client():
    app = FastAPI()
    for router in (financial_w03.router, financial_w04.router, routes.router):
        app.include_router(router,prefix=ROOT)
    app.add_middleware(DemoReadOnlyMiddleware)
    app.dependency_overrides.update({current_user:w02.actor,get_db:w02.guarded_db})
    return w02.LocalASGIClient(app)


def get(api,path,actor):
    return api.get(ROOT+path,headers={"X-Fixture-Actor":str(actor)})


def post(api,path,actor,body,key=None):
    return w03.post(api,ROOT+path,actor,body,key)


def request(api,kind,source,amount,actor=15,key=None):
    return post(api,REFUNDS,actor,{"source_kind":kind,"source_id":str(source),"amount_vnd":amount,
                                  "reason":"fixture-mistaken-debit","evidence":"fixture-original-proof"},key or uuid4())


def decide(api,case_id,amount,actor=16,decision="APPROVE"):
    return post(api,f"{REFUNDS}/{case_id}/decision",actor,{"decision":decision,"amount_vnd":amount,
                "reason":"fixture-checked","evidence":"fixture-verified-proof"})


def wallet(api, actor):
    response = get(api,"/finance/w04/wallet",actor)
    assert response.status_code==200,(actor,response.status_code,response.json())
    return response.json()


def source_case(purpose):
    return w02.query("SELECT id FROM public.w03_seller_capital_case WHERE purpose=:purpose AND status='APPLIED'",
                     purpose=purpose)


def seller_refunds(api):
    seller, customer = wallet(api,10), wallet(api,1)
    assert "customer_held" in customer["balances"] and customer["limits"]["FUNDING"]["max_vnd"]>1_000_000
    assert Decimal(seller["balances"]["restricted_funding"])==915_000
    withdrawable = Decimal(seller["balances"]["available"])
    source = source_case("COMMISSION")
    assert request(api,"SELLER_CAPITAL_DEBIT",source,50_000,actor=10).status_code==403
    assert request(api,"SELLER_CAPITAL_DEBIT",source,120_001).status_code==409
    key = uuid4()
    first = request(api,"SELLER_CAPITAL_DEBIT",source,70_000,key=key)
    assert first.status_code==201,first.json()
    case_id = first.json()["id"]
    assert request(api,"SELLER_CAPITAL_DEBIT",source,70_000,key=key).json()["id"]==case_id
    assert request(api,"SELLER_CAPITAL_DEBIT",source,69_999,key=key).status_code==409
    assert request(api,"SELLER_CAPITAL_DEBIT",source,50_001).status_code==409
    assert decide(api,case_id,70_000,actor=15).status_code==403
    assert decide(api,case_id,70_001).status_code==409
    w03.execute("UPDATE public.wallets SET is_active=false WHERE user_id=10")
    assert decide(api,case_id,70_000).status_code==409
    assert any(row["id"]==case_id and row["status"]=="PENDING" for row in wallet(api,10)["refunds"]["items"])
    w03.execute("UPDATE public.wallets SET is_active=true WHERE user_id=10")
    race = w02.concurrent(lambda:decide(api,case_id,70_000), lambda:decide(api,case_id,70_000))
    assert [r.status_code for r in race]==[200,200],[r.json() for r in race]
    assert w02.query("SELECT count(*) FROM public.w03_journal WHERE source_ref=:id",id=case_id)==1
    assert decide(api,case_id,None,decision="REJECT").status_code==409
    rest = request(api,"SELLER_CAPITAL_DEBIT",source,50_000).json()["id"]
    assert decide(api,rest,50_000).status_code==200
    seller = wallet(api,10)
    assert Decimal(seller["balances"]["restricted_funding"])==1_035_000
    assert Decimal(seller["balances"]["available"])==withdrawable
    for owner in (1,2,11):
        assert case_id not in [row["id"] for row in wallet(api,owner)["refunds"]["items"]]
    assert request(api,"SELLER_CAPITAL_DEBIT",source_case("CAPITAL_RETURN"),100).status_code==404
    w02.passed("Seller bound subledger, partial refunds, replay, role isolation and zero withdrawable uplift")

    source = source_case("PROMOTION_RESERVE")
    assert request(api,"SELLER_CAPITAL_DEBIT",source,25_000).status_code==409
    w03.execute("UPDATE public.vouchers SET is_active=false WHERE code='W03-TEST'")
    with SessionLocal() as db:
        before=ledger.custody_report(db)["known_net_vnd"]
    promo = request(api,"SELLER_CAPITAL_DEBIT",source,25_000)
    assert promo.status_code==201,promo.json()
    assert decide(api,promo.json()["id"],25_000).status_code==200
    with SessionLocal() as db:
        report=ledger.custody_report(db)
        assert report["known_net_vnd"]==before and report["liabilities"]["seller_promotion_reserved"]==100_000
    w02.try_conflict(lambda:w03.execute("UPDATE public.vouchers SET is_active=true WHERE code='W03-TEST'"))
    w02.passed("Unused promotion reserve released once; campaign reactivation denied")


def cod_fixture():
    _,parcel_id,_ = w03.order_fixture(2,"COD")
    routes._MEDIA_DIR.mkdir(parents=True,exist_ok=True)
    path = routes._MEDIA_DIR / "w04-test-evidence"
    path.write_bytes(b"synthetic test evidence")
    with SessionLocal.begin() as db:
        job = db.get(SellerOrder,parcel_id).delivery.job
        job.status = "FAILED"
        job.driver_id = db.scalar(text("SELECT id FROM public.driver_profiles WHERE user_id=11"))
        photo = DeliveryPhoto(delivery_job_id=job.id,driver_id=job.driver_id,file_path=str(path),
                              original_filename="w04-fixture",content_type="image/png",file_size_bytes=path.stat().st_size)
        db.add(photo)
        db.flush()
        def event(kind,actor,metadata):
            row=DeliveryEvent(delivery_id=job.delivery_id,delivery_job_id=job.id,event_type=kind,to_status="FAILED",
                              actor_user_id=actor,metadata_json=metadata)
            db.add(row)
            db.flush()
            return row.id
        for kind,actor in ((cod.DRIVER_ADVANCE,11),(cod.SELLER_RECEIPT,10)):
            report=event(kind,actor,{"outcome":"COLLECTED","amount":"60000","evidence_file_path":str(path)})
            event(cod.REVIEW,15,{"report_event_id":report,"approved":True})
        event("PHOTO_UPLOADED",11,{"phase":"RETURN_TO_SHOP","photo_id":photo.id})
        event("INCIDENT_RETURN_INSPECTED",10,{"photo_id":photo.id,"condition":"GOOD"})
        db.refresh(job,["events","photos"])
        proof=routes._failed_advance_proofs(job,check_files=True)
        assert proof
        first=advance.append(db,job.id,15,"w04-request:"+str(job.id),"REQUEST",None,proof)
        advance.append(db,job.id,16,"w04-approve:"+str(job.id),"APPROVE",None,{"request_id":first})
        return job.id


def driver_refunds(api):
    w02.publish(role="DRIVER",op="REFUND")
    job = cod_fixture()
    before = Decimal(wallet(api,11)["balances"]["available"])
    opened = request(api,"DRIVER_COD_ADVANCE",job,30_000)
    assert opened.status_code==201,opened.json()
    assert decide(api,opened.json()["id"],30_000).status_code==200
    with SessionLocal() as db:
        assert Decimal(advance.summary_for_job(db,job)["seller_debt"])==30_000
    # The legacy channel is serialized on the same Order/Job. It may only
    # report the unpaid remainder after a wallet credit.
    def report(amount):
        return post(api,f"/admin/cod-failed-advance/{job}",15,{"action":"PAYMENT_REPORT",
                    "amount":amount,"reference":"w04-fixture-external","reason":"fixture-remainder",
                    "evidence":"fixture-bank-proof"},uuid4())
    excess=report(60_000)
    assert excess.status_code==422,excess.json()
    remainder=report(30_000)
    assert remainder.status_code==200,remainder.json()
    assert request(api,"DRIVER_COD_ADVANCE",job,30_000).status_code==409
    result=post(api,f"/admin/cod-failed-advance/{job}",16,{"action":"PAYMENT_VERIFY","reason":"fixture-verified",
                "evidence":"fixture-bank-proof"},uuid4())
    assert result.status_code==200,result.json()
    with SessionLocal() as db:
        projection=advance.summary_for_job(db,job)
        assert Decimal(projection["seller_debt"])==60_000
        assert Decimal(projection["admin_paid_driver"])==30_000
    driver=wallet(api,11)
    assert Decimal(driver["balances"]["driver_reimbursement"])==30_000
    assert Decimal(driver["balances"]["available"])==before
    assert driver["limits"]=={}
    job = cod_fixture()
    pending = request(api,"DRIVER_COD_ADVANCE",job,60_000).json()["id"]
    competing = w02.concurrent(lambda:decide(api,pending,60_000),lambda:report(60_000))
    assert sorted(r.status_code for r in competing)==[200,409],[r.json() for r in competing]
    w02.passed("Verified COD advance partial wallet and original remainder; competing channels serialize")


def cancel_siblings(api):
    order_id,first,_=w03.order_fixture(2,"WALLET",split=True)
    second=w02.query("SELECT id FROM public.seller_orders WHERE order_id=:id AND id<>:first",
                     id=order_id,first=first)
    w03.execute("UPDATE public.seller_orders SET status='CONFIRMED' WHERE order_id=:id",id=order_id)
    w03.execute("UPDATE public.deliveries SET status='SCHEDULED' WHERE seller_order_id IN (:first,:second)",
                first=first,second=second)
    w03.execute("""UPDATE public.delivery_jobs SET status='CREATED',delivered_at=NULL
                   WHERE delivery_id IN (SELECT id FROM public.deliveries WHERE seller_order_id IN (:first,:second))""",
                first=first,second=second)
    for parcel,goods in ((first,40_000),(second,50_000)):
        response=post(api,f"/admin/finance/w03/parcels/{parcel}/refund-cases",15,{"kind":"REFUND","goods":goods,
            "freight":5000,"seller_share":0,"channel":"WALLET","funded_by":"PLATFORM","cancel_unfulfilled":True,
            "reason":"OTHER_VERIFIED","evidence_ref":"fixture-cancel-evidence"},uuid4())
        assert response.status_code==201,response.json()
        case_id=response.json()["case_id"]
        assert w03.apply_refund(case_id,goods+5000)["refund_destination"]=="WALLET"
        if parcel==first:
            assert w02.query("SELECT status FROM public.seller_orders WHERE id=:id",id=second)=="CONFIRMED"
    assert w02.query("SELECT status FROM public.orders WHERE id=:id",id=order_id)=="CANCELLED"
    assert w02.query("SELECT payment_status FROM public.orders WHERE id=:id",id=order_id)=="REFUNDED"
    assert w02.query("SELECT sum(amount_vnd) FROM public.w03_journal WHERE order_id=:id AND event='ORDER_REFUND'",
                     id=order_id)==100_000
    w02.passed("Two unassigned parcels cancel separately and refund only their own amounts")


def concurrent_parties(api):
    _,parcel,_=w03.order_fixture(1,"WALLET")
    with SessionLocal.begin() as db:
        seller_id=db.get(SellerOrder,parcel).seller_id
        recon.post_obligation(db,parcel,"COMMISSION",Decimal(30_000),"fixture-multi-party-fee",15)
    charge=post(api,"/admin/finance/w03/seller-capital-cases",15,{"seller_id":seller_id,"purpose":"COMMISSION",
        "target":str(parcel),"amount_vnd":30_000,"reason":"fixture-multi-party","evidence":"fixture-verified-fee"},uuid4())
    assert charge.status_code==201,charge.json()
    capital=post(api,f"/admin/finance/w03/seller-capital-cases/{charge.json()['id']}/decision",16,
        {"decision":"APPROVE","amount_vnd":30_000,"reason":"fixture-verified-fee","evidence":"fixture-original-fee"})
    assert capital.status_code==200,capital.json()
    seller_case=request(api,"SELLER_CAPITAL_DEBIT",charge.json()["id"],30_000)
    assert seller_case.status_code==201,seller_case.json()
    buyer_case=w03.refund_case(parcel,"WALLET",40_000,0)
    buyer,seller=w02.concurrent(lambda:w03.apply_refund(buyer_case,40_000),
                                lambda:decide(api,seller_case.json()["id"],30_000))
    assert buyer["refund_destination"]=="WALLET" and seller.status_code==200
    assert w02.query("""SELECT count(DISTINCT credit_account) FROM public.w03_journal
                        WHERE parcel_id=:id AND event IN ('ORDER_REFUND','SELLER_WALLET_REFUND')""",id=parcel)==2
    w02.passed("Concurrent Customer and Seller refunds on the same parcel use independent sources")


def checks(api):
    orders = wallet(api,1)["refunds"]["items"]
    assert any(row["destination"]=="WALLET" and row["status"]=="APPLIED" for row in orders)
    pending_order,parcel,_=w03.order_fixture(1,"PAYOS")
    case=w03.refund_case(parcel,"PAYOS",20_000,5_000)
    route=f"/orders/{pending_order}/refund-cases"
    assert get(api,route,2).status_code==404
    view=get(api,route,1)
    assert view.status_code==200,view.json()
    item=view.json()["items"][0]
    assert item["case_id"]==case and item["consent_available"] and item["received_vnd"] is None
    consent=post(api,route+"/"+case+"/wallet-consent",1,None,uuid4())
    assert consent.status_code==200,consent.json()
    assert get(api,route,1).json()["items"][0]["destination"]=="WALLET"
    same=post(api,f"/admin/finance/w03/order-refunds/{case}/decision",15,
              {"status":"APPLIED","reason":"EVIDENCE_VERIFIED","evidence_ref":"w04-fixture-proof","verified_amount":25000})
    assert same.status_code in (403,409),same.json()
    assert w03.apply_refund(case,25_000)["refund_destination"]=="WALLET"
    final=get(api,route,1).json()["items"][0]
    assert final["status"]=="APPLIED" and Decimal(final["received_vnd"])==25_000 and Decimal(final["freight_vnd"])==5_000
    for path in ("overview","policies","reviews","refunds","capital"):
        assert get(api,ADMIN+"/"+path,1).status_code==403
        response=get(api,ADMIN+"/"+path,15)
        assert response.status_code==200,(path,response.json())
    with patch.object(settings,"finance_ui_w04_test_enabled",False):
        assert get(api,"/finance/w04/capabilities",1).status_code==503
    with patch.object(Settings,"demo_read_only",new_callable=PropertyMock,return_value=True):
        assert get(api,"/finance/w04/capabilities",1).json()["read_only"]
        assert get(api,ADMIN+"/overview",15).status_code==200
        assert request(api,"SELLER_CAPITAL_DEBIT",source_case("COMMISSION"),100).status_code==403
        assert post(api,route+"/"+case+"/wallet-consent",1,None,uuid4()).status_code==403
    w02.try_conflict(lambda:migrate(DOWN))
    report=w03.check_report()
    assert report["journal_debit_vnd"]==report["journal_credit_vnd"]
    w02.passed("Customer consent, scoped reads, lookup panels, Demo write gate and rollback refusal")


def authenticate_roles():
    # Use the real TEST application login/JWT contract without overriding its actor dependency.
    fixture_password="w04-disposable-role-authentication"
    w03.execute("UPDATE public.users SET password_hash=:hash WHERE id IN (1,10,11,15,16)",
                hash=hash_password(fixture_password))
    app=FastAPI()
    app.include_router(routes.router,prefix=ROOT)
    app.include_router(financial_w04.router,prefix=ROOT)
    app.dependency_overrides[get_db]=w02.guarded_db
    api=w02.LocalASGIClient(app)
    for actor in (1,10,11,15,16):
        email=w02.query("SELECT email FROM public.users WHERE id=:id",id=actor)
        login=api.post(ROOT+"/auth/login",json={"username":email,"password":fixture_password})
        assert login.status_code==200
        auth={"Authorization":"Bearer "+login.json()["access_token"]}
        capability=api.get(ROOT+"/finance/w04/capabilities",headers=auth)
        assert capability.status_code==200
        overview=api.get(ROOT+ADMIN+"/overview",headers=auth)
        assert overview.status_code==(200 if actor in (15,16) else 403)
        assert api.post(ROOT+"/auth/logout",headers=auth).status_code==204
        assert api.get(ROOT+"/finance/w04/capabilities",headers=auth).status_code==401
    w02.passed("Isolated TEST login/logout and scoped API with four roles and two Financial Admins")


def main():
    w03.main()
    assert settings.finance_ui_w04_test_enabled
    for file in (UP,DOWN,UP):
        migrate(file)
    assert w02.query("SELECT NOT has_table_privilege('flower_commercial_api','public.w04_wallet_refund','DELETE')")
    assert w02.query("SELECT NOT has_column_privilege('flower_commercial_api','public.w04_wallet_refund','status','INSERT')")
    w02.passed("W04 up/down/up on populated W03 and runtime ACL")
    api=client()
    with patch.object(settings,"seller_finance_enabled",True), patch.object(settings,"financial_reconciliation_enabled",True):
        w02.publish(role="SELLER",op="REFUND")
        seller_refunds(api)
        driver_refunds(api)
        cancel_siblings(api)
        concurrent_parties(api)
        checks(api)
        authenticate_roles()


if __name__=="__main__":
    with patch.object(wallet_funding,"gateway",w02.mock_gateway), patch.object(settings,"financial_admin_user_ids",{15,16}):
        main()
