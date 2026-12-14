"""Owner-scoped capacity revisions and reservation preservation on TEST."""
from uuid import uuid4
from datetime import timedelta
from fastapi import Response
from fastapi import HTTPException
import pytest
from sqlalchemy import select,func,text
from app.api import inventory_calendar as api
from app.models import User,ProductVariant,AvailabilityCalendar
from app.admin_operations_models import AdminOperationAudit
from app.services import inventory_service as stock
from test_marketplace_sale_dates import dated,catalog,DAY

@pytest.fixture
def calendar(dated,monkeypatch):
    client,sessions,engine,chosen=dated
    client.app.include_router(api.router)
    monkeypatch.setattr(api,'business_date',lambda:DAY)
    return client,sessions,engine,chosen

def body(revision,**patch):
    return dict(capacity=3,is_closed=False,expected_revision=revision,reason='Shop cấu hình công suất TEST',idempotency_key=uuid4().hex)|patch

def path(day=DAY):return f'/seller/variants/1/availability/{day.isoformat()}'

def test_real_capacity_api_replay_conflict_and_append_only_history(calendar):
    client,sessions,_,_=calendar
    initial=client.get(path()).json();assert initial['exists'] is False
    payload=body(initial['revision'])
    saved=client.put(path(),json=payload);assert saved.status_code==200,saved.text
    assert saved.json()['capacity']==3 and saved.json()['reserved_quantity']==0
    assert client.put(path(),json=payload).json()==saved.json()
    assert client.put(path(),json={**payload,'capacity':4}).status_code==409
    with sessions() as db:
        audit=db.scalars(select(AdminOperationAudit)).all()
        assert len(audit)==1 and audit[0].actor_id==3 and audit[0].target_user_id==3
        assert audit[0].before_json['exists'] is False
        assert audit[0].after_json['calendar']['capacity']==3
        assert db.scalar(select(func.count()).select_from(AvailabilityCalendar))==1


def test_reserved_capacity_cannot_be_reduced_closed_or_overwritten_from_stale_form(calendar):
    client,sessions,_,_=calendar
    initial=client.get(path()).json()
    saved=client.put(path(),json=body(initial['revision'])).json()
    with sessions.begin() as db:db.scalar(select(AvailabilityCalendar)).reserved_quantity=2
    assert client.put(path(),json=body(saved['revision'],capacity=1)).status_code==409
    current=client.get(path()).json()
    for patch in [dict(capacity=1),dict(capacity=3,is_closed=True)]:
        assert client.put(path(),json=body(current['revision'],**patch)).status_code==409
    stopped=client.put(path(),json=body(current['revision'],capacity=2))
    assert stopped.status_code==200 and stopped.json()['reserved_quantity']==2
    with sessions() as db:
        with pytest.raises(stock.InventoryReservationError):stock.reserve_variant_capacity(db,1,DAY,1)
        db.rollback()

@pytest.mark.parametrize('capacity',[True,1.2,-1,2147483648])
def test_capacity_strict_boundaries_and_unknown_fields(calendar,capacity):
    client,_,_,_=calendar
    revision=client.get(path()).json()['revision']
    assert client.put(path(),json=body(revision,capacity=capacity)).status_code==422
    assert client.put(path(),json=body(revision,role='ADMIN')).status_code==422


def test_capacity_ownership_past_day_and_guard(calendar,monkeypatch):
    client,sessions,_,chosen=calendar
    original=client.get(path()).json()
    chosen[0]=2
    assert client.get(path()).status_code==403
    assert client.put(path(),json=body(original['revision'])).status_code==403
    chosen[0]=3
    assert client.get('/seller/variants/999999/availability/'+str(DAY)).status_code==404
    past=DAY-timedelta(days=1)
    old=client.get(path(past)).json()
    assert client.put(path(past),json=body(old['revision'])).status_code==422
    from app.config import settings
    monkeypatch.setattr(settings,'commercial_operational_guard_enabled',True)
    assert client.get(path()).status_code==200
    assert client.put(path(),json=body(original['revision'])).status_code==403
    with sessions() as db:assert not db.scalars(select(AvailabilityCalendar)).all()


def test_saved_calendar_makes_made_to_order_eligible_without_physical_stock(calendar):
    client,sessions,_,_=calendar
    with sessions.begin() as db:
        v=db.get(ProductVariant,1);v.availability_type='MADE_TO_ORDER';v.stock_quantity=0
    with sessions() as db:
        from app.api import routes
        assert routes.availability_for_variant(db.get(ProductVariant,1),DAY,db,strict=True)[3]=='calendar_missing'
    initial=client.get(path()).json()
    assert client.put(path(),json=body(initial['revision'])).status_code==200
    with sessions() as db:
        assert routes.availability_for_variant(db.get(ProductVariant,1),DAY,db,quantity=3,strict=True)[0]
        assert not routes.availability_for_variant(db.get(ProductVariant,1),DAY,db,quantity=4,strict=True)[0]


def test_actual_calendar_sql_runtime_audit_ownership_and_uniqueness(calendar):
    client,sessions,engine,_=calendar
    if engine.dialect.name!='postgresql':pytest.skip('Real constraints and runtime ACL need isolated PostgreSQL')
    from test_marketplace_postgres_migrations import script
    with sessions.begin() as db:
        db.execute(text("DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='flower_commercial_api') THEN CREATE ROLE flower_commercial_api; END IF; END $$"))
        script(db,'20261215_marketplace_admin.up.sql')
        script(db,'20261215_inventory_calendar.up.sql');script(db,'20261215_inventory_calendar.up.sql')
        db.execute(text('GRANT SELECT ON users,sellers,shops,products,product_variants,availability_calendar TO flower_commercial_api'))
        db.execute(text('GRANT UPDATE(full_name) ON users TO flower_commercial_api'))
        db.execute(text('GRANT UPDATE(name) ON product_variants TO flower_commercial_api'))
        db.execute(text('GRANT UPDATE(name) ON shops TO flower_commercial_api'))
        db.execute(text('GRANT INSERT,UPDATE ON availability_calendar TO flower_commercial_api'))
        db.execute(text('GRANT USAGE,SELECT ON SEQUENCE availability_calendar_id_seq TO flower_commercial_api'))
    with sessions() as db:
        admin= db.get(User,3)
        initial=api.read(1,DAY,Response(),admin,db)
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        result=api.save(1,DAY,api.CalendarIn(**body(initial['revision'])),admin,db)
        assert result['capacity']==3
    with sessions() as db:
        with pytest.raises(Exception,match='Active SKU owner'):
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.execute(text("INSERT INTO admin_operation_audits(actor_id,target_user_id,action,subject_type,subject_id,reason,idempotency_key,payload_fingerprint,before_json,after_json) VALUES(2,2,'CAPACITY_UPDATE','VARIANT_DAY','1:2026-12-15','TEST forbidden actor',:key,:hash,'{}','{}')"),{'key':uuid4().hex,'hash':'a'*64})
        db.rollback()
        with pytest.raises(Exception):
            db.execute(text("INSERT INTO availability_calendar(variant_id,available_date,capacity,reserved_quantity,is_closed) VALUES(1,:day,3,0,false)"),{'day':DAY})
        db.rollback()
        with pytest.raises(Exception,match='keep additive schema'):
            script(db,'20261215_inventory_calendar.down.sql')
        db.rollback()
        assert db.scalar(select(func.count()).select_from(AdminOperationAudit))==1


def test_pg_calendar_waits_for_checkout_and_rejects_stale_reservation_revision(calendar):
    client,sessions,engine,_=calendar
    if engine.dialect.name!='postgresql':pytest.skip('Actual transaction race needs isolated PostgreSQL')
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    from app.models import Shop
    with sessions.begin() as db:db.add(AvailabilityCalendar(variant_id=1,available_date=DAY,capacity=3,reserved_quantity=0,is_closed=False))
    initial=client.get(path()).json();payload=body(initial['revision'],capacity=1)
    reached=Event()
    def before(_c,_cu,statement,_p,_ctx,_many):
        if 'FROM shops' in statement and 'FOR UPDATE OF shops' in statement:reached.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions.begin() as checkout:
            checkout.scalar(select(Shop).where(Shop.id==1).with_for_update())
            checkout.scalar(select(ProductVariant).where(ProductVariant.id==1).with_for_update())
            stock.reserve_variant_capacity(checkout,1,DAY,2)
            event.listen(engine,'before_cursor_execute',before)
            try:
                future=pool.submit(lambda:client.put(path(),json=payload))
                assert reached.wait(5) and not future.done()
            finally:event.remove(engine,'before_cursor_execute',before)
        assert future.result(timeout=5).status_code==409
    with sessions() as db:
        row=db.scalar(select(AvailabilityCalendar));assert row.capacity==3 and row.reserved_quantity==2
        assert db.scalar(select(func.count()).select_from(AdminOperationAudit))==0


def test_pg_admin_lock_and_calendar_commit_do_not_deadlock_and_stale_actor_is_revoked(calendar):
    _,sessions,engine,_=calendar
    if engine.dialect.name!='postgresql':pytest.skip('Actual account/calendar lock race needs isolated PostgreSQL')
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    from app.api.admin_accounts import ActionIn
    from app.services import admin_accounts_service as accounts
    reached=Event()
    def before(_c,_cu,statement,params,_ctx,_many):
        if 'FROM users' in statement and 'FOR NO KEY UPDATE' in statement and 3 in params.values():reached.set()
    def lock_seller():
        with sessions() as db:
            seller=db.get(User,3)
            return accounts.account_action(db,db.get(User,1),3,ActionIn(action='LOCK',reason='Khóa sau cấu hình công suất TEST',
                idempotency_key=uuid4().hex,expected_revision=accounts.account_view(seller)['revision']))
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions() as change:
            actor=change.get(User,3)
            old_identity=dict(id=actor.id,role=actor.role,status=actor.status,session_version=actor.session_version)
            api.owned(change,actor,1,lock=True)
            initial=api.read(1,DAY,Response(),actor,change)
            event.listen(engine,'before_cursor_execute',before)
            try:
                future=pool.submit(lock_seller)
                assert reached.wait(5) and not future.done()
                api.save(1,DAY,api.CalendarIn(**body(initial['revision'])),actor,change)
            finally:event.remove(engine,'before_cursor_execute',before)
        assert future.result(timeout=5)['status']=='LOCKED'
    from types import SimpleNamespace
    with sessions() as db:
        assert db.scalar(select(AvailabilityCalendar)).capacity==3
        assert db.scalar(select(func.count()).select_from(AdminOperationAudit))==2
        with pytest.raises(HTTPException) as denied:
            api.save(1,DAY,api.CalendarIn(**body(initial['revision'])),SimpleNamespace(**old_identity),db)
        assert denied.value.status_code==401
        db.rollback()


@pytest.mark.parametrize('variant_id',['0','-1','2147483648','99999999999999999999999999999'])
def test_capacity_path_bounds_reject_before_database_integer_cast(calendar,variant_id):
    client,_,_,_=calendar
    assert client.get(f'/seller/variants/{variant_id}/availability/{DAY}').status_code==422


def test_capacity_reason_rejects_nul_and_hidden_controls(calendar):
    client,_,_,_=calendar
    revision=client.get(path()).json()['revision']
    for reason in ['Lý do TEST\x00','Lý do TEST\u200b']:
        assert client.put(path(),json=body(revision,reason=reason)).status_code==422


def test_old_untyped_calendar_never_claims_new_mto_production_capacity(calendar):
    client,sessions,_,_=calendar
    from app.api import routes
    with sessions.begin() as db:
        db.get(ProductVariant,1).availability_type='MADE_TO_ORDER'
        db.add(AvailabilityCalendar(variant_id=1,available_date=DAY,capacity=5,reserved_quantity=0,is_closed=False))
    with sessions() as db:
        assert not routes.availability_for_variant(db.get(ProductVariant,1),DAY,db,strict=True)[0]
        with pytest.raises(stock.InventoryReservationError):stock.reserve_variant_capacity(db,1,DAY,1)
        db.rollback()
    old=client.get(path()).json();assert old['sale_mode'] is None
    saved=client.put(path(),json=body(old['revision'],capacity=5))
    assert saved.status_code==200 and saved.json()['sale_mode']=='MADE_TO_ORDER'
    with sessions() as db:
        assert routes.availability_for_variant(db.get(ProductVariant,1),DAY,db,strict=True)[0]
        assert db.scalar(select(AvailabilityCalendar)).reserved_quantity==0


def test_cannot_rebind_reserved_calendar_to_another_sale_mode(calendar):
    client,sessions,_,_=calendar
    with sessions.begin() as db:
        db.get(ProductVariant,1).availability_type='MADE_TO_ORDER'
        db.add(AvailabilityCalendar(variant_id=1,available_date=DAY,sale_mode='IN_STOCK',capacity=5,reserved_quantity=1,is_closed=False))
    old=client.get(path()).json()
    assert client.put(path(),json=body(old['revision'],capacity=5)).status_code==409
    with sessions() as db:
        row=db.scalar(select(AvailabilityCalendar));assert row.sale_mode=='IN_STOCK' and row.reserved_quantity==1


def test_stale_form_cannot_confirm_a_different_current_sale_mode(calendar):
    client,sessions,_,_=calendar
    with sessions.begin() as db:db.get(ProductVariant,1).availability_type='MADE_TO_ORDER'
    opened=client.get(path()).json();assert opened['current_sale_mode']=='MADE_TO_ORDER'
    with sessions.begin() as db:db.get(ProductVariant,1).availability_type='PRE_ORDER'
    rejected=client.put(path(),json=body(opened['revision']))
    assert rejected.status_code==409
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(AvailabilityCalendar))==0
        assert db.scalar(select(func.count()).select_from(AdminOperationAudit))==0
    current=client.get(path()).json();assert current['current_sale_mode']=='PRE_ORDER'
    assert current['revision']!=opened['revision']
