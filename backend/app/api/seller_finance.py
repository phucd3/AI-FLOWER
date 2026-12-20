"""Seller proceeds and independently reconciled manual payouts."""

from base64 import b64decode
from binascii import Error as BinasciiError
from hashlib import sha256
import hmac
import json
import logging
import os
import tempfile
from pathlib import Path
import re
from decimal import Decimal
from typing import Annotated, Literal

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, SecretStr, StringConstraints
from sqlalchemy import String, cast, func, literal, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, selectinload

from app.api.routes import _acquire_sqlite_write_lock, _MEDIA_DIR, _require_driver, _validated_photo
from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.production_policy import operational_guard
from app.models import (
    Delivery, DeliveryEvent, DeliveryJob, FinancialCase, Order, Payment, Seller, SellerBankAccount, SellerFinanceEvent,
    SellerObligationEntry, SellerOrder, SellerSettlement, SellerWithdrawal, User, Wallet, WalletTransaction,
)
from app.services import commercial_vouchers, financial_reconciliation as reconciliation
from app.services import cod_failed_advance, cod_service as cod, driver_wallet, finance_approval
from app.services import refund_failure_proof, seller_finance_service as finance
from app.services.payos import PayOSUnavailable, PayOSPayout, PaymentProtocolError

router = APIRouter()
Reference = Annotated[str, StringConstraints(to_lower=True, pattern=r"^[A-Za-z][A-Za-z0-9._:-]{5,99}$")]
PayoutAmount = Annotated[int, Field(gt=0, le=999_999_999_999, strict=True)]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
Reason = Literal["BENEFICIARY_MISMATCH", "INELIGIBLE", "BANK_REJECTED", "UNEXECUTED_CONFIRMED", "DUPLICATE_REQUEST"]


class BankDetails(BaseModel):
    bank_code: Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{2,20}$")]
    account_number: SecretStr
    account_holder: SecretStr


class VerifyBankIn(BankDetails):
    evidence_ref: Reference


class WithdrawIn(BaseModel):
    bank_account_id: Annotated[int, Field(gt=0)]
    amount: PayoutAmount


class WithdrawalReviewIn(BaseModel):
    status: Literal["APPROVED", "PROCESSING", "PAID", "REJECTED", "FAILED"]
    evidence_ref: Reference | None = None
    reason: Reason | None = None
    amount: PayoutAmount | None = None
    beneficiary_last_four: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}$")] | None = None


class PayoutLookupIn(BaseModel):
    payout_id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.:-]{6,100}$")]


class SettlementIn(BaseModel):
    custody: Literal["PLATFORM", "DIRECT"]
    evidence_ref: Reference
    shipping_cost: Money
    confirmed_amount: Money


class CaseBase(BaseModel):
    reason: Literal["CARRIER_INVOICE", "CUSTOMER_RETURN", "GOODWILL", "WRONG_ITEM", "EXTERNAL_RECOVERY", "OTHER_VERIFIED"]
    evidence_ref: Reference


class ShippingCaseIn(CaseBase):
    kind: Literal["SHIPPING"]
    actual: Money


class RefundLineIn(BaseModel):
    item_id: Annotated[int, Field(gt=0, strict=True)]
    goods_vnd: Annotated[int, Field(ge=0, le=9_999_999_999, strict=True)]
    quantity: Annotated[int|None,Field(gt=0,le=1000000,strict=True)] = None


class RefundCaseIn(CaseBase):
    kind: Literal["REFUND"]
    seller_freight_share: Money = Decimal(0)
    platform_freight_reversal_vnd: Annotated[int,Field(strict=True,gt=0,le=100000000)] | None = None
    local_shipping_platform_reversed_vnd: Annotated[int, Field(strict=True, gt=0, le=100_000_000)] | None = None
    local_shipping_seller_reversed_vnd: Annotated[int, Field(strict=True, gt=0, le=100_000_000)] | None = None
    external_resolution_id: Annotated[int|None,Field(strict=True,gt=0,le=2147483647)] = None
    cancel_unfulfilled: Annotated[bool,Field(strict=True)] = False
    goods: Money
    freight: Money
    seller_share: Money
    refund_lines: list[RefundLineIn] = Field(default_factory=list, max_length=500)
    channel: Literal["WALLET", "COD", "PAYOS"]
    funded_by: Literal["PLATFORM", "SELLER"]


class RefundQuantityIn(BaseModel):
    item_id: Annotated[int,Field(gt=0,strict=True)]
    quantity: Annotated[int,Field(gt=0,le=1000000,strict=True)]


class RefundPreviewIn(BaseModel):
    lines: list[RefundQuantityIn] = Field(min_length=1,max_length=100)


class DebtCaseIn(CaseBase):
    kind: Literal["REFUND_DEBT", "COMMISSION_DEBT"]
    amount: Money


CaseIn = Annotated[ShippingCaseIn | RefundCaseIn | DebtCaseIn, Field(discriminator="kind")]


class CaseDecisionIn(BaseModel):
    status: Literal["APPROVED", "APPLIED", "REJECTED", "NEEDS_EVIDENCE", "PROCESSING", "UNKNOWN", "FAILED_VERIFIED"]
    reason: Literal["EVIDENCE_VERIFIED", "EVIDENCE_REJECTED", "EVIDENCE_INCOMPLETE", "DUPLICATE_CASE", "NOT_EXECUTED"]
    evidence_ref: Reference
    movement_ref: Reference | None = None
    verified_amount: Money | None = None
    transfer_image: Annotated[str | None, Field(max_length=2_800_000)] = None


def require_enabled():
    if not (settings.seller_finance_enabled or settings.academic_demo) or settings.recovery_mode:
        raise HTTPException(503, "Ví doanh thu chưa khả dụng")


def seller_actor(user: User, db: Session) -> Seller:
    if user.role != "SELLER":
        raise HTTPException(403, "Thiếu quyền Seller")
    require_enabled()
    seller = db.scalar(select(Seller).where(Seller.user_id == user.id))
    if not seller:
        raise HTTPException(403, "Seller chưa có hồ sơ")
    return seller


def admin_actor(user: User):
    if user.role != "ADMIN":
        raise HTTPException(403, "Thiếu quyền Admin")
    require_enabled()
    if settings.financial_reconciliation_enabled and not reconciliation.can_review(user):
        raise HTTPException(403, "Cần quyền đối soát tài chính")


def reconciliation_actor(user):
    admin_actor(user)
    if not reconciliation.enabled():
        raise HTTPException(503, "Hồ sơ đối soát tài chính chưa khả dụng")


def bank_cipher():
    try:
        return Fernet(settings.seller_bank_encryption_key.get_secret_value().encode("ascii"))
    except (UnicodeError, ValueError) as exc:
        raise HTTPException(503, "Chưa cấu hình khóa bảo vệ tài khoản thụ hưởng") from exc


def beneficiary_details(payload, *, existing=False):
    from unicodedata import category, normalize

    number = payload.account_number.get_secret_value().strip()
    raw_holder = payload.account_holder.get_secret_value()
    holder = " ".join(normalize("NFC", raw_holder).upper().split())
    if not re.fullmatch(r"[0-9]{6,26}", number) or not 2 <= len(holder) <= 120:
        raise HTTPException(422, "Thông tin tài khoản thụ hưởng không hợp lệ")
    if (not all(char.isalpha() or char in " .'-’‐‑" or category(char).startswith("M") for char in holder)
            or (not existing and (not any(char.isalpha() for char in holder)
                                  or any(category(char).startswith('C') for char in raw_holder)))):
        raise HTTPException(422, "Tên người thụ hưởng không hợp lệ")
    serialized = json.dumps([payload.bank_code, number, holder], ensure_ascii=False).encode("utf-8")
    return number[-4:], serialized


def verify_beneficiary(payload, row):
    if row is None:
        raise HTTPException(404, "Không tìm thấy tài khoản")
    if row.verified_at:
        raise HTTPException(409, "Tài khoản đã được xác minh")
    _, details = beneficiary_details(payload, existing=True)
    try:
        registered = bank_cipher().decrypt(bytes(row.encrypted_details))
    except InvalidToken:
        raise HTTPException(409, "Không thể kiểm tra bản ghi thụ hưởng") from None
    if not hmac.compare_digest(details, registered):
        raise HTTPException(409, "Thông tin từ chứng từ không khớp tài khoản đã đăng ký")


def bank_view(bank):
    return {"id": bank.id, "bank_code": bank.bank_code, "masked_number": f"••••{bank.last_four}",
            "last_four": bank.last_four, "verified": bool(bank.verified_at)}


def withdrawal_view(row):
    return {"id": row.id, "amount": str(row.amount), "status": row.status,
            "bank": bank_view(row.bank_account), "created_at": row.created_at}


def audit_view(row, *, admin=False):
    result = {"action": row.action, "reason": row.reason_code, "created_at": row.created_at}
    if admin:
        result.update(actor_id=row.actor_id, evidence_ref=row.evidence_ref)
    return result


def ledger_view(row):
    return {"type": row.tx_type, "reference": row.reference_id, "amount": str(row.amount),
            "available_after": str(row.balance_after), "created_at": row.created_at}


def settlement_view(row, *, admin=False):
    result = {"seller_order_id": row.seller_order_id, "custody": row.custody, "created_at": row.created_at}
    result.update({key: str(getattr(row, key)) for key in
                   ("goods", "commission", "shipping_charge", "shipping_cost", "seller_net", "credit")})
    if admin:
        result.update(evidence_ref=row.evidence_ref, reviewed_by=row.reviewed_by)
    return result


def write_lock(db):
    _acquire_sqlite_write_lock(db, "Đang xử lý giao dịch doanh thu. Vui lòng thử lại.")


def commit_conflict_safe(db, operation):
    try:
        row = operation()
        db.commit()
        return row
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Mã chứng từ hoặc giao dịch đã được sử dụng") from None


def timeline(db, subject, subject_id, *, admin=False):
    events = db.scalars(select(SellerFinanceEvent).where(
        SellerFinanceEvent.subject_type == subject, SellerFinanceEvent.subject_id == str(subject_id))
        .order_by(SellerFinanceEvent.id))
    return [audit_view(row, admin=admin) for row in events]


def _can_finish_manual(user, row):
    return row.status == "PROCESSING" and not finance_approval.requires_distinct(user.id, row.processing_by)


def _can_view_payout_beneficiary(user, row):
    return bool(reconciliation.enabled() and reconciliation.can_review(user) and row and row.status == "PROCESSING"
                and row.processing_by == user.id)


def _payout_beneficiary(db, user, row, bank, subject):
    if not _can_view_payout_beneficiary(user, row) or not bank or not bank.verified_at:
        raise HTTPException(404, "Thông tin thụ hưởng chưa khả dụng cho phiên xử lý này")
    try:
        bank_code, account_number, account_holder = json.loads(bank_cipher().decrypt(bytes(bank.encrypted_details)))
        if (bank_code != bank.bank_code or not isinstance(account_number, str)
                or not re.fullmatch(r"[0-9]{6,26}", account_number)
                or account_number[-4:] != bank.last_four
                or not isinstance(account_holder, str) or not 2 <= len(account_holder) <= 120):
            raise ValueError("Invalid beneficiary")
    except (InvalidToken, ValueError, TypeError):
        raise HTTPException(409, "Không thể đối chiếu thông tin tài khoản đã xác minh") from None
    prior = db.scalar(select(SellerFinanceEvent.id).where(
        SellerFinanceEvent.subject_type == subject, SellerFinanceEvent.subject_id == row.id,
        SellerFinanceEvent.action == "BENEFICIARY_VIEWED",
    ))
    if not prior:
        finance.event(db, user.id, subject, row.id, "BENEFICIARY_VIEWED")
    return {"bank_code": bank_code, "account_number": account_number, "account_holder": account_holder}


def _pending_bank_beneficiary(db, user, bank, subject):
    if not reconciliation.enabled() or not reconciliation.can_review(user) or not bank or bank.verified_at:
        raise HTTPException(404, "Thông tin thụ hưởng chưa khả dụng để xác minh")
    try:
        bank_code, account_number, account_holder = json.loads(bank_cipher().decrypt(bytes(bank.encrypted_details)))
        if (bank_code != bank.bank_code or not isinstance(account_number, str)
                or not re.fullmatch(r"[0-9]{6,26}", account_number)
                or account_number[-4:] != bank.last_four
                or not isinstance(account_holder, str) or not 2 <= len(account_holder) <= 120):
            raise ValueError("Invalid beneficiary")
    except (InvalidToken, ValueError, TypeError):
        raise HTTPException(409, "Không thể đối chiếu thông tin tài khoản đã lưu") from None
    if not db.scalar(select(SellerFinanceEvent.id).where(
        SellerFinanceEvent.subject_type == subject, SellerFinanceEvent.subject_id == str(bank.id),
        SellerFinanceEvent.action == "BENEFICIARY_VIEWED",
    )):
        finance.event(db, user.id, subject, bank.id, "BENEFICIARY_VIEWED")
    return {"bank_code": bank_code, "account_number": account_number, "account_holder": account_holder}


@router.get("/seller/finance")
def revenue(user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = seller_actor(user, db)
    if settings.academic_demo:
        return {
            "recognized_net": "0.00",
            "recognized_outside_platform": "0.00",
            "pending_estimate": "0.00",
            "available": "0.00",
            "reserved": "0.00",
            "withdrawn": "0.00",
            "refund_recovered": "0.00",
            "reconciliation_difference": "0.00",
            "currency": "VND",
            "withdrawal_min": settings.seller_payout_minimum_vnd,
            "withdrawal_max": settings.seller_withdrawal_max_vnd,
            "beneficiary_encryption_configured": bool(settings.seller_bank_encryption_key.get_secret_value()),
        }
    result = finance.seller_summary(db, seller)
    result.update(currency="VND", withdrawal_min=settings.seller_payout_minimum_vnd,
                  withdrawal_max=settings.seller_withdrawal_max_vnd,
                  beneficiary_encryption_configured=bool(settings.seller_bank_encryption_key.get_secret_value()))
    if reconciliation.enabled():
        result.update(refund_debt=str(reconciliation.seller_obligation(db, seller.id, "REFUND")),
                      commission_debt=str(reconciliation.seller_obligation(db, seller.id, "COMMISSION")),
                      payout_blocked=reconciliation.exposure_blocks_payout(db, seller.id))
    return result


@router.get("/seller/finance/history")
def history(limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
            user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = seller_actor(user, db)
    ledger = db.scalars(select(WalletTransaction).join(Wallet).where(
        Wallet.user_id == seller.user_id, WalletTransaction.tx_type.in_(finance.SELLER_MOVEMENTS))
        .order_by(WalletTransaction.id.desc()).offset(offset).limit(limit))
    settlements = db.scalars(select(SellerSettlement).join(SellerOrder).where(SellerOrder.seller_id == seller.id)
                             .order_by(SellerSettlement.created_at.desc(), SellerSettlement.seller_order_id.desc())
                             .offset(offset).limit(limit))
    sibling = aliased(SellerOrder)
    one_parcel = select(func.count(sibling.id)).where(sibling.order_id == SellerOrder.order_id).scalar_subquery() == 1
    prefix = literal("order:") + cast(SellerOrder.order_id, String)
    refunds = db.execute(
        select(SellerOrder.id, WalletTransaction.amount, WalletTransaction.created_at)
        .select_from(SellerOrder)
        .join(Order, Order.id == SellerOrder.order_id)
        .join(Wallet, Wallet.user_id == Order.customer_id)
        .join(WalletTransaction, WalletTransaction.wallet_id == Wallet.id)
        .outerjoin(Delivery, Delivery.seller_order_id == SellerOrder.id)
        .outerjoin(DeliveryJob, DeliveryJob.delivery_id == Delivery.id)
        .where(SellerOrder.seller_id == seller.id, WalletTransaction.tx_type == "REFUND",
               WalletTransaction.status == "COMPLETED", or_(
                   WalletTransaction.reference_id == prefix + ":seller-cancel:" + cast(SellerOrder.id, String),
                   WalletTransaction.reference_id == prefix + ":delivery:" + cast(DeliveryJob.id, String),
                   one_parcel & (WalletTransaction.reference_id == cast(Order.id, String)),
               ))
        .order_by(WalletTransaction.id.desc()).offset(offset).limit(limit)
    )
    return {"ledger": [ledger_view(row) for row in ledger], "settlements": [settlement_view(row) for row in settlements],
            "refunds": [{"seller_order_id": parcel, "amount": str(amount), "created_at": created}
                        for parcel, amount, created in refunds]}


@router.get("/seller/finance/bank-accounts")
def seller_banks(user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = seller_actor(user, db)
    rows = db.scalars(select(SellerBankAccount).where(SellerBankAccount.seller_id == seller.id)
                      .order_by(SellerBankAccount.id.desc()).limit(100))
    return [bank_view(row) for row in rows]


@router.post("/seller/finance/bank-accounts", status_code=201)
def add_bank(payload: BankDetails, user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = seller_actor(user, db)
    mask, details = beneficiary_details(payload)
    row = SellerBankAccount(seller_id=seller.id, bank_code=payload.bank_code, last_four=mask,
                            encrypted_details=bank_cipher().encrypt(details))
    db.add(row)
    db.flush()
    finance.event(db, user.id, "BANK", row.id, "SUBMITTED")
    db.commit()
    return bank_view(row)


@router.get("/admin/finance/bank-accounts")
def admin_banks(pending: bool = True, offset: Annotated[int, Query(ge=0)] = 0,
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    admin_actor(user)
    query = select(SellerBankAccount)
    if pending:
        query = query.where(SellerBankAccount.verified_at.is_(None))
    rows = db.scalars(query.order_by(SellerBankAccount.id.desc()).offset(offset).limit(100))
    return [{**bank_view(row), "seller_id": row.seller_id} for row in rows]


@router.post("/admin/finance/bank-accounts/{bank_id}/verify", dependencies=[Depends(finance_approval.confirm_sensitive)])
def verify_bank(bank_id: int, payload: VerifyBankIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    admin_actor(user)
    write_lock(db)
    row = db.scalar(select(SellerBankAccount).where(SellerBankAccount.id == bank_id).with_for_update())
    verify_beneficiary(payload, row)
    row.verified_at, row.verified_by = finance.utc_now(), user.id
    finance.event(db, user.id, "BANK", row.id, "VERIFIED", evidence=payload.evidence_ref)
    db.commit()
    return bank_view(row)


@router.post("/admin/finance/bank-accounts/{bank_id}/beneficiary", dependencies=[Depends(finance_approval.confirm_sensitive)])
def seller_bank_beneficiary(bank_id: int, response: Response,
                            user: User = Depends(current_user), db: Session = Depends(get_db)):
    reconciliation_actor(user)
    write_lock(db)
    row = db.scalar(select(SellerBankAccount).where(SellerBankAccount.id == bank_id).with_for_update())
    result = _pending_bank_beneficiary(db, user, row, "BANK")
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return result


def _require_driver_finance(db):
    if (not driver_wallet.schema_exists(db) or not settings.seller_finance_enabled
            or not settings.financial_admin_user_ids or settings.recovery_mode):
        raise HTTPException(503, "Ví tài xế chưa khả dụng")


def _driver_withdrawal_view(db, row, *, admin=False):
    return {
        "id": row.id, "driver_id": row.driver_id, "amount": str(row.amount), "status": row.status,
        "bank": bank_view(driver_wallet.bank(db, row.bank_account_id)), "created_at": row.created_at,
        "history": timeline(db, "DRV_PAYOUT", row.id, admin=admin),
    }


@router.get("/drivers/wallet")
def driver_wallet_view(user: User = Depends(current_user), db: Session = Depends(get_db)):
    driver = _require_driver(user, db)
    _require_driver_finance(db)
    data = driver_wallet.summary(db, driver.id)
    return {
        **{key: str(value) for key, value in data.items()},
        "cod_custody": {key: str(value) if value is not None else None
                        for key, value in driver_wallet.cod_custody(db, driver.id).items()},
        "minimum_vnd": driver_wallet.MINIMUM_VND, "maximum_vnd": settings.seller_withdrawal_max_vnd,
        "beneficiary_encryption_configured": bool(settings.seller_bank_encryption_key.get_secret_value()),
        "banks": [bank_view(row) for row in driver_wallet.banks(db, driver.id)],
        "withdrawals": [_driver_withdrawal_view(db, row) for row in driver_wallet.withdrawals(db, driver.id)],
    }


@router.post("/drivers/wallet/bank-accounts", status_code=201)
def add_driver_bank(payload: BankDetails, user: User = Depends(current_user), db: Session = Depends(get_db)):
    driver = _require_driver(user, db)
    _require_driver_finance(db)
    last_four, details = beneficiary_details(payload)
    driver_wallet.lock_driver(db, driver.id)
    if len(driver_wallet.banks(db, driver.id)) >= 10:
        raise HTTPException(409, "Đã đạt giới hạn tài khoản thụ hưởng")
    row = db.execute(text("""
        INSERT INTO public.driver_bank_accounts (driver_id, bank_code, last_four, encrypted_details)
        VALUES (:driver, :code, :last_four, :details) RETURNING id, bank_code, last_four, verified_at
    """), {"driver": driver.id, "code": payload.bank_code, "last_four": last_four,
           "details": bank_cipher().encrypt(details)}).one()
    finance.event(db, user.id, "DRV_BANK", row.id, "SUBMITTED")
    db.commit()
    return bank_view(row)


@router.post("/drivers/wallet/withdrawals", status_code=201)
def create_driver_withdrawal(payload: WithdrawIn, key: Annotated[str, Header(alias="Idempotency-Key")],
                             user: User = Depends(current_user), db: Session = Depends(get_db)):
    driver = _require_driver(user, db)
    _require_driver_finance(db)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,80}", key):
        raise HTTPException(422, "Idempotency-Key không hợp lệ")
    row = commit_conflict_safe(db, lambda: driver_wallet.create_withdrawal(
        db, driver, payload.bank_account_id, Decimal(payload.amount), key, user.id))
    return _driver_withdrawal_view(db, row)


def _require_driver_finance_admin(db, user):
    if not reconciliation.can_review(user):
        raise HTTPException(403, "Cần quyền đối soát tài chính")
    _require_driver_finance(db)


def _driver_payout_client():
    if not settings.payos_driver_payout_available:
        raise HTTPException(503, "Kênh chi payOS của tài xế chưa được bật và cấu hình đầy đủ")
    return PayOSPayout(settings.payos_payout_client_id.get_secret_value(),
                       settings.payos_payout_api_key.get_secret_value(),
                       settings.payos_payout_checksum_key.get_secret_value())


_PAYOS_BANK_BINS = {
    "VCB": "970436", "VIETCOMBANK": "970436", "MB": "970422", "MBBANK": "970422",
    "BIDV": "970418", "ACB": "970416", "TCB": "970407", "TECHCOMBANK": "970407",
    "VPB": "970432", "VPBANK": "970432", "VIB": "970441", "TPB": "970423",
    "VTB": "970415", "ICB": "970415", "AGRIBANK": "970405", "VBA": "970405",
}


def _driver_payout_expected(db, row):
    beneficiary = driver_wallet.bank(db, row.bank_account_id)
    if beneficiary is None or not beneficiary.verified_at:
        raise HTTPException(409, "Tài khoản nhận tiền của tài xế chưa xác minh")
    try:
        bank_code, account_number, account_holder = json.loads(
            bank_cipher().decrypt(bytes(beneficiary.encrypted_details)))
    except (InvalidToken, ValueError, TypeError):
        raise HTTPException(409, "Không thể đọc tài khoản đã xác minh") from None
    to_bin = _PAYOS_BANK_BINS.get(bank_code.upper())
    if (bank_code != beneficiary.bank_code or not to_bin
            or not isinstance(account_number, str) or not re.fullmatch(r"[0-9]{6,26}", account_number)
            or account_number[-4:] != beneficiary.last_four
            or not isinstance(account_holder, str) or not 2 <= len(account_holder) <= 120):
        raise HTTPException(409, "Ngân hàng chưa được hỗ trợ hoặc thông tin thụ hưởng không hợp lệ")
    amount = Decimal(row.amount)
    if amount != amount.to_integral_value():
        raise HTTPException(409, "Số tiền rút không phải đơn vị VND nguyên")
    return {"referenceId": f"AIFDRV{row.id}", "amount": int(amount),
            "toBin": to_bin, "toAccountNumber": account_number, "toAccountName": account_holder,
            "bank": beneficiary}


def _driver_payout_event(db, row, action="PAYOS_SENT"):
    return db.scalar(select(SellerFinanceEvent).where(
        SellerFinanceEvent.subject_type == "DRV_PAYOUT", SellerFinanceEvent.subject_id == row.id,
        SellerFinanceEvent.action == action))


def _apply_provider_payout(db, row, status, expected, actor_id):
    if status["state"] not in {"SUCCEEDED", "FAILED"}:
        return row
    reference = status["id"]
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9._:-]{5,99}", reference):
        reference = "payos-" + sha256(reference.encode()).hexdigest()
    payload = WithdrawalReviewIn(status="PAID" if status["state"] == "SUCCEEDED" else "FAILED",
                                 evidence_ref=reference, amount=status["amount"],
                                 beneficiary_last_four=expected["toAccountNumber"][-4:],
                                 reason="BANK_REJECTED" if status["state"] == "FAILED" else None)
    return driver_wallet.review(db, row.id, actor_id, payload)


def _driver_payout_status(db, client, row, expected, payout_id, actor_id):
    try:
        status = client.query(payout_id, expected=expected)
    except PayOSUnavailable:
        raise HTTPException(503, "Chưa lấy được trạng thái payOS; khoản tiền vẫn đang được giữ") from None
    except PaymentProtocolError:
        raise HTTPException(502, "Phản hồi payOS chưa khớp; cần đối soát thủ công, khoản tiền vẫn được giữ") from None
    return status, _apply_provider_payout(db, row, status, expected, actor_id)


@router.get("/admin/finance/drivers")
def admin_driver_wallets(user: User = Depends(current_user), db: Session = Depends(get_db),
                        offset: Annotated[int, Query(ge=0)] = 0):
    _require_driver_finance_admin(db, user)
    driver_withdrawals = driver_wallet.withdrawals(db, offset=offset)
    events = db.execute(select(SellerFinanceEvent.subject_id, SellerFinanceEvent.action,
                               SellerFinanceEvent.evidence_ref).where(
        SellerFinanceEvent.subject_type == "DRV_PAYOUT",
        SellerFinanceEvent.subject_id.in_([row.id for row in driver_withdrawals]),
        SellerFinanceEvent.action.in_(("PAYOS_SENT", "PAYOS_INTENT")),
    ))
    intents = {}
    for subject, action, evidence in events:
        intents.setdefault(subject, {})[action] = evidence
    withdrawals = []
    for row in driver_withdrawals:
        provider = intents.get(row.id, {})
        allowed = _can_finish_manual(user, row)
        withdrawals.append({**_driver_withdrawal_view(db, row, admin=True),
                            "can_view_beneficiary": not provider and _can_view_payout_beneficiary(user, row),
                            "can_payos_payout": bool(settings.payos_driver_payout_available and allowed),
                            "can_finish_manual": allowed and not provider,
                            "payos_intent": "PAYOS_INTENT" in provider,
                            "payos_payout_id": provider.get("PAYOS_SENT")})
    return {
        "banks": [{**bank_view(row), "driver_id": row.driver_id}
                  for row in driver_wallet.banks(db, pending=True, offset=offset)],
        "withdrawals": withdrawals,
    }


@router.post("/admin/finance/drivers/bank-accounts/{bank_id}/verify", dependencies=[Depends(finance_approval.confirm_sensitive)])
def verify_driver_bank(bank_id: int, payload: VerifyBankIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_driver_finance_admin(db, user)
    row = driver_wallet.bank(db, bank_id, lock=True)
    verify_beneficiary(payload, row)
    verified = db.execute(text("""
        UPDATE public.driver_bank_accounts SET verified_at = :now, verified_by = :actor
        WHERE id = :id RETURNING id,bank_code,last_four,verified_at
    """), {"now": finance.utc_now(), "actor": user.id, "id": bank_id}).one()
    finance.event(db, user.id, "DRV_BANK", bank_id, "VERIFIED", evidence=payload.evidence_ref)
    db.commit()
    return bank_view(verified)


@router.post("/admin/finance/drivers/bank-accounts/{bank_id}/beneficiary", dependencies=[Depends(finance_approval.confirm_sensitive)])
def driver_bank_beneficiary(bank_id: int, response: Response,
                            user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_driver_finance_admin(db, user)
    bank = driver_wallet.bank(db, bank_id, lock=True)
    result = _pending_bank_beneficiary(db, user, bank, "DRV_BANK")
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/admin/finance/drivers/withdrawals/{withdrawal_id}/review", dependencies=[Depends(finance_approval.confirm_sensitive)])
def review_driver_withdrawal(withdrawal_id: str, payload: WithdrawalReviewIn,
                             user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_driver_finance_admin(db, user)
    if payload.status in {"PAID", "FAILED"}:
        row = db.execute(text("SELECT * FROM public.driver_withdrawals WHERE id = :id FOR UPDATE"),
                         {"id": withdrawal_id}).one_or_none()
        if row and (_driver_payout_event(db, row) or _driver_payout_event(db, row, "PAYOS_INTENT")):
            db.rollback()
            raise HTTPException(409, "Đã gửi lệnh payOS; hãy đối soát trạng thái từ payOS để tránh chuyển trùng")
    row = commit_conflict_safe(db, lambda: driver_wallet.review(db, withdrawal_id, user.id, payload))
    return _driver_withdrawal_view(db, row, admin=True)


@router.post("/admin/finance/drivers/withdrawals/{withdrawal_id}/payos", dependencies=[Depends(finance_approval.confirm_sensitive)])
def create_driver_payos_payout(withdrawal_id: str, user: User = Depends(current_user),
                               db: Session = Depends(get_db)):
    _require_driver_finance_admin(db, user)
    client = _driver_payout_client()
    row = db.execute(text("SELECT * FROM public.driver_withdrawals WHERE id = :id FOR UPDATE"),
                     {"id": withdrawal_id}).one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy yêu cầu rút")
    if row.status != "PROCESSING" or finance_approval.requires_distinct(user.id, row.processing_by):
        raise HTTPException(409, "Yêu cầu phải đang xử lý và người xác nhận phải đủ quyền theo chế độ phê duyệt")
    finance_approval.enforce_limit(row.amount)
    expected = _driver_payout_expected(db, row)
    prior = _driver_payout_event(db, row)
    if not prior:
        if _driver_payout_event(db, row, "PAYOS_INTENT"):
            raise HTTPException(409, "Đã ghi nhận ý định chi. Đối soát mã lệnh từ payOS trước khi tiếp tục")
        # Durable before the external call. A crash at either side of the call
        # leaves the hold in place and closes both manual and duplicate sends.
        finance.event(db, user.id, "DRV_PAYOUT", row.id, "PAYOS_INTENT")
        db.commit()
        row = db.execute(text("SELECT * FROM public.driver_withdrawals WHERE id = :id FOR UPDATE"),
                         {"id": withdrawal_id}).one()
        if row.status != "PROCESSING" or _driver_payout_event(db, row):
            raise HTTPException(409, "Trạng thái lệnh chi đã thay đổi. Tải lại hồ sơ")
    try:
        if prior:
            payout = client.query(prior.evidence_ref, expected=expected)
        else:
            payout = client.create(reference_id=expected["referenceId"], amount=expected["amount"],
                                   description=f"AI FLOWER driver withdrawal {row.id[:12]}",
                                   to_bin=expected["toBin"], account_number=expected["toAccountNumber"],
                                   account_name=expected["toAccountName"],
                                   idempotency_key="aiflower-driver-" + row.id)
            if len(payout["id"]) > 100:
                raise PaymentProtocolError("Identifier exceeds payout audit capacity")
            finance.event(db, user.id, "DRV_PAYOUT", row.id, "PAYOS_SENT", evidence=payout["id"])
    except PayOSUnavailable:
        db.rollback()
        raise HTTPException(503, "payOS chưa trả kết quả; khoản tiền vẫn được giữ. Có thể kiểm tra lại an toàn") from None
    except PaymentProtocolError:
        db.rollback()
        raise HTTPException(502, "Phản hồi payOS chưa khớp người nhận hoặc số tiền; cần đối soát thủ công") from None
    row = _apply_provider_payout(db, row, payout, expected, user.id)
    db.commit()
    return {**_driver_withdrawal_view(db, row, admin=True), "payos_state": payout["state"],
            "payos_payout_id": payout["id"]}


@router.post("/admin/finance/drivers/withdrawals/{withdrawal_id}/payos/reconcile", dependencies=[Depends(finance_approval.confirm_sensitive)])
def reconcile_driver_payos_payout(withdrawal_id: str, payload: PayoutLookupIn | None = None, user: User = Depends(current_user),
                                  db: Session = Depends(get_db)):
    _require_driver_finance_admin(db, user)
    client = _driver_payout_client()
    row = db.execute(text("SELECT * FROM public.driver_withdrawals WHERE id = :id FOR UPDATE"),
                     {"id": withdrawal_id}).one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy yêu cầu rút")
    if row.status != "PROCESSING" or finance_approval.requires_distinct(user.id, row.processing_by):
        raise HTTPException(409, "Trạng thái hồ sơ hoặc người đối soát chưa đáp ứng chế độ phê duyệt")
    prior = _driver_payout_event(db, row)
    if prior and payload and prior.evidence_ref != payload.payout_id:
        raise HTTPException(409, "Mã lệnh khác hồ sơ đã ghi nhận")
    if not prior and not (payload and _driver_payout_event(db, row, "PAYOS_INTENT")):
        raise HTTPException(409, "Cần mã lệnh payOS để đối soát ý định chi")
    expected = _driver_payout_expected(db, row)
    payout, row = _driver_payout_status(db, client, row, expected,
                                       prior.evidence_ref if prior else payload.payout_id, user.id)
    if not prior:
        finance.event(db, user.id, "DRV_PAYOUT", row.id, "PAYOS_SENT", evidence=payout["id"])
    if not prior or payout["state"] in {"SUCCEEDED", "FAILED"}:
        db.commit()
    return {**_driver_withdrawal_view(db, row, admin=True), "payos_state": payout["state"],
            "payos_payout_id": payout["id"]}


@router.post("/admin/finance/drivers/withdrawals/{withdrawal_id}/beneficiary", dependencies=[Depends(finance_approval.confirm_sensitive)])
def driver_payout_beneficiary(withdrawal_id: str, response: Response,
                              user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_driver_finance_admin(db, user)
    row = db.execute(text("SELECT * FROM public.driver_withdrawals WHERE id = :id FOR UPDATE"),
                     {"id": withdrawal_id}).one_or_none()
    bank = driver_wallet.bank(db, row.bank_account_id) if row else None
    if row and (_driver_payout_event(db, row, "PAYOS_INTENT") or _driver_payout_event(db, row)):
        raise HTTPException(409, "Khoản chi đang đối soát qua payOS")
    result = _payout_beneficiary(db, user, row, bank, "DRV_PAYOUT")
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return result


@router.get("/seller/finance/withdrawals")
def seller_withdrawals(offset: Annotated[int, Query(ge=0)] = 0, user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    seller = seller_actor(user, db)
    rows = db.scalars(select(SellerWithdrawal).join(Wallet).options(selectinload(SellerWithdrawal.bank_account))
                      .where(Wallet.user_id == seller.user_id)
                      .order_by(SellerWithdrawal.created_at.desc(), SellerWithdrawal.id.desc()).offset(offset).limit(100))
    return [{**withdrawal_view(row), "history": timeline(db, "WITHDRAWAL", row.id)} for row in rows]


@router.post("/seller/finance/withdrawals", status_code=201)
def create_withdrawal(payload: WithdrawIn, key: Annotated[str, Header(alias="Idempotency-Key")],
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    seller = seller_actor(user, db)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,80}", key):
        raise HTTPException(422, "Idempotency-Key không hợp lệ")
    write_lock(db)
    row = commit_conflict_safe(db, lambda: finance.request_withdrawal(
        db, seller, payload.bank_account_id, Decimal(payload.amount), key))
    return withdrawal_view(row)


@router.get("/admin/finance/withdrawals")
def admin_withdrawals(offset: Annotated[int, Query(ge=0)] = 0, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    admin_actor(user)
    rows = db.scalars(select(SellerWithdrawal).options(selectinload(SellerWithdrawal.bank_account))
                      .order_by(SellerWithdrawal.created_at.desc(), SellerWithdrawal.id.desc()).offset(offset).limit(100))
    return [{**withdrawal_view(row), "seller_id": row.bank_account.seller_id,
             "can_view_beneficiary": _can_view_payout_beneficiary(user, row),
             "can_finish_manual": _can_finish_manual(user, row),
             "history": timeline(db, "WITHDRAWAL", row.id, admin=True)} for row in rows]


@router.post("/admin/finance/withdrawals/{withdrawal_id}/review", dependencies=[Depends(finance_approval.confirm_sensitive)])
def review(withdrawal_id: str, payload: WithdrawalReviewIn, user: User = Depends(current_user),
           db: Session = Depends(get_db)):
    admin_actor(user)
    write_lock(db)
    row = commit_conflict_safe(db, lambda: finance.review_withdrawal(db, withdrawal_id, user.id, payload))
    return {**withdrawal_view(row), "history": timeline(db, "WITHDRAWAL", row.id, admin=True)}


@router.post("/admin/finance/withdrawals/{withdrawal_id}/beneficiary", dependencies=[Depends(finance_approval.confirm_sensitive)])
def seller_payout_beneficiary(withdrawal_id: str, response: Response,
                              user: User = Depends(current_user), db: Session = Depends(get_db)):
    reconciliation_actor(user)
    write_lock(db)
    row = db.scalar(select(SellerWithdrawal).where(SellerWithdrawal.id == withdrawal_id).with_for_update())
    result = _payout_beneficiary(db, user, row, row.bank_account if row else None, "WITHDRAWAL")
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return result


@router.get("/admin/finance/parcels/{parcel_id}/refund-lines")
def refund_lines(parcel_id: int, user: User = Depends(current_user), db: Session = Depends(get_db), response:Response=None):
    reconciliation_actor(user)
    if response is not None:response.headers['Cache-Control']='no-store'
    parcel = db.get(SellerOrder, parcel_id)
    if not parcel:
        raise HTTPException(404, "Không tìm thấy kiện hàng")
    from app.services import external_finance,external_refund_workflow,local_goods_vouchers
    if external_finance.external(parcel):
        external_finance.require_ready(db)
        return external_refund_workflow.availability(db,parcel)
    lines = commercial_vouchers.refund_lines(db, parcel)
    local_free, _ = local_goods_vouchers.free_refund_items(db, parcel, {"refund_lines": [
        {"item_id": row["id"], "goods_vnd": 0, "quantity": row["quantity"]} for row in lines if row["cash"] == 0
    ]})
    if not local_free and not any(row["policy"] == "PRORATE_VERIFIED_LINES" for row in lines):
        return []
    return [{"id": row["id"], "name": row["product_name"], "variant": row["variant_name"],
             "fully_funded": row["id"] in local_free or (
                 row["cash"] == 0 and row["policy"] == "PRORATE_VERIFIED_LINES" and not row["funding_reversed"]),
             **({"quantity": row["quantity"]} if row["id"] in local_free else {}),
             "remaining_vnd": row["cash"] - row["prior"]} for row in lines]


@router.post('/admin/finance/parcels/{parcel_id}/refund-preview')
def preview_refund(parcel_id:int,payload:RefundPreviewIn,response:Response,user:User=Depends(current_user),db:Session=Depends(get_db)):
    reconciliation_actor(user)
    from app.services import external_fulfillment,external_finance,external_refund_workflow
    external_fulfillment.require_test();external_finance.require_ready(db)
    parcel=db.get(SellerOrder,parcel_id)
    if not parcel or not external_finance.external(parcel):raise HTTPException(404,'Không tìm thấy kiện giao qua hãng.')
    response.headers['Cache-Control']='no-store'
    return external_refund_workflow.preview(db,parcel,[row.model_dump() for row in payload.lines])


@router.get("/admin/finance/settlements")
def settlement_candidates(offset: Annotated[int, Query(ge=0)] = 0, user: User = Depends(current_user),
                          db: Session = Depends(get_db)):
    admin_actor(user)
    rows = db.scalars(select(SellerOrder).where(SellerOrder.status == "DELIVERED",
                     ~select(SellerSettlement.seller_order_id).where(
                         SellerSettlement.seller_order_id == SellerOrder.id).exists())
                      .order_by(SellerOrder.id.desc()).offset(offset).limit(100))
    from app.services import external_finance, local_shipping_remittance, local_shipping_vouchers
    result=[]
    for row in rows:
        carrier=external_finance.external(row);reason=None;fee=str(row.delivery.delivery_fee) if row.delivery else None
        local_freight = None
        prepaid_entitlement = None
        local_terms = local_shipping_vouchers.snapshot(db, row.id) if not carrier else None
        local = local_terms is not None
        if carrier:
            try:
                fee=str(external_finance.manifest(db,row).freight_vnd)
                external_finance.settlement_proof(db,row)
            except HTTPException as error:reason=error.detail
        elif local:
            job = row.delivery.job if row.delivery else None
            try:
                if job is None:
                    raise HTTPException(409, "Thiếu chuyến giao nội thành.")
                if local_shipping_vouchers.prepaid(local_terms):
                    finance.verify_prepaid_local_settlement(db, row, local_terms)
                    prepaid_entitlement = local_terms['driver_entitlement_vnd']
                else:
                    reason = local_shipping_remittance.settlement_blocked_reason(db, job)
                    local_freight = local_shipping_remittance.projection(db, job, admin=True)
            except HTTPException as error:
                reason = error.detail
        payment_status = row.order.payment_status
        settled_payment_statuses = {"PAID", "PARTIALLY_REFUNDED", "REFUNDED"} if carrier or local else {"PAID", "PARTIALLY_REFUNDED"}
        result.append(dict(seller_order_id=row.id,seller_id=row.seller_id,order_id=row.order_id,shop_name=row.shop_name,
            **({'prepaid_driver_entitlement_vnd': prepaid_entitlement} if prepaid_entitlement is not None else {}),
            goods=str(row.subtotal),commission=str(row.commission_amount),shipping_charge=fee,
            fulfillment_method=row.fulfillment_method,settlement_blocked_reason=reason,
            payment_method=row.order.payment.method if row.order.payment else None,payment_status=payment_status,
            can_settle=reason is None and payment_status in settled_payment_statuses,
            **({"local_freight": local_freight} if local_freight else {})))
    return result


@router.post("/admin/finance/settlements/{parcel_id}", dependencies=[Depends(finance_approval.confirm_sensitive)])
def settle(parcel_id: int, payload: SettlementIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    admin_actor(user)
    write_lock(db)
    from app.services import external_finance
    candidate=db.get(SellerOrder,parcel_id)
    if candidate is not None and external_finance.external(candidate):external_finance.operator(db,user)
    row = commit_conflict_safe(db, lambda: finance.reconcile_parcel(
        db, parcel_id, user.id, payload.custody, payload.evidence_ref, payload.shipping_cost, payload.confirmed_amount))
    return settlement_view(row, admin=True)


@router.get("/admin/finance/settlements/history")
def settlement_history(offset: Annotated[int, Query(ge=0)] = 0, user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    admin_actor(user)
    rows = db.scalars(select(SellerSettlement).order_by(SellerSettlement.created_at.desc(),
                     SellerSettlement.seller_order_id.desc()).offset(offset).limit(100))
    return [settlement_view(row, admin=True) for row in rows]


@router.get("/admin/finance/sellers/{seller_id}")
def review_seller(seller_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    admin_actor(user)
    seller = db.get(Seller, seller_id)
    if not seller:
        raise HTTPException(404, "Không tìm thấy Seller")
    ledger = db.scalars(select(WalletTransaction).join(Wallet).where(Wallet.user_id == seller.user_id,
                        WalletTransaction.tx_type.in_(finance.SELLER_MOVEMENTS))
                        .order_by(WalletTransaction.id.desc()).limit(50))
    summary = finance.seller_summary(db, seller)
    if reconciliation.enabled():
        summary.update(refund_debt=str(reconciliation.seller_obligation(db, seller_id, "REFUND")),
                       commission_debt=str(reconciliation.seller_obligation(db, seller_id, "COMMISSION")))
    return {"seller_id": seller_id, "summary": summary,
            "ledger": [ledger_view(row) for row in ledger]}


def case_view(row, seller_id, order_id, shop_id, db=None):
    approved = _approved_finance_case(db, row.id) if db is not None else None
    parcel = db.get(SellerOrder, row.parcel_id) if db is not None else None
    customer = db.get(User, parcel.order.customer_id) if parcel else None
    funding_return = None
    if parcel and row.details.get('unit_allocation') and reconciliation.funding_only(row.details):
        funding_return={'seller_vnd':sum(line['budget_seller_vnd'] for line in row.details['unit_allocation']),'platform_vnd':sum(line['budget_platform_vnd'] for line in row.details['unit_allocation'])}
    elif parcel and row.kind == "REFUND" and reconciliation.funding_only(row.details):
        selected = {line["item_id"] for line in row.details["refund_lines"]}
        lines = [line for line in commercial_vouchers.refund_lines(db, parcel) if line["id"] in selected]
        funding_return = {"seller_vnd": sum(line["seller_vnd"] or 0 for line in lines),
                          "platform_vnd": sum(line["platform_vnd"] or 0 for line in lines)}
    from app.services.external_refund_workflow import execution_state
    from app.services import local_shipping_vouchers

    local_bank_execution = bool(parcel and row.kind == 'REFUND' and row.details.get('channel') == 'PAYOS'
                                and local_shipping_vouchers.prepaid(local_shipping_vouchers.snapshot(db, parcel.id)))
    return dict(local_bank_execution=local_bank_execution, execution_state=execution_state(db,row) if db is not None else row.status,id=row.id, request_key=row.request_key, parcel_id=row.parcel_id, seller_id=seller_id, order_id=order_id,
                shop_id=shop_id, shop_name=parcel.shop.name if parcel else None,
                customer_name=customer.full_name if customer else None,
                approved_by=approved.actor_id if approved else None, approved_at=approved.created_at if approved else None,
                transfer_evidence_url=(f"/api/v1/admin/finance/reconciliation/{row.id}/evidence"
                                       if (row.outcome or {}).get("proof_sha256") else None),
                kind=row.kind, status=row.status, reason=row.reason_code, evidence_ref=row.evidence_ref,
                details=row.details, outcome=row.outcome, funding_return=funding_return, movement_ref=row.movement_ref,
                submitted_by=row.submitted_by, reviewed_by=row.reviewed_by, created_at=row.created_at,
                reviewed_at=row.reviewed_at)


@router.get("/admin/finance/work-queue")
def work_queue(user: User = Depends(current_user), db: Session = Depends(get_db)):
    admin_actor(user)
    open_states = ("PENDING", "APPROVED", "PROCESSING")
    cases = db.scalar(select(func.count()).select_from(FinancialCase).where(FinancialCase.status == "PENDING"))
    withdrawals = db.scalar(select(func.count()).select_from(SellerWithdrawal)
                            .where(SellerWithdrawal.status.in_(open_states)))
    driver_pending = db.scalar(text(
        "SELECT count(*) FROM public.driver_withdrawals WHERE status IN ('PENDING','APPROVED','PROCESSING')"
    )) if driver_wallet.schema_exists(db) else 0
    review = aliased(DeliveryEvent)
    pending_cod = db.scalar(select(func.count()).select_from(DeliveryEvent).where(
        DeliveryEvent.event_type.in_(cod.REPORT_TYPES),
        ~select(review.id).where(review.delivery_job_id == DeliveryEvent.delivery_job_id,
                                 review.event_type == cod.REVIEW,
                                 review.metadata_json["report_event_id"].as_integer() == DeliveryEvent.id).exists()))
    outstanding_advance = 0
    if cod_failed_advance.enabled(db):
        outstanding_advance = db.scalar(text("""
            SELECT count(*) FROM (SELECT DISTINCT ON (job_id) action FROM cod_failed_advance_events
                                 ORDER BY job_id,id DESC) q
            WHERE action IN ('REQUEST','APPROVE','PAYMENT_REPORT','PAYMENT_REJECT','RECOVERY_REPORT','RECOVERY_REJECT')
        """))
    return {"cases": cases, "withdrawals": withdrawals + driver_pending, "cod": pending_cod + outstanding_advance}


@router.get("/admin/finance/approval-policy")
def approval_policy(user: User = Depends(current_user)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Cần quyền Admin")
    return {"single_admin": finance_approval.single_admin(),
            "limit_vnd": settings.commercial_finance_transaction_limit_vnd}


@router.post("/admin/finance/confirmation")
def finance_confirmation(payload: finance_approval.ConfirmOperationIn, response: Response,
                         user: User = Depends(current_user)):
    return finance_approval.issue_confirmation(payload, user, response)


@router.get("/admin/finance/reconciliation")
def reconciliation_cases(status: Literal["PENDING", "APPLIED", "REJECTED"] | None = None,
                         kind: Literal["SHIPPING", "REFUND", "REFUND_DEBT", "COMMISSION_DEBT"] | None = None,
                         shop_id: Annotated[int, Query(gt=0)] | None = None,
                         offset: Annotated[int, Query(ge=0)] = 0,
                         user: User = Depends(current_user), db: Session = Depends(get_db)):
    reconciliation_actor(user)
    query = select(FinancialCase, SellerOrder.seller_id, SellerOrder.order_id, SellerOrder.shop_id).join(SellerOrder)
    if status:
        query = query.where(FinancialCase.status == status)
    if kind:
        query = query.where(FinancialCase.kind == kind)
    if shop_id:
        query = query.where(SellerOrder.shop_id == shop_id)
    rows = db.execute(query.order_by(FinancialCase.created_at.desc(), FinancialCase.id.desc()).offset(offset).limit(100))
    return [case_view(*row, db=db) for row in rows]


@router.get("/admin/finance/reconciliation/{case_id}")
def reconciliation_detail(case_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    reconciliation_actor(user)
    row = db.get(FinancialCase, case_id)
    if not row:
        raise HTTPException(404, "Không tìm thấy hồ sơ")
    parcel = db.get(SellerOrder, row.parcel_id)
    result = case_view(row, parcel.seller_id, parcel.order_id, parcel.shop_id, db=db)
    if row.kind == "REFUND" and row.status == "APPLIED":
        from app.services import carrier_voucher_stack, local_goods_vouchers

        stack = carrier_voucher_stack if parcel.fulfillment_method == "EXTERNAL" else local_goods_vouchers
        adjustments = stack.refund_adjustments(db, row.id)
        if adjustments or parcel.fulfillment_method == "EXTERNAL":
            result["shop_voucher_adjustments"] = adjustments
    result["history"] = timeline(db, "RECONCILE", row.id, admin=True)
    event = _failed_verification_event(db, case_id)
    if event and (event.evidence_ref or '').startswith('failed-proof:'):
        result['failed_evidence'] = {'url': f'/api/v1/admin/finance/reconciliation/{case_id}/failed-evidence'}
        try:
            record = _read_failed_verification(row, event)
        except HTTPException:
            result['failed_evidence']['unavailable'] = True
        else:
            result['failed_evidence'].update({key: record.metadata[key] for key in (
                'movement_ref', 'verified_amount_vnd', 'proof_sha256')})
    return result


@router.post("/admin/finance/parcels/{parcel_id}/reconciliation", status_code=201)
def submit_reconciliation(parcel_id: int, payload: CaseIn,
                          key: Annotated[str, Header(alias="Idempotency-Key")],
                          user: User = Depends(current_user), db: Session = Depends(get_db)):
    reconciliation_actor(user)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,80}", key):
        raise HTTPException(422, "Idempotency-Key không hợp lệ")
    write_lock(db)
    values = {name: str(value.quantize(finance.CENT)) if isinstance(value, Decimal) else value
              for name, value in payload.model_dump(exclude={"kind", "reason", "evidence_ref"},exclude_none=True).items()}
    if not values.get("refund_lines"):
        values.pop("refund_lines", None)
    from app.services import external_finance
    candidate=db.get(SellerOrder,parcel_id)
    if candidate is not None and external_finance.external(candidate):external_finance.operator(db,user)
    row = commit_conflict_safe(db, lambda: reconciliation.submit_case(
        db, parcel_id, payload.kind, user.id, key, payload.reason, payload.evidence_ref, values))
    parcel = db.get(SellerOrder, row.parcel_id)
    return case_view(row, parcel.seller_id, parcel.order_id, parcel.shop_id, db=db)


def _approved_finance_case(db, case_id):
    return db.scalar(select(SellerFinanceEvent).where(
        SellerFinanceEvent.subject_type == "RECONCILE", SellerFinanceEvent.subject_id == case_id,
        SellerFinanceEvent.action == "APPROVED"))


def _failed_verification_event(db, case_id):
    return db.scalar(select(SellerFinanceEvent).where(
        SellerFinanceEvent.subject_type == 'RECONCILE',
        SellerFinanceEvent.subject_id == case_id,
        SellerFinanceEvent.action == 'FAILED_VERIFIED',
    ))


def _read_failed_verification(case, event):
    return refund_failure_proof.read(_MEDIA_DIR, case.id, event.evidence_ref,
                                     parcel_id=case.parcel_id, actor=event.actor_id)


def _reconcile_failed_proof_after_rollback(db, case_id):
    # A commit error may occur after the server committed. Recheck the event in
    # a fresh transaction under the same Order lock before touching any file.
    try:
        db.rollback()
        case = db.get(FinancialCase, case_id)
        if case is not None:
            reconciliation.lock_parcel(db, case.parcel_id)
            event = _failed_verification_event(db, case_id)
            refund_failure_proof.reconcile(_MEDIA_DIR, case_id, event.evidence_ref if event else None)
    except Exception:
        # A later validated retry performs the same lock-protected recovery.
        logging.getLogger(__name__).warning('Domestic refund evidence reconciliation deferred')
    finally:
        db.rollback()


def _apply_finance_decision(db, case_id, payload, actor, amount):
    case = db.get(FinancialCase, case_id)
    if not case:
        raise HTTPException(404, "Không tìm thấy hồ sơ")
    from app.services import external_finance
    candidate=db.get(SellerOrder,case.parcel_id)
    if candidate is not None and external_finance.external(candidate):external_finance.operator(db,actor)
    order, parcel = reconciliation.lock_parcel(db, case.parcel_id)
    case = db.get(FinancialCase, case_id, populate_existing=True)
    approved = _approved_finance_case(db, case_id)
    from app.services import external_refund_workflow as workflow
    from app.services import local_shipping_remittance, local_shipping_vouchers
    carrier=candidate is not None and external_finance.external(candidate)
    local_payos = case.kind == 'REFUND' and local_shipping_vouchers.prepaid(local_shipping_vouchers.snapshot(db, parcel.id))
    if local_payos and approved:
        # An authorized decision is also a recovery point after a worker crash.
        # The Order lock serializes recovery with any in-flight proof publisher.
        committed_proof = _failed_verification_event(db, case.id)
        refund_failure_proof.reconcile(_MEDIA_DIR, case.id, committed_proof.evidence_ref if committed_proof else None)
    if payload.status in {'PROCESSING','UNKNOWN','FAILED_VERIFIED'}:
        if Decimal(case.details.get('goods',0))+Decimal(case.details.get('freight',0))<=0:raise HTTPException(409,'Đảo ưu đãi không có giao dịch tiền mặt để chuyển sang trạng thái ngân hàng.')
        if not (carrier or local_payos) or case.status!='PENDING' or not approved:
            raise HTTPException(409,'Chỉ cập nhật trạng thái thực thi của hồ sơ đã duyệt đang giữ chỗ.')
        if payload.status != 'FAILED_VERIFIED' or carrier:
            if payload.movement_ref or amount is not None or payload.transfer_image:
                raise HTTPException(409,'Chỉ cập nhật trạng thái thực thi của hồ sơ đã duyệt đang giữ chỗ.')
        state=workflow.execution_state(db,case)
        allowed={'PROCESSING':{'APPROVED','PROCESSING'},'UNKNOWN':{'PROCESSING','UNKNOWN'},'FAILED_VERIFIED':{'PROCESSING','UNKNOWN','FAILED_VERIFIED'}}
        if state not in allowed[payload.status]:raise HTTPException(409,'Trạng thái thực thi không hợp lệ; giữ nguyên hồ sơ.')
        event_evidence = payload.evidence_ref
        failed_artifact = None
        if payload.status=='FAILED_VERIFIED':
            if payload.reason!='NOT_EXECUTED':raise HTTPException(422,'Cần chứng từ xác minh giao dịch chưa chi trước khi giải phóng giữ chỗ.')
            if carrier:
                from app.services import external_claims
                from app.external_shipping_models import ExternalDocument
                reference=payload.evidence_ref.removeprefix('external-doc:')
                document=db.get(ExternalDocument,reference)
                if not document or document.parcel_id!=parcel.id:raise HTTPException(409,'Cần ảnh chứng từ xác minh chưa chi của đúng kiện.')
                external_claims.document(db,db.get(User,actor),parcel.id,reference)
            else:
                gross = Decimal(case.details['goods']) + Decimal(case.details['freight'])
                if not payload.transfer_image or not payload.movement_ref or amount != gross:
                    raise HTTPException(422,'Cần ảnh chứng từ ngân hàng, mã tham chiếu giao dịch và đúng số tiền để xác minh chưa chi.')
                try:
                    data = b64decode(payload.transfer_image, validate=True)
                except (BinasciiError, ValueError):
                    raise HTTPException(422,'Ảnh chứng từ xác minh chưa chi không hợp lệ.') from None
                media_type, extension = _validated_photo(data, '', '')
                failed_artifact = refund_failure_proof.Proof({
                    'case_id': case.id, 'parcel_id': parcel.id, 'verified_by': actor,
                    'movement_ref': payload.movement_ref, 'verified_amount_vnd': str(gross),
                    'outcome': 'NOT_EXECUTED', 'proof_sha256': sha256(data).hexdigest(),
                    'proof_type': media_type, 'proof_extension': extension,
                    'evidence_ref': payload.evidence_ref,
                }, data)
                event_evidence = failed_artifact.reference()
        prior = db.scalar(select(SellerFinanceEvent).where(
            SellerFinanceEvent.subject_type == 'RECONCILE', SellerFinanceEvent.subject_id == case.id,
            SellerFinanceEvent.action == payload.status))
        if failed_artifact is not None:
            db.info['failed_refund_proof_case'] = case.id
        if prior:
            same_evidence = prior.evidence_ref == event_evidence
            if failed_artifact is not None:
                existing = _read_failed_verification(case, prior)
                # A proof committed before this release has no envelope hash
                # or recorded display reference. Match the immutable fields.
                expected = dict(failed_artifact.metadata)
                if 'evidence_ref' not in existing.metadata:
                    expected.pop('evidence_ref')
                same_evidence = existing.metadata == expected and existing.image == failed_artifact.image
            if prior.actor_id != actor or prior.reason_code != payload.reason or not same_evidence:
                raise HTTPException(409, 'Trạng thái đã có chứng từ khác.')
            return case
        finance.event(db, actor, 'RECONCILE', case.id, payload.status, evidence=event_evidence, reason=payload.reason)
        db.flush()  # Validate the DB trigger before publishing the immutable envelope.
        if failed_artifact is not None:
            refund_failure_proof.publish(_MEDIA_DIR, case.id, failed_artifact)
        return case
    if payload.status == "NEEDS_EVIDENCE":
        if (case.status != "PENDING" or approved or payload.movement_ref or amount is not None
                or payload.transfer_image or payload.reason != "EVIDENCE_INCOMPLETE"):
            raise HTTPException(409, "Chỉ yêu cầu bổ sung cho hồ sơ chưa được duyệt")
        if finance_approval.requires_distinct(actor, case.submitted_by):
            raise HTTPException(403, "Cần người khác xem xét hồ sơ")
        prior = db.scalar(select(SellerFinanceEvent).where(
            SellerFinanceEvent.subject_type == "RECONCILE", SellerFinanceEvent.subject_id == case.id,
            SellerFinanceEvent.action == "NEEDS_EVIDENCE"))
        if prior:
            if prior.actor_id == actor and prior.evidence_ref == payload.evidence_ref:
                return case
            raise HTTPException(409, "Đã ghi yêu cầu bổ sung cho hồ sơ")
        finance.event(db, actor, "RECONCILE", case.id, "NEEDS_EVIDENCE",
                      evidence=payload.evidence_ref, reason=payload.reason)
        return case
    local_payos_reversal = local_payos and any(case.details.get(field) for field in local_shipping_remittance.REVERSAL_FIELDS)
    manual_payos = (case.kind == "REFUND" and case.details.get("channel") == "PAYOS"
                    and reconciliation.order_refund_w03.destination(db, case.details, case.id) == "ORIGINAL"
                    and (not reconciliation.funding_only(case.details) or carrier and workflow.economic(case.details)
                         or local_payos_reversal))
    if payload.status == "APPROVED":
        if not finance_approval.single_admin() or not manual_payos or case.status != "PENDING":
            raise HTTPException(409, "Hồ sơ chưa thể duyệt chuyển khoản thủ công")
        if payload.movement_ref or payload.transfer_image:
            raise HTTPException(422, "Ghi chứng từ chuyển tiền ở bước xác nhận đã chi")
        gross = Decimal(case.details["goods"]) + Decimal(case.details["freight"])
        finance_approval.enforce_limit(gross)
        if amount != gross:
            raise HTTPException(422, "Số tiền duyệt khác số tiền phải hoàn")
        reconciliation.validate_refund(db, order, parcel, case.details, excluding=case.id)
        if approved:
            if approved.actor_id == actor and approved.evidence_ref == payload.evidence_ref:
                return case
            raise HTTPException(409, "Hồ sơ đã được duyệt")
        finance.event(db, actor, "RECONCILE", case.id, "APPROVED",
                      evidence=payload.evidence_ref, reason=payload.reason)
        return case
    if payload.status == "APPLIED" and manual_payos and (local_payos or finance_approval.single_admin() or approved):
        gross=Decimal(case.details['goods'])+Decimal(case.details['freight'])
        if (carrier or local_payos_reversal) and gross == 0:
            if not approved or amount!=0 or payload.movement_ref or payload.transfer_image:raise HTTPException(409,'Đảo ưu đãi không thu tiền cần duyệt đúng số lượng, không lập giao dịch ngân hàng giả.')
            return reconciliation.decide_case(db,case_id,actor,payload.status,payload.reason,payload.evidence_ref,None,amount)
        if not approved or not payload.transfer_image or not payload.movement_ref:
            raise HTTPException(409, "Cần duyệt trước rồi nhập mã giao dịch và ảnh xác nhận đã chuyển tiền")
        try:
            data = b64decode(payload.transfer_image, validate=True)
        except (BinasciiError, ValueError):
            raise HTTPException(422, "Ảnh chứng từ không hợp lệ") from None
        media_type, extension = _validated_photo(data, "", "")
        digest = sha256(data).hexdigest()
        if case.status == "APPLIED" and digest != (case.outcome or {}).get("proof_sha256"):
            raise HTTPException(409, "Ảnh không khớp chứng từ đã xác nhận")
        path = _MEDIA_DIR / f"finance_refund_{case.id}_{digest}{extension}"
        proof = {"proof_sha256": digest, "proof_type": media_type, "proof_extension": extension,**({"verification_kind":"MANUALLY_VERIFIED_TEST"} if carrier else {})}
        if carrier:workflow.verify_transfer(db,order,case,actor,payload.movement_ref,amount,proof)
        elif local_payos and workflow.execution_state(db,case)=='FAILED_VERIFIED':
            raise HTTPException(409,'Giao dịch đã xác minh chưa chi; đóng hồ sơ trước khi lập yêu cầu mới.')
        record = reconciliation.decide_case(db, case_id, actor, payload.status, payload.reason,
                                            payload.evidence_ref, payload.movement_ref, amount, transfer_proof=proof)
        db.flush()
        if path.is_file():
            if sha256(path.read_bytes()).hexdigest() != digest:
                raise HTTPException(409, "Nội dung ảnh đã lưu không khớp hồ sơ. Cần đối soát chứng từ")
        else:
            # Only publish complete bytes. The order lock serializes same-case writers.
            # Keep the complete evidence if the commit acknowledgement is lost.
            temp = None
            try:
                with tempfile.NamedTemporaryFile(dir=_MEDIA_DIR, delete=False) as output:
                    temp = Path(output.name)
                    output.write(data)
                    output.flush()
                    os.fsync(output.fileno())
                os.link(temp, path)
            except OSError:
                raise HTTPException(503, "Chưa lưu được chứng từ, cần kiểm tra lại hồ sơ") from None
            finally:
                if temp:
                    temp.unlink(missing_ok=True)
        return record
    if payload.transfer_image:
        raise HTTPException(422, "Ảnh này chỉ dùng cho xác nhận hoàn payOS thủ công")
    return reconciliation.decide_case(db, case_id, actor, payload.status, payload.reason,
                                      payload.evidence_ref, payload.movement_ref, amount)


@router.get("/admin/finance/reconciliation/{case_id}/evidence")
def reconciliation_evidence(case_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    reconciliation_actor(user)
    row = db.get(FinancialCase, case_id)
    outcome = row.outcome if row and row.status == "APPLIED" else {}
    outcome = outcome or {}
    digest = outcome.get("proof_sha256", "")
    extension = outcome.get("proof_extension")
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or extension not in {".jpg", ".png", ".webp"}:
        raise HTTPException(404, "Không tìm thấy ảnh chứng từ")
    path = (_MEDIA_DIR / f"finance_refund_{row.id}_{digest}{extension}").resolve()
    if path.parent != _MEDIA_DIR.resolve() or not path.is_file():
        raise HTTPException(404, "Không tìm thấy ảnh chứng từ")
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise HTTPException(409, "Chứng từ lưu trữ không khớp hồ sơ")
    return FileResponse(path, media_type=outcome["proof_type"],
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/admin/finance/reconciliation/{case_id}/failed-evidence")
def reconciliation_failed_evidence(case_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    reconciliation_actor(user)
    case = db.get(FinancialCase, case_id)
    event = _failed_verification_event(db, case_id)
    if not case or not event or not (event.evidence_ref or '').startswith('failed-proof:'):
        raise HTTPException(404, refund_failure_proof.MISSING)
    proof = _read_failed_verification(case, event)
    return Response(proof.image, media_type=proof.metadata['proof_type'],
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/admin/finance/reconciliation/{case_id}/decision", dependencies=[Depends(finance_approval.confirm_sensitive)])
def review_reconciliation(case_id: str, payload: CaseDecisionIn,
                          user: User = Depends(current_user), db: Session = Depends(get_db)):
    reconciliation_actor(user)
    if (payload.status in {"APPLIED", "APPROVED"}) != (payload.reason == "EVIDENCE_VERIFIED"):
        raise HTTPException(422, "Lý do không khớp quyết định")
    write_lock(db)
    amount = payload.verified_amount.quantize(finance.CENT) if payload.verified_amount is not None else None
    from app.services import external_finance
    candidate=db.scalar(select(SellerOrder).join(FinancialCase,FinancialCase.parcel_id==SellerOrder.id).where(FinancialCase.id==case_id))
    if candidate is not None and external_finance.external(candidate):external_finance.operator(db,user)
    try:
        row = commit_conflict_safe(db, lambda: _apply_finance_decision(db, case_id, payload, user.id, amount))
    except Exception:
        proof_case = db.info.pop('failed_refund_proof_case', None)
        if proof_case is not None:
            _reconcile_failed_proof_after_rollback(db, proof_case)
        raise
    db.info.pop('failed_refund_proof_case', None)
    parcel = db.get(SellerOrder, row.parcel_id)
    return case_view(row, parcel.seller_id, parcel.order_id, parcel.shop_id, db=db)


@router.get("/admin/finance/obligations")
def obligations(offset: Annotated[int, Query(ge=0)] = 0, user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    reconciliation_actor(user)
    balance = func.sum(SellerObligationEntry.amount)
    rows = db.execute(select(SellerObligationEntry.parcel_id, SellerOrder.seller_id, SellerOrder.shop_id,
                             SellerOrder.order_id, SellerSettlement.custody, Payment.method,
                             SellerObligationEntry.kind, balance)
        .select_from(SellerObligationEntry)
        .join(SellerOrder, SellerOrder.id == SellerObligationEntry.parcel_id)
        .join(Order, Order.id == SellerOrder.order_id)
        .join(Payment, Payment.order_id == Order.id)
        .outerjoin(SellerSettlement, SellerSettlement.seller_order_id == SellerOrder.id)
        .group_by(SellerObligationEntry.parcel_id, SellerOrder.seller_id, SellerOrder.shop_id,
                  SellerOrder.order_id, SellerSettlement.custody, Payment.method, SellerObligationEntry.kind)
        .having(balance != 0).order_by(SellerOrder.seller_id, SellerOrder.shop_id,
                                       SellerObligationEntry.parcel_id, SellerObligationEntry.kind)
        .offset(offset).limit(100))
    return [dict(parcel_id=parcel, seller_id=seller, shop_id=shop, order_id=order, custody=custody,
                 payment_method=method, kind=kind, amount=str(amount))
            for parcel, seller, shop, order, custody, method, kind, amount in rows]


@router.get("/admin/finance/sellers/{seller_id}/ledger-integrity")
def ledger_integrity(seller_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    reconciliation_actor(user)
    seller = db.get(Seller, seller_id)
    if not seller:
        raise HTTPException(404, "Không tìm thấy Seller")
    return reconciliation.audit_seller_ledger(db, seller, read_only=True) if operational_guard() else reconciliation.audit_seller_ledger(db, seller)
