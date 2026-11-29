"""Disposable PostgreSQL check for provider-location migration and proofs."""

from concurrent.futures import ThreadPoolExecutor
import os
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app import commercial_runtime as target
from app.config import settings
from app.database import SessionLocal, engine
from app.models import CustomerAddress, User
from app.services.location_proof_service import _decode, issue_location_proof, store_provider_approval
from app.services.routing_location_service import location_fingerprint, review_location


def _attempt(sql, params):
    with SessionLocal() as db:
        try:
            db.execute(text(sql), params)
            db.commit()
        except IntegrityError:
            db.rollback()
            return False
    return True


def run():
    url = make_url(settings.database_url)
    if (os.environ.get("AI_FLOWER_DISPOSABLE_PG_PROBE") != "true"
            or settings.commercial_data_mode != "TEST"
            or url.database != target.DATABASE
            or url.username != target.RUNTIME_ROLE
            or url.host not in {"db.railway.internal", "pgvector.railway.internal"}):
        raise SystemExit("Refusing provider-location integration writes outside the disposable PostgreSQL runner")
    target.verify_provenance(engine, "TEST")
    with SessionLocal() as db:
        identity = db.execute(text("SELECT current_database(), current_user, session_user")).one()
        if identity != (target.DATABASE, target.RUNTIME_ROLE, target.RUNTIME_ROLE):
            raise SystemExit("Refusing provider-location integration writes: database role identity mismatch")
        constraint = db.execute(text("""
            SELECT pg_get_constraintdef(oid)
            FROM pg_constraint
            WHERE conname = 'ck_routing_location_verification_evidence'
              AND conrelid = 'public.routing_location_approvals'::regclass
        """)).scalar_one()
        assert "provider_evidence_hash IS NOT NULL" in constraint
        assert "^[0-9a-f]{64}$" in constraint
        assert db.execute(text("""
            SELECT has_function_privilege(current_user,
                    'public.consume_routing_location_proof(text,timestamp with time zone)', 'EXECUTE')
               AND NOT has_table_privilege(current_user, 'public.routing_location_proof_uses', 'SELECT')
               AND NOT has_table_privilege(current_user, 'public.routing_location_proof_uses', 'INSERT')
               AND NOT has_table_privilege(current_user, 'public.routing_location_proof_uses', 'UPDATE')
               AND NOT has_table_privilege(current_user, 'public.routing_location_proof_uses', 'DELETE')
        """)).scalar_one()
        assert not db.execute(text("""
            SELECT public.consume_routing_location_proof(:jti, CURRENT_TIMESTAMP + INTERVAL '11 minutes')
        """), {"jti": uuid4().hex}).scalar_one()
        assert not db.execute(text("""
            SELECT public.consume_routing_location_proof('malformed', CURRENT_TIMESTAMP + INTERVAL '1 minute')
        """)).scalar_one()
        admin_id = db.execute(text("SELECT id FROM public.users WHERE role = 'ADMIN'")).scalar_one()
        customer_id = db.execute(text("SELECT id FROM public.users WHERE role = 'CUSTOMER'")).scalar_one()

    base = 1_800_000_000 + int(uuid4().hex[:6], 16)
    common = """
        INSERT INTO public.routing_location_approvals
            (kind, subject_id, fingerprint, revision, approved_by, evidence_reference,
             verification_source, provider_evidence_hash)
        VALUES (:kind, :subject_id, :fingerprint, :revision, :approved_by, :evidence_reference,
                :source, :evidence_hash)
    """
    values = {
        "kind": "customer-address", "subject_id": base, "fingerprint": "a" * 64,
        "revision": uuid4().hex, "approved_by": None, "evidence_reference": "test-only",
        "source": "VIETMAP_PLACE_V4", "evidence_hash": "b" * 64,
    }
    assert not _attempt(common, {**values, "subject_id": base, "evidence_hash": None})
    assert not _attempt(common, {**values, "subject_id": base + 1, "evidence_hash": "not-a-hash"})
    assert not _attempt(common, {**values, "subject_id": base + 2, "source": "UNTRUSTED_PROVIDER"})

    # Existing Admin approvals remain valid and cannot be relabelled as provider proofs.
    assert _attempt(common, {**values, "subject_id": base + 3, "source": "ADMIN",
                             "approved_by": admin_id, "evidence_hash": None})
    assert not _attempt(common, {**values, "subject_id": base + 4, "source": "ADMIN",
                                "approved_by": None, "evidence_hash": None})
    assert not _attempt(common, {**values, "subject_id": base + 5, "source": "ADMIN",
                                "approved_by": admin_id, "evidence_hash": "b" * 64})

    provider_subject = base + 6
    assert _attempt(common, {**values, "subject_id": provider_subject})
    # The previous Backend's Admin review updates approved_by without knowing the
    # new source/hash columns. This must remain compatible during code rollback.
    with SessionLocal() as db:
        db.execute(text("""
            UPDATE public.routing_location_approvals SET approved_by = :admin_id
            WHERE kind = :kind AND subject_id = :subject_id
        """), {"admin_id": admin_id, "kind": "customer-address", "subject_id": provider_subject})
        db.commit()

    # Exercise the actual Admin service path: an existing provider approval is
    # converted to an ADMIN decision with its provider hash cleared, so both
    # the stricter CHECK and a rollback to the previous application remain safe.
    with SessionLocal.begin() as db:
        address = CustomerAddress(
            customer_id=customer_id, recipient_name=f"Disposable {base}", recipient_phone=f"{base:010d}",
            address=f"Disposable probe {base}", city="Ha Noi", district="Nam Tu Liem",
            latitude=21.0000000, longitude=105.8000000,
        )
        db.add(address)
        db.flush()
        admin_subject = address.id
        admin_fingerprint = location_fingerprint("customer-address", address)
        db.execute(text(common), {
            "kind": "customer-address", "subject_id": admin_subject, "fingerprint": admin_fingerprint,
            "revision": uuid4().hex, "approved_by": None, "evidence_reference": "provider-test",
            "source": "VIETMAP_PLACE_V4", "evidence_hash": "c" * 64,
        })
    with SessionLocal() as db:
        result = review_location(
            db, db.get(User, admin_id), "customer-address", admin_subject,
            confirmation=(admin_fingerprint, "Admin checked the disposable address"),
        )
        assert result["verified"] is True
        assert result["verification_source"] == "ADMIN"
        assert result["approved_by"] == admin_id
        assert result["provider_evidence_hash"] is None
    with SessionLocal.begin() as db:
        db.execute(text("DELETE FROM public.routing_location_approvals WHERE kind='customer-address' AND subject_id=:id"),
                   {"id": admin_subject})
        db.execute(text("DELETE FROM public.customer_addresses WHERE id=:id"), {"id": admin_subject})

    user = SimpleNamespace(id=customer_id, role="CUSTOMER")
    point = SimpleNamespace(id=base + 7, address="48 Ngoc Truc", city="Ha Noi", district="Nam Tu Liem",
                            latitude=21.0, longitude=105.8)
    token = issue_location_proof(user, "customer-address", point, "VIETMAP_REVERSE_V4", "disposable-test")
    proof_jti = _decode(token, user, "customer-address", point)["jti"]
    subject_ids = (base + 7, base + 8)

    with SessionLocal() as db:
        assert store_provider_approval(db, user, "customer-address", base + 7, point, token, user_confirmed=True)
        db.rollback()

    def consume(subject_id):
        with SessionLocal() as db:
            try:
                store_provider_approval(db, user, "customer-address", subject_id, point, token,
                                        user_confirmed=True)
                db.commit()
                return "accepted"
            except HTTPException as error:
                db.rollback()
                return error.detail

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(consume, subject_ids))
    assert sorted(outcomes) == ["LOCATION_VERIFICATION_REPLAYED", "accepted"]
    assert consume(base + 9) == "LOCATION_VERIFICATION_REPLAYED"

    # The runtime may consume a proof through the narrow function, but cannot
    # directly create, rewrite or erase nonce history.
    with SessionLocal() as db:
        try:
            db.execute(text("UPDATE public.routing_location_proof_uses SET expires_at = expires_at"))
            db.commit()
        except ProgrammingError:
            db.rollback()
        else:
            raise AssertionError("runtime role unexpectedly updated proof-use records")
        try:
            db.execute(text("DELETE FROM public.routing_location_proof_uses WHERE proof_jti = :jti"),
                       {"jti": proof_jti})
            db.commit()
        except ProgrammingError:
            db.rollback()
        else:
            raise AssertionError("runtime role unexpectedly deleted proof-use records")
        db.execute(text("""
            DELETE FROM public.routing_location_approvals
            WHERE kind = 'customer-address' AND subject_id BETWEEN :first AND :last
        """), {"first": base, "last": base + 9})
        db.commit()

    print("PASS PostgreSQL 16 evidence/hash/source checks, Admin service conversion, old-Backend review compatibility, and concurrent one-use proof")


if __name__ == "__main__":
    run()
