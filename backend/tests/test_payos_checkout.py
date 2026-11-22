from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4
import os
import secrets

import pytest
from fastapi import HTTPException, Response
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.api import payos_routes
from app.config import settings
from app.database import Base
from app.models import Delivery, DeliveryJob, Order, Payment, Seller, SellerOrder, Shop, User, WalletTransaction
from app.services.payment_attempts import payos_attempt
from app.services.payment_providers import PaymentIntent, PaymentProtocolError
from app.services.payos import PayOSCheckout, PayOSUnavailable, decode_payload, sign_data
from app.services import payos_orders
from app import staging_payments_migration as migration


LINK = 'c' * 32


def signed(key, data):
    return {'code': '00', 'success': True, 'data': data, 'signature': sign_data(key, data)}


def create_response(key, data):
    return signed(key, dict(orderCode=data['orderCode'], amount=data['amount'], status='PENDING', currency='VND',
                            paymentLinkId=LINK, checkoutUrl=f'https://pay.payos.vn/web/{LINK}',
                            qrCode='00020101021238570010'))


def test_sdk_wire_format_and_duplicate_json_rejected():
    key = secrets.token_hex(16)
    import hmac
    raw = 'empty=&transactions=[{"amount":4,"reference":"A"},{"amount":1,"reference":"B"}]'.encode()
    assert sign_data(key, {'transactions': [{'reference': 'A', 'amount': 4}, {'amount': 1, 'reference': 'B'}],
                           'empty': 'null'}) == hmac.digest(key.encode(), raw, 'sha256').hex()
    with pytest.raises(PaymentProtocolError):
        decode_payload(b'{"data":{"amount":1,"amount":9}}')


def test_payos_link_and_reconciliation_wire_contract():
    key = secrets.token_hex(16)
    client, api_key = secrets.token_hex(16), secrets.token_hex(16)
    intent = PaymentIntent('1000000000000', 'fixture', 125000, LINK, 1900000000)

    def transport(method, path, data, headers):
        assert headers['x-client-id'] == client and headers['x-api-key'] == api_key
        if method == 'POST':
            assert path == '/v2/payment-requests'
            assert data['expiredAt'] == intent.expires_at
            assert data['signature'] == sign_data(key, {k: v for k, v in data.items() if k not in {'signature', 'expiredAt'}})
            return create_response(key, data)
        assert (method, path) == ('GET', f'/v2/payment-requests/{intent.reference}')
        return signed(key, dict(id=LINK, orderCode=int(intent.reference), amount=intent.amount_vnd,
                                amountPaid=intent.amount_vnd, amountRemaining=0, status='PAID',
                                transactions=[{'reference': 'transfer-1', 'amount': intent.amount_vnd}]))

    adapter = PayOSCheckout(client, api_key, key, 'https://frontend.example.com/orders/1/payment', transport)
    assert adapter.create(intent).provider_link_id == LINK
    assert adapter.query(intent).transaction_id == 'transfer-1'
    assert api_key not in repr(adapter) and key not in repr(adapter)


def test_partial_transfer_and_invalid_signature_do_not_settle():
    key = secrets.token_hex(16)
    intent = PaymentIntent('93', 'fixture', 125000, LINK)
    data = dict(id=LINK, orderCode=93, amount=125000, amountPaid=50000, amountRemaining=75000,
                status='PENDING', transactions=[])
    adapter = PayOSCheckout('fixture', 'fixture', key, transport=lambda *_: signed(key, data))
    with pytest.raises(PaymentProtocolError, match='partial transfer'):
        adapter.query(intent)
    body = signed(key, dict(orderCode=93, amount=125000, paymentLinkId=LINK, reference='transfer-1', currency='VND', code='00'))
    body['data']['amount'] = 50000
    with pytest.raises(PaymentProtocolError, match='signature'):
        adapter.verify_notification(intent, body)


@pytest.fixture
def railway_identity(monkeypatch):
    monkeypatch.setenv('APP_ENV', 'production')
    monkeypatch.setenv('RAILWAY_ENVIRONMENT_NAME', 'staging')
    for scope in ('PROJECT', 'ENVIRONMENT'):
        fixture_id = str(uuid4())
        monkeypatch.setenv(f'RAILWAY_{scope}_ID', fixture_id)
        monkeypatch.setenv(f'FLOWER_STAGING_{scope}_ID', fixture_id)


@pytest.mark.parametrize('case', ['allowed', 'production_environment', 'local', 'missing_expected',
                                  'forged_matching_ids', 'other_project', 'other_environment',
                                  'wrong_customer', 'disabled', 'reconciliation_disabled', 'unsafe_app_env'])
def test_payos_requires_staging_identity_and_approved_customer(case, railway_identity, monkeypatch):
    for name, value in {'app_env': 'production', 'payos_enabled': True, 'payos_reconciliation_enabled': True,
                        'payos_client_id': SecretStr('fixture'), 'payos_api_key': SecretStr('fixture'),
                        'payos_checksum_key': SecretStr('fixture'), 'payos_frontend_origin': 'https://fixture.example',
                        'recovery_mode': False, 'payos_pilot_customer_ids': [5]}.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(payos_orders, 'payos_schema_exists', lambda _: True)
    if case == 'production_environment':
        monkeypatch.setenv('RAILWAY_ENVIRONMENT_NAME', 'production')
    elif case == 'local':
        monkeypatch.delenv('RAILWAY_ENVIRONMENT_NAME')
    elif case == 'missing_expected':
        monkeypatch.delenv('FLOWER_STAGING_PROJECT_ID')
    elif case == 'forged_matching_ids':
        for name in ('RAILWAY_PROJECT_ID', 'FLOWER_STAGING_PROJECT_ID'):
            monkeypatch.setenv(name, 'forged')
    elif case == 'other_project':
        monkeypatch.setenv('RAILWAY_PROJECT_ID', str(uuid4()))
    elif case == 'other_environment':
        monkeypatch.setenv('RAILWAY_ENVIRONMENT_ID', str(uuid4()))
    elif case == 'disabled':
        monkeypatch.setattr(settings, 'payos_enabled', False)
    elif case == 'reconciliation_disabled':
        monkeypatch.setattr(settings, 'payos_reconciliation_enabled', False)
    elif case == 'unsafe_app_env':
        monkeypatch.setenv('APP_ENV', 'staging')
        monkeypatch.setattr(settings, 'app_env', 'staging')
    assert payos_orders.checkout_available(None, 9 if case == 'wrong_customer' else 5) is (case == 'allowed')


@pytest.fixture(scope='module')
def pg(tmp_path_factory):
    marker = os.environ.get('FLOWER_PAYOS_TEST_MARKER')
    if not marker:
        pytest.skip('Start the disposable PostgreSQL payOS test target first')
    url = os.environ.get('FLOWER_PAYOS_TEST_DSN', '')
    parsed = urlsplit(url)
    if parsed.hostname != '127.0.0.1' or parsed.path != '/ai_flower_staging':
        pytest.fail('Unsafe payOS test database target')
    import psycopg
    migrations = Path(__file__).resolve().parents[1] / 'migrations'
    with psycopg.connect(url, autocommit=True) as connection:
        assert connection.execute('SELECT marker FROM payos_test_sentinel').fetchone() == (marker,)
        connection.execute('''CREATE ROLE flower_staging_api LOGIN;
            CREATE ROLE flower_staging_migrator LOGIN;
            REVOKE TEMPORARY ON DATABASE ai_flower_staging FROM PUBLIC;
            GRANT USAGE, CREATE ON SCHEMA public TO flower_staging_migrator;
            GRANT USAGE ON SCHEMA public TO flower_staging_api;''')
        base = make_url(url).set(drivername='postgresql+psycopg')
        migrator = create_engine(base.set(username='flower_staging_migrator'))
        engine = create_engine(base.set(username='flower_staging_api'))
        with migrator.begin() as conn:
            conn.exec_driver_sql('''ALTER DEFAULT PRIVILEGES IN SCHEMA public
                GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO flower_staging_api;
                ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO flower_staging_api;''')
            Base.metadata.create_all(conn)
        up = migration.MIGRATION_PATH.read_text()
        down = (migrations / '20261122_external_checkout.down.sql').read_text()
        connection.execute('ALTER TABLE public.orders OWNER TO postgres')
        with pytest.raises(migration.MigrationError, match='requires REFERENCES'):
            migration.run_payos_migration(migrator)
        connection.execute('GRANT REFERENCES (id) ON public.orders TO flower_staging_migrator')
        connection.execute('GRANT TEMP ON DATABASE ai_flower_staging TO flower_staging_api')
        with pytest.raises(migration.MigrationError, match='no-DDL'):
            migration.run_payos_migration(migrator)
        connection.execute('REVOKE TEMP ON DATABASE ai_flower_staging FROM flower_staging_api')
        broken = tmp_path_factory.mktemp('migration') / 'broken.sql'
        broken.write_text(up + '\nSELECT nonexistent_audit_function();')
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(migration, 'MIGRATION_PATH', broken)
            with pytest.raises(DBAPIError):
                migration.run_payos_migration(migrator)
        assert connection.execute("SELECT to_regclass('public.external_checkout_schema_version'), to_regclass('public.external_payos_order_code')").fetchone() == (None, None)
        migration.run_payos_migration(migrator)
        with pytest.raises(migration.MigrationError, match='already been applied'):
            migration.run_payos_migration(migrator)
        with psycopg.connect(url, user='flower_staging_migrator', autocommit=True) as migration_connection:
            migration_connection.execute(down)
            migration.run_payos_migration(migrator)
            yield sessionmaker(engine), migration_connection, down
        engine.dispose()
        migrator.dispose()


@pytest.fixture
def pilot(pg, railway_identity, monkeypatch):
    sessions, _, _ = pg
    key = secrets.token_hex(16)
    for name, value in {'app_env': 'production', 'payos_enabled': True, 'payos_reconciliation_enabled': True,
                        'payos_client_id': SecretStr(secrets.token_hex(16)), 'payos_api_key': SecretStr(secrets.token_hex(16)),
                        'payos_checksum_key': SecretStr(key), 'payos_frontend_origin': 'https://frontend.example.com'}.items():
        monkeypatch.setattr(settings, name, value)
    with sessions.begin() as db:
        buyer, stranger, seller_user, admin = [User(email=f'{secrets.token_hex(8)}@example.com', full_name='Fixture',
                                                 password_hash='fixture', status='ACTIVE', role=role)
                                               for role in ('CUSTOMER', 'CUSTOMER', 'SELLER', 'ADMIN')]
        db.add_all([buyer, stranger, seller_user, admin]); db.flush()
        seller = Seller(user_id=seller_user.id, business_name='Fixture seller')
        db.add(seller); db.flush()
        shop = Shop(seller_id=seller.id, name='Fixture shop')
        db.add(shop); db.flush()
        order = Order(customer_id=buyer.id, total_amount=125000, recipient_name='Fixture', recipient_phone='0900000000',
                      shipping_address='Fixture address', status='PENDING_PAYMENT', requested_delivery_date=date.today()+timedelta(days=2))
        db.add(order); db.flush()
        db.add(Payment(order_id=order.id, method='PAYOS', amount=125000, status='PENDING'))
        parcel = SellerOrder(order_id=order.id, shop_id=shop.id, seller_id=seller.id, subtotal=125000, status='PENDING')
        db.add(parcel); db.flush()
        db.add(Delivery(seller_order_id=parcel.id, shop_id=shop.id, recipient_name='Fixture', recipient_phone='0900000000',
                        address='Fixture', delivery_date=order.requested_delivery_date, time_slot='17:00-18:00'))
        ids = (order.id, buyer.id, stranger.id, admin.id)
    monkeypatch.setattr(settings, 'payos_pilot_customer_ids', list(ids[1:3]))
    return sessions, key, ids


def _create(pilot, monkeypatch, transport=None):
    sessions, key, (order_id, buyer_id, _, _) = pilot
    calls = []

    def mock_transport(method, path, data, headers):
        calls.append(method)
        return transport(method, path, data, headers) if transport else create_response(key, data)

    monkeypatch.setattr(payos_routes, 'gateway', lambda *_: PayOSCheckout('fixture', 'fixture', key,
                       f'https://frontend.example.com/orders/{order_id}/payment', mock_transport))
    for _ in range(2):
        with sessions() as db:
            result = payos_routes.create_link(order_id, Response(), db.get(User, buyer_id), db)
    assert calls == ['POST']
    with sessions() as db:
        return result, payos_attempt(db, order_id)


def test_pg_webhook_race_and_paid_refund_boundary(pilot, monkeypatch):
    import json
    from app.api import routes
    sessions, key, (order_id, buyer_id, stranger_id, _) = pilot
    with monkeypatch.context() as enabled:
        enabled.setattr(settings, 'payos_enabled', False)
        enabled.setattr(payos_routes, 'gateway', lambda *_: pytest.fail('Disabled payOS called provider'))
        with sessions() as db, pytest.raises(HTTPException) as disabled:
            payos_routes.create_link(order_id, Response(), db.get(User, buyer_id), db)
        assert disabled.value.status_code == 503
        with sessions() as db:
            assert payos_attempt(db, order_id) is None
    with sessions() as db, pytest.raises(HTTPException) as foreign:
        payos_routes.create_link(order_id, Response(), db.get(User, stranger_id), db)
    assert foreign.value.status_code == 404
    result, attempt = _create(pilot, monkeypatch)
    assert result['status'] == 'PENDING' and result['checkout_url'].endswith(LINK)
    event = dict(orderCode=int(attempt['reference']), amount=125000, currency='VND', paymentLinkId=LINK,
                 code='00', reference='bank-' + secrets.token_hex(10))
    for mismatch in ({'amount': 100}, {'paymentLinkId': 'b'*32}):
        with sessions() as db, pytest.raises(HTTPException) as wrong:
            payos_routes._receive_notification(json.dumps(signed(key, {**event, **mismatch})).encode(), db)
        assert wrong.value.status_code == 400
    with sessions() as db:
        sample = dict(event, orderCode=123, amount=3000, reference='signed-registration-sample')
        before = db.execute(text('SELECT count(*) FROM public.external_payment_receipts')).scalar_one()
        payos_routes._receive_notification(json.dumps(signed(key, sample)).encode(), db)
        assert db.execute(text('SELECT count(*) FROM public.external_payment_receipts')).scalar_one() == before
        assert db.get(Order, order_id).status == 'PENDING_PAYMENT'
        with monkeypatch.context() as disabled:
            disabled.setattr(settings, 'payos_reconciliation_enabled', False)
            disabled.setattr(payos_routes, 'gateway', lambda *_: pytest.fail('Reconciliation called provider'))
            with pytest.raises(HTTPException) as rejected:
                payos_routes._receive_notification(json.dumps(signed(key, event)).encode(), db)
        assert rejected.value.status_code == 503
    body = json.dumps(signed(key, event)).encode()
    barrier = Barrier(8, timeout=15)

    def receive(_):
        barrier.wait()
        with sessions() as db:
            payos_routes._receive_notification(body, db)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(receive, range(8)))
    with sessions() as db:
        order = db.get(Order, order_id)
        assert (order.status, order.payment.status, order.seller_orders[0].status) == ('CONFIRMED', 'PAID', 'CONFIRMED')
        assert order.seller_orders[0].delivery.job.status == 'CREATED'
        assert db.scalar(select(func.count(DeliveryJob.id)).where(DeliveryJob.delivery_id == order.seller_orders[0].delivery.id)) == 1
        assert db.execute(text('SELECT disposition FROM external_payment_receipts WHERE attempt_id=:id'), {'id': attempt['id']}).scalars().all() == ['APPLIED']
        assert db.scalar(select(func.count(WalletTransaction.id))) == 0
        with pytest.raises(HTTPException, match='PAYOS_REFUND_RECONCILIATION_REQUIRED'):
            routes._cancel_parcel(db, order, order.seller_orders[0], buyer_id, 'fixture')

    for statement in ('UPDATE public.external_payment_receipts SET amount_vnd = 1',
                      'DELETE FROM public.external_payment_receipts',
                      'UPDATE public.external_payment_attempts SET amount_vnd = 1',
                      'CREATE TABLE public.forbidden (id int)', 'CREATE TEMP TABLE forbidden (id int)',
                      'ALTER TABLE public.external_payment_receipts ADD COLUMN forbidden integer',
                      'DROP TABLE public.external_payment_receipts',
                      "SELECT setval('public.external_payos_order_code', 1)"):
        with pytest.raises(DBAPIError) as rejected, sessions.begin() as db:
            db.execute(text(statement))
        assert rejected.value.orig.sqlstate == '42501'


def test_pg_timeout_reconcile_late_payment_and_rollback_guard(pilot, monkeypatch, pg):
    sessions, key, (order_id, _, _, admin_id) = pilot
    def unavailable(*_args):
        raise PayOSUnavailable('fixture timeout')
    result, attempt = _create(pilot, monkeypatch, unavailable)
    assert result['status'] == 'UNKNOWN' and result['checkout_url'] is None
    with sessions.begin() as db:
        order = db.get(Order, order_id)
        order.status = order.payment_status = order.payment.status = 'CANCELLED'
    def query(method, path, data, _headers):
        assert (method, path, data) == ('GET', f"/v2/payment-requests/{attempt['reference']}", None)
        return signed(key, dict(id='a'*32, orderCode=int(attempt['reference']), amount=125000,
                                amountPaid=125000, amountRemaining=0, status='PAID',
                                transactions=[{'reference': 'bank-late', 'amount': 125000}]))
    monkeypatch.setattr(payos_routes, 'gateway', lambda: PayOSCheckout('fixture', 'fixture', key, transport=query))
    with sessions() as db:
        view = payos_routes.reconcile(order_id, db.get(User, admin_id), db)
        assert view['requires_review'] and view['status'] == 'UNKNOWN'
        assert db.get(Order, order_id).payment.status == 'CANCELLED'
    import psycopg
    _, connection, down = pg
    with pytest.raises(psycopg.errors.RaiseException):
        connection.execute(down)
    connection.execute('ROLLBACK')
    assert connection.execute('SELECT count(*) FROM external_payment_receipts').fetchone()[0] >= 1
