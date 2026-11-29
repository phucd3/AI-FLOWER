from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api import address_search
from app.services.location_proof_service import _decode


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(address_search.router)
    user = SimpleNamespace(id=42, role="CUSTOMER")
    app.dependency_overrides[address_search.current_user] = lambda: user
    monkeypatch.setattr(address_search.settings, "vietmap_address_api_key", SecretStr("test-only"))
    return TestClient(app), user


@pytest.mark.parametrize('ref_id', ('auto:example==', 'geocode:example_-', 'vm:ADDRESS:example_-/+='))
def test_sanitize_provider_matches_and_coordinates(client, monkeypatch, ref_id):
    http, user = client
    user.role = "SELLER"
    calls = []

    def provider(path, key, params):
        calls.append((path, params))
        if path == "autocomplete":
            return [{"display": "  10   Test Street ", "ref_id": ref_id, "key": key},
                    {"display": "bad", "ref_id": "https://example.org"}]
        return {"address": "10 Test Street", "city": "Thành phố Hà Nội", "district": "Nam Từ Liêm", "ward": "Đại Mỗ",
                "lat": 21.000000001, "lng": 105.8}

    monkeypatch.setattr(address_search, "vietmap_lookup", provider)
    found = http.post("/locations/address-search", json={"text": "10 Test Street"})
    assert found.status_code == 200
    assert found.json() == [{"ref_id": ref_id, "label": "10 Test Street"}]
    resolved = http.post("/locations/address-place", json={"ref_id": ref_id})
    value = resolved.json()
    assert {key: value[key] for key in ("address", "city", "district", "latitude", "longitude")} == {
        "address": "10 Test Street, Đại Mỗ", "city": "Hà Nội", "district": "Nam Từ Liêm",
        "latitude": 21.0, "longitude": 105.8,
    }
    assert value["verification_source"] == "VIETMAP_PLACE_V4" and value["needs_admin_review"] is False
    assert value["requires_user_confirmation"] is True
    proof_location = SimpleNamespace(**value)
    claims = _decode(value["location_verification_token"], user, "shop", proof_location)
    assert claims["source"] == "VIETMAP_PLACE_V4"
    assert calls == [("autocomplete", {"text": "10 Test Street", "display_type": 2}),
                     ("place", {"refid": ref_id})]
    assert http.post("/locations/address-place", json={"ref_id": "https://example.org"}).status_code == 422
    assert http.post("/locations/address-place", json={"ref_id": "vm:ADDRESS:example&apikey=other"}).status_code == 422


def test_reverse_lookup_auto_proofs_only_nearby_provider_matches(client, monkeypatch):
    http, user = client
    calls = []
    rows = [{"name": "48 Ngoc Truc", "display": "48 Ngoc Truc, Dai Mo, Ha Noi", "ref_id": "geocode:example",
             "distance": 0.018, "boundaries": [{"type": 0, "name": "Hà Nội"},
                                                  {"type": 1, "name": "Nam Từ Liêm"},
                                                  {"type": 2, "name": "Đại Mỗ"}]}]
    monkeypatch.setattr(address_search, "vietmap_lookup", lambda path, key, params: calls.append((path, params)) or rows)
    result = http.post("/locations/address-reverse", json={"latitude": 21.0, "longitude": 105.8})
    assert result.status_code == 200
    value = result.json()
    assert value["address"] == "48 Ngoc Truc, Đại Mỗ"
    assert value["city"] == "Hà Nội" and value["district"] == "Nam Từ Liêm"
    assert value["verification_source"] == "VIETMAP_REVERSE_V4"
    assert value["needs_admin_review"] is False and value["location_verification_token"]
    assert value["requires_user_confirmation"] is True
    assert calls == [("reverse", {"lat": 21.0, "lng": 105.8, "display_type": 2})]
    claims = _decode(value["location_verification_token"], user, "customer-address", SimpleNamespace(**value))
    assert claims["source"] == "VIETMAP_REVERSE_V4"

    rows[0]["distance"] = 0.05
    edge = http.post("/locations/address-reverse", json={"latitude": 21.0, "longitude": 105.8}).json()
    assert edge["needs_admin_review"] is False and edge["location_verification_token"]

    for distance in (0.050001, 0.25, 0.6, -0.001, None):
        rows[0]["distance"] = distance
        far = http.post("/locations/address-reverse", json={"latitude": 21.0, "longitude": 105.8}).json()
        assert far["needs_admin_review"] is True
        assert far["location_verification_token"] is None
        assert far["requires_user_confirmation"] is True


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
