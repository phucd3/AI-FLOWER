"""VIETMAP Route v4 adapter with explicit runtime opt-in and injectable transport."""

from __future__ import annotations

import http.client
import json
import logging
import math
import socket
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from threading import BoundedSemaphore
from time import sleep
from typing import Callable, Protocol, Sequence
from urllib.parse import urlencode, urlsplit

from app.services.road_distance_service import MotorcycleRoute, RoadDistanceError, SimulatedDemoRoadDistanceProvider


VIETMAP_PROVIDER_ID = "VIETMAP"
DEFAULT_VIETMAP_BASE_URL = "https://maps.vietmap.vn"
ROUTE_V4_PATH = "/api/route/v4"
MAX_RESPONSE_BYTES = 1_000_000
# Technical representability guard derived from Order/Delivery Numeric(8,2).
# It is not a delivery radius, tariff rule, or Owner-approved eligibility limit.
MAX_STORABLE_DISTANCE_KM = Decimal("999999.99")
MAX_RETRIES = 2
VIETMAP_CONNECTION_SLOTS = BoundedSemaphore(8)
TRANSIENT_HTTP_STATUSES = frozenset({500, 502, 503, 504})
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TransportResponse:
    status_code: int
    body: bytes


class VietmapTransport(Protocol):
    def get(
        self,
        url: str,
        params: Sequence[tuple[str, str]],
        *,
        connect_timeout_seconds: float,
        read_timeout_seconds: float,
    ) -> TransportResponse: ...


class HttpsVietmapTransport:
    """HTTPS GET with distinct connect/read timeouts and safe error mapping."""

    def get(
        self,
        url: str,
        params: Sequence[tuple[str, str]],
        *,
        connect_timeout_seconds: float,
        read_timeout_seconds: float,
    ) -> TransportResponse:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.path != ROUTE_V4_PATH:
            raise RoadDistanceError("INVALID_PROVIDER_CONFIGURATION")
        request_target = f"{parsed.path}?{urlencode(list(params))}"
        if not VIETMAP_CONNECTION_SLOTS.acquire(blocking=False):
            raise RoadDistanceError("ROUTING_BUSY")
        connection = None
        try:
            connection = http.client.HTTPSConnection(
                parsed.hostname,
                port=parsed.port,
                timeout=connect_timeout_seconds,
            )
            connection.connect()
            if connection.sock is None:
                raise RoadDistanceError("PROVIDER_UNAVAILABLE")
            connection.sock.settimeout(read_timeout_seconds)
            connection.request("GET", request_target, headers={"Accept": "application/json"})
            response = connection.getresponse()
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise RoadDistanceError("INVALID_PROVIDER_RESPONSE")
            return TransportResponse(response.status, body)
        except RoadDistanceError:
            raise
        except (socket.timeout, TimeoutError):
            raise RoadDistanceError("ROUTING_TIMEOUT") from None
        except OSError:
            raise RoadDistanceError("PROVIDER_UNAVAILABLE") from None
        except Exception:
            # Exception text may contain the query-string API key; never relay it.
            raise RoadDistanceError("PROVIDER_UNAVAILABLE") from None
        finally:
            try:
                if connection is not None:
                    connection.close()
            finally:
                VIETMAP_CONNECTION_SLOTS.release()


def _coordinate(value: Decimal | int | float | str, *, latitude: bool) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise RoadDistanceError("INVALID_LOCATION") from None
    bound = Decimal("90") if latitude else Decimal("180")
    if not number.is_finite() or not -bound <= number <= bound:
        raise RoadDistanceError("INVALID_LOCATION")
    return number


def _timeout(value: float, code: str = "INVALID_PROVIDER_CONFIGURATION") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise RoadDistanceError(code)
    return float(value)


class VietmapRoadDistanceProvider:
    """Maps Route v4's distance-in-metres response to validated service km."""

    provider_id = VIETMAP_PROVIDER_ID
    vehicle = "motorcycle"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = DEFAULT_VIETMAP_BASE_URL,
        connect_timeout_seconds: float = 3.0,
        read_timeout_seconds: float = 5.0,
        max_retries: int = MAX_RETRIES,
        transport: VietmapTransport,
        sleep_fn: Callable[[float], None] = sleep,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise RoadDistanceError("API_KEY_MISSING")
        connect_timeout = _timeout(connect_timeout_seconds)
        read_timeout = _timeout(read_timeout_seconds)
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or not 0 <= max_retries <= MAX_RETRIES:
            raise RoadDistanceError("INVALID_PROVIDER_CONFIGURATION")
        try:
            parsed = urlsplit(base_url)
            port = parsed.port
        except (TypeError, ValueError):
            raise RoadDistanceError("INVALID_PROVIDER_CONFIGURATION") from None
        if (
            parsed.scheme != "https"
            or parsed.hostname != "maps.vietmap.vn"
            or port not in {None, 443}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise RoadDistanceError("INVALID_PROVIDER_CONFIGURATION")
        self._api_key = api_key.strip()
        self._route_url = f"{base_url.rstrip('/')}{ROUTE_V4_PATH}"
        self._connect_timeout_seconds = connect_timeout
        self._read_timeout_seconds = read_timeout
        self._max_retries = max_retries
        self._sleep = sleep_fn
        self._transport = transport

    def route_distance_km(self, *coordinates: Decimal) -> Decimal:
        return self.route(*coordinates).distance_km

    def route(
        self,
        origin_latitude: Decimal,
        origin_longitude: Decimal,
        destination_latitude: Decimal,
        destination_longitude: Decimal,
        *,
        departure_at: datetime | None = None,
    ) -> MotorcycleRoute:
        started = time.monotonic()
        origin_lat = _coordinate(origin_latitude, latitude=True)
        origin_lng = _coordinate(origin_longitude, latitude=False)
        destination_lat = _coordinate(destination_latitude, latitude=True)
        destination_lng = _coordinate(destination_longitude, latitude=False)
        origin = (origin_lat, origin_lng)
        destination = (destination_lat, destination_lng)
        if origin == destination:
            if origin == (0, 0):
                raise RoadDistanceError("INVALID_LOCATION")
            return MotorcycleRoute(
                origin=origin,
                destination=destination,
                distance_meters=Decimal(0),
                duration_seconds=Decimal(0),
                provider=self.provider_id,
                calculated_at=datetime.now(timezone.utc),
            )
        params = [
            ("apikey", self._api_key),
            ("point", f"{origin_lat},{origin_lng}"),
            ("point", f"{destination_lat},{destination_lng}"),
            ("vehicle", self.vehicle),
            ("points_encoded", "true"),
        ]

        if departure_at is not None:
            if departure_at.utcoffset() is None:
                departure_at = departure_at.replace(tzinfo=timezone.utc)
            departure = departure_at.astimezone(timezone.utc)
            params.append(("time", departure.isoformat(timespec="seconds").replace("+00:00", "Z")))

        response: TransportResponse | None = None
        failure_code: str | None = None
        attempts = 0
        for attempt in range(self._max_retries + 1):
            attempts = attempt + 1
            try:
                attempt_response = self._transport.get(
                    self._route_url,
                    params,
                    connect_timeout_seconds=self._connect_timeout_seconds,
                    read_timeout_seconds=self._read_timeout_seconds,
                )
                if (
                    not isinstance(attempt_response, TransportResponse)
                    or isinstance(attempt_response.status_code, bool)
                    or not isinstance(attempt_response.status_code, int)
                    or not isinstance(attempt_response.body, bytes)
                ):
                    raise RoadDistanceError("INVALID_PROVIDER_RESPONSE")
                if attempt_response.status_code in TRANSIENT_HTTP_STATUSES and attempt < self._max_retries:
                    self._sleep(min(0.05 * (2 ** attempt), 0.1))
                    continue
                response = attempt_response
                break
            except RoadDistanceError as exc:
                safe_code = exc.code if exc.code in {
                    "ROUTING_TIMEOUT", "ROUTING_BUSY", "PROVIDER_UNAVAILABLE",
                    "INVALID_PROVIDER_CONFIGURATION", "INVALID_PROVIDER_RESPONSE",
                } else "PROVIDER_UNAVAILABLE"
                failure_code = safe_code
                if failure_code not in {"ROUTING_TIMEOUT", "PROVIDER_UNAVAILABLE"} or attempt >= self._max_retries:
                    logger.warning(
                        "road_distance provider=%s result=%s attempts=%s elapsed_ms=%s",
                        self.provider_id,
                        failure_code,
                        attempts,
                        round((time.monotonic() - started) * 1000),
                    )
                    raise RoadDistanceError(failure_code) from None
                self._sleep(min(0.05 * (2 ** attempt), 0.1))
            except (socket.timeout, TimeoutError):
                failure_code = "ROUTING_TIMEOUT"
                if attempt >= self._max_retries:
                    break
                self._sleep(min(0.05 * (2 ** attempt), 0.1))
            except OSError:
                failure_code = "PROVIDER_UNAVAILABLE"
                if attempt >= self._max_retries:
                    break
                self._sleep(min(0.05 * (2 ** attempt), 0.1))
            except Exception:
                logger.warning(
                    "road_distance provider=%s result=PROVIDER_UNAVAILABLE attempts=%s elapsed_ms=%s",
                    self.provider_id,
                    attempts,
                    round((time.monotonic() - started) * 1000),
                )
                raise RoadDistanceError("PROVIDER_UNAVAILABLE") from None

        if response is None:
            code = failure_code or "PROVIDER_UNAVAILABLE"
            logger.warning(
                "road_distance provider=%s result=%s attempts=%s elapsed_ms=%s",
                self.provider_id, code, attempts, round((time.monotonic() - started) * 1000),
            )
            raise RoadDistanceError(code)
        if (
            not isinstance(response, TransportResponse)
            or isinstance(response.status_code, bool)
            or not isinstance(response.status_code, int)
            or not isinstance(response.body, bytes)
        ):
            raise RoadDistanceError("INVALID_PROVIDER_RESPONSE")
        if response.status_code < 200 or response.status_code >= 300:
            if response.status_code == 401:
                code = "ROUTING_AUTH_FAILED"
            elif response.status_code == 423:
                code = "ROUTING_QUOTA_OR_ACCESS_LIMIT"
            elif response.status_code == 429:
                code = "ROUTING_RATE_LIMITED"
            else:
                code = "PROVIDER_TRANSIENT_HTTP_ERROR" if response.status_code in TRANSIENT_HTTP_STATUSES else "PROVIDER_HTTP_ERROR"
            logger.warning(
                "road_distance provider=%s result=%s attempts=%s elapsed_ms=%s",
                self.provider_id, code, attempts, round((time.monotonic() - started) * 1000),
            )
            raise RoadDistanceError(code)
        try:
            payload = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, AttributeError, TypeError, json.JSONDecodeError):
            raise RoadDistanceError("INVALID_PROVIDER_RESPONSE") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("code"), str):
            raise RoadDistanceError("INVALID_PROVIDER_RESPONSE")
        if payload["code"] == "ZERO_RESULTS":
            raise RoadDistanceError("ROUTE_NOT_FOUND")
        if payload["code"] == "OVER_DAILY_LIMIT":
            raise RoadDistanceError("ROUTING_DAILY_QUOTA_EXCEEDED")
        if payload["code"] != "OK":
            raise RoadDistanceError("PROVIDER_ERROR")
        paths = payload.get("paths")
        if not isinstance(paths, list) or not paths or not isinstance(paths[0], dict):
            raise RoadDistanceError("INVALID_PROVIDER_RESPONSE")
        raw_meters = paths[0].get("distance")
        if isinstance(raw_meters, bool) or raw_meters is None:
            raise RoadDistanceError("INVALID_PROVIDER_RESPONSE")
        try:
            meters = Decimal(str(raw_meters))
        except (InvalidOperation, ValueError, TypeError):
            raise RoadDistanceError("INVALID_PROVIDER_RESPONSE") from None
        duration_ms = paths[0].get("time")
        if (not meters.is_finite() or not 0 < meters <= MAX_STORABLE_DISTANCE_KM * 1000
                or type(duration_ms) is not int or not 0 < duration_ms <= 2_147_483_647):
            raise RoadDistanceError("INVALID_PROVIDER_RESPONSE")
        logger.info(
            "road_distance provider=%s result=OK attempts=%s elapsed_ms=%s",
            self.provider_id,
            attempts,
            round((time.monotonic() - started) * 1000),
        )
        return MotorcycleRoute(
            origin=origin,
            destination=destination,
            distance_meters=meters,
            duration_seconds=Decimal(duration_ms) / 1000,
            provider=self.provider_id,
            calculated_at=datetime.now(timezone.utc),
        )


def build_road_distance_provider(
    provider_name: str,
    *,
    api_key: str = "",
    base_url: str = DEFAULT_VIETMAP_BASE_URL,
    connect_timeout_seconds: float = 3.0,
    read_timeout_seconds: float = 5.0,
    max_retries: int = MAX_RETRIES,
    transport: VietmapTransport | None = None,
) -> VietmapRoadDistanceProvider | None:
    """Fail-closed factory; disabled mode does not inspect or use any key."""
    normalized = provider_name.strip().casefold() if isinstance(provider_name, str) else ""
    if normalized in {"", "disabled", "none", "mock"}:
        return None
    if normalized != "vietmap":
        raise RoadDistanceError("UNSUPPORTED_PROVIDER")
    if transport is None:
        raise RoadDistanceError("PROVIDER_DISABLED")
    return VietmapRoadDistanceProvider(
        api_key=api_key,
        base_url=base_url,
        connect_timeout_seconds=connect_timeout_seconds,
        read_timeout_seconds=read_timeout_seconds,
        max_retries=max_retries,
        transport=transport,
    )


def build_road_distance_provider_from_settings(settings, *, transport=None):
    """Settings bridge; it does not create an HTTP transport or wire a route."""
    provider_name = getattr(settings, "road_distance_provider", "disabled")
    if not isinstance(provider_name, str) or provider_name.strip().casefold() in {"", "disabled", "none", "mock"}:
        return None
    configured_key = getattr(settings, "vietmap_api_key", "")
    if hasattr(configured_key, "get_secret_value"):
        configured_key = configured_key.get_secret_value()
    return build_road_distance_provider(
        provider_name,
        api_key=configured_key if isinstance(configured_key, str) else "",
        base_url=getattr(settings, "vietmap_api_base_url", DEFAULT_VIETMAP_BASE_URL),
        connect_timeout_seconds=getattr(settings, "vietmap_connect_timeout_seconds", 3.0),
        read_timeout_seconds=getattr(settings, "vietmap_read_timeout_seconds", getattr(settings, "vietmap_timeout_seconds", 5.0)),
        max_retries=getattr(settings, "vietmap_max_retries", MAX_RETRIES),
        transport=transport,
    )


def configured_road_provider(settings):
    """Build a provider without making network requests."""
    name = settings.road_distance_provider.strip().casefold()
    if name == "simulated_demo":
        return SimulatedDemoRoadDistanceProvider() if settings.app_env.strip().lower() in {"demo", "academic_demo"} else None
    return build_road_distance_provider_from_settings(settings, transport=HttpsVietmapTransport())
