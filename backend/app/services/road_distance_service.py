"""Road-distance boundary. Runtime remains disabled until explicitly wired."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Protocol, runtime_checkable


class RoadDistanceError(RuntimeError):
    def __init__(self, code: str = "DISTANCE_UNAVAILABLE"):
        self.code = code
        super().__init__(code)


class RoadDistanceProvider(Protocol):
    def route_distance_km(
        self,
        origin_latitude: Decimal,
        origin_longitude: Decimal,
        destination_latitude: Decimal,
        destination_longitude: Decimal,
    ) -> Decimal: ...


@dataclass(frozen=True)
class MotorcycleRoute:
    origin: tuple[Decimal, Decimal]
    destination: tuple[Decimal, Decimal]
    distance_meters: Decimal
    duration_seconds: Decimal
    provider: str
    calculated_at: datetime
    vehicle_type: str = "motorcycle"
    route_status: str = "AVAILABLE"

    @property
    def distance_km(self) -> Decimal:
        return self.distance_meters / Decimal("1000")


@runtime_checkable
class MotorcycleRouteProvider(Protocol):
    def route(self, origin_latitude, origin_longitude, destination_latitude, destination_longitude,
              *, departure_at: datetime | None = None) -> MotorcycleRoute: ...


class SimulatedDemoRoadDistanceProvider:
    """Explicitly marked fixed-distance provider for the isolated demo only."""

    def __init__(self, distance_km: Decimal = Decimal("2.0")):
        self.distance_km = distance_km

    def route_distance_km(
        self,
        origin_latitude: Decimal,
        origin_longitude: Decimal,
        destination_latitude: Decimal,
        destination_longitude: Decimal,
    ) -> Decimal:
        return self.distance_km


def get_road_distance_km(
    origin_latitude: Decimal | None,
    origin_longitude: Decimal | None,
    destination_latitude: Decimal | None,
    destination_longitude: Decimal | None,
    *,
    provider: RoadDistanceProvider | None = None,
) -> Decimal:
    """Return validated road kilometres; never substitute straight-line distance."""
    coordinates = (origin_latitude, origin_longitude, destination_latitude, destination_longitude)
    if any(value is None for value in coordinates):
        raise RoadDistanceError("LOCATION_UNAVAILABLE")
    if provider is None:
        raise RoadDistanceError("DISTANCE_UNAVAILABLE")
    try:
        values = tuple(Decimal(str(value)) for value in coordinates)
        if any(not value.is_finite() for value in values):
            raise RoadDistanceError("INVALID_LOCATION")
        origin_latitude, origin_longitude, destination_latitude, destination_longitude = values
        if (not Decimal("-90") <= origin_latitude <= Decimal("90")
                or not Decimal("-90") <= destination_latitude <= Decimal("90")
                or not Decimal("-180") <= origin_longitude <= Decimal("180")
                or not Decimal("-180") <= destination_longitude <= Decimal("180")):
            raise RoadDistanceError("INVALID_LOCATION")
        result = Decimal(str(provider.route_distance_km(*values)))
    except RoadDistanceError:
        raise
    except (InvalidOperation, ValueError, TypeError, TimeoutError, OSError):
        raise RoadDistanceError("DISTANCE_UNAVAILABLE") from None
    except Exception:
        # Provider adapters must map provider-specific failures to a stable
        # unavailable result; no error body or credential data is propagated.
        raise RoadDistanceError("DISTANCE_UNAVAILABLE") from None
    if (not result.is_finite() or result < 0
            or (result == 0 and (values[:2] != values[2:] or values[:2] == (0, 0)))):
        raise RoadDistanceError("INVALID_DISTANCE")
    return Decimal(0) if result == 0 else result
