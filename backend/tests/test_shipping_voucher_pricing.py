from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from app.services.shipping_voucher_pricing import (
    ShippingQuoteGroup, ShippingRefundAmounts, ShippingVoucherPolicy, allocate_shipping_voucher, shipping_refund,
)


NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)
EXTERNAL = ShippingQuoteGroup(1, 'EXTERNAL', '79', 400_000, 60_000)
INTERNAL = ShippingQuoteGroup(1, 'INTERNAL', '01', 350_000, 40_000, 32_000)
PICKUP = ShippingQuoteGroup(1, 'PICKUP', '01', 900_000, 0)


def policy(**changes):
    values = dict(funding_source='PLATFORM_FUNDED', methods=frozenset({'INTERNAL', 'EXTERNAL'}),
                  starts_at=NOW-timedelta(days=1), ends_at=NOW+timedelta(days=1), version='shipping-test-v1',
                  fixed_vnd=20_000)
    return ShippingVoucherPolicy(**(values | changes))


def allocate(terms, *groups, customer=10, at=NOW):
    return allocate_shipping_voucher(terms, groups, customer_id=customer, at=at)


@pytest.mark.parametrize('funding,platform,seller,entitlement', [
    ('PLATFORM_FUNDED', 20_000, 0, 60_000), ('SELLER_FUNDED', 0, 20_000, 40_000),
])
def test_external_splits_cash_and_seller_entitlement(funding, platform, seller, entitlement):
    line, = allocate(policy(funding_source=funding, shop_id=1), EXTERNAL)
    assert (line.customer_shipping_vnd, line.platform_funded_vnd, line.seller_funded_vnd,
            line.seller_freight_entitlement_vnd, line.quote.driver_entitlement_vnd) == (
                40_000, platform, seller, entitlement, 0)


@pytest.mark.parametrize('funding', ['PLATFORM_FUNDED', 'SELLER_FUNDED'])
def test_internal_driver_and_cash_remain_distinct(funding):
    line, = allocate(policy(funding_source=funding, shop_id=1, fixed_vnd=100_000), INTERNAL)
    assert line.customer_shipping_vnd == 0
    assert line.quote.driver_entitlement_vnd == 32_000 and line.seller_freight_entitlement_vnd == 0
    amounts = shipping_refund(line, prior=ShippingRefundAmounts(), before_handoff=True)
    assert amounts.customer_vnd == 0
    assert (amounts.platform_reversed_vnd, amounts.seller_reversed_vnd) == ((40_000, 0) if funding == 'PLATFORM_FUNDED' else (0, 40_000))


def test_multi_group_rounding_excludes_pickup_and_is_order_independent():
    terms = policy(fixed_vnd=None, percentage_bps=5, max_discount_vnd=49)
    first = allocate(terms, PICKUP, INTERNAL, EXTERNAL)
    assert first == allocate(terms, EXTERNAL, PICKUP, INTERNAL)
    assert [(line.quote.fulfillment, line.shipping_discount_vnd) for line in first] == [('EXTERNAL', 29), ('INTERNAL', 20)]


@pytest.mark.parametrize('terms,groups,customer,at', [
    (policy(shop_id=2), [INTERNAL], 10, NOW),
    (policy(methods=frozenset({'EXTERNAL'})), [INTERNAL], 10, NOW),
    (policy(destinations=frozenset({'48'})), [INTERNAL], 10, NOW),
    (policy(customer_id=9), [INTERNAL], 10, NOW),
    (policy(min_subtotal_vnd=400_000), [INTERNAL, PICKUP], 10, NOW),
    (policy(), [INTERNAL], 10, NOW+timedelta(days=1)),
    (policy(), [PICKUP], 10, NOW),
    (policy(), [INTERNAL, INTERNAL], 10, NOW),
])
def test_scope_and_expiry_fail_closed(terms, groups, customer, at):
    with pytest.raises(ValueError):
        allocate(terms, *groups, customer=customer, at=at)


@pytest.mark.parametrize('changes', [dict(funding_source='CO_FUNDED'), dict(funding_source=None),
    dict(funding_source='SELLER_FUNDED'), dict(fixed_vnd=True), dict(fixed_vnd=-1),
    dict(fixed_vnd=10_000_000_000), dict(fixed_vnd=None, percentage_bps=10001)])
def test_malformed_policy_is_rejected(changes):
    with pytest.raises(ValueError):
        policy(**changes)


def test_verified_partial_cash_never_reverses_full_subsidy_automatically():
    line, = allocate(policy(), EXTERNAL)
    zero = ShippingRefundAmounts()
    with pytest.raises(ValueError, match='FinancialCase'):
        shipping_refund(line, prior=zero)
    first = shipping_refund(line, prior=zero, authorized=ShippingRefundAmounts(customer_vnd=10_000))
    assert first.platform_reversed_vnd == 0
    authorized = ShippingRefundAmounts(customer_vnd=30_000, platform_reversed_vnd=2_000)
    assert shipping_refund(line, prior=first, authorized=authorized) == authorized
    with pytest.raises(ValueError, match='vượt'):
        shipping_refund(line, prior=first, authorized=replace(authorized, customer_vnd=30_001))


def test_full_subsidy_allows_explicit_non_cash_adjustment_only():
    line, = allocate(policy(fixed_vnd=60_000), EXTERNAL)
    assert line.customer_shipping_vnd == 0 and line.seller_freight_entitlement_vnd == 60_000
    recovery = ShippingRefundAmounts(platform_reversed_vnd=5_000)
    assert shipping_refund(line, prior=ShippingRefundAmounts(), authorized=recovery) == recovery
    with pytest.raises(ValueError, match='vượt'):
        shipping_refund(line, prior=ShippingRefundAmounts(), authorized=ShippingRefundAmounts(customer_vnd=1))
