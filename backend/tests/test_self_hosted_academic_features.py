"""Verify academic TEST feature access while the commercial write guard stays active."""
from datetime import date

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import text
from starlette.websockets import WebSocketDisconnect

from app import database
from app.api import routes
from app.auth import ACADEMIC_SESSION, create_token
from app.config import settings
from app.database import get_db
from app.models import Order, User
from app.production_policy import ProductionWritePolicy
from test_commercial_runtime import commercial_settings
from test_standalone_visual_search import image_pg, storefront  # noqa: F401


ORIGIN = 'https://test.aiflower.id.vn'
SOCKET_ORIGIN = 'wss://test.aiflower.id.vn'
IMAGE = '/api/v1/catalog/image-search'
STREAM = '/api/v1/orders/1/delivery/stream'
PROXY_KEY = 'synthetic-test-key-not-for-deployment'


def test_academic_settings_require_self_hosted_guarded_private_test():
    values = dict(
        commercial_runtime_platform='SELF_HOSTED',
        database_url='postgresql://flower_commercial_api:fixture@postgres/ai_flower_commercial',
        cors_frontend_origins=ORIGIN,
        commercial_operational_guard_enabled=True,
        ai_local_visual_search_enabled=True,
        ai_standalone_image_search_enabled=True,
    )
    assert not commercial_settings(**values).self_hosted_academic_features_available
    values['self_hosted_academic_features_enabled'] = True
    assert commercial_settings(**values).self_hosted_academic_image_search_available
    assert not commercial_settings(**(values | {'ai_standalone_image_search_enabled': False})).self_hosted_academic_image_search_available
    for incompatible in (
        {'commercial_runtime_platform': 'RAILWAY'},
        {'commercial_data_mode': 'LIVE', 'cors_frontend_origins': 'https://aiflower.id.vn'},
        {'commercial_operational_guard_enabled': False},
        {'cors_frontend_origins': 'https://aiflower.id.vn'},
        {'recovery_mode': True},
        {'commercial_demo_read_only': True},
        {'payos_isolated_pilot_test_enabled': True},
        {'payos_client_id': 'disposable-example'},
    ):
        with pytest.raises(ValidationError, match='Self-hosted academic features'):
            commercial_settings(**(values | incompatible))


@pytest.fixture
def guarded_academic_storefront(storefront, image_pg, monkeypatch):
    client, payload = storefront
    sessions, _ = image_pg
    with sessions.begin() as db:
        users = [
            User(id=3, full_name='TEST Customer', email='academic-owner@example.invalid',
                 password_hash='unused', role='CUSTOMER', status='ACTIVE'),
            User(id=4, full_name='TEST Other Customer', email='academic-other@example.invalid',
                 password_hash='unused', role='CUSTOMER', status='ACTIVE'),
        ]
        db.add_all(users)
        db.flush()
        db.add(Order(id=1, customer_id=3, total_amount=100_000, shipping_address='TEST only',
                     recipient_name='TEST', recipient_phone='0000000000', requested_delivery_date=date.today()))
        tokens = {id_: create_token(db.get(User, id_)) for id_ in (2, 3, 4)}

    for key, value in {
        'commercial_runtime_platform': 'SELF_HOSTED',
        'self_hosted_academic_features_enabled': True,
        'commercial_operational_guard_enabled': True,
        'commercial_proxy_secret': SecretStr(PROXY_KEY),
        'cors_frontend_origins': ORIGIN,
    }.items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr(database, 'SessionLocal', sessions)
    monkeypatch.setattr(routes, 'SessionLocal', sessions)
    client.app.dependency_overrides.pop(get_db)
    client.app.add_middleware(ProductionWritePolicy)
    return TestClient(client.app, base_url=ORIGIN), payload, tokens


def test_guarded_academic_image_requires_customer_and_searches_in_read_only(
    guarded_academic_storefront, monkeypatch,
):
    client, payload, tokens = guarded_academic_storefront
    capabilities = client.get('/api/v1/ai/capabilities').json()
    assert capabilities['standalone_visual_search'] == {'enabled': True, 'requires_active_customer': True}
    assert client.post(IMAGE, json=payload).status_code == 401
    client.cookies.set(ACADEMIC_SESSION, tokens[2])
    assert client.post(IMAGE, json=payload).status_code == 403
    client.cookies.set(ACADEMIC_SESSION, tokens[3])
    real_search = routes._local_visual_search

    def read_only_search(vector, ctx, db, digest, *, filters):
        assert db.scalar(text('SHOW transaction_read_only')) == 'on'
        return real_search(vector, ctx, db, digest, filters=filters)

    monkeypatch.setattr(routes, '_local_visual_search', read_only_search)
    result = client.post(IMAGE, json=payload)
    assert result.status_code == 200
    assert result.json()['vision_status'] == 'EXACT_MATCH'
    assert {item['id'] for item in result.json()['products']} == {1, 2}
    assert client.post('/api/v1/orders/checkout', json={}).status_code == 403
    assert client.post('/api/v1/payments/payos/webhook', json={}).status_code == 503
    monkeypatch.setattr(settings, 'self_hosted_academic_features_enabled', False)
    assert client.post(IMAGE, json=payload).status_code == 403


def test_guarded_academic_delivery_stream_keeps_origin_session_and_ownership(
    guarded_academic_storefront, monkeypatch,
):
    client, _, tokens = guarded_academic_storefront
    headers = {'origin': ORIGIN, 'x-commercial-proxy-key': PROXY_KEY}
    real_scope = routes._delivery_stream_scope

    def read_only_scope(db, order_id, actor):
        assert db.scalar(text('SHOW transaction_read_only')) == 'on'
        return real_scope(db, order_id, actor)

    monkeypatch.setattr(routes, '_delivery_stream_scope', read_only_scope)

    def reject(path=STREAM, *, rejected_headers=headers, code=4403):
        with pytest.raises(WebSocketDisconnect) as err:
            with client.websocket_connect(SOCKET_ORIGIN + path, headers=rejected_headers, subprotocols=['flowerai']):
                pytest.fail('Unexpected delivery stream access')
        assert err.value.code == code

    reject(code=4401)
    client.cookies.set(ACADEMIC_SESSION, tokens[4])
    reject()
    client.cookies.set(ACADEMIC_SESSION, tokens[3])
    reject(rejected_headers={**headers, 'origin': 'https://elsewhere.example'})
    reject(rejected_headers={'origin': ORIGIN})
    with client.websocket_connect(SOCKET_ORIGIN + STREAM, headers=headers, subprotocols=['flowerai']) as socket:
        assert socket.accepted_subprotocol == 'flowerai'

    @client.app.websocket('/api/v1/unreviewed')
    async def unrelated_socket(websocket: WebSocket):
        await websocket.accept()

    reject('/api/v1/unreviewed', code=1013)
    monkeypatch.setattr(settings, 'self_hosted_academic_features_enabled', False)
    reject(code=1013)
