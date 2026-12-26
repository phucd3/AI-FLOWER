"""No provider calls or database writes: qualify configuration and request scope."""
from secrets import token_hex
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from app.config import Settings, settings
from app.database import demo_read_transaction, set_read_only
from app.production_policy import ProductionWritePolicy

LIVE_VISUAL = dict(
    commercial_data_mode='LIVE',
    ai_local_visual_search_enabled=True,
    ai_standalone_image_search_enabled=True,
    ai_standalone_image_search_live_enabled=True,
)
ENDPOINT = '/api/v1/catalog/image-search'


def profile(**overrides):
    values = dict(
        app_env='commercial_live',
        database_url='postgresql://flower_commercial_api:fixture@db.railway.internal/ai_flower_commercial',
        jwt_secret=token_hex(32), delivery_otp_secret=token_hex(32),
        delivery_otp_legacy_secret=token_hex(32), commercial_proxy_secret=token_hex(24),
        jwt_expire_minutes=30, media_root='/srv/ai-flower-commercial-media',
        cors_frontend_origins='https://fixture.example',
        commercial_pilot_total_vnd=500000, commercial_pilot_customer_daily_vnd=200000,
    )
    return Settings(_env_file=None, **(values | LIVE_VISUAL | overrides))


def public_payos():
    # Synthetic configuration values only. No merchant credentials or connections.
    return dict(commercial_checkout_enabled=True, commercial_public_checkout_enabled=True,
                payos_enabled=True, commercial_public_payos_enabled=True,
                payos_reconciliation_enabled=True, road_distance_provider='vietmap',
                vietmap_api_key=token_hex(16), delivery_calendar_enabled=True,
                payos_client_id=token_hex(16), payos_api_key=token_hex(16),
                payos_checksum_key=token_hex(16), payos_frontend_origin='https://fixture.example',
                commercial_payos_max_order_vnd=200000)


@pytest.mark.parametrize('guarded', [True, False])
def test_explicit_live_visual_search_works_in_both_modes(guarded):
    config = profile(commercial_operational_guard_enabled=guarded)
    assert config.live_standalone_image_search_available
    assert not config.commercial_public_payos_enabled


def test_visual_search_and_public_payos_configuration_can_coexist():
    config = profile(**public_payos())
    assert config.live_standalone_image_search_available
    assert config.commercial_public_payos_enabled
    assert not config.commercial_operational_guard_enabled
    assert not config.payos_payout_enabled
    assert not config.commercial_payos_wallet_funding_enabled


def test_visual_search_does_not_override_financial_guard():
    with pytest.raises(ValidationError, match='Nonfinancial operational launch'):
        profile(commercial_operational_guard_enabled=True, **public_payos())


@pytest.mark.parametrize('overrides', [
    {'commercial_data_mode': 'TEST'},
    {'commercial_demo_read_only': True}, {'recovery_mode': True},
    {'ai_local_visual_search_enabled': False},
    {'ai_standalone_image_search_enabled': False},
    {'commercial_vision_customer_uploads_enabled': True},
    {'app_env': 'development'}, {'app_env': 'academic_demo'},
])
def test_visual_search_keeps_incompatible_modes_closed(overrides):
    with pytest.raises(ValidationError, match='LIVE standalone image search'):
        profile(**overrides)


def test_visual_search_defaults_to_disabled():
    config = profile(ai_standalone_image_search_live_enabled=False)
    assert not config.live_standalone_image_search_available


@pytest.fixture
def request_fixture(monkeypatch):
    for name, value in (dict(app_env='commercial_live',
                             commercial_operational_guard_enabled=False,
                             recovery_mode=False, commercial_demo_read_only=False,
                             commercial_vision_customer_uploads_enabled=False) | LIVE_VISUAL).items():
        monkeypatch.setattr(settings, name, value)
    app = FastAPI()
    app.add_middleware(ProductionWritePolicy)

    @app.post(ENDPOINT)
    def visual():
        connection = Mock()
        if demo_read_transaction.get():
            set_read_only(None, None, connection)
        return {'read_only': demo_read_transaction.get(),
                'sql': connection.exec_driver_sql.call_args.args[0]
                if connection.exec_driver_sql.called else None}

    @app.put(ENDPOINT + '-other')
    @app.post('/api/v1/orders/checkout')
    def other():
        return {'read_only': demo_read_transaction.get()}

    @app.post('/api/v1/payments/payos/webhook')
    def webhook():
        return {'fixture_only': True}

    return app


@pytest.mark.parametrize('guarded', [True, False])
def test_exact_image_route_read_only_repeatable_read_and_no_scope_leak(request_fixture, monkeypatch, guarded):
    monkeypatch.setattr(settings, 'commercial_operational_guard_enabled', guarded)
    client = TestClient(request_fixture)
    result = client.post(ENDPOINT)
    assert result.status_code == 200
    assert result.json() == {'read_only': True, 'sql': 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'}
    assert not demo_read_transaction.get()
    response = client.put(ENDPOINT + '-other')
    assert response.status_code == (403 if guarded else 200)
    if not guarded:
        assert response.json() == {'read_only': False}
        assert client.post('/api/v1/orders/checkout').json() == {'read_only': False}
        assert client.post('/api/v1/payments/payos/webhook').json() == {'fixture_only': True}


def test_disabled_visual_route_not_granted_a_read_transaction(request_fixture, monkeypatch):
    monkeypatch.setattr(settings, 'ai_standalone_image_search_live_enabled', False)
    # The actual route returns 503 (covered by route integration tests). The
    # fixture checks middleware only: disabled features must not gain a grant.
    client = TestClient(request_fixture)
    assert client.post(ENDPOINT).json()['read_only'] is False


def test_read_only_sqlstate_fails_closed(request_fixture):
    @request_fixture.post(ENDPOINT + '/')
    def attempted_write():
        assert demo_read_transaction.get()
        error = Exception('fixture readonly')
        error.sqlstate = '25006'
        raise DBAPIError('fixture', {}, error)

    response = TestClient(request_fixture).post(ENDPOINT + '/')
    assert response.status_code == 403
    assert not demo_read_transaction.get()
