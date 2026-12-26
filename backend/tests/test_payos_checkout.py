from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4
import json
import os
import secrets

import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.api import payos_routes, routes
from app.auth import create_token
from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import (
    Cart, CartItem, CustomerAddress, DeliveryJob, DeliverySlot, DeliveryZone, DriverProfile, Order, Product,
    ProductVariant, Seller, Shop, User, Voucher, VoucherRedemption, WalletTransaction,
)
from app.schemas import CheckoutIn
from app.services.driver_service import dispatch_pickup_verified, prepare_live_dispatch
from app.services.payment_attempts import create_payos_attempt, payos_attempt, payos_routing_quote, record_payos_receipt
from app.services.payment_providers import PaymentIntent, PaymentObservation, PaymentProtocolError, PaymentStatus
from app.services.payos import (PayOSAmountMismatch, PayOSCheckout, PayOSPayout, PayOSUnavailable,
                                _account_name, decode_payload, payout_sign_data, sign_data)
from app.services.road_distance_service import MotorcycleRoute, RoadDistanceError
from app.services.routing_location_service import created_routing_proof, location_fingerprint, review_location
from app.services import payos_description, payos_lookup, payos_orders, wallet_funding
from app import staging_payments_migration as migration


LINK = 'c' * 32


def signed(key, data):
    return {'code': '00', 'success': True, 'data': data, 'signature': sign_data(key, data)}


def create_response(key, data, link=LINK):
    return signed(key, dict(orderCode=data['orderCode'], amount=data['amount'], status='PENDING', currency='VND',
                            paymentLinkId=link, checkoutUrl=f'https://pay.payos.vn/web/{link}',
                            qrCode='00020101021238570010'))


@pytest.mark.parametrize('mode', ['TEST', 'LIVE'])
def test_unmatched_callback_cannot_ack_commercial_live_payment(monkeypatch, mode):
    db = SimpleNamespace(rollback=lambda: pytest.fail('Valid notification should not roll back'))
    key = secrets.token_hex(16)
    monkeypatch.setattr(payos_routes, 'settings', SimpleNamespace(commercial_live=True, commercial_data_mode=mode))
    monkeypatch.setattr(payos_routes, 'operational_guard', lambda: False)
    monkeypatch.setattr(payos_routes, '_require_order_ledger', lambda _: None)
    monkeypatch.setattr(payos_routes, 'gateway', lambda: PayOSCheckout('fixture', 'fixture', key))
    monkeypatch.setattr(payos_routes.payment_policy, 'mock_reconciliation_available', lambda _: False)
    monkeypatch.setattr(payos_routes.limited_payos, 'configured', lambda: False)
    monkeypatch.setattr(payos_routes.funding, 'schema_exists', lambda _: False)
    monkeypatch.setattr(payos_routes, 'payos_attempt_by_code', lambda *_: None)
    payload = json.dumps(signed(key, dict(orderCode=1000000000000, amount=66200,
        currency='VND', paymentLinkId=LINK, code='00', reference='fixture-pay-ref'))).encode()
    if mode == 'TEST':
        assert payos_routes._receive_notification(payload, db) is None
    else:
        with pytest.raises(HTTPException) as rejected:
            payos_routes._receive_notification(payload, db)
        assert rejected.value.status_code == 503
        assert rejected.value.detail == 'PAYMENT_REFERENCE_NOT_FOUND'
        assert rejected.value.headers == {'Retry-After': '60'}


@pytest.mark.parametrize('changes', [{}, {'amount': 66201}, {'currency': 'USD'}, {'reference': ''}])
def test_early_callback_validated_before_retry_even_without_test_inbox(monkeypatch, changes):
    key = secrets.token_hex(16)
    adapter = PayOSCheckout('fixture', 'fixture', key)
    intent = PaymentIntent('1000000000000', 'fixture', 66200)
    data = dict(orderCode=int(intent.reference), amount=intent.amount_vnd,
                currency='VND', paymentLinkId=LINK, code='00', reference='fixture-pay-ref') | changes
    monkeypatch.setattr(payos_routes.financial_ledger_w03, 'active', lambda _: False)
    db = SimpleNamespace(commit=lambda: pytest.fail('Unbound callback must not commit'))
    if 'currency' in changes or 'reference' in changes:
        with pytest.raises(PaymentProtocolError):
            payos_routes._keep_early_callback(db, adapter, signed(key, data), data, intent)
    else:
        assert payos_routes._keep_early_callback(db, adapter, signed(key, data), data, intent) is None


def test_sdk_wire_format_and_duplicate_json_rejected():
    key = secrets.token_hex(16)
    import hmac
    raw = 'empty=&transactions=[{"amount":4,"reference":"A"},{"amount":1,"reference":"B"}]'.encode()
    assert sign_data(key, {'transactions': [{'reference': 'A', 'amount': 4}, {'amount': 1, 'reference': 'B'}],
                           'empty': 'null'}) == hmac.digest(key.encode(), raw, 'sha256').hex()
    with pytest.raises(PaymentProtocolError):
        decode_payload(b'{"data":{"amount":1,"amount":9}}')


@pytest.mark.parametrize('prefix', ['AFD', 'AFV', 'AFS'])
def test_payos_link_and_reconciliation_wire_contract(prefix):
    key = secrets.token_hex(16)
    client, api_key = secrets.token_hex(16), secrets.token_hex(16)
    intent = PaymentIntent('1000000000000', 'fixture', 125000, LINK, 1900000000)

    def transport(method, path, data, headers):
        assert headers['x-client-id'] == client and headers['x-api-key'] == api_key
        assert headers['User-Agent'].startswith('AI-FLOWER/') and 'https://aiflower.id.vn' in headers['User-Agent']
        if method == 'POST':
            assert path == '/v2/payment-requests'
            assert data['expiredAt'] == intent.expires_at
            assert data['description'] == prefix + '000000'
            assert data['signature'] == sign_data(key, {k: v for k, v in data.items() if k not in {'signature', 'expiredAt'}})
            return create_response(key, data)
        assert (method, path) == ('GET', f'/v2/payment-requests/{intent.reference}')
        return signed(key, dict(id=LINK, orderCode=int(intent.reference), amount=intent.amount_vnd,
                                amountPaid=intent.amount_vnd, amountRemaining=0, status='PAID',
                                transactions=[{'reference': 'transfer-1', 'amount': intent.amount_vnd}]))

    adapter = PayOSCheckout(client, api_key, key, 'https://frontend.example.com/orders/1/payment', transport,
                            description_prefix=prefix)
    assert adapter.create(intent).provider_link_id == LINK
    assert adapter.query(intent).transaction_id == 'transfer-1'
    assert api_key not in repr(adapter) and key not in repr(adapter)


def fixture_qr(purpose, amount_vnd=None):
    from binascii import crc_hqx

    def tlv(tag, value):
        return tag + f'{len(value):02}' + value

    account = tlv('01', '0123456789')
    merchant = tlv('00', 'A000000727') + tlv('01', account)
    amount = tlv('53', '704') + tlv('54', str(amount_vnd)) if amount_vnd is not None else ''
    qr = tlv('00', '01') + tlv('38', merchant) + amount + tlv('62', tlv('08', purpose)) + '6304'
    return qr + f'{crc_hqx(qr.encode(), 0xFFFF):04X}'


def test_description_range_legacy_qr_and_no_wrapping():
    codec = payos_description
    start, end = codec.REFERENCE_START, codec.REFERENCE_END
    for prefix in codec.PREFIXES:
        for reference in (start, start + 1, start + 35, start + 36, end - 1):
            value = codec.payment_description(reference, prefix)
            assert len(value) == 9 and codec.reference_from_code(value) == reference
        assert codec.payment_description(end - 1, prefix) == prefix + 'ZZZZZZ'
        for invalid in (start - 1, end, end + 1, True, str(start) + '.0'):
            with pytest.raises(codec.PaymentDescriptionRangeError):
                codec.payment_description(invalid, prefix)

    qr = fixture_qr('AI FLOWER')
    assert codec.qr_fields(qr) == ('AI FLOWER', '0123456789')
    assert codec.qr_fields(qr.replace('AI FLOWER', 'OTHER REF')) == (None, None)
    assert codec.payment_lookup_fields(93, 'AFD', qr) == {'transaction_code': None, 'transfer_description': 'AI FLOWER'}


def test_multiple_transfers_to_a_payment_link_require_review():
    key = secrets.token_hex(16)
    intent = PaymentIntent('93', 'fixture', 125000, LINK)
    adapter = PayOSCheckout('fixture', 'fixture', key, transport=lambda *_: signed(key, dict(
        id=LINK, orderCode=93, amount=125000, amountPaid=125000, amountRemaining=0, status='PAID',
        transactions=[{'reference': 'a', 'amount': 62500}, {'reference': 'b', 'amount': 62500}],
    )))
    with pytest.raises(PaymentProtocolError):
        adapter.query(intent)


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


def test_signed_matching_link_and_order_with_wrong_amount_raises_for_review():
    key = secrets.token_hex(16)
    intent = PaymentIntent('93', 'fixture', 125000, LINK)
    transfer = dict(orderCode=93, amount=50000, paymentLinkId=LINK, reference='transfer-1', currency='VND', code='00')
    adapter = PayOSCheckout('fixture', 'fixture', key)
    with pytest.raises(PayOSAmountMismatch) as mismatch:
        adapter.verify_notification(intent, signed(key, transfer))
    assert (mismatch.value.transaction_id, mismatch.value.amount_vnd) == ('transfer-1', 50000)
    with pytest.raises(PaymentProtocolError, match='Unbound'):
        adapter.verify_notification(intent, signed(key, dict(transfer, paymentLinkId='a' * 32)))


@pytest.mark.parametrize('verified_route', [True, False])
def test_commercial_payos_confirmed_express_starts_sla_even_during_routing_review(monkeypatch, verified_route):
    monkeypatch.setattr(settings, 'app_env', 'commercial_live')
    proof = {'pickup_revision': 'pickup', 'destination_revision': 'destination', 'address_id': 1}
    monkeypatch.setattr(payos_orders, 'payos_routing_quote', lambda *_: proof)
    monkeypatch.setattr(payos_orders, 'verified_payos_route', lambda *_: verified_route)
    monkeypatch.setattr(payos_orders, 'payos_review_required', lambda *_: False)
    monkeypatch.setattr(payos_orders, 'record_payos_receipt', lambda *_: True)
    monkeypatch.setattr(payos_orders, 'record_observation', lambda *_: True)
    monkeypatch.setattr(payos_orders, 'ensure_delivery_job', lambda *_, **__: None)
    payment = SimpleNamespace(method='PAYOS', status='PENDING', amount=Decimal('125000'))
    delivery = SimpleNamespace(delivery_type='EXPRESS')
    parcel = SimpleNamespace(id=38, status='PENDING', delivery=delivery)
    captures = []
    monkeypatch.setattr(payos_orders.loyalty_checkout, 'close_parcel',
                        lambda db, order, parcel_id, *, capture: captures.append((order.id, parcel_id, capture)))
    order = SimpleNamespace(id=1, customer_id=1, payment=payment, seller_orders=[parcel], status='PENDING_PAYMENT',
                            total_amount=payment.amount, requested_delivery_date=date.today() + timedelta(days=2),
                            requested_time_slot='17:00-18:00')
    attempt = dict(id=uuid4(), reference='93', status='PENDING', amount_vnd=125000,
                   expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))

    payos_orders.apply_observation(None, order, attempt, PaymentObservation(PaymentStatus.PAID, 'transfer-1'))

    assert captures == [(order.id, parcel.id, True)]
    assert order.status == 'CONFIRMED'
    assert delivery.status == ('WAITING_FOR_DRIVER' if verified_route else 'ROUTING_REVIEW')
    assert delivery.sla_started_at == order.confirmed_at
    assert delivery.sla_deadline_at == order.confirmed_at + timedelta(minutes=120)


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
                                  'wrong_customer', 'disabled', 'reconciliation_disabled', 'unsafe_app_env', 'old_schema'])
def test_payos_requires_staging_identity_and_approved_customer(case, railway_identity, monkeypatch):
    for name, value in {'app_env': 'production', 'payos_enabled': True, 'payos_reconciliation_enabled': True,
                        'payos_client_id': SecretStr('fixture'), 'payos_api_key': SecretStr('fixture'),
                        'payos_checksum_key': SecretStr('fixture'), 'payos_frontend_origin': 'https://fixture.example',
                        'recovery_mode': False, 'payos_pilot_customer_ids': [5]}.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(payos_orders, 'payos_schema_exists', lambda _: True)
    monkeypatch.setattr(payos_orders, 'payos_routing_schema_exists', lambda _: case != 'old_schema')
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
            CREATE ROLE flower_commercial_api NOLOGIN;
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
            Base.metadata.create_all(conn, tables=[table for table in Base.metadata.sorted_tables
                                                   if not table.name.startswith('crm_')])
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
            routing_down = (migrations / '20261123_payos_routing_quote.down.sql').read_text()
            with sessionmaker(engine)() as db:
                assert payos_routing_quote(db, 1) is None
            migration.run_payos_migration(migrator, routing=True)
            migration_connection.execute(routing_down)
            migration.run_payos_migration(migrator, routing=True)
            with pytest.raises(migration.MigrationError, match='already been applied'):
                migration.run_payos_migration(migrator, routing=True)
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
    monkeypatch.setattr(settings, 'road_distance_provider', 'vietmap')
    monkeypatch.setattr(routes, '_road_distance_provider', FixtureRoad)
    with sessions.begin() as db:
        buyer, stranger, seller_user, admin = [User(email=f'{secrets.token_hex(8)}@example.com', full_name='Fixture',
                                                 password_hash='fixture', status='ACTIVE', role=role)
                                               for role in ('CUSTOMER', 'CUSTOMER', 'SELLER', 'ADMIN')]
        db.add_all([buyer, stranger, seller_user, admin]); db.flush()
        seller = Seller(user_id=seller_user.id, business_name='Fixture seller')
        db.add(seller); db.flush()
        shop = Shop(seller_id=seller.id, name='Fixture shop', city='Hà Nội', address='12 Fixture pickup',
                    latitude=21.03, longitude=105.85, express_enabled=True)
        db.add(shop); db.flush()
        address = CustomerAddress(customer_id=buyer.id, recipient_name='Fixture', recipient_phone='0900000000',
                                  city='Hà Nội', address='Fixture address', latitude=21.04, longitude=105.86)
        product = Product(shop_id=shop.id, name='Fixture flowers', base_price=110000)
        cart = Cart(user_id=buyer.id)
        db.add_all([address, product, cart, DeliveryZone(shop_id=shop.id, zone_name='Fixture', radius_km=10),
                    DeliverySlot(shop_id=shop.id, time_slot='17:00-18:00', is_active=True, capacity=2)])
        db.flush()
        variant = ProductVariant(product_id=product.id, name='Fixture bouquet', price=110000, stock_quantity=2)
        db.add(variant); db.flush()
        db.add(CartItem(cart_id=cart.id, product_id=product.id, variant_id=variant.id, quantity=1))
        buyer_id, stranger_id, admin_id, shop_id, address_id = buyer.id, stranger.id, admin.id, shop.id, address.id
    monkeypatch.setattr(settings, 'payos_pilot_customer_ids', [buyer_id, stranger_id])
    with sessions() as db:
        for kind, model, key_id in (('shop', Shop, shop_id), ('customer-address', CustomerAddress, address_id)):
            location = db.get(model, key_id)
            review_location(db, db.get(User, admin_id), kind, key_id,
                            confirmation=(location_fingerprint(kind, location), 'Synthetic routing fixture'))
        day = date.today() + timedelta(days=2)
        buyer = db.get(User, buyer_id)
        quote = routes.delivery_quote(delivery_type='EXPRESS', address_id=address_id, delivery_date=day, user=buyer, db=db)
        assert quote['eligible'] and quote['total_amount'] == 125000
        request = CheckoutIn(address_id=address_id, recipient_name='Fixture', recipient_phone='0900000000',
                             shipping_address='Fixture address', requested_delivery_date=day, delivery_type='EXPRESS',
                             payment_method='PAYOS', expected_total=quote['total_amount'],
                             delivery_quote_token=quote['delivery_quote_token'])
        order = routes.checkout(request, Response(), buyer, db, 'payos-routing-fixture')
        assert order.seller_orders[0].delivery.job is None and payos_routing_quote(db, order.id)
        return sessions, key, (order.id, buyer_id, stranger_id, admin_id)


class FixtureRoad:
    def route(self, *coordinates, departure_at=None):
        return MotorcycleRoute(coordinates[:2], coordinates[2:], Decimal(2000), Decimal(780),
                               'VIETMAP', datetime.now(timezone.utc))


def _create(pilot, monkeypatch, transport=None):
    sessions, key, (order_id, buyer_id, _, _) = pilot
    calls = []

    def mock_transport(method, path, data, headers):
        calls.append(method)
        return transport(method, path, data, headers) if transport else create_response(key, data)

    monkeypatch.setattr(payos_routes, 'gateway', lambda *_: PayOSCheckout('fixture', 'fixture', key,
                       f'https://frontend.example.com/orders/{order_id}/payment', mock_transport))
    barrier = Barrier(2, timeout=10)

    def request(_):
        with sessions() as db:
            buyer = db.get(User, buyer_id)
            barrier.wait()
            return payos_routes.create_link(order_id, Response(), buyer, db)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(request, range(2)))
    assert calls == ['POST']
    assert all(reply['status'] in ('PENDING', 'UNKNOWN') for reply in replies)
    with sessions() as db:
        attempt = payos_attempt(db, order_id)
        current = payos_orders.payment_view(db, db.get(Order, order_id), attempt, can_create=True)
        return current, attempt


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
    with sessions() as db, pytest.raises(HTTPException) as wrong:
        wrong_link = dict(event, paymentLinkId='b' * 32)
        payos_routes._receive_notification(json.dumps(signed(key, wrong_link)).encode(), db)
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
        delivery = order.seller_orders[0].delivery
        assert created_routing_proof(db, delivery.job.id).items() >= payos_routing_quote(db, order_id).items()
        assert dispatch_pickup_verified(db, delivery.job, delivery)
        assert db.scalar(select(func.count(DeliveryJob.id)).where(DeliveryJob.delivery_id == order.seller_orders[0].delivery.id)) == 1
        assert db.execute(text('SELECT disposition FROM external_payment_receipts WHERE attempt_id=:id'), {'id': attempt['id']}).scalars().all() == ['APPLIED']
        assert db.scalar(select(func.count(WalletTransaction.id))) == 0
        with pytest.raises(HTTPException, match='PAYOS_REFUND_RECONCILIATION_REQUIRED'):
            routes._cancel_parcel(db, order, order.seller_orders[0], buyer_id, 'fixture')

    class UnavailableRoad:
        calls = 0

        def route(self, *_args, **_kwargs):
            self.calls += 1
            raise RoadDistanceError('DISTANCE_UNAVAILABLE')

    with sessions.begin() as db:
        driver_user = User(email=f'{uuid4().hex}@example.com', full_name='Fixture driver', password_hash='fixture',
                           role='DRIVER')
        db.add(driver_user)
        db.flush()
        driver = DriverProfile(user_id=driver_user.id, full_name='Fixture driver', phone='0900000001',
                               status='AVAILABLE', current_lat=Decimal('21.02'), current_lng=Decimal('105.84'))
        db.add(driver)
        db.flush()
        driver_id = driver.id
    with sessions() as db:
        delivery = db.get(Order, order_id).seller_orders[0].delivery
        driver = db.get(DriverProfile, driver_id)
        unavailable = UnavailableRoad()
        assert prepare_live_dispatch(db, delivery.job, driver, unavailable) is None
        assert unavailable.calls and delivery.job.driver_id is None and delivery.job.status == 'CREATED'
        assert delivery.seller_order.order.payment.status == 'PAID'
        assert prepare_live_dispatch(db, delivery.job, driver, FixtureRoad()) is not None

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


def test_pg_duplicate_webhook_races_with_seller_settlement(pilot, monkeypatch):
    import json
    from threading import Barrier
    from concurrent.futures import ThreadPoolExecutor
    from app.models import SellerSettlement
    from app.services import financial_reconciliation as reconciliation
    from app.services import seller_finance_service as finance

    sessions, key, (order_id, buyer_id, _, admin_id) = pilot
    # The provider link identifier is globally unique across the reused PG
    # fixture database, so isolate this test from links created by other tests.
    link = secrets.token_hex(16)
    result, attempt = _create(pilot, monkeypatch,
                              transport=lambda method, path, data, headers: create_response(key, data, link))
    event = dict(orderCode=int(attempt['reference']), amount=125000, currency='VND', paymentLinkId=link,
                 code='00', reference='settlement-race-' + secrets.token_hex(8))
    body = json.dumps(signed(key, event)).encode()
    with sessions() as db:
        payos_routes._receive_notification(body, db)
    with sessions.begin() as db:
        order = db.get(Order, order_id)
        parcel = order.seller_orders[0]
        parcel.status = order.status = parcel.delivery.status = parcel.delivery.job.status = 'DELIVERED'
        parcel.delivery.job.delivered_at = finance.utc_now()
        seller_id, parcel_id = parcel.seller_id, parcel.id
        shipping_fee, paid_amount = Decimal(parcel.delivery.delivery_fee), Decimal(order.total_amount)

    for name, value in {'seller_finance_enabled': True, 'financial_reconciliation_enabled': True,
                        'financial_admin_user_ids': {admin_id}}.items():
        monkeypatch.setattr(settings, name, value)
    barrier = Barrier(2, timeout=15)

    def duplicate_webhook():
        with sessions() as db:
            barrier.wait()
            payos_routes._receive_notification(body, db)
        return 'WEBHOOK'

    def settlement():
        with sessions() as db:
            barrier.wait()
            try:
                row = finance.reconcile_parcel(db, parcel_id, admin_id, 'PLATFORM', 'race-settlement-proof',
                    shipping_fee, paid_amount)
                db.commit()
                return row.seller_order_id
            except HTTPException as exc:
                db.rollback()
                return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [future.result(timeout=30) for future in
                   (pool.submit(duplicate_webhook), pool.submit(settlement))]
    assert results[0] == 'WEBHOOK' and results[1] == parcel_id
    with sessions() as db:
        assert db.scalar(select(func.count(SellerSettlement.seller_order_id)).where(
            SellerSettlement.seller_order_id == parcel_id)) == 1
        assert db.scalar(select(func.count(WalletTransaction.id)).where(
            WalletTransaction.tx_type == finance.CREDIT,
            WalletTransaction.reference_id == str(parcel_id))) == 1
        assert db.get(Order, order_id).payment.status == 'PAID'
        assert finance.seller_summary(db, db.get(Seller, seller_id))['reconciliation_difference'] == '0.00'

def test_pg_signed_wrong_amount_records_review_without_settling(pilot, monkeypatch):
    import json

    sessions, key, (order_id, buyer_id, _, _) = pilot
    link = secrets.token_hex(16)
    _, attempt = _create(pilot, monkeypatch, lambda _method, _path, data, _headers: create_response(key, data, link))
    transfer = dict(orderCode=int(attempt['reference']), amount=50000, currency='VND', paymentLinkId=link,
                    code='00', reference='wrong-amount-' + secrets.token_hex(10))
    matching_transfer = dict(transfer, amount=125000, reference='exact-amount-' + secrets.token_hex(10))
    for event in (transfer, transfer, matching_transfer):
        with sessions() as db:
            payos_routes._receive_notification(json.dumps(signed(key, event)).encode(), db)

    with sessions() as db:
        order = db.get(Order, order_id)
        view = payos_routes.get_status(order_id, Response(), db.get(User, buyer_id), db)
        assert view['requires_review'] and view['status'] == 'UNKNOWN' and view['checkout_url'] is None
        assert (order.status, order.payment.status) == ('PENDING_PAYMENT', 'PENDING')
        assert order.seller_orders[0].delivery.job is None
        receipts = db.execute(text('''
            SELECT amount_vnd, disposition FROM public.external_payment_receipts
            WHERE attempt_id = :id ORDER BY amount_vnd
        '''), {'id': attempt['id']}).all()
        assert receipts == [(50000, 'REVIEW'), (125000, 'REVIEW')]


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


@pytest.mark.parametrize('response_lost', [False, True])
def test_pg_direct_cancel_requires_reconciliation_once_payos_attempt_exists(pilot, monkeypatch, response_lost):
    sessions, key, (order_id, buyer_id, _, _) = pilot
    link = uuid4().hex

    def transport(_method, _path, data, _headers):
        if response_lost:
            raise PayOSUnavailable('Synthetic lost response')
        return create_response(key, data, link)

    _, attempt = _create(pilot, monkeypatch, transport)
    assert attempt['status'] == ('UNKNOWN' if response_lost else 'PENDING')
    assert bool(attempt['provider_link_id']) is not response_lost
    with sessions() as db, pytest.raises(HTTPException) as rejected:
        routes.cancel_order(order_id, db.get(User, buyer_id), db)
    assert rejected.value.status_code == 409
    with sessions() as db:
        order = db.get(Order, order_id)
        assert order.status == 'PENDING_PAYMENT'
        assert order.payment.status == 'PENDING'
        assert not order.items[0].inventory_reservation.get('released', False)
        assert db.get(ProductVariant, order.items[0].variant_id).stock_quantity == 1
        assert payos_attempt(db, order_id)['status'] == attempt['status']


def test_pg_direct_cancel_unissued_payos_order_releases_reservation(pilot):
    sessions, _, (order_id, buyer_id, _, _) = pilot
    with sessions() as db:
        assert payos_attempt(db, order_id) is None
        order = routes.cancel_order(order_id, db.get(User, buyer_id), db)
        assert order.status == order.payment.status == 'CANCELLED'
        assert order.items[0].inventory_reservation['released']
        assert db.get(ProductVariant, order.items[0].variant_id).stock_quantity == 2


def test_pg_direct_cancel_cannot_race_a_paid_payos_callback(pilot, monkeypatch):
    sessions, key, (order_id, buyer_id, _, _) = pilot
    link = uuid4().hex
    _, attempt = _create(pilot, monkeypatch, lambda _method, _path, data, _headers: create_response(key, data, link))
    transfer = 'bank-' + secrets.token_hex(10)
    event = dict(orderCode=int(attempt['reference']), amount=125000, currency='VND', paymentLinkId=link,
                 code='00', reference=transfer)
    body = json.dumps(signed(key, event)).encode()
    barrier = Barrier(2, timeout=10)

    def cancel():
        with sessions() as db:
            buyer = db.get(User, buyer_id)
            barrier.wait()
            with pytest.raises(HTTPException) as rejected:
                routes.cancel_order(order_id, buyer, db)
            assert rejected.value.status_code == 409

    def receive():
        with sessions() as db:
            barrier.wait()
            payos_routes._receive_notification(body, db)

    with ThreadPoolExecutor(max_workers=2) as pool:
        cancel_result, receive_result = pool.submit(cancel), pool.submit(receive)
        cancel_result.result(timeout=20)
        receive_result.result(timeout=20)
    with sessions() as db:
        order = db.get(Order, order_id)
        assert order.status == 'CONFIRMED'
        assert order.payment.status == 'PAID'
        assert not order.items[0].inventory_reservation.get('released', False)
        assert db.execute(text(
            'SELECT disposition FROM public.external_payment_receipts WHERE attempt_id=:id'
        ), {'id': attempt['id']}).scalars().all() == ['APPLIED']


def test_pg_verified_unpaid_cancellation_releases_inventory_once(pilot, monkeypatch):
    sessions, key, (order_id, _, _, _) = pilot
    link = uuid4().hex
    _, attempt = _create(pilot, monkeypatch, lambda _method, _path, data, _headers: create_response(key, data, link))

    def transport(method, _path, _data, _headers):
        assert method == "GET"
        return signed(key, dict(id=link, orderCode=int(attempt["reference"]), amount=125000,
                                amountPaid=0, amountRemaining=125000, status="CANCELLED"))

    provider = PayOSCheckout("fixture", "fixture", key, transport=transport)
    observation = provider.query(payos_orders.intent_of(attempt))
    barrier = Barrier(2, timeout=10)

    def reconcile(_):
        with sessions.begin() as db:
            barrier.wait()
            order = payos_orders.lock_order(db, order_id)
            current = payos_attempt(db, order_id, lock=True)
            payos_orders.apply_observation(db, order, current, observation)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(reconcile, range(2)))
    with sessions() as db:
        order = db.get(Order, order_id)
        assert order.status == order.payment_status == order.payment.status == "CANCELLED"
        assert order.seller_orders[0].status == "CANCELLED"
        assert order.items[0].inventory_reservation["released"]
        assert db.get(ProductVariant, order.items[0].variant_id).stock_quantity == 2
        assert payos_attempt(db, order_id)["status"] == "CANCELLED"
        assert db.scalar(select(func.count(WalletTransaction.id)).where(
            WalletTransaction.reference_id == str(order_id))) == 0


def test_pg_voucher_quota_cannot_be_used_twice_at_checkout(pilot):
    sessions, _, (existing_id, buyer_id, second_id, admin_id) = pilot
    code = "QUOTA-" + uuid4().hex[:10].upper()
    requests = {}
    with sessions.begin() as db:
        existing = db.get(Order, existing_id)
        variant = db.get(ProductVariant, existing.items[0].variant_id)
        variant.stock_quantity = 8
        slot = db.scalar(select(DeliverySlot).where(DeliverySlot.shop_id == existing.items[0].shop_id))
        slot.capacity = 5
        db.add(Voucher(code=code, name="Fixture quota", discount_type="FIXED", discount_value=1000, usage_limit=1))
        original = db.scalar(select(CustomerAddress).where(CustomerAddress.customer_id == buyer_id))
        address = CustomerAddress(customer_id=second_id, recipient_name=original.recipient_name,
            recipient_phone=original.recipient_phone, city=original.city, address=original.address,
            latitude=original.latitude, longitude=original.longitude)
        cart = Cart(user_id=second_id)
        db.add_all((address, cart))
        db.flush()
        carts = {buyer_id: db.scalar(select(Cart.id).where(Cart.user_id == buyer_id)), second_id: cart.id}
        for cart_id in carts.values():
            db.add(CartItem(cart_id=cart_id, product_id=variant.product_id, variant_id=variant.id, quantity=1))
        address_ids = {buyer_id: original.id, second_id: address.id}
        day = existing.requested_delivery_date
    with sessions() as db:
        review_location(db, db.get(User, admin_id), "customer-address", address_ids[second_id], confirmation=(
            location_fingerprint("customer-address", db.get(CustomerAddress, address_ids[second_id])),
            "Synthetic voucher concurrency"))
        for customer_id, address_id in address_ids.items():
            quote = routes.delivery_quote(delivery_type="EXPRESS", address_id=address_id, delivery_date=day,
                voucher_code=code, user=db.get(User, customer_id), db=db)
            assert quote["total_amount"] == 124000
            requests[customer_id] = CheckoutIn(address_id=address_id, recipient_name="Fixture",
                recipient_phone="0900000000", shipping_address="Fixture address", requested_delivery_date=day,
                delivery_type="EXPRESS", payment_method="COD", voucher_code=code,
                expected_total=quote["total_amount"], delivery_quote_token=quote["delivery_quote_token"])
    barrier = Barrier(2, timeout=10)

    def checkout(customer_id):
        with sessions() as db:
            buyer = db.get(User, customer_id)
            barrier.wait()
            try:
                order = routes.checkout(requests[customer_id], Response(), buyer, db, "one-quota")
            except HTTPException as failure:
                assert failure.status_code == 400 and failure.detail == "Voucher đã hết lượt sử dụng"
                return None
            return order.id

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(checkout, (buyer_id, second_id)))
    accepted, = [order_id for order_id in results if order_id]
    with sessions() as db:
        voucher = db.scalar(select(Voucher).where(Voucher.code == code))
        assert voucher.used_count == 1
        redemption, = db.scalars(select(VoucherRedemption).where(VoucherRedemption.voucher_id == voucher.id)).all()
        assert redemption.order_id == accepted and redemption.discount_amount == 1000
        order = db.get(Order, accepted)
        assert order.total_amount == order.payment.amount == order.seller_orders[0].subtotal + order.delivery_fee == 124000


def test_pg_expired_webhook_and_admin_replay_only_record_one_review_receipt(pilot, monkeypatch):
    sessions, key, (order_id, buyer_id, _, admin_id) = pilot
    link = 'd' * 32
    result, attempt = _create(pilot, monkeypatch, lambda _method, _path, data, _headers: create_response(key, data, link))
    assert result['status'] == 'PENDING'

    class AfterExpiry(datetime):
        @classmethod
        def now(cls, tz=None):
            return (attempt['expires_at'] + timedelta(seconds=1)).astimezone(tz or timezone.utc)

    monkeypatch.setattr(payos_orders, 'datetime', AfterExpiry)
    transaction_id = 'expired-webhook-' + secrets.token_hex(10)
    paid = dict(orderCode=int(attempt['reference']), amount=125000, currency='VND',
                paymentLinkId=link, code='00', reference=transaction_id)

    def transport(method, path, data, _headers):
        assert (method, path, data) == ('GET', f"/v2/payment-requests/{attempt['reference']}", None)
        return signed(key, dict(id=link, orderCode=int(attempt['reference']), amount=125000,
                                amountPaid=125000, amountRemaining=0, status='PAID',
                                transactions=[{'reference': transaction_id, 'amount': 125000}]))

    def session():
        with sessions() as db:
            yield db

    monkeypatch.setattr(payos_routes, 'gateway', lambda *_: PayOSCheckout('fixture', 'fixture', key, transport=transport))
    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    with sessions() as db:
        buyer_headers = {"Authorization": f"Bearer {create_token(db.get(User, buyer_id))}"}
        admin_headers = {"Authorization": f"Bearer {create_token(db.get(User, admin_id))}"}
    with closing(TestClient(app)) as client:
        status_url = f'/api/v1/orders/{order_id}/payments/payos'
        expired = client.get(status_url, headers=buyer_headers)
        assert expired.status_code == 200
        assert expired.json() == {'status': 'EXPIRED', 'can_create': False, 'checkout_url': None,
                                  'qr_payload': None, 'requires_review': False, 'routing_review': False,
                                  'transaction_code': payos_description.payment_description(paid['orderCode'], 'AFD'),
                                  'transfer_description': None}
        webhook_url = '/api/v1/payments/payos/webhook'
        tampered = signed(key, paid)
        tampered['data'] = {**paid, 'amount': 124999}
        assert client.post(webhook_url, json=tampered).status_code == 400
        assert client.post(webhook_url, json=signed(key, {**paid, 'amount': 0})).status_code == 400
        assert client.post(webhook_url, json=signed(key, {**paid, 'orderCode': paid['orderCode'] + 10000})).status_code == 204
        assert client.get(status_url, headers=buyer_headers).json()['status'] == 'EXPIRED'
        for _ in range(2):
            assert client.post(webhook_url, json=signed(key, paid)).status_code == 204
        reconcile_url = f'/api/v1/admin/orders/{order_id}/payments/payos/reconcile'
        assert client.post(reconcile_url, headers=buyer_headers).status_code == 403
        reconciled = client.post(reconcile_url, headers=admin_headers)
        assert reconciled.status_code == 200
        assert reconciled.json()['requires_review'] and reconciled.json()['status'] == 'UNKNOWN'
    with sessions() as db:
        order = db.get(Order, order_id)
        assert (order.status, order.payment.status, order.payment.paid_at) == ('PENDING_PAYMENT', 'PENDING', None)
        assert order.seller_orders[0].delivery.job is None
        assert db.execute(text('SELECT disposition FROM external_payment_receipts WHERE attempt_id=:id'),
                          {'id': attempt['id']}).scalars().all() == ['REVIEW']


@pytest.mark.parametrize('changed', ['recipient', 'shop', 'revoked', 'legacy'])
def test_pg_paid_order_waits_for_routing_review_when_checkout_proof_is_stale(pilot, pg, monkeypatch, changed):
    import json

    sessions, key, (order_id, _, _, admin_id) = pilot
    link = uuid4().hex
    _, attempt = _create(pilot, monkeypatch, lambda _method, _path, data, _headers: create_response(key, data, link))
    with sessions() as db:
        wallet_transactions_before = db.scalar(select(func.count(WalletTransaction.id)))
    with sessions.begin() as db:
        proof = dict(payos_routing_quote(db, order_id))
        if changed == 'recipient':
            db.get(CustomerAddress, proof['address_id']).address = 'Different recipient address'
        if changed == 'shop':
            db.get(Shop, proof['shop_id']).latitude = Decimal('21.05')
    if changed == 'revoked':
        with sessions() as db:
            review_location(db, db.get(User, admin_id), 'shop', proof['shop_id'], revoke=True)
    if changed == 'legacy':
        pg[1].execute('DELETE FROM public.payos_routing_quotes WHERE order_id = %s', (order_id,))

    event = dict(orderCode=int(attempt['reference']), amount=125000, currency='VND', paymentLinkId=link,
                 code='00', reference='route-review-' + uuid4().hex)
    raw = json.dumps(signed(key, event)).encode()
    for _ in range(2):
        with sessions() as db:
            payos_routes._receive_notification(raw, db)
    with sessions() as db:
        order = db.get(Order, order_id)
        parcel, = order.seller_orders
        delivery = parcel.delivery
        assert order.status == parcel.status == 'CONFIRMED'
        assert order.payment_status == order.payment.status == 'PAID'
        assert delivery.status == 'ROUTING_REVIEW' and delivery.job.status == 'CREATED'
        assert not dispatch_pickup_verified(db, delivery.job, delivery)
        assert not created_routing_proof(db, delivery.job.id)['pickup_revision']
        assert payos_orders.payment_view(db, order, payos_attempt(db, order_id), can_create=True)['routing_review']
        assert db.execute(text('SELECT disposition FROM external_payment_receipts WHERE attempt_id=:id'),
                          {'id': attempt['id']}).scalars().all() == ['APPLIED']
        assert db.scalar(select(func.count(WalletTransaction.id))) == wallet_transactions_before
        seller = db.get(User, db.get(Seller, parcel.seller_id).user_id)
        with pytest.raises(HTTPException, match='PAYOS_ROUTING_REVIEW_REQUIRED'):
            routes.update_seller_order(parcel.id, 'PREPARING', seller, db)
        db.rollback()

    if changed == 'shop':
        with sessions() as db:
            admin = db.get(User, admin_id)
            shop = db.get(Shop, proof['shop_id'])
            fingerprint = location_fingerprint('shop', shop)
            review_location(db, admin, 'shop', shop.id, confirmation=(fingerprint, 'Checked new pickup point'))
            delivery = db.get(Order, order_id).seller_orders[0].delivery
            assert not dispatch_pickup_verified(db, delivery.job, delivery)
            routes.admin_attest_legacy_routing(delivery.job.id, proof['address_id'], fingerprint,
                                               'Manually checked both delivery points', admin, db)
            assert delivery.status == 'WAITING_FOR_DRIVER' and dispatch_pickup_verified(db, delivery.job, delivery)
        routing_down = migration.ROUTING_MIGRATION_PATH.with_name('20261123_payos_routing_quote.down.sql')
        import psycopg
        with pytest.raises(psycopg.errors.RaiseException, match='retain signed routing proof'):
            pg[1].execute(routing_down.read_text())
        pg[1].execute('ROLLBACK')
def test_payout_signatures_use_url_encoded_values_and_sorted_keys():
    import hashlib
    import hmac

    key = 'payout-checksum'
    body = {'toAccountNumber': '0123456789', 'description': 'AI FLOWER rút tiền',
            'amount': 50_000, 'referenceId': 'AIFDRV123456', 'toBin': '970422'}
    expected_message = ('amount=50000&description=AI%20FLOWER%20r%C3%BAt%20ti%E1%BB%81n'
                        '&referenceId=AIFDRV123456&toAccountNumber=0123456789&toBin=970422')
    expected = hmac.new(key.encode(), expected_message.encode(), hashlib.sha256).hexdigest()
    assert payout_sign_data(key, body) == expected


def test_payout_create_and_query_bind_every_transfer_field():
    expected = {'referenceId': 'AIFDRV123456', 'amount': 50_000, 'toBin': '970422',
                'toAccountNumber': '0123456789', 'toAccountName': 'NGUYEN VAN A'}
    response = {'code': '00', 'data': {'id': 'payout_123456789', 'referenceId': expected['referenceId'],
        'transactions': [{'referenceId': expected['referenceId'], 'amount': expected['amount'],
            'toBin': expected['toBin'], 'toAccountNumber': expected['toAccountNumber'],
            'toAccountName': expected['toAccountName'], 'state': 'PROCESSING'}]}}
    calls = []

    def transport(method, path, payload, headers):
        calls.append((method, path, payload, headers))
        return response

    client = PayOSPayout('client', 'api', 'checksum', transport=transport)
    created = client.create(reference_id=expected['referenceId'], amount=expected['amount'],
        description='AI FLOWER driver withdrawal', to_bin=expected['toBin'],
        account_number=expected['toAccountNumber'], account_name=expected['toAccountName'],
        idempotency_key='aiflower-driver-123456')
    queried = client.query(created['id'], expected=expected)
    assert created['state'] == queried['state'] == 'PROCESSING'
    assert calls[0][0:2] == ('POST', '/v1/payouts')
    assert calls[0][3]['x-idempotency-key'] == 'aiflower-driver-123456'
    assert calls[0][3]['x-signature'] == payout_sign_data('checksum', calls[0][2])
    assert calls[1][0:2] == ('GET', '/v1/payouts/payout_123456789')


def test_payout_rejects_mismatched_destination_and_account_name():
    import pytest
    from app.services.payment_providers import PaymentProtocolError

    expected = {'referenceId': 'AIFDRV123456', 'amount': 50_000, 'toBin': '970422',
                'toAccountNumber': '0123456789', 'toAccountName': 'NGUYEN VAN A'}
    response = {'code': '00', 'data': {'id': 'payout_123456789', 'referenceId': expected['referenceId'],
        'transactions': [{'referenceId': expected['referenceId'], 'amount': expected['amount'],
            'toBin': expected['toBin'], 'toAccountNumber': '9999999999',
            'toAccountName': 'NGUYEN VAN A', 'state': 'SUCCEEDED'}]}}
    client = PayOSPayout('client', 'api', 'checksum', transport=lambda *_: response)
    with pytest.raises(PaymentProtocolError):
        client.query('payout_123456789', expected=expected)


def test_payout_account_name_match_accepts_vietnamese_diacritic_variants():
    assert _account_name('Đặng Thị Huyền Trang') == _account_name('DANG THI HUYEN TRANG')


def test_pg_concurrent_order_and_wallet_codes_bind_each_receipt_to_one_payment(pilot, pg, monkeypatch):
    import json
    from fastapi import FastAPI
    from app.auth import current_user
    from app.models import Wallet
    from app.services.payment_attempts import bind_payos_link

    sessions, key, (order_id, buyer_id, second_customer_id, admin_id) = pilot
    _, migration_connection, _ = pg
    migrations = Path(__file__).resolve().parents[1] / 'migrations'
    for name in ('20261129_customer_wallet_funding', '20261201_crm_core',
                 '20261204_commercial_loyalty_lots', '20261205_commercial_loyalty_checkout'):
        migration_connection.execute((migrations / f'{name}.up.sql').read_text(encoding='utf-8'))
    amount = 125000
    with sessions.begin() as db:
        shop_id = db.get(Order, order_id).seller_orders[0].shop_id
        seller_id = db.scalar(select(Seller.user_id).join(Shop).where(Shop.id == shop_id))
        names = {buyer_id: 'Khách thử Một', second_customer_id: 'Khách thử Hai', seller_id: 'Nhà bán thử'}
        for owner_id, name in names.items():
            db.get(User, owner_id).full_name = name
        second = Order(customer_id=second_customer_id, total_amount=amount, recipient_name='Fixture',
                       recipient_phone='0900000000', shipping_address='Synthetic order', requested_delivery_date=date.today(),
                       order_code='SYNTHETIC-SECOND-BUYER')
        db.add(second)
        extra_users = [User(email=f'{secrets.token_hex(8)}@example.org', full_name='Fixture',
                            password_hash='fixture', role=role) for role in ('DRIVER', 'ADMIN')]
        db.add_all(extra_users)
        db.flush()
        second_order_id = second.id
        driver_id, regular_admin_id = (actor.id for actor in extra_users)

    attempts = [("AFD", order_id), ("AFD", second_order_id), ("AFV", buyer_id),
                ("AFV", second_customer_id), ("AFS", seller_id)]
    barrier = Barrier(len(attempts), timeout=10)

    def reserve(subject):
        prefix, identity = subject
        with sessions.begin() as db:
            barrier.wait()
            if prefix == 'AFD':
                row = create_payos_attempt(db, attempt_id=uuid4(), order_id=identity, amount=amount,
                                           expires_at=datetime.now(timezone.utc) + timedelta(minutes=10))
            else:
                # Rehearse callbacks from links issued before the W02 change.
                row = db.execute(text("""
                    INSERT INTO public.customer_wallet_fundings
                        (id,customer_id,idempotency_key,provider,reference,amount_vnd,status,expires_at)
                    VALUES (:id,:owner,:key,'PAYOS',nextval('public.external_payos_order_code'),
                            :amount,'UNKNOWN',now()+interval '10 minutes')
                    RETURNING *
                """), {"id":uuid4(),"owner":identity,"key":uuid4(),"amount":amount}).mappings().one()
            return row

    with ThreadPoolExecutor(max_workers=len(attempts)) as pool:
        order, second_order, wallet, second_wallet, seller_wallet = rows = list(pool.map(reserve, attempts))
    codes = [payos_description.payment_description(row['reference'], prefix) for row, (prefix, _) in zip(rows, attempts)]
    assert len(set(codes)) == len({int(row['reference']) for row in rows}) == len(rows)

    monkeypatch.setattr(settings, 'app_env', 'commercial_live')
    monkeypatch.setattr(settings, 'financial_admin_user_ids', [admin_id])
    monkeypatch.setattr(payos_routes, '_require_ledger', lambda _: None)
    monkeypatch.setattr(payos_routes, 'gateway', lambda *_: PayOSCheckout('fixture', 'fixture', key))
    links = {row['id']: uuid4().hex for row in (order, wallet, second_wallet, seller_wallet)}

    def notification(row, bank_ref, **updates):
        event = dict(orderCode=int(row['reference']), amount=amount, currency='VND',
                     paymentLinkId=links[row['id']], code='00', reference=bank_ref)
        event.update(updates)
        with sessions() as db:
            return payos_routes._receive_notification(json.dumps(signed(key, event)).encode(), db)

    with pytest.raises(HTTPException) as early:
        notification(wallet, 'synthetic-early')
    assert early.value.status_code == 503
    with sessions.begin() as db:
        order_link = links[order['id']]
        bind_payos_link(db, order, order_link, checkout_url=f'https://pay.payos.vn/web/{order_link}', qr_payload=fixture_qr('AIFLOWER'))
        for row, purpose in ((wallet, 'AI FLOWER'), (second_wallet, 'masked@example.org'), (seller_wallet, codes[4])):
            db.execute(text('''UPDATE public.customer_wallet_fundings
                SET provider_link_id=:link, qr_payload=:qr, status=:status WHERE id=:id'''),
                {'link': links[row['id']], 'id': row['id'], 'qr': fixture_qr(purpose),
                 'status': 'EXPIRED' if row is wallet else 'PENDING'})

    for row, reference in ((seller_wallet, 'synthetic-seller'), (order, 'synthetic-legacy-order'), (second_wallet, 'synthetic-customer-two'),
                           (wallet, 'synthetic-early'), (wallet, 'synthetic-early')):
        notification(row, reference)
    notification(wallet, 'synthetic-second-transfer')
    notification(wallet, 'synthetic-wrong-amount', amount=100000)
    with pytest.raises(HTTPException) as wrong_link:
        notification(wallet, 'synthetic-wrong-link', paymentLinkId=uuid4().hex)
    assert wrong_link.value.status_code == 400

    shared = 'synthetic-global-receipt'
    barrier = Barrier(2, timeout=10)

    def reuse(is_order):
        try:
            with sessions.begin() as db:
                barrier.wait()
                if is_order:
                    record_payos_receipt(db, order, shared, 'REVIEW')
                else:
                    wallet_funding.record_receipt(db, wallet, shared, amount, 'REVIEW')
            return True
        except PaymentProtocolError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(reuse, (True, False))) == [False, True]
    with sessions() as db:
        assert db.scalar(text('SELECT COUNT(*) FROM public.external_payment_receipts WHERE transaction_id=:ref'), {'ref': shared}) == 1
        assert db.get(Order, order_id).status == 'CONFIRMED'
        assert db.get(Order, second_order_id).status == 'PENDING_PAYMENT'
        # These legacy links have no W02 policy snapshot. Retain signed funds
        # for reconciliation without creating a new spendable credit.
        for old_link in (wallet, second_wallet, seller_wallet):
            assert db.scalar(text("""
                SELECT count(*) FROM public.external_payment_receipts
                WHERE wallet_funding_id=:id AND disposition='APPLIED'
            """), {"id":old_link["id"]}) == 0
            assert db.scalar(text("""
                SELECT count(*) FROM public.external_payment_receipts
                WHERE wallet_funding_id=:id AND disposition='REVIEW'
            """), {"id":old_link["id"]}) >= 1
        owner_ids = (buyer_id, second_customer_id, buyer_id, second_customer_id, seller_id)
        for row, code, (prefix, identity), owner_id in zip(rows, codes, attempts, owner_ids):
            found = payos_lookup.lookup(db, 'code', code, include_funding=True)['rows']
            assert len(found) == 1 and found[0]['kind'] == prefix and found[0]['amount_vnd'] == amount
            assert found[0]['flower_account'] == {
                'id': owner_id, 'display_name': names[owner_id], 'role': 'SELLER' if prefix == 'AFS' else 'CUSTOMER',
            }
            assert 'qr_payload' not in found[0]
            assert found[0]['order_id'] == (identity if prefix == 'AFD' else None)
            assert found[0]['funding_id'] == (None if prefix == 'AFD' else row['id'])
        found = payos_lookup.lookup(db, 'bank', 'synthetic-second-transfer', include_funding=True)['rows']
        assert not found[0]['verified'] and found[0]['requires_review'] and found[0]['bank_reference_tail'] == 'ansfer'
        assert found[0]['transfer_description'] == 'AI FLOWER' and found[0]['transaction_code'] == codes[2]
        legacy = payos_lookup.lookup(db, 'bank', 'synthetic-legacy-order', include_funding=True)['rows'][0]
        assert legacy['verified'] and legacy['order_id'] == order_id
        assert legacy['transfer_description'] == 'AIFLOWER' and legacy['transaction_code'] == codes[0]
        found = payos_lookup.lookup(db, 'account', '6789', include_funding=True)['rows']
        assert len(found) == 4 and all(item['account_tail'] == '6789' for item in found)
        assert '0123456789' not in repr(found) and 'masked@example.org' not in repr(found)
        hidden = next(item for item in found if item['transaction_code'] == codes[3])
        assert hidden['transfer_description'] is None and hidden['transfer_description_withheld']
        db.get(User, second_customer_id).full_name = 'legacy@example.org'
        db.flush()
        redacted = payos_lookup.lookup(db, 'code', codes[3], include_funding=True)['rows'][0]
        assert redacted['flower_account']['display_name'] is None

    api = FastAPI()
    api.include_router(payos_routes.router)
    actor_id = admin_id

    def session():
        with sessions() as db:
            yield db

    def actor():
        with sessions() as db:
            return db.get(User, actor_id)

    api.dependency_overrides.update({get_db: session, current_user: actor})
    with TestClient(api) as client:
        url = '/admin/payments/payos/lookup'
        lookup = {'kind': 'code', 'value': codes[4]}
        allowed = client.post(url, json=lookup)
        assert allowed.status_code == 200 and allowed.headers['Cache-Control'] == 'no-store'
        assert allowed.json()['rows'][0]['flower_account']['id'] == seller_id
        for actor_id in (buyer_id, seller_id, driver_id, regular_admin_id):
            assert client.post(url, json=lookup).status_code == 403
