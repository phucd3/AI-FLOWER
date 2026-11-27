"""Delivery zone eligibility and smallest-radius selection.

Business rules:
- Active zones only (is_active == True).
- Distance must be within zone radius (distance <= zone.radius_km).
- Select the smallest eligible radius among active matching zones.
- Fail closed with 'zone_not_configured' when no active zones are configured.
- pricing_modifier is metadata only (does not alter tariff calculations).
- Real road distance is required.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Sequence
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DeliveryZone


class DeliveryZoneError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def evaluate_zone_eligibility(
    zones: Sequence[DeliveryZone],
    distance_km: Decimal | int | float | str | None,
) -> tuple[bool, DeliveryZone | None, str | None]:
    """Pure evaluation of zone eligibility against a list of zones.
    
    Returns:
        (eligible: bool, matched_zone: DeliveryZone | None, reason: str | None)
    """
    if distance_km is None:
        return False, None, "LOCATION_UNAVAILABLE"
    
    try:
        distance = Decimal(str(distance_km))
    except (InvalidOperation, ValueError, TypeError):
        return False, None, "INVALID_DISTANCE"
    
    if not distance.is_finite() or distance <= 0:
        return False, None, "INVALID_DISTANCE"

    # Rule 1: Active zones only (strictly is_active is True, never default missing to True)
    active_zones = [z for z in zones if getattr(z, "is_active", None) is True]
    if not active_zones:
        # Rule 4: Fail closed with zone_not_configured
        return False, None, "zone_not_configured"

    # Rule 2: Distance must be within zone radius
    eligible_zones = [
        z for z in active_zones
        if distance <= Decimal(str(z.radius_km))
    ]

    if not eligible_zones:
        return False, None, "outside_radius"

    # Rule 3: Select the smallest eligible radius
    # In case of ties, tie-break deterministically by id or zone_name
    selected_zone = min(
        eligible_zones,
        key=lambda z: (Decimal(str(z.radius_km)), getattr(z, "id", 0) or 0, getattr(z, "zone_name", ""))
    )

    return True, selected_zone, None


def check_zone_eligibility(
    shop_id: int,
    distance_km: Decimal | int | float | str | None,
    db: Session | None = None,
    *,
    zones: Sequence[DeliveryZone] | None = None,
) -> tuple[bool, DeliveryZone | None, str | None]:
    """Check delivery zone eligibility for a shop.
    
    If zones sequence is passed, evaluates against it directly.
    Otherwise queries active zones for shop_id from db.
    """
    if zones is not None:
        return evaluate_zone_eligibility(zones, distance_km)

    if db is None:
        return False, None, "zone_not_configured"

    active_zones = db.scalars(
        select(DeliveryZone).where(
            DeliveryZone.shop_id == shop_id,
            DeliveryZone.is_active == True,  # noqa: E712
        )
    ).all()

    return evaluate_zone_eligibility(active_zones, distance_km)
