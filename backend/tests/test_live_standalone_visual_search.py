from secrets import token_hex
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.api import routes
from app.auth import ACADEMIC_SESSION, SESSION_HEADER, create_token
from app.config import settings
from app.database import demo_read_transaction, get_db
from app.production_policy import ProductionWritePolicy
from test_commercial_runtime import commercial_settings


LIVE_VISUAL = {
    'commercial_data_mode': 'LIVE',
    'commercial_operational_guard_enabled': True,
    'ai_local_visual_search_enabled': True,
    'ai_standalone_image_search_enabled': True,
    'ai_standalone_image_search_live_enabled': True,
}
ENDPOINT = '/api/v1/catalog/image-search'


def test_live_visual_search_requires_explicit_opt_in():
    default = commercial_settings(**(LIVE_VISUAL | {'ai_standalone_image_search_live_enabled': False}))
    assert not default.live_standalone_image_search_available
    assert commercial_settings(**LIVE_VISUAL).live_standalone_image_search_available


@pytest.mark.parametrize('setting, value', [
    ('commercial_data_mode', 'TEST'),
    ('ai_local_visual_search_enabled', False),
    ('ai_standalone_image_search_enabled', False),
    ('commercial_vision_customer_uploads_enabled', True),
    ('commercial_demo_read_only', True),
    ('recovery_mode', True),
])
def test_live_visual_search_rejects_incompatible_settings(setting, value):
    with pytest.raises(ValidationError, match='Commercial LIVE'):
        commercial_settings(**(LIVE_VISUAL | {setting: value}))


@pytest.mark.parametrize('guarded', [True, False])
def test_live_visual_search_cookie_policy_and_read_only_middleware(monkeypatch, guarded):
    for name, value in (dict(app_env='commercial_live', **LIVE_VISUAL) | {
        'commercial_operational_guard_enabled': guarded,
    }).items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(settings, 'jwt_secret', SecretStr(token_hex(32)))
    users = {
        1: SimpleNamespace(id=1, role='CUSTOMER', status='ACTIVE', session_version='fixture-session'),
        2: SimpleNamespace(id=2, role='SELLER', status='ACTIVE', session_version=None),
        3: SimpleNamespace(id=3, role='CUSTOMER', status='DISABLED', session_version=None),
        4: SimpleNamespace(id=4, role='DRIVER', status='ACTIVE', session_version=None),
        5: SimpleNamespace(id=5, role='ADMIN', status='ACTIVE', session_version=None),
    }

    def get_user(_model, user_id):
        assert demo_read_transaction.get()
        return users.get(user_id)

    def search(vector, _ctx, _db, digest, *, filters):
        assert demo_read_transaction.get()
        assert vector[0] == 1 and digest == 'a' * 64 and filters.max_price == 100000
        return routes.AIChatOut(reply='Fixture', intent='NO_MATCH', products=[])

    monkeypatch.setattr(routes, '_local_visual_search', search)
    app = FastAPI()
    app.add_middleware(ProductionWritePolicy)
    app.include_router(routes.router, prefix='/api/v1')
    app.dependency_overrides[get_db] = lambda: SimpleNamespace(get=get_user)
    client = TestClient(app, base_url='https://fixture.example')
    payload = {
        'local_embedding': [1.0] + [0.0] * 767,
        'local_model': routes._local_visual_descriptor(),
        'local_image_sha256': 'a' * 64,
        'max_price': 100000,
    }

    def login(user, *, stale=False):
        token = create_token(user, version='stale-session' if stale else None)
        client.cookies.set(ACADEMIC_SESSION, token)

    assert client.get('/api/v1/ai/capabilities').json()['standalone_visual_search'] == {
        'enabled': True, 'requires_active_customer': True,
    }
    assert client.post(ENDPOINT, json=payload).status_code == 401
    assert client.post(ENDPOINT, json=payload, headers={
        'Authorization': f'Bearer {create_token(users[1])}',
    }).status_code == 401
    for user_id in (2, 4, 5):
        login(users[user_id])
        assert client.post(ENDPOINT, json=payload).status_code == 403
    login(users[3])
    assert client.post(ENDPOINT, json=payload).status_code == 401
    login(users[1], stale=True)
    assert client.post(ENDPOINT, json=payload).status_code == 401
    login(users[1])
    assert client.post(ENDPOINT, json=payload, headers={SESSION_HEADER: 'stale'}).status_code == 401
    assert client.post(ENDPOINT, json=payload | {'local_model': {}}).status_code == 422
    assert client.post(ENDPOINT, json=payload).status_code == 200
    assert client.post('/api/v1/catalog/image-search-other', json=payload).status_code == (403 if guarded else 404)
    monkeypatch.setattr(settings, 'ai_standalone_image_search_live_enabled', False)
    assert client.post(ENDPOINT, json=payload).status_code == (403 if guarded else 503)
    assert not client.get('/api/v1/ai/capabilities').json()['standalone_visual_search']['enabled']
