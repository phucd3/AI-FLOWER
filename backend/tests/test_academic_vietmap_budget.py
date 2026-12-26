from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from os import getenv
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app import database
from app.services.road_distance_service import RoadDistanceError
from app.services import vietmap_road_distance as vietmap
from test_vietmap_road_distance import MockTransport, _response


POINTS = ("10.774", "106.700", "10.7735", "106.702")
OUTCOME = _response({"code": "OK", "paths": [{"distance": 1700, "time": 240000}]})


def academic_settings():
    return SimpleNamespace(self_hosted_academic=True, road_distance_provider="vietmap",
                           vietmap_max_retries=2, vietmap_api_key="offline-fixture-key")


def test_academic_attempt_reserves_before_transport_and_does_not_retry(monkeypatch):
    calls = []
    monkeypatch.setattr(vietmap, "_reserve_academic_route_attempt", lambda: calls.append("reserved") or int(time.time()) + 600)
    transport = MockTransport(TimeoutError(), OUTCOME)
    monkeypatch.setattr(vietmap, "HttpsVietmapTransport", lambda: transport)
    provider = vietmap.configured_road_provider(academic_settings())
    with pytest.raises(RoadDistanceError, match="ROUTING_TIMEOUT"):
        provider.route(*POINTS)
    assert len(transport.calls) == 1
    assert calls == ["reserved"]
    assert str(provider.route(*POINTS).distance_km) == "1.7"


@pytest.mark.parametrize("code", ["ROUTING_DAILY_QUOTA_EXCEEDED", "ROUTING_BUDGET_UNAVAILABLE"])
def test_budget_failure_prevents_transport(monkeypatch, code):
    def reject():
        raise RoadDistanceError(code)
    monkeypatch.setattr(vietmap, "_reserve_academic_route_attempt", reject)
    transport = MockTransport()
    monkeypatch.setattr(vietmap, "HttpsVietmapTransport", lambda: transport)
    with pytest.raises(RoadDistanceError, match=code):
        vietmap.configured_road_provider(academic_settings()).route(*POINTS)
    assert transport.calls == []


def test_unapproved_pair_is_rejected_before_budget_or_transport(monkeypatch):
    monkeypatch.setattr(vietmap, "_reserve_academic_route_attempt", lambda: pytest.fail("Debited budget"))
    transport = MockTransport()
    monkeypatch.setattr(vietmap, "HttpsVietmapTransport", lambda: transport)
    provider = vietmap.configured_road_provider(academic_settings())
    with pytest.raises(RoadDistanceError, match="ACADEMIC_ROUTE_OUTSIDE_TRIAL_SCOPE"):
        provider.route(*POINTS[:2], "10.7736", POINTS[3])
    assert transport.calls == []


def test_day_boundary_after_reservation_cannot_send(monkeypatch):
    monkeypatch.setattr(vietmap, "_reserve_academic_route_attempt", lambda: int(time.time()) + 5)
    transport = MockTransport()
    monkeypatch.setattr(vietmap, "HttpsVietmapTransport", lambda: transport)
    with pytest.raises(RoadDistanceError, match="ROUTING_BUDGET_UNAVAILABLE"):
        vietmap.configured_road_provider(academic_settings()).route(*POINTS)
    assert transport.calls == []


def test_academic_preview_reuses_only_fresh_exact_success(monkeypatch):
    monkeypatch.setattr(vietmap, "_academic_route_cache", vietmap.OrderedDict())
    reserved = []
    clock = [100.0]
    monkeypatch.setattr(vietmap.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(vietmap, "_reserve_academic_route_attempt", lambda: reserved.append(1) or int(time.time()) + 600)
    transport = MockTransport(OUTCOME, OUTCOME, TimeoutError(), OUTCOME, OUTCOME)
    monkeypatch.setattr(vietmap, "HttpsVietmapTransport", lambda: transport)
    settings = academic_settings()
    cached = vietmap.configured_road_provider(settings, reuse_academic_estimates=True)
    fresh = vietmap.configured_road_provider(settings)
    departure = datetime(2030, 1, 1, tzinfo=timezone.utc)
    first = cached.route(*POINTS, departure_at=departure)
    assert cached.route(*POINTS, departure_at=departure) is first
    assert len(reserved) == len(transport.calls) == 1
    assert fresh.route(*POINTS, departure_at=departure) is not first

    next_departure = departure.replace(minute=1)
    with pytest.raises(RoadDistanceError, match="ROUTING_TIMEOUT"):
        cached.route(*POINTS, departure_at=next_departure)
    cached.route(*POINTS, departure_at=next_departure)
    clock[0] += vietmap.ACADEMIC_ROUTE_CACHE_SECONDS
    assert cached.route(*POINTS, departure_at=departure) is not first
    assert len(reserved) == len(transport.calls) == 5


def test_postgres_budget_persists_and_serializes(monkeypatch):
    dsn = getenv("ACADEMIC_ROUTE_TEST_POSTGRES_URL")
    if dsn is None:
        pytest.skip("Requires the dedicated network-none PostgreSQL fixture")
    url = make_url(dsn)
    assert (url.get_backend_name(), url.host, url.port, url.database, url.username) == (
        "postgresql", "127.0.0.1", 5432, "academic_route_budget_test", "academic_route_budget_fixture"
    )
    engine = create_engine(url)
    another_pool = create_engine(url)
    try:
        with engine.begin() as db:
            assert db.execute(text("SELECT current_database(), current_user")).one() == (
                "academic_route_budget_test", "academic_route_budget_fixture"
            )
            assert not db.execute(text("SELECT 1 FROM pg_tables WHERE schemaname='public'")).first()
            db.execute(text("CREATE TABLE commercial_provenance (data_mode text)"))
            db.execute(text("INSERT INTO commercial_provenance VALUES ('TEST')"))
            db.execute(text("""
                CREATE TABLE academic_rate_buckets (
                    scope varchar(100) NOT NULL, subject char(64) NOT NULL,
                    window_end bigint NOT NULL, hits integer NOT NULL CHECK (hits > 0),
                    PRIMARY KEY (scope, subject, window_end)
                )
            """))
            db.execute(text("""
                INSERT INTO academic_rate_buckets (scope, subject, window_end, hits)
                VALUES ('vietmap-route:academic', repeat('0', 64),
                        extract(epoch FROM ((timezone('Asia/Ho_Chi_Minh', statement_timestamp())::date + 1)::timestamp
                                             AT TIME ZONE 'Asia/Ho_Chi_Minh'))::bigint, 49)
            """))
        monkeypatch.setattr(database, "SessionLocal", sessionmaker(engine))

        def debit(_):
            try:
                assert vietmap._reserve_academic_route_attempt() > time.time()
                return "accepted"
            except RoadDistanceError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(debit, range(6)))
        assert outcomes.count("accepted") == 1
        assert set(outcomes) <= {"accepted", "ROUTING_DAILY_QUOTA_EXCEEDED", "ROUTING_BUDGET_UNAVAILABLE"}
        monkeypatch.setattr(database, "SessionLocal", sessionmaker(another_pool))
        with pytest.raises(RoadDistanceError, match="ROUTING_DAILY_QUOTA_EXCEEDED"):
            vietmap._reserve_academic_route_attempt()
        for _ in range(20):
            assert vietmap.reserve_academic_provider_attempt("vietmap-address:academic", 20) > time.time()
        with pytest.raises(RoadDistanceError, match="ROUTING_DAILY_QUOTA_EXCEEDED"):
            vietmap.reserve_academic_provider_attempt("vietmap-address:academic", 20)
        with engine.begin() as db:
            assert dict(db.execute(text("SELECT scope, hits FROM academic_rate_buckets")).all()) == {
                "vietmap-route:academic": 50,
                "vietmap-address:academic": 20,
            }
            db.execute(text("UPDATE commercial_provenance SET data_mode='LIVE'"))
        for scope, limit in (("vietmap-route:academic", 50), ("vietmap-address:academic", 20)):
            with pytest.raises(RoadDistanceError, match="ROUTING_BUDGET_UNAVAILABLE"):
                vietmap.reserve_academic_provider_attempt(scope, limit)
    finally:
        engine.dispose()
        another_pool.dispose()
