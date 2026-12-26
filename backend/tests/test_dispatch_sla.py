from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services import driver_service
from app.services.driver_service import (_assign_locked_driver, plan_standard_route,
                                         _finalize_delivery, STANDARD_ROUTE_BUFFER_MINUTES, STANDARD_MAX_PARCELS)


class RouteProvider:
    def __init__(self, km=Decimal("5")):
        self.km = Decimal(str(km))
        self.legs = []

    def route_distance_km(self, *coordinates):
        self.legs.append(coordinates)
        return self.km


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class RouteDB:
    def __init__(self, jobs):
        self.jobs = jobs
        self.info = {}

    def scalars(self, _statement):
        return Rows(self.jobs)

    def add(self, row):
        pass


class FinalizeDB:
    def __init__(self, values):
        self.values = iter(values)
        self.rows = []

    def scalar(self, _statement):
        return next(self.values)

    def add(self, row):
        self.rows.append(row)


def parcel(job_id, confirmed_at, status="DRIVER_ASSIGNED"):
    shop = SimpleNamespace(latitude=Decimal("10.0"), longitude=Decimal(str(job_id)))
    order = SimpleNamespace(delivery_type="STANDARD", confirmed_at=confirmed_at, payment=None)
    delivery = SimpleNamespace(shop=shop, recipient_latitude=Decimal("11.0"),
        recipient_longitude=Decimal(str(job_id)), seller_order=SimpleNamespace(order=order),
        delivery_type="STANDARD", status="WAITING_FOR_DRIVER", driver_name=None, driver_phone=None,
        sla_started_at=None, sla_deadline_at=None)
    return SimpleNamespace(id=job_id, delivery_id=job_id, driver_id=4, status=status, delivery=delivery,
                           otp_hash=None, otp_expires_at=None, otp_attempts=0, rejected_driver_ids=[],
                           route_eta_minutes=None, route_eta_at=None)


@pytest.mark.parametrize("count", [1, 2, 3])
def test_standard_full_route_plans_one_two_and_three_parcels(count):
    now = datetime(2026, 11, 21, 8, 0)
    jobs = [parcel(i + 1, now) for i in range(count)]
    driver = SimpleNamespace(id=4, current_lat=Decimal("9.0"), current_lng=Decimal("1.0"))
    provider = RouteProvider()

    etas = plan_standard_route(RouteDB(jobs), driver, jobs[-1], now, provider)

    assert set(etas) == {job.id for job in jobs}
    assert len(provider.legs) == count * 2
    assert all(now + timedelta(minutes=eta + STANDARD_ROUTE_BUFFER_MINUTES) <= job.delivery.sla_deadline_at
               for job in jobs for eta in [etas[job.id]])
    assert count <= STANDARD_MAX_PARCELS
    assert all(job.delivery.sla_started_at == now and job.delivery.sla_deadline_at == now + timedelta(minutes=120)
               for job in jobs)


def test_standard_route_fails_closed_when_any_parcel_would_miss_deadline():
    now = datetime(2026, 11, 21, 8, 0)
    jobs = [parcel(1, now)]
    driver = SimpleNamespace(id=4, current_lat=Decimal("9.0"), current_lng=Decimal("1.0"))

    assert plan_standard_route(RouteDB(jobs), driver, jobs[0], now, RouteProvider(Decimal("35"))) is None


def test_standard_route_fails_closed_when_driver_location_is_missing():
    now = datetime(2026, 11, 21, 8, 0)
    jobs = [parcel(1, now)]
    driver = SimpleNamespace(id=4, current_lat=None, current_lng=None)

    assert plan_standard_route(RouteDB(jobs), driver, jobs[0], now, RouteProvider()) is None


def test_standard_route_fails_closed_above_three_parcels():
    now = datetime(2026, 11, 21, 8, 0)
    jobs = [parcel(i + 1, now) for i in range(4)]
    driver = SimpleNamespace(id=4, current_lat=Decimal("9.0"), current_lng=Decimal("1.0"))

    assert plan_standard_route(RouteDB(jobs), driver, jobs[-1], now, RouteProvider()) is None


def test_adding_express_parcel_replans_active_standard_deadlines():
    now = datetime(2026, 11, 21, 8, 0)
    standard = parcel(1, now)
    express = parcel(2, now, "SEARCHING_DRIVER")
    express.delivery.delivery_type = "EXPRESS"
    express.delivery.seller_order.order.delivery_type = "EXPRESS"
    express.delivery.seller_order.order.confirmed_at = None
    driver = SimpleNamespace(id=4, current_lat=Decimal("9.0"), current_lng=Decimal("1.0"))

    etas = plan_standard_route(RouteDB([standard]), driver, express, now, RouteProvider())

    assert set(etas) == {standard.id, express.id}
    assert standard.delivery.sla_deadline_at == now + timedelta(minutes=120)
    assert express.delivery.sla_deadline_at is None


def test_replanning_preserves_original_sla_start_and_deadline():
    now = datetime(2026, 11, 21, 8, 0)
    jobs = [parcel(1, now)]
    delivery = jobs[0].delivery
    delivery.sla_started_at = now - timedelta(minutes=20)
    delivery.sla_deadline_at = now + timedelta(minutes=100)
    driver = SimpleNamespace(id=4, current_lat=Decimal("9.0"), current_lng=Decimal("1.0"))

    plan_standard_route(RouteDB(jobs), driver, jobs[0], now, RouteProvider())

    assert delivery.sla_started_at == now - timedelta(minutes=20)
    assert delivery.sla_deadline_at == now + timedelta(minutes=100)


def test_delivery_completion_records_actual_time_and_sla_breach_atomically():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    driver = SimpleNamespace(id=4, status="BUSY", total_deliveries=0, total_earnings=Decimal("0"))
    delivery = SimpleNamespace(id=12, delivery_fee=Decimal("0"), seller_order=None,
        sla_started_at=now - timedelta(minutes=121), sla_deadline_at=now - timedelta(minutes=1),
        sla_delivered_at=None, sla_breached=False, status="DELIVERING")
    job = SimpleNamespace(id=12, delivery_id=12, status="ARRIVED_AT_CUSTOMER", delivery=delivery,
                          delivered_at=None, updated_at=None)
    db = FinalizeDB([driver, 0, None])

    _finalize_delivery(db, job, driver, actor_user_id=99)

    assert job.delivered_at == delivery.sla_delivered_at
    assert delivery.sla_breached is True
    assert driver.status == "AVAILABLE"
    assert {event.event_type for event in db.rows if hasattr(event, "event_type")} >= {"DELIVERED", "SLA_BREACHED"}


def test_locked_assignment_allows_third_parcel_and_records_whole_route_eta(monkeypatch):
    now = datetime(2026, 11, 21, 8, 0)
    monkeypatch.setattr(driver_service, "_utcnow", lambda: now)
    existing = [parcel(1, now), parcel(2, now)]
    candidate = parcel(3, now, "SEARCHING_DRIVER")
    candidate.driver_id = None
    driver = SimpleNamespace(id=4, status="BUSY", full_name="Driver", phone="000",
                             current_lat=Decimal("9.0"), current_lng=Decimal("1.0"))
    db = RouteDB(existing)
    db.scalars = lambda statement: Rows(existing) if len(getattr(statement, "_where_criteria", ())) else Rows([*existing, candidate])

    # Supply the locked delivery query expected by the assignment service.
    delivery = candidate.delivery
    scalar_values = iter([delivery, 2, 1])
    db.scalar = lambda _statement: next(scalar_values)

    assigned = _assign_locked_driver(db, candidate, driver, actor_user_id=99, road_provider=RouteProvider())

    assert assigned is True
    assert candidate.driver_id == driver.id and candidate.status == "DRIVER_ASSIGNED"
    assert candidate.route_eta_minutes is not None
    assert all(row.route_eta_minutes is not None for row in existing)
    assert driver.status == "BUSY"


def test_locked_assignment_rejects_fourth_parcel_before_route_planning():
    now = datetime(2026, 11, 21, 8, 0)
    candidate = parcel(4, now, "SEARCHING_DRIVER")
    driver = SimpleNamespace(id=4, status="BUSY")
    db = RouteDB([])
    scalar_values = iter([candidate.delivery, 3, None])
    db.scalar = lambda _statement: next(scalar_values)

    assert _assign_locked_driver(db, candidate, driver, actor_user_id=99, road_provider=RouteProvider()) is False


def test_prebooked_commercial_standard_uses_selected_window_for_old_open_order(monkeypatch):
    monkeypatch.setattr(driver_service.settings, "app_env", "commercial_live")
    confirmed = datetime(2026, 11, 29, 16, 5)
    delivery = parcel(1, confirmed).delivery
    delivery.delivery_date = date(2026, 11, 30)
    delivery.time_slot = "08:00-09:00"
    delivery.sla_started_at = confirmed
    delivery.sla_deadline_at = confirmed + timedelta(minutes=120)

    assert driver_service.standard_sla_window(delivery) == (
        datetime(2026, 11, 30, 1), datetime(2026, 11, 30, 2))
    assert driver_service._ensure_standard_sla(delivery)
    assert delivery.sla_deadline_at == datetime(2026, 11, 30, 2)

    delivery.status = "DELIVERED"
    delivery.sla_started_at = confirmed
    delivery.sla_deadline_at = confirmed + timedelta(minutes=120)
    assert driver_service.standard_sla_window(delivery) == (confirmed, confirmed + timedelta(minutes=120))
