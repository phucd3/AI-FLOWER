from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import asin, ceil, cos, radians, sin, sqrt
from typing import Protocol


class MapProvider(Protocol):
    """Optional map/routing integration contract. Coordinates are never inferred."""
    def geocode(self, address: str) -> tuple[float, float] | None: ...
    def reverse_geocode(self, latitude: float, longitude: float) -> str | None: ...
    def route(self, origin_lat: float, origin_lng: float, destination_lat: float,
              destination_lng: float) -> dict | None: ...
    def distance(self, origin_lat: float, origin_lng: float,
                 destination_lat: float, destination_lng: float) -> float: ...
    def estimate_eta(self, distance_km: float, average_speed_kmh: float,
                     preparation_minutes: int) -> "EtaEstimate | None": ...


class HaversineMapProvider:
    """Offline fallback; it never guesses coordinates or road routes."""

    def geocode(self, address: str) -> tuple[float, float] | None:
        return None

    def reverse_geocode(self, latitude: float, longitude: float) -> str | None:
        return None

    def route(self, origin_lat: float, origin_lng: float, destination_lat: float,
              destination_lng: float) -> dict | None:
        return None

    def distance(self, origin_lat: float, origin_lng: float,
                 destination_lat: float, destination_lng: float) -> float:
        return self.distance_km(origin_lat, origin_lng, destination_lat, destination_lng)

    def distance_km(self, origin_lat: float, origin_lng: float,
                    destination_lat: float, destination_lng: float) -> float:
        lat1, lat2 = radians(origin_lat), radians(destination_lat)
        dlat = lat2 - lat1
        dlng = radians(destination_lng - origin_lng)
        a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlng / 2) ** 2
        return 6371.0088 * 2 * asin(sqrt(min(1.0, a)))

    def estimate_eta(self, distance_km: float, average_speed_kmh: float,
                     preparation_minutes: int) -> "EtaEstimate":
        return estimate_eta(distance_km, average_speed_kmh, preparation_minutes)


MAP_PROVIDER: MapProvider = HaversineMapProvider()


def calculate_distance_km(origin_lat: float, origin_lng: float,
                          destination_lat: float, destination_lng: float) -> float:
    return MAP_PROVIDER.distance(origin_lat, origin_lng, destination_lat, destination_lng)


@dataclass(frozen=True)
class EtaEstimate:
    distance_km: float
    travel_minutes: int
    estimated_minutes: int


def should_record_location_event(last_event_at: datetime | None, now: datetime,
                                 minimum_interval_seconds: int = 300) -> bool:
    return (last_event_at is None or
            (now - last_event_at).total_seconds() >= max(0, minimum_interval_seconds))


def estimate_eta(distance_km: float, average_speed_kmh: float = 20.0,
                 preparation_minutes: int = 0) -> EtaEstimate:
    if distance_km < 0 or average_speed_kmh <= 0 or preparation_minutes < 0:
        raise ValueError("Distance/preparation must be non-negative and speed must be positive")
    travel_minutes = ceil(distance_km / average_speed_kmh * 60)
    return EtaEstimate(distance_km, travel_minutes, travel_minutes + preparation_minutes)


def estimate_eta_with_provider(distance_km: float, average_speed_kmh: float = 20.0,
                               preparation_minutes: int = 0) -> EtaEstimate:
    estimate = MAP_PROVIDER.estimate_eta(distance_km, average_speed_kmh, preparation_minutes)
    return estimate or estimate_eta(distance_km, average_speed_kmh, preparation_minutes)


def express_eligibility(distance_km: float | None, radius_km: float | None,
                        enabled: bool = True) -> tuple[bool, str | None]:
    if not enabled:
        return False, "EXPRESS_DISABLED"
    if distance_km is None:
        return False, "LOCATION_UNAVAILABLE"
    if radius_km is not None and distance_km > radius_km:
        return False, "OUTSIDE_RADIUS"
    return True, None
