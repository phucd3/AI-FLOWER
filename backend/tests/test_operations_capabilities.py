"""Read-only role-center projections on isolated TEST data only."""
from datetime import date, datetime, timedelta, timezone
from os import getenv

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import commercial_cod
from app.api import routes
from app.auth import current_user
from app.config import settings
from app.database import Base, get_db
from app.models import Delivery, DeliveryEvent, DeliveryJob, Order, Payment, Seller, SellerOrder, Shop, User
from app.services import operations_capabilities as capabilities


@pytest.fixture
def operations(monkeypatch):
    for name, value in {'app_env': 'commercial_live', 'commercial_data_mode': 'TEST',
                        'commercial_operational_guard_enabled': False, 'commercial_checkout_enabled': True,
                        'commercial_cod_checkout_enabled': True, 'commercial_demo_read_only': False,
                        'recovery_mode': False, 'commercial_cod_after_order_id': 6,
                        'commercial_cod_new_orders_from': datetime.now(timezone.utc) - timedelta(minutes=2),
                        'seller_finance_enabled': True, 'financial_reconciliation_enabled': True,
                        'financial_admin_user_ids': {4}}.items():
        monkeypatch.setattr(settings, name, value)
    postgres = getenv('OPERATIONS_UPGRADE_POSTGRES_URL')
    if postgres:
        url = make_url(postgres)
        assert (url.get_backend_name(), url.host, url.port, url.database, url.username) == (
            'postgresql', 'operations-upgrade-test-db', 5432, 'operations_upgrade_test', 'operations_fixture')
        engine = create_engine(url)
        with engine.connect() as db:
            assert db.execute(text('SELECT current_database(),current_user')).one() == ('operations_upgrade_test', 'operations_fixture')
            assert not db.execute(text("SELECT 1 FROM pg_tables WHERE schemaname='public'")).first()
    else:
        engine = create_engine('sqlite:///:memory:', poolclass=StaticPool,
                               connect_args={'check_same_thread': False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, autoflush=False)
    with engine.begin() as db:
        db.execute(text('CREATE TABLE commercial_order_origin (order_id INTEGER PRIMARY KEY,data_mode TEXT,source TEXT,money_version INTEGER)'))
    with sessions.begin() as db:
        db.add_all([User(id=i, full_name=f'TEST {i}', email=f'operations-{i}@example.invalid',
                         password_hash='TEST not a credential', role=role) for i, role in (
                             (1, 'CUSTOMER'), (2, 'SELLER'), (3, 'DRIVER'), (4, 'ADMIN'), (5, 'ADMIN'), (6, 'SELLER'))])
        db.flush()
        db.add_all([Seller(id=1, user_id=2, business_name='TEST owner'), Seller(id=2, user_id=6, business_name='TEST other')])
        db.flush()
        db.add_all([Shop(id=1, seller_id=1, name='TEST owner'), Shop(id=2, seller_id=2, name='TEST other')])
        db.flush()
        for oid in range(4, 11):
            method = 'PAYOS' if oid in {6, 8} else 'COD'
            shop_id = 2 if oid == 10 else 1
            order = Order(id=oid, customer_id=1, total_amount=100000, subtotal=90000, delivery_fee=10000,
                          status='CONFIRMED', payment_status='PENDING', shipping_address='TEST private',
                          recipient_name='TEST recipient', recipient_phone='TEST phone',
                          requested_delivery_date=date.today(), created_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=10))
            db.add(order)
            db.flush()
            db.add(Payment(order_id=oid, amount=100000, method=method, status='PENDING'))
            parcel = SellerOrder(id=oid, order_id=oid, seller_id=shop_id, shop_id=shop_id,
                                 status='CONFIRMED', subtotal=90000, commission_amount=0, seller_payout=90000)
            db.add(parcel)
            db.flush()
            delivery = Delivery(id=oid, seller_order_id=oid, shop_id=shop_id, status='SCHEDULED', delivery_fee=10000,
                                recipient_name='TEST recipient', recipient_phone='TEST phone', address='TEST private',
                                delivery_date=date.today(), time_slot='TEST')
            db.add(delivery)
            db.flush()
            db.add(DeliveryJob(id=oid, delivery_id=oid, status='CREATED'))
            if oid != 9:
                db.execute(text("INSERT INTO commercial_order_origin VALUES (:id,'TEST','TEST',1)"), {'id': oid})
    monkeypatch.setattr(settings, 'commercial_operational_guard_enabled', True)
    app = FastAPI()
    app.include_router(routes.router)

    def database():
        with sessions() as db:
            yield db

    def actor(request: Request):
        value = request.headers.get('x-test-actor')
        with sessions() as db:
            user = db.get(User, int(value)) if value and value.isdigit() else None
        if not user:
            raise HTTPException(401, 'TEST authentication required')
        return user

    app.dependency_overrides[get_db] = database
    app.dependency_overrides[current_user] = actor
    try:
        yield TestClient(app), sessions, engine
    finally:
        if postgres:
            with engine.begin() as db:
                db.execute(text('DROP TABLE commercial_order_origin'))
            Base.metadata.drop_all(engine)
        engine.dispose()


def locked(operations):
    assert not operations['business_write_allowed']
    assert operations['locked_reason']
    assert not any(operations[flag] for flag in capabilities.FLAGS)


def test_actual_role_lists_lock_legacy_missing_provenance_and_payos_without_writes(operations):
    client, sessions, engine = operations
    headers = {'x-test-actor': '4'}
    with sessions() as db:
        before = [(row.id, row.status, row.total_amount) for row in db.scalars(select(Order).order_by(Order.id))]
    for path in ('/admin/orders', '/admin/delivery-jobs'):
        response = client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        rows = {row['id']: row for row in response.json()}
        for oid in (4, 5, 6, 8, 9):
            locked(rows[oid]['operations'])
        if engine.dialect.name == 'postgresql':
            assert rows[7]['operations']['business_write_allowed']
            assert rows[7]['operations']['can_dispatch']
            assert rows[7]['operations']['can_finance_review']
        else:
            locked(rows[7]['operations'])  # Cohort is PostgreSQL-only, fail closed.
        assert not any(row['operations']['can_reconcile_payos'] for row in rows.values())
    seller = client.get('/seller/orders', headers={'x-test-actor': '2'})
    assert seller.status_code == 200, seller.text
    rows = {row['id']: row for row in seller.json()}
    assert 10 not in rows  # Another Seller's parcel is never projected.
    for oid in (4, 5, 6, 8, 9): locked(rows[oid]['operations'])
    if engine.dialect.name == 'postgresql':
        assert rows[7]['operations']['can_prepare']
        assert not rows[7]['operations']['can_dispatch']
        assert not rows[7]['operations']['can_finance_review']
    with sessions() as db:
        assert before == [(row.id, row.status, row.total_amount) for row in db.scalars(select(Order).order_by(Order.id))]
        assert db.scalar(select(DeliveryEvent.id)) is None


def test_rbac_and_idor_remain_server_enforced(operations):
    client, _, _ = operations
    for path in ('/admin/orders', '/admin/delivery-jobs', '/seller/orders'):
        assert client.get(path).status_code == 401
    for actor in (1, 2, 3, 6):
        for path in ('/admin/orders', '/admin/delivery-jobs'):
            assert client.get(path, headers={'x-test-actor': str(actor)}).status_code == 403
    for actor in (1, 3, 4):
        assert client.get('/seller/orders', headers={'x-test-actor': str(actor)}).status_code == 403
    assert client.get('/delivery-incidents/10', headers={'x-test-actor': '2'}).status_code == 404


def test_incident_queue_projects_provenance_and_scope_without_business_writes(operations, monkeypatch):
    client, sessions, engine = operations
    first = datetime(2026, 12, 1, 3)
    # Seed synthetic historical rows before enabling the operational mutation fence.
    with monkeypatch.context() as seed:
        seed.setattr(settings, 'commercial_operational_guard_enabled', False)
        with sessions.begin() as db:
            for oid in (4, 6, 7, 10):
                db.get(DeliveryJob, oid).status = 'RETURN_PENDING'
                db.add(DeliveryEvent(delivery_id=oid, delivery_job_id=oid, event_type='INCIDENT_REQUEST',
                                     to_status='RETURN_PENDING', actor_user_id=2, created_at=first,
                                     metadata_json={'kind': 'REPORT', 'reason': 'SYNTHETIC TEST inspect evidence'}))
    with sessions() as db:
        before = [(row.id, row.status, row.total_amount) for row in db.scalars(select(Order).order_by(Order.id))]
        events = list(db.scalars(select(DeliveryEvent.id).order_by(DeliveryEvent.id)))
    for actor in (2, 4):
        response = client.get('/delivery-incidents', headers={'x-test-actor': str(actor)})
        assert response.status_code == 200, response.text
        rows = {row['parcel_id']: row for row in response.json()}
        assert (10 in rows) == (actor == 4)
        for oid in (4, 6, 7):
            row = rows[oid]
            assert row['created_at'].startswith('2026-12-01T03:00:00')
            assert row['request_types'] == ['REPORT']
            assert row['request_count'] == 1 and row['pending']
            assert row['next_step'] == 'Admin xem xét hồ sơ.'
            assert row['amount_vnd'] == '100000.00'
            assert row['operations']['business_write_allowed'] == (oid == 7 and engine.dialect.name == 'postgresql')
    for actor in (1, 3):
        assert client.get('/delivery-incidents', headers={'x-test-actor': str(actor)}).status_code == 403
    with sessions() as db:
        assert before == [(row.id, row.status, row.total_amount) for row in db.scalars(select(Order).order_by(Order.id))]
        assert events == list(db.scalars(select(DeliveryEvent.id).order_by(DeliveryEvent.id)))


def test_incident_read_hints_cannot_offer_legacy_actions(operations):
    client, _, _ = operations
    response = client.get('/delivery-incidents/4', headers={'x-test-actor': '4'})
    assert response.status_code == 200, response.text
    payload = response.json()
    locked(payload['operations'])
    assert not any(value for key, value in payload.items() if key.startswith('can_'))


@pytest.mark.parametrize('failure', ['maintenance', 'demo', 'inactive', 'routing', 'provider', 'closed', 'not_financial_admin'])
def test_read_model_follows_state_and_existing_role_policy(operations, monkeypatch, failure):
    _, sessions, _ = operations
    with sessions() as db:
        parcel, user = db.get(SellerOrder, 7), db.get(User, 4)
        if failure == 'maintenance': monkeypatch.setattr(settings, 'recovery_mode', True)
        elif failure == 'demo': monkeypatch.setattr(settings, 'commercial_demo_read_only', True)
        elif failure == 'inactive': user.status = 'SUSPENDED'
        elif failure == 'routing': parcel.delivery.status = 'ROUTING_REVIEW'
        elif failure == 'provider': parcel.delivery.provider = 'GRABEXPRESS'
        elif failure == 'closed': parcel.delivery.job.status = 'DELIVERED'
        elif failure == 'not_financial_admin': user = db.get(User, 5)
        value = capabilities.for_parcel(parcel, user, {7})
        if failure in {'maintenance', 'demo', 'inactive'}: locked(value)
        elif failure == 'not_financial_admin': assert not value['can_finance_review']
        else: assert not value['can_dispatch']


def test_persistent_batch_matches_mutation_fence_without_n_plus_one(operations):
    _, sessions, engine = operations
    if engine.dialect.name != 'postgresql':
        pytest.skip('Actual persisted cohort contract requires disposable PostgreSQL')
    calls = []
    event.listen(engine, 'before_cursor_execute', lambda conn, cursor, stmt, params, context, many: calls.append(stmt))
    with sessions() as db:
        ids = list(range(4, 11))
        allowed = commercial_cod.allowed_orders(db, ids)
        assert allowed == {7, 10}
        assert len(calls) == 1
        assert {oid for oid in ids if commercial_cod.order_allowed(db, oid, include_creating=False)} == allowed
        for oid in (4, 5, 6, 8, 9):
            with pytest.raises(HTTPException): commercial_cod.require_order(db, oid)


@pytest.mark.parametrize('method', ['WALLET', 'PAYOS'])
def test_unguarded_financial_review_preserves_existing_payment_workflows(operations, monkeypatch, method):
    _, sessions, _ = operations
    monkeypatch.setattr(settings, 'commercial_operational_guard_enabled', False)
    with sessions() as db:
        parcel, admin = db.get(SellerOrder, 7), db.get(User, 4)
        parcel.order.payment.method = method
        value = capabilities.for_parcel(parcel, admin, {7})
        assert value['business_write_allowed'] and value['can_finance_review']
        assert value['can_reconcile_payos'] == (method == 'PAYOS')
