from math import degrees
from types import SimpleNamespace

import pytest

from app.config import settings
from app.services.delivery_geofence import (
    DELIVERY_PHOTO_MIN_DISTANCE_METERS,
    GeofenceValidationError,
    haversine_distance_meters,
    require_minimum_distance,
    validate_coordinates,
)
from app.api.routes import _delivery_photo_distance


def _latitude_for_distance(meters):
    return degrees(meters / 6_371_008.8)


@pytest.mark.parametrize("meters, allowed", [(500, False), (999, False), (1000, True), (1200, True)])
def test_haversine_geofence_distance_threshold(meters, allowed):
    distance = haversine_distance_meters(0, 0, _latitude_for_distance(meters), 0)
    assert distance == pytest.approx(meters, abs=0.001)
    if allowed:
        require_minimum_distance(distance)
    else:
        with pytest.raises(GeofenceValidationError):
            require_minimum_distance(distance)


@pytest.mark.parametrize("latitude, longitude", [(None, 0), (float('nan'), 0), (float('inf'), 0), (91, 0), (0, 181)])
def test_invalid_or_missing_driver_coordinates_are_rejected(latitude, longitude):
    with pytest.raises(GeofenceValidationError):
        validate_coordinates(latitude, longitude, "tài xế")


def test_job_geofence_rejects_missing_shop_coordinates():
    job = SimpleNamespace(delivery=SimpleNamespace(shop=SimpleNamespace(latitude=None, longitude=None)))
    with pytest.raises(GeofenceValidationError, match="tọa độ điểm nhận hàng"):
        _delivery_photo_distance(job, 0, 0)


def test_job_geofence_accepts_exactly_one_kilometer():
    job = SimpleNamespace(delivery=SimpleNamespace(shop=SimpleNamespace(latitude=0, longitude=0)))
    assert _delivery_photo_distance(job, _latitude_for_distance(1000), 0) == pytest.approx(1000, abs=0.001)


def test_job_geofence_rejects_999_meters():
    job = SimpleNamespace(delivery=SimpleNamespace(shop=SimpleNamespace(latitude=0, longitude=0)))
    with pytest.raises(GeofenceValidationError):
        _delivery_photo_distance(job, _latitude_for_distance(999), 0)


@pytest.mark.parametrize("distance, allowed", [(0, True), (149, True), (151, False), (590, False)])
def test_commercial_short_route_checks_distance_from_recipient(monkeypatch, distance, allowed):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    recipient = _latitude_for_distance(590)
    delivery = SimpleNamespace(
        shop=SimpleNamespace(latitude=0, longitude=0),
        recipient_latitude=recipient, recipient_longitude=0,
    )
    job = SimpleNamespace(delivery=delivery)
    latitude = recipient - _latitude_for_distance(distance)
    if allowed:
        assert _delivery_photo_distance(job, latitude, 0) == pytest.approx(distance)
    else:
        with pytest.raises(GeofenceValidationError, match="phạm vi 150 m"):
            _delivery_photo_distance(job, latitude, 0)


def test_commercial_job_missing_recipient_coordinates_fails_closed(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    job = SimpleNamespace(delivery=SimpleNamespace(recipient_latitude=None, recipient_longitude=None))
    with pytest.raises(GeofenceValidationError, match="thiếu tọa độ điểm giao"):
        _delivery_photo_distance(job, 0, 0)
