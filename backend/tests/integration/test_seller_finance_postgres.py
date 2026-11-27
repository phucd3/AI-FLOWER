"""PostgreSQL races and migration rehearsal for the seller subledger."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
import os
from pathlib import Path
import subprocess
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select

from app.database import SessionLocal
from app.config import settings
from app.models import (Delivery, DeliveryJob, Order, Payment, Seller, SellerBankAccount, SellerOrder, Shop,
                        User, Wallet, WalletTransaction)
from app.services import seller_finance_service as finance
from app.services import financial_reconciliation as reconciliation
from safety import verify_target

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
STEM = "20261124_seller_finance_delivery_calendar"


def psql(sql, *, expected_error=None):
    verify_target()
    result = subprocess.run(["docker", "exec", "-i", os.environ["AI_FLOWER_IT_CONTAINER_ID"], "psql", "-Xq",
                             "-v", "ON_ERROR_STOP=1", "-U", "flowerai_test", "-d", os.environ["AI_FLOWER_IT_DB_NAME"]],
                            input=sql, text=True, capture_output=True, timeout=30)
    if expected_error:
        assert result.returncode != 0 and expected_error in result.stderr
    else:
        assert result.returncode == 0, result.stderr


def migration(schema, direction, *, expected_error=None):
    sql = (MIGRATIONS / f"{STEM}.{direction}.sql").read_text(encoding="utf-8")
    psql(f"SET search_path TO {schema};\n{sql}", expected_error=expected_error)


def race(call, arguments):
    barrier = Barrier(2)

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

    with ThreadPoolExecutor(2) as pool:
        tasks = [pool.submit(worker, *args) for args in arguments]
        return [task.result(timeout=20) for task in tasks]


def test_seller_ledger_migration_and_races():
    # Rehearse the migration without changing the shared application schema
    # used by the other tests on the same disposable PostgreSQL instance.
    schema = "migration_" + uuid4().hex
    references = ("users", "sellers", "seller_orders", "wallets", "shops", "deliveries", "product_variants")
    ddl = f"CREATE SCHEMA {schema}; SET search_path TO {schema};\n"
    ddl += "\n".join(f"CREATE TABLE {table} (id integer primary key);" for table in references)
    ddl += "\nCREATE TABLE wallet_transactions (id integer primary key, tx_type text not null, amount integer not null);"
    psql(ddl)
    try:
        migration(schema, "up")
        financial_migration(schema, "up")
        financial_migration(schema, "down")
        financial_migration(schema, "up")
        financial_migration(schema, "up", expected_error="already exists")
        financial_migration(schema, "down")
        migration(schema, "down")
        migration(schema, "up")
        migration(schema, "up", expected_error="already exists")
        psql(f"SET search_path TO {schema}; INSERT INTO wallet_transactions VALUES (1, 'SELLER_SETTLEMENT', 1);")
        psql(f"SET search_path TO {schema}; UPDATE wallet_transactions SET amount = 2 WHERE id = 1;",
             expected_error="append-only")
        migration(schema, "down", expected_error="requires empty tables")
    finally:
        psql(f"DROP SCHEMA {schema} CASCADE;")
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        owner, customer, admin, reviewer = [User(email=f"{role}-{suffix}@example.com", full_name=role,
                                                role="ADMIN" if role == "reviewer" else role.upper(),
                                                password_hash="unused") for role in ("seller", "customer", "admin", "reviewer")]
        seller = Seller(user=owner, business_name="Finance fixture")
        shop = Shop(seller=seller, name="Finance fixture")
        db.add_all([shop, customer, admin, reviewer])
        db.flush()
        order = Order(customer_id=customer.id, total_amount=100000, subtotal=90000, delivery_fee=10000,
                      shipping_address="Fixture", recipient_name="Fixture", recipient_phone="000",
                      requested_delivery_date=date.today(), status="DELIVERED", payment_status="PAID")
        db.add(order)
        db.flush()
        db.add(Payment(order_id=order.id, method="WALLET", amount=100000, status="PAID",
                       paid_at=finance.utc_now(), transaction_code=f"fixture-{suffix}"))
        parcel = SellerOrder(order_id=order.id, shop_id=shop.id, seller_id=seller.id, subtotal=90000,
                             commission_amount=5000, seller_payout=85000, status="DELIVERED")
        db.add(parcel)
        db.flush()
        delivery = Delivery(seller_order_id=parcel.id, shop_id=shop.id, recipient_name="Fixture",
                            recipient_phone="000", address="Fixture", delivery_date=date.today(),
                            time_slot="10:00-11:00", delivery_fee=10000, status="DELIVERED")
        db.add(delivery)
        db.flush()
        db.add(DeliveryJob(delivery_id=delivery.id, status="DELIVERED", delivered_at=finance.utc_now()))
        bank = SellerBankAccount(seller_id=seller.id, bank_code="FIXTURE", last_four="0000",
                                 encrypted_details=b"fixture-placeholder", verified_at=finance.utc_now(),
                                 verified_by=admin.id)
        db.add(bank)
        db.flush()
        seller_id, bank_id, parcel_id, admin_id, reviewer_id = seller.id, bank.id, parcel.id, admin.id, reviewer.id

    def reconcile(db):
        row = finance.reconcile_parcel(db, parcel_id, admin_id, "PLATFORM", f"fixture-{suffix}", Decimal(10000), Decimal(100000))
        return row.ledger_id

    first, second = race(reconcile, [(), ()])
    assert first == second and first is not None

    def withdraw(db, key):
        return finance.request_withdrawal(db, db.get(Seller, seller_id), bank_id, Decimal(60000), key).id

    results = race(withdraw, [("fixture-withdraw-one",), ("fixture-withdraw-two",)])
    assert results.count(409) == 1
    withdrawal_id = next(item for item in results if isinstance(item, str))

    def review(db, actor, status):
        terms = SimpleNamespace(status=status, reason="BANK_REJECTED" if status == "FAILED" else None,
                                evidence_ref=f"failure-{suffix}" if status == "FAILED" else None,
                                amount=None, beneficiary_last_four=None)
        return finance.review_withdrawal(db, withdrawal_id, actor, terms).status

    with SessionLocal.begin() as db:
        assert review(db, admin_id, "APPROVED") == "APPROVED"
        assert review(db, admin_id, "PROCESSING") == "PROCESSING"
    assert race(review, [(reviewer_id, "FAILED"), (reviewer_id, "FAILED")]) == ["FAILED", "FAILED"]

    with SessionLocal() as db:
        summary = finance.seller_summary(db, db.get(Seller, seller_id))
        assert Decimal(summary["available"]) == 85000
        assert Decimal(summary["reserved"]) == Decimal(summary["withdrawn"]) == Decimal(summary["reconciliation_difference"]) == 0
        movements = db.scalars(select(WalletTransaction.tx_type).where(
            WalletTransaction.wallet_id == db.get(WalletTransaction, first).wallet_id,
            WalletTransaction.tx_type.in_(finance.SELLER_MOVEMENTS)).order_by(WalletTransaction.id)).all()
        assert movements == [finance.CREDIT, finance.HOLD, finance.RELEASE]


def financial_migration(schema, direction, *, expected_error=None):
    sql = (MIGRATIONS / f"20261125_financial_reconciliation.{direction}.sql").read_text(encoding="utf-8")
    psql(f"SET search_path TO {schema};\n{sql}", expected_error=expected_error)


def test_refund_case_races_with_withdrawal_and_keeps_debt_separate(monkeypatch):
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        seller_user = User(email=f"seller-{suffix}@example.com", full_name="Seller", role="SELLER", password_hash="unused")
        customer = User(email=f"customer-{suffix}@example.com", full_name="Customer", role="CUSTOMER", password_hash="unused")
        admin = User(email=f"admin-{suffix}@example.com", full_name="Admin", role="ADMIN", password_hash="unused")
        reviewer = User(email=f"reviewer-{suffix}@example.com", full_name="Reviewer", role="ADMIN", password_hash="unused")
        seller = Seller(user=seller_user, business_name="Refund race")
        shop = Shop(seller=seller, name="Refund race")
        db.add_all([shop, customer, admin, reviewer])
        db.flush()
        order = Order(customer_id=customer.id, total_amount=100000, subtotal=90000, delivery_fee=10000,
            shipping_address="Fixture", recipient_name="Fixture", recipient_phone="000",
            requested_delivery_date=date.today(), status="DELIVERED", payment_status="PAID")
        db.add(order); db.flush()
        payment = Payment(order_id=order.id, method="WALLET", amount=100000, status="PAID",
                          paid_at=finance.utc_now(), transaction_code=f"fixture-{suffix}")
        parcel = SellerOrder(order_id=order.id, shop_id=shop.id, seller_id=seller.id, subtotal=90000,
                             commission_amount=5000, seller_payout=85000, status="DELIVERED")
        db.add_all([payment, parcel]); db.flush()
        delivery = Delivery(seller_order_id=parcel.id, shop_id=shop.id, recipient_name="Fixture",
            recipient_phone="000", address="Fixture", delivery_date=date.today(), time_slot="10:00-11:00",
            delivery_fee=10000, status="DELIVERED")
        buyer_wallet = Wallet(user_id=customer.id, balance=0)
        db.add_all([delivery, buyer_wallet]); db.flush()
        job = DeliveryJob(delivery_id=delivery.id, status="DELIVERED", delivered_at=finance.utc_now())
        bank = SellerBankAccount(seller_id=seller.id, bank_code="FIXTURE", last_four="0000",
                                 encrypted_details=b"fixture-placeholder", verified_at=finance.utc_now(), verified_by=admin.id)
        db.add_all([job, bank]); db.flush()
        db.add(WalletTransaction(wallet_id=buyer_wallet.id, amount=100000, balance_after=0, tx_type="PAYMENT",
                                 reference_id=str(order.id), status="COMPLETED"))
        ids = seller.id, bank.id, parcel.id, order.id, customer.id, seller_user.id, admin.id, reviewer.id

    seller_id, bank_id, parcel_id, order_id, customer_id, seller_user_id, admin_id, reviewer_id = ids
    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {admin_id, reviewer_id})
    with SessionLocal.begin() as db:
        finance.reconcile_parcel(db, parcel_id, admin_id, "PLATFORM", f"settlement-{suffix}",
                                 Decimal(10000), Decimal(100000))

    def submit(db):
        return reconciliation.submit_case(db, parcel_id, "REFUND", admin_id, f"refund-{suffix}",
            "CUSTOMER_RETURN", f"return-{suffix}", {"goods":"50000", "freight":"0", "seller_share":"40000",
            "channel":"WALLET", "funded_by":"PLATFORM"}).id

    def withdraw(db):
        return finance.request_withdrawal(db, db.get(Seller, seller_id), bank_id, Decimal(60000),
                                          f"withdraw-{suffix}").id

    def intake_or_withdraw(db, operation):
        return submit(db) if operation == "refund" else withdraw(db)

    outcomes = race(intake_or_withdraw, [("refund",), ("withdraw",)])
    assert len(outcomes) == 2 and all(isinstance(item, str) for item in outcomes)
    with SessionLocal() as db:
        case_id = db.scalar(select(reconciliation.FinancialCase.id).where(
            reconciliation.FinancialCase.parcel_id == parcel_id,
            reconciliation.FinancialCase.kind == "REFUND"))
        withdrawal_id = db.scalar(select(finance.SellerWithdrawal.id).where(
            finance.SellerWithdrawal.wallet_id == db.scalar(select(Wallet.id).where(Wallet.user_id == seller_user_id))))
        assert case_id and withdrawal_id

    with SessionLocal.begin() as db:
        terms = SimpleNamespace(status="APPROVED", reason=None, evidence_ref=None,
                                amount=None, beneficiary_last_four=None)
        try:
            finance.review_withdrawal(db, withdrawal_id, admin_id, terms)
        except HTTPException as exc:
            assert exc.status_code == 409
        else:
            raise AssertionError("pending refund must block withdrawal approval")

    with SessionLocal.begin() as db:
        case = reconciliation.submit_case(db, parcel_id, "REFUND", admin_id, f"refund-{suffix}",
            "CUSTOMER_RETURN", f"return-{suffix}", {"goods":"50000", "freight":"0", "seller_share":"40000",
            "channel":"WALLET", "funded_by":"PLATFORM"})
        assert case.id == case_id
        applied = reconciliation.decide_case(db, case_id, reviewer_id, "APPLIED", "EVIDENCE_VERIFIED",
            f"wallet-credit-{suffix}", None, Decimal(50000))
        assert Decimal(applied.outcome["recovered_from_wallet"]) == 25000
        assert Decimal(applied.outcome["refund_debt"]) == 15000

    with SessionLocal.begin() as db:
        terms = SimpleNamespace(status="REJECTED", reason="INELIGIBLE", evidence_ref=None,
                                amount=None, beneficiary_last_four=None)
        assert finance.review_withdrawal(db, withdrawal_id, reviewer_id, terms).status == "REJECTED"

    with SessionLocal() as db:
        assert db.scalar(select(Payment).where(Payment.order_id == order_id)).status == "PARTIALLY_REFUNDED"
        assert reconciliation.seller_obligation(db, seller_id, "REFUND") == Decimal(15000)
        summary = finance.seller_summary(db, db.get(Seller, seller_id))
        assert Decimal(summary["available"]) == 60000
        assert Decimal(summary["reserved"]) == 0 and Decimal(summary["reconciliation_difference"]) == 0
        assert reconciliation.audit_seller_ledger(db, db.get(Seller, seller_id))["verified"]


def test_refund_settlement_rollback_and_duplicate_refund_races(monkeypatch):
    suffix = uuid4().hex
    with SessionLocal.begin() as db:
        seller_user = User(email=f"seller-{suffix}@example.com", full_name="Seller", role="SELLER", password_hash="unused")
        customer = User(email=f"customer-{suffix}@example.com", full_name="Customer", role="CUSTOMER", password_hash="unused")
        maker = User(email=f"maker-{suffix}@example.com", full_name="Maker", role="ADMIN", password_hash="unused")
        reviewer = User(email=f"reviewer-{suffix}@example.com", full_name="Reviewer", role="ADMIN", password_hash="unused")
        seller = Seller(user=seller_user, business_name="Settlement race")
        shop = Shop(seller=seller, name="Settlement race")
        db.add_all([shop, customer, maker, reviewer]); db.flush()
        order = Order(customer_id=customer.id, total_amount=100000, subtotal=90000, delivery_fee=10000,
            shipping_address="Fixture", recipient_name="Fixture", recipient_phone="000",
            requested_delivery_date=date.today(), status="DELIVERED", payment_status="PAID")
        db.add(order); db.flush()
        payment = Payment(order_id=order.id, method="WALLET", amount=100000, status="PAID",
                          paid_at=finance.utc_now(), transaction_code=f"fixture-{suffix}")
        parcel = SellerOrder(order_id=order.id, shop_id=shop.id, seller_id=seller.id, subtotal=90000,
                             commission_amount=5000, seller_payout=85000, status="DELIVERED")
        db.add_all([payment, parcel]); db.flush()
        delivery = Delivery(seller_order_id=parcel.id, shop_id=shop.id, recipient_name="Fixture",
            recipient_phone="000", address="Fixture", delivery_date=date.today(), time_slot="10:00-11:00",
            delivery_fee=10000, status="DELIVERED")
        buyer_wallet = Wallet(user_id=customer.id, balance=0)
        db.add_all([delivery, buyer_wallet]); db.flush()
        db.add(DeliveryJob(delivery_id=delivery.id, status="DELIVERED", delivered_at=finance.utc_now()))
        db.add(WalletTransaction(wallet_id=buyer_wallet.id, amount=100000, balance_after=0, tx_type="PAYMENT",
                                 reference_id=str(order.id), status="COMPLETED"))
        seller_id, parcel_id, order_id, maker_id, reviewer_id = seller.id, parcel.id, order.id, maker.id, reviewer.id

    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "financial_admin_user_ids", {maker_id, reviewer_id})

    # Simulate a failure after the service has flushed the Seller ledger credit
    # but before the endpoint commits the parent settlement transaction.
    with SessionLocal() as db:
        try:
            finance.reconcile_parcel(db, parcel_id, maker_id, "PLATFORM", f"rollback-{suffix}",
                                     Decimal(10000), Decimal(100000))
            raise RuntimeError("fixture crash after settlement ledger flush")
        except RuntimeError:
            db.rollback()
    with SessionLocal() as db:
        assert db.get(finance.SellerSettlement, parcel_id) is None
        assert db.scalar(select(func.count(WalletTransaction.id)).where(
            WalletTransaction.tx_type == finance.CREDIT,
            WalletTransaction.reference_id == str(parcel_id))) == 0

    values = {"goods": "50000", "freight": "0", "seller_share": "40000",
              "channel": "WALLET", "funded_by": "PLATFORM"}

    def settle(db):
        return finance.reconcile_parcel(db, parcel_id, maker_id, "PLATFORM", f"settle-{suffix}",
                                        Decimal(10000), Decimal(100000)).seller_order_id

    def refund(db):
        return reconciliation.submit_case(db, parcel_id, "REFUND", maker_id, f"refund-{suffix}",
            "CUSTOMER_RETURN", f"return-{suffix}", values).id

    def compete(db, action):
        return refund(db) if action == "REFUND" else settle(db)

    raced = race(compete, [("REFUND",), ("SETTLEMENT",)])
    case_id = next(value for value in raced if isinstance(value, str) and value != 409)
    assert sum(value == parcel_id for value in raced) + sum(value == 409 for value in raced) == 1
    with SessionLocal() as db:
        assert db.scalar(select(func.count(finance.SellerSettlement.seller_order_id)).where(
            finance.SellerSettlement.seller_order_id == parcel_id)) in (0, 1)

    with SessionLocal.begin() as db:
        reconciliation.decide_case(db, case_id, reviewer_id, "APPLIED", "EVIDENCE_VERIFIED",
            f"refund-proof-{suffix}", None, Decimal(50000))
    with SessionLocal.begin() as db:
        settled = db.get(finance.SellerSettlement, parcel_id)
        if settled is None:
            finance.reconcile_parcel(db, parcel_id, maker_id, "PLATFORM", f"settle-{suffix}",
                                     Decimal(10000), Decimal(100000))

    with SessionLocal() as db:
        assert db.scalar(select(Payment).where(Payment.order_id == order_id)).status == "PARTIALLY_REFUNDED"
        assert db.scalar(select(func.count(WalletTransaction.id)).where(
            WalletTransaction.tx_type == "REFUND", WalletTransaction.idempotency_key == f"finance-refund:{case_id}")) == 1
        assert db.scalar(select(func.count(WalletTransaction.id)).where(
            WalletTransaction.tx_type == finance.CREDIT,
            WalletTransaction.reference_id == str(parcel_id))) == 1
        seller = db.get(Seller, seller_id)
        assert reconciliation.audit_seller_ledger(db, seller)["verified"]
        assert Decimal(finance.seller_summary(db, seller)["reconciliation_difference"]) == 0

    # Two independently keyed refunds that exceed the remaining order receipt
    # race on the same parent lock; only the first can reserve the remaining cap.
    def reserve(db, key):
        return reconciliation.submit_case(db, parcel_id, "REFUND", maker_id, key,
            "CUSTOMER_RETURN", f"return-{key}", {"goods":"30000", "freight":"0", "seller_share":"10000",
            "channel":"WALLET", "funded_by":"PLATFORM"}).id

    reservations = race(reserve, [(f"refund-a-{suffix}",), (f"refund-b-{suffix}",)])
    assert sum(isinstance(value, str) for value in reservations) == 1 and reservations.count(409) == 1
