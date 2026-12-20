"""Unit tests for Delivery Zone Eligibility according to Owner Directive.

Rules verified:
- Active zones only (is_active == True).
- Distance must be within zone radius (distance <= zone.radius_km).
- Select the smallest eligible radius among active matching zones.
- Fail closed with 'zone_not_configured' when no active zones are configured.
- pricing_modifier is metadata only.
- Real road distance is required (finite and nonnegative).
"""

from decimal import Decimal
import pytest

from app.models import DeliveryZone
from app.services.delivery_zone_service import (
    check_zone_eligibility,
    evaluate_zone_eligibility,
)


def _make_zone(
    id: int,
    shop_id: int,
    zone_name: str,
    radius_km: str | float,
    pricing_modifier: str | float = "1.00",
    is_active: bool = True,
) -> DeliveryZone:
    zone = DeliveryZone(
        id=id,
        shop_id=shop_id,
        zone_name=zone_name,
        radius_km=Decimal(str(radius_km)),
        pricing_modifier=Decimal(str(pricing_modifier)),
        is_active=is_active,
    )
    return zone


class TestDeliveryZoneEligibility:
    def test_inactive_zones_are_completely_ignored(self):
        """Active zones only: inactive zones cannot match even if distance is small."""
        zone1 = _make_zone(1, 10, "Inner", radius_km=5.0, is_active=False)
        zone2 = _make_zone(2, 10, "Outer", radius_km=15.0, is_active=False)

        eligible, matched, reason = evaluate_zone_eligibility([zone1, zone2], Decimal("3.0"))
        assert not eligible
        assert matched is None
        assert reason == "zone_not_configured"

    def test_is_active_strict_evaluation_missing_none_false_true(self):
        """Strict is_active check:
        - Zone missing is_active attribute -> rejected (not active)
        - is_active=None -> rejected (not active)
        - is_active=False -> rejected (not active)
        - is_active=True -> accepted (active)
        """
        from types import SimpleNamespace

        # 1. Zone missing is_active attribute entirely
        zone_missing = SimpleNamespace(
            id=101, shop_id=1, zone_name="NoActiveAttr", radius_km=Decimal("15.0")
        )
        # 2. Zone with is_active = None
        zone_none = SimpleNamespace(
            id=102, shop_id=1, zone_name="NoneActive", radius_km=Decimal("15.0"), is_active=None
        )
        # 3. Zone with is_active = False
        zone_false = _make_zone(103, 1, "FalseActive", radius_km=15.0, is_active=False)

        # None of the above should be considered active; should fail with zone_not_configured
        eligible, matched, reason = evaluate_zone_eligibility(
            [zone_missing, zone_none, zone_false], Decimal("5.0")
        )
        assert not eligible
        assert matched is None
        assert reason == "zone_not_configured"

        # 4. Zone with is_active = True
        zone_true = _make_zone(104, 1, "TrueActive", radius_km=15.0, is_active=True)
        eligible_ok, matched_ok, reason_ok = evaluate_zone_eligibility(
            [zone_missing, zone_none, zone_false, zone_true], Decimal("5.0")
        )
        assert eligible_ok
        assert matched_ok is not None
        assert matched_ok.id == 104
        assert reason_ok is None

    def test_distance_must_be_within_zone_radius(self):
        """Distance exceeding all active zone radiuses must be rejected."""
        zone = _make_zone(1, 10, "Standard", radius_km=5.0, is_active=True)

        eligible, matched, reason = evaluate_zone_eligibility([zone], Decimal("5.1"))
        assert not eligible
        assert matched is None
        assert reason == "outside_radius"

        # Exactly at boundary is eligible
        eligible_boundary, matched_boundary, reason_boundary = evaluate_zone_eligibility(
            [zone], Decimal("5.0")
        )
        assert eligible_boundary
        assert matched_boundary is zone
        assert reason_boundary is None

    def test_select_smallest_eligible_radius(self):
        """When multiple zones cover distance, select the one with the smallest radius."""
        zone_wide = _make_zone(1, 10, "Wide", radius_km=20.0, is_active=True)
        zone_medium = _make_zone(2, 10, "Medium", radius_km=10.0, is_active=True)
        zone_narrow = _make_zone(3, 10, "Narrow", radius_km=5.0, is_active=True)

        # Distance 3km is covered by Narrow (5km), Medium (10km), and Wide (20km).
        # Must select Narrow (5km).
        eligible, matched, reason = evaluate_zone_eligibility(
            [zone_wide, zone_medium, zone_narrow], Decimal("3.0")
        )
        assert eligible
        assert matched is not None
        assert matched.id == 3
        assert matched.zone_name == "Narrow"
        assert matched.radius_km == Decimal("5.0")

        # Distance 8km is covered by Medium (10km) and Wide (20km).
        # Must select Medium (10km).
        eligible_8, matched_8, _ = evaluate_zone_eligibility(
            [zone_wide, zone_medium, zone_narrow], Decimal("8.0")
        )
        assert eligible_8
        assert matched_8 is not None
        assert matched_8.id == 2
        assert matched_8.zone_name == "Medium"

    def test_fail_closed_with_zone_not_configured(self):
        """Empty zone configuration must fail closed with 'zone_not_configured'."""
        eligible, matched, reason = evaluate_zone_eligibility([], Decimal("2.0"))
        assert not eligible
        assert matched is None
        assert reason == "zone_not_configured"

    def test_pricing_modifier_is_metadata_only(self):
        """pricing_modifier is preserved on matched zone as metadata without altering price."""
        zone = _make_zone(1, 10, "Special", radius_km=10.0, pricing_modifier="1.50", is_active=True)

        eligible, matched, reason = evaluate_zone_eligibility([zone], Decimal("4.0"))
        assert eligible
        assert matched is not None
        assert matched.pricing_modifier == Decimal("1.50")

    def test_confirmed_zero_distance_is_inside_an_active_zone(self):
        zone = _make_zone(1, 10, "Standard", radius_km=10.0, is_active=True)
        assert evaluate_zone_eligibility([zone], Decimal("0")) == (True, zone, None)
        assert evaluate_zone_eligibility([], Decimal("0")) == (False, None, "zone_not_configured")

    def test_short_route_validates_original_distance_against_the_zone_bound(self):
        zone = _make_zone(1, 10, "Short", radius_km="0.20", is_active=True)
        assert evaluate_zone_eligibility([zone], Decimal("0.20")) == (True, zone, None)
        assert evaluate_zone_eligibility([zone], Decimal("0.21")) == (False, None, "outside_radius")

    @pytest.mark.parametrize("invalid_distance,expected_reason", [
        (None, "LOCATION_UNAVAILABLE"),
        (-1, "INVALID_DISTANCE"),
        ("-0.5", "INVALID_DISTANCE"),
        ("not-a-number", "INVALID_DISTANCE"),
        (Decimal("Infinity"), "INVALID_DISTANCE"),
        (Decimal("NaN"), "INVALID_DISTANCE"),
    ])
    def test_invalid_and_missing_distances_fail_closed(self, invalid_distance, expected_reason):
        zone = _make_zone(1, 10, "Standard", radius_km=10.0, is_active=True)
        eligible, matched, reason = evaluate_zone_eligibility([zone], invalid_distance)
        assert not eligible
        assert matched is None
        assert reason == expected_reason
