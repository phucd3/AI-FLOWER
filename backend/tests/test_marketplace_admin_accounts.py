"""Lifecycle, ownership and dedup contracts, without finance or provider calls."""
from pathlib import Path
from uuid import uuid4
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, func, text

from app.api.admin_accounts import ActionIn, NotificationIn
from app.admin_operations_models import AdminOperationAudit, OperationNotification
from app.models import DriverProfile, Order, Seller, Shop, User
from app.services import admin_accounts_service as service
from test_catalog_verified_sales_search import catalog, sale


def action(user, kind, key=None, **kwargs):
    return ActionIn(action=kind, expected_revision=service.account_view(user)['revision'],
                    idempotency_key=key or uuid4().hex, reason='Kiểm tra nghiệp vụ quản trị', **kwargs)


def test_customer_lock_unlock_revoke_session_and_replay_same_action(catalog):
    _, sessions, _ = catalog
    with sessions() as db:
        admin, customer = db.get(User, 1), db.get(User, 2)
        original = customer.session_version
        payload = action(customer, 'LOCK')
        locked = service.account_action(db, admin, customer.id, payload)
        assert locked['status'] == 'LOCKED' and customer.session_version != original
        assert 'session_version' not in locked
        assert service.account_action(db, admin, customer.id, payload) == locked
        assert db.scalar(select(func.count()).select_from(AdminOperationAudit)) == 1
        unlocked = service.account_action(db, admin, customer.id, action(customer, 'UNLOCK'))
        assert unlocked['status'] == 'ACTIVE'


def test_account_actions_deny_role_escalation_stale_state_other_roles_and_live_guard(catalog, monkeypatch):
    _, sessions, _ = catalog
    with sessions() as db:
        admin, customer = db.get(User, 1), db.get(User, 2)
        for actor, target in [(customer, customer), (admin, admin)]:
            with pytest.raises(HTTPException) as refused:
                service.account_action(db, actor, target.id, action(target, 'LOCK'))
            assert refused.value.status_code == 403
            db.rollback()
        stale = action(customer, 'LOCK');stale.expected_revision = '0' * 64
        with pytest.raises(HTTPException) as refused:
            service.account_action(db, admin, customer.id, stale)
        assert refused.value.status_code == 409
        db.rollback()
        monkeypatch.setattr(service.settings, 'commercial_operational_guard_enabled', True)
        with pytest.raises(HTTPException) as refused:
            service.account_action(db, admin, customer.id, action(customer, 'LOCK'))
        assert refused.value.status_code == 403
    with pytest.raises(ValidationError):
        ActionIn(action='LOCK', expected_revision='0'*64, reason='Không được đổi role',
                 idempotency_key=uuid4().hex, role='ADMIN')


def test_unresolved_orders_prevent_account_disable(catalog):
    _, sessions, _ = catalog
    with sessions.begin() as db:
        order, _, _ = sale(db);order.status = 'CONFIRMED'
    with sessions() as db:
        with pytest.raises(HTTPException) as refused:
            service.account_action(db, db.get(User, 1), 2, action(db.get(User, 2), 'DISABLE'))
        assert refused.value.status_code == 409
        db.rollback()
        assert db.get(User, 2).status == 'ACTIVE'
        assert db.scalar(select(func.count()).select_from(AdminOperationAudit)) == 0


def test_stale_admin_session_after_lock_wait_is_denied(catalog):
    _, sessions, _ = catalog
    from types import SimpleNamespace
    with sessions() as db:
        admin=db.get(User,1)
        stale=SimpleNamespace(id=admin.id,role=admin.role,status=admin.status,session_version='expired-session')
        with pytest.raises(HTTPException) as refused:
            service._lock_actor(db,stale)
        assert refused.value.status_code==401
        db.rollback()
        assert db.scalar(select(func.count()).select_from(AdminOperationAudit))==0


def test_notify_role_or_group_exactly_once_and_inbox_is_owner_scoped(catalog):
    _, sessions, _ = catalog
    with sessions() as db:
        admin, customer, seller = (db.get(User, i) for i in [1, 2, 3])
        payload = NotificationIn(recipient_ids=[2, 3], title='Thông báo TEST', body='Nội dung thử nghiệm',
                                 reason='Owner kiểm tra gửi thông báo', idempotency_key=uuid4().hex)
        result = service.send_notifications(db, admin, payload)
        assert result['count'] == 2 and result['channel'] == 'IN_APP'
        assert service.send_notifications(db, admin, payload) == result
        assert db.scalar(select(func.count()).select_from(OperationNotification)) == 2
        one = service.notifications(db, customer)
        two = service.notifications(db, seller)
        assert one['total'] == two['total'] == 1 and one['items'][0]['id'] != two['items'][0]['id']
        with pytest.raises(HTTPException) as refused:
            service.mark_read(db, customer, two['items'][0]['id'])
        assert refused.value.status_code == 404
        db.rollback()
        notice = service.mark_read(db, customer, one['items'][0]['id'])
        assert service.mark_read(db, customer, notice['id']) == notice


def test_operation_inbox_includes_parcels_without_internal_jobs_and_unknown_deadline(catalog):
    _, sessions, _ = catalog
    with sessions.begin() as db:
        order, _, parcels = sale(db)
        parcel, delivery, job, settlement = parcels[0]
        from app.models import DeliveryJob, Delivery
        db.delete(settlement)
        from app.models import DeliveryEvent
        for event in db.scalars(select(DeliveryEvent).where(DeliveryEvent.delivery_job_id == job.id)):
            db.delete(event)
        db.flush()
        delivery = db.scalar(select(Delivery).where(Delivery.seller_order_id == parcel.id))
        for job in db.scalars(select(DeliveryJob).where(DeliveryJob.delivery_id == delivery.id)):
            db.delete(job)
        db.flush();db.delete(delivery)
        parcel.status = 'PENDING';order.status='CONFIRMED'
    with sessions() as db:
        rows = service.operations_inbox(db, db.get(User, 1))['items']
        assert len(rows) == 1 and rows[0]['has_job'] is False
        assert rows[0]['due_status'] == 'UNKNOWN' and rows[0]['due_at'] is None
        assert 'CONFIRMATION_PENDING' in rows[0]['flags']


@pytest.mark.parametrize('kind',['ACCOUNT','NOTIFY'])
def test_admin_write_api_requires_request_bound_single_admin_confirmation(catalog,monkeypatch,kind):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from fastapi.responses import Response
    from app.api import admin_accounts
    from app.auth import current_user,hash_password
    from app.database import get_db
    from app.services import finance_approval
    from hashlib import sha256
    import json
    _,sessions,_=catalog
    monkeypatch.setattr(service.settings,'commercial_finance_approval_mode','SINGLE_ADMIN')
    monkeypatch.setattr(finance_approval,'limit_identity',lambda *args:None)
    with sessions() as db:
        admin=db.get(User,1);admin.password_hash=hash_password('fixture-stepup-only');db.commit()
        selected=[admin]
        app=FastAPI();app.include_router(admin_accounts.router,prefix='/api/v1')
        app.dependency_overrides[current_user]=lambda:selected[0]
        app.dependency_overrides[get_db]=lambda:db
        payload=action(db.get(User,2),'LOCK').model_dump() if kind=='ACCOUNT' else dict(
            recipient_ids=[2],title='Thông báo TEST',body='Nội dung thử nghiệm',reason='Owner kiểm tra step-up',idempotency_key=uuid4().hex)
        path='/admin/accounts/2/actions' if kind=='ACCOUNT' else '/admin/notifications'
        body=json.dumps(payload,ensure_ascii=False).encode()
        client=TestClient(app)
        assert client.post('/api/v1'+path,content=body).status_code==403
        key=payload['idempotency_key']
        confirmation=finance_approval.issue_confirmation(finance_approval.ConfirmOperationIn(
            password='fixture-stepup-only',path=path,fingerprint=sha256(body).hexdigest(),idempotency_key=key),admin,Response())['confirmation']
        headers={'X-Finance-Confirmation':confirmation,'Idempotency-Key':key,'Content-Type':'application/json'}
        assert client.post('/api/v1'+path,content=body+b' ',headers=headers).status_code==403
        selected[0]=db.get(User,3)
        assert client.post('/api/v1'+path,content=body,headers=headers).status_code==403
        selected[0]=admin
        result=client.post('/api/v1'+path,content=body,headers=headers)
        assert result.status_code==200,result.text
        replay=client.post('/api/v1'+path,content=body,headers=headers)
        assert replay.status_code==200 and replay.json()==result.json()
        assert db.scalar(select(func.count()).select_from(AdminOperationAudit))==1


@pytest.mark.parametrize('role,user_id',[('CUSTOMER',2),('SELLER',3),('DRIVER',4)])
def test_lock_unlock_preserves_completed_order_history_for_operational_roles(catalog, role, user_id, request):
    _, sessions, engine = catalog
    if role == 'DRIVER' and engine.dialect.name == 'postgresql':
        def drop_test_driver_wallet_tables():
            with engine.begin() as connection:
                connection.execute(text('DROP TABLE driver_withdrawals, driver_bank_accounts, driver_wallet_credits'))

        migration = Path(__file__).resolve().parents[1] / 'migrations/20261129_driver_wallet.up.sql'
        ddl = migration.read_text(encoding='utf-8').split('CREATE OR REPLACE VIEW', 1)[0]
        with engine.begin() as connection:
            for statement in ddl.split(';'):
                if statement.strip():
                    connection.execute(text(statement))
        request.addfinalizer(drop_test_driver_wallet_tables)
    with sessions.begin() as db:
        if role == 'SELLER':
            db.get(Seller, 1).verification_status = 'VERIFIED'
        if role == 'DRIVER':
            db.add(User(id=user_id, full_name='Driver TEST', email='driver-operations@example.invalid',
                        role='DRIVER', password_hash='unused'))
            db.flush()
            profile = DriverProfile(user_id=user_id, full_name='Driver TEST', phone='0900000004')
            db.add(profile)
        order, _, parcels = sale(db)
        if role == 'DRIVER':
            _, _, job, _ = parcels[0]
            job.driver_id = profile.id
        db.flush()
        order_id = order.id
        before = {column.key: getattr(order, column.key) for column in Order.__table__.columns}
    with sessions() as db:
        admin, target = db.get(User, 1), db.get(User, user_id)
        assert target.role == role
        version = target.session_version
        locked = service.account_action(db, admin, user_id, action(target, 'LOCK'))
        assert locked['status'] == 'LOCKED'
        assert target.session_version != version
        locked_version = target.session_version
        if role == 'SELLER':
            assert db.get(Shop, 1).status == 'INACTIVE'
            assert db.get(Shop, 3).status == 'SUSPENDED'
        if role == 'DRIVER':
            assert db.scalar(select(DriverProfile.status).where(DriverProfile.user_id == user_id)) == 'SUSPENDED'

        unlocked = service.account_action(db, admin, user_id, action(target, 'UNLOCK'))
        assert unlocked['status'] == 'ACTIVE'
        assert target.role == role and target.session_version != locked_version
        if role == 'SELLER':
            assert db.get(Shop, 1).status == 'ACTIVE'
            assert db.get(Shop, 3).status == 'SUSPENDED'
        if role == 'DRIVER':
            assert db.scalar(select(DriverProfile.status).where(DriverProfile.user_id == user_id)) == 'OFFLINE'
        order = db.get(Order, order_id)
        assert {column.key: getattr(order, column.key) for column in Order.__table__.columns} == before
        assert db.scalar(select(func.count()).select_from(AdminOperationAudit)) == 2
