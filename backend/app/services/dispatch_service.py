from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DispatchWeights:
    distance: float = 1.0
    workload: float = 3.0
    rating_bonus: float = 0.25


DEFAULT_DISPATCH_WEIGHTS = DispatchWeights()


def dispatch_score(distance_km: float | None, workload: int, rating: float,
                   weights: DispatchWeights = DEFAULT_DISPATCH_WEIGHTS) -> tuple:
    """Sort key: located drivers first, then distance, then weighted workload/rating.

    Missing coordinates are a deterministic fallback behind all located candidates.
    Profile ID is appended by the caller as a final stable tie-break.
    """
    has_location = distance_km is not None
    distance_score = (distance_km or 0.0) * weights.distance
    workload_score = workload * weights.workload
    rating_score = -rating * weights.rating_bonus
    return (not has_location, distance_score, workload_score, rating_score, workload, -rating)
