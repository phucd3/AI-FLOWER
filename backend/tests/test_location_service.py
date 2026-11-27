import pytest
from pydantic import ValidationError

from app.schemas import DriverLocationIn
from app.services.dispatch_service import dispatch_score
from app.services.location_service import (HaversineMapProvider, calculate_distance_km,
    estimate_eta, estimate_eta_with_provider, express_eligibility, should_record_location_event)
from datetime import datetime, timedelta


def test_driver_location_bounds_accept_edges_and_reject_invalid_values():
    assert DriverLocationIn(latitude=90, longitude=180)
    with pytest.raises(ValidationError):
        DriverLocationIn(latitude=90.00001, longitude=0)
    with pytest.raises(ValidationError):
        DriverLocationIn(latitude=0, longitude=-180.00001)


def test_haversine_calculates_one_degree_of_equatorial_longitude():
    assert calculate_distance_km(0, 0, 0, 1) == pytest.approx(111.195, abs=0.01)


def test_dispatch_orders_distance_then_workload_then_rating_and_unlocated_fallback():
    near = dispatch_score(1.2, 3, 4.0)
    far = dispatch_score(3.5, 0, 5.0)
    assert near < far
    assert dispatch_score(2.0, 0, 4.0) < dispatch_score(2.0, 1, 5.0)
    assert dispatch_score(2.0, 1, 5.0) < dispatch_score(2.0, 1, 4.0)
    assert dispatch_score(None, 0, 5.0) > dispatch_score(50.0, 20, 0.0)


def test_eta_and_express_radius_policy():
    estimate = estimate_eta(3, average_speed_kmh=20, preparation_minutes=2)
    assert estimate.travel_minutes == 9
    assert estimate.estimated_minutes == 11
    assert express_eligibility(4.9, 5) == (True, None)
    assert express_eligibility(5.1, 5) == (False, "OUTSIDE_RADIUS")
    assert express_eligibility(None, 5) == (False, "LOCATION_UNAVAILABLE")


def test_map_provider_contract_never_fabricates_geocodes_or_road_routes():
    provider = HaversineMapProvider()
    assert provider.geocode("somewhere") is None
    assert provider.reverse_geocode(10, 106) is None
    assert provider.route(10, 106, 10.1, 106.1) is None
    assert provider.distance(0, 0, 0, 1) == pytest.approx(111.195, abs=0.01)
    assert estimate_eta_with_provider(3, 20, 2).estimated_minutes == 11


def test_location_timeline_event_is_coalesced_while_samples_can_continue():
    now = datetime(2026, 1, 1, 12)
    assert should_record_location_event(None, now)
    assert not should_record_location_event(now - timedelta(seconds=299), now)
    assert should_record_location_event(now - timedelta(seconds=300), now)
