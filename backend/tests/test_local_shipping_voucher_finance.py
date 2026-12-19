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


def test_internal_quote_binds_payment_method_and_enforces_policy_compatibility(monkeypatch):
    from fastapi import HTTPException
    from app.services import local_shipping_vouchers

    monkeypatch.setattr(preview, 'available', lambda db: True)
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=5)

    cod_proof = preview.quote_proof(
        None, 1, 2, 'INTERNAL', 'Hà Nội', [11], expires_at.date(),
        Decimal(12_000), Decimal(9_003), expires_at, payment_method='COD',
    )
    payos_proof = preview.quote_proof(
        None, 1, 2, 'INTERNAL', 'Hà Nội', [11], expires_at.date(),
        Decimal(12_000), Decimal(9_003), expires_at, payment_method='PAYOS',
    )
    assert cod_proof['payment_method'] == 'COD'
    assert payos_proof['payment_method'] == 'PAYOS'

    # Verified with exact method succeeds
    preview._verified_groups(1, [ShippingVoucherPreviewProofIn.model_validate(cod_proof)])
    preview._verified_groups(1, [ShippingVoucherPreviewProofIn.model_validate(payos_proof)])

    # Stripping or swapping payment_method fails HMAC verification
    stripped = {key: value for key, value in payos_proof.items() if key != 'payment_method'}
    with pytest.raises(HTTPException) as exc:
        preview._verified_groups(1, [ShippingVoucherPreviewProofIn.model_validate(stripped)])
    assert exc.value.status_code == 409

    swapped = payos_proof | {'payment_method': 'COD'}
    with pytest.raises(HTTPException) as exc:
        preview._verified_groups(1, [ShippingVoucherPreviewProofIn.model_validate(swapped)])
    assert exc.value.status_code == 409

    # Method cannot be attached to EXTERNAL proofs
    external_proof = preview.quote_proof(
        None, 1, 2, 'EXTERNAL', 'Hà Nội', [12], expires_at.date(),
        Decimal(12_000), Decimal(35_000), expires_at, payment_method='PAYOS',
    )
    assert 'payment_method' not in external_proof
    with pytest.raises(HTTPException) as exc:
        preview._verified_groups(1, [ShippingVoucherPreviewProofIn.model_validate(external_proof | {'payment_method': 'PAYOS'})])
    assert exc.value.status_code == 422

    # Policy compatibility enforces legacy COD vs prepaid PAYOS strictly
    legacy_cod = pricing.ShippingVoucherPolicy(
        'PLATFORM_FUNDED', frozenset({'INTERNAL'}), now - timedelta(days=1), now + timedelta(days=1),
        'shipping-local-v1', shop_id=2, fixed_vnd=2_000,
    )
    prepaid_payos = pricing.ShippingVoucherPolicy(
        'PLATFORM_FUNDED', frozenset({'INTERNAL'}), now - timedelta(days=1), now + timedelta(days=1),
        local_shipping_vouchers.PREPAID_VERSION, shop_id=2, fixed_vnd=2_000,
    )
    external_only = pricing.ShippingVoucherPolicy(
        'PLATFORM_FUNDED', frozenset({'EXTERNAL'}), now - timedelta(days=1), now + timedelta(days=1),
        'shipping-ext-v1', shop_id=2, fixed_vnd=2_000,
    )
    assert preview.policy_payment_method(legacy_cod) == 'COD'
    assert preview.policy_payment_method(prepaid_payos) == 'PAYOS'
    assert preview.policy_payment_method(external_only) is None

    cod_model = ShippingVoucherPreviewProofIn.model_validate(cod_proof)
    payos_model = ShippingVoucherPreviewProofIn.model_validate(payos_proof)
    assert preview._require_policy_payment_method(None, legacy_cod, [cod_model]) == 'COD'
    with pytest.raises(HTTPException) as exc:
        preview._require_policy_payment_method(None, legacy_cod, [payos_model])
    assert exc.value.status_code == 422

    monkeypatch.setattr(local_shipping_vouchers, 'prepaid_available', lambda db: True)
    assert preview._require_policy_payment_method(None, prepaid_payos, [payos_model]) == 'PAYOS'
    with pytest.raises(HTTPException) as exc:
        preview._require_policy_payment_method(None, prepaid_payos, [cod_model])
    assert exc.value.status_code == 422

    # P2-1: unbound legacy proof (payment_method=None) must NOT be accepted for PAYOS policies
    unbound_proof = preview.quote_proof(
        None, 1, 2, 'INTERNAL', 'Hà Nội', [11], expires_at.date(),
        Decimal(12_000), Decimal(9_003), expires_at, payment_method=None,
    )
    assert 'payment_method' not in unbound_proof
    unbound_model = ShippingVoucherPreviewProofIn.model_validate(unbound_proof)
    with pytest.raises(HTTPException) as exc:
        preview._require_policy_payment_method(None, prepaid_payos, [unbound_model])
    assert exc.value.status_code == 422
    assert preview._require_policy_payment_method(None, legacy_cod, [unbound_model]) == 'COD'

    monkeypatch.setattr(local_shipping_vouchers, 'prepaid_available', lambda db: False)
    with pytest.raises(HTTPException) as exc:
        preview._require_policy_payment_method(None, prepaid_payos, [payos_model])
    assert exc.value.status_code == 409
    assert preview._require_policy_payment_method(None, external_only, [payos_model]) is None


def test_hold_view_shape_matches_preview_for_cod_and_payos():
    now = datetime.now(timezone.utc)
    cod_row = {
        'code': 'COD-V1', 'status': 'HELD', 'expires_at': now + timedelta(minutes=10), 'discount_vnd': 2000,
        'allocation': [{'shop_id': 1, 'fulfillment': 'INTERNAL', 'policy_version': 'shipping-local-v1', 'shipping_discount_vnd': 2000}],
    }
    payos_row = {
        'code': 'PAYOS-V1', 'status': 'HELD', 'expires_at': now + timedelta(minutes=10), 'discount_vnd': 2000,
        'allocation': [{'shop_id': 1, 'fulfillment': 'INTERNAL', 'policy_version': 'shipping-local-prepaid-v1', 'shipping_discount_vnd': 2000}],
    }
    ext_row = {
        'code': 'EXT-V1', 'status': 'HELD', 'expires_at': now + timedelta(minutes=10), 'discount_vnd': 2000,
        'allocation': [{'shop_id': 1, 'fulfillment': 'EXTERNAL', 'policy_version': 'shipping-ext-v1', 'shipping_discount_vnd': 2000}],
    }
    assert preview._view('h1', cod_row)['groups'][0]['payment_method'] == 'COD'
    assert preview._view('h2', payos_row)['groups'][0]['payment_method'] == 'PAYOS'
    assert 'payment_method' not in preview._view('h3', ext_row)['groups'][0]
