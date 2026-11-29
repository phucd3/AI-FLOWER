"""Short-lived provider proofs for commercial delivery locations.

Coordinates are accepted for automatic routing only when they are bound to a
server-verified VIETMAP Place or Reverse response. The token is scoped to the
authenticated owner, location kind, provider coordinates/region and expiry.
The stored approval fingerprints the complete delivery address separately.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.services.routing_location_service import location_fingerprint

PROOF_LIFETIME = timedelta(minutes=10)
PROOF_SOURCES = {"VIETMAP_PLACE_V4", "VIETMAP_REVERSE_V4"}


def _text(value) -> str:
    return " ".join(unicodedata.normalize("NFC", (value or "")).split()).casefold()


def _coordinate(value) -> str | None:
    if value is None:
        return None
    return f"{float(value):.7f}"


def location_payload_digest(kind: str, location, *, provider_pin: bool = False) -> str:
    parts = [
        kind,
        "provider-pin-v2" if provider_pin else _text(location.address),
        _text(location.city),
        _text(location.district),
        _coordinate(location.latitude),
        _coordinate(location.longitude),
    ]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _proof_key() -> bytes:
    secret = settings.jwt_secret.get_secret_value().encode()
    return hmac.digest(secret, b"ai-flower/commercial-location-proof/v1", "sha256")


def issue_location_proof(user, kind: str, location, source: str, provider_evidence: str, *, provider_pin: bool = False) -> str:
    if source not in PROOF_SOURCES:
        raise ValueError("Unsupported provider proof source")
    evidence_hash = hashlib.sha256(provider_evidence.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    return jwt.encode({
        "sub": str(user.id),
        "role": user.role,
        "kind": kind,
        "location": location_payload_digest(kind, location, provider_pin=provider_pin),
        "scope": "provider-pin-v2" if provider_pin else "exact-address-v1",
        "source": source,
        "evidence": evidence_hash,
        "iat": now,
        "exp": now + PROOF_LIFETIME,
        "jti": uuid4().hex,
    }, _proof_key(), algorithm="HS256")


def _decode(token: str, user, kind: str, location) -> dict:
    try:
        claims = jwt.decode(token, _proof_key(), algorithms=["HS256"],
                            options={"require": ["sub", "role", "kind", "location", "source", "evidence", "iat", "exp", "jti"]})
    except jwt.InvalidTokenError:
        raise HTTPException(409, "LOCATION_VERIFICATION_EXPIRED_OR_INVALID") from None
    scope = claims.get("scope", "exact-address-v1")
    if (scope not in ("exact-address-v1", "provider-pin-v2")
            or claims.get("sub") != str(user.id) or claims.get("role") != user.role or claims.get("kind") != kind
            or claims.get("location") != location_payload_digest(kind, location, provider_pin=scope == "provider-pin-v2")
            or not isinstance(claims.get("source"), str) or claims.get("source") not in PROOF_SOURCES
            or not re.fullmatch(r"[0-9a-f]{64}", str(claims.get("evidence", "")))
            or not re.fullmatch(r"[0-9a-f]{32}", str(claims.get("jti", "")))):
        raise HTTPException(409, "LOCATION_VERIFICATION_MISMATCH")
    return claims


def store_provider_approval(db, user, kind: str, subject_id: int, location, token: str | None,
                            *, user_confirmed: bool = False) -> bool:
    """Persist only an authenticated, exact-match proof; otherwise leave manual review intact."""
    if not settings.commercial_live or not token:
        return False
    claims = _decode(token, user, kind, location)
    fingerprint = location_fingerprint(kind, location)
    if not fingerprint:
        raise HTTPException(409, "LOCATION_VERIFICATION_MISMATCH")

    # Confirm the pin alongside the delivery address supplied by the user.
    if not user_confirmed:
        raise HTTPException(409, "LOCATION_CONFIRMATION_REQUIRED")

    expires_at = datetime.fromtimestamp(float(claims["exp"]), tz=timezone.utc)
    consumed = db.execute(text("""
        SELECT public.consume_routing_location_proof(:proof_jti, :expires_at)
    """), {"proof_jti": claims["jti"], "expires_at": expires_at}).scalar_one()
    if not consumed:
        raise HTTPException(409, "LOCATION_VERIFICATION_REPLAYED")

    # Preserve a current human approval instead of downgrading its audit source.
    current = db.execute(text("""
        SELECT fingerprint, verification_source FROM public.routing_location_approvals
        WHERE kind = :kind AND subject_id = :subject_id
    """), {"kind": kind, "subject_id": subject_id}).one_or_none()
    if current and current.fingerprint == fingerprint and current.verification_source == "ADMIN":
        return True

    source = claims["source"]
    evidence_hash = claims["evidence"]
    evidence_reference = f"{source}:{evidence_hash}:USER_CONFIRMED"
    db.execute(text("""
        INSERT INTO public.routing_location_approvals
            (kind, subject_id, fingerprint, revision, approved_by, evidence_reference, approved_at,
             verification_source, provider_evidence_hash)
        VALUES (:kind, :subject_id, :fingerprint, :revision, NULL, :evidence_reference,
                CURRENT_TIMESTAMP AT TIME ZONE 'UTC', :source, :evidence_hash)
        ON CONFLICT (kind, subject_id) DO UPDATE SET
            fingerprint = EXCLUDED.fingerprint,
            revision = EXCLUDED.revision,
            approved_by = NULL,
            evidence_reference = EXCLUDED.evidence_reference,
            approved_at = EXCLUDED.approved_at,
            verification_source = EXCLUDED.verification_source,
            provider_evidence_hash = EXCLUDED.provider_evidence_hash
    """), {"kind": kind, "subject_id": subject_id, "fingerprint": fingerprint,
           "revision": uuid4().hex, "evidence_reference": evidence_reference,
           "source": source, "evidence_hash": evidence_hash})
    return True


def proof_location_kind(role: str) -> str:
    if role == "CUSTOMER":
        return "customer-address"
    if role == "SELLER":
        return "shop"
    raise HTTPException(403, "Tài khoản không có quyền xác minh địa chỉ.")
