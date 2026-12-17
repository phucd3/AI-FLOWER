"""Allocate an already validated voucher once across independent checkout groups."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from app.services.commercial_money import VND, allocate_discount
from app.services.commercial_vouchers import allocate_funding


@dataclass(frozen=True)
class VoucherAllocationTarget:
    target_id: int
    group_key: str
    eligible_vnd: int


@dataclass(frozen=True)
class VoucherAllocationShare:
    target_id: int
    group_key: str
    eligible_vnd: int
    discount_vnd: int
    seller_vnd: int
    platform_vnd: int


def allocate_mixed_voucher(
    targets: Iterable[VoucherAllocationTarget], *, discount_vnd: int, platform_bps: int,
) -> tuple[VoucherAllocationShare, ...]:
    """Return stable whole-VND shares for one goods or freight benefit.

    Callers resolve and authorize group membership, applicable targets, funding,
    and the total discount before allocation. They persist the resulting shares
    and exclusively bind each group to one Order.
    """
    if type(discount_vnd) is not int or discount_vnd < 0:
        raise ValueError("voucher discount must be a nonnegative integer VND")
    if type(platform_bps) is not int or not 0 <= platform_bps <= 10_000:
        raise ValueError("platform funding must be an integer from 0 to 10000 bps")

    by_id = {}
    for target in targets:
        if (not isinstance(target, VoucherAllocationTarget)
                or type(target.target_id) is not int or target.target_id <= 0
                or not isinstance(target.group_key, str) or not target.group_key.strip()
                or type(target.eligible_vnd) is not int or target.eligible_vnd <= 0):
            raise ValueError("each target must have a valid ID, group and positive eligible VND")
        if target.target_id in by_id:
            raise ValueError("voucher allocation target IDs must be unique")
        by_id[target.target_id] = target

    eligible_total = sum(target.eligible_vnd for target in by_id.values())
    if discount_vnd > eligible_total:
        raise ValueError("voucher discount exceeds the eligible total")
    if not discount_vnd:
        return tuple(
            VoucherAllocationShare(item_id, target.group_key, target.eligible_vnd, 0, 0, 0)
            for item_id, target in sorted(by_id.items())
        )

    discounts = allocate_discount(
        ((item_id, Decimal(target.eligible_vnd)) for item_id, target in by_id.items()),
        Decimal(eligible_total), Decimal(discount_vnd), VND,
    )
    funding = allocate_funding(discounts, platform_bps)
    return tuple(
        VoucherAllocationShare(
            item_id, by_id[item_id].group_key, by_id[item_id].eligible_vnd,
            int(discount), int(funding[item_id][0]), int(funding[item_id][1]),
        )
        for item_id, discount in discounts.items()
    )
