"""Review expiration and emergency stop regression, only on disposable PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from uuid import uuid4
import secrets

from sqlalchemy import text

from app.config import settings
from app.database import SessionLocal, engine
from app.services import financial_ledger_w03 as ledger, funding_resolution_w03 as resolution, review_controls_w084 as controls
from app.services import wallet_funding
import financial_ledger_w03_rehearsal as w03
import wallet_policy_w02_rehearsal as w02


UP = "20261205_review_controls_w084_test.up.sql"
DOWN = "20261205_review_controls_w084_test.down.sql"
PATH = "/admin/finance/w03/funding-reviews"
AMOUNT = 110_000


def migrate(file):
    with engine.begin() as db:
        w02.sql_file(db,file)


def gates(release, external):
    w03.execute("UPDATE public.w084_review_control SET release_enabled=:release,return_enabled=:external",
                release=release,external=external)


def snapshot():
    with engine.connect() as db:
        sql = """SELECT (SELECT jsonb_agg(to_jsonb(j) ORDER BY event,source_ref) FROM public.w03_journal j),
            (SELECT jsonb_agg(to_jsonb(w) ORDER BY id) FROM public.wallets w),
            (SELECT jsonb_agg(to_jsonb(t) ORDER BY id) FROM public.wallet_transactions t),
            (SELECT jsonb_agg(to_jsonb(r) ORDER BY id) FROM public.w03_funding_resolution r),
            (SELECT jsonb_agg(to_jsonb(v) ORDER BY case_id,version) FROM public.w084_review_verification v),
            (SELECT jsonb_agg(to_jsonb(p) ORDER BY movement_ref) FROM public.w03_external_proof p),
            (SELECT jsonb_agg(to_jsonb(e) ORDER BY provider,transaction_id) FROM public.external_payment_receipts e),
            (SELECT jsonb_agg(to_jsonb(f) ORDER BY id) FROM public.customer_wallet_fundings f)"""
        return db.execute(text(sql)).one()


def capture(api, reference, owner):
    intent = w02.create(api,owner,AMOUNT)
    w03.execute("UPDATE public.customer_wallet_fundings SET expires_at=now()-interval '1 second' WHERE id=:id",id=intent)
    assert w02.notify(api,intent,reference).status_code==204
    return intent


def proposal(api, reference, action="RELEASE"):
    response = w03.request_case(api,reference,action)
    assert response.status_code==201,response.json()
    return response.json()["id"]


def decision(api, case, version=1, *, actor=16, return_ref=None):
    return w03.post(api,f"{PATH}/{case}/decision",actor,{"decision":"APPROVE","amount_vnd":AMOUNT,
                    "reason":"fixture-verified-decision","evidence":"fixture-checker-proof",
                    "movement_ref":return_ref,"evidence_version":version})


def reject(code, detail, fn):
    before = snapshot()
    response = fn()
    assert (response.status_code,response.json()["detail"])==(code,detail),(response.status_code,response.json())
    assert snapshot()==before


def verify(api, case, *, old, owner, actor=15, key=None):
    return w03.post(api,f"{PATH}/{case}/verifications",actor,{"expected_version":old,"beneficiary_id":owner,
             "amount_vnd":AMOUNT,"reason":"fixture-rechecked-source","evidence":"fixture-new-verification"},key or uuid4())


def expiration(api):
    intent=capture(api,"W084-EXPIRED",1)
    case = proposal(api,"W084-EXPIRED","RETURN")
    cutoff = w02.query("SELECT expires_at FROM public.w084_review_verification WHERE case_id=:id",id=case)
    assert w02.query("""SELECT extract(epoch FROM (expires_at-verified_at))
                     FROM public.w084_review_verification WHERE case_id=:id""",id=case)==86400
    with SessionLocal() as db:
        link=wallet_funding.funding(db,intent)["provider_link_id"]
    w03.execute("UPDATE public.customer_wallet_fundings SET provider_link_id='fixture-rebound-link' WHERE id=:id",id=intent)
    reject(409,"W084_REVIEW_SOURCE_CHANGED",lambda:decision(api,case,return_ref="fixture-changed-source"))
    w03.execute("UPDATE public.customer_wallet_fundings SET provider_link_id=:link WHERE id=:id",id=intent,link=link)
    original = controls.require_current

    def at_boundary(db, version, supplied):
        with patch.object(db,"scalar",return_value=cutoff):
            return original(db,version,supplied)

    with patch.object(controls,"require_current",at_boundary):
        reject(409,"W084_REVIEW_VERIFICATION_EXPIRED",lambda:decision(api,case,return_ref="fixture-boundary"))
    # Seed history only in this throwaway database. Runtime cannot set or edit these timestamps.
    w03.execute("""UPDATE public.w084_review_verification SET verified_at=now()-interval '48 hours',
                 expires_at=now()-interval '24 hours' WHERE case_id=:id""",id=case)
    reject(409,"W084_REVIEW_VERIFICATION_EXPIRED",lambda:decision(api,case,return_ref="fixture-expired"))
    with SessionLocal() as db:
        assert controls.counts(db)["review_expired"]==1
    reject(409,"W03_REVIEW_EVIDENCE_MISMATCH",lambda:verify(api,case,old=1,owner=2))
    key=uuid4()
    with patch.object(settings,"review_verification_ttl_seconds",300):
        renewal=verify(api,case,old=1,owner=1,key=key)
    assert renewal.status_code==201 and renewal.json()["evidence_version"]==2,renewal.json()
    assert w02.query("""SELECT extract(epoch FROM (expires_at-verified_at))
                     FROM public.w084_review_verification WHERE case_id=:id AND version=2""",id=case)==300
    assert verify(api,case,old=1,owner=1,key=key).json()==renewal.json()
    reject(409,"W084_REVIEW_EVIDENCE_VERSION_CHANGED",lambda:decision(api,case,return_ref="fixture-stale"))
    done=decision(api,case,2,return_ref="fixture-valid-return")
    assert done.status_code==200 and done.json()["decided_evidence_version"]==2,done.json()
    assert decision(api,case,2,return_ref="fixture-valid-return").json()==done.json()
    w02.passed("UTC cutoff equality; 48h expiry; metrics; renewal, wrong owner and stale decision; replay once")


def missing(api):
    capture(api,"W084-LEGACY",2)
    case=uuid4()
    w03.execute("""INSERT INTO public.w03_funding_resolution
        (id,provider,transaction_id,action,request_key,maker_id,maker_reason,maker_evidence)
        VALUES (:id,'PAYOS','W084-LEGACY','RELEASE',:key,15,'fixture-legacy','fixture-proof')""",id=case,key=uuid4())
    reject(409,"W084_REVIEW_VERIFICATION_REQUIRED",lambda:decision(api,case,None))
    with SessionLocal() as db:
        assert controls.counts(db)["review_unverified"]==1
    assert verify(api,case,old=None,owner=2).status_code==201
    reject(403,"W03_DISTINCT_FINANCIAL_CHECKER_REQUIRED",lambda:decision(api,case,actor=15))
    w03.execute("UPDATE public.users SET status='LOCKED' WHERE id=16")
    reject(403,"W03_FINANCIAL_ADMIN_REQUIRED",lambda:decision(api,case))
    w03.execute("UPDATE public.users SET status='ACTIVE' WHERE id=16")
    with patch.object(settings,"financial_admin_user_ids",{16}):
        reject(403,"W03_FINANCIAL_ADMIN_REQUIRED",lambda:decision(api,case))
    results=w02.concurrent(lambda:decision(api,case),lambda:decision(api,case))
    assert all(r.status_code==200 for r in results) and results[0].json()==results[1].json()
    assert w02.query("SELECT count(*) FROM public.w03_journal WHERE event='REVIEW_RELEASE' AND source_ref='W084-LEGACY'")==1
    assert w02.query("SELECT balance FROM public.wallets WHERE user_id=2")==AMOUNT
    w02.passed("Legacy missing verification; self/checker/maker revocation; concurrent release credits once")


def reassigned_rejection(api):
    capture(api,"W084-CHANGED-VERIFIER",9)
    case=proposal(api,"W084-CHANGED-VERIFIER")
    assert verify(api,case,old=1,owner=9,actor=16).status_code==201
    deny=lambda actor,version:w03.post(api,f"{PATH}/{case}/decision",actor,{
        "decision":"REJECT","reason":"fixture-refused-proof","evidence":"fixture-new-independent-proof",
        "evidence_version":version})
    reject(403,"W03_DISTINCT_FINANCIAL_CHECKER_REQUIRED",lambda:deny(16,2))
    reject(409,"W084_REVIEW_EVIDENCE_VERSION_CHANGED",lambda:deny(15,1))
    done=deny(15,2)
    assert done.status_code==200 and done.json()["decided_evidence_version"]==2
    assert deny(15,2).json()==done.json()
    assert w02.query("SELECT count(*) FROM public.w03_journal WHERE event='REVIEW_RELEASE' AND source_ref='W084-CHANGED-VERIFIER'")==0
    w02.passed("REVIEW rejection binds revised verifier, stale version blocked and obligation not posted to wallet")


def stop(api):
    intent=capture(api,"W084-STOP",3)
    case=proposal(api,"W084-STOP")
    with patch.object(settings,"policy_reconciliation_enabled",False):
        reject(503,"W084_REVIEW_INTAKE_DISABLED",lambda:decision(api,case))
        reject(503,"W084_REVIEW_INTAKE_DISABLED",lambda:verify(api,case,old=1,owner=3))
        assert api.get(PATH,headers={"X-Fixture-Actor":"15"}).status_code==200
    gates(False,True)
    reject(503,"W084_REVIEW_DECISION_DISABLED",lambda:decision(api,case))
    with SessionLocal() as db:
        w03.expect_http(503,lambda:resolution.decide(db,case,16,"APPROVE",AMOUNT,"fixture-direct-service",
                                                    "fixture-direct-proof",evidence_version=1))
    gates(True,True)
    reached, resume = Event(), Event()
    original=ledger.post

    def after_post(db,event,*args,**kwargs):
        original(db,event,*args,**kwargs)
        if event=="REVIEW_RELEASE":
            reached.set()
            assert resume.wait(timeout=8)

    before=snapshot()
    with patch.object(ledger,"post",after_post), ThreadPoolExecutor(1) as pool:
        pending=pool.submit(decision,api,case)
        try:
            assert reached.wait(timeout=8)
            gates(False,False)
        finally:
            resume.set()
        response=pending.result(timeout=10)
    assert response.status_code==503 and response.json()["detail"]=="W084_REVIEW_DECISION_DISABLED"
    assert snapshot()==before
    # The callback remains idempotent when financial decisions are globally paused.
    assert w02.notify(api,intent,"W084-STOP").status_code==204
    assert snapshot()==before
    with patch.object(settings,"recovery_mode",True):
        reject(503,"W03_TEST_ONLY",lambda:decision(api,case))
    extra=capture(api,"W084-STOP-RETURN",4)
    external=proposal(api,"W084-STOP-RETURN","RETURN")
    gates(True,False)
    reject(503,"W084_REVIEW_DECISION_DISABLED",lambda:decision(api,external,return_ref="fixture-return-locked"))
    with patch.object(settings,"policy_reconciliation_enabled",False):
        reject(503,"W084_REVIEW_INTAKE_DISABLED",lambda:decision(api,external,return_ref="fixture-return-intake"))
    assert w02.notify(api,extra,"W084-STOP-RETURN").status_code==204
    w02.passed("Backend and service stop; committed DB pause during decision rolls back all writes; callback and read stay available")


def rotation(api):
    intent=w02.create(api,5,AMOUNT)
    with SessionLocal() as db:
        row=wallet_funding.funding(db,intent)
    data={"orderCode":row["reference"],"paymentLinkId":row["provider_link_id"],"code":"00",
          "amount":AMOUNT,"currency":"VND","reference":"W084-ROTATED"}
    old=w02.sign_data(w02.MOCK_SIGNATURE_KEY,data)
    new=secrets.token_hex(32)
    before=snapshot()
    with patch.object(w02,"MOCK_SIGNATURE_KEY",new):
        denied=api.post("/payments/payos/webhook",json={"code":"00","success":True,"data":data,"signature":old})
        assert denied.status_code==400 and snapshot()==before
        assert w02.notify(api,intent,"W084-ROTATED").status_code==204
        assert w02.notify(api,intent,"W084-ROTATED").status_code==204
    assert w02.query("SELECT count(*) FROM public.external_payment_receipts WHERE transaction_id='W084-ROTATED'")==1
    w02.passed("Mock provider credential rotation rejects stale signature; new signature replays at most once")


def ledger_alert(api):
    intent=w02.create(api,6,AMOUNT)
    ledger_id=w02.query("SELECT wallet_ledger_id FROM public.w03_journal WHERE source_ref='W084-ROTATED'")
    assert ledger_id
    w03.execute("UPDATE public.wallet_transactions SET amount=amount-1 WHERE id=:id",id=ledger_id)
    report=api.get("/admin/finance/w03/reconciliation",headers={"X-Fixture-Actor":"15"})
    assert report.status_code==200 and "LEDGER_MISMATCH" in report.json()["problems"]
    assert w02.request(api,7,AMOUNT).status_code==409
    reference="w084.fixture.mismatch"
    assert w02.notify(api,intent,reference).status_code==204
    held=proposal(api,reference)
    reject(409,"W03_BANK_BACKING_REQUIRED",lambda:decision(api,held))
    w03.execute("UPDATE public.wallet_transactions SET amount=amount+1 WHERE id=:id",id=ledger_id)
    assert "LEDGER_MISMATCH" not in api.get("/admin/finance/w03/reconciliation",headers={"X-Fixture-Actor":"15"}).json()["problems"]
    w02.passed("Ledger mismatch alert and business freeze, receipt retained in REVIEW without credit")


def main():
    w02.prepare()
    migrate(w03.UP)
    for sql in (UP,DOWN,UP):
        migrate(sql)
    assert w02.query("SELECT NOT release_enabled AND NOT return_enabled FROM public.w084_review_control")
    assert w02.query("SELECT NOT has_table_privilege('flower_commercial_api','public.w084_review_control','UPDATE')")
    assert w02.query("SELECT NOT has_table_privilege('flower_commercial_api','public.w084_review_verification','UPDATE,DELETE')")
    assert w02.query("SELECT NOT has_column_privilege('flower_commercial_api','public.w03_funding_resolution','status','INSERT')")
    with engine.begin() as db:
        db.exec_driver_sql("SET LOCAL ROLE flower_commercial_api")
        assert db.scalar(text("SELECT public.w084_lock_review_control()"))==[False,False]
    w02.publish()
    w03.custody(20_000_000)
    api=w03.client()
    reference="w084.fixture.closed"
    capture(api,reference,8)
    closed=proposal(api,reference)
    reject(503,"W084_REVIEW_DECISION_DISABLED",lambda:decision(api,closed))
    gates(True,True)
    expiration(api)
    missing(api)
    reassigned_rejection(api)
    stop(api)
    rotation(api)
    ledger_alert(api)
    w02.try_conflict(lambda:migrate(DOWN))
    assert snapshot()
    w02.passed("W08.4 isolated up/down/up, default closed, runtime ACL, and protected history after use")


if __name__=="__main__":
    with patch.object(wallet_funding,"gateway",w02.mock_gateway), patch.object(settings,"financial_admin_user_ids",{15,16}):
        main()
