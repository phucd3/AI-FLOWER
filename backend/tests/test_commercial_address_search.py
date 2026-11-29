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
        "address": "10 Test Street, phường Đại Mỗ", "city": "Hà Nội", "district": "Nam Từ Liêm",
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
    assert value["address"] == "48 Ngoc Truc, phường Đại Mỗ"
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


def test_ward_only_place_is_map_hint_and_reverse_keeps_provider_area_separate(client, monkeypatch):
    http, user = client
    ward_display = "Phường Đại Mỗ, Nam Từ Liêm, Thành phố Hà Nội, Đại Mỗ, Hà Nội"

    def provider(path, key, params):
        if path == "place":
            return {"address": ward_display, "ward": "Đại Mỗ", "district": "Nam Từ Liêm",
                    "city": "Hà Nội", "lat": 21.0, "lng": 105.8}
        return [{"address": ward_display, "name": "Phường Đại Mỗ", "distance": 0.018,
                 "boundaries": [{"type": 0, "full_name": "Thành phố Hà Nội"},
                                {"type": 1, "name": "Nam Từ Liêm"},
                                {"type": 2, "full_name": "Phường Đại Mỗ"}]}]

    monkeypatch.setattr(address_search, "vietmap_lookup", provider)
    place = http.post("/locations/address-place", json={"ref_id": "vm:WARD:fixture"}).json()
    assert place["street_detail"] == "" and place["ward"] == "phường Đại Mỗ"
    assert place["address"] == "phường Đại Mỗ" and not place["location_verification_token"]
    result = http.post("/locations/address-reverse", json={"latitude": 21.0001, "longitude": 105.8001}).json()
    assert result["street_detail"] == "" and result["city"] == "Hà Nội"
    customer_address = SimpleNamespace(**{**result, "address": "48 Ngọc Trục, phường Đại Mỗ"})
    claims = _decode(result["location_verification_token"], user, "customer-address", customer_address)
    assert claims["scope"] == "provider-pin-v2"
    customer_address.latitude += 0.0000001
    with pytest.raises(address_search.HTTPException, match="LOCATION_VERIFICATION_MISMATCH"):
        _decode(result["location_verification_token"], user, "customer-address", customer_address)
