import ast
from datetime import datetime, timedelta
from pathlib import Path
from decimal import Decimal

import pytest

from app.services.delivery_service import delivery_sla_window
from app.services.delivery_tariff_service import (
    DeliveryTariffError,
    quote_express_fees,
)


ROUTES_PATH = Path(__file__).parents[1] / "app" / "api" / "routes.py"


def _checkout_function_source() -> str:
    tree = ast.parse(ROUTES_PATH.read_text(encoding="utf-8"))
    checkout = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "checkout"
    )
    lines = ROUTES_PATH.read_text(encoding="utf-8").splitlines()
    return "\n".join(lines[checkout.lineno - 1:checkout.end_lineno])


def test_missing_shop_distance_fails_before_any_reservation_wiring():
    with pytest.raises(DeliveryTariffError, match="Road distance is unavailable"):
        quote_express_fees({11: Decimal("1.0"), 22: None})

    source = _checkout_function_source()
    fee_start = source.index("quote_parcel_fees(tariff_type, shop_distances)")
    first_reservation = min(
        source.index("reserve_delivery_slot_capacity"),
        source.index("reserve_variant_stock"),
        source.index("reserve_variant_capacity"),
    )
    assert fee_start < first_reservation


def test_invalid_distance_tariff_failure_is_before_reservation_wiring():
    with pytest.raises(DeliveryTariffError) as error:
        quote_express_fees({11: Decimal("-0.49")})
    assert error.value.code == "INVALID_DISTANCE"

    source = _checkout_function_source()
    fee_start = source.index("quote_parcel_fees(tariff_type, shop_distances)")
    assert fee_start < source.index("reserve_delivery_slot_capacity")
    assert fee_start < source.index("reserve_variant_stock")
    assert fee_start < source.index("reserve_variant_capacity")


def test_multi_shop_fee_plan_is_a_per_shop_snapshot_and_order_total():
    fees = quote_express_fees({11: Decimal("1"), 22: Decimal("2.5")})

    assert fees == {11: 12_000, 22: 18_000}
    assert sum(fees.values()) == 30_000

    source = _checkout_function_source()
    assert "delivery_fee=shop_delivery_fees[shop.id]" in source
    assert "delivery_fee=total_delivery_fee" in source
    assert 'delivery_fee=Decimal("0")' not in source


def test_checkout_uses_configured_standard_and_fast_tariff():
    source = _checkout_function_source()
    assert 'tariff_type = "STANDARD" if normalized_type in {"STANDARD", "SCHEDULED"} else "EXPRESS"' in source
    assert "quote_parcel_fees(tariff_type, shop_distances)" in source


def test_express_is_not_unconditionally_rejected():
    source = _checkout_function_source()
    express_guard_start = source.index('normalized_type not in {"STANDARD", "SCHEDULED", "EXPRESS", "FAST"}')
    express_guard = source[express_guard_start:source.index("shop_groups =")]
    assert "raise HTTPException(400, \"Unsupported delivery_type\")" in express_guard
    assert "STANDARD_TARIFF_UNCONFIGURED" not in express_guard


@pytest.mark.parametrize("mode", ["STANDARD", "SCHEDULED", "EXPRESS", "FAST"])
def test_commercial_sla_starts_on_confirmation_for_each_delivery_mode(mode):
    confirmed_at = datetime(2026, 11, 29, 10, 5)

    assert delivery_sla_window(None, mode, commercial_live=True) == (None, None)
    assert delivery_sla_window(confirmed_at, mode, commercial_live=True) == (
        confirmed_at, confirmed_at + timedelta(minutes=120),
    )


@pytest.mark.parametrize("mode", ["EXPRESS", "FAST"])
def test_noncommercial_express_sla_keeps_legacy_behavior(mode):
    assert delivery_sla_window(datetime(2026, 11, 29, 10, 5), mode, commercial_live=False) == (None, None)
