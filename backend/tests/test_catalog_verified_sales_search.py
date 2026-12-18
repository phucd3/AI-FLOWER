"""Isolated TEST fixtures only: public facts must follow captured and delivered purchases; settlement is an independent metric."""
from datetime import date, datetime, timedelta, timezone
from os import getenv

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import routes
from app.config import settings
from app.database import Base, get_db
from app.models import (Delivery, DeliveryEvent, DeliveryJob, FinancialCase, Order, OrderItem, Payment, Product,
                        ProductVariant, Seller, SellerOrder, SellerSettlement, Shop, User)
from app.services.catalog_sales import verified_quantities
from app.services.catalog_search import parse_query, suggestions


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setattr(settings, 'app_env', 'commercial_live')
    monkeypatch.setattr(settings, 'commercial_data_mode', 'TEST')
    monkeypatch.setattr(settings, 'commercial_operational_guard_enabled', False)
    postgres = getenv('CATALOG_UPGRADE_POSTGRES_URL')
    if postgres:
        target = make_url(postgres)
        expected_host='127.0.0.1' if getenv('CATALOG_UPGRADE_NETWORK_NONE')=='1' else 'catalog-upgrade-test-db'
        assert (target.get_backend_name(), target.host, target.port, target.database, target.username) == (
            'postgresql', expected_host, 5432, 'catalog_upgrade_test', 'catalog_fixture')
        engine = create_engine(target)
        with engine.connect() as conn:
            assert conn.execute(text('SELECT current_database(), current_user')).one() == ('catalog_upgrade_test', 'catalog_fixture')
            assert not conn.execute(text("SELECT 1 FROM pg_tables WHERE schemaname='public'")).first()
    else:
        engine = create_engine('sqlite:///:memory:', poolclass=StaticPool,
                               connect_args={'check_same_thread': False})
    # Release-owned community schema is installed only by its real migration.
    # Importing ORM declarations must not create guardless marketing tables.
    from app.marketplace_community_models import COMMUNITY_TABLE_NAMES
    Base.metadata.create_all(engine,tables=[table for table in Base.metadata.sorted_tables if table.name not in COMMUNITY_TABLE_NAMES])
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE commercial_order_origin (order_id INTEGER PRIMARY KEY, data_mode TEXT, source TEXT, money_version INTEGER)'))
    sessions = sessionmaker(engine)
    with sessions.begin() as db:
        users = [User(id=i, full_name=f'TEST {role}', email=f'{role}@example.invalid',
                      password_hash='TEST no login', role=role) for i, role in enumerate(('ADMIN', 'CUSTOMER', 'SELLER'), 1)]
        db.add_all(users)
        db.flush()
        db.add(Seller(id=1, user_id=3, business_name='TEST Seller'))
        db.flush()
        db.add_all([Shop(id=1, seller_id=1, name='Vườn Đỏ', address='PRIVATE street', city='Hà Nội',
                         status='ACTIVE', featured_product_ids=[1]),
                    Shop(id=2, seller_id=1, name='Lan Tím', status='ACTIVE'),
                    Shop(id=3, seller_id=1, name='PRIVATE hidden shop', status='SUSPENDED')])
        db.flush()
        db.add_all([
            Product(id=1, shop_id=1, name='Hồng Đỏ Tình Yêu', description='Hoa tươi tặng mẹ',
                    flower_type='Hồng', color='Đỏ', occasion='Sinh nhật', base_price=400000),
            Product(id=2, shop_id=2, name='Lan Tím Thanh Lịch', description='Giỏ lan tươi',
                    flower_type='Lan', color='Tím', occasion='Khai trương', base_price=800000),
            Product(id=3, shop_id=1, name='Cúc Hồng Dịu Dàng', description='Hoa cúc',
                    flower_type='Cúc', color='Hồng', occasion='Sinh nhật', base_price=500000),
            Product(id=4, shop_id=1, name='PRIVATE inactive sunflower', base_price=100000, status='INACTIVE'),
            Product(id=5, shop_id=3, name='PRIVATE hidden shop product', base_price=100000),
        ])
        db.flush()
        db.add_all([ProductVariant(id=i, product_id=p, name=f'TEST variant {i}', price=amount, stock_quantity=20)
                    for i, p, amount in ((1, 1, 400000), (2, 1, 600000), (3, 2, 800000), (4, 3, 500000),
                                         (5, 4, 100000), (6, 5, 100000))])
    app = FastAPI()
    app.include_router(routes.router)

    def db_dependency():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = db_dependency
    try:
        yield TestClient(app), sessions, engine
    finally:
        if postgres:
            with engine.begin() as conn:
                conn.execute(text('DROP TABLE IF EXISTS external_payment_receipts'))
                conn.execute(text('DROP TABLE IF EXISTS external_payment_attempts'))
                conn.execute(text('DROP TABLE commercial_order_origin'))
            Base.metadata.drop_all(engine)
        engine.dispose()


def sale(db, lines=((1, 1, 2),), *, origin=True):
    """One order, grouped by real shop; repeated same-variant lines stay distinct."""
    groups = {}
    for pid, vid, units in lines:
        product, variant = db.get(Product, pid), db.get(ProductVariant, vid)
        groups.setdefault(product.shop_id, []).append((product, variant, units))
    goods = sum(variant.price * units for rows in groups.values() for _, variant, units in rows)
    order = Order(customer_id=2, total_amount=goods + 30000 * len(groups), subtotal=goods,
                  status='DELIVERED', payment_status='PAID', shipping_address='TEST private address',
                  recipient_name='TEST recipient', recipient_phone='TEST phone', requested_delivery_date=date.today())
    db.add(order)
    db.flush()
    payment = Payment(order_id=order.id, method='COD', amount=order.total_amount, status='PAID',
                      transaction_code=f'TEST-COD-{order.id}', paid_at=datetime.now(timezone.utc).replace(tzinfo=None))
    db.add(payment)
    parcels = []
    for shop_id, rows in groups.items():
        subtotal = sum(variant.price * units for _, variant, units in rows)
        parcel = SellerOrder(order_id=order.id, seller_id=1, shop_id=shop_id, subtotal=subtotal,
                             status='DELIVERED', commission_amount=0, seller_payout=subtotal)
        db.add(parcel)
        db.flush()
        items = []
        for product, variant, units in rows:
            item = OrderItem(order_id=order.id, shop_id=shop_id, seller_id=1, product_id=product.id,
                             variant_id=variant.id, product_name=product.name, quantity=units,
                             unit_price=variant.price, line_total=variant.price * units)
            db.add(item)
            items.append(item)
        delivery = Delivery(seller_order_id=parcel.id, shop_id=shop_id, status='DELIVERED',
                            recipient_name='TEST recipient', recipient_phone='TEST phone', address='TEST private',
                            delivery_date=date.today(), time_slot='TEST', delivery_fee=30000)
        db.add(delivery)
        db.flush()
        job = DeliveryJob(delivery_id=delivery.id, status='DELIVERED', delivered_at=datetime.now())
        settled = SellerSettlement(seller_order_id=parcel.id, goods=subtotal, commission=0,
                                   shipping_charge=30000, shipping_cost=30000, seller_net=subtotal,
                                   credit=0, custody='DIRECT', evidence_ref=f'TEST-SETTLED-{parcel.id}', reviewed_by=1)
        db.add_all([job, settled])
        db.flush()
        collection=DeliveryEvent(delivery_id=delivery.id,delivery_job_id=job.id,event_type='COD_COLLECTION_REPORTED',actor_user_id=3,
            from_status='DELIVERED',to_status='DELIVERED',metadata_json={'seller_order_id':parcel.id,'outcome':'COLLECTED','amount':str(subtotal+30000)})
        db.add(collection);db.flush()
        db.add(DeliveryEvent(delivery_id=delivery.id,delivery_job_id=job.id,event_type='COD_COLLECTION_REVIEWED',actor_user_id=1,
            from_status='DELIVERED',to_status='DELIVERED',metadata_json={'report_event_id':collection.id,'approved':True}))
        for item in items:
            handoff = DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id,
                                    event_type='RECEIPT_DRIVER_HANDOFF', actor_user_id=3,
                                    from_status='DELIVERED', to_status='DELIVERED',
                                    metadata_json={'order_item_id': item.id, 'quantity': item.quantity})
            db.add(handoff)
            db.flush()
            db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id,
                                 event_type='RECEIPT_BUYER_CONFIRM', actor_user_id=2,
                                 from_status='DELIVERED', to_status='DELIVERED',
                                 metadata_json={'handoff_id': handoff.id, 'status': 'VERIFIED',
                                                'verified_quantity': item.quantity,
                                                'effective_at': datetime.now(timezone.utc).isoformat()}))
        parcels.append((parcel, delivery, job, settled))
    if origin:
        db.execute(text("INSERT INTO commercial_order_origin VALUES (:id,'TEST','TEST',1)"), {'id': order.id})
    db.flush()
    return order, payment, parcels


def refund(db, parcel, *, goods='0', status='APPLIED', details=None):
    case = FinancialCase(id=f'TEST-refund-{parcel.id}', parcel_id=parcel.id, kind='REFUND', status=status,
                         request_key='TEST request', submitted_by=1, reason_code='TEST',
                         evidence_ref='TEST refund evidence', details=details if details is not None else {'goods': goods, 'freight': '10000'})
    db.add(case)
    return case


def test_real_units_multiple_variants_parcels_and_all_public_surfaces(catalog):
    client, sessions, engine = catalog
    with sessions.begin() as db:
        sale(db, ((1, 1, 2), (1, 1, 3), (1, 2, 1), (2, 3, 4)))
        # A second unrelated active product must not dilute the first product's units.
        sale(db, ((3, 4, 1),))
    statements = []
    event.listen(engine, 'before_cursor_execute', lambda conn, cursor, stmt, params, context, many: statements.append(stmt))
    result = client.get('/products', params={'sort': 'best_selling'})
    assert result.status_code == 200, result.text
    rows = result.json()
    assert [row['id'] for row in rows] == [1, 2, 3]
    assert [row['sold_quantity'] for row in rows] == [6, 4, 1]
    assert [variant['sold_quantity'] for variant in rows[0]['variants']] == [5, 1]
    # One grouped query for every returned card, plus the aggregate sort in the ID query.
    assert sum('sum(' in stmt.lower() and 'sold_quantity' in stmt.lower() for stmt in statements) >= 1
    assert len(statements) < 20
    detail = client.get('/products/1').json()
    shop = client.get('/shops/1').json()
    assert detail['sold_quantity'] == shop['featured_products'][0]['sold_quantity'] == 6
    assert next(row for row in shop['products'] if row['id'] == 3)['sold_quantity'] == 1
    assert 'TEST private' not in result.text


@pytest.mark.parametrize('failure', ['cancelled', 'return', 'unpaid', 'demo', 'paid_at', 'amount',
                                     'origin', 'variant', 'partial_unknown'])
def test_uncertain_or_ineligible_history_does_not_manufacture_sales(catalog, failure):
    _, sessions, _ = catalog
    with sessions.begin() as db:
        order, payment, parcels = sale(db, origin=failure != 'origin')
        parcel, delivery, job, settled = parcels[0]
        if failure == 'cancelled': order.status = 'CANCELLED'
        elif failure == 'return': job.status = delivery.status = 'RETURN_PENDING'
        elif failure == 'unpaid': payment.status = order.payment_status = 'UNPAID'
        elif failure == 'demo': payment.method = 'DEMO'
        elif failure == 'paid_at': payment.paid_at = None
        elif failure == 'amount': payment.amount -= 1
        elif failure == 'evidence': settled.evidence_ref = ' '
        elif failure == 'reviewer': settled.reviewed_by = 2
        elif failure == 'settlement': db.delete(settled)
        elif failure == 'variant': db.scalar(select(OrderItem)).variant_id = 3
        elif failure == 'partial_unknown': payment.status = order.payment_status = 'PARTIALLY_REFUNDED'
    with sessions() as db:
        assert verified_quantities(db, [1]) == ({}, {})


@pytest.mark.parametrize('goods,status,details,expected', [
    ('100000', 'APPLIED', None, 0), ('0.00', 'APPLIED', None, 2), (0, 'APPLIED', None, 2),
    ('0', 'PENDING', None, 2), ('100000', 'REJECTED', None, 2),
    ('0', 'APPLIED', {'freight': '10000'}, 0), ('not-money', 'APPLIED', None, 0),
    (False, 'APPLIED', None, 0), (None, 'APPLIED', None, 0),
    pytest.param('0', 'APPLIED', {'goods': '0', 'unit_allocation': [{'quantity': 1}]}, 0,
                 id='verified-return-without-buyer-cash'),
    pytest.param('0', 'APPLIED', {'goods': '0', 'unit_allocation': [{'quantity': '1'}]}, 2,
                 id='funding-only-without-verified-units'),
    pytest.param('0', 'PENDING', {'goods': '0', 'unit_allocation': [{'quantity': 1}]}, 2,
                 id='unit-return-awaiting-approval'),
])
def test_refunds_never_guess_returned_line_quantities(catalog, goods, status, details, expected):
    _, sessions, _ = catalog
    with sessions.begin() as db:
        order, payment, parcels = sale(db)
        if status == 'APPLIED': payment.status = order.payment_status = 'PARTIALLY_REFUNDED'
        refund(db, parcels[0][0], goods=goods, status=status, details=details)
    with sessions() as db:
        products, variants = verified_quantities(db, [1])
        assert products.get(1, 0) == variants.get(1, 0) == expected


def test_public_sales_accepts_historical_live_purchases_without_expanding_write_cohort(catalog, monkeypatch):
    _, sessions, _ = catalog
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(settings, 'commercial_data_mode', 'LIVE')
    monkeypatch.setattr(settings, 'commercial_cod_new_orders_from', now - timedelta(minutes=1))
    monkeypatch.setattr(settings, 'commercial_cod_after_order_id', 6)
    with sessions.begin() as db:
        for index in range(8):
            order, _, _ = sale(db)
            assert order.id == index + 1
        db.execute(text("UPDATE commercial_order_origin SET data_mode='LIVE',source='LIVE_CUSTOMER' WHERE order_id != 8"))
    monkeypatch.setattr(settings, 'commercial_operational_guard_enabled', True)
    with sessions() as db:
        assert verified_quantities(db, [1]) == ({1: 14}, {1: 14})


@pytest.mark.parametrize('decision,expected', [('missing', 0), ('partial', 0), ('conflict', 0),
                                             ('malformed', 0), ('latest_duplicate', 2), ('split', 2)])
def test_receipt_quantities_and_latest_decisions_are_not_inferred_or_duplicated(catalog, decision, expected):
    _, sessions, _ = catalog
    with sessions.begin() as db:
        _, _, parcels = sale(db)
        parcel, delivery, job, _ = parcels[0]
        confirm = db.scalar(select(DeliveryEvent).where(DeliveryEvent.event_type == 'RECEIPT_BUYER_CONFIRM'))
        handoff = db.scalar(select(DeliveryEvent).where(DeliveryEvent.event_type == 'RECEIPT_DRIVER_HANDOFF'))
        if decision == 'missing':
            db.delete(confirm)
        elif decision == 'split':
            handoff.metadata_json = {**handoff.metadata_json, 'quantity': 1}
            confirm.metadata_json = {**confirm.metadata_json, 'verified_quantity': 1}
            second = DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id,
                                   event_type='RECEIPT_DRIVER_HANDOFF', to_status='DELIVERED', actor_user_id=3,
                                   metadata_json={**handoff.metadata_json})
            db.add(second)
            db.flush()
            db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id,
                                 event_type='RECEIPT_BUYER_CONFIRM', to_status='DELIVERED', actor_user_id=2,
                                 metadata_json={**confirm.metadata_json, 'handoff_id': second.id}))
        else:
            metadata = {**confirm.metadata_json}
            if decision == 'partial': metadata['verified_quantity'] = 1
            elif decision == 'conflict': metadata['status'] = 'CONFLICT'
            elif decision == 'malformed': metadata['verified_quantity'] = 'not-an-integer'
            db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id,
                                 event_type='RECEIPT_ADMIN_RESOLVE', to_status='DELIVERED', actor_user_id=1,
                                 metadata_json=metadata))
    with sessions() as db:
        products, variants = verified_quantities(db, [1])
        assert products.get(1, 0) == variants.get(1, 0) == expected


def test_public_queries_do_not_grow_per_product_and_cannot_mutate(catalog):
    client, sessions, engine = catalog
    statements = []
    event.listen(engine, 'before_cursor_execute', lambda conn, cursor, stmt, params, context, many: statements.append(stmt))
    assert client.get('/products').status_code == 200
    small = sum(stmt.lstrip().upper().startswith('SELECT') for stmt in statements)
    with sessions.begin() as db:
        for i in range(20):
            product = Product(id=100 + i, shop_id=1, name=f'TEST scale {i}', base_price=200000)
            db.add(product)
            db.flush()
            db.add(ProductVariant(id=100 + i, product_id=product.id, name='TEST scale', price=200000, stock_quantity=1))
    statements.clear()
    result = client.get('/products')
    assert result.status_code == 200 and len(result.json()) == 23
    assert sum(stmt.lstrip().upper().startswith('SELECT') for stmt in statements) == small
    assert sum('sold_quantity' in stmt.lower() and 'sum(' in stmt.lower() for stmt in statements) == 1
    assert client.post('/catalog/suggestions', json={'sold_quantity': 1000}).status_code == 405
    with sessions() as db:
        assert not db.scalar(select(Order.id))


def test_academic_catalog_omits_commercial_aggregate_and_returns_unknown(catalog, monkeypatch):
    client, _, engine = catalog
    from app.models import FINANCIAL_RECONCILIATION_TABLES, SELLER_FINANCE_TABLES
    # Reproduce the Academic bootstrap: these optional Commercial tables do not exist.
    Base.metadata.drop_all(engine, tables=[Base.metadata.tables[name] for name in (
        FINANCIAL_RECONCILIATION_TABLES | SELLER_FINANCE_TABLES)])
    monkeypatch.setattr(settings, 'app_env', 'academic_demo')
    statements = []
    event.listen(engine, 'before_cursor_execute', lambda conn, cursor, stmt, params, context, many: statements.append(stmt))
    for path in ('/products', '/products/1', '/shops/1'):
        response = client.get(path)
        assert response.status_code == 200, response.text
        body = response.json()
        rows = body if isinstance(body, list) else body['products'] if path.startswith('/shops/') else [body]
        assert rows
        assert all(row['sold_quantity'] is None for row in rows)
        assert all(variant['sold_quantity'] is None for row in rows for variant in row['variants'])
    assert not any('sum(order_items.quantity)' in stmt.lower() for stmt in statements)
    # Fixture cleanup handles the reduced schema too.


def test_suggestions_real_catalog_diacritics_rank_budget_and_limits(catalog):
    client, _, engine = catalog
    statements = []
    event.listen(engine, 'before_cursor_execute', lambda conn, cursor, stmt, params, context, many: statements.append(stmt))
    result = client.get('/catalog/suggestions', params={'q': '  HỒNG đỏ  '})
    assert result.status_code == 200
    body = result.json()
    assert body['query'] == 'HỒNG đỏ'
    assert next(item for item in body['items'] if item['type']=='product')['product_id'] == 1
    assert len(statements) == 1  # Narrow scalar projection, no relationship hydration.
    assert 'PRIVATE' not in result.text and 'example.invalid' not in result.text
    assert any(item['type']=='product' for item in client.get('/catalog/suggestions?q=sinh%20nhat').json()['items'])
    assert any(item.get('shop_id') == 1 and item['type'] == 'shop' for item in client.get('/catalog/suggestions?q=vuon%20do').json()['items'])
    budget = 'hoa tu 450k den 600k'
    suggest = client.get('/catalog/suggestions', params={'q': budget}).json()['items']
    # Product 1's large variant is eligible even though its cheapest variant is below the range.
    assert {item['product_id'] for item in suggest if item['type'] == 'product'} == {1, 3}
    products = client.get('/products', params={'q': budget}).json()
    assert {row['id'] for row in products} == {1, 3}
    assert client.get('/catalog/suggestions?q=NO_SUCH_FLOWER').json()['items'] == []
    assert client.get('/catalog/suggestions?q=%27%20OR%201=1--').json()['items'] == []
    assert client.get('/catalog/suggestions?q=%20%20').json() == {'query': '', 'items': []}
    assert len(client.get('/catalog/suggestions?q=hoa&limit=1').json()['items']) == 1
    assert client.get('/catalog/suggestions?limit=0').status_code == 422
    assert client.get('/catalog/suggestions?limit=13').status_code == 422
    assert client.get('/catalog/suggestions', params={'q': 'a' * 201}).status_code == 422


@pytest.mark.parametrize('count', [1,5,20])
def test_palette_variations_cannot_crowd_real_products_out_of_autocomplete(count):
    rows=[(pid, f'Mẫu nàng thơ {pid}', 'Bó hoa hồng thật', 'Hoa hồng', 'Sinh nhật',
           f'Hồng pastel, trắng kem, sắc độ {pid}', 1, 'Vườn TEST') for pid in range(1,count+1)]
    result=suggestions(rows, 'hoa hong', 8)['items']
    assert len(result)<=8
    assert sum(item['type']=='color' for item in result)==0
    assert any(item['type']=='product' and item['product_id'] in range(1,21) for item in result)
    assert sum(item['type']=='flower' for item in result)==1
    assert suggestions(rows, 'hoa hong', 1)['items']


@pytest.mark.parametrize('query,expected', [
    ('hoa hồng dưới 500k', (['hoa hong'], None, 500000)),
    ('hoa lan tối đa 1,5 triệu', (['hoa lan'], None, 1500000)),
    ('cúc từ 450k đến 600k', (['hoa cuc'], 450000, 600000)),
    ('hoa đỏ trên 500000đ', (['do'], 500000, None)),
    ('hồng dưới 500.000đ', (['hoa hong'], None, 500000)),
    ('từ300kđến500k', ([], 300000, 500000)),
    ('500k-1tr', ([], 500000, 1000000)),
    ('dưới 500', ([], None, 500000)),
    ('dưới 500000', ([], None, 500000)),
    ('dưới 500.000', ([], None, 500000)),
    ('dưới 500đ', ([], None, 500)),
])
def test_vietnamese_query_contract(query, expected):
    assert parse_query(query) == expected


@pytest.mark.parametrize('change',['missing','evidence','reviewer'])
def test_public_purchase_does_not_depend_on_seller_settlement(catalog,change):
    _,sessions,_=catalog
    with sessions.begin() as db:
        _,_,parcels=sale(db)
        settled=parcels[0][3]
        if change=='missing':db.delete(settled)
        elif change=='evidence':settled.evidence_ref=' '
        else:settled.reviewed_by=2
    with sessions() as db:assert verified_quantities(db,[1])==({1:2},{1:2})

def test_unknown_completed_history_is_not_misleading_zero(catalog):
    client,sessions,_=catalog
    with sessions.begin() as db:
        sale(db)
        db.delete(db.scalar(select(DeliveryEvent).where(DeliveryEvent.event_type=='RECEIPT_BUYER_CONFIRM')))
    row=client.get('/products/1').json()
    assert row['sold_quantity'] is None and row['sold_quantity_status']=='UNAVAILABLE'
    with sessions.begin() as db:sale(db,((1,1,1),))
    row=client.get('/products/1').json()
    assert row['sold_quantity']==1 and row['sold_quantity_status']=='PARTIAL'

@pytest.mark.parametrize('failure',[None,'wrong_amount','wrong_tx','review','wrong_link','not_captured'])
def test_historical_payos_capture_receipt_and_legacy_origin(catalog,monkeypatch,failure):
    client,sessions,engine=catalog
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE external_payment_attempts (id TEXT PRIMARY KEY,order_id INTEGER,provider TEXT,status TEXT,amount_vnd BIGINT,reference TEXT,provider_link_id TEXT,provider_transaction_id TEXT)'))
        conn.execute(text('CREATE TABLE external_payment_receipts (attempt_id TEXT,provider TEXT,transaction_id TEXT,amount_vnd BIGINT,disposition TEXT)'))
    with sessions.begin() as db:
        order,payment,parcels=sale(db,((1,1,1),))
        payment.method='PAYOS';payment.transaction_code='PAYOS-1000000000001'
        db.delete(parcels[0][3])
        amount=int(payment.amount)
        db.execute(text("UPDATE commercial_order_origin SET data_mode='LIVE',source='LIVE_UNATTRIBUTED',money_version=NULL"))
        db.execute(text("INSERT INTO external_payment_attempts VALUES ('attempt',:id,'PAYOS',:status,:amount,'1000000000001',:link,'bank-tx')"),{'id':order.id,'amount':amount,'status':'PENDING' if failure=='not_captured' else 'PAID','link':None if failure=='wrong_link' else 'verified-link'})
        db.execute(text("INSERT INTO external_payment_receipts VALUES ('attempt','PAYOS',:tx,:amount,:disposition)"),{'tx':'wrong-tx' if failure=='wrong_tx' else 'bank-tx','amount':amount-1 if failure=='wrong_amount' else amount,'disposition':'REVIEW' if failure=='review' else 'APPLIED'})
        # A failed historical purchase is never included, regardless of review.
        failed,_,other=sale(db,((1,1,2),));failed.status='FAILED';other[0][0].status='FAILED'
        db.execute(text("UPDATE commercial_order_origin SET data_mode='LIVE',source='LIVE_UNATTRIBUTED',money_version=NULL"))
    monkeypatch.setattr(settings,'commercial_data_mode','LIVE')
    monkeypatch.setattr(settings,'commercial_operational_guard_enabled',True)
    monkeypatch.setattr(settings,'commercial_cod_after_order_id',6)
    with sessions() as db:
        products,variants=verified_quantities(db,[1])
        assert products.get(1,0)==variants.get(1,0)==(0 if failure else 1)
        assert products.evidence(1)==('UNAVAILABLE' if failure else 'VERIFIED')


def test_cod_status_without_approved_bound_collection_never_counts(catalog):
    client,sessions,_=catalog
    with sessions.begin() as db:
        sale(db)
        db.delete(db.scalar(select(DeliveryEvent).where(DeliveryEvent.event_type=='COD_COLLECTION_REVIEWED')))
    row=client.get('/products/1').json()
    assert row['sold_quantity'] is None and row['sold_quantity_status']=='UNAVAILABLE'


@pytest.mark.parametrize('failure',['text_true','invalid_bool','wrong_review_actor','wrong_report_actor','wrong_review_delivery','wrong_report_delivery','wrong_parcel','wrong_amount','latest_rejected'])
def test_cod_capture_uses_strict_latest_authorized_evidence(catalog,failure):
    client,sessions,_=catalog
    with sessions.begin() as db:
        _,_,parcels=sale(db)
        parcel,delivery,job,_=parcels[0]
        review=db.scalar(select(DeliveryEvent).where(DeliveryEvent.event_type=='COD_COLLECTION_REVIEWED'))
        report=db.scalar(select(DeliveryEvent).where(DeliveryEvent.event_type=='COD_COLLECTION_REPORTED'))
        if failure in ('text_true','invalid_bool'):review.metadata_json={**review.metadata_json,'approved':'true' if failure=='text_true' else 'not-bool'}
        elif failure=='wrong_review_actor':review.actor_user_id=2
        elif failure=='wrong_report_actor':report.actor_user_id=2
        elif failure=='wrong_review_delivery':
            _,_,other=sale(db,((3,4,1),));review.delivery_id=other[0][1].id
        elif failure=='wrong_report_delivery':
            _,_,other=sale(db,((3,4,1),));report.delivery_id=other[0][1].id
        elif failure=='wrong_parcel':report.metadata_json={**report.metadata_json,'seller_order_id':999999}
        elif failure=='wrong_amount':report.metadata_json={**report.metadata_json,'amount':'not-money'}
        else:db.add(DeliveryEvent(delivery_id=delivery.id,delivery_job_id=job.id,event_type='COD_COLLECTION_REVIEWED',actor_user_id=1,from_status='DELIVERED',to_status='DELIVERED',metadata_json={**review.metadata_json,'approved':False}))
    row=client.get('/products/1').json()
    assert row['sold_quantity'] is None and row['sold_quantity_status']=='UNAVAILABLE'
