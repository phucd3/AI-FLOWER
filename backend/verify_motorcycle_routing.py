"""Run a live Route v4 check using an authorized service key in the process environment."""
import argparse
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from time import monotonic
from dotenv import dotenv_values

from app.services.road_distance_service import RoadDistanceError
from app.services.vietmap_road_distance import HttpsVietmapTransport, VietmapRoadDistanceProvider


class MeasuredTransport(HttpsVietmapTransport):
    def __init__(self):
        self.attempts = 0

    def get(self, *args, **kwargs):
        self.attempts += 1
        return super().get(*args, **kwargs)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("coordinates", nargs=4, type=Decimal, metavar="COORD",
                        help="origin latitude/longitude followed by destination latitude/longitude")
    parser.add_argument("--departure-at", type=datetime.fromisoformat,
                        help="time-zone-aware ISO 8601 departure time")
    parser.add_argument("--distance-meters", nargs=2, type=Decimal, metavar=("MIN", "MAX"),
                        help="independently established range for this motorcycle route")
    parser.add_argument("--duration-seconds", nargs=2, type=Decimal, metavar=("MIN", "MAX"),
                        help="independently established range for this departure")
    parser.add_argument("--env-file", type=Path,
                        help="dotenv file to read only when the process has no VIETMAP_API_KEY")
    args = parser.parse_args()
    if args.departure_at and args.departure_at.utcoffset() is None:
        parser.error("--departure-at requires an explicit time zone")
    for bounds in (args.distance_meters, args.duration_seconds):
        if bounds and (not all(value.is_finite() for value in bounds) or not 0 < bounds[0] <= bounds[1]):
            parser.error("Expected ranges require 0 < MIN <= MAX")
    key = os.environ.get("VIETMAP_API_KEY", "").strip()
    if not key and args.env_file:
        if not args.env_file.is_file():
            parser.error("--env-file must be an existing file")
        key = (dotenv_values(args.env_file, interpolate=False).get("VIETMAP_API_KEY") or "").strip()
    if not key:
        print(json.dumps({"status": "BLOCKED_EXTERNAL", "code": "API_KEY_MISSING"}))
        return 2
    started = monotonic()
    transport = MeasuredTransport()
    try:
        provider = VietmapRoadDistanceProvider(
            api_key=key,
            max_retries=1,
            transport=transport,
        )
        result = provider.route(*args.coordinates, departure_at=args.departure_at or datetime.now(timezone.utc))
    except RoadDistanceError as exc:
        print(json.dumps({"status": "unavailable", "code": exc.code, "attempts": transport.attempts,
                          "elapsed_ms": round((monotonic() - started) * 1000)}))
        return 1
    within_ranges = all(
        bounds is None or bounds[0] <= value <= bounds[1]
        for bounds, value in ((args.distance_meters, result.distance_meters),
                              (args.duration_seconds, result.duration_seconds))
    )
    print(json.dumps({
        "status": result.route_status if within_ranges else "outside_expected_range",
        "provider": result.provider,
        "vehicle": result.vehicle_type,
        "distance_meters": str(result.distance_meters),
        "duration_seconds": str(result.duration_seconds),
        "calculated_at": result.calculated_at.isoformat(),
        "attempts": transport.attempts,
        "elapsed_ms": round((monotonic() - started) * 1000),
        "distance_baseline_checked": args.distance_meters is not None,
        "duration_baseline_checked": args.duration_seconds is not None,
    }))
    return 0 if within_ranges else 1


if __name__ == "__main__":
    raise SystemExit(main())
