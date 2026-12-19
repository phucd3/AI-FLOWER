"""Verified custody and freight funding for internal COD on Commercial TEST."""

from decimal import Decimal
import re

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models import Delivery, DeliveryJob, DriverEarning, FinancialCase, Seller, SellerOrder
from app.services import cod_service as cod, commercial_money, finance_approval, local_shipping_vouchers


PLATFORM_REVERSED = "local_shipping_platform_reversed_vnd"
SELLER_REVERSED = "local_shipping_seller_reversed_vnd"
REVERSAL_FIELDS = (PLATFORM_REVERSED, SELLER_REVERSED)


def available(db):
    return bool(not settings.commercial_operational_guard_enabled and not settings.recovery_mode
                and not settings.demo_read_only and not settings.financial_ledger_w03_test_enabled
                and local_shipping_vouchers.installed(db)
                and db.scalar(text("""SELECT to_regclass('public.local_shipping_cod_transfers') IS NOT NULL
                    AND to_regclass('public.local_shipping_cod_accounting') IS NOT NULL""")))


def _require(db):
    if not available(db):
        raise HTTPException(503, "Đối soát cước nội thành chỉ khả dụng trên Commercial TEST.")


def _proofs(job, seller_user_id, goods, cash):
    """Bind each verified amount to its latest report on the active attempt."""
    from app.services.delivery_attempts import attempt_marker

    marker = attempt_marker(job)
    if (goods <= 0 or not job.driver or job.status != "DELIVERED" or not job.delivered_at
            or any(event.event_type in {cod.RETURN_RECEIVED, cod.ADMIN_RETURN_VERIFIED} for event in job.events)):
        return None
    parcel = job.delivery.seller_order
    expected = (
        (cod.DRIVER_ADVANCE, job.driver.user_id, goods),
        (cod.SELLER_RECEIPT, seller_user_id, goods),
        (cod.COLLECTION, job.driver.user_id, cash),
    )
    proofs = []
    for kind, actor, amount in expected:
        report = max((e for e in job.events if e.event_type == kind and (marker is None or e.id > marker.id)),
                     key=lambda e: e.id, default=None)
        if report is None or report.actor_user_id != actor or report.delivery_id != job.delivery_id:
            return None
        facts = report.metadata_json or {}
        if (str(facts.get("seller_order_id")) != str(parcel.id) or facts.get("outcome") != "COLLECTED"
                or (kind == cod.COLLECTION and cod.report_kind(report) != "DRIVER_COLLECTION")):
            return None
        review = max((e for e in job.events if e.event_type == cod.REVIEW and e.id > report.id
                      and str((e.metadata_json or {}).get("report_event_id")) == str(report.id)
                      and e.delivery_id == job.delivery_id), key=lambda e: e.id, default=None)
        if (review is None or (review.metadata_json or {}).get("approved") is not True
                or cod.collection_amount(facts) != amount):
            return None
        proofs.append((report.id, review.id))
    return proofs


def _cash_split(net_freight, driver_income):
    retained = min(net_freight, driver_income)
    return net_freight - retained, driver_income - retained


def terms(db, job):
    parcel = job.delivery.seller_order if job and job.delivery else None
    snapshot = local_shipping_vouchers.snapshot(db, parcel.id) if parcel else None
    if snapshot is None or local_shipping_vouchers.prepaid(snapshot):
        return None
    order = parcel.order
    payment = order.payment
    gross = int(snapshot["original_shipping_vnd"])
    net = int(snapshot["customer_shipping_vnd"])
    income = int(snapshot["driver_entitlement_vnd"])
    goods = Decimal(parcel.subtotal)
    if (not payment or payment.method != "COD" or Decimal(job.delivery.delivery_fee) != net
            or not commercial_money.is_whole(goods) or payment.amount != goods + net):
        raise HTTPException(409, "Giá trị thu hộ không khớp chứng từ cước nội thành.")
    seller = db.get(Seller, parcel.seller_id)
    proofs = (_proofs(job, seller.user_id, goods, goods + net)
              if seller and payment.status in {"PAID", "PARTIALLY_REFUNDED", "REFUNDED"}
              and payment.status == order.payment_status and payment.paid_at and payment.transaction_code else None)
    verified = bool(proofs and cod.confirmed_collections(db, order.id).get(parcel.id) == goods + net)
    remittance, support = _cash_split(net, income)
    return {
        "parcel_id": parcel.id, "job_id": job.id, "original_shipping_vnd": gross,
        "customer_shipping_vnd": net, "driver_entitlement_vnd": income,
        "customer_cash_verified_vnd": int(goods) + net if verified else None,
        "driver_advance_recovered_vnd": int(goods) if verified else None,
        "remittance_due_vnd": remittance if verified else None,
        "driver_support_due_vnd": support if verified else None,
        "freight_grant_after_driver_support_vnd": gross - net - support if verified else None,
        "proofs": proofs if verified else None,
    }


def locked_job(db, job_id):
    _require(db)
    from app.models import Order

    db.scalar(select(Order.id).join(SellerOrder).join(Delivery).join(DeliveryJob)
              .where(DeliveryJob.id == job_id).with_for_update(of=Order))
    job = db.scalar(select(DeliveryJob).where(DeliveryJob.id == job_id).options(selectinload(DeliveryJob.events))
                    .with_for_update().execution_options(populate_existing=True))
    if job is None:
        raise HTTPException(404, "Không tìm thấy chuyến giao.")
    return job


def _transfers(db, job_id):
    return db.execute(text("""
        SELECT id, action, amount_vnd, report_id, evidence_ref, actor_id, reason
        FROM public.local_shipping_cod_transfers WHERE job_id=:job ORDER BY id DESC
    """), {"job": job_id}).mappings().all()


def state(db, job, *, admin=False):
    result = projection(db, job, admin=admin)
    if result is None:
        raise HTTPException(404, "Không tìm thấy đối soát cước nội thành.")
    return result


def projection(db, job, *, admin=False):
    if not available(db):
        return None
    result = terms(db, job)
    if result is None:
        return None
    proofs = result.pop("proofs")
    rows = _transfers(db, job.id)
    result["transfer_status"] = rows[0]["action"] if rows else None
    result["report_id"] = next((row["id"] for row in rows if row["action"] == "REPORTED"), None)
    result["settled"] = db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.local_shipping_cod_accounting WHERE job_id=:job)
    """), {"job": job.id})
    result["can_settle"] = (not result["settled"] and result["customer_cash_verified_vnd"] is not None and (
        result["transfer_status"] in {"APPROVED", "SUPPORT_PAID"}
        or result["remittance_due_vnd"] == result["driver_support_due_vnd"] == 0))
    if admin:
        result["transfers"] = [dict(row) for row in rows]
        result["collection_report_id"] = proofs[-1][0] if proofs else None
        if result["can_settle"]:
            result["settlement_blocked_reason"] = settlement_blocked_reason(db, job)
            result["can_settle"] = result["settlement_blocked_reason"] is None
    return result


def _insert_transfer(db, job, result, action, actor, *, amount, evidence, report_id=None, reason=None):
    _require(db)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{5,99}", evidence):
        raise HTTPException(422, "Cần mã chứng từ chuyển tiền hợp lệ.")
    if action in {"APPROVED", "SUPPORT_PAID"}:
        from app.services.cod_failed_advance import exclude_duplicate_reference

        exclude_duplicate_reference(db, evidence, payout=True)
    proofs = result["proofs"]
    return db.execute(text("""
        INSERT INTO public.local_shipping_cod_transfers
            (parcel_id,job_id,action,amount_vnd,evidence_ref,report_id,actor_id,reason,collection_id)
        VALUES (:parcel,:job,:action,:amount,:evidence,:report_id,:actor,:reason,:collection)
        RETURNING id
    """), {"parcel": result["parcel_id"], "job": job.id, "action": action, "actor": actor.id,
           "amount": amount, "evidence": evidence.lower(), "report_id": report_id,
           "reason": reason, "collection": proofs[2][0]}).scalar_one()


def report(db, job, actor, *, amount, evidence_ref):
    _require(db)
    if (not job.driver or actor.role != "DRIVER" or actor.status != "ACTIVE"
            or job.driver.user_id != actor.id or job.driver.status == "SUSPENDED"):
        raise HTTPException(404, "Không tìm thấy chuyến giao.")
    result = terms(db, job)
    if not result or not result["remittance_due_vnd"] or amount != result["remittance_due_vnd"]:
        raise HTTPException(409, "Số tiền nộp chưa khớp tiền COD đã đối soát.")
    prior = _transfers(db, job.id)
    latest = prior[0] if prior else None
    if latest and latest["action"] in {"REPORTED", "APPROVED"}:
        original = next(row for row in prior if row["action"] == "REPORTED")
        if original["actor_id"] == actor.id and original["evidence_ref"] == evidence_ref.lower():
            return original["id"]
        raise HTTPException(409, "Đã có chứng từ nộp tiền chờ duyệt hoặc đã duyệt.")
    return _insert_transfer(db, job, result, "REPORTED", actor, amount=amount, evidence=evidence_ref)


def review(db, job, actor, *, amount, approved, report_id, evidence_ref, reason):
    _require(db)
    from app.services.financial_reconciliation import can_review

    if actor.status != "ACTIVE" or not can_review(actor):
        raise HTTPException(403, "Cần Financial Admin để kiểm tra giao dịch cước nội thành.")
    result = terms(db, job)
    if not result or not result["proofs"]:
        raise HTTPException(409, "Cần xác minh tiền thu và khoản ứng của lần giao hiện tại.")
    finance_approval.enforce_limit(amount)
    prior = _transfers(db, job.id)
    if result["remittance_due_vnd"]:
        if not report_id or amount != result["remittance_due_vnd"] or evidence_ref:
            raise HTTPException(409, "Chứng từ nộp tiền không khớp số tiền đã xác minh.")
        action = "APPROVED" if approved else "REJECTED"
        done = next((row for row in prior if row["report_id"] == report_id), None)
        if done:
            if done["action"] == action and done["reason"] == reason and done["actor_id"] == actor.id:
                return done["id"]
            raise HTTPException(409, "Chứng từ nộp tiền đã có quyết định.")
        latest = prior[0] if prior else None
        if not latest or latest["action"] != "REPORTED" or latest["id"] != report_id:
            raise HTTPException(409, "Cần chứng từ nộp tiền mới nhất của Driver.")
        return _insert_transfer(db, job, result, action, actor, amount=amount, evidence=latest["evidence_ref"],
                                report_id=report_id, reason=reason)
    if (not approved or report_id is not None or not evidence_ref or not result["driver_support_due_vnd"]
            or amount != result["driver_support_due_vnd"]):
        raise HTTPException(409, "Cần xác minh đúng chứng từ bù cước cho Driver.")
    if prior:
        done = prior[0]
        if done["action"] == "SUPPORT_PAID" and done["evidence_ref"] == evidence_ref.lower() and done["reason"] == reason:
            return done["id"]
        raise HTTPException(409, "Khoản bù cước đã được xác minh.")
    return _insert_transfer(db, job, result, "SUPPORT_PAID", actor, amount=amount, evidence=evidence_ref, reason=reason)


def ready_to_settle(db, job, *, lock_earning=True):
    _require(db)
    result = terms(db, job)
    if not result or not result["proofs"]:
        raise HTTPException(409, "Cần xác minh tiền thu và khoản ứng của lần giao hiện tại.")
    waiting = ("APPROVED" if result["remittance_due_vnd"] else
               "SUPPORT_PAID" if result["driver_support_due_vnd"] else None)
    rows = _transfers(db, job.id)
    transfer = next((row for row in rows if row["action"] == waiting), None)
    if waiting and transfer is None:
        raise HTTPException(409, "Cần xác minh chứng từ nộp tiền hoặc bù cước cho Driver trước khi quyết toán.")
    query = select(DriverEarning).where(DriverEarning.delivery_job_id == job.id)
    earning = db.scalar(query.with_for_update() if lock_earning else query)
    if (not earning or earning.driver_id != job.driver_id or earning.status != "PENDING"
            or earning.delivery_fee != result["original_shipping_vnd"]
            or earning.driver_amount != result["driver_entitlement_vnd"]):
        raise HTTPException(409, "Quyền lợi Driver chưa khớp cước gốc.")
    return result, transfer, earning


def settlement_blocked_reason(db, job):
    """Use the write path's proof checks without taking an earning lock."""
    from app.services import financial_reconciliation as reconciliation

    if not job or job.delivery.status != "DELIVERED" or job.status != "DELIVERED" or not job.delivered_at:
        return "Chưa có bằng chứng giao hàng hoàn tất."
    parcel = job.delivery.seller_order
    order = parcel.order
    try:
        if not reconciliation.enabled():
            raise HTTPException(503, "Đối soát tài chính nội thành chưa sẵn sàng.")
        seller = db.get(Seller, parcel.seller_id)
        if not seller or not seller.user or seller.user.status != "ACTIVE" or seller.user.role != "SELLER":
            raise HTTPException(409, "Tài khoản Seller không khả dụng.")
        result, _, _ = ready_to_settle(db, job, lock_earning=False)
        refunds = reconciliation.pre_settlement_refunds(db, order, parcel)
        if order.payment.status == "REFUNDED" and (
                reconciliation.sum_detail(refunds, "goods") + reconciliation.sum_detail(refunds, "freight")
                != result["customer_cash_verified_vnd"]):
            raise HTTPException(409, "Hồ sơ hoàn toàn bộ phải khớp tiền khách đã thu.")
    except HTTPException as error:
        return error.detail
    return None


def record_settlement(db, settlement, approved):
    result, transfer, earning = approved
    if settlement.seller_order_id != result["parcel_id"] or settlement.custody != "DIRECT":
        raise HTTPException(409, "Quyết toán không khớp đối soát cước.")
    db.execute(text("""
        INSERT INTO public.local_shipping_cod_accounting
            (parcel_id,job_id,earning_id,transfer_id,buyer_cash_vnd,advance_vnd,driver_income_vnd,
             buyer_freight_vnd,original_freight_vnd,remittance_vnd,support_vnd,
             advance_report_id,seller_report_id,collection_id)
        VALUES (:parcel_id,:job_id,:earning_id,:transfer_id,:customer_cash_verified_vnd,
                :driver_advance_recovered_vnd,:driver_entitlement_vnd,:customer_shipping_vnd,
                :original_shipping_vnd,:remittance_due_vnd,:driver_support_due_vnd,
                :advance_report_id,:seller_report_id,:collection_id)
    """), {**result, "earning_id": earning.id, "transfer_id": transfer["id"] if transfer else None,
           "advance_report_id": result["proofs"][0][0], "seller_report_id": result["proofs"][1][0],
           "collection_id": result["proofs"][2][0]})
    earning.status = "SETTLED"


def _failed_advance_returned(job, current_events):
    advances = [e for e in current_events if e.event_type in {cod.DRIVER_ADVANCE, cod.SELLER_RECEIPT}
                and (e.metadata_json or {}).get("outcome") == "COLLECTED"]
    if not advances:
        return True
    amount = max(cod.collection_amount(e.metadata_json) for e in advances)
    latest_advance_id = max(e.id for e in advances)
    seller_returns = {str(e.id): e for e in current_events if e.event_type == cod.RETURN_PAID
                      and e.id > latest_advance_id}
    for event in current_events:
        if event.id <= latest_advance_id:
            continue
        facts = event.metadata_json or {}
        if event.event_type == cod.RETURN_RECEIVED:
            returned = seller_returns.get(str(facts.get("seller_return_event_id")))
            if (returned and returned.id < event.id and job.driver and event.actor_user_id == job.driver.user_id
                    and cod.collection_amount(returned.metadata_json) == cod.collection_amount(facts) == amount):
                return True
        if event.event_type == cod.ADMIN_RETURN_VERIFIED and facts.get("reimbursement_id"):
            if cod.collection_amount(facts) == amount:
                return True
    return False


def validate_reversal(db, parcel, details, *, excluding=None):
    """Check source-specific cumulative capacity under the caller's Order lock."""
    amounts = {key: details.get(key, 0) for key in REVERSAL_FIELDS}
    if any(type(value) is not int or value < 0 for value in amounts.values()):
        raise HTTPException(422, "Số tiền đảo tài trợ cước phải là VND nguyên không âm.")
    snapshot = local_shipping_vouchers.snapshot(db, parcel.id)
    prepaid = local_shipping_vouchers.prepaid(snapshot)
    if not any(amounts.values()) and not (prepaid and Decimal(details.get('freight', 0)) and not details.get('cancel_unfulfilled')):
        return {}
    _require(db)
    job = parcel.delivery.job if parcel.delivery else None
    if not snapshot or not job or details.get("cancel_unfulfilled"):
        raise HTTPException(409, "Kiện chưa có chứng từ giao để đảo tài trợ cước.")
    _, support = _cash_split(snapshot["customer_shipping_vnd"], snapshot["driver_entitlement_vnd"])
    if prepaid and job.status == 'FAILED':
        if not details.get('failed_return') or not details.get('return_check_id'):
            raise HTTPException(409, 'Cần kiểm hàng trả về trước khi đảo tài trợ cước payOS.')
        support = 0
    elif job.status == "FAILED":
        from app.services.delivery_attempts import attempt_marker

        marker = attempt_marker(job)
        current_events = [e for e in job.events if marker is None or e.id > marker.id]
        if (not any(e.event_type == "FAILED_DELIVERY_RETURNED" for e in current_events)
                or not _failed_advance_returned(job, current_events)
                or db.scalar(select(DriverEarning.id).where(DriverEarning.delivery_job_id == job.id))
                or cod.confirmed_collections(db, parcel.order_id).get(parcel.id, 0)):
            raise HTTPException(409, "Cần xác minh trả hàng và xử lý khoản ứng của chuyến giao thất bại.")
        support = 0
    elif prepaid:
        local_shipping_vouchers.prepaid_earning(db, parcel, snapshot)
    elif job.status != "DELIVERED" or not job.delivered_at or terms(db, job)["customer_cash_verified_vnd"] is None:
        raise HTTPException(409, "Cần xác minh kết quả giao trước khi đảo tài trợ cước.")
    cases = db.scalars(select(FinancialCase).where(FinancialCase.parcel_id == parcel.id,
        FinancialCase.kind == "REFUND", FinancialCase.status.in_(("PENDING", "APPLIED"))))
    source_amounts = dict(zip(REVERSAL_FIELDS, (snapshot["platform_funded_vnd"], snapshot["seller_funded_vnd"])))
    used = dict.fromkeys(REVERSAL_FIELDS, 0)
    requested_freight_refund = Decimal(details.get('freight', 0))
    freight_returned = requested_freight_refund
    for case in cases:
        if case.id != excluding:
            values = (case.outcome or {}) if case.status == "APPLIED" else (case.details or {})
            freight_returned += Decimal(case.details.get('freight', 0))
            for key in REVERSAL_FIELDS:
                used[key] += values.get(key, 0)
    if prepaid and job.status == 'DELIVERED':
        retained_freight = max(0, snapshot['customer_shipping_vnd'] - freight_returned)
        _, support = _cash_split(retained_freight, snapshot['driver_entitlement_vnd'])
        if requested_freight_refund:
            total_funding_remaining = sum(
                max(0, source_amounts[key] - used[key] - amounts[key]) for key in REVERSAL_FIELDS
            )
            shortfall = int(max(0, support - total_funding_remaining))
            if shortfall > 0:
                raise HTTPException(409, {
                    "code": "PAYOS_FREIGHT_REFUND_FUNDING_CONFLICT",
                    "message": (
                        "Tài trợ còn lại không đủ bảo toàn quyền lợi Driver nếu hoàn cước này. "
                        f"Còn thiếu {shortfall:,} VND nguồn bù. ".replace(",", ".")
                        + "Đối chiếu hồ sơ hoàn và đảo tài trợ đang chờ hoặc đã áp dụng. "
                        "Chuyển Owner xác nhận nguồn bù (Platform / Seller / Shared) trước khi chuyển tiền."
                    ),
                    "shortfall_vnd": shortfall,
                    "driver_entitlement_vnd": int(snapshot['driver_entitlement_vnd']),
                    "retained_freight_vnd": int(retained_freight),
                    "retained_subsidy_vnd": int(total_funding_remaining),
                    "compensation_status": "REQUIRES_OWNER_FUNDING_SOURCE",
                    "platform_ledger_available": False,
                })
    for key, amount in amounts.items():
        capacity = max(0, source_amounts[key] - support)
        if amount + used[key] > capacity:
            if prepaid and job.status == 'DELIVERED' and requested_freight_refund:
                raise HTTPException(409, {
                    "code": "PAYOS_FREIGHT_REFUND_FUNDING_CONFLICT",
                    "message": "Tài trợ còn lại không đủ bảo toàn quyền lợi Driver nếu hoàn cước này. "
                               "Đối chiếu hồ sơ hoàn và đảo tài trợ đang chờ hoặc đã áp dụng. "
                               "Chuyển Owner xác nhận nguồn bù trước khi chuyển tiền.",
                    "compensation_status": "REQUIRES_OWNER_FUNDING_SOURCE",
                    "platform_ledger_available": False,
                })
            raise HTTPException(409, "Đảo tài trợ vượt số tiền còn khả dụng sau quyền lợi Driver.")
    return amounts if any(amounts.values()) else {}


def record_reversal(db, order, parcel, row, actor):
    amounts = validate_reversal(db, parcel, row.details, excluding=row.id)
    if not amounts:
        return
    if row.status != "APPLIED" or parcel.order_id != order.id:
        raise HTTPException(409, "Cần hồ sơ đảo tài trợ đã áp dụng cho đúng kiện.")
    if any((row.outcome or {}).get(key, 0) != amount for key, amount in amounts.items()):
        raise HTTPException(409, "Kết quả đảo tài trợ cước chưa khớp hồ sơ.")
    if amounts[SELLER_REVERSED]:
        from app.services import local_shipping_funding

        local_shipping_funding.recover(db, parcel.id, row.id, amounts[SELLER_REVERSED], actor_id=actor)
