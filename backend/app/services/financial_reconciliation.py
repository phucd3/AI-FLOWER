"""Reviewed exceptions to seller settlement. All writes join the caller's transaction."""

from decimal import Decimal, ROUND_DOWN
import re
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models import Delivery, FinancialCase, Order, Seller, SellerFinanceEvent, SellerObligationEntry, SellerOrder, SellerSettlement, Wallet, WalletTransaction
from app.services import (cod_service as cod, commercial_loyalty, commercial_money, commercial_subsidies,
                          commercial_vouchers, finance_approval, cod_failed_advance)
from app.services.wallet_service import get_or_create_wallet, total_refunded
from app.services import financial_ledger_w03 as w03, order_refund_w03

ZERO = Decimal("0.00")
DEBT_TYPES = {"REFUND_DEBT": "REFUND", "COMMISSION_DEBT": "COMMISSION"}


def enabled():
    return settings.seller_finance_enabled and settings.financial_reconciliation_enabled and not settings.recovery_mode


def can_review(user):
    return user.role == "ADMIN" and user.id in settings.financial_admin_user_ids


def lock_parcel(db, parcel_id):
    db.flush()
    order_id = db.scalar(select(SellerOrder.order_id).where(SellerOrder.id == parcel_id))
    order = db.scalar(select(Order).where(Order.id == order_id).options(selectinload(Order.payment)).with_for_update()
                      .execution_options(populate_existing=True))
    if order is None:
        raise HTTPException(404, "Không tìm thấy kiện hàng")
    parcel = db.scalar(select(SellerOrder).where(SellerOrder.id == parcel_id)
                       .options(selectinload(SellerOrder.delivery).selectinload(Delivery.job))
                       .execution_options(populate_existing=True))
    from app.commercial_cod import require_order
    require_order(db, order.id)
    return order, parcel


def active_cases(db, parcel_id, kind, statuses=("PENDING", "APPLIED")):
    return list(db.scalars(select(FinancialCase).where(
        FinancialCase.parcel_id == parcel_id, FinancialCase.kind == kind, FinancialCase.status.in_(statuses))))


def approved_shipping(db, parcel_id, quoted, actual):
    if not enabled():
        return actual == quoted
    cases = active_cases(db, parcel_id, "SHIPPING")
    if not cases:
        return actual == quoted
    case, = cases
    return (case.status == "APPLIED" and Decimal(case.details["quoted"]) == quoted
            and Decimal(case.details["actual"]) == actual)


def approved_refunds(db, parcel_id):
    return active_cases(db, parcel_id, "REFUND", ("APPLIED",))


def pre_settlement_refunds(db, order, parcel):
    if active_cases(db, parcel.id, "REFUND", ("PENDING",)):
        raise HTTPException(409, "Đang có hồ sơ hoàn tiền của kiện")
    if order.payment.status == "PARTIALLY_REFUNDED":
        wallet_id = db.scalar(select(Wallet.id).where(Wallet.user_id == order.customer_id))
        refunds = list(db.scalars(select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet_id, WalletTransaction.tx_type == "REFUND",
            WalletTransaction.status == "COMPLETED",
            WalletTransaction.reference_id.in_(legacy_parcel_refs(order, parcel)))))
        if refunds:
            raise HTTPException(409, "Kiện có refund cũ chưa xác minh được phân bổ")
        if not (wallet_id and total_refunded(db, wallet_id, order.id)) and not external_refunded(db, order.id):
            raise HTTPException(409, "Thiếu chứng từ của trạng thái đã hoàn một phần")
    return approved_refunds(db, parcel.id)


def sum_detail(cases, name):
    return sum((Decimal(case.details[name]) for case in cases), ZERO)


def obligation(db, parcel_id, kind):
    return db.scalar(select(func.coalesce(func.sum(SellerObligationEntry.amount), ZERO)).where(
        SellerObligationEntry.parcel_id == parcel_id, SellerObligationEntry.kind == kind))


def assessed_commission(db, parcel_id):
    return db.scalar(select(func.coalesce(func.sum(SellerObligationEntry.amount), ZERO)).where(
        SellerObligationEntry.parcel_id == parcel_id, SellerObligationEntry.kind == "COMMISSION",
        SellerObligationEntry.source_ref == f"settlement:{parcel_id}"))


def seller_obligation(db, seller_id, kind):
    return db.scalar(select(func.coalesce(func.sum(SellerObligationEntry.amount), ZERO)).join(SellerOrder)
                     .where(SellerOrder.seller_id == seller_id, SellerObligationEntry.kind == kind))


def post_obligation(db, parcel_id, kind, amount, source, actor):
    from app.commercial_cod import require_resource
    require_resource(db, 'parcel', parcel_id)
    if amount:
        db.add(SellerObligationEntry(parcel_id=parcel_id, kind=kind, amount=amount, source_ref=source, actor_id=actor))


def exposure_blocks_payout(db, seller_id):
    return enabled() and (
        seller_obligation(db, seller_id, "REFUND") > ZERO
        or db.scalar(select(FinancialCase.id).join(SellerOrder).where(
            SellerOrder.seller_id == seller_id, FinancialCase.kind == "REFUND",
            FinancialCase.status == "PENDING").limit(1)) is not None
    )


def external_refunded(db, order_id):
    if not enabled() and not w03.active(db):
        return ZERO
    cases = db.scalars(select(FinancialCase).join(SellerOrder).where(
        SellerOrder.order_id == order_id, FinancialCase.kind == "REFUND", FinancialCase.status == "APPLIED"))
    return sum((Decimal(case.details["goods"]) + Decimal(case.details["freight"])
                for case in cases if case.details["channel"] != "WALLET"
                and not (case.outcome or {}).get("buyer_ledger_id")), ZERO)


def external_pending(db, order_id):
    if not enabled():
        return ZERO
    cases = db.scalars(select(FinancialCase).join(SellerOrder).where(
        SellerOrder.order_id == order_id, FinancialCase.kind == "REFUND", FinancialCase.status == "PENDING"))
    return sum((Decimal(case.details["goods"]) + Decimal(case.details["freight"])
                for case in cases if case.details["channel"] != "WALLET"), ZERO)


def legacy_parcel_refs(order, parcel):
    refs = [str(order.id), f"order:{order.id}:seller-cancel:{parcel.id}"]
    if parcel.delivery and parcel.delivery.job:
        refs.append(f"order:{order.id}:delivery:{parcel.delivery.job.id}")
    return refs


def funding_only(details):
    return bool(details.get("refund_lines")) and Decimal(details["goods"]) == ZERO and Decimal(details["freight"]) == ZERO


def _live_payos_order(order):
    return (settings.commercial_live and settings.commercial_data_mode == "LIVE"
            and order.payment is not None and order.payment.method == "PAYOS")


def validate_live_payos_collection(db, order):
    """A paid flag alone must not fund a refund or Seller settlement on LIVE."""
    payment = order.payment
    if not _live_payos_order(order):
        return
    from app.services.payment_attempts import payos_schema_exists

    if not payos_schema_exists(db):
        raise HTTPException(503, "Chưa xác minh được sổ giao dịch payOS.")
    if not (payment.status in {"PAID", "PARTIALLY_REFUNDED", "REFUNDED"}
            and order.payment_status == payment.status and payment.paid_at
            and payment.transaction_code and payment.amount == order.total_amount):
        raise HTTPException(409, "Thiếu giao dịch payOS đã xác minh.")
    order_refund_w03.validate_payos_receipt(db, order)
    unresolved = db.scalar(text("""
        SELECT EXISTS (
            SELECT FROM public.external_payment_receipts receipt
            JOIN public.external_payment_attempts attempt
              ON attempt.id=receipt.attempt_id AND attempt.provider=receipt.provider
            WHERE attempt.order_id=:order_id AND attempt.provider='PAYOS'
              AND receipt.disposition='REVIEW'
        )
    """), {"order_id": order.id})
    if unresolved:
        raise HTTPException(409, "Đơn payOS còn khoản tiền cần đối soát trước khi quyết toán hoặc hoàn tiền.")


def require_live_payos_refund_proof(db, order, row, external, gross, movement_ref, transfer_proof):
    if not _live_payos_order(order) or gross <= ZERO:
        return
    # Called after review and before changing any balance or paid status.
    proof = transfer_proof or {}
    image_types = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
    content_type = image_types.get(proof.get("proof_extension"))
    digest = proof.get("proof_sha256")
    if (not external or not movement_ref or not content_type or proof.get("proof_type") != content_type
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise HTTPException(409, "Cần hoàn qua kênh gốc và có ảnh xác nhận ngân hàng đã chuyển tiền.")
    approval = db.scalar(select(SellerFinanceEvent.id).where(
        SellerFinanceEvent.subject_type == "RECONCILE", SellerFinanceEvent.subject_id == row.id,
        SellerFinanceEvent.action == "APPROVED"))
    if approval is None:
        raise HTTPException(409, "Cần duyệt hồ sơ trước khi ghi nhận chuyển tiền hoàn qua ngân hàng.")
    from app.services.external_refund_workflow import execution_state

    if execution_state(db, row) == "FAILED_VERIFIED":
        raise HTTPException(409, "Giao dịch đã xác minh chưa chi; đóng hồ sơ trước khi ghi giao dịch mới.")
    if db.scalar(text("""
        SELECT EXISTS (SELECT FROM public.external_payment_receipts
            WHERE provider='PAYOS' AND lower(transaction_id)=lower(:reference))
    """), {"reference": movement_ref}):
        raise HTTPException(409, "Không dùng mã giao dịch tiền vào payOS làm chứng từ hoàn.")


def validate_refund(db, order, parcel, details, *, excluding=None):
    """The order is locked before reading any historic customer credit or applied case."""
    payment = order.payment
    from app.services import external_finance
    from app.services import local_goods_vouchers, local_shipping_remittance, local_shipping_vouchers
    validate_live_payos_collection(db, order)
    carrier=external_finance.external(parcel)
    prepaid_freight = not carrier and local_shipping_vouchers.prepaid(local_shipping_vouchers.snapshot(db, parcel.id))
    if prepaid_freight:
        if payment is None or payment.method != 'PAYOS' or details['channel'] != 'PAYOS':
            raise HTTPException(409, 'Cần dùng đúng kênh payOS ban đầu cho voucher cước trả trước.')
        order_refund_w03.validate_payos_receipt(db, order)
        if Decimal(details.get('goods', 0)) + Decimal(details.get('freight', 0)) > ZERO:
            from app.services.external_refund_workflow import execution_state
            query = select(FinancialCase).where(
                FinancialCase.parcel_id == parcel.id, FinancialCase.kind == "REFUND",
                FinancialCase.status == "PENDING",
            )
            if excluding:
                query = query.where(FinancialCase.id != excluding)
            for other in db.scalars(query):
                if execution_state(db, other) in {"PROCESSING", "UNKNOWN"}:
                    raise HTTPException(409, "Kiện còn hồ sơ chuyển tiền đang xử lý hoặc chưa xác định kết quả ngân hàng; đối soát trước khi lập yêu cầu mới.")
    shipping_charge=Decimal(external_finance.manifest(db,parcel).freight_vnd) if carrier else parcel.delivery.delivery_fee if parcel.delivery else ZERO
    if carrier:external_finance.validate_refund_evidence(db,order,parcel,details,excluding)
    elif Decimal(details.get('seller_freight_share',0)) or details.get('external_resolution_id') or details.get('platform_freight_reversal_vnd'):
        raise HTTPException(409,'Phân bổ cước hãng ngoài không áp dụng cho kiện nội bộ.')
    commercial_money.require_whole_for_order(db, order.id, *(Decimal(details[key])
        for key in ("goods", "freight", "seller_share")))
    cancel = details.get("cancel_unfulfilled",False)
    if cancel and not carrier:
        from app.services.delivery_attempts import validate_prepaid_cancellation

        paid = validate_prepaid_cancellation(db,parcel,excluding,allow_partial=settings.finance_ui_w04_test_enabled)
        if (details["channel"] != payment.method or details["funded_by"] != "PLATFORM"
                or Decimal(details["seller_share"]) != ZERO or Decimal(details["goods"]) != parcel.subtotal
                or Decimal(details["freight"]) != parcel.delivery.delivery_fee):
            raise HTTPException(409, "Khoản hủy phải khớp toàn bộ tiền hàng và cước đã thu")
        if not settings.finance_ui_w04_test_enabled:
            return paid, ZERO, None
        if db.get(SellerSettlement,parcel.id):
            raise HTTPException(409, "Kiện đã quyết toán")
        if payment.method=="PAYOS":
            order_refund_w03.validate_payos_receipt(db,order)
    job = parcel.delivery.job if parcel.delivery else None
    local_reversal = local_shipping_remittance.validate_reversal(db, parcel, details, excluding=excluding)
    if local_reversal:
        finance_approval.enforce_limit(sum(local_reversal.values()))
        if job.status == "FAILED" and not prepaid_freight:
            if (payment is None or payment.method != "COD" or details["channel"] != "COD"
                    or details.get("refund_lines") or any(Decimal(details[key]) for key in ("goods", "freight", "seller_share"))):
                raise HTTPException(409, "Kiện COD trả hàng chỉ đảo tài trợ khi chưa thu tiền khách.")
            return ZERO, ZERO, None
    if not carrier and not cancel and details.get("failed_return"):
        from app.services.driver_service import count_job_photos
        from app.models import DeliveryJob

        if job:
            db.scalar(select(DeliveryJob).where(DeliveryJob.id == job.id).with_for_update()
                      .execution_options(populate_existing=True))
        checked = job and next((event for event in job.events if event.id == details.get("return_check_id")
                                and event.event_type == "INCIDENT_RETURN_INSPECTED"), None)
        if (parcel.status != "FAILED" or not job or job.status != "FAILED" or not checked
                or count_job_photos(db, job, "RETURN_TO_SHOP") < 1 or db.get(SellerSettlement, parcel.id)
                or payment is None or payment.method not in {"WALLET", "PAYOS"}
                or Decimal(details["seller_share"]) != ZERO or details["funded_by"] != "PLATFORM"):
            raise HTTPException(409, "Cần kiện trả trước đã trả về, có kiểm hàng và ảnh bàn giao")
    elif not carrier and not cancel and (parcel.status != "DELIVERED" or not job
                         or job.status != "DELIVERED" or not job.delivered_at):
        raise HTTPException(409, "Luồng này chỉ xử lý refund sau khi có bằng chứng giao. Dùng luồng hủy hoặc hoàn hàng hiện có.")
    if not payment or payment.method not in {"WALLET", "COD", "PAYOS"}:
        raise HTTPException(409, "Thiếu thanh toán có thể đối soát")
    from app.services import external_refund_workflow as workflow
    units=carrier and workflow.economic(details)
    freight_reversal = Decimal(details.get('platform_freight_reversal_vnd', 0)) if carrier else ZERO
    adjustment = bool(local_reversal) or (funding_only(details) or units) and commercial_vouchers.available(db)
    if (payment.status not in ({"PAID", "PARTIALLY_REFUNDED", "REFUNDED"} if adjustment else {"PAID", "PARTIALLY_REFUNDED"})
            or payment.status != order.payment_status):
        raise HTTPException(409, "Thanh toán chưa được xác minh hoặc đã hoàn hết")
    if details["channel"] != payment.method:
        raise HTTPException(409, "Chứng từ không khớp kênh thanh toán")
    buyer_wallet_id = db.scalar(select(Wallet.id).where(Wallet.user_id == order.customer_id))
    ledger_paid = ZERO
    if payment.method == "WALLET":
        debit = db.scalar(select(WalletTransaction).where(
            WalletTransaction.wallet_id == buyer_wallet_id, WalletTransaction.tx_type == "PAYMENT",
            WalletTransaction.status == "COMPLETED", WalletTransaction.reference_id == str(order.id)))
        if not debit or debit.amount != payment.amount or not payment.paid_at or not payment.transaction_code:
            raise HTTPException(409, "Không tìm thấy bút toán thanh toán Wallet khớp")
        ledger_paid = debit.amount
        parcel_paid = parcel.subtotal + shipping_charge
    elif payment.method == "COD":
        collected = cod.confirmed_collections(db, order.id)
        ledger_paid = min(payment.amount, sum(collected.values(), ZERO))
        parcel_paid = collected.get(parcel.id, ZERO)
        if not payment.paid_at or not payment.transaction_code or ledger_paid != cod.payable_amount(order):
            raise HTTPException(409, "Cần đối soát toàn bộ COD còn phải thu trước khi hoàn")
    else:
        if not payment.paid_at or not payment.transaction_code or payment.amount != order.total_amount:
            raise HTTPException(409, "Thiếu giao dịch payOS đã xác minh")
        ledger_paid = payment.amount
        parcel_paid = parcel.subtotal + shipping_charge

    settlement = db.get(SellerSettlement, parcel.id)
    direct = payment.method == "COD" and (
        settlement.custody == "DIRECT" if settlement else cod.open_cash_handoff(parcel.delivery.job))
    if details["funded_by"] == "SELLER" and not direct:
        raise HTTPException(409, "Chỉ ghi nhận Seller hoàn trực tiếp đối với COD nhận ngoài nền tảng")
    if direct and not settlement and details["funded_by"] != "SELLER":
        raise HTTPException(409, "Cần xác minh phân bổ COD trực tiếp trước khi nền tảng ghi nhận hoàn tiền")

    if db.scalar(select(WalletTransaction.id).where(
        WalletTransaction.wallet_id == buyer_wallet_id, WalletTransaction.tx_type == "REFUND",
        WalletTransaction.status == "COMPLETED",
        WalletTransaction.reference_id.in_(legacy_parcel_refs(order, parcel))).limit(1)) is not None:
        raise HTTPException(409, "Kiện hoặc toàn đơn đã hoàn theo luồng cũ; cần xác minh phân bổ trước khi hoàn thêm")

    same = [case for case in active_cases(db, parcel.id, "REFUND") if case.id != excluding]
    other_pending = list(db.scalars(select(FinancialCase).join(SellerOrder).where(
        SellerOrder.order_id == order.id, FinancialCase.kind == "REFUND", FinancialCase.status == "PENDING")))
    other_pending = [case for case in other_pending if case.id != excluding]
    prior = total_refunded(db, buyer_wallet_id, order.id) if buyer_wallet_id else ZERO
    prior += external_refunded(db, order.id)
    reserved = sum_detail(other_pending, "goods") + sum_detail(other_pending, "freight")
    goods, freight, share = (Decimal(details[key]) for key in ("goods", "freight", "seller_share"))
    share_cap = parcel.subtotal - parcel.commission_amount
    returned_budget = ZERO
    _, free_shop_reversal = local_goods_vouchers.free_refund_items(db, parcel, details, excluding)
    finance_approval.enforce_limit(free_shop_reversal)
    if units:
        share_cap=workflow.cash_recovery_cap(db,parcel)
        returned_budget=Decimal(sum(row['budget_platform_vnd']+row['budget_seller_vnd'] for row in details['unit_allocation']))
        finance_approval.enforce_limit(max(goods+freight,returned_budget,Decimal(sum(
            row['seller_recovery_vnd'] for row in details['unit_allocation']))+freight)+freight_reversal)
    elif commercial_vouchers.available(db):
        funding = commercial_subsidies.for_parcels(db, [parcel.id]).get(parcel.id, commercial_subsidies.Funding())
        voucher_reversal, seller_budget = commercial_vouchers.preview_refund(db, parcel, details, excluding=excluding)
        returned_budget = voucher_reversal + seller_budget
        finance_approval.enforce_limit(returned_budget)
        if funding.platform and parcel.status == "DELIVERED":
            if any(case.status == "PENDING" for case in same):
                raise HTTPException(409, "Cần xử lý hồ sơ hoàn đang giữ phân bổ ưu đãi của kiện")
            points_reversal = commercial_loyalty.refund_subsidy_vnd(db, parcel, details)
            prior_reversals = sum((commercial_subsidies.recovered(case) - commercial_subsidies.commission_relief(case)
                                   for case in same), ZERO)
            relief = commercial_subsidies.refund_commission(db, parcel, same, voucher_reversal, points_reversal)
            share_cap += funding.platform - voucher_reversal - points_reversal - prior_reversals + relief
    if (min(goods, freight, share) < ZERO or (goods + freight == ZERO and not (
            adjustment and (returned_budget > ZERO or units and details['unit_allocation']
                            or freight_reversal or local_reversal or free_shop_reversal)))
            or share > goods or goods + sum_detail(same, "goods") > parcel.subtotal
            or freight + sum_detail(same, "freight") > shipping_charge
            or share + sum_detail(same, "seller_share") > share_cap
            or goods + freight + sum_detail(same, "goods") + sum_detail(same, "freight") > parcel_paid
            or prior + reserved + goods + freight > ledger_paid):
        raise HTTPException(409, "Khoản hoàn hoặc phân bổ vượt số tiền đã thu/còn có thể hoàn")
    return ledger_paid, prior, settlement


def submit_case(db, parcel_id, kind, actor, key, reason, evidence, values):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    from app.services import seller_finance_service as finance

    from app.services import external_finance
    candidate=db.get(SellerOrder,parcel_id)
    carrier=candidate is not None and external_finance.external(candidate)
    if carrier:external_finance.operator(db,actor)
    order, parcel = lock_parcel(db, parcel_id)
    details = dict(values)
    if not carrier:
        if Decimal(details.get('seller_freight_share',0)) or details.get('external_resolution_id') or details.get('platform_freight_reversal_vnd'):
            raise HTTPException(409,'Phân bổ cước hãng ngoài không áp dụng cho kiện nội bộ.')
        details.pop('seller_freight_share',None);details.pop('external_resolution_id',None)
        if not details.get('cancel_unfulfilled'):details.pop('cancel_unfulfilled',None)
    if not parcel.delivery and not carrier:
        raise HTTPException(409, "Kiện chưa có thông tin giao")
    if carrier and kind=="SHIPPING":raise HTTPException(409,"Chi phí hãng thuộc Seller; ghi chứng từ chi phí trong hồ sơ quyết toán, không phân bổ chênh lệch cho Customer.")
    if kind == "SHIPPING":
        quoted = Decimal(parcel.delivery.delivery_fee)
        if quoted < ZERO:
            raise HTTPException(409, "Thiếu phí giao đã báo")
        details.update(quoted=str(quoted), difference=str(Decimal(details["actual"]) - quoted))
    prior = db.scalar(select(FinancialCase).where(FinancialCase.parcel_id == parcel.id,
                                                 FinancialCase.kind == kind, FinancialCase.request_key == key))
    if prior:
        comparable={key:value for key,value in prior.details.items() if key!='unit_allocation'} if carrier else prior.details
        if (comparable == details and prior.reason_code == reason and prior.evidence_ref == evidence
                and prior.submitted_by == actor):
            return prior
        raise HTTPException(409, "Idempotency-Key đã được dùng với nội dung khác")
    if kind == "SHIPPING" or kind in DEBT_TYPES:
        commercial_money.require_whole_for_order(db, order.id, Decimal(
            details["actual" if kind == "SHIPPING" else "amount"]))
    if kind == "SHIPPING":
        if not Decimal(details["difference"]) or active_cases(db, parcel.id, kind):
            raise HTTPException(409, "Không có chênh lệch hoặc đã có hồ sơ cho kiện")
    elif kind == "REFUND":
        if carrier:
            from app.services.external_refund_workflow import prepare
            prepare(db,parcel,details)
        # Match the withdrawal wallet lock even during intake. A hold either
        # precedes the new exception intact or observes its pending exposure.
        seller = db.get(Seller, parcel.seller_id)
        get_or_create_wallet(db, seller.user_id, lock=True)
        validate_refund(db, order, parcel, details)
    elif not ZERO < Decimal(details["amount"]) <= obligation(db, parcel.id, DEBT_TYPES[kind]):
        raise HTTPException(409, "Số tiền vượt công nợ hiện tại của kiện")
    row = FinancialCase(id=uuid4().hex, parcel_id=parcel.id, kind=kind, status="PENDING",
                        request_key=key, submitted_by=actor, reason_code=reason, evidence_ref=evidence, details=details)
    db.add(row)
    finance.event(db, actor, "RECONCILE", row.id, "PENDING", evidence=evidence, reason=reason)
    db.flush()
    return row


def apply_refund(db, order, parcel, row, actor, *, movement_ref=None, transfer_proof=None):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    from app.services import seller_finance_service as finance
    from app.services import local_shipping_remittance

    details = row.details
    destination = order_refund_w03.destination(db, details, row.id)
    from app.services import external_finance
    carrier=external_finance.external(parcel)
    if carrier and destination!='ORIGINAL':raise HTTPException(409,'Kiện ngoài chỉ hoàn theo kênh gốc; không mở đích Public Wallet.')
    paid, prior, settled = validate_refund(db, order, parcel, details, excluding=row.id)
    local_reversal = {key: details[key] for key in local_shipping_remittance.REVERSAL_FIELDS if key in details}
    amount = Decimal(details["goods"]) + Decimal(details["freight"])
    require_live_payos_refund_proof(db, order, row, destination == "ORIGINAL", amount, movement_ref, transfer_proof)
    share = Decimal(details["seller_share"])
    subsidy_reversed = points_reversed = subsidy_relief = ZERO
    from app.services import external_refund_workflow as workflow
    if carrier and workflow.economic(details):
        workflow.budget(db,row)
        allocations=workflow.sums(details)
        points_reversed=allocations['loyalty_vnd']
        subsidy_reversed=allocations['platform_voucher_vnd']+points_reversed
        subsidy_relief=allocations['funding_commission_vnd']
    elif commercial_vouchers.available(db) and (not local_reversal or amount or details.get("refund_lines")):
        subsidy_reversed = commercial_vouchers.record_refund(db, parcel, row)
        points_reversed = commercial_loyalty.refund_subsidy_vnd(db, parcel, details)
        prior_cases = approved_refunds(db, parcel.id)
        subsidy_relief = commercial_subsidies.refund_commission(db, parcel, prior_cases, subsidy_reversed, points_reversed)
        subsidy_reversed += points_reversed
    buyer_entry_id = None
    if amount and settings.payment_policy_test_enabled:
        from app.services import payment_policy

        # Both sides can post in this transaction. Acquire their wallet locks
        # before the policy exposure lock shared with concurrent funding.
        owners = {order.customer_id} if destination == "WALLET" else set()
        if settled:
            owners.add(db.get(Seller, parcel.seller_id).user_id)
        wallets = {owner: get_or_create_wallet(db, owner, lock=True) for owner in sorted(owners)}
        buyer_wallet = wallets.get(order.customer_id)
        if w03.active(db) and buyer_wallet is not None:
            if not buyer_wallet.is_active or buyer_wallet.currency != "VND":
                raise HTTPException(409, "W03_WALLET_RESTRICTED_REFUND_PENDING")
            if details["channel"] != "WALLET":
                order_refund_w03.validate_external_source(db, order, parcel, details)
            payment_policy.lock_exposure(db)
            w03.require_wallet_backing(db)
        policy_balance = buyer_wallet.balance + amount if buyer_wallet is not None else 0
        payment_policy.authorize_internal(db, order.customer_id, "REFUND",
                                          f"order:{order.id}:finance-refund:{row.id}", amount,
                                          balance_after=policy_balance,
                                          liability_delta=amount if buyer_wallet is not None and not w03.active(db) else 0)
    if destination == "WALLET" and amount:
        wallet = get_or_create_wallet(db, order.customer_id, lock=True)
        wallet.balance += amount
        buyer_entry = WalletTransaction(wallet_id=wallet.id, tx_type="REFUND", amount=amount,
            balance_after=wallet.balance, reference_id=f"order:{order.id}:finance-refund:{row.id}",
            idempotency_key=f"finance-refund:{row.id}", status="COMPLETED",
            description=f"Hoàn tiền theo hồ sơ #{row.id}")
        db.add(buyer_entry)
        db.flush()
        buyer_entry_id = buyer_entry.id
        w03.post(db, "ORDER_REFUND", row.id, "ORDER_REFUND_PAYABLE", "CUSTOMER_WALLET", amount,
                 subject=order.customer_id, order_id=order.id, parcel_id=parcel.id, payment_id=order.payment.id,
                 refund_case_id=row.id, wallet_ledger_id=buyer_entry_id, actor=actor)
    withheld = debt = commission_reduced = ZERO
    freight_reversal = Decimal(details.get('platform_freight_reversal_vnd',0)) if carrier else ZERO
    if settled:
        # Direct Seller refunds already cover their cash share outside the wallet.
        # Recalling a platform subsidy is separate from the buyer's cash refund.
        recoverable_share = share if details["funded_by"] == "PLATFORM" else ZERO
        seller_subsidy_recovery = subsidy_reversed - subsidy_relief
        recovery = recoverable_share + seller_subsidy_recovery + (Decimal(details.get("seller_freight_share",0)) if carrier else ZERO) + freight_reversal
        if recovery:
            finance_approval.enforce_limit(recovery)
            seller = db.get(Seller, parcel.seller_id)
            wallet = get_or_create_wallet(db, seller.user_id, lock=True)
            wallet_recovery = recovery if settled.custody == "PLATFORM" else seller_subsidy_recovery
            if wallet_recovery:
                balance = finance.available(db, wallet.id)
                withheld = min(max(balance, ZERO), wallet_recovery)
                if not commercial_money.is_whole(withheld) and commercial_money.uses_whole_vnd(db, order.id):
                    withheld = withheld.quantize(commercial_money.VND, rounding=ROUND_DOWN)
                if withheld:
                    finance.movement(db, wallet, finance.REFUND_RECOVERY, row.id, withheld, balance - withheld)
            debt = recovery - withheld
            post_obligation(db, parcel.id, "REFUND", debt, row.id, actor)
        if settled.custody == "DIRECT":
            commission_reduced = min(Decimal(details["goods"]) - share, obligation(db, parcel.id, "COMMISSION"))
            post_obligation(db, parcel.id, "COMMISSION", -commission_reduced, row.id, actor)
    if amount:
        order.payment.status = order.payment_status = "REFUNDED" if prior + amount == paid else "PARTIALLY_REFUNDED"
    if details.get("cancel_unfulfilled"):
        from app.api.routes import _cancel_parcel

        _cancel_parcel(db, order, parcel, actor, "ADMIN_PREPAID_CANCELLED", reason="Đã đối soát hoàn toàn bộ",
                       refund_already_recorded=True)
    return {"amount": str(amount), "refund_destination": destination, "platform_funded_share": str(share if details["funded_by"] == "PLATFORM" else ZERO),
            "platform_subsidy_reversed_vnd": str(subsidy_reversed),
            "points_subsidy_reversed_vnd": str(points_reversed), "subsidy_commission_relief_vnd": str(subsidy_relief),
            **({"platform_freight_reversal_vnd": str(freight_reversal)} if freight_reversal else {}),
            "recovered_from_wallet": str(withheld), "refund_debt": str(debt),
            **({"seller_freight_share":str(Decimal(details.get("seller_freight_share",0)))} if carrier else {}),
            "commission_reduced": str(commission_reduced), "buyer_ledger_id": buyer_entry_id,
            **local_reversal,
            "commission_review": bool(settled and settled.custody == "DIRECT"
                                      and Decimal(details["goods"]) - share > commission_reduced)}


def decide_case(db, case_id, actor, target, reason, evidence, movement_ref, verified_amount, *, transfer_proof=None):
    from app.commercial_cod import require_finance_closed
    require_finance_closed()
    from app.services import seller_finance_service as finance

    from app.services import external_finance
    parcel_id = db.scalar(select(FinancialCase.parcel_id).where(FinancialCase.id == case_id))
    candidate=db.get(SellerOrder,parcel_id) if parcel_id else None
    if candidate is not None and external_finance.external(candidate):external_finance.operator(db,actor)
    if parcel_id is None:
        raise HTTPException(404, "Không tìm thấy hồ sơ")
    order, parcel = lock_parcel(db, parcel_id)
    row = db.get(FinancialCase, case_id, populate_existing=True)
    decision = {"reason": reason, "evidence_ref": evidence, "verified_amount": str(verified_amount) if verified_amount is not None else None}
    if row.status == target and row.reviewed_by == actor and row.movement_ref == movement_ref:
        if (row.outcome or {}).get("decision") == decision:
            return row
    if row.status != "PENDING":
        raise HTTPException(409, "Hồ sơ đã được xử lý")
    if (finance_approval.requires_distinct(actor, row.submitted_by)
            or (settings.finance_ui_w04_test_enabled and row.kind == 'REFUND' and actor == row.submitted_by)):
        raise HTTPException(409, "Người duyệt phải khác người lập hồ sơ")
    cod_failed_advance.exclude_duplicate_reference(db, movement_ref, row.id)
    outcome = {"decision": decision, **(transfer_proof or {})}
    if target == "REJECTED":
        from app.services import local_shipping_vouchers
        is_local_payos = candidate is not None and row.kind == "REFUND" and local_shipping_vouchers.prepaid(
            local_shipping_vouchers.snapshot(db, candidate.id)
        )
        live_payos_cash = (_live_payos_order(order) and row.kind == "REFUND"
                           and row.details.get("channel") == "PAYOS"
                           and Decimal(row.details["goods"]) + Decimal(row.details["freight"]) > ZERO)
        if live_payos_cash or (candidate is not None and (external_finance.external(candidate) or is_local_payos)):
            from app.services.external_refund_workflow import reject_allowed
            reject_allowed(db,row)
        if movement_ref or verified_amount is not None:
            raise HTTPException(422, "Từ chối hồ sơ chưa thực hiện không được kèm giao dịch đã chi")
    elif row.kind == "REFUND":
        external = order_refund_w03.destination(db, row.details, row.id) == "ORIGINAL" and Decimal(row.details["goods"])+Decimal(row.details["freight"])>0
        gross = Decimal(row.details["goods"]) + Decimal(row.details["freight"])
        finance_approval.enforce_limit(gross)
        if verified_amount != gross or bool(movement_ref) != external:
            raise HTTPException(409, "Thiếu số tiền xác minh hoặc chứng từ hoàn tiền đúng kênh")
        if movement_ref and order.payment.transaction_code and movement_ref == order.payment.transaction_code.lower():
            raise HTTPException(409, "Không dùng giao dịch thu tiền làm chứng từ hoàn")
        if external and w03.active(db):
            w03.claim_external_proof(db, movement_ref, "ORDER_REFUND", row.id)
        outcome.update(apply_refund(db, order, parcel, row, actor,
                                    movement_ref=movement_ref, transfer_proof=transfer_proof))
        if external and w03.active(db):
            w03.post(db,"ORDER_EXTERNAL_REFUND",row.id,"ORDER_REFUND_PAYABLE",
                     "BANK" if row.details["funded_by"]=="PLATFORM" else "SELLER_CASH",
                     gross,subject=order.customer_id,order_id=order.id,parcel_id=parcel.id,
                     payment_id=order.payment.id,refund_case_id=row.id,actor=actor)
    elif row.kind in DEBT_TYPES:
        kind = DEBT_TYPES[row.kind]
        amount = Decimal(row.details["amount"])
        commercial_money.require_whole_for_order(db, order.id, amount)
        finance_approval.enforce_limit(amount)
        if not movement_ref or amount != verified_amount or amount > obligation(db, parcel.id, kind):
            raise HTTPException(409, "Chứng từ công nợ không khớp hoặc vượt số còn phải thu")
        seller = db.get(Seller, parcel.seller_id)
        get_or_create_wallet(db, seller.user_id, lock=True)
        post_obligation(db, parcel.id, kind, -amount, row.id, actor)
        outcome.update(amount=str(amount), action="EXTERNAL_RECOVERY")
    else:
        if movement_ref or verified_amount is not None:
            raise HTTPException(409, "Duyệt cước chỉ ghi nhận chênh lệch, không ghi giao dịch")
        outcome.update(action="RECORD_ONLY")
    if actor == row.submitted_by and commercial_vouchers.available(db):
        if not finance_approval.single_admin() or actor not in settings.financial_admin_user_ids:
            raise HTTPException(403, "Cần Admin tài chính được cấu hình để xử lý hồ sơ")
        finance.event(db, actor, "RECONCILE", row.id, "SINGLE_ADMIN_REVIEW", evidence=evidence, reason=target)
        db.flush()
    row.status, row.reviewed_by, row.reviewed_at = target, actor, finance.utc_now()
    row.movement_ref, row.outcome = movement_ref, outcome
    finance.event(db, actor, "RECONCILE", row.id, target, evidence=evidence, reason=reason)
    db.flush()
    if target == "APPLIED" and row.kind == "REFUND":
        from app.services import local_shipping_remittance, local_shipping_vouchers

        local_shipping_remittance.record_reversal(db, order, parcel, row, actor)
        if row.details.get('cancel_unfulfilled') and local_shipping_vouchers.prepaid(local_shipping_vouchers.snapshot(db, parcel.id)):
            local_shipping_vouchers.release_pre_handoff(db, order)
        if candidate is not None and external_finance.external(candidate):db.refresh(row)
        commercial_loyalty.sync_order_award(db, order)
    return row

def audit_seller_ledger(db, seller, *, read_only=False):
    """Read one serialized Seller account and match movements to their business records."""
    from app.models import SellerWithdrawal
    from app.services import local_shipping_funding, seller_finance_service as finance

    query = select(Wallet).where(Wallet.user_id == seller.user_id)
    # A READ ONLY request cannot take a row write lock. The guarded caller
    # obtains one REPEATABLE READ snapshot for all diagnostic SELECTs instead.
    wallet = db.scalar(query if read_only else query.with_for_update())
    expected = {}
    errors = []
    for row in db.scalars(select(SellerSettlement).join(SellerOrder).where(SellerOrder.seller_id == seller.id)):
        if row.credit:
            expected[(finance.CREDIT, str(row.seller_order_id))] = (row.credit, row.ledger_id)
        elif row.ledger_id:
            errors.append({"code": "ZERO_CREDIT_LINK", "reference": str(row.seller_order_id)})
    if wallet:
        for row in db.scalars(select(SellerWithdrawal).where(SellerWithdrawal.wallet_id == wallet.id)):
            expected[(finance.HOLD, row.id)] = (row.amount, None)
            if row.status == "PAID":
                expected[(finance.PAYOUT, row.id)] = (row.amount, None)
            elif row.status in {"FAILED", "REJECTED"}:
                expected[(finance.RELEASE, row.id)] = (row.amount, None)
        for kind, reference, amount, ledger_id in local_shipping_funding.ledger_entries(db, wallet.id):
            expected[(kind, reference)] = (amount, ledger_id)
    for row in db.scalars(select(FinancialCase).join(SellerOrder).where(
            SellerOrder.seller_id == seller.id, FinancialCase.kind == "REFUND", FinancialCase.status == "APPLIED")):
        recovered = Decimal(row.outcome["recovered_from_wallet"])
        if recovered:
            expected[(finance.REFUND_RECOVERY, row.id)] = (recovered, None)
        buyer_id = row.outcome["buyer_ledger_id"]
        if funding_only(row.details) and buyer_id is not None:
            errors.append({"code": "UNEXPECTED_BUYER_REFUND_LINK", "reference": row.id})
        elif (row.details["channel"] == "WALLET" or row.outcome.get("refund_destination") == "WALLET") and not funding_only(row.details):
            order_id, buyer = db.execute(select(Order.id, Order.customer_id).join(SellerOrder)
                                         .where(SellerOrder.id == row.parcel_id)).one()
            entry = db.get(WalletTransaction, buyer_id) if buyer_id else None
            if (not entry or entry.tx_type != "REFUND" or entry.status != "COMPLETED"
                    or entry.wallet.user_id != buyer or entry.reference_id != f"order:{order_id}:finance-refund:{row.id}"
                    or entry.amount != Decimal(row.outcome["amount"])):
                errors.append({"code": "BUYER_REFUND_LINK", "reference": row.id})
    from app.services import payment_policy
    test_policy = payment_policy.test_database(db)
    restricted_ids = set()
    if wallet and test_policy:
        for row in db.execute(text("""
            SELECT f.id, f.amount_vnd, f.ledger_id
            FROM public.customer_wallet_fundings f
            JOIN public.external_payment_receipts r ON r.wallet_funding_id=f.id AND r.disposition='APPLIED'
            WHERE f.customer_id=:owner AND f.policy_owner_role='SELLER' AND f.status='PAID'
              AND r.amount_vnd=f.amount_vnd
        """), {"owner":seller.user_id}):
            expected[(finance.PAYOS_FUNDING, str(row.id))] = (row.amount_vnd, row.ledger_id)
            restricted_ids.add(row.ledger_id)
    if wallet and settings.financial_ledger_w03_test_enabled and db.scalar(text(
            "SELECT to_regclass('public.w041_order_receipt_proof') IS NOT NULL")):
        for posted in db.execute(text("""
            SELECT r.id::text,r.amount_vnd,j.wallet_ledger_id
            FROM public.w04_wallet_refund r
            JOIN public.w03_journal j ON j.source_ref=r.id::text AND j.event='SELLER_WALLET_REFUND'
                AND j.credit_account='SELLER_REVENUE' AND j.subject_id=r.beneficiary_id
            WHERE r.source_kind='SELLER_COMMISSION_REVENUE' AND r.status='APPLIED' AND r.beneficiary_id=:owner
        """),{"owner":seller.user_id}):
            expected[(finance.COMMISSION_REFUND,posted[0])] = (posted[1],posted[2])
    running = ZERO
    funding_total = ZERO
    rows = list(db.scalars(select(WalletTransaction).where(
        WalletTransaction.wallet_id == wallet.id, WalletTransaction.tx_type.in_(finance.SELLER_MOVEMENTS))
        .order_by(WalletTransaction.id))) if wallet else []
    for entry in rows:
        key = (entry.tx_type, entry.reference_id)
        registered = expected.pop(key, None)
        if (not registered or registered[0] != entry.amount or (registered[1] is not None and registered[1] != entry.id)
                or entry.status != "COMPLETED" or entry.amount <= ZERO or entry.idempotency_key != f"{key[0]}:{key[1]}"):
            errors.append({"code": "UNEXPECTED_MOVEMENT", "reference": str(entry.id)})
        if entry.tx_type == finance.PAYOS_FUNDING and entry.id in restricted_ids:
            funding_total += entry.amount
            if funding_total != entry.balance_after:
                errors.append({"code": "RESTRICTED_FUNDING_BALANCE", "reference": str(entry.id)})
            continue
        if entry.tx_type == finance.PAYOS_FUNDING:
            errors.append({"code": "LEGACY_FUNDING_REVIEW", "reference": str(entry.id)})
            continue
        if entry.tx_type in finance.AVAILABLE_CREDITS:
            running += entry.amount
        elif entry.tx_type in finance.AVAILABLE_DEBITS:
            running -= entry.amount
        if running != entry.balance_after or running < ZERO:
            errors.append({"code": "RUNNING_BALANCE", "reference": str(entry.id)})
    for kind, reference in sorted(expected):
        errors.append({"code": f"MISSING_{kind}", "reference": reference})
    if Decimal(finance.seller_summary(db, seller)["reconciliation_difference"]) != ZERO:
        errors.append({"code": "CONTROL_TOTAL", "reference": str(seller.id)})
    return {"verified": not errors, "movement_count": len(rows), "issues": errors}
