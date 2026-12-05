from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
from pathlib import Path
import secrets
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.api import routes
from app.config import settings
from app.database import Base
from app.models import (
    Delivery, DeliveryEvent, DeliveryJob, DriverProfile, FinancialCase, Order, OrderItem, Payment, Product,
    ProductVariant, Seller, SellerOrder, Shop, User, Voucher, VoucherRedemption, Wallet, WalletTransaction,
)
from app.services import dispatch_cutoff, driver_service, payos_orders
from app.services.payment_providers import PaymentObservation, PaymentStatus

NOW = datetime(2030, 1, 2, 2)


@pytest.fixture
def cutoff_clock(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "commercial_data_mode", "TEST")
    monkeypatch.setattr(settings, "recovery_mode", False)
    monkeypatch.setattr(settings, "commercial_no_driver_from", (NOW - timedelta(days=2)).replace(tzinfo=timezone.utc))
    clock = [NOW]
    monkeypatch.setattr(dispatch_cutoff, "now_utc", lambda: clock[0])
    monkeypatch.setattr(driver_service, "_utcnow", lambda: clock[0])
    return clock


@pytest.fixture(scope="session")
def pg_template():
    dsn = os.environ.get("FLOWER_DISPATCH_DISPOSABLE_DSN")
    if not dsn:
        if os.environ.get("FLOWER_REQUIRE_DISPATCH_POSTGRES") == "1":
            pytest.fail("The cutoff release gate requires disposable PostgreSQL")
        yield None
        return
    url = make_url(dsn)
    assert url.host == "127.0.0.1" and url.database == "ai_flower_dispatch_cutoff_test"
    assert url.port and url.port != 5432 and url.username == "flower_dispatch_fixture"
    control = create_engine(url, isolation_level="AUTOCOMMIT")
    template = "ai_flower_cutoff_template_" + secrets.token_hex(5)
    with control.connect() as connection:
        marker = connection.scalar(text("SELECT current_setting('flower.dispatch_fixture',true)"))
        assert marker == "disposable_cutoff_v1", "Missing disposable cluster marker"
        assert int(connection.scalar(text("SHOW server_version_num"))) // 10000 == 16
        connection.execute(text("""
            DO $$ BEGIN
                IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'flower_commercial_api') THEN
                    CREATE ROLE flower_commercial_api NOLOGIN;
                END IF;
                IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'flower_staging_api') THEN
                    CREATE ROLE flower_staging_api NOLOGIN;
                END IF;
            END $$
        """))
        connection.execute(text(f"CREATE DATABASE {template}"))
    template_engine = create_engine(url.set(database=template))
    try:
        Base.metadata.create_all(template_engine, tables=[
            table for table in Base.metadata.sorted_tables if not table.name.startswith("crm_")
        ])
        files = Path(__file__).resolve().parents[1] / "migrations"
        with template_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            for name in (
                "20261122_external_checkout", "20261129_customer_wallet_funding",
                "20261201_crm_core", "20261202_crm_policy_history",
                "20261204_commercial_loyalty_lots", "20261205_commercial_loyalty_refunds",
                "20261205_commercial_loyalty_checkout",
                "20261203_commercial_voucher_terms", "20261204_commercial_voucher_funding",
                "20261205_commercial_voucher_approvals",
            ):
                connection.exec_driver_sql((files / f"{name}.up.sql").read_text(encoding="utf8"))
        template_engine.dispose()
        yield url,control,template
    finally:
        template_engine.dispose()
        with control.connect() as connection:
            connection.execute(text(f"DROP DATABASE {template}"))
        control.dispose()


@pytest.fixture
def sessions(cutoff_clock, pg_template):
    assert settings.commercial_data_mode == "TEST" and dispatch_cutoff.active_from() is not None
    if pg_template:
        url,control,template = pg_template
        name = "ai_flower_cutoff_case_" + secrets.token_hex(5)
        with control.connect() as connection:
            connection.execute(text(f"CREATE DATABASE {name} TEMPLATE {template}"))
        engine = create_engine(url.set(database=name))
    else:
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
    try:
        factory = sessionmaker(engine, autoflush=False)
        with factory.begin() as db:
            db.add_all([
                User(id=1, full_name="Fixture buyer", email="cutoff-buyer@example.org", password_hash="fixture"),
                User(id=2, full_name="Fixture seller", email="cutoff-seller@example.org", password_hash="fixture", role="SELLER"),
                User(id=3, full_name="Fixture driver", email="cutoff-driver@example.org", password_hash="fixture", role="DRIVER"),
                User(id=4, full_name="Fixture admin", email="cutoff-admin@example.org", password_hash="fixture", role="ADMIN"),
            ])
            db.flush()
            db.add_all([Seller(id=1, user_id=2, business_name="Fixture"),
                        DriverProfile(id=1, user_id=3, full_name="Fixture driver", phone="0000000000",
                                      vehicle_type="MOTORBIKE", vehicle_number="FIXTURE", status="BUSY")])
            db.flush()
            for shop_id in (1,2):
                db.add(Shop(id=shop_id, seller_id=1, name="Fixture shop"))
                db.flush()
                db.add(Product(id=shop_id, shop_id=shop_id, name="Fixture flower", base_price=90))
                db.flush()
                db.add(ProductVariant(id=shop_id, product_id=shop_id, name="Fixture variant", price=90, stock_quantity=8))
        yield factory
    finally:
        engine.dispose()
        if pg_template:
            with control.connect() as connection:
                connection.execute(text(f"DROP DATABASE {name}"))


def seed_order(db, method="COD", *, mode="STANDARD", minutes=30, offers=False, second=False):
    total=200 if second else 100
    paid=method != "COD"
    order=Order(customer_id=1, total_amount=total, subtotal=total-10, delivery_fee=10, status="READY",
                payment_status="PAID" if paid else "PENDING", created_at=NOW-timedelta(days=1),
                requested_delivery_date=NOW.date(), shipping_address="Fixture",
                recipient_name="Fixture", recipient_phone="000",
                payment=Payment(method=method, amount=total, status="PAID" if paid else "PENDING",
                                paid_at=NOW-timedelta(hours=3) if paid else None,
                                transaction_code=(f"FIXTURE-{method}" if paid else None)))
    db.add(order)
    db.flush()
    if method=="WALLET":
        wallet=Wallet(user_id=1, balance=0)
        db.add(wallet)
        db.flush()
        db.add(WalletTransaction(wallet_id=wallet.id, tx_type="PAYMENT", amount=total, balance_after=0,
                                 reference_id=str(order.id), status="COMPLETED"))
    jobs=[]
    for shop in (1,2) if second else (1,):
        parcel=SellerOrder(order_id=order.id, seller_id=1, shop_id=shop, subtotal=90, status="READY")
        db.add(parcel)
        db.flush()
        db.add(OrderItem(order_id=order.id, seller_id=1, shop_id=shop, product_id=shop, variant_id=shop,
                         product_name="Fixture", quantity=2, unit_price=45, line_total=90,
                         inventory_reservation={"source":"VARIANT","stock_quantity":2,"calendar_id":None}))
        deadline=None if minutes is None else NOW+timedelta(minutes=minutes+(60 if shop==2 else 0))
        delivery=Delivery(seller_order_id=parcel.id, shop_id=shop, recipient_name="Fixture", recipient_phone="000",
                          address="Fixture", delivery_date=NOW.date(), time_slot="09:00-10:00", delivery_type=mode,
                          delivery_fee=10, status="WAITING_FOR_DRIVER", sla_deadline_at=deadline)
        db.add(delivery)
        db.flush()
        job=DeliveryJob(delivery_id=delivery.id, driver_id=1 if offers else None,
                        assigned_at=NOW-timedelta(minutes=1) if offers else None,
                        status="DRIVER_ASSIGNED" if offers else "SEARCHING_DRIVER")
        db.add(job)
        db.flush()
        db.add(DeliveryEvent(delivery_id=delivery.id,delivery_job_id=job.id,event_type="CREATED",
                             to_status="CREATED",metadata_json={dispatch_cutoff.POLICY_MARKER: True}))
        jobs.append(job.id)
    order_id=order.id
    db.commit()
    return order_id,jobs


@pytest.mark.parametrize("mode,warning,cutoff", [("STANDARD",60,30),("SCHEDULED",60,30),("EXPRESS",30,15),("FAST",30,15)])
def test_cutoff_boundary_and_restart(sessions,cutoff_clock,mode,warning,cutoff):
    with sessions() as db:
        order_id,(job_id,)=seed_order(db,mode=mode,minutes=cutoff)
        job=db.get(DeliveryJob,job_id)
        expected=NOW+timedelta(minutes=cutoff)
        assert dispatch_cutoff.policy_window(job.delivery)==(expected-timedelta(minutes=warning),NOW,expected)
        cutoff_clock[0]=NOW-timedelta(microseconds=1)
        assert dispatch_cutoff.projected_state(job.delivery)["state"]=="WARNING"
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==0
        cutoff_clock[0]=NOW
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==1
    cutoff_clock[0]=NOW+timedelta(minutes=1)
    with sessions() as db:
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==0
        assert db.get(DeliveryJob,job_id).status=="CANCELLED"
        assert db.get(Order,order_id).payment.status=="CANCELLED"
        assert db.get(ProductVariant,1).stock_quantity==10
        assert db.scalar(select(func.count(DeliveryEvent.id)).where(DeliveryEvent.event_type==dispatch_cutoff.REASON))==1


def test_skip_recovery_legacy_missing_and_accepted(sessions,monkeypatch):
    with sessions() as db:
        legacy, _=seed_order(db)
        db.get(Order,legacy).created_at=NOW-timedelta(days=4)
        db.commit()
        seed_order(db,minutes=None)
        _,(accepted,)=seed_order(db,offers=True)
        job=db.get(DeliveryJob,accepted)
        job.accepted_at=NOW-timedelta(minutes=1)
        db.commit()
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==0
        seed_order(db)
        monkeypatch.setattr(settings,"recovery_mode",True)
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==0
        assert db.scalar(select(func.count(DeliveryEvent.id)).where(DeliveryEvent.event_type==dispatch_cutoff.REASON))==0


def test_payos_paid_and_cod_cash_hold_reservations(sessions):
    with sessions() as db:
        _,(payos_job,)=seed_order(db,"PAYOS",offers=True)
        _,(cod_job,)=seed_order(db)
        job=db.get(DeliveryJob,cod_job)
        db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id,
                             event_type="COD_DRIVER_ADVANCE", to_status=job.status,
                             metadata_json={"outcome":"COLLECTED","amount":"90"}))
        db.commit()
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==2
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==0
        states=[dispatch_cutoff.projected_state(db.get(DeliveryJob,id).delivery) for id in (payos_job,cod_job)]
        assert [state["reason"] for state in states]==["PAYOS_REFUND","COD_REVIEW"]
        assert db.get(DeliveryJob,payos_job).driver_id is None
        assert db.get(DriverProfile,1).status=="AVAILABLE"
        assert db.get(ProductVariant,1).stock_quantity==8
        requests=db.scalars(select(DeliveryEvent).where(DeliveryEvent.event_type=="INCIDENT_REQUEST").order_by(DeliveryEvent.id)).all()
        assert [request.metadata_json["kind"] for request in requests]==["CANCEL_REFUND","COD_ADVANCE"]
        assert all(request.actor_user_id is None for request in requests)
        assert db.scalar(select(func.count(WalletTransaction.id)))==0


@pytest.mark.parametrize("legacy", [False, True])
def test_paid_payos_with_open_refund_is_not_duplicated(sessions, legacy):
    with sessions() as db:
        order_id, (job_id,) = seed_order(db, "PAYOS")
        order = db.get(Order, order_id)
        if legacy:
            order.created_at = NOW - timedelta(days=4)
        db.add(FinancialCase(id="cutoff-existing-refund", parcel_id=order.seller_orders[0].id,
                             kind="REFUND", status="PENDING", request_key="existing",
                             submitted_by=4, reason_code="CANNOT_DELIVER", evidence_ref="fixture",
                             details={"amount": "100", "cancel_unfulfilled": True}))
        db.commit()

        assert dispatch_cutoff.stop_due_jobs(db, lambda _: None) == (0 if legacy else 1)
        assert dispatch_cutoff.stop_due_jobs(db, lambda _: None) == 0
        job = db.get(DeliveryJob, job_id)
        if legacy:
            assert job.status == "SEARCHING_DRIVER"
        else:
            assert dispatch_cutoff.projected_state(job.delivery)["reason"] == "REFUND_EXISTS"
        assert db.get(FinancialCase, "cutoff-existing-refund").status == "PENDING"
        assert db.scalar(select(func.count(FinancialCase.id))) == 1
        assert not any(event.event_type == "INCIDENT_REQUEST" for event in job.events)
        assert db.get(Order, order_id).payment.status == "PAID"
        assert db.get(ProductVariant, 1).stock_quantity == 8


def test_picked_up_and_flag_off_preserve_fulfillment(sessions, monkeypatch):
    with sessions() as db:
        _, (picked_up,) = seed_order(db, offers=True)
        pickup = db.get(DeliveryJob, picked_up)
        pickup.delivery.status = "PICKED_UP"
        pickup.picked_up_at = NOW - timedelta(minutes=1)
        db.commit()
        assert dispatch_cutoff.stop_due_jobs(db, lambda _: None) == 0
        assert db.get(DeliveryJob, picked_up).delivery.status == "PICKED_UP"

        _, (assigned,) = seed_order(db, offers=True)
        monkeypatch.setattr(settings, "commercial_no_driver_from", None)
        assert dispatch_cutoff.stop_due_jobs(db, lambda _: None) == 0
        job = db.get(DeliveryJob, assigned)
        assert dispatch_cutoff.projected_state(job.delivery) is None
        assert not dispatch_cutoff.dispatch_closed(job.delivery)
        driver = db.get(DriverProfile, 1)
        driver_service.accept_job(db, job, driver, 3)
        assert job.status == "DRIVER_TO_SHOP"


def test_admin_cannot_assign_at_cutoff(sessions, monkeypatch):
    monkeypatch.setattr(routes, "_road_distance_provider", lambda: None)
    with sessions() as db:
        _, (job_id,) = seed_order(db)
        assignment = routes.AdminAssignDriverIn(driver_id=1)
        for actor_id, status in ((2, 403), (4, 409)):
            with pytest.raises(HTTPException) as rejected:
                routes.admin_assign_driver(job_id, assignment, db.get(User, actor_id), db)
            assert rejected.value.status_code == status
            db.rollback()
        assert db.get(DeliveryJob, job_id).driver_id is None
        assert db.get(DeliveryJob, job_id).status == "SEARCHING_DRIVER"


def test_accepted_payos_does_not_acquire_payment_review_at_cutoff(sessions, monkeypatch):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            value = NOW.replace(tzinfo=timezone.utc)
            return value.astimezone(tz) if tz else NOW

    monkeypatch.setattr(payos_orders, "datetime", FixedDatetime)
    with sessions() as db:
        order_id, (job_id,) = seed_order(db, "PAYOS", offers=True)
        job = db.get(DeliveryJob, job_id)
        job.accepted_at = NOW - timedelta(minutes=5)
        job.status = "DRIVER_TO_SHOP"
        order = db.get(Order, order_id)
        assert not payos_orders.payment_view(db, order, None, can_create=True)["requires_review"]


def test_rejected_incident_does_not_hide_new_cutoff_work(sessions):
    with sessions() as db:
        _, (job_id,) = seed_order(db, "PAYOS")
        job = db.get(DeliveryJob, job_id)
        old_request = DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job_id,
                                    event_type="INCIDENT_REQUEST", to_status=job.status,
                                    metadata_json={"kind": "CANCEL_REFUND", "reason": "Fixture"})
        db.add(old_request)
        db.flush()
        db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job_id,
                             event_type="INCIDENT_REQUEST_REVIEWED", to_status=job.status,
                             metadata_json={"request_id": old_request.id, "decision": "REJECTED"}))
        db.commit()

        assert dispatch_cutoff.stop_due_jobs(db, lambda _: None) == 1
        assert dispatch_cutoff.stop_due_jobs(db, lambda _: None) == 0
        requests = [event for event in db.get(DeliveryJob, job_id).events if event.event_type == "INCIDENT_REQUEST"]
        assert len(requests) == 2
        assert requests[-1].metadata_json["reason"] == dispatch_cutoff.REASON


def test_refund_projection_requires_evidence_for_the_stopped_parcel(sessions):
    with sessions() as db:
        order_id, (job_id, _) = seed_order(db, "PAYOS", second=True)
        assert dispatch_cutoff.stop_due_jobs(db, lambda _: None) == 1
        job = db.get(DeliveryJob, job_id)
        parcel = job.delivery.seller_order
        order = db.get(Order, order_id)
        # A partial refund on the parent alone may refer to the other shop.
        order.payment.status = order.payment_status = "PARTIALLY_REFUNDED"
        parcel.status = "CANCELLED"
        assert dispatch_cutoff.projected_state(job.delivery)["state"] == "CANCELLED"
        parcel.status = "READY"
        routes._cancel_parcel(db, order, parcel, 4, "ADMIN_PREPAID_CANCELLED", refund_already_recorded=True)
        db.commit()
        job = db.get(DeliveryJob, job_id)
        assert job.status == "EXPIRED"
        assert dispatch_cutoff.projected_state(job.delivery)["state"] == "REFUNDED"


def test_wallet_multishop_refunds_and_releases_once(sessions,cutoff_clock):
    with sessions() as db:
        order_id,job_ids=seed_order(db,"WALLET",second=True)
        order=db.get(Order,order_id)
        voucher=Voucher(code="FIXTURECUTOFF", name="Fixture voucher", discount_type="FIXED",
                        discount_value=10, used_count=1)
        db.add(voucher)
        db.flush()
        order.voucher_code=voucher.code
        db.add(VoucherRedemption(voucher_id=voucher.id, customer_id=1, order_id=order_id, code=voucher.code, discount_amount=10))
        db.flush()
        postgres=db.get_bind().dialect.name=="postgresql"
        if postgres:
            db.execute(text("""
                INSERT INTO public.commercial_voucher_item_funding
                    (order_item_id,voucher_id,gross_vnd,discount_vnd,seller_vnd,platform_vnd,
                     commission_rate,platform_bps,terms)
                VALUES (:item,:voucher,95,5,0,5,5,10000,'{"refund_budget":"RETAIN"}')
            """),[{"item":item.id,"voucher":voucher.id} for item in order.items])
        db.commit()
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==1
        assert db.get(Order,order_id).payment.status=="PARTIALLY_REFUNDED"
        assert db.get(DeliveryJob,job_ids[1]).status=="SEARCHING_DRIVER"
        assert db.get(ProductVariant,1).stock_quantity==10
        assert db.get(ProductVariant,2).stock_quantity==8
        assert voucher.used_count==1
        if postgres:
            from app.services import commercial_vouchers
            with pytest.raises(HTTPException,match="ngân sách"):
                commercial_vouchers.validate_budget(db,voucher.id,Decimal(1),Decimal(10))
        cutoff_clock[0]+=timedelta(hours=1)
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==1
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==0
        assert db.get(Order,order_id).payment.status=="REFUNDED"
        assert voucher.used_count==0
        assert db.get(ProductVariant,2).stock_quantity==10
        refunds=db.scalars(select(WalletTransaction).where(WalletTransaction.tx_type=="REFUND")).all()
        assert sorted(row.amount for row in refunds)==[Decimal(100),Decimal(100)]
        if postgres:
            commercial_vouchers.validate_budget(db,voucher.id,Decimal(10),Decimal(10))
            assert db.scalar(text("SELECT sum(platform_vnd) FROM public.commercial_voucher_item_funding"))==10
            assert db.scalar(text("SELECT count(*) FROM public.commercial_voucher_funding_refunds"))==0


def test_driver_accept_after_cutoff_and_infeasible_route(sessions,cutoff_clock):
    with sessions() as db:
        _,(job_id,)=seed_order(db,offers=True)
        job=db.get(DeliveryJob,job_id)
        with pytest.raises(HTTPException,match="hạn dừng"):
            routes.driver_accept_job(job_id,db.get(User,3),db)
        db.rollback()
        cutoff_clock[0]=NOW-timedelta(minutes=1)
        job.route_eta_minutes=30
        db.commit()
        with pytest.raises(driver_service.DriverWorkflowError,match="không còn đủ"):
            driver_service.accept_job(db,job,db.get(DriverProfile,1),3)
        assert job.status=="DRIVER_ASSIGNED"


def test_late_payos_receipt_review_without_fulfillment(sessions,monkeypatch):
    with sessions() as db:
        order_id,(job_id,)=seed_order(db,"PAYOS")
        order=db.get(Order,order_id)
        order.status,order.payment_status,order.payment.status="PENDING_PAYMENT","PENDING","PENDING"
        order.seller_orders[0].status="PENDING"
        order.requested_time_slot="18:00-19:00"
        job=db.get(DeliveryJob,job_id)
        # Before payment the pilot stores a delivery with no job. The cutoff adds history.
        for event in job.events:
            db.delete(event)
        db.delete(job)
        db.commit()
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==1
        order=db.get(Order,order_id)
        seen={}
        def record(db,attempt,transaction,disposition):
            if transaction in seen:
                return False
            seen[transaction]=disposition
            return True
        postgres=db.get_bind().dialect.name=="postgresql"
        expires=datetime.now(timezone.utc)+timedelta(days=20)
        attempt={"status":"PENDING","expires_at":expires,"amount_vnd":100,"id":uuid4()}
        if postgres:
            db.execute(text("""
                INSERT INTO public.external_payment_attempts
                    (id,order_id,provider,amount_vnd,status,reference,idempotency_key,provider_request_id,expires_at)
                VALUES (:id,:order,'PAYOS',100,'PENDING','1000000000000','cutoff-fixture','cutoff-provider',:expiry)
            """),{"id":attempt["id"],"order":order_id,"expiry":expires})
            attempt=payos_orders.payos_attempt(db,order_id)
            assert attempt is not None
        else:
            monkeypatch.setattr(payos_orders,"record_payos_receipt",record)
        observation=PaymentObservation(PaymentStatus.PAID,"fixture-transaction")
        for _ in range(2):
            payos_orders.apply_observation(db,order,attempt,observation)
        if postgres:
            assert db.execute(text("SELECT disposition,amount_vnd FROM public.external_payment_receipts")).all()==[("REVIEW",100)]
            assert db.scalar(select(func.count(WalletTransaction.id)))==0
        else:
            assert list(seen.values())==["REVIEW"]
        assert order.payment.status=="PENDING"
        assert order.seller_orders[0].delivery.job.status=="EXPIRED"
        assert db.get(ProductVariant,1).stock_quantity==8


def test_postgres_workers_and_accept_lock_parent_before_job(sessions,cutoff_clock):
    if sessions.kw["bind"].dialect.name != "postgresql":
        pytest.skip("requires a disposable PostgreSQL target")
    with sessions() as db:
        _,(job_id,)=seed_order(db,offers=True)
        wallet_order,_=seed_order(db,"WALLET")
    barrier=Barrier(2)
    def run_worker():
        with sessions() as db:
            barrier.wait(timeout=5)
            return dispatch_cutoff.stop_due_jobs(db,lambda _: None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:run_worker(),range(2)))
    assert sum(results)==2
    with sessions() as db:
        assert db.get(DeliveryJob,job_id).status=="CANCELLED"
        assert db.get(Order,wallet_order).payment.status=="REFUNDED"
        assert db.scalar(select(func.count(WalletTransaction.id)).where(WalletTransaction.tx_type=="REFUND"))==1

    with sessions() as handler:
        _,(second_job,)=seed_order(handler,offers=True)
        dispatch_cutoff.lock_order_for_job(handler,second_job)
        cutoff_clock[0]=NOW-timedelta(minutes=1)
        job=handler.scalar(select(DeliveryJob).where(DeliveryJob.id==second_job).with_for_update())
        driver_service.accept_job(handler,job,handler.get(DriverProfile,1),3)
        cutoff_clock[0]=NOW
        with ThreadPoolExecutor(max_workers=1) as pool:
            def compete():
                with sessions() as worker:
                    return dispatch_cutoff.stop_due_jobs(worker,lambda _: None)
            assert pool.submit(compete).result(timeout=5)==0
        handler.commit()
        assert job.status=="DRIVER_TO_SHOP"


def test_postgres_cancellation_releases_existing_loyalty_hold(sessions):
    if sessions.kw["bind"].dialect.name != "postgresql":
        pytest.skip("requires a disposable PostgreSQL target")
    from types import SimpleNamespace
    from app.services import commercial_loyalty, loyalty_checkout

    with sessions() as db:
        order_id,(job_id,)=seed_order(db)
        order=db.get(Order,order_id)
        terms={"earn_vnd":10000,"earn_points":1,"expiry_days":365}
        policy_id=db.scalar(text("""
            INSERT INTO public.crm_policy_versions(policy_type,version,status,policy_json,created_by,approved_by,approved_at)
            VALUES ('LOYALTY',1,'APPROVED',CAST(:terms AS jsonb),4,4,now()) RETURNING id
        """),{"terms":'{"earn_vnd":10000,"earn_points":1,"expiry_days":365}'})
        policy=SimpleNamespace(id=policy_id,policy_json=terms)
        commercial_loyalty.snapshot_order(db,order,policy)
        ledger=commercial_loyalty.Ledger(db,1)
        ledger.append(order,policy_id,"EARN","fixture-award",10,expires_at=ledger.account.now+timedelta(days=7))
        plan=SimpleNamespace(parcel_points={1:2},item_vnd={order.items[0].id:2})
        redemption=SimpleNamespace(points=2,discount=2,rate=1,policy=policy,plan=plan)
        loyalty_checkout.reserve(db, order, redemption, {1:order.seller_orders[0]},
                                 {order.items[0].id:order.items[0]}, capture=False)
        db.commit()
        assert commercial_loyalty.Ledger(db,1).account.available==8
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==1
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==0
        assert db.get(DeliveryJob,job_id).status=="CANCELLED"
        ledger=commercial_loyalty.Ledger(db,1)
        assert ledger.account.available==10
        assert [row["entry_type"] for row in ledger.rows]==["EARN","HOLD","RELEASE"]

def test_route_computation_started_before_cutoff_cannot_assign_afterward(sessions,cutoff_clock,monkeypatch):
    with sessions() as db:
        _,(job_id,)=seed_order(db)
        job=db.get(DeliveryJob,job_id)
        cutoff_clock[0]=NOW-timedelta(seconds=1)

        def slow_route(*_):
            cutoff_clock[0]=NOW
            return {job_id: 8}

        monkeypatch.setattr(driver_service,"plan_standard_route",slow_route)
        assert not driver_service._assign_locked_driver(db,job,db.get(DriverProfile,1),4)
        assert job.driver_id is None and job.status=="SEARCHING_DRIVER"
        db.rollback()


def test_job_without_new_checkout_marker_never_cut_off(sessions):
    with sessions() as db:
        _,(job_id,)=seed_order(db)
        job=db.get(DeliveryJob,job_id)
        for event in job.events:
            event.metadata_json={}
        db.commit()
        assert dispatch_cutoff.projected_state(job.delivery) is None
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==0
        assert job.status=="SEARCHING_DRIVER"

@pytest.mark.parametrize("timeout", [False, True])
def test_rejected_or_timed_out_offer_reaches_cutoff(sessions,cutoff_clock,timeout):
    with sessions() as db:
        _,(job_id,)=seed_order(db,offers=True)
        cutoff_clock[0]=NOW-timedelta(minutes=1)
        job=db.get(DeliveryJob,job_id)
        if timeout:
            job.assigned_at=NOW-timedelta(hours=1)
            db.flush()
            driver_service.reassign_timed_out_jobs(db)
        else:
            driver_service.reject_job(db,job,db.get(DriverProfile,1),3)
        db.commit()
        assert job.status=="SEARCHING_DRIVER" and job.driver_id is None
        cutoff_clock[0]=NOW
        assert dispatch_cutoff.stop_due_jobs(db,lambda _: None)==1
        assert job.status=="CANCELLED"
