"""Versioned REVIEW evidence and transaction-scoped decision controls for TEST."""
from hashlib import sha256
from json import dumps
import logging

from fastapi import HTTPException
from sqlalchemy import select, text

from app.config import settings
from app.models import User
from app.services import financial_ledger_w03 as ledger

logger = logging.getLogger(__name__)

# Shared by authorized queues. Never project evidence fingerprints into the UI.
LATEST_JOIN = """
    LEFT JOIN LATERAL (
        SELECT version,verifier_id,verified_at,expires_at FROM public.w084_review_verification
        WHERE case_id=d.id ORDER BY version DESC LIMIT 1
    ) vfy ON true
"""
LATEST_FIELDS = """vfy.version AS evidence_version,vfy.verifier_id,vfy.verified_at,vfy.expires_at,
    (d.status='PENDING' AND (vfy.version IS NULL OR vfy.expires_at<=clock_timestamp())) AS verification_required"""


def require_schema(db):
    if (settings.recovery_mode or not ledger.active(db) or not db.scalar(text(
        "SELECT to_regclass('public.w084_review_control') IS NOT NULL AND "
        "to_regclass('public.w084_review_verification') IS NOT NULL"
    ))):
        raise HTTPException(503, "W084_REVIEW_UNAVAILABLE", headers={"Retry-After":"60"})


def require_intake(db):
    require_schema(db)
    if settings.demo_read_only or not settings.policy_reconciliation_enabled:
        raise HTTPException(503, "W084_REVIEW_INTAKE_DISABLED", headers={"Retry-After":"60"})


def switches(db, *, lock=False):
    sql = ("SELECT public.w084_lock_review_control()" if lock else
           "SELECT ARRAY[release_enabled,return_enabled] FROM public.w084_review_control WHERE singleton")
    release, external = db.scalar(text(sql)) or (False, False)
    intake = settings.policy_reconciliation_enabled and not (settings.recovery_mode or settings.demo_read_only)
    return {"review_release_enabled": intake and release, "review_return_enabled": intake and external}


def require_decision(db, action, *, lock=False):
    require_intake(db)
    key = "review_release_enabled" if action == "RELEASE" else "review_return_enabled"
    if not switches(db, lock=lock)[key]:
        logger.warning("review_decision_blocked action=%s", action)
        raise HTTPException(503, "W084_REVIEW_DECISION_DISABLED", headers={"Retry-After":"60"})


def require_admins(db, *actors):
    eligible = set(db.scalars(select(User.id).where(
        User.id.in_(actors), User.role=="ADMIN", User.status=="ACTIVE"
    ).order_by(User.id).with_for_update(read=True)))
    if eligible != set(actors) or not eligible <= settings.financial_admin_user_ids:
        raise HTTPException(403, "W03_FINANCIAL_ADMIN_REQUIRED")


def latest(db, case_id):
    return db.execute(text("""
        SELECT * FROM public.w084_review_verification WHERE case_id=:id ORDER BY version DESC LIMIT 1
    """), {"id":case_id}).mappings().one_or_none()


def describe(row, verification):
    return {**row, "evidence_version":verification["version"] if verification else None,
            **{key:verification[key] if verification else None for key in ("verifier_id","verified_at","expires_at")}}


def fingerprint(source, intent, proof):
    facts = dict(source)
    if intent:
        facts["funding"] = {k:intent[k] for k in ("id","customer_id","reference","provider","provider_link_id",
                           "amount_vnd","status","policy_owner_role","ledger_id")}
    if proof:
        facts["proof"] = {k:proof[k] for k in ("attempt_id","order_id","original_transaction_id",
                         "payer_proof","entitlement_proof","beneficiary_id")}
    return sha256(dumps(facts, default=str, sort_keys=True).encode()).hexdigest()


def append(db, case_id, actor, key, reason, evidence, facts, *, previous=None):
    older = db.execute(text("""
        SELECT * FROM public.w084_review_verification WHERE case_id=:id AND request_key=:key
    """), {"id":case_id,"key":key}).mappings().one_or_none()
    if older:
        if (older["verifier_id"],older["reason"],older["evidence"],older["fingerprint"]) != (actor,reason,evidence,facts):
            raise HTTPException(409, "W03_IDEMPOTENCY_CONFLICT")
        return older
    if previous and previous["evidence"].casefold()==evidence.casefold():
        raise HTTPException(409, "W084_NEW_VERIFICATION_EVIDENCE_REQUIRED")
    return db.execute(text("""
        WITH stamp AS (SELECT clock_timestamp() AS verified)
        INSERT INTO public.w084_review_verification
            (case_id,version,request_key,verifier_id,reason,evidence,fingerprint,verified_at,expires_at)
        SELECT :id,:version,:key,:actor,:reason,:evidence,:facts,verified,verified+make_interval(secs=>:ttl)
        FROM stamp RETURNING *
    """), {"id":case_id,"version":previous["version"]+1 if previous else 1,"key":key,"actor":actor,
           "reason":reason,"evidence":evidence,"facts":facts,"ttl":settings.review_verification_ttl_seconds
    }).mappings().one()


def require_current(db, verification, supplied_version):
    if not verification or not verification["verified_at"]:
        raise HTTPException(409, "W084_REVIEW_VERIFICATION_REQUIRED")
    if supplied_version != verification["version"]:
        raise HTTPException(409, "W084_REVIEW_EVIDENCE_VERSION_CHANGED")
    if verification["expires_at"] <= db.scalar(text("SELECT clock_timestamp()")):
        raise HTTPException(409, "W084_REVIEW_VERIFICATION_EXPIRED")


def counts(db):
    return dict(db.execute(text(f"""
        SELECT count(*) FILTER (WHERE vfy.version IS NULL) AS review_unverified,
               count(*) FILTER (WHERE vfy.expires_at<=clock_timestamp()) AS review_expired
        FROM public.w03_funding_resolution d {LATEST_JOIN} WHERE d.status='PENDING'
    """)).mappings().one())
