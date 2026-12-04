"""payOS collection and explicitly invoked payout adapters; no automatic payout retries."""

import hashlib
import hmac
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from http.client import HTTPException
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from app.services.payos_description import ORDER_PREFIX, payment_description
from app.services.payment_providers import HostedPayment, PaymentIntent, PaymentObservation, PaymentProtocolError, PaymentStatus


MAX_BODY = 64 * 1024
USER_AGENT = 'AI-FLOWER/3.5 (+https://aiflower.id.vn)'
LINK_ID = re.compile(r'[0-9a-fA-F]{32}')
BANK_REFERENCE = re.compile(r'[A-Za-z0-9_.:-]{1,128}')
PAYOUT_ID = re.compile(r'[A-Za-z0-9_.:-]{6,128}')


class PayOSUnavailable(RuntimeError):
    """Provider outcome is unknown. Do not repeat a create request."""


class PayOSAmountMismatch(PaymentProtocolError):
    """A successful signed transfer was bound to the link but its amount differs."""

    def __init__(self, transaction_id: str, amount_vnd: int):
        super().__init__('payOS transfer amount mismatch')
        self.transaction_id = transaction_id
        self.amount_vnd = amount_vnd


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _unique_json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise PaymentProtocolError('Duplicate JSON keys')
    return result


def decode_payload(raw: bytes) -> dict:
    try:
        data = json.loads(raw, object_pairs_hook=_unique_json_object)
    except (ValueError, RecursionError):
        raise PaymentProtocolError('Invalid payOS JSON') from None
    if not isinstance(data, dict):
        raise PaymentProtocolError('Invalid payOS JSON object')
    return data


def _transport(method: str, path: str, payload: dict | None, headers: dict) -> dict:
    request = Request('https://api-merchant.payos.vn' + path,
                      json.dumps(payload).encode() if payload is not None else None, headers, method=method)
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=15) as response:
            raw = response.read(MAX_BODY + 1)
    except (OSError, HTTPException):
        raise PayOSUnavailable('payOS response unavailable') from None
    if len(raw) > MAX_BODY:
        raise PaymentProtocolError('Oversized payOS response')
    return decode_payload(raw)


def _wire_value(value) -> str:
    if value is None or value in ('null', 'undefined'):
        return ''
    if isinstance(value, list):
        items = [dict(sorted(item.items())) if isinstance(item, dict) else item for item in value]
        return json.dumps(items, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    if isinstance(value, dict) and not value:
        return '{}'
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (str, int)):
        return str(value)
    raise PaymentProtocolError('Unsupported payOS signature field')


def sign_data(key: str, data: dict) -> str:
    # Payment-requests signing follows the SDK's object format, with array order preserved.
    message = '&'.join(f'{name}={_wire_value(data[name])}' for name in sorted(data))
    return hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest()


def payout_sign_data(key: str, data: dict) -> str:
    """Payout signatures use URL-encoded values; payment-request signing is different."""
    def value(item):
        if item is None or item in ('null', 'undefined'):
            return ''
        if isinstance(item, bool):
            return str(item).lower()
        if isinstance(item, (dict, list)):
            return json.dumps(item, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        if isinstance(item, (str, int)):
            return str(item)
        raise PaymentProtocolError('Unsupported payOS payout signature field')

    safe = "-_.!~*'()"
    message = '&'.join(quote(name, safe=safe) + '=' + quote(value(data[name]), safe=safe)
                       for name in sorted(data))
    return hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest()


def _account_name(value: str) -> str:
    decomposed = unicodedata.normalize('NFD', value.upper().replace('Đ', 'D'))
    plain = ''.join(char for char in decomposed if unicodedata.category(char) != 'Mn')
    return ' '.join(plain.split())


@dataclass(frozen=True)
class PayOSPayout:
    client_id: str = field(repr=False)
    api_key: str = field(repr=False)
    checksum_key: str = field(repr=False)
    transport: Callable = field(default=_transport, repr=False)

    def _request(self, method: str, suffix: str, payload: dict | None = None,
                 idempotency_key: str | None = None) -> dict:
        headers = {'x-client-id': self.client_id, 'x-api-key': self.api_key,
                   'Content-Type': 'application/json', 'Accept': 'application/json',
                   'User-Agent': USER_AGENT}
        if payload is not None:
            headers['x-signature'] = payout_sign_data(self.checksum_key, payload)
        if idempotency_key:
            headers['x-idempotency-key'] = idempotency_key
        return self.transport(method, '/v1/payouts' + suffix, payload, headers)

    @staticmethod
    def _response(body: dict, expected: dict) -> dict:
        data = body.get('data')
        if body.get('code') != '00' or not isinstance(data, dict):
            raise PaymentProtocolError('Invalid payOS payout response')
        if data.get('referenceId') != expected['referenceId']:
            raise PaymentProtocolError('payOS payout reference mismatch')
        payout_id = data.get('id')
        if not isinstance(payout_id, str) or not PAYOUT_ID.fullmatch(payout_id):
            raise PaymentProtocolError('Invalid payOS payout identifier')
        transactions = data.get('transactions')
        if isinstance(transactions, dict):
            transactions = list(transactions.values())
        if not isinstance(transactions, list) or len(transactions) != 1 or not isinstance(transactions[0], dict):
            raise PaymentProtocolError('payOS payout requires manual reconciliation')
        tx = transactions[0]
        if (tx.get('referenceId') != expected['referenceId']
                or type(tx.get('amount')) is not int or tx['amount'] != expected['amount']
                or tx.get('toBin') != expected['toBin']
                or tx.get('toAccountNumber') != expected['toAccountNumber']):
            raise PaymentProtocolError('payOS payout destination or amount mismatch')
        returned_name = tx.get('toAccountName')
        if returned_name is not None and (not isinstance(returned_name, str)
                or _account_name(returned_name) != _account_name(expected['toAccountName'])):
            raise PaymentProtocolError('payOS payout beneficiary name mismatch')
        state = tx.get('state')
        if state not in {'PENDING', 'PROCESSING', 'SUCCEEDED', 'FAILED'}:
            raise PaymentProtocolError('Unknown payOS payout state')
        result = {'id': payout_id, 'reference_id': expected['referenceId'], 'state': state,
                  'amount': tx['amount'], 'to_bin': tx['toBin'], 'to_account_number': tx['toAccountNumber']}
        reference = tx.get('reference')
        if isinstance(reference, str) and BANK_REFERENCE.fullmatch(reference):
            result['transaction_reference'] = reference
        return result

    def create(self, *, reference_id: str, amount: int, description: str, to_bin: str,
               account_number: str, account_name: str, idempotency_key: str) -> dict:
        payload = {'referenceId': reference_id, 'amount': amount, 'description': description,
                   'toBin': to_bin, 'toAccountNumber': account_number}
        expected = {**payload, 'toAccountName': account_name}
        return self._response(self._request('POST', '', payload, idempotency_key), expected)

    def query(self, payout_id: str, *, expected: dict) -> dict:
        if not isinstance(payout_id, str) or not PAYOUT_ID.fullmatch(payout_id):
            raise PaymentProtocolError('Invalid payOS payout identifier')
        result = self._response(self._request('GET', '/' + quote(payout_id, safe='')), expected)
        if result['id'] != payout_id:
            raise PaymentProtocolError('payOS payout identifier mismatch')
        return result


def order_code(reference: str) -> int:
    if not re.fullmatch(r'[1-9][0-9]{0,15}', reference) or int(reference) > 2**53 - 1:
        raise PaymentProtocolError('Invalid payOS orderCode')
    return int(reference)


def _id(value, pattern: re.Pattern) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise PaymentProtocolError('Invalid payOS identifier')
    return value


@dataclass(frozen=True)
class PayOSCheckout:
    client_id: str = field(repr=False)
    api_key: str = field(repr=False)
    checksum_key: str = field(repr=False)
    return_url: str = ''
    transport: Callable = field(default=_transport, repr=False)
    description_prefix: str = ORDER_PREFIX

    def _request(self, method: str, suffix: str = '', payload: dict | None = None) -> dict:
        return self.transport(method, '/v2/payment-requests' + suffix, payload,
                              {'x-client-id': self.client_id, 'x-api-key': self.api_key,
                               'Content-Type': 'application/json', 'Accept': 'application/json',
                               'User-Agent': USER_AGENT})

    def signed_data(self, body: dict) -> dict:
        data, signature = body.get('data'), body.get('signature')
        if (body.get('code') != '00' or not isinstance(data, dict) or not isinstance(signature, str)
                or not re.fullmatch(r'[0-9a-fA-F]{64}', signature) or not self.checksum_key):
            raise PaymentProtocolError('Invalid payOS envelope')
        try:
            expected = sign_data(self.checksum_key, data)
        except (ValueError, RecursionError, UnicodeError):
            raise PaymentProtocolError('Invalid payOS signature data') from None
        if not hmac.compare_digest(expected, signature.lower()):
            raise PaymentProtocolError('Invalid payOS signature')
        return data

    @staticmethod
    def _bind(data: dict, intent: PaymentIntent) -> None:
        if (type(data.get('orderCode')) is not int or data['orderCode'] != order_code(intent.reference)
                or type(data.get('amount')) is not int or data['amount'] != intent.amount_vnd):
            raise PaymentProtocolError('payOS reference or amount mismatch')

    def create(self, intent: PaymentIntent) -> HostedPayment:
        if not self.return_url or type(intent.expires_at) is not int or not 0 < intent.expires_at < 2**31:
            raise PaymentProtocolError('Invalid payOS create parameters')
        data = dict(orderCode=order_code(intent.reference), amount=intent.amount_vnd,
                    description=payment_description(intent.reference, self.description_prefix),
                    returnUrl=self.return_url, cancelUrl=self.return_url)
        body = self._request('POST', payload={**data, 'expiredAt': intent.expires_at,
                                              'signature': sign_data(self.checksum_key, data)})
        response = self.signed_data(body)
        self._bind(response, intent)
        link_id = _id(response.get('paymentLinkId'), LINK_ID)
        link, qr = response.get('checkoutUrl'), response.get('qrCode')
        expected_link = f'https://pay.payos.vn/web/{link_id}'
        if (response.get('status') != 'PENDING' or response.get('currency') != 'VND'
                or link != expected_link or not isinstance(qr, str)
                or not qr.startswith('000201') or not 20 <= len(qr) <= 4096 or not qr.isprintable()):
            raise PaymentProtocolError('Unexpected payOS checkout data')
        return HostedPayment(link, link_id, qr)

    def verify_notification(self, intent: PaymentIntent, body: dict) -> PaymentObservation:
        data = self.signed_data(body)
        link_id = _id(data.get('paymentLinkId'), LINK_ID)
        code, amount = data.get('orderCode'), data.get('amount')
        if (body.get('success') is not True or data.get('code') != '00' or data.get('currency') != 'VND'
                or intent.provider_link_id != link_id or type(code) is not int or code != order_code(intent.reference)
                or type(amount) is not int or not 0 < amount <= 2**63 - 1):
            raise PaymentProtocolError('Unbound or unsuccessful payOS webhook')
        transaction_id = _id(data.get('reference'), BANK_REFERENCE)
        if amount != intent.amount_vnd:
            raise PayOSAmountMismatch(transaction_id, amount)
        return PaymentObservation(PaymentStatus.PAID, transaction_id, link_id)

    def query(self, intent: PaymentIntent, request_id: str = '') -> PaymentObservation:
        data = self.signed_data(self._request('GET', f'/{order_code(intent.reference)}'))
        self._bind(data, intent)
        link_id = _id(data.get('id'), LINK_ID)
        if intent.provider_link_id is not None and link_id != intent.provider_link_id:
            raise PaymentProtocolError('payOS link ID mismatch')
        status, paid, remaining = data.get('status'), data.get('amountPaid'), data.get('amountRemaining')
        if type(paid) is not int or type(remaining) is not int:
            raise PaymentProtocolError('Invalid payOS query amounts')
        if status == 'PAID':
            transfers = data.get('transactions')
            if (paid != intent.amount_vnd or remaining != 0 or not isinstance(transfers, list)
                    or len(transfers) != 1 or not isinstance(transfers[0], dict)
                    or type(transfers[0].get('amount')) is not int or transfers[0]['amount'] != paid):
                raise PaymentProtocolError('Partial or multiple transfers require manual reconciliation')
            return PaymentObservation(PaymentStatus.PAID, _id(transfers[0].get('reference'), BANK_REFERENCE), link_id)
        if paid != 0 or remaining != intent.amount_vnd:
            raise PaymentProtocolError('Nonzero partial transfer requires manual reconciliation')
        state = PaymentStatus(status) if isinstance(status, str) and status in PaymentStatus else PaymentStatus.UNKNOWN
        return PaymentObservation(state, provider_link_id=link_id)


def valid_frontend_origin(origin: str) -> bool:
    try:
        parsed = urlsplit(origin)
        return bool(parsed.hostname and origin == f'https://{parsed.hostname}')
    except ValueError:
        return False
