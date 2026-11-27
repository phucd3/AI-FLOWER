"""Pure delivery-tariff calculations for Owner-supplied tariff data.

This module does not select or persist the active tariff. Runtime activation
requires an approved, versioned configuration source and road-distance source.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Literal, Mapping


EXPRESS_TARIFF_VERSION = "EXPRESS-OWNER-SUPPLIED-V1"
EXPRESS_FIXED_RATES_VND = {
    1: 12_000,
    2: 15_000,
    3: 18_000,
    4: 20_000,
    5: 25_000,
}
EXPRESS_INCREMENT_AFTER_5_KM_VND = 5_000


class DeliveryTariffError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class DeliveryFeeQuote:
    tariff_type: Literal["EXPRESS", "STANDARD"]
    tariff_version: str
    road_distance_km: Decimal
    rounded_distance_km: int
    fee_vnd: int


def round_road_distance_nearest_km(distance_km: Decimal | int | str | None) -> int:
    """Round positive road kilometres to nearest whole km; halves round up."""
    if distance_km is None:
        raise DeliveryTariffError("DISTANCE_UNAVAILABLE", "Road distance is unavailable")
    try:
        distance = Decimal(str(distance_km))
    except (InvalidOperation, ValueError, TypeError):
        raise DeliveryTariffError("INVALID_DISTANCE", "Road distance is invalid") from None
    if not distance.is_finite() or distance <= 0:
        raise DeliveryTariffError("INVALID_DISTANCE", "Road distance must be finite and greater than zero")
    rounded = int(distance.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if rounded == 0:
        raise DeliveryTariffError(
            "DISTANCE_ROUNDED_TO_ZERO",
            "Positive distance rounds to zero; minimum billable distance requires Owner confirmation",
        )
    return rounded


def quote_delivery_fee(tariff_type: str, road_distance_km: Decimal | int | str | None) -> DeliveryFeeQuote:
    """Price each parcel from the approved distance table."""
    normalized = tariff_type.strip().upper() if isinstance(tariff_type, str) else ""
    if normalized not in {"EXPRESS", "STANDARD"}:
        raise DeliveryTariffError("UNSUPPORTED_TARIFF_TYPE", "Tariff type must be EXPRESS or STANDARD")

    rounded = round_road_distance_nearest_km(road_distance_km)
    distance = Decimal(str(road_distance_km))
    fee = EXPRESS_FIXED_RATES_VND.get(rounded)
    if fee is None:
        fee = EXPRESS_FIXED_RATES_VND[5] + (rounded - 5) * EXPRESS_INCREMENT_AFTER_5_KM_VND
    if normalized == "STANDARD":
        fee = int((Decimal(fee) * Decimal("0.60")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return DeliveryFeeQuote(
        tariff_type=normalized,
        tariff_version=EXPRESS_TARIFF_VERSION if normalized == "EXPRESS" else "STANDARD-60-PERCENT-EXPRESS-V1",
        road_distance_km=distance,
        rounded_distance_km=rounded,
        fee_vnd=fee,
    )


def quote_express_fees(
    distances_by_shop: Mapping[int, Decimal | int | str],
) -> dict[int, int]:
    """Quote each shop independently without introducing a fallback."""
    if not distances_by_shop:
        raise DeliveryTariffError("DISTANCE_UNAVAILABLE", "Road distance is unavailable")
    return {
        shop_id: quote_delivery_fee("EXPRESS", distance).fee_vnd
        for shop_id, distance in distances_by_shop.items()
    }


def quote_parcel_fees(tariff_type: str, distances_by_shop: Mapping[int, Decimal | int | str]) -> dict[int, int]:
    if not distances_by_shop:
        raise DeliveryTariffError("DISTANCE_UNAVAILABLE", "Road distance is unavailable")
    return {shop_id: quote_delivery_fee(tariff_type, distance).fee_vnd
            for shop_id, distance in distances_by_shop.items()}


def quote_express_total(distances_km: list[Decimal | int | str]) -> int:
    """Sum independently quoted Express legs without introducing a fallback."""
    return sum(quote_express_fees(dict(enumerate(distances_km))).values())
