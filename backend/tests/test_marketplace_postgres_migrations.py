"""Actual additive SQL, runtime ACL and one-use owner proof on disposable PG."""
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from app.models import CustomerAddress, RoutingLocationApproval, User
from app.admin_operations_models import AdminOperationAudit, OperationNotification
from app.services.location_proof_service import issue_location_proof, store_provider_approval
from app.services.routing_location_service import location_fingerprint, approval_revision
from test_catalog_verified_sales_search import catalog
from test_catalog_verified_sales_search import sale


def script(db, name):
    sql=(Path(__file__).resolve().parents[1]/'migrations'/name).read_text(encoding='utf-8')
    db.connection().exec_driver_sql('\n'.join(line for line in sql.splitlines() if line not in ('BEGIN;','COMMIT;')))


def test_additive_migration_keeps_admin_history_and_owner_proof_replays_fail_atomically(catalog):
    _, sessions, engine = catalog
    if engine.dialect.name != 'postgresql':
        pytest.skip('Requires independently verified disposable PostgreSQL; never counted PASS on SQLite')
    with sessions.begin() as db:
        db.execute(text("DO $$ BEGIN IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='flower_commercial_api') THEN CREATE ROLE flower_commercial_api; END IF; END $$"))
        # Reproduce the actual old schema, not a metadata-create-all approximation.
        db.execute(text('DROP TABLE operation_notifications'))
        db.execute(text('DROP TABLE admin_operation_audits'))
        db.execute(text('ALTER TABLE routing_location_approvals DROP COLUMN review_required'))
        address=CustomerAddress(customer_id=2,recipient_name='Khách Thử',recipient_phone='0901234567',
            address='48 Ngọc Trục',city='Hà Nội',district='Nam Từ Liêm',latitude=21.0001,longitude=105.8001)
        db.add(address);db.flush();subject=address.id
        fingerprint=location_fingerprint('customer-address',address)
        db.execute(text("INSERT INTO routing_location_approvals(kind,subject_id,fingerprint,revision,approved_by,evidence_reference,verification_source) VALUES('customer-address',:id,:f,:r,1,'Hồ sơ Admin lịch sử','ADMIN')"),dict(id=subject,f=fingerprint,r='1'*32))
        before=db.execute(text('SELECT kind,subject_id,fingerprint,revision,approved_by,evidence_reference FROM routing_location_approvals')).all()
        script(db,'20261129_provider_location_verification.up.sql')
        script(db,'20261215_owner_confirmed_location.up.sql')
        script(db,'20261215_marketplace_admin.up.sql')
        script(db,'20261215_owner_confirmed_location.up.sql')
        script(db,'20261215_marketplace_admin.up.sql')
        assert db.execute(text('SELECT kind,subject_id,fingerprint,revision,approved_by,evidence_reference FROM routing_location_approvals')).all()==before
        db.execute(text('GRANT SELECT ON users,sellers,shops,customer_addresses TO flower_commercial_api'))
        db.execute(text('GRANT SELECT,INSERT,UPDATE,DELETE ON routing_location_approvals TO flower_commercial_api'))
        second=CustomerAddress(customer_id=2,recipient_name='Khách Thử',recipient_phone='0901234567',
            address='50 Ngọc Trục',city='Hà Nội',district='Nam Từ Liêm',latitude=21.0002,longitude=105.8002)
        db.add(second);db.flush();subject2=second.id
    with sessions() as db:
        user=db.get(User,2);point=db.get(CustomerAddress,subject2)
        token=issue_location_proof(user,'customer-address',point,'OWNER_CONFIRMED','Đã kiểm tra ghim thử nghiệm')
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        assert store_provider_approval(db,user,'customer-address',subject2,point,token,user_confirmed=True)
        db.commit()
    with sessions() as db:
        row=db.get(RoutingLocationApproval,('customer-address',subject2))
        assert row.verification_source=='OWNER_CONFIRMED' and row.approved_by==2 and not row.review_required
        assert approval_revision(db,'customer-address',db.get(CustomerAddress,subject2))
        assert db.scalar(select(AdminOperationAudit).where(AdminOperationAudit.action=='LOCATION_CONFIRM'))
        with pytest.raises(HTTPException,match='LOCATION_VERIFICATION_REPLAYED'):
            store_provider_approval(db,db.get(User,2),'customer-address',subject2,db.get(CustomerAddress,subject2),token,user_confirmed=True)
        db.rollback()
        assert db.scalar(select(text('count(*)')).select_from(AdminOperationAudit))==1
    with sessions() as db:
        with pytest.raises(Exception,match='keep the additive schema'):
            script(db,'20261215_owner_confirmed_location.down.sql')
        db.rollback()
        with pytest.raises(Exception):
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.execute(text('DELETE FROM routing_location_proof_uses'))
        db.rollback()
        with pytest.raises(Exception,match='append-only'):
            db.execute(text("UPDATE admin_operation_audits SET reason='Tampered history'"))
        db.rollback()
        assert db.get(RoutingLocationApproval,('customer-address',subject)).verification_source=='ADMIN'
    # Only fresh fixture-only SQL state is removed. No table/data outside this
    # admitted database is ever used; teardown removes all remaining fixture rows.
    with sessions.begin() as db:
        db.execute(text('DROP TABLE routing_location_proof_uses'))
        db.execute(text('DROP FUNCTION consume_routing_location_proof(text,timestamptz)'))


def test_seller_lock_waits_for_checkout_shop_lock_and_rechecks_committed_order(catalog):
    _, sessions, engine=catalog
    if engine.dialect.name!='postgresql':
        pytest.skip('Real row-lock concurrency requires isolated PostgreSQL')
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    from app.models import Shop
    from app.api.admin_accounts import ActionIn
    from app.services import admin_accounts_service as accounts
    reached=Event()
    def before(_conn,_cursor,statement,_params,_ctx,_many):
        if 'FROM shops' in statement and 'FOR UPDATE' in statement and 'ORDER BY shops.id' in statement:
            reached.set()
    def lock_account():
        with sessions() as db:
            admin=db.get(User,1);seller_user=db.get(User,3)
            payload=ActionIn(action='LOCK',reason='Kiểm thử chờ giao dịch checkout',idempotency_key=uuid4().hex,
                             expected_revision=accounts.account_view(seller_user)['revision'])
            try:
                accounts.account_action(db,admin,3,payload)
                return 'UNEXPECTED_LOCK_SUCCESS'
            except HTTPException as exc:
                db.rollback();return exc.status_code
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions.begin() as checkout:
            checkout.scalar(select(Shop).where(Shop.id==1).with_for_update())
            event.listen(engine,'before_cursor_execute',before)
            try:
                future=pool.submit(lock_account)
                assert reached.wait(5),'Admin never reached the shared Shop lock'
                assert not future.done(),'Admin must wait for the uncommitted Shop transaction'
                order,_,parcels=sale(checkout,((1,1,1),))
                order.status='CONFIRMED';parcels[0][0].status='CONFIRMED'
            finally:
                event.remove(engine,'before_cursor_execute',before)
        assert future.result(timeout=5)==409
    with sessions() as db:
        assert db.get(User,3).status=='ACTIVE' and db.get(Shop,1).status=='ACTIVE'
        assert db.scalar(select(text('count(*)')).select_from(AdminOperationAudit))==0


@pytest.mark.parametrize('event_actor',[1,4])
def test_driver_lock_allows_inflight_actor_fk_then_rechecks_job(catalog,event_actor):
    _,sessions,engine=catalog
    if engine.dialect.name!='postgresql':
        pytest.skip('Real row-lock concurrency requires isolated PostgreSQL')
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    from app.models import DriverProfile,DeliveryEvent
    from app.api.admin_accounts import ActionIn
    from app.services import admin_accounts_service as accounts
    with sessions.begin() as db:
        db.add(User(id=4,role='DRIVER',full_name='TEST Driver',email='driver@example.invalid',password_hash='TEST no login'))
        db.flush()
        db.add(DriverProfile(id=1,user_id=4,full_name='TEST Driver',phone='0901234568',status='BUSY'))
        db.flush()
        _,_,parcels=sale(db,((1,1,1),))
        job=parcels[0][2];job.driver_id=1;job.status='RETURN_PENDING'
        job_id,delivery_id=job.id,job.delivery_id
    reached=Event()
    def before(_conn,_cursor,statement,_params,_ctx,_many):
        if 'FROM driver_profiles' in statement and 'FOR UPDATE' in statement:
            reached.set()
    def lock_account():
        with sessions() as db:
            payload=ActionIn(action='LOCK',reason='Kiểm thử giao nhận đang xử lý',idempotency_key=uuid4().hex,
                expected_revision=accounts.account_view(db.get(User,4))['revision'])
            try:
                accounts.account_action(db,db.get(User,1),4,payload)
                return 'UNEXPECTED_LOCK_SUCCESS'
            except HTTPException as exc:
                db.rollback();return exc.status_code
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions.begin() as inflight:
            inflight.scalar(select(DriverProfile).where(DriverProfile.id==1).with_for_update())
            event.listen(engine,'before_cursor_execute',before)
            try:
                future=pool.submit(lock_account)
                assert reached.wait(5)
                assert not future.done()
                inflight.add(DeliveryEvent(delivery_id=delivery_id,delivery_job_id=job_id,
                    actor_user_id=event_actor,event_type='TEST_INFLIGHT_AUDIT',from_status='RETURN_PENDING',
                    to_status='RETURN_PENDING',metadata_json={'fixture':True}))
                inflight.flush()
            finally:
                event.remove(engine,'before_cursor_execute',before)
        assert future.result(timeout=5)==409
    with sessions() as db:
        assert db.get(User,4).status=='ACTIVE'
        assert db.scalar(select(text('count(*)')).select_from(AdminOperationAudit))==0
        assert db.scalar(select(DeliveryEvent.id).where(DeliveryEvent.event_type=='TEST_INFLIGHT_AUDIT'))
