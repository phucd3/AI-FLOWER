"""Standalone public route reuses the private assistant's admitted matcher."""
import json
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import database
from app.api import routes
from app.auth import ACADEMIC_SESSION, create_token
from app.config import settings
from app.database import get_db
from app.models import DeliverySlot, Product, ProductVariant, Seller, Shop, ShopDeliveryClosure, User
from app.production_policy import ProductionWritePolicy
from app.upload_limits import CommercialUploadLimit
from test_image_family_metadata import prepare
from test_image_vector_store import image_pg, index

FIXTURES = Path(__file__).with_name('fixtures')


@pytest.fixture
def storefront(image_pg, monkeypatch):
    sessions, engine = image_pg
    prepare(sessions, engine, 'none')
    photo = json.loads((FIXTURES / 'local_image_flower_vector.json').read_text())
    with sessions.begin() as db:
        db.get(Product, 1).name = 'Mẫu thanh lịch'
        db.get(Product, 2).name = 'Mẫu thanh lịch'
        external = db.get(ProductVariant, 2)
        external.price = 120000
        external.shipping_method = 'EXTERNAL'
        for id_ in (1, 2):
            index(db, id_, photo['vector'], sha=photo['sha256'])
        db.add(DeliverySlot(shop_id=1, time_slot='10:00-11:00', capacity=2, is_active=True))
        db.add(ShopDeliveryClosure(shop_id=1, date=routes._business_today()+timedelta(days=2)))
    for key, value in {
        'app_env': 'commercial_live', 'commercial_data_mode': 'TEST',
        'ai_local_visual_search_enabled': True, 'ai_standalone_image_search_enabled': True,
        'delivery_calendar_enabled': True, 'recovery_mode': False,
        'commercial_operational_guard_enabled': False,
    }.items():
        monkeypatch.setattr(settings, key, value)
    app = FastAPI()
    app.add_middleware(CommercialUploadLimit)
    app.include_router(routes.router, prefix='/api/v1')

    def session():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = session
    payload = dict(local_embedding=photo['vector'], local_model=routes._local_visual_descriptor(),
                   local_image_sha256=photo['sha256'])
    return TestClient(app, base_url='https://fixture.example'), payload


def test_guest_filters_and_explicit_image_statuses(storefront):
    client, payload = storefront
    endpoint = '/api/v1/catalog/image-search'
    response = client.post(endpoint, json=payload)
    assert response.status_code == 200, response.text
    assert response.json()['vision_status'] == 'EXACT_MATCH'
    assert [p['id'] for p in response.json()['products']] == [1, 2]
    for method, expected in [('INTERNAL', 1), ('EXTERNAL', 2)]:
        response = client.post(endpoint, json=payload | {'shipping_method': method})
        assert response.status_code == 200, response.text
        assert [p['id'] for p in response.json()['products']] == [expected]
    combined = payload | dict(keyword='thanh lịch', flower='Hoa hồng', color='Đỏ', max_price=110000,
                              delivery_date=str(routes._business_today()+timedelta(days=1)))
    assert [p['id'] for p in client.post(endpoint, json=combined).json()['products']] == [1]
    assert client.post(endpoint, json=combined | {'shipping_method': 'EXTERNAL'}).status_code == 422
    for filters in [{'keyword': 'không tồn tại'}, {'flower': 'Tulip'}, {'color': 'Vàng'},
                    {'shop_id': 999}, {'delivery_date': str(routes._business_today()+timedelta(days=2))}]:
        result = client.post(endpoint, json=payload | filters).json()
        assert result['vision_status'] == 'NO_MATCH' and result['products'] == []
    nonflower = json.loads((FIXTURES / 'local_image_car_vector.json').read_text())
    result = client.post(endpoint, json=payload | {'local_embedding':nonflower['vector'],
                                                 'local_image_sha256':nonflower['sha256']}).json()
    assert result['vision_status'] == 'OUT_OF_DOMAIN' and result['products'] == []
    legacy = {key: json.dumps(value) if key != 'local_image_sha256' else value for key, value in payload.items()}
    assert client.post('/api/v1/ai/image-search', data=legacy).status_code == 401


def test_catalog_request_bounds_and_environment_gate(storefront, monkeypatch):
    client, payload = storefront
    endpoint = '/api/v1/catalog/image-search'
    for invalid in [dict(local_embedding=[True] * 768), dict(local_model={}), dict(keyword='x' * 161),
                    dict(file='pixels'), dict(local_image_sha256='wrong'), dict(max_price=0)]:
        assert client.post(endpoint, json=payload | invalid).status_code == 422
    assert client.post(endpoint, content=b' ' * (40 * 1024 + 1),
                       headers={'Content-Type': 'application/json'}).status_code == 413
    for flag, value in [('commercial_data_mode', 'LIVE'), ('recovery_mode', True),
                        ('commercial_operational_guard_enabled', True), ('ai_standalone_image_search_enabled', False)]:
        with monkeypatch.context() as config:
            config.setattr(settings, flag, value)
            assert client.post(endpoint, json=payload).status_code == 503
            assert client.get('/api/v1/ai/capabilities').json()['standalone_visual_search']['enabled'] is False


@pytest.mark.parametrize('guarded', [True, False])
def test_live_customer_matches_multiple_shops_in_postgres_read_only(storefront, image_pg, monkeypatch, guarded):
    client, payload = storefront
    client.app.add_middleware(ProductionWritePolicy)
    sessions, _ = image_pg
    with sessions.begin() as db:
        customer = User(id=5, full_name='Fixture Customer', email='live-visual-customer@example.com',
                        password_hash='unused', role='CUSTOMER', status='ACTIVE')
        db.add(customer)
        db.add(User(id=6, full_name='Fixture Seller', email='live-visual-seller@example.com',
                    password_hash='unused', role='SELLER', status='ACTIVE'))
        db.add(User(id=7, full_name='Fixture Driver', email='live-visual-driver@example.com',
                    password_hash='unused', role='DRIVER', status='ACTIVE'))
        db.flush()
        db.add(Seller(id=2, user_id=6, business_name='Fixture Seller'))
        db.flush()
        db.add(Shop(id=2, seller_id=2, name='Fixture Second Shop', status='ACTIVE'))
        db.flush()
        db.get(Product, 2).shop_id = 2
        token = create_token(customer)
        denied_tokens = [create_token(db.get(User, user_id)) for user_id in (1, 6, 7)]

    client.app.dependency_overrides.pop(get_db)
    monkeypatch.setattr(database, 'SessionLocal', sessions)
    for name, value in {
        'commercial_data_mode': 'LIVE', 'commercial_operational_guard_enabled': guarded,
        'ai_standalone_image_search_live_enabled': True,
    }.items():
        monkeypatch.setattr(settings, name, value)
    real_search = routes._local_visual_search

    def verify_transaction(vector, ctx, db, digest, *, filters):
        assert db.scalar(text('SHOW transaction_read_only')) == 'on'
        assert db.scalar(text('SHOW transaction_isolation')) == 'repeatable read'
        return real_search(vector, ctx, db, digest, filters=filters)

    monkeypatch.setattr(routes, '_local_visual_search', verify_transaction)
    assert client.post('/api/v1/catalog/image-search', json=payload).status_code == 401
    for denied_token in denied_tokens:
        client.cookies.set(ACADEMIC_SESSION, denied_token)
        assert client.post('/api/v1/catalog/image-search', json=payload).status_code == 403
    client.cookies.set(ACADEMIC_SESSION, token)
    response = client.post('/api/v1/catalog/image-search', json=payload)
    assert response.status_code == 200, response.text
    assert response.json()['vision_status'] == 'EXACT_MATCH'
    assert [product['id'] for product in response.json()['products']] == [1, 2]

    def reject_write(_vector, _ctx, db, _digest, *, filters):
        db.execute(text('UPDATE orders SET status = status WHERE false'))
        pytest.fail('PostgreSQL accepted an UPDATE in the visual-search session')

    monkeypatch.setattr(routes, '_local_visual_search', reject_write)
    assert client.post('/api/v1/catalog/image-search', json=payload).status_code == 403
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM orders')) == 0
        assert db.scalar(text('SELECT count(*) FROM wallet_transactions')) == 0
