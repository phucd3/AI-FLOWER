"""Fail-closed authorization and exposure accounting for the isolated W02 program."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.models import Seller, User

TECHNICAL_MAX_VND = 2_147_483_647
BUSINESS_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
REQUIRED_SOURCES = {"LEGAL", "PROVIDER", "ACCOUNT", "RISK"}
LIMIT_FIELDS = ("max_vnd", "daily_vnd", "monthly_vnd", "balance_vnd", "pending_vnd", "liability_vnd")


@dataclass(frozen=True)
class Limits:
    rule_ids: tuple
    min_vnd: int
    max_vnd: int
    daily_vnd: int
    monthly_vnd: int
    balance_vnd: int
    pending_vnd: int
    liability_vnd: int


@dataclass(frozen=True)
class Exposure:
    daily: Decimal | int = 0
    monthly: Decimal | int = 0
    balance: Decimal | int = 0
    pending: Decimal | int = 0
    liability: Decimal | int = 0


def combine(rows):
    if not REQUIRED_SOURCES <= {row["source"] for row in rows}:
        return None
    minimum = max(row["min_vnd"] for row in rows)
    ceilings = {field: min(row[field] for row in rows) for field in LIMIT_FIELDS}
    if any(ceiling < minimum for ceiling in ceilings.values()):
        return None
    return Limits(tuple(sorted(row["id"] for row in rows)), minimum, **ceilings)


def intersect(current, original):
    if current is None or original is None:
        return None
    minimum = max(current.min_vnd, original.min_vnd)
    ceilings = {field: min(getattr(current, field), getattr(original, field)) for field in LIMIT_FIELDS}
    if any(ceiling < minimum for ceiling in ceilings.values()):
        return None
    return Limits(tuple(sorted(set(current.rule_ids + original.rule_ids))), minimum, **ceilings)


def headroom(limits, exposure):
    return max(0, int(min(
        limits.max_vnd, TECHNICAL_MAX_VND, limits.daily_vnd - exposure.daily,
        limits.monthly_vnd - exposure.monthly, limits.balance_vnd - exposure.balance,
        limits.pending_vnd - exposure.pending, limits.liability_vnd - exposure.liability,
    )))


def test_database(db):
    if (not settings.payment_policy_test_enabled or settings.app_env != "integration-test"
            or db.get_bind().dialect.name != "postgresql"):
        return False
    if not db.scalar(text("""
        SELECT current_database() ~ '^flower_w02_[a-z0-9_]+$'
           AND to_regclass('public.payment_policy_rules') IS NOT NULL
           AND to_regclass('public.commercial_provenance') IS NOT NULL
    """)):
        return False
    return db.scalar(text("SELECT data_mode = 'TEST' FROM public.commercial_provenance")) is True


def mock_reconciliation_available(db):
    return (not settings.recovery_mode and settings.policy_reconciliation_enabled and test_database(db))


def verification(db, owner):
    if owner is None or owner.status != "ACTIVE":
        return None
    if owner.role == "CUSTOMER":
        return "VERIFIED" if owner.email_verified_at is not None else None
    if owner.role == "SELLER":
        status = db.scalar(text("SELECT verification_status FROM public.sellers WHERE user_id=:u"), {"u":owner.id})
        return "VERIFIED" if status == "VERIFIED" else None
    if owner.role == "DRIVER":
        status = db.scalar(text("SELECT status FROM public.driver_profiles WHERE user_id=:u"), {"u":owner.id})
        return "VERIFIED" if status in {"AVAILABLE", "BUSY", "OFFLINE"} else None
    return None


def limits_for(db, owner, operation, provider, now):
    verified = verification(db, owner)
    if not verified:
        return None
    rows = db.execute(text("""
        SELECT * FROM (
            SELECT DISTINCT ON (source, subject_id) *
            FROM public.payment_policy_rules
            WHERE operation=:op AND role=:role AND verification=:verification AND provider=:provider
              AND currency='VND' AND (subject_id IS NULL OR subject_id=:subject)
              AND effective_at <= :now
            ORDER BY source, subject_id, effective_at DESC
        ) current_rules
    """), {"op":operation, "role":owner.role, "verification":verified, "provider":provider,
           "subject":owner.id, "now":now}).mappings().all()
    return None if any(row["expires_at"] <= now for row in rows) else combine(rows)


def snapshot_limits(db, rule_ids):
    if not rule_ids:
        return None
    rows = db.execute(text("""
        SELECT * FROM public.payment_policy_rules WHERE id = ANY(CAST(:ids AS uuid[]))
    """), {"ids":list(rule_ids)}).mappings().all()
    if len(rows) != len(rule_ids):
        return None
    return combine(rows)


def business_windows(now):
    local = now.astimezone(BUSINESS_TZ)
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    month = day.replace(day=1)
    return day, day + timedelta(days=1), month, (month.replace(day=28) + timedelta(days=4)).replace(day=1)


def lock_exposure(db):
    # Call after acquiring the relevant owner/financial entity row locks.
    db.execute(text("SELECT pg_advisory_xact_lock(414914069, 3)"))


def liability_upper_bound(db, excluding=None):
    if settings.financial_ledger_w03_test_enabled:
        from app.services import financial_ledger_w03 as ledger

        net = ledger.custody_report(db)["known_net_vnd"]
        pending = db.scalar(text("""
            SELECT coalesce(sum(amount_vnd),0) FROM public.customer_wallet_fundings
            WHERE status IN ('UNKNOWN','PENDING')
              AND (CAST(:excluded AS uuid) IS NULL OR id <> CAST(:excluded AS uuid))
        """), {"excluded":excluding})
        return net + pending
    # Deliberately conservative. Seller and Driver credits are gross upper bounds
    # until verified cash-settlement projections are available. Review receipts
    # are liabilities even when the associated intent was cancelled.
    return db.scalar(text("""
        SELECT
          (SELECT coalesce(sum(balance),0) FROM public.wallets w JOIN public.users u
           ON u.id=w.user_id WHERE u.role='CUSTOMER')
          + (SELECT coalesce(sum(amount),0) FROM public.wallet_transactions
             WHERE status='COMPLETED' AND tx_type IN ('SELLER_PAYOS_TOPUP','SELLER_SETTLEMENT'))
          + (SELECT coalesce(sum(amount),0) FROM public.driver_wallet_credits)
          + (SELECT coalesce(sum(amount),0) FROM public.payments
             WHERE method IN ('PAYOS','WALLET') AND status IN ('PAID','PARTIALLY_REFUNDED'))
          + (SELECT coalesce(sum(amount_vnd),0) FROM public.customer_wallet_fundings
             WHERE status IN ('UNKNOWN','PENDING')
               AND (CAST(:excluded AS uuid) IS NULL OR id <> CAST(:excluded AS uuid)))
          + (SELECT coalesce(sum(amount_vnd),0) FROM public.external_payment_receipts
             WHERE disposition='REVIEW')
    """), {"excluded":excluding})


def funding_exposure(db, owner, now, excluding=None):
    day, next_day, month, next_month = business_windows(now)
    row = db.execute(text("""
        SELECT
            coalesce(sum(amount_vnd) FILTER (WHERE status='PAID'
                AND coalesce(policy_applied_at,updated_at) >= :day
                AND coalesce(policy_applied_at,updated_at) < :next_day),0),
            coalesce(sum(amount_vnd) FILTER (WHERE status='PAID'
                AND coalesce(policy_applied_at,updated_at) >= :month
                AND coalesce(policy_applied_at,updated_at) < :next_month),0),
            coalesce(sum(amount_vnd) FILTER (WHERE status IN ('UNKNOWN','PENDING')),0)
        FROM public.customer_wallet_fundings WHERE customer_id=:uid
          AND (CAST(:excluded AS uuid) IS NULL OR id <> CAST(:excluded AS uuid))
    """), {"uid":owner.id,"day":day,"next_day":next_day,"month":month,"next_month":next_month,
           "excluded":excluding}).one()
    balance = db.scalar(text("""
        SELECT coalesce(max(balance),0) FROM public.wallets WHERE user_id=:uid
    """), {"uid":owner.id})
    if owner.role == "SELLER":
        balance += db.scalar(text("""
            SELECT coalesce(sum(t.amount),0) FROM public.wallet_transactions t
            JOIN public.wallets w ON w.id=t.wallet_id WHERE w.user_id=:uid AND t.status='COMPLETED'
              AND t.tx_type IN ('SELLER_PAYOS_TOPUP','SELLER_SETTLEMENT')
        """), {"uid":owner.id})
    daily, monthly, pending = row
    return Exposure(daily + pending, monthly + pending, balance + pending, pending,
                    liability_upper_bound(db, excluding))


def require_action(db, operation):
    if not settings.payment_policy_test_enabled:
        return
    flag = {"WALLET_SPEND":settings.policy_wallet_spending_enabled,
            "REFUND":settings.policy_refund_enabled,"WITHDRAWAL":settings.policy_withdrawal_enabled}[operation]
    if settings.recovery_mode or not flag or not test_database(db):
        raise HTTPException(503, "PAYMENT_ACTION_DISABLED")


def authorize_internal(db, owner_id, operation, reference, amount, *, balance_after=0, held_after=0,
                       liability_delta=0):
    """Record quota use in the same transaction as the application ledger entry."""
    if not settings.payment_policy_test_enabled:
        return
    require_action(db, operation)
    if (type(amount) not in (int, Decimal) or isinstance(amount, Decimal) and not amount.is_finite()
            or not 0 < amount <= TECHNICAL_MAX_VND or amount != int(amount)):
        raise HTTPException(422, "PAYMENT_AMOUNT_INVALID")
    lock_exposure(db)
    if operation in ("WALLET_SPEND", "WITHDRAWAL") and settings.financial_ledger_w03_test_enabled:
        from app.services import financial_ledger_w03 as ledger

        ledger.require_expansion(db)
    params = {"op":operation,"ref":str(reference),"owner":owner_id,"amount":int(amount)}
    prior = db.execute(text("""
        SELECT subject_id, amount_vnd FROM public.payment_policy_activity WHERE operation=:op AND reference=:ref
    """), params).one_or_none()
    if prior:
        if tuple(prior) != (owner_id, amount):
            raise HTTPException(409, "PAYMENT_REFERENCE_CONFLICT")
        return
    now = datetime.now(timezone.utc)
    limit = limits_for(db, db.get(User, owner_id), operation, "INTERNAL", now)
    if limit is None:
        raise HTTPException(409, "PAYMENT_POLICY_REQUIRED")
    day, next_day, month, next_month = business_windows(now)
    daily, monthly = db.execute(text("""
        SELECT coalesce(sum(amount_vnd) FILTER (WHERE posted_at >= :day AND posted_at < :next_day),0),
               coalesce(sum(amount_vnd) FILTER (WHERE posted_at >= :month AND posted_at < :next_month),0)
        FROM public.payment_policy_activity WHERE subject_id=:owner AND operation=:op
    """), {**params,"day":day,"next_day":next_day,"month":month,"next_month":next_month}).one()
    if (not limit.min_vnd <= amount <= limit.max_vnd or daily+amount > limit.daily_vnd
            or monthly+amount > limit.monthly_vnd or balance_after > limit.balance_vnd
            or held_after > limit.pending_vnd or liability_upper_bound(db)+liability_delta > limit.liability_vnd):
        raise HTTPException(409, "PAYMENT_POLICY_LIMIT")
    db.execute(text("""
        INSERT INTO public.payment_policy_activity(operation,reference,subject_id,amount_vnd,rule_ids,posted_at)
        VALUES (:op,:ref,:owner,:amount,CAST(:rules AS uuid[]),:now)
    """), {**params, "rules":list(limit.rule_ids), "now":now})
