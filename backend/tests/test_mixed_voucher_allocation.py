from decimal import Decimal
from itertools import permutations

import pytest

from app.services.mixed_voucher_allocation import (
    VoucherAllocationShare,
    VoucherAllocationTarget,
    allocate_mixed_voucher,
)


def test_cart_wide_discount_allocated_once_regardless_of_group_iteration_order():
    targets = [
        VoucherAllocationTarget(11, "shop-1:internal", 6001),
        VoucherAllocationTarget(19, "shop-1:external", 4000),
        VoucherAllocationTarget(23, "shop-2:internal", 1000),
    ]
    expected = (
        VoucherAllocationShare(11, "shop-1:internal", 6001, 546, 0, 546),
        VoucherAllocationShare(19, "shop-1:external", 4000, 364, 0, 364),
        VoucherAllocationShare(23, "shop-2:internal", 1000, 91, 0, 91),
    )
    for order in permutations(targets):
        assert allocate_mixed_voucher(order, discount_vnd=1001, platform_bps=10_000) == expected
    assert sum(row.discount_vnd for row in expected) == 1001


def test_one_dong_remainder_and_funding_are_rounded_on_whole_plan():
    targets = [
        VoucherAllocationTarget(11, "internal", 6001),
        VoucherAllocationTarget(19, "external", 4000),
    ]
    shares = allocate_mixed_voucher(targets, discount_vnd=1001, platform_bps=2500)
    assert [(row.discount_vnd, row.seller_vnd, row.platform_vnd) for row in shares] == [
        (601, 451, 150), (400, 300, 100),
    ]
    assert all(row.discount_vnd == row.seller_vnd + row.platform_vnd for row in shares)


def test_eligible_freight_total_cannot_move_discount_to_another_bucket():
    freight = [VoucherAllocationTarget(7, "external", 25), VoucherAllocationTarget(4, "internal", 4)]
    assert [row.discount_vnd for row in allocate_mixed_voucher(freight, discount_vnd=29, platform_bps=10_000)] == [4, 25]
    with pytest.raises(ValueError, match="exceeds"):
        allocate_mixed_voucher(freight, discount_vnd=30, platform_bps=10_000)


def test_zero_discount_keeps_stable_zero_shares():
    assert allocate_mixed_voucher([], discount_vnd=0, platform_bps=0) == ()
    assert allocate_mixed_voucher([VoucherAllocationTarget(2, "internal", 50)],
                                  discount_vnd=0, platform_bps=0) == (
        VoucherAllocationShare(2, "internal", 50, 0, 0, 0),
    )


@pytest.mark.parametrize("targets,discount,bps", [
    ([VoucherAllocationTarget(1, "internal", 100), VoucherAllocationTarget(1, "external", 100)], 20, 0),
    ([VoucherAllocationTarget(1, "", 100)], 20, 0),
    ([VoucherAllocationTarget(True, "internal", 100)], 20, 0),
    ([VoucherAllocationTarget(1, "internal", 0)], 20, 0),
    ([VoucherAllocationTarget(1, "internal", Decimal("100"))], 20, 0),
    ([VoucherAllocationTarget(1, "internal", 100)], -1, 0),
    ([VoucherAllocationTarget(1, "internal", 100)], Decimal("20"), 0),
    ([VoucherAllocationTarget(1, "internal", 100)], 20, True),
    ([VoucherAllocationTarget(1, "internal", 100)], 20, 10_001),
])
def test_rejects_invalid_allocation_inputs(targets, discount, bps):
    with pytest.raises(ValueError):
        allocate_mixed_voucher(targets, discount_vnd=discount, platform_bps=bps)
