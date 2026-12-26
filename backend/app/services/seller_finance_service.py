"""Allocate reconciled proceeds and reserve seller withdrawals using WalletTransaction."""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import case, func, select, true
from sqlalchemy.orm import Session

from app.config import settings
from app.services import commercial_money, commercial_subsidies, finance_approval, local_shipping_funding, payment_policy
from app.models import (
    Order, User, Seller, SellerBankAccount, SellerFinanceEvent, SellerOrder, SellerSettlement,
    SellerWithdrawal, Wallet, WalletTransaction,
)
from app.services import cod_service as cod
from app.services import financial_reconciliation as reconciliation
from app.services.wallet_service import get_or_create_wallet

CREDIT = "SELLER_SETTLEMENT"
HOLD = "SELLER_WITHDRAWAL_HOLD"
RELEASE = "SELLER_WITHDRAWAL_RELEASE"
PAYOUT = "SELLER_WITHDRAWAL_PAID"
REFUND_RECOVERY = "SELLER_REFUND_RECOVERY"
COMMISSION_REFUND = "SELLER_COMMISSION_REFUND"
PAYOS_FUNDING = "SELLER_PAYOS_TOPUP"
SELLER_MOVEMENTS = (CREDIT, HOLD, RELEASE, PAYOUT, REFUND_RECOVERY, PAYOS_FUNDING, COMMISSION_REFUND,
                    *local_shipping_funding.MOVEMENTS)
AVAILABLE_CREDITS = (CREDIT, RELEASE, COMMISSION_REFUND, local_shipping_funding.RELEASE, local_shipping_funding.REVERSAL)
AVAILABLE_DEBITS = (HOLD, REFUND_RECOVERY, local_shipping_funding.HOLD)
RESERVED = ("PENDING", "APPROVED", "PROCESSING")
ZERO = Decimal("0.00")
CENT = Decimal("0.01")
TRANSITIONS = {
    "PENDING": {"APPROVED", "REJECTED"},
    "APPROVED": {"PROCESSING", "REJECTED"},
    "PROCESSING": {"PAID", "FAILED"},
}


def event(db, actor, subject, subject_id, action, *, evidence=None, reason=None):
    db.add(SellerFinanceEvent(actor_id=actor, subject_type=subject, subject_id=str(subject_id),
                              action=action, evidence_ref=evidence, reason_code=reason))


def available_amount(wallet_id):
    movements = case(
        (WalletTransaction.tx_type.in_(AVAILABLE_CREDITS), WalletTransaction.amount),
        (WalletTransaction.tx_type.in_(AVAILABLE_DEBITS), -WalletTransaction.amount),
        else_=ZERO,
    )
    return select(func.coalesce(func.sum(movements), ZERO)).where(
        WalletTransaction.wallet_id == wallet_id, WalletTransaction.tx_type.in_(SELLER_MOVEMENTS),
        WalletTransaction.status == "COMPLETED",
    ).scalar_subquery()


def available(db, wallet_id: int) -> Decimal:
    return db.scalar(select(available_amount(wallet_id)))


def movement(db, wallet, kind, reference, amount, after):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    if not ZERO <= after <= Decimal("999999999999.99"):
        raise HTTPException(409, "Số dư doanh thu ngoài phạm vi sổ cái")
    entry = WalletTransaction(wallet_id=wallet.id, amount=amount, balance_after=after,
                              status="COMPLETED", tx_type=kind, reference_id=str(reference),
                              idempotency_key=f"{kind}:{reference}")
    db.add(entry)
    db.flush()
    return entry


def locked_wallet(db, user_id):
    wallet = get_or_create_wallet(db, user_id, lock=True)
    if not wallet.is_active or wallet.currency != "VND":
        raise HTTPException(409, "Ví doanh thu không khả dụng")
    return wallet


def credit_payos_funding(db, user_id, amount, funding_id):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    wallet = locked_wallet(db, user_id)
    own_funding = db.scalar(select(func.coalesce(func.sum(WalletTransaction.amount), ZERO)).where(
        WalletTransaction.wallet_id == wallet.id, WalletTransaction.tx_type == PAYOS_FUNDING,
        WalletTransaction.status == "COMPLETED",
    ))
    return movement(db, wallet, PAYOS_FUNDING, funding_id, amount, own_funding + amount)


def verify_prepaid_local_settlement(db, parcel, terms):
    from app.services import local_shipping_vouchers

    seller = db.get(Seller, parcel.seller_id)
    if not reconciliation.enabled() or not seller or not seller.user or seller.user.status != "ACTIVE" or seller.user.role != "SELLER":
        raise HTTPException(409, "Cần đối soát tài chính và tài khoản Seller đang hoạt động.")
    local_shipping_vouchers.prepaid_earning(db, parcel, terms)
    reconciliation.pre_settlement_refunds(db, parcel.order, parcel)


def reconcile_parcel(db: Session, parcel_id, actor, custody, evidence, shipping_cost, confirmed_amount):
    # Same parent lock as cancellation and failed-return refund.
    from app.services import external_finance, local_shipping_remittance, local_shipping_vouchers
    candidate=db.get(SellerOrder,parcel_id)
    carrier=candidate is not None and external_finance.external(candidate)
    if carrier:external_finance.operator(db,actor)
    from app.commercial_cod import guarded, require_resource
    require_resource(db, 'parcel', parcel_id)
    if guarded() and custody != "DIRECT":
        raise HTTPException(403, "Chỉ đối soát COD trực tiếp, không ghi có ví.")
    if guarded():
        operator = db.get(User, actor)
        if not operator or operator.status != 'ACTIVE' or not reconciliation.can_review(operator):
            raise HTTPException(403, 'Cần Financial Admin đang hoạt động để đối soát COD.')
        finance_approval.enforce_limit(confirmed_amount)
    order, parcel = reconciliation.lock_parcel(db, parcel_id)
    local_shipping = local_shipping_vouchers.snapshot(db, parcel_id) if not carrier else None
    prepaid_freight = local_shipping_vouchers.prepaid(local_shipping)
    if local_shipping:
        operator = db.get(User, actor)
        if not operator or operator.status != "ACTIVE" or not reconciliation.can_review(operator):
            raise HTTPException(403, "Cần Financial Admin đang hoạt động để quyết toán cước nội thành.")
        if custody != ("PLATFORM" if prepaid_freight else "DIRECT") or shipping_cost != local_shipping["driver_entitlement_vnd"]:
            raise HTTPException(409, "Quyết toán phải khớp kênh thanh toán và quyền lợi Driver theo cước gốc.")
    prior = db.get(SellerSettlement, parcel_id)
    if prior:
        if custody == "DIRECT":
            if not reconciliation.enabled():
                raise HTTPException(503, "Đối soát COD thu trực tiếp yêu cầu hệ thống đối soát tài chính sẵn sàng")
            expected = prior.goods + prior.shipping_charge
        else:
            expected = expected_receipt(prior.goods, prior.shipping_charge, prior.seller_net, custody)
        if (prior.evidence_ref == evidence and prior.custody == custody and prior.shipping_cost == shipping_cost
                and confirmed_amount == expected):
            return prior
        raise HTTPException(409, "Kiện hàng đã được đối soát")
    commercial_money.require_whole_for_order(db, order.id, shipping_cost, confirmed_amount)
    delivery, payment = parcel.delivery, order.payment
    if carrier:external_finance.settlement_proof(db,parcel)
    if not carrier and (parcel.status != "DELIVERED" or not delivery or delivery.status != "DELIVERED"
            or not delivery.job or delivery.job.status != "DELIVERED" or not delivery.job.delivered_at):
        raise HTTPException(409, "Chưa có bằng chứng giao hàng hoàn tất")
    hardening = reconciliation.enabled()
    if (not payment or payment.status not in ({"PAID", "PARTIALLY_REFUNDED", "REFUNDED"} if (carrier or local_shipping) else {"PAID", "PARTIALLY_REFUNDED"} if hardening else {"PAID"})
            or order.payment_status != payment.status
            or not payment.paid_at or not payment.transaction_code or payment.method not in {"COD", "WALLET", "PAYOS"}):
        raise HTTPException(409, "Đơn chưa có thanh toán đủ đã xác minh hoặc cần đối soát hoàn tiền")
    reconciliation.validate_live_payos_collection(db, order)
    seller = db.get(Seller, parcel.seller_id)
    if not seller or not seller.user or seller.user.status != "ACTIVE" or seller.user.role != "SELLER":
        raise HTTPException(409, "Tài khoản Seller không khả dụng")
    goods, commission, shipping_charge = parcel.subtotal, parcel.commission_amount, Decimal(external_finance.manifest(db,parcel).freight_vnd) if carrier else delivery.delivery_fee
    if carrier:external_finance.carrier_cost_proof(db,parcel,actor,evidence,shipping_cost)
    funding = commercial_subsidies.for_parcels(db, [parcel_id]).get(parcel_id, commercial_subsidies.Funding())
    if not (goods + funding.platform >= commission >= ZERO and shipping_charge >= ZERO
            and (carrier or local_shipping or reconciliation.approved_shipping(db, parcel_id, shipping_charge, shipping_cost))):
        raise HTTPException(409, "Chi phí giao thực tế hoặc phân bổ phí cần được đối soát riêng")
    seller_net = goods + funding.platform - commission
    if abs(seller_net - parcel.seller_payout) > (ZERO if funding.platform else CENT):
        raise HTTPException(409, "Số tiền Seller không khớp với phân bổ lúc checkout")
    retained_subsidy = funding.platform
    refunds = []
    if hardening:
        refunds = reconciliation.pre_settlement_refunds(db, order, parcel)
        reversed_subsidy = sum((commercial_subsidies.recovered(case) - commercial_subsidies.commission_relief(case)
                                for case in refunds), ZERO)
        retained_subsidy -= reversed_subsidy
        seller_net -= reconciliation.sum_detail(refunds, "seller_share") + reversed_subsidy
        if retained_subsidy < ZERO or seller_net < ZERO:
            raise HTTPException(409, "Phân bổ hoàn tiền vượt quyền lợi Seller đã xác minh")
    local_accounting = None
    prepaid_earning = None
    if local_shipping:
        if not hardening:
            raise HTTPException(409, "Cần hệ thống đối soát tài chính cho cước nội thành trên TEST.")
        if prepaid_freight:
            prepaid_earning = local_shipping_vouchers.prepaid_earning(db, parcel, local_shipping)
        else:
            if payment.method != 'COD':
                raise HTTPException(409, "Điều khoản voucher cước nội thành này yêu cầu COD.")
            local_accounting = local_shipping_remittance.ready_to_settle(db, delivery.job)
        if payment.status == "REFUNDED" and (
                reconciliation.sum_detail(refunds, "goods") + reconciliation.sum_detail(refunds, "freight")
                != goods + shipping_charge):
            raise HTTPException(409, "Hồ sơ hoàn toàn bộ phải khớp tiền khách đã thu.")
    if payment.method == "COD":
        if guarded() and not cod.matched_full_advance(delivery.job, goods):
            raise HTTPException(409, 'Cần chứng từ ứng tiền của Driver và nhận tiền của Seller đã được duyệt.')
        if cod.confirmed_collections(db, order.id).get(parcel_id, ZERO) != goods + shipping_charge:
            raise HTTPException(409, "Kiện hàng chưa có đủ chứng từ thu tiền COD đã duyệt")
        if cod.open_cash_handoff(delivery.job) and custody != "DIRECT":
            raise HTTPException(409, "Khoản COD đã ứng cho Seller cần đối soát ngoài số dư khả dụng")
    elif custody != "PLATFORM" or payment.amount != order.total_amount:
        raise HTTPException(409, "Thanh toán chưa khớp với số tiền nền tảng giữ")
    elif settings.financial_ledger_w03_test_enabled:
        if payment.method == "PAYOS":
            from app.services.order_refund_w03 import validate_payos_receipt

            validate_payos_receipt(db, order)
        elif not db.scalar(select(WalletTransaction.id).join(Wallet).where(
                Wallet.user_id==order.customer_id, WalletTransaction.tx_type=="PAYMENT",
                WalletTransaction.status=="COMPLETED", WalletTransaction.reference_id==str(order.id),
                WalletTransaction.amount==payment.amount
        )):
            raise HTTPException(409, "W03_SETTLEMENT_WALLET_DEBIT_NOT_VERIFIED")
    commission_debt = ZERO
    if custody == "DIRECT":
        if not hardening:
            raise HTTPException(503, "Đối soát COD thu trực tiếp yêu cầu hệ thống đối soát tài chính sẵn sàng")
        if confirmed_amount != goods + shipping_charge:
            raise HTTPException(409, "Chứng từ COD trực tiếp phải khớp tổng tiền khách đã giao")
        if not settings.commercial_live:
            refunds = [case for case in refunds if case.details["funded_by"] == "PLATFORM"]
        commission_relief = reconciliation.sum_detail(refunds, "goods") - reconciliation.sum_detail(refunds, "seller_share")
        commission_debt = max(ZERO, commission - commission_relief)
    elif confirmed_amount != expected_receipt(goods, shipping_charge, seller_net, custody):
        raise HTTPException(409, "Số tiền trên chứng từ không khớp phân bổ")
    finance_approval.enforce_limit(confirmed_amount)
    # For direct COD the Seller already collected buyer goods outside the wallet.
    # Only the remaining subsidy is payable by the platform.
    credit = seller_net + (external_finance.retained_freight(db,parcel) if carrier else ZERO) if custody == "PLATFORM" else retained_subsidy
    if credit:
        finance_approval.enforce_limit(credit)
    ledger = None
    if credit > ZERO:
        wallet = locked_wallet(db, seller.user_id)
        ledger = movement(db, wallet, CREDIT, parcel_id, credit, available(db, wallet.id) + credit)
        if settings.financial_ledger_w03_test_enabled:
            from app.services import financial_ledger_w03

            financial_ledger_w03.post(db,"SELLER_SETTLEMENT",parcel.id,
                                      "ORDER_CLEARING" if custody=="PLATFORM" else "PLATFORM_SUBSIDY",
                                      "SELLER_REVENUE",credit,subject=seller.user_id,order_id=order.id,
                                      parcel_id=parcel.id,payment_id=payment.id,wallet_ledger_id=ledger.id,actor=actor)
    row = SellerSettlement(seller_order_id=parcel_id, goods=goods, commission=commission,
                           shipping_charge=shipping_charge, shipping_cost=shipping_cost, seller_net=seller_net,
                           credit=credit, custody=custody, evidence_ref=evidence, reviewed_by=actor,
                           ledger_id=ledger.id if ledger else None)
    db.add(row)
    if commission_debt:
        reconciliation.post_obligation(db, parcel_id, "COMMISSION", commission_debt, f"settlement:{parcel_id}", actor)
    event(db, actor, "SETTLEMENT", parcel_id, "RECONCILED", evidence=evidence)
    db.flush()
    if local_accounting or prepaid_earning:
        from app.services import local_shipping_funding

        if prepaid_earning:
            local_shipping_vouchers.record_prepaid_settlement(db, parcel, prepaid_earning)
        else:
            local_shipping_remittance.record_settlement(db, row, local_accounting)
        local_shipping_funding.capture(db, parcel_id)
    return row


def expected_receipt(goods, fee, seller_net, custody):
    return goods + fee if custody == "PLATFORM" else seller_net


def request_withdrawal(db, seller, bank_id, amount, key):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    wallet = locked_wallet(db, seller.user_id)
    prior = db.scalar(select(SellerWithdrawal).where(
        SellerWithdrawal.wallet_id == wallet.id, SellerWithdrawal.request_key == key))
    if prior:
        if prior.bank_account_id == bank_id and prior.amount == amount:
            return prior
        raise HTTPException(409, "Khóa yêu cầu đã được dùng với thông tin khác")
    payment_policy.require_action(db, "WITHDRAWAL")
    bank = db.scalar(select(SellerBankAccount).where(SellerBankAccount.id == bank_id,
                                                   SellerBankAccount.seller_id == seller.id))
    if bank is None:
        raise HTTPException(404, "Không tìm thấy tài khoản thụ hưởng")
    if not bank.verified_at:
        raise HTTPException(409, "Tài khoản thụ hưởng chưa xác minh")
    if not settings.seller_payout_minimum_vnd <= amount <= settings.seller_withdrawal_max_vnd:
        raise HTTPException(422, "Số tiền nằm ngoài hạn mức rút")
    summary = seller_summary(db, seller)
    if (Decimal(summary["reconciliation_difference"]) != ZERO
            or Decimal(summary["legacy_funding_unclassified"]) > ZERO):
        raise HTTPException(409, "Ví doanh thu cần kiểm tra đối soát trước khi rút")
    if reconciliation.exposure_blocks_payout(db, seller.id):
        raise HTTPException(409, "Cần đối soát refund hoặc công nợ trước khi rút")
    balance = available(db, wallet.id)
    if balance < amount:
        raise HTTPException(409, "Số dư doanh thu khả dụng không đủ")
    withdrawal_id = uuid4().hex
    payment_policy.authorize_internal(db, seller.user_id, "WITHDRAWAL", withdrawal_id, amount,
                                      balance_after=balance, held_after=Decimal(summary["reserved"]) + amount)
    row = SellerWithdrawal(id=withdrawal_id, wallet_id=wallet.id, bank_account_id=bank_id,
                           amount=amount, request_key=key, status="PENDING")
    db.add(row)
    movement(db, wallet, HOLD, row.id, amount, balance - amount)
    event(db, seller.user_id, "WITHDRAWAL", row.id, "PENDING")
    db.flush()
    return row


def is_payout_review_replay(db, subject, row, beneficiary, actor, terms):
    if row.status != terms.status:
        return False
    recorded = db.scalar(select(SellerFinanceEvent).where(
        SellerFinanceEvent.subject_type == subject, SellerFinanceEvent.subject_id == row.id,
        SellerFinanceEvent.action == terms.status))
    return (recorded and recorded.actor_id == actor and recorded.evidence_ref == terms.evidence_ref
            and recorded.reason_code == terms.reason and (terms.status != "PAID"
            or (terms.amount == row.amount and terms.beneficiary_last_four == beneficiary.last_four)))


def validate_payout_transition(row, beneficiary, actor, terms):
    target = terms.status
    if target not in TRANSITIONS.get(row.status, set()):
        raise HTTPException(409, "Chuyển trạng thái rút tiền không hợp lệ")
    if target in {"REJECTED", "FAILED"} and not terms.reason:
        raise HTTPException(422, "Cần lý do từ chối hoặc thất bại")
    if target == "FAILED" and terms.reason not in {"BANK_REJECTED", "UNEXECUTED_CONFIRMED"}:
        raise HTTPException(422, "Cần xác minh ngân hàng đã từ chối hoặc lệnh chưa thực hiện")
    if target in {"PAID", "FAILED"}:
        if not terms.evidence_ref:
            raise HTTPException(409, "Cần chứng từ thực hiện")
        if finance_approval.requires_distinct(actor, row.processing_by):
            raise HTTPException(409, "Cần Admin đối soát khác người xử lý")
    if target in {"APPROVED", "PROCESSING", "PAID"}:
        finance_approval.enforce_limit(row.amount)
    if target in {"APPROVED", "PROCESSING"}:
        if not beneficiary.verified_at:
            raise HTTPException(409, "Tài khoản thụ hưởng chưa xác minh")
    if target == "PAID" and (terms.amount != row.amount or terms.beneficiary_last_four != beneficiary.last_four):
        raise HTTPException(409, "Chứng từ chưa khớp số tiền hoặc tài khoản")


def review_withdrawal(db, withdrawal_id, actor, terms):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    row = db.scalar(select(SellerWithdrawal).where(SellerWithdrawal.id == withdrawal_id)
                    .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise HTTPException(404, "Không tìm thấy yêu cầu rút")
    if is_payout_review_replay(db, "WITHDRAWAL", row, row.bank_account, actor, terms):
        return row
    validate_payout_transition(row, row.bank_account, actor, terms)
    target = terms.status
    if target in {"APPROVED", "PROCESSING"}:
        payment_policy.require_action(db, "WITHDRAWAL")
        if reconciliation.enabled():
            db.scalar(select(Wallet.id).where(Wallet.id == row.wallet_id).with_for_update())
            if reconciliation.exposure_blocks_payout(db, row.bank_account.seller_id):
                raise HTTPException(409, "Cần đối soát refund hoặc công nợ trước khi tiếp tục rút")
    if target == "PROCESSING":
        row.processing_by = actor
    if target in {"PAID", "FAILED"}:
        from app.services.driver_wallet import reserve_payout_evidence

        reserve_payout_evidence(db, terms.evidence_ref, driver=False)
        row.payout_reference = terms.evidence_ref
    if target in {"PAID", "REJECTED", "FAILED"}:
        # Withdrawals already in process must still be reconcilable if the owner is frozen.
        wallet = db.scalar(select(Wallet).where(Wallet.id == row.wallet_id).with_for_update())
        balance = available(db, wallet.id)
        kind = PAYOUT if target == "PAID" else RELEASE
        movement(db, wallet, kind, row.id, row.amount, balance if kind == PAYOUT else balance + row.amount)
    row.status = target
    event(db, actor, "WITHDRAWAL", row.id, target, evidence=terms.evidence_ref, reason=terms.reason)
    db.flush()
    return row


def seller_summary(db, seller):
    wallet_id = select(Wallet.id).where(Wallet.user_id == seller.user_id).scalar_subquery()
    credits = select(func.coalesce(func.sum(case((SellerOrder.fulfillment_method == "EXTERNAL", SellerSettlement.credit), else_=SellerSettlement.seller_net)), ZERO).label("total"),
                     func.coalesce(func.sum(SellerSettlement.credit), ZERO).label("held")).join(SellerOrder)
    credits = credits.where(SellerOrder.seller_id == seller.id).subquery()
    pending_amount = select(func.coalesce(func.sum(SellerOrder.seller_payout), ZERO)).join(Order).where(
        SellerOrder.seller_id == seller.id, SellerOrder.status.notin_(("CANCELLED", "FAILED")),
        Order.status.notin_(("CANCELLED", "FAILED", "PENDING_PAYMENT")), ~select(SellerSettlement.seller_order_id).where(
            SellerSettlement.seller_order_id == SellerOrder.id).exists()).scalar_subquery()
    withdrawals = select(
        func.coalesce(func.sum(SellerWithdrawal.amount).filter(SellerWithdrawal.status.in_(RESERVED)), ZERO).label("reserved"),
        func.coalesce(func.sum(SellerWithdrawal.amount).filter(SellerWithdrawal.status == "PAID"), ZERO).label("paid"),
    ).where(SellerWithdrawal.wallet_id == wallet_id).subquery()
    refunds = select(func.coalesce(func.sum(WalletTransaction.amount), ZERO)).where(
        WalletTransaction.wallet_id == wallet_id, WalletTransaction.tx_type == REFUND_RECOVERY,
        WalletTransaction.status == "COMPLETED").scalar_subquery()
    funding = select(func.coalesce(func.sum(WalletTransaction.amount), ZERO)).where(
        WalletTransaction.wallet_id == wallet_id, WalletTransaction.tx_type == PAYOS_FUNDING,
        WalletTransaction.status == "COMPLETED").scalar_subquery()
    total, held, pending, balance, reserved, paid, recovered, funded = db.execute(
        select(credits.c.total, credits.c.held, pending_amount, available_amount(wallet_id),
               withdrawals.c.reserved, withdrawals.c.paid, refunds, funding).select_from(credits.join(withdrawals, true()))
    ).one()
    fee_refunds = db.scalar(select(func.coalesce(func.sum(WalletTransaction.amount),ZERO)).where(
        WalletTransaction.wallet_id==wallet_id,WalletTransaction.tx_type==COMMISSION_REFUND,
        WalletTransaction.status=="COMPLETED")) if settings.financial_ledger_w03_test_enabled else ZERO
    classified = ZERO
    if payment_policy.test_database(db):
        from sqlalchemy import text
        classified = db.scalar(text("""
            SELECT coalesce(sum(t.amount),0) FROM public.customer_wallet_fundings f
            JOIN public.wallet_transactions t ON t.id=f.ledger_id
            WHERE f.customer_id=:u AND f.status='PAID' AND f.policy_rule_ids IS NOT NULL
              AND t.wallet_id=(SELECT id FROM public.wallets WHERE user_id=:u)
              AND t.tx_type='SELLER_PAYOS_TOPUP' AND t.status='COMPLETED'
        """), {"u":seller.user_id})
    restricted = classified
    if settings.financial_ledger_w03_test_enabled:
        from app.services import seller_capital_w03

        classified = seller_capital_w03.verified_capital(db, seller.user_id)
        restricted = classified - seller_capital_w03.spent_capital(db, seller.user_id)
    shipping_reserved, shipping_spent = local_shipping_funding.balance_breakdown(db, seller.user_id)
    return {key: str(value) for key, value in {
        "recognized_net": total, "recognized_outside_platform": total - held, "pending_estimate": pending,
        "available": max(ZERO, balance), "reserved": reserved, "withdrawn": paid,
        "refund_recovered": recovered,
        **({"commission_refunded":fee_refunds} if settings.finance_closure_w041_test_enabled or fee_refunds else {}),
        "funded": funded,
        "restricted_funding": restricted, "legacy_funding_unclassified": funded - classified,
        **({"shipping_funding_reserved": shipping_reserved, "shipping_funding_spent": shipping_spent}
           if shipping_reserved or shipping_spent else {}),
        "reconciliation_difference": held + fee_refunds - (
            max(ZERO, balance) + reserved + paid + recovered + shipping_reserved + shipping_spent
        ),
    }.items()}


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)
