from decimal import Decimal

from fastapi import HTTPException
import pytest

from app.api import routes
from app.config import settings
from app.services import minimum_order_payable as policy
from app.services.mixed_voucher_allocation import VoucherAllocationTarget, allocate_mixed_voucher


@pytest.mark.parametrize("total", [-1, 0, 1, 999])
def test_commercial_order_rejects_below_floor(monkeypatch, total):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    with pytest.raises(HTTPException) as error:
        routes._checkout_total(Decimal(total), Decimal(0), Decimal(0))
    assert error.value.status_code == 409


@pytest.mark.parametrize("total", [1000, 1001])
def test_commercial_order_accepts_floor(monkeypatch, total):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    assert routes._checkout_total(Decimal(total), Decimal(0), Decimal(0)) == total


@pytest.mark.parametrize(
    "goods, net_freight, nominal, actual",
    [(100_000, 0, 100_000, 99_000), (100_000, 999, 100_000, 99_999),
     (100_000, 1000, 100_000, 100_000), (600, 400, 200, 0),
     (500_000, 0, 50_000, 50_000), (450_000, 0, 90_000, 90_000)],
)
def test_goods_cap_preserves_net_freight(goods, net_freight, nominal, actual):
    assert policy.limit_goods_discount(goods, net_freight, nominal, 1000) == actual


def test_no_partial_discount_rejects_combination():
    with pytest.raises(HTTPException, match="CHECKOUT_VOUCHER_MINIMUM_CONFLICT"):
        policy.limit_goods_discount(10_000, 0, 10_000, 1000, allow_partial=False)


def test_rejects_gross_below_floor_and_ignores_other_orders():
    assert policy.limit_goods_discount(100_000, 0, 0, 1000) == 0
    with pytest.raises(HTTPException, match="CHECKOUT_MINIMUM_PAYABLE"):
        policy.limit_goods_discount(500, 0, 0, 1000)


def test_mixed_order_group_caps_keep_rounding_and_funding_tied_to_eligible_lines():
    shares = allocate_mixed_voucher(
        (VoucherAllocationTarget(9, "1:INTERNAL", 500),
         VoucherAllocationTarget(10, "1:INTERNAL", 501),
         VoucherAllocationTarget(12, "2:EXTERNAL", 100_000)),
        discount_vnd=101_001, platform_bps=10_000,
        group_budgets={"1:INTERNAL": 1, "2:EXTERNAL": 100_000},
    )
    assert [(share.target_id, share.discount_vnd, share.seller_vnd, share.platform_vnd)
            for share in shares] == [(9, 0, 0, 0), (10, 1, 0, 1), (12, 100_000, 0, 100_000)]


def test_mixed_cap_redistributes_to_eligible_capacity_before_reducing_voucher():
    shares = allocate_mixed_voucher(
        (VoucherAllocationTarget(1, "1:INTERNAL", 1000),
         VoucherAllocationTarget(2, "2:EXTERNAL", 9000)),
        discount_vnd=5000, platform_bps=10_000,
        group_budgets={"1:INTERNAL": 0, "2:EXTERNAL": 8000, "3:EXTERNAL": 100_000},
    )
    assert [(share.group_key, share.discount_vnd) for share in shares] == [
        ("1:INTERNAL", 0), ("2:EXTERNAL", 5000),
    ]


def test_high_verified_payos_floor_is_method_specific(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "payos_verified_min_order_vnd", 3000)
    assert policy.minimum_for("PAYOS") == 3000
    assert policy.minimum_for("COD") == policy.minimum_for("WALLET") == 1000
    with pytest.raises(HTTPException, match="CHECKOUT_MINIMUM_PAYABLE"):
        routes._checkout_total(Decimal(2999), Decimal(0), Decimal(0), payment_method="PAYOS")


def test_academic_policy_is_unchanged(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "academic_demo")
    assert policy.minimum_for("COD") is None
    assert routes._checkout_total(Decimal(999), Decimal(0), Decimal(0)) == 999
