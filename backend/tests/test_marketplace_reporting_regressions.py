"""Real reporting queries against synthetic marketplace records."""

from decimal import Decimal

import pytest
from sqlalchemy import delete

from app.api import commercial_mis
from app.config import settings
from app.models import DeliveryEvent, DriverProfile, Order, User
from app.services import driver_wallet, seller_finance_service
from test_catalog_verified_sales_search import catalog, refund, sale


@pytest.mark.parametrize("allocation", [[], None, [{"quantity": 0}], [{"quantity": "1"}]])
def test_freight_only_adjustment_does_not_remove_sold_units(catalog, allocation):
    _, sessions, _ = catalog
    with sessions.begin() as db:
        order, _, [(parcel, _, _, _)] = sale(db)
        refund(db, parcel, details={"goods": "0", "freight": "10000", "unit_allocation": allocation})
        db.flush()
        assert [row["units"] for row in commercial_mis.sold_products(db, Order.id == order.id)] == [2]


def test_driver_custody_counts_only_latest_positive_unreviewed_collection(catalog):
    _, sessions, engine = catalog
    if engine.dialect.name != "postgresql":
        pytest.skip("Driver custody uses the isolated PostgreSQL fixture")
    with sessions.begin() as db:
        db.add(User(id=4, full_name="TEST Driver", email="driver@example.invalid",
                    password_hash="TEST no login", role="DRIVER"))
        db.flush()
        driver = DriverProfile(user_id=4, full_name="TEST Driver", phone="0000000004")
        db.add(driver)
        db.flush()
        _, _, [(parcel, delivery, job, _)] = sale(db)
        job.driver_id = driver.id

        def event(event_type, *, actor, **facts):
            row = DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id,
                                event_type=event_type, actor_user_id=actor,
                                from_status=job.status, to_status=job.status, metadata_json=facts)
            db.add(row)
            db.flush()
            return row

        def report(amount, outcome="COLLECTED"):
            return event("COD_COLLECTION_REPORTED", actor=4, seller_order_id=parcel.id,
                         kind="DRIVER_COLLECTION", outcome=outcome, amount=str(amount))

        def pending():
            return driver_wallet.cod_custody(db, driver.id)["reported_collection_pending_vnd"]

        initial = report(100_000)
        assert pending() == 100_000
        event("COD_COLLECTION_REVIEWED", actor=1, report_event_id=initial.id, approved=False)
        assert pending() is None

        corrected = report(120_000)
        assert pending() == 120_000
        event("COD_COLLECTION_REVIEWED", actor=1, report_event_id=corrected.id, approved=True)
        assert pending() is None

        report(130_000)
        assert pending() == 130_000
        report(0, "NOT_COLLECTED")
        assert pending() is None


def test_driver_custody_closes_advance_only_for_its_verified_direct_settlement(catalog, monkeypatch):
    _, sessions, engine = catalog
    if engine.dialect.name != "postgresql":
        pytest.skip("Driver custody uses the isolated PostgreSQL fixture")
    monkeypatch.setattr(settings, "app_env", "test")
    monkeypatch.setattr(settings, "seller_finance_enabled", True)
    monkeypatch.setattr(settings, "financial_reconciliation_enabled", True)
    with sessions.begin() as db:
        driver = DriverProfile(user_id=4, full_name="TEST Driver", phone="0000000004")
        db.add(User(id=4, full_name="TEST Driver", email="driver@example.invalid",
                    password_hash="TEST no login", role="DRIVER"))
        db.flush()
        db.add(driver)
        db.flush()

        def record(delivery, job, event_type, actor, **facts):
            row = DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id,
                                event_type=event_type, actor_user_id=actor,
                                to_status=job.status, metadata_json=facts)
            db.add(row)
            db.flush()
            return row

        _, _, [(parcel, delivery, job, settlement)] = sale(db, origin=False)
        _, _, [(other_parcel, other_delivery, other_job, other_settlement)] = sale(db, origin=False)
        job.driver_id = other_job.driver_id = driver.id
        db.delete(settlement)
        db.delete(other_settlement)
        db.execute(delete(DeliveryEvent).where(DeliveryEvent.delivery_job_id.in_([job.id, other_job.id]),
                  DeliveryEvent.event_type.in_(("COD_COLLECTION_REPORTED", "COD_COLLECTION_REVIEWED"))))
        for current, route, work in [(parcel, delivery, job), (other_parcel, other_delivery, other_job)]:
            advance = record(route, work, "COD_DRIVER_ADVANCE", 4, outcome="COLLECTED", amount=str(current.subtotal))
            record(route, work, "COD_COLLECTION_REVIEWED", 1, approved=True, report_event_id=advance.id)

        def reported_advance():
            return driver_wallet.cod_custody(db, driver.id)["reported_advance_vnd"]

        assert reported_advance() == parcel.subtotal + other_parcel.subtotal
        for current, route, work in [(parcel, delivery, job), (other_parcel, other_delivery, other_job)]:
            collected = record(route, work, "COD_COLLECTION_REPORTED", 4, kind="DRIVER_COLLECTION",
                               outcome="COLLECTED", amount=str(current.subtotal + route.delivery_fee),
                               seller_order_id=current.id)
            assert reported_advance() == parcel.subtotal + other_parcel.subtotal
            record(route, work, "COD_COLLECTION_REVIEWED", 1, approved=True, report_event_id=collected.id)
            receipt = record(route, work, "COD_SELLER_ADVANCE_RECEIPT", 3, outcome="COLLECTED", amount=str(current.subtotal))
            record(route, work, "COD_COLLECTION_REVIEWED", 1, approved=True, report_event_id=receipt.id)
        assert reported_advance() == parcel.subtotal + other_parcel.subtotal
        seller_finance_service.reconcile_parcel(
            db, parcel.id, 1, "DIRECT", "TEST custody direct", Decimal(delivery.delivery_fee),
            Decimal(parcel.subtotal + delivery.delivery_fee),
        )
        assert reported_advance() == other_parcel.subtotal
