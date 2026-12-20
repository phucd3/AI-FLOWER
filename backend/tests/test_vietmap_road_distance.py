import json
import logging
from threading import BoundedSemaphore
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.delivery_quote_service import quote_delivery_fee_from_route
from app.services.road_distance_service import RoadDistanceError, get_road_distance_km
from app.services.vietmap_road_distance import (
    HttpsVietmapTransport,
    MAX_RETRIES,
    ROUTE_V4_PATH,
    TransportResponse,
    VietmapRoadDistanceProvider,
    build_road_distance_provider,
    build_road_distance_provider_from_settings,
)


@pytest.mark.parametrize("process_value", [None, "process-fixture"])
def test_smoke_prefers_process_key_and_can_load_selected_dotenv(tmp_path, monkeypatch, capsys, process_value):
    import verify_motorcycle_routing as smoke

    dotenv = tmp_path / "selected.env"
    dotenv.write_text("VIETMAP_API_KEY=dotenv-fixture\n", encoding="utf-8")
    monkeypatch.delenv("VIETMAP_API_KEY", raising=False)
    if process_value:
        monkeypatch.setenv("VIETMAP_API_KEY", process_value)
    monkeypatch.setattr("sys.argv", ["verify_motorcycle_routing.py", "10", "106", "11", "107", "--env-file", str(dotenv)])

    def rejected_connection(*, api_key, **kwargs):
        assert api_key == (process_value or "dotenv-fixture")
        raise RoadDistanceError("ROUTING_AUTH_FAILED")

    monkeypatch.setattr(smoke, "VietmapRoadDistanceProvider", rejected_connection)
    assert smoke.main() == 1
    output = capsys.readouterr().out
    assert "ROUTING_AUTH_FAILED" in output and "fixture" not in output


def test_live_transport_rejects_excess_connections_without_wait_or_retry(monkeypatch):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr("app.services.vietmap_road_distance.VIETMAP_CONNECTION_SLOTS", slots)
    assert slots.acquire(blocking=False)
    sleeps = []
    try:
        with pytest.raises(RoadDistanceError, match="ROUTING_BUSY"):
            _coords(_provider(HttpsVietmapTransport(), sleeps=sleeps))
        assert sleeps == []
    finally:
        slots.release()


TEST_KEY = "test-only-not-a-real-key"


@pytest.fixture(autouse=True)
def forbid_live_https(monkeypatch):
    attempts = []

    def forbidden_connection(*args, **kwargs):
        attempts.append((args, kwargs))
        raise AssertionError("Live HTTPS is forbidden in offline tests")

    monkeypatch.setattr("app.services.vietmap_road_distance.http.client.HTTPSConnection", forbidden_connection)
    yield
    assert attempts == [], "An offline test unexpectedly attempted a live HTTPS connection"


class MockTransport:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def get(self, url, params, *, connect_timeout_seconds, read_timeout_seconds):
        self.calls.append((url, list(params), connect_timeout_seconds, read_timeout_seconds))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _provider(transport, *, sleeps=None, **kwargs):
    return VietmapRoadDistanceProvider(
        api_key=TEST_KEY,
        transport=transport,
        sleep_fn=(sleeps.append if sleeps is not None else lambda _seconds: None),
        **kwargs,
    )


def _response(payload, status=200):
    return TransportResponse(status, json.dumps(payload).encode("utf-8"))


def _coords(provider):
    return get_road_distance_km(
        Decimal("21.0285"), Decimal("105.8542"),
        Decimal("21.0300"), Decimal("105.8600"), provider=provider,
    )


def test_valid_motorcycle_route_contract_and_separate_timeouts():
    transport = MockTransport(_response({"code": "OK", "paths": [{"distance": 1875.5, "time": 120000}]}))
    provider = _provider(transport, connect_timeout_seconds=2.0, read_timeout_seconds=4.0)

    assert _coords(provider) == Decimal("1.8755")
    url, params, connect_timeout, read_timeout = transport.calls[0]
    assert url.endswith(ROUTE_V4_PATH)
    assert dict((key, value) for key, value in params if key != "point") == {
        "apikey": TEST_KEY, "vehicle": "motorcycle", "points_encoded": "true",
    }
    assert [value for key, value in params if key == "point"] == [
        "21.0285,105.8542", "21.0300,105.8600",
    ]
    assert (connect_timeout, read_timeout) == (2.0, 4.0)


def test_route_not_found_has_a_distinct_failure_code():
    with pytest.raises(RoadDistanceError) as error:
        _coords(_provider(MockTransport(_response({"code": "ZERO_RESULTS", "paths": []}))))
    assert error.value.code == "ROUTE_NOT_FOUND"


def test_route_v4_sends_motorcycle_departure_in_utc():
    transport = MockTransport(_response({"code": "OK", "paths": [{"distance": 1875, "time": 120000}]}))
    _provider(transport).route(
        Decimal("21.0285"), Decimal("105.8542"), Decimal("21.03"), Decimal("105.86"),
        departure_at=datetime.fromisoformat("2026-11-24T10:00:00+07:00"),
    )
    params = dict(transport.calls[0][1])
    assert (params["vehicle"], params["time"]) == ("motorcycle", "2026-11-24T03:00:00Z")


@pytest.mark.parametrize("payload", [
    {"code": "OK", "paths": [{}]}, {"code": "OK", "paths": []}, {"code": "OK"},
    [], {"paths": [{"distance": 1000, "time": 120000}]},
])
def test_invalid_or_missing_response_schema_is_rejected(payload):
    with pytest.raises(RoadDistanceError) as error:
        _coords(_provider(MockTransport(_response(payload))))
    assert error.value.code == "INVALID_PROVIDER_RESPONSE"


@pytest.mark.parametrize("raw_distance", [-1, 0, "NaN", "Infinity", "not-a-number", True, None, 1_000_000_000])
def test_invalid_negative_or_excessive_distance_is_rejected(raw_distance):
    with pytest.raises(RoadDistanceError) as error:
        _coords(_provider(MockTransport(_response({"code": "OK", "paths": [{"distance": raw_distance, "time": 120000}]}))))
    assert error.value.code == "INVALID_PROVIDER_RESPONSE"


def test_timeout_retries_are_bounded_and_transient_only():
    sleeps = []
    transport = MockTransport(TimeoutError(), TimeoutError(), TimeoutError())
    with pytest.raises(RoadDistanceError) as error:
        _coords(_provider(transport, sleeps=sleeps))
    assert error.value.code == "ROUTING_TIMEOUT"
    assert len(transport.calls) == MAX_RETRIES + 1
    assert len(sleeps) == MAX_RETRIES
    assert all(delay <= 0.1 for delay in sleeps)


def test_unclassified_transport_failure_is_not_retried():
    transport = MockTransport(RuntimeError("sensitive transport detail"))
    with pytest.raises(RoadDistanceError) as error:
        _coords(_provider(transport))
    assert error.value.code == "PROVIDER_UNAVAILABLE"
    assert len(transport.calls) == 1


def test_transient_http_error_retries_then_succeeds():
    transport = MockTransport(
        _response({"code": "ERROR_UNKNOWN"}, status=503),
        _response({"code": "OK", "paths": [{"distance": 1000, "time": 120000}]}),
    )
    assert _coords(_provider(transport)) == Decimal("1")
    assert len(transport.calls) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404, 423, 429])
def test_non_transient_http_error_is_not_retried(status):
    transport = MockTransport(_response({}, status=status), _response({"code": "OK", "paths": [{"distance": 1000, "time": 120000}]}))
    with pytest.raises(RoadDistanceError) as error:
        _coords(_provider(transport))
    expected = {401: "ROUTING_AUTH_FAILED", 423: "ROUTING_QUOTA_OR_ACCESS_LIMIT", 429: "ROUTING_RATE_LIMITED"}
    assert error.value.code == expected.get(status, "PROVIDER_HTTP_ERROR")
    assert len(transport.calls) == 1


def test_persistent_transient_http_failure_stops_at_retry_bound():
    transport = MockTransport(*[_response({}, status=503) for _ in range(MAX_RETRIES + 1)])
    with pytest.raises(RoadDistanceError) as error:
        _coords(_provider(transport))
    assert error.value.code == "PROVIDER_TRANSIENT_HTTP_ERROR"
    assert len(transport.calls) == MAX_RETRIES + 1


def test_provider_errors_and_malformed_json_are_normalized():
    quota = MockTransport(_response({"code": "OVER_DAILY_LIMIT"}))
    with pytest.raises(RoadDistanceError) as provider_error:
        _coords(_provider(quota))
    assert provider_error.value.code == "ROUTING_DAILY_QUOTA_EXCEEDED"
    assert len(quota.calls) == 1
    with pytest.raises(RoadDistanceError) as malformed:
        _coords(_provider(MockTransport(TransportResponse(200, b"not-json"))))
    assert malformed.value.code == "INVALID_PROVIDER_RESPONSE"


def test_invalid_coordinates_never_call_transport():
    transport = MockTransport(_response({"code": "OK", "paths": [{"distance": 1000, "time": 120000}]}))
    provider = _provider(transport)
    with pytest.raises(RoadDistanceError) as missing:
        get_road_distance_km(None, Decimal("105"), Decimal("21"), Decimal("105.1"), provider=provider)
    assert missing.value.code == "LOCATION_UNAVAILABLE"
    with pytest.raises(RoadDistanceError) as invalid:
        get_road_distance_km(Decimal("91"), Decimal("105"), Decimal("21"), Decimal("105.1"), provider=provider)
    assert invalid.value.code == "INVALID_LOCATION"
    assert transport.calls == []


def test_missing_key_disabled_provider_and_factory_fail_closed():
    transport = MockTransport(_response({"code": "OK", "paths": [{"distance": 1000, "time": 120000}]}))
    with pytest.raises(RoadDistanceError) as missing:
        build_road_distance_provider("vietmap", api_key="", transport=transport)
    assert missing.value.code == "API_KEY_MISSING"
    assert build_road_distance_provider("disabled", api_key=TEST_KEY, transport=transport) is None
    assert build_road_distance_provider_from_settings(SimpleNamespace()) is None
    assert build_road_distance_provider_from_settings(SimpleNamespace(road_distance_provider="disabled")) is None
    assert transport.calls == []


def test_retry_count_cannot_be_unbounded():
    transport = MockTransport(_response({"code": "OK", "paths": [{"distance": 1000, "time": 120000}]}))
    with pytest.raises(RoadDistanceError) as error:
        _provider(transport, max_retries=MAX_RETRIES + 1)
    assert error.value.code == "INVALID_PROVIDER_CONFIGURATION"
    assert transport.calls == []


def test_logs_and_normalized_errors_do_not_expose_key_or_coordinates(caplog):
    transport = MockTransport(TimeoutError(), TimeoutError(), TimeoutError())
    with caplog.at_level(logging.WARNING):
        with pytest.raises(RoadDistanceError) as error:
            _coords(_provider(transport))
    rendered = caplog.text + repr(error.value) + str(error.value)
    assert TEST_KEY not in rendered
    assert "21.0285" not in rendered
    assert "105.8542" not in rendered


def test_tariff_composition_stays_offline_with_standard_rate():
    transport = MockTransport(_response({"code": "OK", "paths": [{"distance": 1500, "time": 120000}]}))
    quote = quote_delivery_fee_from_route(
        "EXPRESS", Decimal("21.0285"), Decimal("105.8542"),
        Decimal("21.0300"), Decimal("105.8600"), provider=_provider(transport),
    )
    assert quote.road_distance_km == Decimal("1.5")
    assert quote.rounded_distance_km == 2
    assert quote.fee_vnd == 15_000

    standard = quote_delivery_fee_from_route(
        "STANDARD", Decimal("21.0285"), Decimal("105.8542"),
        Decimal("21.0300"), Decimal("105.8600"),
        provider=_provider(MockTransport(_response({"code": "OK", "paths": [{"distance": 1500, "time": 120000}]}))),
    )
    assert standard.fee_vnd == 9_000
    short_transport = MockTransport(_response({"code": "OK", "paths": [{"distance": 220, "time": 120000}]}))
    short_quote = quote_delivery_fee_from_route(
        "EXPRESS", Decimal("21"), Decimal("105"), Decimal("21.1"), Decimal("105.1"),
        provider=_provider(short_transport),
    )
    assert (short_quote.road_distance_km, short_quote.rounded_distance_km, short_quote.fee_vnd) == (
        Decimal("0.22"), 0, 12_000,
    )



@pytest.mark.parametrize("duration", [None, True, 0, -1, "120000", 1.5, 2_147_483_648])
def test_invalid_motorcycle_duration_blocks_a_quote(duration):
    provider = _provider(MockTransport(_response({"code": "OK", "paths": [{"distance": 1500, "time": duration}]})))
    with pytest.raises(RoadDistanceError, match="INVALID_PROVIDER_RESPONSE"):
        _coords(provider)


def test_motorcycle_response_preserves_real_units_and_provenance():
    provider = _provider(MockTransport(_response({"code": "OK", "paths": [{"distance": 2150, "time": 93001}]})))
    start = (Decimal("21.0285"), Decimal("105.8542"))
    end = (Decimal("21.0300"), Decimal("105.8600"))
    result = provider.route(*start, *end)
    assert (result.origin, result.destination) == (start, end)
    assert (result.distance_meters, result.distance_km, result.duration_seconds) == (2150, Decimal("2.15"), Decimal("93.001"))
    assert (result.provider, result.vehicle_type, result.route_status) == ("VIETMAP", "motorcycle", "AVAILABLE")
    assert result.calculated_at.utcoffset().total_seconds() == 0


def test_identical_valid_points_are_a_zero_length_route_without_a_provider_call():
    transport = MockTransport()
    provider = _provider(transport)
    point = (Decimal("21.0285"), Decimal("105.8542"))
    route = provider.route(*point, *point)
    assert route.origin == route.destination == point
    assert (route.distance_km, route.duration_seconds, route.route_status) == (0, 0, "AVAILABLE")
    assert transport.calls == []


def test_same_null_island_pins_do_not_create_a_route():
    transport = MockTransport()
    provider = _provider(transport)
    zeros = (Decimal(0), Decimal(0))
    with pytest.raises(RoadDistanceError, match="INVALID_LOCATION"):
        provider.route(*zeros, *zeros)
    assert transport.calls == []


def test_unverified_zero_distance_between_different_points_remains_invalid():
    transport = MockTransport(_response({"code": "OK", "paths": [{"distance": 0, "time": 120000}]}))
    with pytest.raises(RoadDistanceError, match="INVALID_PROVIDER_RESPONSE"):
        _coords(_provider(transport))


def test_runtime_opt_in_uses_provider_eta_for_quote_and_dispatch(monkeypatch):
    from app.api import routes
    from app.services import driver_service
    from app.services.vietmap_road_distance import configured_road_provider

    monkeypatch.setattr(routes.settings, "road_distance_provider", "vietmap")
    monkeypatch.setattr(routes.settings, "vietmap_api_key", TEST_KEY)
    monkeypatch.setattr(routes.settings, "delivery_preparation_minutes", 7)
    transport = MockTransport(*[_response({"code": "OK", "paths": [{"distance": 1000, "time": 780001}]}) for _ in range(2)])
    monkeypatch.setattr("app.services.vietmap_road_distance.HttpsVietmapTransport", lambda: transport)
    start = (Decimal("21.0285"), Decimal("105.8542"))
    end = (Decimal("21.0300"), Decimal("105.8600"))
    shop = SimpleNamespace(latitude=start[0], longitude=start[1])
    assert routes._shop_road_estimate(shop, *end) == (Decimal("1"), 21)
    assert driver_service._travel_minutes(start, end, configured_road_provider(routes.settings)) == 14
    assert len(transport.calls) == 2
