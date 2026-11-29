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
    with pytest.raises(HTTPException, match="LOCATION_VERIFICATION_MISMATCH"):
        _decode(token, user, "customer-address", location(latitude=21.0000001))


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


def test_proof_rejects_unsupported_source_and_malformed_jti():
    user = SimpleNamespace(id=42, role="CUSTOMER")
    point = location()
    now = datetime.now(timezone.utc)
    claims = {
        "sub": "42", "role": "CUSTOMER", "kind": "customer-address",
        "location": location_payload_digest("customer-address", point),
        "source": "ADMIN", "evidence": "0" * 64,
        "iat": now, "exp": now + timedelta(minutes=10), "jti": "not-a-uuid",
    }
    token = jwt.encode(claims, _proof_key(), algorithm="HS256")
    with pytest.raises(HTTPException, match="LOCATION_VERIFICATION_MISMATCH"):
        _decode(token, user, "customer-address", point)
    with pytest.raises(ValueError, match="Unsupported provider proof source"):
        issue_location_proof(user, "customer-address", point, "ADMIN", "manual")


def test_provider_approval_is_persisted_as_provider_and_preserves_admin_decision(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    user = SimpleNamespace(id=42, role="SELLER")
    point = location()
    token = issue_location_proof(user, "shop", point, "VIETMAP_REVERSE_V4", "reverse-result")

    class Result:
        def __init__(self, row=None, scalar=None, rowcount=1): self.row = row; self.scalar = scalar; self.rowcount = rowcount
        def one_or_none(self): return self.row
        def scalar_one_or_none(self): return self.scalar
        def scalar_one(self): return self.scalar

    class FakeDB:
        used_jtis = set()
        def __init__(self, row=None): self.row = row; self.calls = []
        def execute(self, statement, params):
            self.calls.append((str(statement), params))
            sql = str(statement)
            if "consume_routing_location_proof" in sql:
                jti = params["proof_jti"]
                if jti in self.used_jtis:
                    return Result(scalar=False, rowcount=0)
                self.used_jtis.add(jti)
                return Result(scalar=True, rowcount=1)
            if "SELECT fingerprint, verification_source" in sql:
                return Result(self.row)
            return Result()

    db = FakeDB()
    assert store_provider_approval(db, user, "shop", point.id, point, token, user_confirmed=True) is True
    assert len(db.calls) == 3
    assert db.calls[2][1]["source"] == "VIETMAP_REVERSE_V4"
    assert db.calls[2][1]["fingerprint"] == location_fingerprint("shop", point)
    assert db.calls[2][1]["evidence_hash"] and db.calls[2][1]["revision"]
    assert db.calls[0][1]["proof_jti"]

    preserved_token = issue_location_proof(user, "shop", point, "VIETMAP_PLACE_V4", "new-place")
    preserved = FakeDB(SimpleNamespace(fingerprint=location_fingerprint("shop", point), verification_source="ADMIN"))
    assert store_provider_approval(preserved, user, "shop", point.id, point, preserved_token, user_confirmed=True) is True
    assert len(preserved.calls) == 2


def test_provider_proof_requires_confirmation_and_is_single_use(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    user = SimpleNamespace(id=42, role="CUSTOMER")
    point = location()
    token = issue_location_proof(user, "customer-address", point, "VIETMAP_PLACE_V4", "place-ref")

    class Result:
        def __init__(self, row=None, scalar=None, rowcount=1): self.row = row; self.scalar = scalar; self.rowcount = rowcount
        def one_or_none(self): return self.row
        def scalar_one_or_none(self): return self.scalar
        def scalar_one(self): return self.scalar

    class FakeDB:
        used = set()
        def __init__(self): self.calls = []
        def execute(self, statement, params=None):
            self.calls.append((str(statement), params))
            if "consume_routing_location_proof" in str(statement):
                jti = params["proof_jti"]
                if jti in self.used:
                    return Result(scalar=False, rowcount=0)
                self.used.add(jti)
                return Result(scalar=True, rowcount=1)
            return Result()

    db = FakeDB()
    with pytest.raises(HTTPException, match="LOCATION_CONFIRMATION_REQUIRED"):
        store_provider_approval(db, user, "customer-address", point.id, point, token)
    assert db.calls == []
    assert store_provider_approval(db, user, "customer-address", point.id, point, token, user_confirmed=True)
    with pytest.raises(HTTPException, match="LOCATION_VERIFICATION_REPLAYED"):
        store_provider_approval(FakeDB(), user, "customer-address", 18, point, token, user_confirmed=True)


def test_invalid_or_expired_proof_never_creates_automatic_approval(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    user = SimpleNamespace(id=42, role="CUSTOMER")
    db = SimpleNamespace(execute=lambda *_: pytest.fail("invalid proof must not access persistence"))
    assert store_provider_approval(db, user, "customer-address", 17, location(), None) is False
    with pytest.raises(HTTPException, match="LOCATION_VERIFICATION_EXPIRED_OR_INVALID"):
        store_provider_approval(db, user, "customer-address", 17, location(), "forged-token")
