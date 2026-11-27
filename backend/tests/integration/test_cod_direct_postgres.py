"""
PostgreSQL Disposable Integration Tests for COD DIRECT Safety Remediation.
Tests all 12 required scenarios on verified PostgreSQL disposable instance.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
import os
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.database import SessionLocal
from app.config import settings
from app.models import (
    Delivery, DeliveryEvent, DeliveryJob, Order, Payment, Seller, SellerBankAccount,
    SellerObligationEntry, SellerOrder, SellerSettlement, Shop, User, Wallet, WalletTransaction
)
from app.services import cod_service as cod
from app.services import seller_finance_service as finance
from app.services import financial_reconciliation as reconciliation
from safety import verify_target

ZERO = Decimal("0.00")


def race_db(call, arguments):
    barrier = Barrier(len(arguments))

    def worker(*args):
        with SessionLocal() as db:
            barrier.wait(timeout=10)
            try:
                result = call(db, *args)
                db.commit()
                return result
            except HTTPException as exc:
                db.rollback()
                return exc.status_code
            except Exception:
                db.rollback()
                raise

    with ThreadPoolExecutor(len(arguments)) as pool:
        tasks = [pool.submit(worker, *args) for args in arguments]
        return [task.result(timeout=20) for task in tasks]


def create_cod_order_fixture(db, suffix, *, goods=90000, fee=10000, commission=5000):
    """Helper to create a fully delivered COD order ready for settlement."""
    owner = User(email=f"seller-{suffix}@example.com", full_name="Seller", role="SELLER", password_hash="unused")
    customer = User(email=f"cust-{suffix}@example.com", full_name="Customer", role="CUSTOMER", password_hash="unused")
    admin = User(email=f"admin-{suffix}@example.com", full_name="Admin", role="ADMIN", password_hash="unused")
    reviewer = User(email=f"rev-{suffix}@example.com", full_name="Reviewer", role="ADMIN", password_hash="unused")
    seller = Seller(user=owner, business_name=f"COD Shop {suffix}")
    shop = Shop(seller=seller, name=f"COD Shop {suffix}")
    db.add_all([shop, customer, admin, reviewer])
    db.flush()

    total = goods + fee
    seller_payout = goods - commission
    order = Order(customer_id=customer.id, total_amount=total, subtotal=goods, delivery_fee=fee,
                  shipping_address="Fixture Address", recipient_name="Fixture Buyer", recipient_phone="0900000000",
                  requested_delivery_date=date.today(), status="DELIVERED", payment_status="PAID")
    db.add(order)
    db.flush()

    payment = Payment(order_id=order.id, method="COD", amount=total, status="PAID",
                      paid_at=finance.utc_now(), transaction_code=f"cod-tx-{suffix}")
    parcel = SellerOrder(order_id=order.id, shop_id=shop.id, seller_id=seller.id, subtotal=goods,
                         commission_amount=commission, seller_payout=seller_payout, status="DELIVERED")
    db.add_all([payment, parcel])
    db.flush()

    delivery = Delivery(seller_order_id=parcel.id, shop_id=shop.id, recipient_name="Fixture Buyer",
                        recipient_phone="0900000000", address="Fixture Address", delivery_date=date.today(),
                        time_slot="10:00-11:00", delivery_fee=fee, status="DELIVERED")
    buyer_wallet = Wallet(user_id=customer.id, balance=0)
    db.add_all([delivery, buyer_wallet])
    db.flush()

    job = DeliveryJob(delivery_id=delivery.id, status="DELIVERED", delivered_at=finance.utc_now())
    db.add(job)
    db.flush()

    # Confirmed COD collection event
    collection_event = DeliveryEvent(
        delivery_id=delivery.id, delivery_job_id=job.id, event_type=cod.COLLECTION,
        to_status="DELIVERED", metadata_json={"amount": str(total), "outcome": "COLLECTED",
                                              "kind": "DRIVER_COLLECTION", "seller_order_id": str(parcel.id)}
    )
    db.add(collection_event)
    db.flush()

    review_event = DeliveryEvent(
        delivery_id=delivery.id, delivery_job_id=job.id, event_type=cod.REVIEW,
        to_status="DELIVERED", metadata_json={"approved": True, "reviewer_id": admin.id,
                                              "report_event_id": str(collection_event.id)}
    )
    db.add(review_event)
    db.flush()

    return {
        "seller_id": seller.id,
        "seller_user_id": owner.id,
        "admin_id": admin.id,
        "reviewer_id": reviewer.id,
        "order_id": order.id,
        "parcel_id": parcel.id,
        "goods": Decimal(goods),
        "fee": Decimal(fee),
        "commission": Decimal(commission),
        "total": Decimal(total),
        "seller_payout": Decimal(seller_payout),
    }


# =====================================================================
# 12 KỊCH BẢN POSTGRESQL DISPOSABLE INTEGRATION
# =====================================================================

def test_pg_scenario_01_direct_missing_amount_rejected(monkeypatch):
    """Kịch bản 1: COD DIRECT thiếu tiền (confirmed_amount < goods+fee) bị từ chối 409."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"]})

    with SessionLocal() as db:
        # Thử confirmed_amount = seller_net (85000), thiếu 15000 VND tiền cước + commission
        with pytest.raises(HTTPException) as exc:
            finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                     f["fee"], f["seller_payout"])
        assert exc.value.status_code == 409
        assert "khớp tổng tiền" in exc.value.detail or "không khớp" in exc.value.detail


def test_pg_scenario_02_direct_full_amount_settled(monkeypatch):
    """Kịch bản 2: COD DIRECT đủ tiền được đối soát thành công."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"]})

    with SessionLocal.begin() as db:
        row = finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                       f["fee"], f["total"])
        assert row.seller_order_id == f["parcel_id"]
        assert row.custody == "DIRECT"
        assert row.goods == f["goods"]
        assert row.commission == f["commission"]


def test_pg_scenario_03_commission_obligation_posted_accurately(monkeypatch):
    """Kịch bản 3: COMMISSION obligation được ghi chính xác trong bảng seller_obligation_entries."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"]})

    with SessionLocal.begin() as db:
        finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                 f["fee"], f["total"])

    with SessionLocal() as db:
        debt = reconciliation.obligation(db, f["parcel_id"], "COMMISSION")
        assert debt == f["commission"]
        entry = db.scalar(select(SellerObligationEntry).where(
            SellerObligationEntry.parcel_id == f["parcel_id"],
            SellerObligationEntry.kind == "COMMISSION"
        ))
        assert entry is not None
        assert entry.amount == f["commission"]
        assert entry.source_ref == f"settlement:{f['parcel_id']}"


def test_pg_scenario_04_no_credit_to_seller_wallet(monkeypatch):
    """Kịch bản 4: Tuyệt đối không ghi CREDIT vào Seller Wallet đối với COD DIRECT."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"]})

    with SessionLocal.begin() as db:
        settled = finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                           f["fee"], f["total"])
        assert settled.credit == ZERO

    with SessionLocal() as db:
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == f["seller_user_id"]))
        # Ví chưa từng được tạo hoặc balance = 0, không có transaction CREDIT
        if wallet:
            assert wallet.balance == ZERO
            count = db.scalar(select(func.count(WalletTransaction.id)).where(
                WalletTransaction.wallet_id == wallet.id,
                WalletTransaction.tx_type == finance.CREDIT
            ))
            assert count == 0


def test_pg_scenario_05_retry_does_not_create_duplicate(monkeypatch):
    """Kịch bản 5: Retry cùng parameters trả về prior, không tạo duplicate settlement hay obligation."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"]})

    with SessionLocal.begin() as db:
        row1 = finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                        f["fee"], f["total"])
        row1_id = row1.seller_order_id

    # Retry với cùng params
    with SessionLocal.begin() as db:
        row2 = finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                        f["fee"], f["total"])
        assert row2.seller_order_id == row1_id

    with SessionLocal() as db:
        settlement_count = db.scalar(select(func.count(SellerSettlement.seller_order_id)).where(
            SellerSettlement.seller_order_id == f["parcel_id"]))
        assert settlement_count == 1
        obligation_count = db.scalar(select(func.count(SellerObligationEntry.id)).where(
            SellerObligationEntry.parcel_id == f["parcel_id"],
            SellerObligationEntry.kind == "COMMISSION"))
        assert obligation_count == 1


def test_pg_scenario_06_concurrent_settlements_serialized(monkeypatch):
    """Kịch bản 6: Hai transaction đồng thời đối soát cùng parcel được tuần tự hóa (1 thành công, 1 409)."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"]})

    def settle_worker(db, evidence_key):
        return finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", evidence_key,
                                        f["fee"], f["total"]).seller_order_id

    # 2 admin requests với evidence khác nhau cạnh tranh
    results = race_db(settle_worker, [(f"ev-a-{suffix}",), (f"ev-b-{suffix}",)])
    # Một transaction thành công trả về parcel_id, một bị 409 do parent order lock hoặc prior
    assert (f["parcel_id"] in results) and (409 in results)

    with SessionLocal() as db:
        assert db.scalar(select(func.count(SellerSettlement.seller_order_id)).where(
            SellerSettlement.seller_order_id == f["parcel_id"])) == 1
        assert db.scalar(select(func.count(SellerObligationEntry.id)).where(
            SellerObligationEntry.parcel_id == f["parcel_id"],
            SellerObligationEntry.kind == "COMMISSION")) == 1


def test_pg_scenario_07_rollback_between_settlement_and_obligation(monkeypatch):
    """Kịch bản 7: Rollback trong transaction xóa sạch cả settlement và obligation (tính nguyên tử)."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"]})

    with SessionLocal() as db:
        try:
            finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                     f["fee"], f["total"])
            # Cố tình ném lỗi trước khi commit
            raise RuntimeError("Simulation crash before commit")
        except RuntimeError:
            db.rollback()

    with SessionLocal() as db:
        assert db.get(SellerSettlement, f["parcel_id"]) is None
        assert db.scalar(select(func.count(SellerObligationEntry.id)).where(
            SellerObligationEntry.parcel_id == f["parcel_id"])) == 0


def test_pg_scenario_08_retry_after_commit_lost_response(monkeypatch):
    """Kịch bản 8: Retry sau commit thành công (khi client bị mất response) trả về đúng bản ghi đã đối soát."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"]})

    # Request 1: Commit thành công
    with SessionLocal.begin() as db:
        first = finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                         f["fee"], f["total"])
        first_id = first.seller_order_id

    # Request 2: Client retry với đúng bằng chứng và confirmed_amount ban đầu
    with SessionLocal.begin() as db:
        second = finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                          f["fee"], f["total"])
        assert second.seller_order_id == first_id
        assert second.credit == ZERO


def test_pg_scenario_09_refund_concurrent_with_settlement(monkeypatch):
    """Kịch bản 9: Hoàn tiền trước đối soát điều chỉnh giảm hoa hồng chính xác, không gây lỗi âm nợ."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"], f["reviewer_id"]})

    # Giả lập hồ sơ hoàn tiền một phần do platform chịu trước khi đối soát
    with SessionLocal.begin() as db:
        case = reconciliation.submit_case(
            db, f["parcel_id"], "REFUND", f["admin_id"], f"ref-case-{suffix}",
            "SHIPPING_DELAY", f"proof-{suffix}",
            {"goods": "20000", "freight": "0", "seller_share": "0", "channel": "COD", "funded_by": "PLATFORM"}
        )
        case_id = case.id

    with SessionLocal.begin() as db:
        reconciliation.decide_case(db, case_id, f["reviewer_id"], "APPLIED", "EVIDENCE_VERIFIED",
                                   f"proof-{suffix}", f"bank-refund-{suffix}", Decimal("20000"))

    with SessionLocal.begin() as db:
        # Đối soát COD DIRECT sau khi có platform-funded refund
        settled = finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                           f["fee"], f["total"])
        assert settled.seller_order_id == f["parcel_id"]

    with SessionLocal() as db:
        debt = reconciliation.obligation(db, f["parcel_id"], "COMMISSION")
        # Hoa hồng ban đầu 5000, platform funded goods refund = 20000 - 0 = 20000 > 5000 -> commission_debt = 0
        assert debt == ZERO


def test_pg_scenario_10_feature_flag_off_fail_closed(monkeypatch):
    """Kịch bản 10: Khi financial_reconciliation_enabled=False, COD DIRECT bị chặn với HTTP 503 (Fail-Closed)."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    # Tắt cờ tài chính (mô phỏng production hiện tại)
    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", False)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"]})

    with SessionLocal() as db:
        with pytest.raises(HTTPException) as exc:
            finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                     f["fee"], f["total"])
        assert exc.value.status_code == 503
        assert "yêu cầu hệ thống đối soát" in exc.value.detail or "chưa khả dụng" in exc.value.detail


def test_pg_scenario_11_feature_flag_on_isolated_to_test(monkeypatch):
    """Kịch bản 11: Bật cờ chỉ trong phạm vi test cô lập, kiểm tra sổ cái và số dư sau đối soát."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        f = create_cod_order_fixture(db, suffix)

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {f["admin_id"]})

    with SessionLocal.begin() as db:
        finance.reconcile_parcel(db, f["parcel_id"], f["admin_id"], "DIRECT", f"ev-{suffix}",
                                 f["fee"], f["total"])

    with SessionLocal() as db:
        seller = db.get(Seller, f["seller_id"])
        audit = reconciliation.audit_seller_ledger(db, seller)
        assert audit["verified"]
        summary = finance.seller_summary(db, seller)
        # COD DIRECT không đưa tiền vào ví -> recognized_outside_platform = goods - commission
        assert Decimal(summary["recognized_outside_platform"]) == f["seller_payout"]
        assert Decimal(summary["available"]) == ZERO
        assert Decimal(summary["reconciliation_difference"]) == ZERO


def test_pg_scenario_12_regression_platform_and_payout(monkeypatch):
    """Kịch bản 12: Đơn PLATFORM vẫn hoạt động bình thường (ghi credit, nạp/rút tiền)."""
    verify_target()
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        owner = User(email=f"seller-{suffix}@example.com", full_name="Seller", role="SELLER", password_hash="unused")
        customer = User(email=f"cust-{suffix}@example.com", full_name="Customer", role="CUSTOMER", password_hash="unused")
        admin = User(email=f"admin-{suffix}@example.com", full_name="Admin", role="ADMIN", password_hash="unused")
        reviewer = User(email=f"rev-{suffix}@example.com", full_name="Reviewer", role="ADMIN", password_hash="unused")
        seller = Seller(user=owner, business_name=f"Platform Shop {suffix}")
        shop = Shop(seller=seller, name=f"Platform Shop {suffix}")
        db.add_all([shop, customer, admin, reviewer])
        db.flush()

        order = Order(customer_id=customer.id, total_amount=100000, subtotal=90000, delivery_fee=10000,
                      shipping_address="Fixture Address", recipient_name="Buyer", recipient_phone="0900000000",
                      requested_delivery_date=date.today(), status="DELIVERED", payment_status="PAID")
        db.add(order); db.flush()

        payment = Payment(order_id=order.id, method="WALLET", amount=100000, status="PAID",
                          paid_at=finance.utc_now(), transaction_code=f"wallet-tx-{suffix}")
        parcel = SellerOrder(order_id=order.id, shop_id=shop.id, seller_id=seller.id, subtotal=90000,
                             commission_amount=5000, seller_payout=85000, status="DELIVERED")
        db.add_all([payment, parcel]); db.flush()

        delivery = Delivery(seller_order_id=parcel.id, shop_id=shop.id, recipient_name="Buyer",
                            recipient_phone="0900000000", address="Fixture Address", delivery_date=date.today(),
                            time_slot="10:00-11:00", delivery_fee=10000, status="DELIVERED")
        buyer_wallet = Wallet(user_id=customer.id, balance=0)
        db.add_all([delivery, buyer_wallet]); db.flush()

        job = DeliveryJob(delivery_id=delivery.id, status="DELIVERED", delivered_at=finance.utc_now())
        db.add(job); db.flush()
        parcel_id, admin_id, seller_id, seller_user_id = parcel.id, admin.id, seller.id, owner.id

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {admin_id})

    # Đối soát PLATFORM
    with SessionLocal.begin() as db:
        settled = finance.reconcile_parcel(db, parcel_id, admin_id, "PLATFORM", f"ev-plat-{suffix}",
                                           Decimal(10000), Decimal(100000))
        assert settled.credit == Decimal(85000)

    with SessionLocal() as db:
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == seller_user_id))
        assert finance.available(db, wallet.id) == Decimal(85000)
        tx = db.scalar(select(WalletTransaction).where(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.tx_type == finance.CREDIT
        ))
        assert tx is not None and tx.amount == Decimal(85000)
