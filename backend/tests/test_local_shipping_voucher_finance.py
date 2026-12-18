from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction

import pytest

from app.api.routes import ShippingVoucherPreviewProofIn
from app.services import shipping_voucher_preview as preview
from app.services import shipping_voucher_pricing as pricing


@pytest.mark.parametrize(('freight', 'rate'), [
    (1, '0.50'),
    (1003, '0.80'),
    (1004, '0.80'),
    (1005, '0.90'),
    (1005, '0.00'),
    (1005, '1.00'),
    (7200, '0.83333'),
])
def test_internal_quote_signs_whole_vnd_driver_entitlement(monkeypatch, freight, rate):
    monkeypatch.setattr(preview, 'available', lambda db: True)
    monkeypatch.setattr(preview.settings, 'driver_earning_rate', Decimal(rate))
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    proof = preview.quote_proof(
        None, 1, 2, 'INTERNAL', 'Hà Nội', [12, 11], expires_at.date(),
        Decimal(12_000), Decimal(freight), expires_at,
    )
    expected = int(freight * Fraction(rate) + Fraction(1, 2))
    assert proof is not None
    signed_group, = preview._verified_groups(1, [ShippingVoucherPreviewProofIn.model_validate(proof)])
    assert signed_group.driver_entitlement_vnd == expected
    assert signed_group.original_shipping_vnd == freight


def test_fractional_customer_freight_is_still_ineligible(monkeypatch):
    monkeypatch.setattr(preview, 'available', lambda db: True)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    assert preview.quote_proof(
        None, 1, 2, 'INTERNAL', 'Hà Nội', [11], expires_at.date(),
        Decimal(12_000), Decimal('1003.01'), expires_at,
    ) is None


@pytest.mark.parametrize('funding', ['PLATFORM_FUNDED', 'SELLER_FUNDED'])
def test_local_shipping_preview_preserves_driver_entitlement_and_conserves_freight(funding):
    now = datetime.now(timezone.utc)
    for freight in range(1, 16):
        for entitlement in range(freight + 1):
            quote = pricing.ShippingQuoteGroup(2, 'INTERNAL', '01', 1_000, freight, entitlement)
            for discount in range(1, freight + 1):
                terms = pricing.ShippingVoucherPolicy(
                    funding, frozenset({'INTERNAL'}), now - timedelta(days=1), now + timedelta(days=1),
                    'test-v1', shop_id=quote.shop_id, fixed_vnd=discount,
                )
                result = preview._allocation(terms, [quote], 1, now)
                group, = result['groups']
                # Independently assign each unit of the original freight to its payer.
                payers = [funding] * discount + ['CUSTOMER'] * (freight - discount)
                assert result['status'] == 'PREVIEW_ONLY'
                assert result['total_shipping_discount_vnd'] == discount
                assert group['driver_entitlement_vnd'] == entitlement
                assert group['original_shipping_vnd'] == len(payers)
                assert group['customer_shipping_vnd'] == payers.count('CUSTOMER')
                assert group['platform_funded_vnd'] == payers.count('PLATFORM_FUNDED')
                assert group['seller_funded_vnd'] == payers.count('SELLER_FUNDED')
