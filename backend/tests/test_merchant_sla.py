"""Approved 60/60 policy boundaries, legacy exclusion and real Seller endpoint."""
from datetime import datetime,date,timedelta,timezone
from types import SimpleNamespace
import pytest
from sqlalchemy import select,text
from fastapi import HTTPException
from app.services import merchant_sla as sla
from app.api import routes
from app.models import SellerOrder, User
from test_catalog_verified_sales_search import catalog,sale

AT=datetime(2026,12,15,1)
def parcel():
    return SellerOrder(order_id=1,seller_id=1,shop_id=1,subtotal=1,status='CONFIRMED')
def delivery(kind='STANDARD'):
    return SimpleNamespace(delivery_type=kind,delivery_date=date(2026,12,15),time_slot='10:00-11:00')

def test_only_new_parcels_enroll_and_pending_payment_never_starts_deadline():
    old=parcel();sla.activate(old,delivery(),AT)
    assert old.confirmation_due_at is None and sla.projection(old,AT)['due_status']=='UNKNOWN'
    new=parcel();sla.enroll(new)
    assert sla.projection(new,AT)['due_status']=='AWAITING_PAYMENT'
    assert not sla.acknowledge(new,'CONFIRMED',AT,3)

@pytest.mark.parametrize('seconds,state',[(3599,'WITHIN_DEADLINE'),(3600,'WITHIN_DEADLINE'),(3601,'OVERDUE')])
@pytest.mark.parametrize('kind',['STANDARD','SCHEDULED'])
def test_confirmation_exact_boundary_and_utc(seconds,state,kind):
    p=parcel();sla.enroll(p);sla.activate(p,delivery(kind),AT.replace(tzinfo=timezone.utc))
    assert p.confirmation_due_at==AT+timedelta(hours=1)
    assert p.preparation_due_at==datetime(2026,12,15,2) # 10:00 ICT minus 60 minutes
    assert sla.projection(p,AT+timedelta(seconds=seconds))['due_status']==state
    assert p.seller_confirmed_at is None # automatic CONFIRMED is not an acknowledgement

def test_first_ack_ready_and_retry_preserve_snapshot():
    p=parcel();sla.enroll(p);sla.activate(p,delivery(),AT)
    assert sla.acknowledge(p,'CONFIRMED',AT+timedelta(minutes=2),3)
    assert sla.projection(p,AT)['deadline_kind']=='PREPARATION'
    assert not sla.acknowledge(p,'CONFIRMED',AT+timedelta(minutes=3),3)
    sla.activate(p,delivery(),AT+timedelta(days=1))
    assert p.confirmation_due_at==AT+timedelta(hours=1)
    assert sla.acknowledge(p,'READY',AT+timedelta(minutes=40),3)
    assert p.seller_confirmed_at==AT+timedelta(minutes=2) and p.seller_confirmed_by==3
    assert p.prepared_at==AT+timedelta(minutes=40)
    p.status='READY'
    assert sla.projection(p,AT+timedelta(days=1))['due_status']=='NOT_APPLICABLE'

@pytest.mark.parametrize('kind',['FAST','EXPRESS'])
def test_unapproved_express_preparation_policy_remains_unknown(kind):
    p=parcel();sla.enroll(p);sla.activate(p,delivery(kind),AT)
    sla.acknowledge(p,'PREPARING',AT,3)
    assert p.confirmation_due_at==AT+timedelta(hours=1)
    assert p.preparation_due_at is None and sla.projection(p,AT)['due_status']=='UNKNOWN'

def test_past_preparation_deadline_is_never_clamped_or_restarted():
    p=parcel();sla.enroll(p);sla.activate(p,delivery(),AT+timedelta(hours=2))
    sla.acknowledge(p,'PREPARING',AT+timedelta(hours=2),3)
    assert p.preparation_due_at==datetime(2026,12,15,2)
    assert sla.projection(p,AT+timedelta(hours=2))['due_status']=='OVERDUE'

def test_real_seller_same_status_ack_and_ownership(catalog,monkeypatch):
    _,sessions,_=catalog
    with sessions.begin() as db:
        order,_,parcels=sale(db);p,d,_,_=parcels[0]
        p.status=order.status='CONFIRMED';d.status='SCHEDULED'
        sla.enroll(p);sla.activate(p,delivery(),AT);pid=p.id
    monkeypatch.setattr(routes,'_legacy_utc_now',lambda:AT+timedelta(minutes=3))
    with sessions() as db:
        with pytest.raises(HTTPException):routes.update_seller_order(pid,'CONFIRMED',db.get(User,2),db)
        db.rollback()
        result=routes.update_seller_order(pid,'CONFIRMED',db.get(User,3),db)
        assert result['message']=='unchanged'
        assert db.get(SellerOrder,pid).seller_confirmed_at==AT+timedelta(minutes=3)
        routes.update_seller_order(pid,'CONFIRMED',db.get(User,3),db)
        assert db.get(SellerOrder,pid).seller_confirmed_at==AT+timedelta(minutes=3)

def test_real_additive_sla_sql_legacy_null_constraints_and_safe_rollback(catalog):
    _,sessions,engine=catalog
    if engine.dialect.name!='postgresql':pytest.skip('Actual migration/constraints require isolated PostgreSQL')
    from test_marketplace_postgres_migrations import script
    with sessions.begin() as db:
        _,_,parcels=sale(db);pid=parcels[0][0].id
        for col in ['operations_policy','operations_activated_at','confirmation_due_at','seller_confirmed_at','preparation_due_at','prepared_at','seller_confirmed_by','prepared_by']:
            db.execute(text('ALTER TABLE seller_orders DROP COLUMN '+col))
        script(db,'20261215_merchant_sla.up.sql');script(db,'20261215_merchant_sla.up.sql')
        p=db.get(SellerOrder,pid,populate_existing=True)
        assert p.operations_policy is None and p.confirmation_due_at is None
        sla.enroll(p);sla.activate(p,delivery(),AT)
    with sessions() as db:
        with pytest.raises(Exception,match='ck_merchant_sla_snapshot'):
            db.execute(text("UPDATE seller_orders SET confirmation_due_at=operations_activated_at+interval '1 minute' WHERE id=:id"),{'id':pid})
        db.rollback()
        with pytest.raises(Exception,match='keep the additive schema'):
            script(db,'20261215_merchant_sla.down.sql')
        db.rollback()
        assert db.get(SellerOrder,pid).confirmation_due_at==AT+timedelta(hours=1)
