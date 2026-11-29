from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api import address_search


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(address_search.router)
    user = SimpleNamespace(role="CUSTOMER")
    app.dependency_overrides[address_search.current_user] = lambda: user
    monkeypatch.setattr(address_search.settings, "vietmap_address_api_key", SecretStr("test-only"))
    return TestClient(app), user


def test_sanitize_provider_matches_and_coordinates(client, monkeypatch):
    http, user = client
    user.role = "SELLER"
    calls = []

    def provider(path, key, params):
        calls.append((path, params))
        if path == "autocomplete":
            return [{"display": "  10   Test Street ", "ref_id": "auto:example==", "key": key},
                    {"display": "bad", "ref_id": "https://example.org"}]
        return {"address": "10 Test Street", "city": "Thành phố Hà Nội", "district": "Nam Từ Liêm", "ward": "Đại Mỗ",
                "lat": 21.000000001, "lng": 105.8}

    monkeypatch.setattr(address_search, "vietmap_lookup", provider)
    found = http.post("/locations/address-search", json={"text": "10 Test Street"})
    assert found.status_code == 200
    assert found.json() == [{"ref_id": "auto:example==", "label": "10 Test Street"}]
    resolved = http.post("/locations/address-place", json={"ref_id": "auto:example=="})
    assert resolved.json() == {"address": "10 Test Street, Đại Mỗ", "city": "Hà Nội", "district": "Nam Từ Liêm",
                               "latitude": 21.0, "longitude": 105.8}
    assert calls == [("autocomplete", {"text": "10 Test Street", "display_type": 2}),
                     ("place", {"refid": "auto:example=="})]
    assert http.post("/locations/address-place", json={"ref_id": "https://example.org"}).status_code == 422


def test_role_configuration_and_provider_failure_are_fail_closed(client, monkeypatch):
    http, user = client
    user.role = "DRIVER"
    assert http.post("/locations/address-search", json={"text": "Test Street"}).status_code == 403
    user.role = "CUSTOMER"
    calls = []
    monkeypatch.setattr(address_search, "limit_address_lookup", lambda: calls.append("count"))

    def provider_down(url, timeout):
        assert timeout == 4
        raise HTTPError(url, 423, "private provider error", {}, None)

    monkeypatch.setattr(address_search, "build_opener", lambda _: SimpleNamespace(open=provider_down))
    error = http.post("/locations/address-search", json={"text": "Test Street"})
    assert error.status_code == 503
    assert "test-only" not in error.text
    assert calls == ["count"]
    monkeypatch.setattr(address_search.settings, "vietmap_address_api_key", SecretStr(""))
    assert http.post("/locations/address-search", json={"text": "Test Street"}).status_code == 503
    assert calls == ["count"]
