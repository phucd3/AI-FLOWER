"""MoMo v3 Collection Link transport. Call from a synchronous service or worker."""

import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


_ORIGIN = "https://test-payment.momo.vn"
_GATEWAY = "/v2/gateway/api/"
_CREATE = ("amount", "extraData", "ipnUrl", "orderId", "orderInfo", "partnerCode",
           "redirectUrl", "requestId", "requestType")
_QUERY = ("orderId", "partnerCode", "requestId")
_REFUND = ("amount", "description", "orderId", "partnerCode", "requestId", "transId")
_IPN = ("amount", "extraData", "message", "orderId", "orderInfo", "orderType", "partnerCode",
        "payType", "requestId", "responseTime", "resultCode", "transId")


class MoMoProtocolError(Exception):
    """Invalid, unbound or unauthenticated gateway data."""


class MoMoUnavailable(Exception):
    """Outcome unknown. Reconcile before creating another charge or refund."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _https_url(value: str):
    try:
        if not isinstance(value, str) or re.search(r"[\x00-\x20\x7f\\]", value):
            raise ValueError
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.port not in {None, 443} or url.fragment):
            raise ValueError
        return url
    except ValueError:
        raise MoMoProtocolError("Invalid HTTPS URL") from None


def _amount(value: int) -> None:
    if type(value) is not int or not 1000 <= value <= 50_000_000:
        raise MoMoProtocolError("Invalid amount in whole VND")


def _match(data: dict, **expected) -> None:
    if any(type(data.get(key)) is not type(value) or data[key] != value for key, value in expected.items()):
        raise MoMoProtocolError("Gateway response does not match the stored request")


@dataclass(frozen=True)
class MoMoResult:
    code: int
    transaction_id: int

    @property
    def state(self) -> str:
        if self.code == 0:
            return "SUCCESS"
        if self.code in {1003, 1017}:
            return "CANCELLED"
        if self.code == 1005:
            return "EXPIRED"
        if self.code in {1001, 1002, 1004, 1006, 1007}:
            return "FAILED"
        return "PENDING"


def _result(data: dict) -> MoMoResult:
    code, trans_id = data.get("resultCode"), data.get("transId")
    if (type(code) is not int or type(trans_id) is not int or not 0 <= trans_id < 2**63
            or (code == 0 and trans_id == 0)):
        raise MoMoProtocolError("Invalid gateway result")
    return MoMoResult(code, trans_id)


@dataclass(frozen=True)
class MoMoSandbox:
    partner_code: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)

    def __post_init__(self):
        if not all(value.strip() for value in (self.partner_code, self.access_key, self.secret_key)):
            raise MoMoProtocolError("Incomplete sandbox configuration")

    def _sign(self, fields: tuple[str, ...], data: dict) -> str:
        raw = "&".join([f"accessKey={self.access_key}", *(f"{key}={data[key]}" for key in fields)])
        return hmac.new(self.secret_key.encode(), raw.encode(), hashlib.sha256).hexdigest()

    def _post(self, action: str, fields: tuple[str, ...], *, order_id: str, request_id: str, **params) -> dict:
        if len(order_id) > 64 or not re.fullmatch(r"[0-9a-zA-Z]+(?:[-_.]+[0-9a-zA-Z]+)*", order_id):
            raise MoMoProtocolError("Invalid merchant order ID")
        if not re.fullmatch(r"[0-9a-zA-Z._-]{1,50}", request_id):
            raise MoMoProtocolError("Invalid merchant request ID")
        payload = dict(partnerCode=self.partner_code, orderId=order_id, requestId=request_id, lang="vi", **params)
        payload["signature"] = self._sign(fields, payload)
        request = Request(_ORIGIN + _GATEWAY + action, json.dumps(payload).encode(),
                          {"Content-Type": "application/json; charset=UTF-8"}, method="POST")
        try:
            with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=30) as response:
                body = response.read(65537)
        except (OSError, HTTPException):
            raise MoMoUnavailable("Sandbox request outcome is unknown") from None
        if len(body) > 65536:
            raise MoMoProtocolError("Oversized sandbox response")
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            raise MoMoProtocolError("Invalid sandbox response") from None
        if not isinstance(data, dict):
            raise MoMoProtocolError("Invalid sandbox response")
        _match(data, partnerCode=self.partner_code, orderId=order_id, requestId=request_id)
        return data

    def create(self, order_id: str, request_id: str, amount: int, *, redirect_url: str, ipn_url: str) -> str:
        _amount(amount)
        _https_url(redirect_url)
        ipn = _https_url(ipn_url)
        if ipn.query:
            raise MoMoProtocolError("IPN URL must have no query string")
        data = self._post("create", _CREATE, order_id=order_id, request_id=request_id, amount=amount,
                          orderInfo="AI FLOWER order", redirectUrl=redirect_url, ipnUrl=ipn_url,
                          extraData="", requestType="payWithMethod", autoCapture=True)
        _match(data, amount=amount, resultCode=0)
        pay_url = data.get("payUrl")
        if _https_url(pay_url).hostname != "test-payment.momo.vn":
            raise MoMoProtocolError("Unexpected sandbox payment URL")
        return pay_url

    def verify_ipn(self, data: dict, *, order_id: str, request_id: str, amount: int) -> MoMoResult:
        _amount(amount)
        int_fields = {"amount", "responseTime", "resultCode", "transId"}
        if any(type(data.get(key)) is not (int if key in int_fields else str) for key in _IPN):
            raise MoMoProtocolError("Invalid payment notification")
        signature = data.get("signature")
        if (not isinstance(signature, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", signature)
                or not hmac.compare_digest(self._sign(_IPN, data), signature.lower())):
            raise MoMoProtocolError("Invalid payment notification signature")
        _match(data, partnerCode=self.partner_code, orderId=order_id, requestId=request_id,
               amount=amount, orderType="momo_wallet", orderInfo="AI FLOWER order", extraData="")
        return _result(data)

    def query(self, order_id: str, request_id: str, amount: int) -> MoMoResult:
        _amount(amount)
        data = self._post("query", _QUERY, order_id=order_id, request_id=request_id)
        _match(data, amount=amount)
        return _result(data)

    def refund(self, refund_id: str, request_id: str, amount: int, purchase_trans_id: int) -> MoMoResult:
        _amount(amount)
        if type(purchase_trans_id) is not int or not 0 < purchase_trans_id < 2**63:
            raise MoMoProtocolError("Invalid original transaction ID")
        data = self._post("refund", _REFUND, order_id=refund_id, request_id=request_id, amount=amount,
                          transId=purchase_trans_id, description="AI FLOWER refund")
        _match(data, amount=amount)
        return _result(data)

    def query_refund(self, refund_id: str, request_id: str, amount: int) -> MoMoResult:
        _amount(amount)
        data = self._post("refund/query", _QUERY, order_id=refund_id, request_id=request_id)
        _match(data, resultCode=0)
        entries = data.get("refundTrans")
        if not isinstance(entries, list):
            raise MoMoProtocolError("Invalid refund query response")
        matches = [row for row in entries if isinstance(row, dict) and row.get("orderId") == refund_id]
        if len(matches) != 1:
            raise MoMoProtocolError("Refund outcome is not uniquely identified")
        _match(matches[0], amount=amount)
        return _result(matches[0])
