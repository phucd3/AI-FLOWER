"""Shared checkout contracts and the payOS fixture adapter."""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol
from urllib.parse import urlsplit

class PaymentStatus(StrEnum):
    PENDING = 'PENDING'
    PAID = 'PAID'
    FAILED = 'FAILED'
    CANCELLED = 'CANCELLED'
    EXPIRED = 'EXPIRED'
    UNKNOWN = 'UNKNOWN'


class PaymentProtocolError(ValueError):
    pass


@dataclass(frozen=True)
class PaymentIntent:
    reference: str
    request_id: str
    amount_vnd: int
    provider_link_id: str | None = None
    expires_at: int | None = None

    def __post_init__(self):
        if type(self.amount_vnd) is not int or self.amount_vnd <= 0:
            raise PaymentProtocolError('Payment requires a positive whole-VND amount')


@dataclass(frozen=True)
class HostedPayment:
    url: str
    provider_link_id: str | None = None
    qr_payload: str | None = None


@dataclass(frozen=True)
class PaymentObservation:
    status: PaymentStatus
    transaction_id: str | None = None
    provider_link_id: str | None = None


class PaymentProvider(Protocol):
    def create(self, intent: PaymentIntent) -> HostedPayment: ...
    def query(self, intent: PaymentIntent, request_id: str) -> PaymentObservation: ...
    def verify_notification(self, intent: PaymentIntent, body: dict) -> PaymentObservation: ...


def _signed_scalars(fields: dict, checksum_key: str) -> str:
    # Collection webhook fields are flat. Query can contain transaction arrays and is handled separately.
    if any(type(value) not in (str, int, type(None)) for value in fields.values()):
        raise PaymentProtocolError('Unsupported payOS signature data')
    raw = '&'.join(f'{key}={"" if fields[key] is None else fields[key]}' for key in sorted(fields))
    return hmac.new(checksum_key.encode(), raw.encode(), hashlib.sha256).hexdigest()


def _local_fixture(url: str) -> bool:
    parsed = urlsplit(url)
    return (parsed.scheme == 'http' and parsed.hostname in {'127.0.0.1', 'localhost'}
            and parsed.username is None and not parsed.fragment)


@dataclass(frozen=True)
class PayOSMockCheckout:
    """Collection-link wire contract with an injected fixture transport and loopback-only URLs."""

    checksum_key: str = field(repr=False)
    transport: Callable[[str, str, dict | None], dict] = field(repr=False)
    return_url: str
    cancel_url: str

    def __post_init__(self):
        if not self.checksum_key or not all(_local_fixture(url) for url in (self.return_url, self.cancel_url)):
            raise PaymentProtocolError('payOS fixture configuration must use local URLs')

    @staticmethod
    def _order_code(intent: PaymentIntent) -> int:
        if not re.fullmatch(r'[1-9][0-9]{0,15}', intent.reference) or int(intent.reference) > 2**53 - 1:
            raise PaymentProtocolError('Invalid payOS orderCode')
        return int(intent.reference)

    def create(self, intent: PaymentIntent) -> HostedPayment:
        payload = dict(orderCode=self._order_code(intent), amount=intent.amount_vnd, description='AI FLOWER',
                       returnUrl=self.return_url, cancelUrl=self.cancel_url)
        payload['signature'] = _signed_scalars(payload, self.checksum_key)
        data = self._verified_data(self.transport('POST', '/v2/payment-requests', payload))
        self._match(data, intent)
        link_id, url = data.get('paymentLinkId'), data.get('checkoutUrl')
        if data.get('status') != 'PENDING' or not isinstance(link_id, str) or not link_id or not isinstance(url, str) or not _local_fixture(url):
            raise PaymentProtocolError('Unexpected payOS fixture link')
        return HostedPayment(url, link_id)

    def _verified_data(self, body: dict) -> dict:
        data, signature = body.get('data'), body.get('signature')
        if body.get('code') != '00' or not isinstance(data, dict) or not isinstance(signature, str):
            raise PaymentProtocolError('Invalid payOS envelope')
        if not re.fullmatch(r'[0-9a-fA-F]{64}', signature) or not hmac.compare_digest(_signed_scalars(data, self.checksum_key), signature.lower()):
            raise PaymentProtocolError('Invalid payOS signature')
        return data

    def _match(self, data: dict, intent: PaymentIntent) -> None:
        if (type(data.get('orderCode')) is not int or data['orderCode'] != self._order_code(intent)
                or type(data.get('amount')) is not int or data['amount'] != intent.amount_vnd):
            raise PaymentProtocolError('payOS order or amount does not match')

    def verify_notification(self, intent: PaymentIntent, body: dict) -> PaymentObservation:
        data = self._verified_data(body)
        self._match(data, intent)
        transaction_id = data.get('reference')
        if (not intent.provider_link_id or data.get('paymentLinkId') != intent.provider_link_id
                or data.get('currency') != 'VND' or data.get('code') != '00'
                or not isinstance(transaction_id, str) or not transaction_id.strip() or len(transaction_id) > 128):
            raise PaymentProtocolError('Unbound or unsuccessful payOS webhook')
        return PaymentObservation(PaymentStatus.PAID, transaction_id)

    def query(self, intent: PaymentIntent, request_id: str) -> PaymentObservation:
        body = self.transport('GET', f'/v2/payment-requests/{self._order_code(intent)}', None)
        data = body.get('data')
        if body.get('code') != '00' or not isinstance(data, dict):
            raise PaymentProtocolError('Invalid payOS fixture query')
        self._match(data, intent)
        if not intent.provider_link_id or data.get('id') != intent.provider_link_id:
            raise PaymentProtocolError('Unbound payOS fixture query')
        status = data.get('status')
        state = PaymentStatus(status) if isinstance(status, str) and status in PaymentStatus else PaymentStatus.UNKNOWN
        if state != PaymentStatus.PAID:
            return PaymentObservation(state)
        rows = data.get('transactions')
        if (type(data.get('amountPaid')) is not int or data['amountPaid'] != intent.amount_vnd
                or type(data.get('amountRemaining')) is not int or data['amountRemaining'] != 0
                or not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)):
            return PaymentObservation(PaymentStatus.UNKNOWN)
        transaction_id = rows[0].get('reference')
        if (type(rows[0].get('amount')) is not int or rows[0]['amount'] != intent.amount_vnd
                or not isinstance(transaction_id, str) or not transaction_id.strip() or len(transaction_id) > 128):
            return PaymentObservation(PaymentStatus.UNKNOWN)
        return PaymentObservation(PaymentStatus.PAID, transaction_id)
