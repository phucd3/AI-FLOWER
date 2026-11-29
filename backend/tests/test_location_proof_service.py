from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import HTTPException
from pydantic import SecretStr

from app.config import settings
from app.services.location_proof_service import (
    _decode,
    issue_location_proof,
    location_payload_digest,
    _proof_key,
    store_provider_approval,
)
from app.services.routing_location_service import location_fingerprint


@pytest.fixture(autouse=True)
def signing_key(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", SecretStr("location-proof-test-signing-key"))


def location(**updates):
    values = {"id": 17, "address": "48 Ngọc Trục, Đại Mỗ", "city": "Hà Nội",
              "district": "Nam Từ Liêm", "latitude": 21.0000000, "longitude": 105.8000000}
    values.update(updates)
    return SimpleNamespace(**values)


def test_location_proof_is_bound_to_user_kind_and_exact_provider_fields():
    user = SimpleNamespace(id=42, role="CUSTOMER")
    point = location()
    token = issue_location_proof(user, "customer-address", point, "VIETMAP_PLACE_V4", "ref-id")
    claims = _decode(token, user, "customer-address", point)
    assert claims["source"] == "VIETMAP_PLACE_V4"
    with pytest.raises(HTTPException, match="LOCATION_VERIFICATION_MISMATCH"):
        _decode(token, SimpleNamespace(id=43, role="CUSTOMER"), "customer-address", point)
    with pytest.raises(HTTPException, match="LOCATION_VERIFICATION_MISMATCH"):
        _decode(token, user, "shop", point)
    with pytest.raises(HTTPException, match="LOCATION_VERIFICATION_MISMATCH"):
        _decode(token, user, "customer-address", location(address="Other street"))


def test_expired_location_proof_is_rejected():
    user = SimpleNamespace(id=42, role="CUSTOMER")
    point = location()
    now = datetime.now(timezone.utc)
    token = jwt.encode({
        "sub": "42", "role": "CUSTOMER", "kind": "customer-address",
        "location": location_payload_digest("customer-address", point),
        "source": "VIETMAP_PLACE_V4", "evidence": "0" * 64,
        "iat": now - timedelta(minutes=11), "exp": now - timedelta(minutes=1), "jti": "expired",
    }, _proof_key(), algorithm="HS256")
    with pytest.raises(HTTPException, match="LOCATION_VERIFICATION_EXPIRED_OR_INVALID"):
        _decode(token, user, "customer-address", point)


def test_provider_approval_is_persisted_as_provider_and_preserves_admin_decision(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    user = SimpleNamespace(id=42, role="SELLER")
    point = location()
    token = issue_location_proof(user, "shop", point, "VIETMAP_REVERSE_V4", "reverse-result")

    class Result:
        def __init__(self, row=None): self.row = row
        def one_or_none(self): return self.row

    class FakeDB:
        def __init__(self, row=None): self.row = row; self.calls = []
        def execute(self, statement, params):
            self.calls.append((str(statement), params))
            return Result(self.row) if len(self.calls) == 1 else Result()

    db = FakeDB()
    assert store_provider_approval(db, user, "shop", point.id, point, token) is True
    assert len(db.calls) == 2
    assert db.calls[1][1]["source"] == "VIETMAP_REVERSE_V4"
    assert db.calls[1][1]["fingerprint"] == location_fingerprint("shop", point)
    assert db.calls[1][1]["evidence_hash"] and db.calls[1][1]["revision"]

    preserved = FakeDB(SimpleNamespace(fingerprint=location_fingerprint("shop", point), verification_source="ADMIN"))
    assert store_provider_approval(preserved, user, "shop", point.id, point, token) is True
    assert len(preserved.calls) == 1


def test_invalid_or_expired_proof_never_creates_automatic_approval(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    user = SimpleNamespace(id=42, role="CUSTOMER")
    db = SimpleNamespace(execute=lambda *_: pytest.fail("invalid proof must not access persistence"))
    assert store_provider_approval(db, user, "customer-address", 17, location(), None) is False
    with pytest.raises(HTTPException, match="LOCATION_VERIFICATION_EXPIRED_OR_INVALID"):
        store_provider_approval(db, user, "customer-address", 17, location(), "forged-token")
