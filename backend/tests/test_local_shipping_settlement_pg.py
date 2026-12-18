"""Isolated PostgreSQL checks for posted local COD freight and replay."""

from csv import DictReader
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError

from app import commercial_cod
from app.api.commercial_mis import _finance_csv, _finance_rows
from app.api.routes import ShippingVoucherHoldIn, ShippingVoucherIssueIn, admin_cod_collection_reports
from app.api.seller_finance import settlement_candidates
from app.config import settings
from app.models import DeliveryEvent, DriverEarning, DriverProfile, SellerSettlement, User, WalletTransaction
from app.services import cod_failed_advance, cod_service as cod, driver_wallet, local_shipping_remittance as remit
from app.services import local_shipping_vouchers, seller_finance_service
from app.services import shipping_voucher_orders, shipping_voucher_preview
from test_catalog_verified_sales_search import catalog, refund, sale
from test_external_claims import claims
from test_external_checkout import checkout
from test_external_finance import carrier_finance
from test_external_lifecycle import lifecycle
from test_external_refund_postgres import funded_checkout
from test_external_shipping_tariffs import freight
from test_external_stock_issue import stock
from test_marketplace_postgres_migrations import script
from test_mixed_voucher_reservations_pg import mixed_voucher_target, shipping_order_target, shipping_voucher_target


MIGRATIONS = (
    "20261219_a_local_shipping_funding_test",
    "20261219_b_local_shipping_vouchers_test",
    "20261219_d_local_shipping_settlement_test",
)


@pytest.mark.parametrize(("net", "income", "remittance", "support"), [
    (0, 7_202, 0, 7_202), (8_903, 7_202, 1_701, 0), (7_202, 7_202, 0, 0),
    (7_201, 7_202, 0, 1), (7_203, 7_202, 1, 0),
])
def test_local_cod_cash_split_conserves_freight(net, income, remittance, support):
    assert remit._cash_split(net, income) == (remittance, support)
    assert net + support == income + remittance


def test_failed_local_cod_advance_is_closed_by_exact_verified_return():
    def event(event_id, kind, actor_id, **fields):
        return SimpleNamespace(id=event_id, event_type=kind, actor_user_id=actor_id, metadata_json=fields)

    job = SimpleNamespace(driver=SimpleNamespace(user_id=4))
    advance = event(1, cod.DRIVER_ADVANCE, 4, outcome="COLLECTED", amount="1000")
    paid = event(2, cod.RETURN_PAID, 3, amount="1000")
    insufficient = event(3, cod.RETURN_RECEIVED, 4, amount="999", seller_return_event_id=2)
    unrelated = event(4, cod.RETURN_RECEIVED, 9, amount="1000", seller_return_event_id=2)
    received = event(5, cod.RETURN_RECEIVED, 4, amount="1000", seller_return_event_id=2)
    assert not remit._failed_advance_returned(job, [advance, paid, insufficient, unrelated])
    assert remit._failed_advance_returned(job, [advance, paid, received])
    new_advance = event(6, cod.DRIVER_ADVANCE, 4, outcome="COLLECTED", amount="1000")
    assert not remit._failed_advance_returned(job, [advance, paid, received, new_advance])


def _order_and_proofs(db, discount):
    admin, seller = db.get(User, 1), db.get(User, 3)
    now = datetime.now(timezone.utc)
    offer = ShippingVoucherIssueIn(
        code="LOCAL-COD-TEST", funding_source="PLATFORM_FUNDED", fulfillment=["INTERNAL"],
        starts_at=now - timedelta(minutes=10), ends_at=now + timedelta(hours=1),
        fixed_vnd=discount, usage_limit=1, per_customer_limit=1, budget_vnd=discount,
    )
    shipping_voucher_orders.issue(db, admin, offer, expected_source="PLATFORM_FUNDED")
    order, payment, [(parcel, delivery, job, legacy_settlement)] = sale(db, lines=((1, 1, 1),))
    order.created_at = db.scalar(text("SELECT timezone('UTC', clock_timestamp())"))
    db.delete(legacy_settlement)
    db.execute(delete(DeliveryEvent).where(DeliveryEvent.delivery_job_id == job.id))
    driver_user = User(id=4, full_name="Fixture Driver", email="local-cod-driver@example.invalid",
                       password_hash="synthetic-identity", role="DRIVER")
    db.add(driver_user)
    db.flush()
    driver = DriverProfile(user_id=driver_user.id, full_name="Fixture Driver", phone="0900000004")
    db.add(driver)
    db.flush()
    job.driver_id = driver.id
    net = 9_003 - discount
    order.delivery_fee = delivery.delivery_fee = Decimal(net)
    order.delivery_type = delivery.delivery_type = "STANDARD"
    order.total_amount = payment.amount = parcel.subtotal + net
    order.payment_status = payment.status = "PENDING"
    quotation = shipping_voucher_preview.quote_proof(
        db, order.customer_id, parcel.shop_id, "INTERNAL", "Hà Nội", [110], delivery.delivery_date,
        Decimal(parcel.subtotal), Decimal(9_003), now + timedelta(minutes=10),
    )
    hold = ShippingVoucherHoldIn(hold_id=uuid4(), voucher_code=offer.code, proofs=[quotation],
                                 expected_discounts_vnd={"1:INTERNAL": discount})
    shipping_voucher_preview.create_hold(db, order.customer_id, hold, verify_cart=lambda _: None)
    snapshot = local_shipping_vouchers.allocation(
        db, hold_id=hold.hold_id, customer_id=order.customer_id, shop_id=parcel.shop_id,
        lines=[SimpleNamespace(id=110)], gross_goods=parcel.subtotal, gross_fee=Decimal(9_003),
        city="Hà Nội", service_date=delivery.delivery_date, lock=True,
    )
    db.flush()
    local_shipping_vouchers.attach(db, snapshot, order, parcel)
    db.execute(text("SET CONSTRAINTS local_shipping_voucher_order_facts IMMEDIATE"))
    db.add(DriverEarning(delivery_job_id=job.id, driver_id=driver.id, delivery_fee=9003,
                         driver_amount=7202, platform_amount=1801, status="PENDING"))
    order.payment_status = payment.status = "PAID"
    for event_type, actor, amount in (
        ("COD_DRIVER_ADVANCE", driver_user, parcel.subtotal),
        ("COD_SELLER_ADVANCE_RECEIPT", seller, parcel.subtotal),
        ("COD_COLLECTION_REPORTED", driver_user, payment.amount),
    ):
        event = DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type=event_type,
                              actor_user_id=actor.id, to_status="DELIVERED", metadata_json={
                                  "kind": "DRIVER_COLLECTION" if event_type == "COD_COLLECTION_REPORTED" else event_type,
                                  "amount": str(amount), "outcome": "COLLECTED", "seller_order_id": parcel.id,
                              })
        db.add(event)
        db.flush()
        db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type="COD_COLLECTION_REVIEWED",
                             actor_user_id=admin.id, to_status="DELIVERED",
                             metadata_json={"report_event_id": event.id, "approved": True}))
    db.flush()
    db.expire(job, ["driver", "events"])
    return order, parcel, job, admin, driver_user


@pytest.mark.parametrize(("discount", "remittance", "support"), [(9_003, 0, 7_202), (100, 1_701, 0)])
def test_local_cod_accounting_requires_verified_transfer_and_posts_once(
        shipping_order_target, monkeypatch, discount, remittance, support):
    _, sessions, *_ = shipping_order_target
    monkeypatch.setattr(settings, "financial_admin_user_ids", {1})
    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(settings, "driver_earning_rate", Decimal("0.8"))
    with sessions.begin() as db:
        for migration in MIGRATIONS:
            script(db, migration + ".up.sql")
        assert remit.available(db)
        with db.begin_nested() as test_data:
            script(db, "20261129_driver_wallet.up.sql")
            order, parcel, job, admin, driver = _order_and_proofs(db, discount)
            monkeypatch.setattr(settings, "commercial_checkout_enabled", False)
            assert remit.available(db) and not local_shipping_vouchers.available(db)
            expected = remit.terms(db, job)
            assert expected["remittance_due_vnd"] == remittance
            assert expected["driver_support_due_vnd"] == support
            assert expected["driver_advance_recovered_vnd"] == parcel.subtotal

            def reporting_row():
                today = date.today()
                rows = _finance_rows(db, today - timedelta(days=1), today + timedelta(days=2))
                return next(row for row in rows if row["seller_order_id"] == parcel.id)

            def candidate():
                return next(row for row in settlement_candidates(0, admin, db) if row["seller_order_id"] == parcel.id)

            waiting = reporting_row()
            assert waiting["revenue_stage"] == "RECONCILIATION"
            assert waiting["settlement_blocked_reason"] == candidate()["settlement_blocked_reason"]
            assert candidate()["can_settle"] is False
            assert waiting["settlement_blocked_reason"]
            response = Response(headers={"X-Report-Generated-At": "TEST"})
            exported = _finance_csv([waiting], response, "report.csv", "created")
            exported_row = next(DictReader(exported.body.decode("utf-8-sig").splitlines()))
            assert exported_row["Lý do chờ quyết toán"] == waiting["settlement_blocked_reason"]
            with db.begin_nested() as subsequent:
                db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=job.id,
                                     event_type="DELIVERY_RETRY_STARTED", actor_user_id=admin.id,
                                     to_status="SCHEDULED", metadata_json={}))
                db.flush()
                db.expire(job, ["events"])
                assert remit.terms(db, job)["customer_cash_verified_vnd"] is None
                subsequent.rollback()
            db.expire(job, ["events"])
            with pytest.raises(HTTPException, match="trước khi quyết toán"):
                remit.ready_to_settle(db, job)
            if remittance:
                report = remit.report(db, job, driver, amount=remittance, evidence_ref="test-first")
                assert remit.report(db, job, driver, amount=remittance, evidence_ref="test-first") == report
                with pytest.raises(HTTPException, match="đã xác minh"):
                    remit.review(db, job, admin, amount=remittance - 1, approved=True, report_id=report,
                                 reason="Verify transfer", evidence_ref=None)
                remit.review(db, job, admin, amount=remittance, approved=False, report_id=report,
                             reason="Receipt unclear", evidence_ref=None)
                report = remit.report(db, job, driver, amount=remittance, evidence_ref="test-corrected")
                receipt = dict(amount=remittance, approved=True, report_id=report, evidence_ref=None)
            else:
                receipt = dict(amount=support, approved=True, report_id=None, evidence_ref="test-support")
            result = remit.review(db, job, admin, **receipt, reason="Verified sandbox transfer")
            assert remit.review(db, job, admin, **receipt, reason="Verified sandbox transfer") == result
            assert reporting_row()["revenue_stage"] == "ELIGIBLE"
            assert candidate()["can_settle"] is True
            def collection_report():
                return next(row for row in admin_cod_collection_reports(admin, db)
                            if row.get("local_freight") and row["seller_order_id"] == parcel.id)

            assert collection_report()["can_direct_settle"] is True
            with db.begin_nested() as pending_refund:
                refund(db, parcel, status="PENDING", details={"goods": "0", "freight": "0"})
                db.flush()
                assert candidate()["can_settle"] is False
                blocked = collection_report()
                assert blocked["can_direct_settle"] is False
                assert blocked["local_freight"]["settlement_blocked_reason"] == candidate()["settlement_blocked_reason"]
                pending_refund.rollback()
            current_report = collection_report()
            assert current_report["can_direct_settle"] is True
            with monkeypatch.context() as guard:
                guard.setattr(settings, "commercial_checkout_enabled", True)
                guard.setattr(settings, "commercial_cod_checkout_enabled", True)
                guard.setattr(settings, "commercial_operational_guard_enabled", True)
                guard.setattr(settings, "commercial_cod_new_orders_from", datetime.now(timezone.utc) - timedelta(days=1))
                guard.setattr(settings, "commercial_cod_after_order_id", 0)
                assert commercial_cod.order_allowed(db, order.id)
                assert not remit.available(db)
                read_only = next(row for row in admin_cod_collection_reports(admin, db)
                                 if row["report_id"] == current_report["report_id"])
                assert read_only["can_direct_settle"] is False
            if support:
                refund(db, parcel, details={"goods": str(parcel.subtotal), "freight": str(job.delivery.delivery_fee),
                                           "seller_share": str(parcel.subtotal), "channel": "COD", "funded_by": "SELLER"})
                order.payment_status = order.payment.status = "REFUNDED"
                db.flush()
                assert reporting_row()["revenue_stage"] == "ELIGIBLE"
                assert candidate()["can_settle"] is True
            duplicate = "test-corrected" if remittance else "test-support"
            with pytest.raises(HTTPException, match="đã dùng cho đối soát cước"):
                cod_failed_advance.exclude_duplicate_reference(db, duplicate, payout=True)
            with db.begin_nested() as partial_schema:
                db.execute(text("DROP TABLE public.driver_wallet_credits"))
                assert not driver_wallet.schema_exists(db)
                with pytest.raises(HTTPException, match="đã dùng cho đối soát cước"):
                    driver_wallet.reserve_payout_evidence(db, duplicate, driver=False)
                partial_schema.rollback()

            room = discount - support
            assert remit.validate_reversal(db, parcel, {remit.PLATFORM_REVERSED: room}) == {
                remit.PLATFORM_REVERSED: room, remit.SELLER_REVERSED: 0,
            }
            with pytest.raises(HTTPException, match="vượt số tiền"):
                remit.validate_reversal(db, parcel, {remit.PLATFORM_REVERSED: room + 1})
            with pytest.raises(HTTPException, match="vượt số tiền"):
                remit.validate_reversal(db, parcel, {remit.SELLER_REVERSED: 1})
            arguments = (db, parcel.id, admin.id, "DIRECT", "test-local-settlement", Decimal(7_202), order.payment.amount)
            settled = seller_finance_service.reconcile_parcel(*arguments)
            assert seller_finance_service.reconcile_parcel(*arguments).seller_order_id == settled.seller_order_id
            assert reporting_row()["revenue_stage"] == "SETTLED"
            db.execute(text("SET CONSTRAINTS local_shipping_cod_accounting_required IMMEDIATE"))
            assert db.execute(text("""
                SELECT original_freight_vnd,buyer_freight_vnd,driver_income_vnd,remittance_vnd,support_vnd
                FROM public.local_shipping_cod_accounting
            """)).one() == (9_003, 9_003 - discount, 7_202, remittance, support)
            assert db.scalar(select(DriverEarning.status)) == "SETTLED"
            assert not db.scalar(select(WalletTransaction.id))
            assert db.scalar(text("SELECT count(*) FROM public.driver_wallet_credits")) == 0
            with pytest.raises(DBAPIError, match="is immutable"), db.begin_nested():
                db.execute(text("UPDATE public.local_shipping_cod_accounting SET advance_vnd=advance_vnd"))
            with pytest.raises(DBAPIError, match="is immutable"), db.begin_nested():
                db.execute(text("UPDATE public.driver_earnings SET driver_amount=driver_amount+1"))
            with pytest.raises(DBAPIError, match="is immutable"), db.begin_nested():
                db.execute(text("UPDATE public.seller_settlements SET shipping_cost=shipping_cost+1"))
            test_data.rollback()
        for migration in reversed(MIGRATIONS):
            script(db, migration + ".down.sql")
        assert not remit.available(db)
