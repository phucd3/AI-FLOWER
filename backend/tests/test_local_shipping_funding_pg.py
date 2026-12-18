"""Seller funding, custody and withdrawal invariants on the catalog PostgreSQL fixture."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from decimal import Decimal
from threading import Event

from fastapi import HTTPException
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.seller_finance import WithdrawalReviewIn
from app.config import settings
from app.models import (FinancialCase, Order, Payment, Seller, SellerBankAccount, SellerOrder, SellerSettlement,
                        Wallet, WalletTransaction)
from app.services import financial_reconciliation, local_shipping_funding as funding, seller_finance_service as finance
from test_catalog_verified_sales_search import catalog, sale
from test_marketplace_postgres_migrations import script


UP = "20261219_a_local_shipping_funding_test.up.sql"
DOWN = "20261219_a_local_shipping_funding_test.down.sql"


@pytest.fixture
def wallet_target(catalog, monkeypatch):
    _, sessions, engine = catalog
    if engine.dialect.name != "postgresql":
        pytest.skip("Funding requires the admitted disposable PostgreSQL database")
    monkeypatch.setattr(settings, "mixed_checkout_enabled", True)
    monkeypatch.setattr(settings, "commercial_checkout_enabled", True)
    monkeypatch.setattr(settings, "commercial_demo_read_only", False)
    monkeypatch.setattr(settings, "payment_policy_test_enabled", False)
    monkeypatch.setattr(settings, "commercial_finance_approval_mode", "SINGLE_ADMIN")
    with sessions.begin() as db:
        db.execute(text("""
            DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='flower_commercial_api') THEN
                CREATE ROLE flower_commercial_api NOLOGIN;
            END IF; END $$;
            CREATE TABLE public.commercial_provenance(data_mode text NOT NULL);
            INSERT INTO public.commercial_provenance VALUES ('TEST');
            CREATE TABLE public.local_shipping_voucher_allocations(
                parcel_id integer PRIMARY KEY, order_id integer UNIQUE NOT NULL,
                shop_id integer NOT NULL, snapshot jsonb NOT NULL
            );
            CREATE TABLE public.local_shipping_voucher_releases(order_id integer PRIMARY KEY);
        """))
        script(db, UP)
    try:
        yield sessions
    finally:
        with sessions.begin() as db:
            db.execute(text("""
                DROP TRIGGER local_shipping_funding_match_wallet_entry ON public.wallet_transactions;
                DROP TABLE public.local_shipping_funding_events, public.local_shipping_voucher_releases,
                           public.local_shipping_voucher_allocations, public.commercial_provenance;
                DROP FUNCTION public.post_local_shipping_funding_event(), public.reject_local_shipping_funding_write(),
                    public.require_local_shipping_funding_event();
            """))


def proceeds(db, amount):
    _, _, [(_, _, _, settlement)] = sale(db)
    wallet = finance.locked_wallet(db, 3)
    settlement.credit = Decimal(amount)
    settlement.ledger_id = finance.movement(
        db, wallet, finance.CREDIT, settlement.seller_order_id, Decimal(amount),
        finance.available(db, wallet.id) + Decimal(amount)
    ).id
    return wallet


def checkout_parcel(db, sponsored=30000):
    order = Order(customer_id=2, total_amount=500000, subtotal=500000, status="CONFIRMED",
                  payment_status="PENDING", shipping_address="TEST", recipient_name="Khách Thử",
                  recipient_phone="0900000000", requested_delivery_date=date.today())
    db.add(order)
    db.flush()
    parcel = SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=500000,
                         seller_payout=500000, commission_amount=0, status="CONFIRMED")
    db.add(Payment(order_id=order.id, method="COD", status="PENDING", amount=500000))
    db.add(parcel)
    db.flush()
    db.execute(text("INSERT INTO commercial_order_origin VALUES (:id,'TEST','TEST',1)"), {"id": order.id})
    db.execute(text("""
        INSERT INTO public.local_shipping_voucher_allocations(parcel_id,order_id,shop_id,snapshot)
        VALUES (:parcel,:order,1,jsonb_build_object('seller_funded_vnd',CAST(:amount AS bigint)))
    """), {"parcel": parcel.id, "order": order.id, "amount": sponsored})
    return parcel


def applied_reversal(db, parcel_id, case_id, amount):
    db.add(FinancialCase(id=case_id, parcel_id=parcel_id, kind="REFUND", status="APPLIED",
                         reason_code="TEST", evidence_ref=case_id, request_key=case_id,
                         details={"goods": "0", "freight": "0", "channel": "ORIGINAL"}, submitted_by=1,
                         reviewed_by=1, reviewed_at=datetime.now(), outcome={
                             "local_shipping_seller_reversed_vnd": amount,
                             "recovered_from_wallet": "0", "buyer_ledger_id": None, "amount": "0",
                         }))


def beneficiary(db):
    bank = SellerBankAccount(seller_id=1, bank_code="TEST", last_four="0123",
                             encrypted_details=b"fixture", verified_at=datetime.now(), verified_by=1)
    db.add(bank)
    db.flush()
    return bank


def test_seller_source_and_append_only_reversal_lifecycle(wallet_target):
    with wallet_target.begin() as db:
        wallet = proceeds(db, 80000)
        parcel = checkout_parcel(db)
        original = funding.reserve(db, parcel, 30000)
        assert funding.reserve(db, parcel, 30000) == original
        assert finance.available(db, wallet.id) == 50000
        assert funding.balance_breakdown(db, 3) == (30000, 0)
        applied_reversal(db, parcel.id, "refund-before-settlement", 7000)
        pre = funding.recover(db, parcel.id, "refund-before-settlement", 7000, actor_id=1)
        assert funding.recover(db, parcel.id, "refund-before-settlement", 7000, actor_id=1) == pre
        assert finance.available(db, wallet.id) == 57000
        assert funding.balance_breakdown(db, 3) == (23000, 0)

        parcel.status = "DELIVERED"
        db.add(SellerSettlement(seller_order_id=parcel.id, goods=500000, commission=0,
                                shipping_charge=0, shipping_cost=30000, seller_net=500000,
                                credit=0, custody="DIRECT", evidence_ref="TEST local settlement", reviewed_by=1))
        move = funding.capture(db, parcel.id)
        assert move["amount_vnd"] == 23000
        assert funding.capture(db, parcel.id) == move
        assert funding.balance_breakdown(db, 3) == (0, 23000)
        withdrawal = finance.request_withdrawal(db, db.get(Seller, 1), beneficiary(db).id,
                                               Decimal(57000), "test-seller-funding-withdrawal")
        finance.review_withdrawal(db, withdrawal.id, 1, WithdrawalReviewIn(status="APPROVED"))
        finance.review_withdrawal(db, withdrawal.id, 1, WithdrawalReviewIn(status="PROCESSING"))
        finance.review_withdrawal(db, withdrawal.id, 1, WithdrawalReviewIn(
            status="PAID", evidence_ref="TEST-local-payout-evidence", amount=57000, beneficiary_last_four="0123"))
        assert withdrawal.status == "PAID"
        assert finance.available(db, wallet.id) == 0

        applied_reversal(db, parcel.id, "refund-after-settlement", 9000)
        funding.recover(db, parcel.id, "refund-after-settlement", 9000, actor_id=1)
        assert funding.balance_breakdown(db, 3) == (0, 14000)
        assert finance.available(db, wallet.id) == 9000
        with pytest.raises(HTTPException, match="chưa khớp"), db.begin_nested():
            applied_reversal(db, parcel.id, "funding-above-cap", 14001)
            funding.recover(db, parcel.id, "funding-above-cap", 14001, actor_id=1)
        assert finance.available(db, wallet.id) == 9000
        assert financial_reconciliation.audit_seller_ledger(db, db.get(Seller, 1)) == {
            "verified": True, "movement_count": 7, "issues": [],
        }
    with wallet_target() as db:
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text("UPDATE local_shipping_funding_events SET amount_vnd=0"))
        db.rollback()
        with pytest.raises(DBAPIError, match="Preserve local shipping Seller funding"):
            script(db, DOWN)
        db.rollback()


def test_restricted_balance_and_uncollected_cod_cannot_back_sponsorship(wallet_target):
    with wallet_target.begin() as db:
        wallet = finance.locked_wallet(db, 3)
        wallet.balance = Decimal(200000)
        finance.movement(db, wallet, finance.PAYOS_FUNDING, "restricted", Decimal(30000), Decimal(30000))
        bad = checkout_parcel(db)
        with pytest.raises(HTTPException, match="không đủ"), db.begin_nested():
            funding.reserve(db, bad, 30000)
        assert finance.available(db, wallet.id) == 0
        assert db.scalar(text("SELECT count(*) FROM local_shipping_funding_events")) == 0
        assert len(db.scalars(select(WalletTransaction)).all()) == 1


def test_local_funding_write_requires_explicit_test_and_excludes_w03(wallet_target, monkeypatch):
    with wallet_target.begin() as db:
        proceeds(db, 80000)
        parcel = checkout_parcel(db)
        assert funding.available(db)
        monkeypatch.setattr(settings, "financial_ledger_w03_test_enabled", True)
        with pytest.raises(HTTPException, match="chưa có|Chưa có"):
            funding.reserve(db, parcel, 30000)
        monkeypatch.setattr(settings, "financial_ledger_w03_test_enabled", False)
        monkeypatch.setattr(settings, "commercial_data_mode", "LIVE")
        with pytest.raises(HTTPException, match="chưa có|Chưa có"):
            funding.reserve(db, parcel, 30000)
        monkeypatch.setattr(settings, "commercial_data_mode", "TEST")
        db.execute(text("UPDATE commercial_provenance SET data_mode='LIVE'"))
        with pytest.raises(HTTPException, match="chưa có|Chưa có"):
            funding.reserve(db, parcel, 30000)
        assert db.scalar(text("SELECT count(*) FROM local_shipping_funding_events")) == 0


@pytest.mark.parametrize("withdrawal_first", [False, True])
def test_checkout_and_withdrawal_serialize_available_seller_revenue(wallet_target, withdrawal_first, monkeypatch):
    with wallet_target.begin() as db:
        proceeds(db, 80000)
        parcel = checkout_parcel(db, sponsored=40000)
        parcel_id, bank_id = parcel.id, beneficiary(db).id

    def checkout(db):
        return funding.reserve(db, db.get(SellerOrder, parcel_id), 40000)

    def withdrawal(db):
        return finance.request_withdrawal(db, db.get(Seller, 1), bank_id, Decimal(50000), "test-withdrawal")

    holding, competing = (withdrawal, checkout) if withdrawal_first else (checkout, withdrawal)
    started = Event()

    def contender():
        with wallet_target() as db:
            started.set()
            with pytest.raises(HTTPException, match="không đủ"):
                competing(db)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with wallet_target.begin() as db:
            holding(db)
            pending = pool.submit(contender)
            assert started.wait(timeout=10)
            assert not pending.done()
        pending.result(timeout=10)

    with wallet_target.begin() as db:
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == 3))
        assert finance.available(db, wallet.id) == (30000 if withdrawal_first else 40000)
        if not withdrawal_first:
            parcel = db.get(SellerOrder, parcel_id)
            parcel.status = "CANCELLED"
            db.execute(text("INSERT INTO local_shipping_voucher_releases VALUES (:id)"), {"id": parcel.order_id})
            monkeypatch.setattr(settings, "mixed_checkout_enabled", False)
            assert not funding.available(db)
            original = funding.release(db, parcel.id)
            assert funding.release(db, parcel.id) == original
            assert finance.available(db, wallet.id) == 80000
            assert financial_reconciliation.audit_seller_ledger(db, db.get(Seller, 1))["verified"]


def test_checkout_waits_for_concurrent_reconciled_credit(wallet_target):
    with wallet_target.begin() as db:
        proceeds(db, 30000)
        parcel_id = checkout_parcel(db, sponsored=40000).id
    with wallet_target() as db:
        with pytest.raises(HTTPException, match="không đủ"):
            funding.reserve(db, db.get(SellerOrder, parcel_id), 40000)

    started = Event()

    def reserve_after_settlement():
        with wallet_target.begin() as db:
            parcel = db.get(SellerOrder, parcel_id)
            started.set()
            return funding.reserve(db, parcel, 40000)["amount_vnd"]

    with ThreadPoolExecutor(max_workers=1) as pool:
        with wallet_target.begin() as settlement_db:
            proceeds(settlement_db, 20000)
            buying = pool.submit(reserve_after_settlement)
            assert started.wait(timeout=10)
            assert not buying.done()
        assert buying.result(timeout=10) == 40000

    with wallet_target() as db:
        seller = db.get(Seller, 1)
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == seller.user_id))
        assert finance.available(db, wallet.id) == 10000
        assert funding.balance_breakdown(db, seller.user_id) == (40000, 0)
        assert financial_reconciliation.audit_seller_ledger(db, seller)["verified"]
