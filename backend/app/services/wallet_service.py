"""Wallet service for AI FLOWER marketplace.

Manages customer wallet balances, top-ups, checkout debits, cancellation refunds,
and audit transaction ledgers with idempotency protection.
"""

from decimal import Decimal
from hashlib import sha256
from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.production_policy import require_wallet_mutation_allowed
from app.models import User, Wallet, WalletTransaction
from app.services import commercial_money, payment_policy


class WalletError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def get_or_create_wallet(db: Session, user_id: int, lock: bool = False) -> Wallet:
    """Retrieve existing user wallet or automatically initialize a new zero-balance wallet."""
    # A missing wallet has no row to lock. Serialize first-time creation on its owner.
    if lock and db.scalar(select(User.id).where(User.id == user_id).with_for_update()) is None:
        raise HTTPException(404, "User not found")
    stmt = select(Wallet).where(Wallet.user_id == user_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    wallet = db.scalar(stmt)
    if not wallet:
        # Verify user exists
        user = db.get(User, user_id)
        if not user:
            raise HTTPException(404, "User not found")
        wallet = Wallet(user_id=user_id, balance=Decimal("0.00"), currency="VND", is_active=True)
        db.add(wallet)
        db.flush()
    return wallet


def topup_wallet(
    db: Session,
    user_id: int,
    amount: Decimal,
    description: str = "Nạp tiền vào ví",
    idempotency_key: str | None = None,
) -> WalletTransaction:
    """Simulated wallet top-up for demo & customer funding with idempotency protection."""
    require_wallet_mutation_allowed()
    if amount <= Decimal("0"):
        raise HTTPException(400, "Số tiền nạp phải lớn hơn 0")

    wallet = get_or_create_wallet(db, user_id, lock=True)
    storage_key = None
    if idempotency_key:
        clean_key = idempotency_key.strip()
        if not clean_key or clean_key.startswith(("topup:", "failed-return-refund:")):
            raise HTTPException(400, "Invalid top-up idempotency key")
        storage_key = "topup:" + sha256(f"{user_id}:{clean_key}".encode()).hexdigest()
        # Include previous releases' unprefixed keys for retries on existing wallets.
        existing_tx = db.scalar(select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.tx_type == "TOPUP",
            WalletTransaction.idempotency_key.in_((storage_key, clean_key)),
        ))
        if existing_tx:
            if existing_tx.amount != amount:
                raise HTTPException(409, "Top-up amount differs from the original request")
            return existing_tx

    if amount.as_tuple().exponent < 0:
        raise HTTPException(422, "Số tiền nạp mới phải là số nguyên VND.")
    if not wallet.is_active:
        raise HTTPException(400, "Ví của bạn hiện đang bị khóa")
    if wallet.balance + amount > Decimal("999999999999.99"):
        raise HTTPException(400, "Số dư vượt quá giới hạn lưu trữ của ví")

    wallet.balance += amount
    tx = WalletTransaction(
        wallet_id=wallet.id,
        amount=amount,
        balance_after=wallet.balance,
        tx_type="TOPUP",
        idempotency_key=storage_key,
        status="COMPLETED",
        description=description,
    )
    db.add(tx)
    db.flush()
    return tx


def record_payos_funding_credit(
    db: Session, user_id: int, amount: Decimal, funding_id: str,
) -> WalletTransaction:
    """Credit a provider-confirmed receipt in the same transaction as its reconciliation."""
    require_wallet_mutation_allowed()
    wallet = get_or_create_wallet(db, user_id, lock=True)
    if amount <= 0 or wallet.currency != "VND" or wallet.balance + amount > Decimal("999999999999.99"):
        raise HTTPException(409, "Khoản nạp cần được đối soát thủ công.")
    wallet.balance += amount
    entry = WalletTransaction(
        wallet_id=wallet.id,
        amount=amount,
        balance_after=wallet.balance,
        tx_type="PAYOS_TOPUP",
        idempotency_key=f"payos-wallet:{funding_id}",
        reference_id=funding_id,
        status="COMPLETED",
        description="Nạp tiền vào ví qua payOS",
    )
    db.add(entry)
    db.flush()
    return entry


def pay_with_wallet(
    db: Session,
    user_id: int,
    amount: Decimal,
    order_id: int,
    idempotency_key: str | None = None,
) -> WalletTransaction:
    """Debit wallet for order checkout. Fails with HTTP 400 if balance is insufficient."""
    require_wallet_mutation_allowed()
    if not amount.is_finite() or amount < Decimal("0") or (
        settings.commercial_live and (amount == 0 or not commercial_money.is_whole(amount))
    ):
        raise HTTPException(400, "Số tiền thanh toán không hợp lệ")

    wallet = get_or_create_wallet(db, user_id, lock=True)
    # A concurrent retry can only check the ledger after the first debit commits.
    existing_pay_tx = db.scalar(
        select(WalletTransaction).where(
            WalletTransaction.tx_type == "PAYMENT",
            WalletTransaction.reference_id == str(order_id),
        )
    )
    if existing_pay_tx:
        if (existing_pay_tx.wallet_id != wallet.id or existing_pay_tx.amount != amount
                or existing_pay_tx.status != "COMPLETED"):
            raise HTTPException(409, "Giao dịch ví không khớp với đơn hàng")
        return existing_pay_tx

    if not wallet.is_active:
        raise HTTPException(400, "Ví của bạn đang bị khóa, không thể thanh toán")

    if wallet.balance < amount:
        raise HTTPException(
            400,
            f"Số dư ví không đủ (hiện có: {wallet.balance:,.0f} đ, cần: {amount:,.0f} đ). Vui lòng nạp thêm tiền vào ví.",
        )

    payment_policy.authorize_internal(db, user_id, "WALLET_SPEND", order_id, amount,
                                      balance_after=wallet.balance - amount)
    wallet.balance -= amount
    tx = WalletTransaction(
        wallet_id=wallet.id,
        amount=amount,
        balance_after=wallet.balance,
        tx_type="PAYMENT",
        reference_id=str(order_id),
        idempotency_key=idempotency_key.strip() if idempotency_key else None,
        status="COMPLETED",
        description=f"Thanh toán đơn hàng #{order_id}",
    )
    db.add(tx)
    db.flush()
    if settings.financial_ledger_w03_test_enabled:
        from app.services import financial_ledger_w03 as ledger

        ledger.post(db, "ORDER_SPEND", order_id, "CUSTOMER_WALLET", "ORDER_CLEARING", amount,
                    subject=user_id, order_id=order_id, wallet_ledger_id=tx.id)
    return tx


def order_refund_filter(order_id: int):
    reference = WalletTransaction.reference_id
    return or_(reference == str(order_id), reference.like(f"order:{order_id}:delivery:%"),
               reference.like(f"order:{order_id}:seller-cancel:%"), reference.like(f"order:{order_id}:finance-refund:%"))


def total_refunded(db: Session, wallet_id: int, order_id: int) -> Decimal:
    return db.scalar(select(func.coalesce(func.sum(WalletTransaction.amount), 0)).where(
        WalletTransaction.wallet_id == wallet_id, WalletTransaction.tx_type == "REFUND", WalletTransaction.status == "COMPLETED",
        order_refund_filter(order_id),
    ))


def refund_to_wallet(
    db: Session,
    user_id: int,
    amount: Decimal,
    order_id: int,
    reason: str = "Hoàn tiền hủy đơn hàng",
    *,
    parcel_id: int | None = None,
    parcel_amount: Decimal | None = None,
) -> WalletTransaction | None:
    """Refund a cancelled parcel allocation or the remaining paid balance of an order."""
    require_wallet_mutation_allowed()
    if amount <= Decimal("0"):
        return None
    if settings.financial_ledger_w03_test_enabled:
        raise HTTPException(409, "W03_REFUND_CASE_REQUIRED")

    wallet = get_or_create_wallet(db, user_id, lock=True)

    reference = str(order_id) if parcel_id is None else f"order:{order_id}:seller-cancel:{parcel_id}"
    existing_refund = db.scalar(
        select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.tx_type == "REFUND",
            WalletTransaction.reference_id == reference,
        )
    )
    if existing_refund:
        return existing_refund

    remaining = amount - total_refunded(db, wallet.id, order_id)
    credit = remaining if parcel_id is None else parcel_amount
    if credit is None or not Decimal("0") <= credit <= remaining:
        raise HTTPException(409, "Phân bổ hoàn tiền không khớp với số tiền còn lại của đơn")
    if credit == 0:
        return None
    commercial_money.require_whole_for_order(db, order_id, credit)
    payment_policy.authorize_internal(db, user_id, "REFUND", reference, credit,
                                      balance_after=wallet.balance + credit, liability_delta=credit)
    wallet.balance += credit
    tx = WalletTransaction(
        wallet_id=wallet.id,
        amount=credit,
        balance_after=wallet.balance,
        tx_type="REFUND",
        reference_id=reference,
        status="COMPLETED",
        description=f"{reason} #{order_id}",
    )
    db.add(tx)
    db.flush()
    return tx


def refund_seller_order_to_wallet(
    db: Session,
    user_id: int,
    amount: Decimal,
    order_id: int,
    seller_order_id: int,
    delivery_job_id: int,
    maximum_amount: Decimal,
    reason: str,
) -> tuple[WalletTransaction, bool]:
    """Refund one returned SellerOrder exactly once without exceeding the paid order total."""
    require_wallet_mutation_allowed()
    if amount <= Decimal("0") or maximum_amount <= Decimal("0") or amount > maximum_amount:
        raise HTTPException(400, "Refund amount is outside the eligible order amount")
    if settings.financial_ledger_w03_test_enabled:
        raise HTTPException(409, "W03_REFUND_CASE_REQUIRED")
    wallet = get_or_create_wallet(db, user_id, lock=True)
    idempotency_key = f"failed-return-refund:{delivery_job_id}"
    reference = f"order:{order_id}:delivery:{delivery_job_id}"
    existing = db.scalar(select(WalletTransaction).where(WalletTransaction.idempotency_key == idempotency_key))
    if existing:
        if (existing.wallet_id != wallet.id or existing.tx_type != "REFUND"
                or existing.reference_id != reference or existing.status != "COMPLETED"
                or existing.amount != amount):
            raise HTTPException(409, "Refund reference conflicts with an existing transaction")
        return existing, False

    previous_cancellation = db.scalar(select(WalletTransaction.id).where(
        WalletTransaction.wallet_id == wallet.id, WalletTransaction.tx_type == "REFUND",
        WalletTransaction.reference_id == f"order:{order_id}:seller-cancel:{seller_order_id}",
    ))
    if previous_cancellation is not None:
        raise HTTPException(409, "This parcel already received a cancellation refund")
    if total_refunded(db, wallet.id, order_id) + amount > maximum_amount:
        raise HTTPException(409, "Refund would exceed the amount paid for this order")

    commercial_money.require_whole_for_order(db, order_id, amount)
    payment_policy.authorize_internal(db, user_id, "REFUND", reference, amount,
                                      balance_after=wallet.balance + amount, liability_delta=amount)
    wallet.balance += amount
    tx = WalletTransaction(
        wallet_id=wallet.id,
        amount=amount,
        balance_after=wallet.balance,
        tx_type="REFUND",
        reference_id=reference,
        idempotency_key=idempotency_key,
        status="COMPLETED",
        description=f"{reason} — SellerOrder #{seller_order_id}",
    )
    db.add(tx)
    db.flush()
    return tx, True
