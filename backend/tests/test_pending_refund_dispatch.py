"""Pending unfulfilled refund must stop dispatch before any side effect.

All fixtures are synthetic; never operates on historical LIVE parcels.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi import HTTPException
from sqlalchemy import event, func, select

from app.api import routes
from app.config import settings
from app.models import DeliveryEvent, DeliveryJob, DispatchRouteClaim, DriverProfile, FinancialCase, User
from app.services import dispatch_cutoff, driver_service
from test_dispatch_cutoff import NOW, cutoff_clock, pg_template, seed_order, sessions  # noqa: F401


def pending_case(db, job):
    case = FinancialCase(id='synthetic-unfulfilled-refund', parcel_id=job.delivery.seller_order_id,
                         kind='REFUND', status='PENDING', request_key='synthetic-dispatch-hold',
                         submitted_by=4, reason_code='CANNOT_DELIVER', evidence_ref='SYNTHETIC-TEST-ONLY',
                         details={'amount': '100', 'cancel_unfulfilled': True})
    db.add(case)
    db.commit()
    return case


@pytest.fixture(autouse=True)
def financial_controls(monkeypatch):
    monkeypatch.setattr(settings, 'seller_finance_enabled', True)
    monkeypatch.setattr(settings, 'financial_reconciliation_enabled', True)


@pytest.mark.parametrize('entry', ['service', 'driver-route', 'admin-route'])
def test_pending_refund_cannot_accept_or_progress(sessions, entry):
    with sessions() as db:
        _, (job_id,) = seed_order(db, 'PAYOS', offers=True, minutes=120)
        job = db.get(DeliveryJob, job_id)
        pending_case(db, job)
        initial = (job.status, job.accepted_at, job.delivery.status,
                   db.scalar(select(func.count()).select_from(DeliveryEvent)))
        error_type = driver_service.DriverWorkflowError if entry == 'service' else HTTPException
        with pytest.raises(error_type) as rejected:
            if entry == 'service':
                driver_service.accept_job(db, job, db.get(DriverProfile, 1), 3)
            elif entry == 'driver-route':
                routes.driver_accept_job(job_id, db.get(User, 3), db)
            else:
                routes.admin_update_job_status(job_id, routes.AdminJobStatusIn(
                    status='DRIVER_ACCEPTED', reason='Synthetic negative test'), db.get(User, 4), db)
        assert rejected.value.status_code == 409
        db.rollback()
        job = db.get(DeliveryJob, job_id)
        assert initial == (job.status, job.accepted_at, job.delivery.status,
                           db.scalar(select(func.count()).select_from(DeliveryEvent)))
        assert db.get(FinancialCase, 'synthetic-unfulfilled-refund').status == 'PENDING'


def test_pending_refund_skips_route_preparation(sessions, monkeypatch):
    with sessions() as db:
        _, (job_id,) = seed_order(db, 'PAYOS', minutes=120)
        job = db.get(DeliveryJob, job_id)
        pending_case(db, job)
        def forbidden(*args, **kwargs):
            raise AssertionError('Routing phase entered despite pending unfulfilled refund')
        monkeypatch.setattr(driver_service, '_live_dispatch_inputs', forbidden)
        assert driver_service.prepare_live_dispatch(db, job, db.get(DriverProfile, 1), None) is None


def test_pending_refund_worker_does_not_create_claim_or_starve_eligible_job(sessions):
    with sessions() as db:
        _, (blocked_id,) = seed_order(db, 'PAYOS', minutes=120)
        pending_case(db, db.get(DeliveryJob, blocked_id))
        _, (eligible_id,) = seed_order(db, 'COD', minutes=120)
        # Deliberately no available Driver: claim selection is tested, no map request.
        db.get(DriverProfile, 1).status = 'OFFLINE'
        db.commit()
        assert driver_service.process_live_dispatch(db, None) is None
        assert db.get(DispatchRouteClaim, blocked_id) is None
        assert db.get(DispatchRouteClaim, eligible_id) is not None
        assert db.get(DeliveryJob, blocked_id).status == 'SEARCHING_DRIVER'


@pytest.mark.parametrize('status', ['APPLIED', 'REJECTED'])
def test_resolved_case_does_not_create_a_permanent_acceptance_block(sessions, status):
    with sessions() as db:
        _, (job_id,) = seed_order(db, 'PAYOS', offers=True, minutes=120)
        job = db.get(DeliveryJob, job_id)
        case = pending_case(db, job)
        case.status = status
        db.commit()
        driver_service.accept_job(db, job, db.get(DriverProfile, 1), 3)
        db.commit()
        assert job.status == 'DRIVER_TO_SHOP'


def test_accept_waits_for_parent_locked_refund_and_rechecks(sessions):
    if sessions.kw['bind'].dialect.name != 'postgresql':
        pytest.skip('parent-lock race requires the guarded PostgreSQL fixture')
    with sessions() as db:
        _, (job_id,) = seed_order(db, 'PAYOS', offers=True, minutes=120)
    waiting = Event()

    def accept():
        with sessions() as db:
            def before_execute(context):
                sql = str(context.statement).upper()
                if 'ORDERS' in sql and 'FOR UPDATE' in sql:
                    waiting.set()
            event.listen(db, 'do_orm_execute', before_execute)
            try:
                routes.driver_accept_job(job_id, db.get(User, 3), db)
            except HTTPException as error:
                db.rollback()
                return error.status_code
            return 200

    with sessions() as coordinator, ThreadPoolExecutor(max_workers=1) as pool:
        dispatch_cutoff.lock_order_for_job(coordinator, job_id)
        job = coordinator.get(DeliveryJob, job_id)
        coordinator.add(FinancialCase(
            id='synthetic-concurrent-hold', parcel_id=job.delivery.seller_order_id,
            kind='REFUND', status='PENDING', request_key='synthetic-concurrent-hold',
            submitted_by=4, reason_code='CANNOT_DELIVER', evidence_ref='SYNTHETIC-TEST-ONLY',
            details={'amount': '100', 'cancel_unfulfilled': True}))
        coordinator.flush()
        future = pool.submit(accept)
        try:
            assert waiting.wait(10), 'Acceptance did not reach the parent lock'
            assert not future.done(), 'Acceptance bypassed the held parent lock'
        finally:
            # Always release the row before executor shutdown, including assertion failure.
            coordinator.commit()
        assert future.result(timeout=15) == 409
    with sessions() as db:
        job = db.get(DeliveryJob, job_id)
        assert job.status == 'DRIVER_ASSIGNED' and job.accepted_at is None
        assert not db.scalar(select(DeliveryEvent.id).where(
            DeliveryEvent.delivery_job_id == job_id,
            DeliveryEvent.event_type == 'DRIVER_ACCEPTED'))


@pytest.mark.parametrize('entry', ['reject', 'admin-release', 'timeout'])
def test_pending_refund_can_release_offer_without_redispatch(sessions, entry):
    with sessions() as db:
        _, (job_id,) = seed_order(db, 'PAYOS', offers=True, minutes=120)
        job = db.get(DeliveryJob, job_id)
        pending_case(db, job)
        if entry == 'reject':
            assert driver_service.reject_job(db, job, db.get(DriverProfile, 1), 3) is None
            db.commit()
        elif entry == 'admin-release':
            routes.admin_release_driver(job_id, routes.AdminFailedReturnRefundIn(
                reason='Release held synthetic offer'), db.get(User, 4), db)
        else:
            from datetime import timedelta
            job.assigned_at = NOW - timedelta(hours=1)
            db.commit()
            _, (other_id,) = seed_order(db, 'COD', offers=True, minutes=120)
            other = db.get(DeliveryJob, other_id)
            other.assigned_at = NOW - timedelta(hours=1)
            db.commit()
            assert driver_service.reassign_timed_out_jobs(db) == 0
            db.commit()
            assert db.get(DeliveryJob, other_id).driver_id is None
        db.refresh(job)
        assert job.driver_id is None and job.status == 'SEARCHING_DRIVER'
        assert db.get(DispatchRouteClaim, job_id) is None
        assert db.get(FinancialCase, 'synthetic-unfulfilled-refund').status == 'PENDING'


def test_anomalous_held_picked_up_job_can_return_safely(sessions, monkeypatch):
    with sessions() as db:
        _, (job_id,) = seed_order(db, 'PAYOS', offers=True, minutes=120)
        job = db.get(DeliveryJob, job_id)
        job.status = 'ARRIVED_AT_CUSTOMER'
        pending_case(db, job)
        # Isolate the state-machine safety rule. Evidence validation itself is
        # covered by the existing real-photo handoff tests, not this mock.
        monkeypatch.setattr(driver_service, 'count_job_photos', lambda *_: 1)
        driver_service.report_failed_delivery(db, job, db.get(DriverProfile, 1), 3,
                                              'RECIPIENT_UNAVAILABLE', 'NO_ANSWER')
        assert job.status == 'RETURN_PENDING'
        driver_service.complete_failed_return(db, job, db.get(DriverProfile, 1), 3)
        db.commit()
        assert job.status == 'FAILED'
        assert db.get(FinancialCase, 'synthetic-unfulfilled-refund').status == 'PENDING'


def test_pending_refund_never_begins_a_new_search(sessions):
    with sessions() as db:
        _, (job_id,) = seed_order(db, 'PAYOS', minutes=120)
        job = db.get(DeliveryJob, job_id)
        job.status = 'CREATED'
        pending_case(db, job)
        assert driver_service.begin_driver_search(db, job, 4) is None
        db.commit()
        assert job.status == 'CREATED'
