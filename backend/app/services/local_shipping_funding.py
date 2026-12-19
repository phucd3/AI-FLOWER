"""Seller-funded local freight backed by reconciled Seller revenue on TEST."""

from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.config import settings
from app.services import commercial_money


HOLD = "SELLER_LOCAL_SHIP_HOLD"
RELEASE = "SELLER_LOCAL_SHIP_RELEASE"
CAPTURE = "SELLER_LOCAL_SHIP_CAPTURE"
REVERSAL = "SELLER_LOCAL_SHIP_REVERSAL"
MOVEMENTS = (HOLD, RELEASE, CAPTURE, REVERSAL)


def installed(db):
    return db.get_bind().dialect.name == "postgresql" and db.scalar(text(
        "SELECT to_regclass('public.local_shipping_funding_events') IS NOT NULL"
    ))


def _enabled(db):
    if (not settings.commercial_live or settings.commercial_data_mode != "TEST"
            or settings.commercial_operational_guard_enabled or settings.recovery_mode or settings.demo_read_only
            or settings.financial_ledger_w03_test_enabled or not installed(db)):
        return False
    if not db.scalar(text("""
        SELECT to_regclass('public.local_shipping_voucher_allocations') IS NOT NULL
           AND to_regclass('public.commercial_provenance') IS NOT NULL
    """)):
        return False
    return db.scalar(text("SELECT data_mode FROM public.commercial_provenance")) == "TEST"


def available(db):
    return settings.mixed_checkout_available and _enabled(db)


def _require(db, *, checkout=False):
    from app.commercial_cod import require_finance_closed

    require_finance_closed()
    if not (available(db) if checkout else _enabled(db)):
        raise HTTPException(503, "Chưa có luồng giữ tiền tài trợ cước nội thành trên TEST.")


def _seller_wallet(db, parcel_id):
    # Checkout already holds its Order and voucher locks. An eligible Seller
    # must have an existing funded wallet. Serialize against withdrawal on that row.
    db.flush()
    wallet = db.execute(text("""
        SELECT w.id, w.is_active
        FROM public.seller_orders p JOIN public.sellers s ON s.id=p.seller_id
        JOIN public.wallets w ON w.user_id=s.user_id AND w.currency='VND'
        WHERE p.id=:parcel FOR UPDATE OF w
    """), {"parcel": parcel_id}).one_or_none()
    if wallet is None:
        raise HTTPException(409, "Seller chưa có số dư doanh thu khả dụng để tài trợ cước.")
    return wallet


def _event(db, parcel_id, kind, case_id=None):
    return db.execute(text("""
        SELECT kind, wallet_id, amount_vnd, ledger_id, actor_id
        FROM public.local_shipping_funding_events
        WHERE parcel_id=:parcel AND kind=:kind AND case_id IS NOT DISTINCT FROM :case
    """), {"parcel": parcel_id, "kind": kind, "case": case_id}).mappings().one_or_none()


def _whole(amount):
    if isinstance(amount, bool) or not isinstance(amount, (int, Decimal)):
        raise HTTPException(422, "Tài trợ cước phải là số nguyên VND dương.")
    amount = Decimal(amount)
    if not commercial_money.is_whole(amount) or not 1 <= amount <= commercial_money.MAX_ORDER_AMOUNT:
        raise HTTPException(422, "Tài trợ cước phải là số nguyên VND dương.")
    return int(amount)


def _post(db, parcel_id, wallet_id, kind, amount, *, case_id=None, actor_id=None):
    try:
        return db.execute(text("""
            INSERT INTO public.local_shipping_funding_events
                (parcel_id,wallet_id,kind,amount_vnd,case_id,actor_id)
            VALUES (:parcel,:wallet,:kind,:amount,:case,:actor)
            RETURNING kind,wallet_id,amount_vnd,ledger_id,actor_id
        """), {"parcel": parcel_id, "wallet": wallet_id, "kind": kind, "amount": amount,
               "case": case_id, "actor": actor_id}).mappings().one()
    except DBAPIError as error:
        message = getattr(getattr(error.orig, "diag", None), "message_primary", "")
        if message == "LOCAL_FUNDING_INSUFFICIENT":
            raise HTTPException(409, "Số dư doanh thu đã đối soát của Seller không đủ để tài trợ cước.") from error
        if message and message.startswith("LOCAL_FUNDING_"):
            raise HTTPException(409, "Chứng từ tài trợ cước của Seller chưa khớp.") from error
        raise


def reserve(db, parcel, amount):
    """Reserve the full Seller sponsor amount before checkout commits."""
    _require(db, checkout=True)
    amount = _whole(amount)
    wallet = _seller_wallet(db, parcel.id)
    prior = _event(db, parcel.id, "HOLD")
    if prior:
        if prior["amount_vnd"] != amount or prior["wallet_id"] != wallet.id:
            raise HTTPException(409, "Khoản giữ tài trợ đã được ghi với điều khoản khác.")
        return prior
    if not wallet.is_active:
        raise HTTPException(409, "Ví doanh thu không khả dụng.")
    from app.services.financial_reconciliation import exposure_blocks_payout

    if exposure_blocks_payout(db, parcel.seller_id):
        raise HTTPException(409, "Cần đối soát hoàn tiền hoặc công nợ trước khi tài trợ cước.")
    return _post(db, parcel.id, wallet.id, "HOLD", amount)


def _active_wallet(db, parcel_id):
    _require(db)
    db.flush()
    sponsor_amount = db.scalar(text("""
        SELECT (snapshot->>'seller_funded_vnd')::bigint
        FROM public.local_shipping_voucher_allocations WHERE parcel_id=:parcel
    """), {"parcel": parcel_id})
    if not sponsor_amount:
        return None, None
    wallet = _seller_wallet(db, parcel_id)
    hold = _event(db, parcel_id, "HOLD")
    if hold is None or hold["wallet_id"] != wallet.id or hold["amount_vnd"] != sponsor_amount:
        raise HTTPException(409, "Thiếu bằng chứng giữ đủ nguồn tài trợ cước của Seller.")
    return wallet, hold


def _terminal(db, parcel_id, kind):
    wallet, hold = _active_wallet(db, parcel_id)
    if wallet is None:
        return None
    previous = _event(db, parcel_id, kind)
    if previous:
        return previous
    reversed_amount = db.scalar(text("""
        SELECT coalesce(sum(amount_vnd),0)
        FROM public.local_shipping_funding_events WHERE parcel_id=:parcel AND kind='REVERSAL'
    """), {"parcel": parcel_id})
    return _post(db, parcel_id, wallet.id, kind, hold["amount_vnd"] - reversed_amount)


def release(db, parcel_id):
    """Release the remainder against an immutable pre-handoff cancellation."""
    return _terminal(db, parcel_id, "RELEASE")


def capture(db, parcel_id):
    """Consume the unreversed remainder once after the verified settlement."""
    return _terminal(db, parcel_id, "CAPTURE")


def recover(db, parcel_id, case_id, amount, *, actor_id):
    """Reverse applied funding by case, including a case with zero buyer refund."""
    wallet, _ = _active_wallet(db, parcel_id)
    amount = _whole(amount)
    if wallet is None:
        raise HTTPException(409, "Kiện hàng không có nguồn tài trợ cước Seller.")
    previous = _event(db, parcel_id, "REVERSAL", case_id)
    if previous:
        if previous["amount_vnd"] != amount or previous["actor_id"] != actor_id:
            raise HTTPException(409, "Hồ sơ đảo tài trợ đã được áp dụng với điều khoản khác.")
        return previous
    return _post(db, parcel_id, wallet.id, "REVERSAL", amount, case_id=case_id, actor_id=actor_id)


def ledger_entries(db, wallet_id):
    if not installed(db):
        return ()
    return db.execute(text("""
        SELECT 'SELLER_LOCAL_SHIP_'||kind, coalesce(case_id,parcel_id::text), amount_vnd, ledger_id
        FROM public.local_shipping_funding_events
        WHERE wallet_id=:wallet AND amount_vnd>0
    """), {"wallet": wallet_id})


def balance_breakdown(db, seller_user_id):
    if not installed(db):
        return Decimal(0), Decimal(0)
    return db.execute(text("""
        SELECT coalesce(sum(net) FILTER (WHERE NOT captured),0),
               coalesce(sum(net) FILTER (WHERE captured),0)
        FROM (
            SELECT sum(CASE WHEN e.kind='HOLD' THEN e.amount_vnd
                            WHEN e.kind IN ('RELEASE','REVERSAL') THEN -e.amount_vnd ELSE 0 END) net,
                   bool_or(e.kind='CAPTURE') captured
            FROM public.local_shipping_funding_events e
            JOIN public.wallets w ON w.id=e.wallet_id AND w.user_id=:owner
            GROUP BY e.parcel_id
        ) AS funding
    """), {"owner": seller_user_id}).one()
