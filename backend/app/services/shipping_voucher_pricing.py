"""Whole-VND projections for a shipping voucher backed by authoritative quotes."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from app.services.commercial_money import MAX_ORDER_AMOUNT, VND, discount_amount
from app.services.mixed_voucher_allocation import VoucherAllocationTarget, allocate_mixed_voucher


FundingSource = Literal['PLATFORM_FUNDED', 'SELLER_FUNDED']
CarrierMethod = Literal['INTERNAL', 'EXTERNAL', 'PICKUP']
_DELIVERY = {'INTERNAL', 'EXTERNAL'}
_FUNDING = {'PLATFORM_FUNDED', 'SELLER_FUNDED'}


def _vnd(value, *, minimum=0):
    if type(value) is not int or not minimum <= value <= MAX_ORDER_AMOUNT:
        raise ValueError('Số tiền phải là VND nguyên trong giới hạn đơn hàng.')


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError('Thời điểm voucher cần có múi giờ.')


@dataclass(frozen=True)
class ShippingVoucherPolicy:
    funding_source: FundingSource
    methods: frozenset[str]
    starts_at: datetime
    ends_at: datetime
    version: str
    shop_id: int | None = None
    customer_id: int | None = None
    destinations: frozenset[str] = frozenset()
    min_subtotal_vnd: int = 0
    max_discount_vnd: int | None = None
    fixed_vnd: int | None = None
    percentage_bps: int | None = None

    def __post_init__(self):
        if self.funding_source not in _FUNDING or not self.methods or not self.methods <= _DELIVERY:
            raise ValueError('Nguồn tài trợ hoặc cách giao của voucher không hợp lệ.')
        if self.funding_source == 'SELLER_FUNDED' and self.shop_id is None:
            raise ValueError('Voucher Seller phải thuộc một Shop.')
        for identifier in (self.shop_id, self.customer_id):
            if identifier is not None and (type(identifier) is not int or identifier <= 0):
                raise ValueError('Định danh phạm vi voucher không hợp lệ.')
        _time(self.starts_at)
        _time(self.ends_at)
        if self.starts_at >= self.ends_at or not self.version.strip():
            raise ValueError('Kiểm tra thời hạn và phiên bản quy tắc voucher.')
        if (self.fixed_vnd is None) == (self.percentage_bps is None):
            raise ValueError('Chọn một hình thức giảm cước.')
        if self.fixed_vnd is not None:
            _vnd(self.fixed_vnd, minimum=1)
        if self.percentage_bps is not None and (type(self.percentage_bps) is not int or
                                                not 1 <= self.percentage_bps <= 10000):
            raise ValueError('Mức giảm theo tỷ lệ phải lớn hơn 0 và không vượt quá 100%.')
        if self.max_discount_vnd is not None:
            _vnd(self.max_discount_vnd, minimum=1)
        _vnd(self.min_subtotal_vnd)


@dataclass(frozen=True)
class ShippingQuoteGroup:
    shop_id: int
    fulfillment: CarrierMethod
    destination: str
    gross_goods_vnd: int
    original_shipping_vnd: int
    driver_entitlement_vnd: int = 0

    def __post_init__(self):
        if type(self.shop_id) is not int or self.shop_id <= 0 or self.fulfillment not in _DELIVERY | {'PICKUP'}:
            raise ValueError('Nhóm giao không hợp lệ.')
        for value in (self.gross_goods_vnd, self.original_shipping_vnd, self.driver_entitlement_vnd):
            _vnd(value)
        if (self.fulfillment != 'INTERNAL' and self.driver_entitlement_vnd or
            self.fulfillment == 'PICKUP' and self.original_shipping_vnd or
            self.driver_entitlement_vnd > self.original_shipping_vnd):
            raise ValueError('Cước và quyền lợi Driver không khớp phương thức giao.')


@dataclass(frozen=True)
class ShippingVoucherAllocation:
    quote: ShippingQuoteGroup
    policy_version: str
    funding_source: FundingSource
    platform_funded_vnd: int
    seller_funded_vnd: int

    @property
    def shipping_discount_vnd(self):
        return self.platform_funded_vnd + self.seller_funded_vnd

    @property
    def customer_shipping_vnd(self):
        return self.quote.original_shipping_vnd - self.shipping_discount_vnd

    @property
    def seller_freight_entitlement_vnd(self):
        return self.customer_shipping_vnd + self.platform_funded_vnd if self.quote.fulfillment == 'EXTERNAL' else 0

    def __post_init__(self):
        _vnd(self.platform_funded_vnd)
        _vnd(self.seller_funded_vnd)
        if (self.funding_source not in _FUNDING or not self.policy_version.strip()
                or not 0 < self.shipping_discount_vnd <= self.quote.original_shipping_vnd
                or self.funding_source == 'PLATFORM_FUNDED' and self.seller_funded_vnd
                or self.funding_source == 'SELLER_FUNDED' and self.platform_funded_vnd):
            raise ValueError('Snapshot tài trợ cước không hợp lệ.')


def shipping_group_eligible(policy, group):
    return (group.fulfillment in policy.methods and group.original_shipping_vnd > 0
            and (policy.shop_id is None or group.shop_id == policy.shop_id)
            and (not policy.destinations or group.destination in policy.destinations))


def allocate_shipping_voucher(policy, groups, *, customer_id, at):
    """Use pre-voucher goods only to qualify; allocate the benefit over freight only."""
    _time(at)
    if not policy.starts_at <= at < policy.ends_at:
        raise ValueError('Voucher cước chưa có hiệu lực hoặc đã hết hạn.')
    if policy.customer_id is not None and policy.customer_id != customer_id:
        raise ValueError('Voucher cước không áp dụng cho tài khoản này.')
    ordered = sorted(groups, key=lambda group: (group.shop_id, group.fulfillment))
    keys = {(group.shop_id, group.fulfillment) for group in ordered}
    if len(keys) != len(ordered):
        raise ValueError('Nhóm giao bị lặp trong phiên checkout.')
    eligible = [group for group in ordered if shipping_group_eligible(policy, group)]
    if not eligible or sum(group.gross_goods_vnd for group in eligible) < policy.min_subtotal_vnd:
        raise ValueError('Các nhóm chưa đủ điều kiện áp dụng voucher cước.')
    shipping = sum(group.original_shipping_vnd for group in eligible)
    ceiling = min(policy.max_discount_vnd or shipping, shipping)
    value = Decimal(policy.fixed_vnd) if policy.fixed_vnd is not None else Decimal(shipping) * policy.percentage_bps / 10000
    discount = int(discount_amount(value, Decimal(ceiling), VND))
    if not discount:
        raise ValueError('Voucher không tạo mức giảm cước VND nguyên.')
    shares = allocate_mixed_voucher(
        (VoucherAllocationTarget(i, f'{group.shop_id}:{group.fulfillment}', group.original_shipping_vnd)
         for i, group in enumerate(eligible, 1)), discount_vnd=discount,
        platform_bps=10000 if policy.funding_source == 'PLATFORM_FUNDED' else 0,
    )
    return tuple(ShippingVoucherAllocation(eligible[share.target_id - 1], policy.version, policy.funding_source,
                                           share.platform_vnd, share.seller_vnd)
                 for share in shares if share.discount_vnd)


@dataclass(frozen=True)
class ShippingRefundAmounts:
    customer_vnd: int = 0
    platform_reversed_vnd: int = 0
    seller_reversed_vnd: int = 0

    def __post_init__(self):
        for amount in (self.customer_vnd, self.platform_reversed_vnd, self.seller_reversed_vnd):
            _vnd(amount)


def remaining_shipping_refund(allocation, previously_verified):
    return ShippingRefundAmounts(allocation.customer_shipping_vnd - previously_verified.customer_vnd,
        allocation.platform_funded_vnd - previously_verified.platform_reversed_vnd,
        allocation.seller_funded_vnd - previously_verified.seller_reversed_vnd)


def shipping_refund(allocation, *, prior, authorized=None, before_handoff=False):
    """Reuse the original-channel cash cap and keep funding reversal independent."""
    remaining = remaining_shipping_refund(allocation, prior)
    if before_handoff:
        if authorized is not None:
            raise ValueError('Hủy trước bàn giao phải dựa trên toàn bộ số cước còn lại.')
        return remaining
    if authorized is None:
        raise ValueError('Cần phân bổ được xác minh trong FinancialCase sau bàn giao.')
    if (authorized.customer_vnd > remaining.customer_vnd or
        authorized.platform_reversed_vnd > remaining.platform_reversed_vnd or
        authorized.seller_reversed_vnd > remaining.seller_reversed_vnd):
        raise ValueError('Khoản hoàn hoặc đảo tài trợ vượt số dư của kiện.')
    return authorized
