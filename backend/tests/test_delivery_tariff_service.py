from decimal import Decimal

import pytest

from app.services.delivery_tariff_service import (
    EXPRESS_TARIFF_VERSION,
    DeliveryTariffError,
    quote_delivery_fee,
    quote_express_fees,
    quote_express_total,
    round_road_distance_nearest_km,
)
from app.services.road_distance_service import RoadDistanceError, get_road_distance_km


@pytest.mark.parametrize("distance,expected", [
    ("1", 12_000), ("2", 15_000), ("3", 18_000), ("4", 20_000),
    ("5", 25_000), ("6", 30_000), ("7", 35_000),
])
def test_express_owner_supplied_rate_table(distance, expected):
    quote = quote_delivery_fee("EXPRESS", Decimal(distance))
    assert quote.fee_vnd == expected
    assert quote.rounded_distance_km == int(distance)
    assert quote.tariff_version == EXPRESS_TARIFF_VERSION


@pytest.mark.parametrize("distance,expected", [
    ("1.2", 1), ("1.499", 1), ("1.500", 2), ("2.49", 2), ("2.5", 3),
    ("5.49", 5), ("5.5", 6), ("6.5", 7),
])
def test_nearest_rounding_half_up_boundaries(distance, expected):
    assert round_road_distance_nearest_km(Decimal(distance)) == expected


@pytest.mark.parametrize("distance,code", [
    ("-0.1", "INVALID_DISTANCE"), ("NaN", "INVALID_DISTANCE"),
    ("Infinity", "INVALID_DISTANCE"), (None, "DISTANCE_UNAVAILABLE"),
])
def test_invalid_tariff_distances_fail_closed(distance, code):
    with pytest.raises(DeliveryTariffError) as error:
        quote_delivery_fee("EXPRESS", None if distance is None else Decimal(distance))
    assert error.value.code == code


@pytest.mark.parametrize("distance,rounded", [
    ("0", 0), ("0.001", 0), ("0.01", 0), ("0.22", 0), ("0.49", 0),
    ("0.5", 1), ("0.51", 1), ("1", 1),
])
@pytest.mark.parametrize("method,expected", [("STANDARD", 7_200), ("EXPRESS", 12_000)])
def test_verified_short_routes_use_existing_first_rate(distance, rounded, method, expected):
    quote = quote_delivery_fee(method, Decimal(distance))
    assert quote.road_distance_km == Decimal(distance)
    assert quote.rounded_distance_km == rounded
    assert quote.fee_vnd == expected


def test_confirmed_same_point_preserves_zero_road_distance():
    class Provider:
        def route_distance_km(self, *coordinates):
            return Decimal("-0")

    km = get_road_distance_km(Decimal("21"), Decimal("105"), Decimal("21"), Decimal("105"), provider=Provider())
    assert km == 0 and not km.is_signed()


def test_standard_is_sixty_percent_of_express_per_parcel():
    for distance in (Decimal("1"), Decimal("2.5"), Decimal("6")):
        fast = quote_delivery_fee("EXPRESS", distance)
        standard = quote_delivery_fee("STANDARD", distance)
        assert standard.fee_vnd == fast.fee_vnd * 60 // 100
        assert standard.tariff_type == "STANDARD"


def test_express_total_requires_distance_and_sums_each_shop():
    assert quote_express_total([Decimal("1"), Decimal("2.5")]) == 30_000
    with pytest.raises(DeliveryTariffError) as error:
        quote_express_total([])
    assert error.value.code == "DISTANCE_UNAVAILABLE"


def test_express_fees_preserve_per_shop_snapshots():
    fees = quote_express_fees({11: Decimal("1"), 22: Decimal("2.5")})
    assert fees == {11: 12_000, 22: 18_000}
    assert sum(fees.values()) == 30_000


def test_missing_provider_is_not_replaced_with_straight_line_distance():
    with pytest.raises(RoadDistanceError) as error:
        get_road_distance_km(Decimal("21"), Decimal("105"), Decimal("21.1"), Decimal("105.1"))
    assert error.value.code == "DISTANCE_UNAVAILABLE"


@pytest.mark.parametrize("distance,code", [("0", "INVALID_DISTANCE"), ("-1", "INVALID_DISTANCE"), ("NaN", "INVALID_DISTANCE"), ("Infinity", "INVALID_DISTANCE")])
def test_invalid_provider_distance_is_rejected(distance, code):
    class Provider:
        def route_distance_km(self, *coordinates):
            return Decimal(distance)

    with pytest.raises(RoadDistanceError) as error:
        get_road_distance_km(Decimal("21"), Decimal("105"), Decimal("21.1"), Decimal("105.1"), provider=Provider())
    assert error.value.code == code


def test_missing_coordinates_and_provider_timeout_have_stable_errors():
    with pytest.raises(RoadDistanceError) as missing:
        get_road_distance_km(None, Decimal("105"), Decimal("21.1"), Decimal("105.1"), provider=object())
    assert missing.value.code == "LOCATION_UNAVAILABLE"

    class TimeoutProvider:
        def route_distance_km(self, *coordinates):
            raise TimeoutError

    with pytest.raises(RoadDistanceError) as timeout:
        get_road_distance_km(Decimal("21"), Decimal("105"), Decimal("21.1"), Decimal("105.1"), provider=TimeoutProvider())
    assert timeout.value.code == "DISTANCE_UNAVAILABLE"


def test_invalid_coordinates_are_rejected_before_provider_call():
    class Provider:
        def route_distance_km(self, *coordinates):
            raise AssertionError("Provider must not receive invalid coordinates")

    with pytest.raises(RoadDistanceError) as error:
        get_road_distance_km(Decimal("91"), Decimal("105"), Decimal("21"), Decimal("105"), provider=Provider())
    assert error.value.code == "INVALID_LOCATION"
