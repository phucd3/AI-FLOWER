"""Application-side probe for the isolated operational and physical recovery drill."""
from contextlib import ExitStack
from hashlib import sha256
from json import dumps
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ
from subprocess import DEVNULL, Popen
from sys import argv, executable
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text

from app.config import settings
from app.database import SessionLocal, engine
from app.services import financial_ledger_w03 as ledger, review_controls_w084 as controls, wallet_funding
import commercial_rc_w05 as w05
import finance_ui_w04_rehearsal as w04
import financial_closure_w041_rehearsal as w041
import financial_ledger_w03_rehearsal as w03
import review_controls_w084_rehearsal as w084
import wallet_policy_w02_rehearsal as w02
from w0841_alert_sandbox import exercise


RELEASE = "W0841-DELTA-RELEASE"
EXPIRED = "W0841-DELTA-EXPIRED"
PROJECTIONS = {
    "receipts": ("external_payment_receipts", "provider,transaction_id"),
    "journal": ("w03_journal", "event,source_ref"),
    "balances": ("wallets", "id"),
    "wallet_ledger": ("wallet_transactions", "id"),
    "funding": ("customer_wallet_fundings", "id"),
    "decisions": ("w03_funding_resolution", "id"),
    "verifications": ("w084_review_verification", "case_id,version"),
    "proof": ("w03_external_proof", "movement_ref"),
    "switches": ("w084_review_control", "singleton"),
}


def emit(label, value):
    print(label + " " + dumps(value, default=str, sort_keys=True), flush=True)


def assert_target():
    assert settings.app_env == "integration-test" and settings.commercial_data_mode == "TEST"
    assert engine.url.host == "127.0.0.1" and engine.url.database == "flower_w02_policy"
    assert settings.payment_policy_test_enabled and not settings.payos_enabled and not settings.payos_payout_enabled
    assert not any(x.get_secret_value() for x in (settings.payos_api_key,settings.payos_client_id,settings.payos_checksum_key))
    with open("/proc/net/route", encoding="ascii") as routes:
        assert not any(line.split()[1:2] == ["00000000"] for line in routes)


def seed():
    w02.prepare(include_crm=False)
    for item in (w03.UP,w04.UP,w041.UP,w05.UP,w084.UP):
        w084.migrate(item)
    assert w02.query("SELECT data_mode FROM public.commercial_provenance") == "TEST"
    w02.publish()
    w03.custody(20_000_000)
    emit("SCHEMA", {"wallet_migrations":6, "server_version":w02.query("SHOW server_version")})


def compare():
    evidence={}
    with SessionLocal() as db:
        for name,(table,key) in PROJECTIONS.items():
            rows=db.scalars(text(f"SELECT to_jsonb(row)::text FROM public.{table} row ORDER BY {key}")).all()
            evidence[name]={"rows":len(rows),"digest":sha256(dumps(rows).encode()).hexdigest()}
        report=ledger.custody_report(db)
        assert report["journal_debit_vnd"]==report["journal_credit_vnd"]
        evidence["liabilities"]={"net":report["known_net_vnd"],"review":report["liabilities"]["review_payable"]}
    emit("STATE",evidence)


def scenario(api):
    w084.gates(True,True)
    w084.capture(api,RELEASE,1)
    case=w084.proposal(api,RELEASE)
    renewal=w084.verify(api,case,old=1,owner=1,actor=16)
    assert renewal.status_code==201 and renewal.json()["evidence_version"]==2
    w084.reject(403,"W03_DISTINCT_FINANCIAL_CHECKER_REQUIRED",lambda:w084.decision(api,case,2,actor=16))
    assert w084.decision(api,case,2,actor=15).status_code==200
    w084.capture(api,EXPIRED,2)
    with patch.object(settings,"review_verification_ttl_seconds",1):
        w084.proposal(api,EXPIRED)
    w084.gates(False,False)
    compare()


def invalid_callback(api, ref):
    before = w084.snapshot()
    response=api.post('/payments/payos/webhook',json={"code":"00","success":True,"signature":"0"*64,
                      "data":{"orderCode":123,"reference":ref,"amount":w084.AMOUNT}})
    assert response.status_code==400 and w084.snapshot()==before


def restart_worker():
    script="""
import asyncio
import logging
from app import main

class ProbeErrors(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.ERROR:
            raise RuntimeError('TEST worker pass failed')

main.logger.addHandler(ProbeErrors())
original=main._cleanup_location_history
def complete_pass():
    original()
    print('heartbeat',flush=True)
main._cleanup_location_history=complete_pass
asyncio.run(main._driver_offer_worker())
"""
    with Popen([executable,"-B","-c",script],stdin=DEVNULL,stdout=-1,stderr=DEVNULL,text=True) as worker:
        try:
            with DefaultSelector() as watcher:
                watcher.register(worker.stdout,EVENT_READ)
                assert watcher.select(timeout=8) and worker.stdout.readline().strip()=="heartbeat"
        finally:
            worker.terminate()
            worker.wait(timeout=3)
        assert worker.returncode != 0


def verify(api, *, alert=False):
    case, intent=w02.query("SELECT id FROM public.w03_funding_resolution WHERE transaction_id=:ref",ref=EXPIRED), \
        w02.query("SELECT wallet_funding_id FROM public.external_payment_receipts WHERE transaction_id=:ref",ref=EXPIRED)
    assert case and intent
    assert w02.query("SELECT NOT release_enabled AND NOT return_enabled FROM public.w084_review_control")
    assert w02.query("""SELECT count(*) FROM public.w03_funding_resolution c JOIN public.w084_review_verification v
                     ON v.case_id=c.id AND v.version=c.decided_evidence_version
                     WHERE c.status='RELEASED' AND c.decided_evidence_version=2 AND c.maker_id=15
                     AND c.checker_id=15 AND v.verifier_id=16""")==1
    assert w02.query("SELECT balance FROM public.wallets WHERE user_id=1")==w084.AMOUNT
    before=w084.snapshot()
    for _ in range(3):
        assert w02.notify(api,intent,EXPIRED).status_code==204
        w084.reject(503,"W084_REVIEW_DECISION_DISABLED",lambda:w084.decision(api,case))
    assert before==w084.snapshot()
    with SessionLocal() as db:
        assert controls.counts(db)["review_expired"]==1
    # Challenge expiration independently of the restored switch, using a
    # scoped settings stub. The persisted emergency stop never changes.
    with patch.object(controls,"switches",return_value={"review_release_enabled":True}):
        w084.reject(409,"W084_REVIEW_VERIFICATION_EXPIRED",lambda:w084.decision(api,case))
    compare()
    if alert:
        alert_delivery(api,case)


def alert_delivery(api, case):
    ledger_id=w02.query("SELECT wallet_ledger_id FROM public.w03_journal WHERE event='REVIEW_RELEASE'")
    w03.execute("UPDATE public.wallet_transactions SET amount=amount-1 WHERE id=:id",id=ledger_id)
    with SessionLocal() as db:
        assert "LEDGER_MISMATCH" in ledger.custody_report(db)["problems"]
    confidential_marker="fixture-input-must-never-enter-alerts"
    invalid_callback(api,confidential_marker)
    restart_worker()
    cipher=Fernet(Fernet.generate_key())
    sealed=cipher.encrypt(b"fixture-test-checkpoint")
    corrupted=bytearray(sealed)
    corrupted[len(corrupted)//2]^=1
    try:
        cipher.decrypt(bytes(corrupted))
    except InvalidToken:
        pass
    else:
        raise AssertionError("Corrupted TEST backup unexpectedly authenticated")

    def keep_review():
        assert w02.query("SELECT status FROM public.w03_funding_resolution WHERE id=:id",id=case)=="PENDING"

    def reconcile_test_ledger():
        w03.execute("UPDATE public.wallet_transactions SET amount=amount+1 WHERE id=:id",id=ledger_id)
        with SessionLocal() as db:
            assert ledger.custody_report(db)["problems"]==[]

    def keep_closed():
        w084.reject(503,"W084_REVIEW_DECISION_DISABLED",lambda:w084.decision(api,case))

    def callback_triage():
        assert not w02.query("SELECT EXISTS(SELECT FROM public.external_payment_receipts WHERE transaction_id=:ref)",
                             ref=confidential_marker)

    def restore_ready():
        assert cipher.decrypt(sealed)==b"fixture-test-checkpoint"

    with TemporaryDirectory(dir="/scratch") as scratch:
        observations={"REVIEW_EXPIRED":keep_review,"LEDGER_MISMATCH":reconcile_test_ledger,
                      "DECISION_BLOCKED":keep_closed,"CALLBACK_ABNORMAL":callback_triage,
                      "WORKER_INTERRUPTED":restart_worker,"BACKUP_INVALID":restore_ready}
        emit("ALERTS",exercise(observations,Path(scratch)))


if __name__=="__main__":
    assert_target()
    with ExitStack() as stack:
        for obj,name,value in ((wallet_funding,"gateway",w02.mock_gateway),
                               (settings,"financial_admin_user_ids",{15,16})):
            stack.enter_context(patch.object(obj,name,value))
        mode=argv[1]
        if mode=="seed":
            seed()
        elif mode=="delta":
            scenario(w03.client())
        else:
            assert mode in {"verify","alert"}
            verify(w03.client(),alert=mode=="alert")
