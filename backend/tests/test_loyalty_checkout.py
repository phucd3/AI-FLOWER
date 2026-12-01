from decimal import Decimal
from random import Random

import pytest
from fastapi import HTTPException

from app.services import loyalty_checkout
from app.services.commercial_vouchers import refund_shares
from app.services.commercial_money import commission_base


def test_voucher_commission_basis_is_limited_to_eligible_shop_and_sku():
    policy = {"commission_basis":"SELLER_GOODS_BEFORE_COMMISSION"}
    assert commission_base(90, 0, {21:10}, {11}, policy) == 90
    assert commission_base(160, 12, {11:8, 12:10}, {11}, policy) == 180


@pytest.mark.parametrize("seed", range(128))
def test_points_conserved_across_shops_and_lines(seed):
    rng = Random(seed)
    prices = [rng.randint(0, 1_000_000) for _ in range(rng.randint(1, 22))]
    rate, available = rng.randint(1, 1000), rng.randint(1, 1000)
    lines = {i: (i % 4, Decimal(price)) for i, price in enumerate(prices)}
    cap = loyalty_checkout.point_limit(lines, rate, 10, available)
    plan = loyalty_checkout.allocate(lines, cap, rate)
    assert sum(plan.parcel_points.values()) == cap
    assert sum(plan.item_vnd.values()) == cap * rate <= sum(prices) // 10
    assert all(0 <= amount <= lines[i][1] for i, amount in plan.item_vnd.items())
    for shop_id, points in plan.parcel_points.items():
        assert sum(v for i, v in plan.item_vnd.items() if lines[i][0] == shop_id) == points * rate
    assert plan == loyalty_checkout.allocate(dict(reversed(list(lines.items()))), cap, rate)


def test_stacking_cap_uses_only_post_voucher_goods():
    lines = {1: (7, Decimal(990)), 2: (9, Decimal(0))}
    assert loyalty_checkout.point_limit(lines, 100, 10, 9) == 0
    with pytest.raises(HTTPException):
        loyalty_checkout.allocate({1: (7, Decimal(99))}, 1, 100)


@pytest.mark.parametrize("seed", range(128))
def test_partial_voucher_refunds_conserve_each_funder(seed):
    rng = Random(seed)
    cash = Decimal(rng.randint(1, 9_999_999_999))
    seller, platform = (Decimal(rng.randint(0, 500_000)) for _ in range(2))
    cuts = sorted({Decimal(0), cash, *(Decimal(rng.randint(0, int(cash))) for _ in range(10))})
    shares = [refund_shares(cash, after, before, seller, platform) for before, after in zip(cuts, cuts[1:])]
    assert all(s >= 0 and p >= 0 for s, p in shares)
    assert sum(s for s, _ in shares) == seller
    assert sum(p for _, p in shares) == platform
