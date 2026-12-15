"""Independent expected/actual integer unit and source conservation oracles."""
import pytest
from app.services.external_refund_allocation import CheckoutLine,allocate


def test_checkout_cash_not_current_list_price_and_full_commission_close_exactly():
    lines=[CheckoutLine(1,3,80000,10000,10000,0,10000,0,'PRORATE_VERIFIED_LINES')]
    rows=[]
    for prior in range(3):rows+=allocate(lines,4500,{1:prior},{1:1})
    assert [row['cash_vnd'] for row in rows]==[26667,26666,26667]
    assert sum(row['cash_vnd'] for row in rows)==80000
    assert sum(row['seller_discount_vnd'] for row in rows)==10000
    assert sum(row['platform_voucher_vnd'] for row in rows)==10000
    assert sum(row['commission_vnd'] for row in rows)==4500
    assert sum(row['seller_recovery_vnd'] for row in rows)==85500


def test_zero_cash_unit_still_reverses_funding_without_fabricated_buyer_refund():
    line=CheckoutLine(1,3,1,0,2,0,2)
    rows=[allocate([line],1,{1:q},{1:1})[0] for q in range(3)]
    assert [row['cash_vnd'] for row in rows]==[0,1,0]
    assert [row['platform_voucher_vnd'] for row in rows]==[1,0,1]
    assert sum(row['commission_vnd'] for row in rows)==1
    assert all(row['seller_recovery_vnd']>=0 for row in rows)


@pytest.mark.parametrize('policy,expected',[('RETAIN',0),('PRORATE_VERIFIED_LINES',20000)])
def test_economic_funding_reversal_is_separate_from_restoring_voucher_budget(policy,expected):
    row=allocate([CheckoutLine(1,1,80000,10000,10000,refund_budget=policy)],4000,{}, {1:1})[0]
    assert row['cash_vnd']==80000 and row['platform_voucher_vnd']==10000
    assert row['seller_recovery_vnd']==86000
    assert row['budget_seller_vnd']+row['budget_platform_vnd']==expected


@pytest.mark.parametrize('quantity',[2,3,7,100])
def test_all_partial_units_conserve_every_source_and_commission(quantity):
    lines=[CheckoutLine(1,quantity,101,17,19,11,19,11),CheckoutLine(2,2,200)]
    all_rows=[]
    for q in range(quantity):all_rows+=allocate(lines,31,{1:q},{1:1})
    all_rows+=allocate(lines,31,{1:quantity},{2:2})
    full=allocate(lines,31,{}, {1:quantity,2:2})
    for key in ('cash_vnd','seller_discount_vnd','platform_voucher_vnd','loyalty_vnd','commission_vnd','seller_recovery_vnd'):
        assert sum(row[key] for row in all_rows)==sum(row[key] for row in full)
    assert sum(row['commission_vnd'] for row in full)==31


@pytest.mark.parametrize('applied,requested',[({1:2},{1:2}),({}, {2:1}),({}, {1:True}),({1:-1},{1:1}),({}, {})])
def test_foreign_excess_and_malformed_quantities_refused(applied,requested):
    with pytest.raises(ValueError):allocate([CheckoutLine(1,3,100)],5,applied,requested)


def test_commission_follows_whole_cash_to_avoid_negative_recovery_on_rounding_boundary():
    rows=[allocate([CheckoutLine(1,3,2)],1,{1:q},{1:1})[0] for q in range(3)]
    assert [row['cash_vnd'] for row in rows]==[1,0,1]
    assert [row['commission_vnd'] for row in rows]==[1,0,0]
    assert [row['seller_recovery_vnd'] for row in rows]==[0,0,1]


def test_taxable_funding_subset_closes_original_commission_without_over_recovery():
    line=CheckoutLine(1,3,8,2,7,5,3,2)
    partial=[allocate([line],4,{1:q},{1:1})[0] for q in range(3)]
    assert sum(row['commission_vnd'] for row in partial)==4
    assert sum(row['seller_recovery_vnd'] for row in partial)==16
    assert all(row['seller_recovery_vnd']>=0 for row in partial)
