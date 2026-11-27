import hmac
import secrets

import pytest

from app.services.payment_providers import (
    PayOSMockCheckout, PaymentIntent, PaymentObservation, PaymentProtocolError, PaymentStatus,
)


@pytest.fixture
def gateway():
    key = secrets.token_hex(16)
    calls, responses = [], {}

    def transport(method, path, payload):
        calls.append((method, path, payload))
        response = responses[method]
        if isinstance(response, Exception):
            raise response
        return response

    return PayOSMockCheckout(key, transport, 'http://localhost/return', 'http://localhost/cancel'), calls, responses


def signed(adapter, data):
    raw = '&'.join(f'{name}={data[name]}' for name in sorted(data))
    return {'code': '00', 'success': True, 'data': data,
            'signature': hmac.digest(adapter.checksum_key.encode(), raw.encode(), 'sha256').hex()}


def test_payos_create_signs_exact_fields_and_only_returns_loopback_links(gateway):
    adapter, calls, responses = gateway
    intent = PaymentIntent('93', 'request-93', 125000)
    data = {'orderCode': 93, 'amount': 125000, 'status': 'PENDING',
            'paymentLinkId': 'link-93', 'checkoutUrl': 'http://localhost/pay/93'}
    responses['POST'] = signed(adapter, data)
    assert adapter.create(intent).provider_link_id == 'link-93'
    method, path, payload = calls[0]
    assert (method, path) == ('POST', '/v2/payment-requests')
    raw = b'amount=125000&cancelUrl=http://localhost/cancel&description=AI FLOWER&orderCode=93&returnUrl=http://localhost/return'
    assert payload['signature'] == hmac.digest(adapter.checksum_key.encode(), raw, 'sha256').hex()
    responses['POST'] = signed(adapter, dict(data, checkoutUrl='https://pay.payos.vn/web/live'))
    with pytest.raises(PaymentProtocolError):
        adapter.create(intent)


@pytest.mark.parametrize('overrides', [{'amount': 120000}, {'amount': '125000'}, {'orderCode': 94},
                                       {'paymentLinkId': 'other'}, {'currency': 'USD'}, {'code': '01'}, {'reference': ''}])
def test_payos_rejects_signed_mismatch(gateway, overrides):
    adapter, _, _ = gateway
    data = {'orderCode': 93, 'amount': 125000, 'code': '00', 'currency': 'VND',
            'paymentLinkId': 'link-93', 'reference': 'bank-ref'}
    intent = PaymentIntent('93', 'request-93', 125000, 'link-93')
    assert adapter.verify_notification(intent, signed(adapter, data)) == PaymentObservation(PaymentStatus.PAID, 'bank-ref')
    with pytest.raises(PaymentProtocolError):
        adapter.verify_notification(intent, signed(adapter, {**data, **overrides}))
    tampered = signed(adapter, dict(data, reference='original-reference'))
    tampered['data']['reference'] = 'modified-reference'
    with pytest.raises(PaymentProtocolError, match='signature'):
        adapter.verify_notification(intent, tampered)


@pytest.mark.parametrize('status,expected', [('PENDING', 'PENDING'), ('CANCELLED', 'CANCELLED'), ('EXPIRED', 'EXPIRED'),
                                           ('FAILED', 'FAILED'), ('PAID', 'PAID'), ('other', 'UNKNOWN')])
def test_payos_query_recovers_missing_webhook_in_mock_only(gateway, status, expected):
    adapter, calls, responses = gateway
    data = {'orderCode': 93, 'amount': 125000, 'id': 'link-93', 'status': status,
            'amountPaid': 125000, 'amountRemaining': 0, 'transactions': [{'reference': 'bank-ref', 'amount': 125000}]}
    intent = PaymentIntent('93', 'request-93', 125000, 'link-93')
    responses['GET'] = {'code': '00', 'data': data}
    assert adapter.query(intent, 'query').status == expected
    assert calls[0][:2] == ('GET', '/v2/payment-requests/93')
    if status == 'PAID':
        data['amountRemaining'] = 1
        assert adapter.query(intent, 'query').status == PaymentStatus.UNKNOWN


def test_payos_timeout_is_not_retried(gateway):
    adapter, calls, responses = gateway
    responses['POST'] = TimeoutError()
    with pytest.raises(TimeoutError):
        adapter.create(PaymentIntent('93', 'request-93', 125000))
    assert len(calls) == 1
