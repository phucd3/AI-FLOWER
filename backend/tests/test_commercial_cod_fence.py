"""Prospective COD fence on the verified disposable PostgreSQL fixture only."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app import commercial_cod
from app.api import routes
from app.config import settings
from app.models import DeliveryEvent, DeliveryJob, DriverProfile, FinancialCase, Order, Payment, User, Wallet
from app.services import driver_service, financial_reconciliation, inventory_service, seller_finance_service, wallet_service
from test_dispatch_cutoff import cutoff_clock, pg_template, seed_order, sessions  # noqa: F401


@pytest.fixture
def cohort(sessions, monkeypatch):
    if sessions.kw['bind'].dialect.name != 'postgresql':
        pytest.skip('COD cohort acceptance requires verified disposable PostgreSQL')
    start = datetime.now(timezone.utc) - timedelta(minutes=1)
    with sessions() as db:
        db.execute(text("CREATE TABLE commercial_order_origin (order_id integer PRIMARY KEY REFERENCES orders(id), data_mode text NOT NULL, source text NOT NULL, money_version smallint)"))
        for table in ('orders','seller_orders','deliveries','delivery_jobs'):
            db.execute(text("SELECT setval(pg_get_serial_sequence(:table,'id'),3,true)"), {'table':table})
        db.commit()
        legacy = []
        for method in ('COD','COD','PAYOS'):
            order_id, (job_id,) = seed_order(db, method, offers=True, minutes=120)
            legacy.append((order_id,job_id))
            db.execute(text("INSERT INTO commercial_order_origin VALUES (:id,'TEST','TEST',NULL)"), {'id':order_id})
            db.commit()
        order_id, (job_id,) = seed_order(db, 'COD', offers=True, minutes=120)
        db.get(Order, order_id).created_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.add(Wallet(user_id=1, balance=97600))
        db.execute(text("INSERT INTO commercial_order_origin VALUES (:id,'TEST','TEST',1)"), {'id':order_id})
        db.commit()
    for key,value in {'commercial_operational_guard_enabled':True,'commercial_cod_checkout_enabled':True,
                      'commercial_cod_new_orders_from':start,'commercial_cod_after_order_id':6,
                      'commercial_checkout_enabled':True,'commercial_public_checkout_enabled':True,
                      'seller_finance_enabled':True,'financial_reconciliation_enabled':True,
                      'financial_admin_user_ids':{4}}.items():
        monkeypatch.setattr(settings,key,value)
    return sessions,legacy,(order_id,job_id)


def digest(db):
    tables = ('orders','payments','seller_orders','deliveries','delivery_jobs','delivery_events','wallets')
    rows = {}
    for table in tables:
        # Isolated fixture: only IDs 4-6 are protected; a new successful job may change ID7.
        field = {'orders':'id','payments':'order_id','seller_orders':'order_id','deliveries':'seller_order_id','delivery_jobs':'delivery_id','delivery_events':'delivery_job_id'}.get(table)
        condition = f' WHERE {field} BETWEEN 4 AND 6' if field else ''
        rows[table] = db.execute(text(f'SELECT to_jsonb(t)::text FROM {table} t{condition} ORDER BY id')).scalars().all()
    return hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()


def test_new_cohort_has_real_provenance_and_legacy_is_ineligible(cohort):
    factory,legacy,new = cohort
    with factory() as db:
        assert [order_id for order_id,_ in legacy] == [4,5,6]
        assert all(not commercial_cod.order_allowed(db,order_id) for order_id,_ in legacy)
        assert commercial_cod.order_allowed(db,new[0])


@pytest.mark.parametrize('action',['accept','transition','cancel','reserve-release','cod-review','settlement','refund','wallet'])
def test_every_legacy_mutator_refuses_and_preserves_history(cohort,action):
    factory,legacy,new = cohort
    with factory() as db:
        before = digest(db)
        order = db.get(Order,6);job = db.get(DeliveryJob,6)
        with pytest.raises(HTTPException) as refused:
            if action=='accept':driver_service.accept_job(db,job,db.get(DriverProfile,1),3)
            elif action=='transition':driver_service.record_transition(db,job,'DRIVER_ACCEPTED',4)
            elif action=='cancel':routes._cancel_locked_order(db,order,1)
            elif action=='reserve-release':inventory_service.release_order_reservations(db,order)
            elif action=='cod-review':commercial_cod.require_resource(db,'parcel',6)
            elif action=='settlement':seller_finance_service.reconcile_parcel(db,6,4,'DIRECT','SYNTHETIC',Decimal(10),Decimal(100))
            elif action=='refund':financial_reconciliation.submit_case(db,6,'REFUND',4,'key','TEST','SYNTHETIC',{})
            else:wallet_service.pay_with_wallet(db,1,Decimal(100),new[0])
        assert refused.value.status_code in (403,409)
        db.rollback()
        assert digest(db)==before


def test_new_cod_acceptance_does_not_spend_the_existing_customer_wallet(cohort):
    factory,legacy,new = cohort
    with factory() as db:
        before=digest(db)
        routes.driver_accept_job(new[1],db.get(User,3),db)
        assert db.get(DeliveryJob,new[1]).status=='DRIVER_TO_SHOP'
        assert digest(db)==before
        assert db.scalar(select(Wallet.balance).where(Wallet.user_id==1))==97600


@pytest.mark.parametrize('bad',['date','floor','missing-origin','method','future'])
def test_missing_or_corrupt_cohort_fails_closed(cohort,bad,monkeypatch):
    factory,legacy,new=cohort
    with factory() as db:
        if bad=='floor':monkeypatch.setattr(settings,'commercial_cod_after_order_id',new[0])
        elif bad=='date':monkeypatch.setattr(settings,'commercial_cod_new_orders_from',datetime.now(timezone.utc)+timedelta(days=1))
        elif bad=='missing-origin':db.execute(text('DELETE FROM commercial_order_origin WHERE order_id=:id'),{'id':new[0]})
        elif bad=='method':db.execute(text("UPDATE payments SET method='WALLET' WHERE order_id=:id"),{'id':new[0]})
        else:db.execute(text("UPDATE orders SET created_at=timezone('UTC',now())+interval '1 day' WHERE id=:id"),{'id':new[0]})
        assert not commercial_cod.order_allowed(db,new[0])
        db.rollback()


def test_orm_cannot_rewrite_scope_identity_or_legacy_state(cohort):
    factory,legacy,new=cohort
    with factory() as db:
        row=db.get(Order,new[0]);row.created_at-=timedelta(days=1)
        with pytest.raises(HTTPException):db.commit()
        db.rollback()
        row=db.get(Order,6);row.status='CANCELLED'
        with pytest.raises(HTTPException):db.commit()
        db.rollback()
        row=db.scalar(select(Payment).where(Payment.order_id==new[0]));row.method='WALLET'
        with pytest.raises(HTTPException):db.commit()
        db.rollback()


@pytest.mark.parametrize('model', ['parcel','item','delivery','job','event'])
def test_existing_rows_cannot_move_from_legacy_to_new_cohort(cohort, model):
    from app.models import Delivery, OrderItem, SellerOrder
    factory,legacy,new=cohort
    with factory() as db:
        before=digest(db)
        if model=='parcel':
            row=db.get(SellerOrder,4);row.order_id=new[0]
        elif model=='item':
            row=db.scalar(select(OrderItem).where(OrderItem.order_id==4));row.order=db.get(Order,new[0])
        elif model=='delivery':
            row=db.get(Delivery,4);row.seller_order_id=7
        elif model=='job':
            row=db.get(DeliveryJob,4);row.delivery_id=7
        else:
            row=db.scalar(select(DeliveryEvent).where(DeliveryEvent.delivery_job_id==4));row.delivery_job_id=7
        with pytest.raises(HTTPException):db.commit()
        db.rollback()
        assert digest(db)==before


@pytest.mark.parametrize('outcome', ['commit','rollback'])
def test_checkout_authorization_is_not_reusable_after_transaction(cohort, outcome):
    factory,legacy,new=cohort
    with factory() as db:
        def candidate():
            return Order(customer_id=1,total_amount=100,subtotal=90,delivery_fee=10,
                         created_at=datetime.now(timezone.utc).replace(tzinfo=None),
                         requested_delivery_date=datetime.now(timezone.utc).date(),shipping_address='TEST',
                         recipient_name='Synthetic buyer',recipient_phone='0900000001')
        row=candidate();db.info['cod_checkout_pending_order']=row;db.add(row);db.flush()
        db.info.pop('cod_checkout_pending_order',None)
        db.info['cod_creating_orders']={row.id}
        db.execute(text("INSERT INTO commercial_order_origin VALUES (:id,'TEST','TEST',1)"),{'id':row.id})
        db.add(Payment(order_id=row.id,method='COD',amount=100,status='PENDING'))
        getattr(db,outcome)()
        assert 'cod_checkout_pending_order' not in db.info and 'cod_creating_orders' not in db.info
        db.add(candidate())
        with pytest.raises(HTTPException):db.flush()
        db.rollback()


@pytest.mark.parametrize('name', ['attempt','link','observation','funding-change','funding-receipt'])
def test_core_sql_provider_writers_are_independently_closed(cohort, name):
    from app.services import payment_attempts, wallet_funding
    from uuid import uuid4
    factory,legacy,new=cohort
    with factory() as db:
        before=digest(db)
        with pytest.raises(HTTPException) as stopped:
            if name=='attempt':payment_attempts.create_payos_attempt(db,attempt_id=uuid4(),order_id=6,amount=292000,expires_at=datetime.now(timezone.utc))
            elif name=='link':payment_attempts.bind_payos_link(db,{},'SYNTHETIC-NONPAYABLE')
            elif name=='observation':payment_attempts.record_observation(db,uuid4(),None)
            elif name=='funding-change':wallet_funding._change(db,{},status='PAID')
            else:wallet_funding.record_receipt(db,{},'SYNTHETIC-NOT-BANK',100,'APPLIED')
        assert stopped.value.status_code==403
        db.rollback()
        assert digest(db)==before


@pytest.mark.parametrize('amount,outcome',[('40','COLLECTED'),('0','NOT_COLLECTED')])
def test_direct_settlement_rejects_approved_partial_seller_receipt(cohort,amount,outcome):
    from app.models import SellerSettlement, SellerObligationEntry
    from app.services import cod_service as cod
    factory,legacy,new=cohort
    with factory() as db:
        order=db.get(Order,new[0]);job=db.get(DeliveryJob,new[1]);parcel=job.delivery.seller_order
        order.status=parcel.status=job.delivery.status=job.status='DELIVERED'
        job.delivered_at=datetime.now(timezone.utc).replace(tzinfo=None)
        order.payment_status=order.payment.status='PAID'
        order.payment.paid_at=job.delivered_at;order.payment.transaction_code='SYNTHETIC-CASH'
        parcel.seller_payout=Decimal(90);parcel.commission_amount=Decimal(0)
        for kind,value,result in [(cod.DRIVER_ADVANCE,'90','COLLECTED'),(cod.SELLER_RECEIPT,amount,outcome)]:
            report=DeliveryEvent(delivery_id=job.delivery_id,delivery_job_id=job.id,event_type=kind,to_status=job.status,
                                 metadata_json={'amount':value,'outcome':result,'seller_order_id':parcel.id})
            db.add(report);db.flush()
            db.add(DeliveryEvent(delivery_id=job.delivery_id,delivery_job_id=job.id,event_type=cod.REVIEW,to_status=job.status,
                                metadata_json={'report_event_id':report.id,'approved':True}))
        db.commit()
        before=digest(db)
        with pytest.raises(HTTPException) as denied:
            seller_finance_service.reconcile_parcel(db,parcel.id,4,'DIRECT','SYNTHETIC',Decimal(10),Decimal(100))
        assert denied.value.status_code==409
        assert 'chứng từ ứng tiền' in denied.value.detail
        db.rollback()
        assert db.get(SellerSettlement,parcel.id) is None
        assert not db.scalar(select(SellerObligationEntry.id).where(SellerObligationEntry.parcel_id==parcel.id))
        assert digest(db)==before
