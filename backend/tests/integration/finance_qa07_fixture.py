"""Commercial TEST only. All payment-provider traffic terminates in the in-process stub."""

import json
import os
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import runpy
from uuid import uuid4
from threading import Barrier
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import func, select, text

from app.api import seller_finance as api
from app.auth import hash_password
from app.commercial_runtime import verify_ledger, verify_provenance
from app.config import settings
from app.database import SessionLocal, engine
from app.models import (DriverEarning, DriverProfile, Seller, SellerBankAccount, SellerFinanceEvent,
                        Shop, User, WalletTransaction)
from app.services import driver_wallet, seller_finance_service as finance
from app.services.wallet_service import get_or_create_wallet, pay_with_wallet


def settle_fixture_revenue(db, seller, driver_id, admin_id, new_job):
    legacy_customer_credit = runpy.run_path(str(Path(__file__).with_name('wallet_history_fixture.py')))['legacy_customer_credit']

    job = new_job(db, driver_id, "DELIVERED")
    parcel = job.delivery.seller_order
    order = parcel.order
    parcel.shop = job.delivery.shop = seller.shops[0]
    parcel.seller_id = seller.id
    amount = Decimal(1000000)
    parcel.subtotal = parcel.seller_payout = order.subtotal = order.total_amount = order.payment.amount = amount
    parcel.commission_amount = job.delivery.delivery_fee = order.delivery_fee = Decimal(0)
    order.status = parcel.status = job.delivery.status = "DELIVERED"
    order.payment_status = order.payment.status = "PAID"
    order.payment.method = "WALLET"
    order.payment.paid_at = job.delivered_at = finance.utc_now()
    order.payment.transaction_code = f"FIXTURE-WALLET-{order.id}"
    legacy_customer_credit(db, order.customer_id, int(amount), f"QA07-funding-{order.id}")
    pay_with_wallet(db, order.customer_id, amount, order.id)
    db.flush()
    settlement = finance.reconcile_parcel(db, parcel.id, admin_id, "PLATFORM",
                                           f"QA07-settlement-{parcel.id}", Decimal(0), amount)
    assert settlement.credit == amount


def run():
    if not settings.commercial_live or settings.commercial_data_mode != "TEST":
        raise RuntimeError("Commercial TEST required")
    verify_provenance(engine, "TEST")
    new_job = runpy.run_path(str(Path(__file__).with_name("driver_qa06_fixture.py")))["new_job"]
    cipher = settings.seller_bank_encryption_key.get_secret_value().encode() or Fernet.generate_key()
    with SessionLocal.begin() as db:
        actor = db.scalar(select(User).where(User.role == "ADMIN").order_by(User.id))
        if not actor:
            actor = User(email="finance-qa07@example.org", role="ADMIN", full_name="Admin TEST", password_hash="fixture")
            db.add(actor)
        seller = Seller(user=User(email="ledger-seller07@example.org", role="SELLER", full_name="Seller TEST",
                                  email_verified_at=finance.utc_now(), password_hash=hash_password(os.environ["FIXTURE_SELLER_PASSWORD"])),
                        business_name="QA07", verification_status="VERIFIED")
        driver = DriverProfile(user=User(email="finance-driver07@example.org", role="DRIVER", full_name="Driver TEST",
                                         email_verified_at=finance.utc_now(), password_hash=hash_password(os.environ["FIXTURE_DRIVER_PASSWORD"])), full_name="Driver TEST", phone="0900123456")
        db.add_all([driver, Shop(seller=seller, name="QA07 Test Shop", city="Hà Nội", address="Fixture")])
        db.flush()
        admin_id, driver_id, seller_id = actor.id, driver.id, seller.id
        details = Fernet(cipher).encrypt(json.dumps(["VCB", "000000004321", "TEST"]).encode())
        bank = SellerBankAccount(seller_id=seller.id, bank_code="VCB", last_four="4321", encrypted_details=details,
                                verified_at=finance.utc_now(), verified_by=actor.id)
        db.add(bank)
        db.flush()
        bank_id = bank.id
        settle_fixture_revenue(db, seller, driver_id, admin_id, new_job)
        job = new_job(db, driver.id, "DELIVERED")
        parcel_id = job.delivery.seller_order_id
        job.delivered_at = finance.utc_now()
        order = job.delivery.seller_order.order
        job.delivery.delivery_fee = order.delivery_fee = 1050000
        order.subtotal = job.delivery.seller_order.subtotal
        order.total_amount = order.payment.amount = order.subtotal + order.delivery_fee
        order.payment_status = order.payment.status = "PAID"
        order.payment.method = "WALLET"
        order.payment.paid_at = job.delivered_at
        order.payment.transaction_code = "WALLET-" + str(order.id)
        buyer = get_or_create_wallet(db, order.customer_id)
        db.add(WalletTransaction(wallet_id=buyer.id, amount=order.total_amount, balance_after=0, status="COMPLETED",
                                 tx_type="PAYMENT", reference_id=str(order.id)))
        earning = DriverEarning(driver_id=driver.id, delivery_job_id=job.id, delivery_fee=1050000,
                                driver_amount=1050000, platform_amount=0)
        db.add(earning)
        db.flush()
        driver_wallet.credit_prepaid_delivery(db, earning.id)
        assert driver_wallet.summary(db, driver_id)["available"] == 1050000
        driver_bank = db.scalar(text("""INSERT INTO public.driver_bank_accounts
            (driver_id, bank_code, last_four, encrypted_details, verified_at, verified_by)
            VALUES (:driver,'VCB','4321',:details,CURRENT_TIMESTAMP,:admin) RETURNING id"""),
            {"driver": driver_id, "details": details, "admin": admin_id})
        payout = driver_wallet.create_withdrawal(db, driver, driver_bank, 50000, "qa07-driver", driver.user_id)
        payout_id = payout.id
        for status in ("APPROVED", "PROCESSING"):
            driver_wallet.review(db, payout_id, actor.id, api.WithdrawalReviewIn(status=status))

    with SessionLocal.begin() as db:
        # 101 independent pending beneficiary records; no withdrawal or ledger effects.
        queue_owner = Seller(user=User(email="qa07-queue@example.org", full_name="Queue TEST", role="SELLER",
                                      password_hash="fixture"), business_name="Queue TEST")
        db.add(queue_owner)
        db.flush()
        db.add_all([SellerBankAccount(seller_id=queue_owner.id, bank_code="VCB", last_four=f"{n:04}",
                                      encrypted_details=Fernet(cipher).encrypt(
                                          json.dumps(["VCB", f"000000{n:04}", "TEST"]).encode())) for n in range(101)])
    with SessionLocal() as db:
        actor = db.get(User, admin_id)
        pages = [api.admin_banks(True, offset, actor, db) for offset in (0, 100)]
        ids = [row["id"] for page in pages for row in page]
        assert len(pages[0]) == 100 and pages[1] and len(set(ids)) == len(ids)

    with SessionLocal() as reader, SessionLocal.begin() as writer:
        old_order, old_parcel = api.reconciliation.lock_parcel(reader, parcel_id)
        cached_payment = old_order.payment
        reader.commit()
        # Hold ORM references after releasing the first transaction lock.
        assert old_order.payment_status == cached_payment.status == "PAID"
        assert old_parcel.status == "DELIVERING"
        new_order, new_parcel = api.reconciliation.lock_parcel(writer, parcel_id)
        new_order.payment_status = new_order.payment.status = "PARTIALLY_REFUNDED"
        new_parcel.status = "DELIVERED"
        writer.commit()
        current_order, current_parcel = api.reconciliation.lock_parcel(reader, parcel_id)
        assert current_order.payment_status == cached_payment.status == "PARTIALLY_REFUNDED"
        assert current_parcel.status == "DELIVERED"

    barrier = Barrier(2)
    def withdraw(_):
        with SessionLocal.begin() as db:
            barrier.wait(timeout=10)
            return finance.request_withdrawal(db, db.get(Seller, seller_id), bank_id, 500000, "qa07-reload").id
    with ThreadPoolExecutor(2) as pool:
        one, two = pool.map(withdraw, range(2))
    assert one == two
    with SessionLocal.begin() as db:
        owner = db.get(Seller, seller_id)
        summary = finance.seller_summary(db, owner)
        assert [Decimal(summary[k]) for k in ("available", "reserved", "withdrawn")] == [500000, 500000, 0]
        assert db.scalar(select(func.count()).select_from(WalletTransaction).where(
            WalletTransaction.tx_type == finance.HOLD, WalletTransaction.reference_id == one)) == 1
        for status in ("APPROVED", "PROCESSING", "PAID", "PAID"):
            proof = dict(evidence_ref="test-seller-qa07", amount=500000, beneficiary_last_four="4321") if status == "PAID" else {}
            finance.review_withdrawal(db, one, admin_id, api.WithdrawalReviewIn(status=status, **proof))
        summary = finance.seller_summary(db, owner)
        assert [Decimal(summary[k]) for k in ("available", "reserved", "withdrawn")] == [500000, 0, 500000]

        assert db.scalar(select(func.count()).select_from(WalletTransaction).where(
            WalletTransaction.tx_type == finance.PAYOUT, WalletTransaction.reference_id == one)) == 1

    with SessionLocal.begin() as db:
        try:
            api.cod_failed_advance.exclude_duplicate_reference(db, "test-seller-qa07")
        except HTTPException as error:
            assert error.status_code == 409
        else:
            raise AssertionError("COD reimbursement accepted an existing withdrawal proof")

    class LostResponse:
        sends = 0

        def create(self, **args):
            assert args["idempotency_key"] == "aiflower-driver-" + payout_id
            self.sends += 1
            raise api.PayOSUnavailable()

        def query(self, key, *, expected):
            assert key == "provider-test-07" and expected["referenceId"] == "AIFDRV" + payout_id
            return {"id": key, "state": "SUCCEEDED", "amount": 50000}

    provider = LostResponse()
    def call(fn, *args):
        with SessionLocal() as db:
            try:
                return fn(payout_id, *args, user=db.get(User, admin_id), db=db)
            except HTTPException as error:
                return error.status_code

    with patch.object(settings, "financial_admin_user_ids", {admin_id}), patch.object(
            settings, "seller_bank_encryption_key", SecretStr(cipher.decode())), patch.object(
            api, "_driver_payout_client", return_value=provider):
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _: call(api.create_driver_payos_payout), range(2)))
        assert sorted(outcomes) == [409, 503] and provider.sends == 1
        with SessionLocal() as db:
            assert driver_wallet.summary(db, driver_id)["reserved"] == 50000
            assert db.scalar(select(func.count()).select_from(SellerFinanceEvent).where(
                SellerFinanceEvent.subject_id == payout_id, SellerFinanceEvent.action == "PAYOS_INTENT")) == 1
        assert call(api.review_driver_withdrawal, api.WithdrawalReviewIn(
            status="FAILED", reason="UNEXECUTED_CONFIRMED", evidence_ref="test-manual")) == 409
        lookup = api.PayoutLookupIn(payout_id="provider-test-07")
        assert call(api.reconcile_driver_payos_payout, lookup)["status"] == "PAID"
        assert call(api.reconcile_driver_payos_payout, lookup) == 409
        with SessionLocal() as db:
            summary = driver_wallet.summary(db, driver_id)
            assert [summary[k] for k in ("available", "reserved", "withdrawn")] == [1000000, 0, 50000]
    with SessionLocal.begin() as db:
        browser_seller = Seller(user=User(email="finance-seller07@example.org", role="SELLER", full_name="Seller TEST",
                                          email_verified_at=finance.utc_now(),
                                          password_hash=hash_password(os.environ["FIXTURE_SELLER_PASSWORD"])),
                                business_name="QA07 Browser", verification_status="VERIFIED")
        db.add(Shop(seller=browser_seller, name="QA07 Browser Shop", city="Hà Nội", address="Fixture"))
        db.flush()
        settle_fixture_revenue(db, browser_seller, driver_id, admin_id, new_job)
    verify_ledger(engine)
    print("PASS QA-07 PostgreSQL: Seller 1000000/0 → 500000/500000 → 500000/0, one hold and payout; Driver lost provider response, one send, manual blocked, one reconciled payment")
