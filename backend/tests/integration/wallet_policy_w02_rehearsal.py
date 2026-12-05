"""Disposable W02 regression. Run only with the network-isolated launcher."""
import asyncio
import json
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api import payos_routes
from app.auth import current_user
from app.config import Settings, settings
from app.database import Base, SessionLocal, engine, get_db
from app.models import Seller, SellerBankAccount, User
from app.services import payment_policy as policy, seller_finance_service
from app.services import driver_wallet, financial_reconciliation
from app.services import wallet_funding as funding
from app.services.payment_providers import HostedPayment
from app.services.payos import PayOSCheckout, sign_data
from app.services.wallet_service import pay_with_wallet, refund_to_wallet

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
UP = "20261205_wallet_policy_test.up.sql"
DOWN = "20261205_wallet_policy_test.down.sql"
MOCK_SIGNATURE_KEY = "w02-test-adapter-signature"
CONTRACT = dict(min_vnd=100, max_vnd=3_000_000, daily_vnd=4_000_000, monthly_vnd=6_000_000,
                balance_vnd=10_000_000, pending_vnd=3_000_000, liability_vnd=80_000_000)

def sql_file(connection, filename):
    connection.exec_driver_sql((MIGRATIONS / filename).read_text(encoding="utf-8"))


def query(query_text, **params):
    with engine.begin() as conn:
        return conn.execute(text(query_text), params).scalar()


def passed(label):
    print("PASS", label, flush=True)


def mock_gateway(_funding_id, _role="CUSTOMER"):
    return MockCollection()


class MockCollection:
    def __init__(self):
        self.wire = PayOSCheckout("fixture", "fixture", MOCK_SIGNATURE_KEY, transport=self._no_transport)

    @staticmethod
    def _no_transport(*_args):
        raise AssertionError("Mock may not call a provider")

    def create(self, intent):
        link = format(int(intent.reference), "032x")
        return HostedPayment(f"https://mock-payments.invalid/{link}", link, None)

    def signed_data(self, payload):
        return self.wire.signed_data(payload)

    def verify_notification(self, intent, payload):
        return self.wire.verify_notification(intent, payload)


def actor(x_fixture_actor: int = Header()):
    with SessionLocal() as db:
        value = db.get(User, x_fixture_actor)
        if value is None:
            raise HTTPException(403)
        return value


def guarded_db():
    with SessionLocal() as db:
        yield db


def prepare(*, include_crm=True):
    assert settings.app_env == "integration-test" and settings.payment_policy_test_enabled
    assert engine.url.host == "127.0.0.1" and engine.url.database == "flower_w02_policy"
    with engine.begin() as conn:
        assert conn.scalar(text("SELECT current_database()")) == "flower_w02_policy"
        assert str(conn.scalar(text("SELECT inet_server_addr()::text"))) == "127.0.0.1/32"
        assert conn.scalar(text("SELECT to_regclass('public.users')")) is None
        conn.exec_driver_sql("CREATE ROLE flower_commercial_api NOLOGIN; CREATE ROLE flower_staging_api NOLOGIN")
        tables = [table for table in Base.metadata.sorted_tables if include_crm or not table.name.startswith('crm_')]
        Base.metadata.create_all(conn,tables=tables)
        conn.exec_driver_sql("CREATE TABLE public.commercial_provenance(data_mode text PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO public.commercial_provenance VALUES ('TEST')")
        for name in ("20261122_external_checkout.up.sql", "20261129_customer_wallet_funding.up.sql",
                     "20261129_driver_wallet.up.sql"):
            sql_file(conn, name)
    with SessionLocal.begin() as db:
        for user_id in range(1, 18):
            role = {10:"SELLER", 11:"DRIVER", 15:"ADMIN", 16:"ADMIN"}.get(user_id, "CUSTOMER")
            db.add(User(id=user_id, role=role, status="ACTIVE", full_name=f"Fixture {user_id}",
                        email=f"actor-{user_id}@example.invalid", email_verified_at=datetime.now(timezone.utc),
                        password_hash="fixture"))
        db.flush()
        db.add(Seller(user_id=10, business_name="Fixture Seller", verification_status="VERIFIED"))
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO public.customer_wallet_fundings
            (id,customer_id,idempotency_key,provider,reference,amount_vnd,status,expires_at)
            VALUES (:id,17,:key,'PAYOS',nextval('public.external_payos_order_code'),20000,'CANCELLED',now())"""),
            {"id":uuid4(),"key":uuid4()})
    legacy = query("SELECT to_jsonb(f) FROM public.customer_wallet_fundings f WHERE customer_id=17")
    for name in (UP, DOWN, UP):
        with engine.begin() as conn:
            sql_file(conn, name)
    assert legacy == query("""SELECT to_jsonb(f)-'policy_rule_ids'-'policy_applied_at'-'policy_owner_role'
        FROM public.customer_wallet_fundings f WHERE customer_id=17""")
    assert query("SELECT NOT has_table_privilege('flower_commercial_api','public.payment_policy_rules','INSERT,UPDATE,DELETE')")
    passed("PostgreSQL migration up/down/up, legacy row byte values and runtime policy ACL")


def publish(role="CUSTOMER", source=None, op="FUNDING", subject=None, checker=16, **overrides):
    sources = [source] if source else ["LEGAL","PROVIDER","ACCOUNT","RISK"]
    with engine.begin() as conn:
        for item in sources:
            conn.execute(text("""
                INSERT INTO public.payment_policy_rules(id, source, operation, role, verification, provider,
                    currency, subject_id, effective_at, expires_at, min_vnd, max_vnd, daily_vnd, monthly_vnd,
                    balance_vnd, pending_vnd, liability_vnd, maker_id, checker_id, approval_reference)
                VALUES (:id,:source,:op,:role,'VERIFIED',:provider,'VND',:subject,now(),now()+interval '1 day',
                        :min_vnd,:max_vnd,:daily_vnd,:monthly_vnd,:balance_vnd,:pending_vnd,:liability_vnd,
                        15,:checker,'W02 dual control fixture')
            """), {**CONTRACT, **overrides, "id":uuid4(),"source":item,"op":op,"role":role,
                   "provider":"MOCK" if op=="FUNDING" else "INTERNAL","subject":subject,"checker":checker})


def try_conflict(callback):
    try:
        callback()
    except DBAPIError:
        return
    raise AssertionError("Expected guarded SQL to fail")


class LocalASGIClient:
    def __init__(self, app):
        self.app = app

    def post(self, path, *, headers=None, json=None):
        return asyncio.run(self.request(path, headers or {}, json))

    def get(self, path, *, headers=None):
        return asyncio.run(self.request(path, headers or {}, None, method="GET"))

    async def request(self, path, headers, payload, *, method="POST"):
        path, _, query = path.partition("?")
        body = json.dumps(payload).encode() if payload is not None else b""
        events = []

        async def receive():
            return {"type":"http.request", "body":body, "more_body":False}

        async def send(event):
            events.append(event)

        await self.app({
            "type":"http", "asgi":{"version":"3.0","spec_version":"2.4"}, "http_version":"1.1",
            "method":method,"scheme":"http","path":path,"raw_path":path.encode(),
            "root_path":"","query_string":query.encode(),
            "headers":[(b"content-type",b"application/json"), *(
                (name.lower().encode(),value.encode()) for name,value in headers.items()
            )], "client":("127.0.0.1",50000), "server":("fixture",80),
        }, receive, send)
        return SimpleNamespace(status_code=events[0]["status"],
                               json=lambda:json.loads(b"".join(e.get("body",b"") for e in events[1:])))


def client_for_routes():
    app=FastAPI()
    app.include_router(payos_routes.router)
    app.dependency_overrides[current_user]=actor
    app.dependency_overrides[get_db]=guarded_db
    return LocalASGIClient(app)


def request(client, user_id, amount, key=None):
    return client.post('/wallet/fundings', headers={"X-Fixture-Actor":str(user_id)},
                       json={"amount":amount,"idempotency_key":str(key or uuid4())})


def create(client, user_id, amount):
    response=request(client,user_id,amount)
    assert response.status_code==200, response.status_code
    return response.json()["id"]


def notify(client, funding_id, transfer, *, amount=None):
    with SessionLocal() as db:
        row = funding.funding(db, funding_id)
    data={"orderCode":row["reference"],"paymentLinkId":row["provider_link_id"],"code":"00",
          "amount":amount if amount is not None else row["amount_vnd"],"currency":"VND","reference":transfer}
    return client.post('/payments/payos/webhook',json={"code":"00","success":True,"data":data,
                       "signature":sign_data(MOCK_SIGNATURE_KEY,data)})


def concurrent(left, right):
    gate=Barrier(2)
    def run(func):
        gate.wait(timeout=10)
        return func()
    with ThreadPoolExecutor(2) as pool:
        first=pool.submit(run,left)
        second=pool.submit(run,right)
        return [first.result(timeout=20),second.result(timeout=20)]


def main():
    prepare()
    try:
        Settings(app_env="commercial_live", payment_policy_test_enabled=True, _env_file=None)
    except ValueError as error:
        assert "W02 requires isolated TEST" in str(error)
    else:
        raise AssertionError("Payment policy test flags accepted outside integration TEST")
    client=client_for_routes()
    assert request(client,1,1_400_000).status_code==409
    assert request(client,11,200_000).status_code==403
    assert request(client,1,1.0).status_code==422
    assert request(client,1,2_147_483_648).status_code==422
    try_conflict(lambda:publish(checker=15))
    try_conflict(lambda:publish(checker=1))
    publish(max_vnd=2_800_000)
    publish(source="RISK",subject=1,max_vnd=2_200_000)
    publish(role="SELLER")
    publish(op="WALLET_SPEND")
    publish(op="REFUND")
    try_conflict(lambda:query("UPDATE public.payment_policy_rules SET max_vnd=3000000 RETURNING id"))
    assert request(client,1,2_200_001).status_code==409
    key=uuid4()
    response=request(client,1,1_400_000,key)
    assert response.status_code==200, response.status_code
    one=response.json()["id"]
    assert request(client,1,1_400_000,key).json()["id"]==one
    assert request(client,1,1_400_001,key).status_code==409
    assert client.post(f"/wallet/fundings/{one}/reconcile",headers={"X-Fixture-Actor":"2"}).status_code==404
    passed("policy fail-closed, maker/checker, strict VND, account override and cross-owner/API idempotency")

    outcomes=concurrent(lambda:notify(client,one,"W02REF001").status_code,
                        lambda:notify(client,one,"W02REF001").status_code)
    assert outcomes==[204,204]
    assert query("SELECT count(*) FROM public.external_payment_receipts WHERE transaction_id='W02REF001'")==1
    assert query("SELECT count(*) FROM public.wallet_transactions WHERE reference_id=:id",id=one)==1
    assert query("SELECT balance FROM public.wallets WHERE user_id=1")==1_400_000
    results=concurrent(lambda:request(client,2,1_500_000).status_code,lambda:request(client,2,1_500_000).status_code)
    assert sorted(results)==[200,409],results
    passed("PostgreSQL concurrent callbacks and reservations do not double-credit or duplicate an open intent")

    locked=create(client,3,1_300_000)
    with engine.begin() as conn:
        conn.execute(text("UPDATE public.wallets SET is_active=false WHERE user_id=3"))
    assert notify(client,locked,"W02REF003").status_code==204
    assert notify(client,locked,"W02REF003").status_code==204
    assert query("SELECT reason FROM public.payment_funding_reviews WHERE transaction_id='W02REF003'")=="ACCOUNT_RESTRICTED"
    assert query("SELECT balance FROM public.wallets WHERE user_id=3")==0
    reduced=create(client,4,1_300_000)
    publish(source="RISK", subject=4,max_vnd=1_200_000)
    assert notify(client,reduced,"W02REF004").status_code==204
    assert query("SELECT reason FROM public.payment_funding_reviews WHERE transaction_id='W02REF004'")=="POLICY_LIMIT"
    late=create(client,5,1_300_000)
    with engine.begin() as conn:
        conn.execute(text("UPDATE public.customer_wallet_fundings SET expires_at=now()-interval '1 second',status='EXPIRED' WHERE id=:id"),
                     {"id":late})
    assert notify(client,late,"W02REF005").status_code==204
    assert query("SELECT reason FROM public.payment_funding_reviews WHERE transaction_id='W02REF005'")=="LATE_OR_REVIEW"
    assert query("SELECT sum(balance) FROM public.wallets WHERE user_id IN(3,4,5)")==0
    assert query("SELECT count(*) FROM public.external_payment_receipts WHERE disposition='REVIEW'")==3
    passed("locked account, changed policy and late capture preserve one REVIEW obligation without spendable credit")

    no_create=create(client,6,1_300_000)
    with patch.object(settings,"policy_customer_funding_enabled",False):
        assert request(client,6,1_300_000).status_code==503
        assert notify(client,no_create,"W02REF006").status_code==204
    assert query("SELECT balance FROM public.wallets WHERE user_id=6")==1_300_000
    mispay=create(client,7,1_300_000)
    assert notify(client,mispay,"W02REF007",amount=1_100_000).status_code==204
    assert notify(client,mispay,"W02REF007",amount=1_100_000).status_code==204
    assert query("SELECT amount_vnd FROM public.external_payment_receipts WHERE transaction_id='W02REF007'")==1_100_000
    duplicate=create(client,8,1_400_000)
    assert notify(client,duplicate,"W02REF001").status_code==400
    assert query("SELECT balance FROM public.wallets WHERE user_id=8")==0
    passed("creation switch independent of reconciliation; mismatch and cross-intent bank reference")

    publish(source="ACCOUNT",subject=6,daily_vnd=2_000_000,monthly_vnd=2_200_000)
    assert request(client,6,800_000).status_code==409
    today=datetime.now(timezone.utc).astimezone(policy.BUSINESS_TZ)
    if today.day>1:
        prior=today.replace(hour=12,minute=0,second=0,microsecond=0)-timedelta(days=1)
        with engine.begin() as conn:
            conn.execute(text("UPDATE public.customer_wallet_fundings SET policy_applied_at=:at WHERE id=:id"),
                         {"at":prior,"id":no_create})
        assert request(client,6,950_000).status_code==409
        assert request(client,6,900_000).status_code==200
    else:
        day, next_day, month, next_month=policy.business_windows(today)
        assert month==day and month<next_day<=next_month
        publish(source="ACCOUNT",subject=6,daily_vnd=3_000_000,monthly_vnd=2_200_000)
        assert request(client,6,950_000).status_code==409
        assert request(client,6,900_000).status_code==200
    passed("daily/monthly confirmed quotas applied in Vietnam business timezone")

    seller_funding=create(client,10,1_600_000)
    assert notify(client,seller_funding,"W02REF010").status_code==204
    with SessionLocal() as db:
        seller=db.scalar(select(Seller).where(Seller.user_id==10))
        view=seller_finance_service.seller_summary(db,seller)
        assert Decimal(view["restricted_funding"])==1_600_000 and Decimal(view["available"])==0
        assert financial_reconciliation.audit_seller_ledger(db,seller)["verified"]
        assert driver_wallet.cod_custody(db, 999)=={
            "reported_advance_vnd":None, "reported_collection_pending_vnd":None,
        }
    with SessionLocal.begin() as db:
        seller=db.scalar(select(Seller).where(Seller.user_id==10))
        db.add(SellerBankAccount(id=1,seller_id=seller.id,bank_code="FIXTURE",last_four="1234",
                                 encrypted_details=b"synthetic",verified_at=datetime.now(timezone.utc),verified_by=15))
    publish(role="SELLER",op="WITHDRAWAL")
    with patch.object(settings,"policy_withdrawal_enabled",True), SessionLocal.begin() as db:
        seller=db.scalar(select(Seller).where(Seller.user_id==10))
        try:
            seller_finance_service.request_withdrawal(db,seller,1,Decimal(100_000),"fixture-w02")
        except HTTPException as error:
            assert "khả dụng không đủ" in error.detail
        else:
            raise AssertionError("Seller funded capital became withdrawable")
    passed("Seller restricted funding audit, withdrawal denial and separate Driver COD projection")

    def debit(order_id):
        try:
            with SessionLocal.begin() as db:
                pay_with_wallet(db,1,Decimal(900_000),order_id)
            return 200
        except HTTPException as error:
            return error.status_code
    assert sorted(concurrent(lambda:debit(8101),lambda:debit(8102)))==[200,400]
    assert query("SELECT balance FROM public.wallets WHERE user_id=1")==500_000
    try:
        with SessionLocal.begin() as db:
            pay_with_wallet(db,1,Decimal(100_000),8103)
            raise RuntimeError("rollback fixture")
    except RuntimeError:
        pass
    assert query("SELECT balance FROM public.wallets WHERE user_id=1")==500_000
    assert query("SELECT count(*) FROM public.payment_policy_activity WHERE reference='8103'")==0
    assert query("SELECT count(*) FROM public.wallet_transactions WHERE reference_id='8103'")==0
    passed("double-spend prevention and joint quota/ledger rollback")
    order_ref = query("SELECT reference_id FROM public.wallet_transactions WHERE tx_type='PAYMENT'")
    with patch.object(settings,"policy_refund_enabled",False), SessionLocal.begin() as db:
        try:
            refund_to_wallet(db,1,Decimal(900_000),int(order_ref),parcel_id=1,parcel_amount=Decimal(100_000))
        except HTTPException as error:
            assert error.status_code==503
        else:
            raise AssertionError("Disabled refund was applied")
    for _ in range(2):
        with SessionLocal.begin() as db:
            assert refund_to_wallet(db,1,Decimal(900_000),int(order_ref),parcel_id=1,parcel_amount=Decimal(100_000))
    assert query("SELECT balance FROM public.wallets WHERE user_id=1")==600_000
    assert query("SELECT count(*) FROM public.wallet_transactions WHERE tx_type='REFUND'")==1
    passed("refund switch and repeat refund preserve one quota debit and one wallet credit")
    def down():
        with engine.begin() as conn:
            sql_file(conn, DOWN)
    try_conflict(down)
    assert query("SELECT count(*) FROM public.external_payment_receipts")>=6
    passed("down rejects after policy financial history without erasing receipts")
    print("W02 REHEARSAL PASS", flush=True)


if __name__ == "__main__":
    with patch.object(funding, "gateway", mock_gateway):
        main()
