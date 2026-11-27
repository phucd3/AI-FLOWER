import hashlib
import hmac
import io
import json
import secrets
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.services import momo_sandbox as momo


ORDER = "test-order-37"
REQUEST = "test-create-37"
AMOUNT = 125000
PAY_URL = "https://test-payment.momo.vn/v2/gateway/pay?t=mock"
REDIRECT = "https://frontend.example.com/checkout/momo/return"
IPN = "https://backend.example.com/api/v1/payments/momo/ipn"


@pytest.fixture
def adapter():
    return momo.MoMoSandbox("TEST-MERCHANT", secrets.token_hex(16), secrets.token_hex(32))


def sign(adapter, raw):
    return hmac.new(adapter.secret_key.encode(), raw.encode(), hashlib.sha256).hexdigest()


@pytest.fixture
def mock_server(monkeypatch):
    """Deterministic in-memory gateway mock. Eliminates loopback socket permissions dependency."""
    responses, requests = {}, []

    class FakeResponse:
        def __init__(self, data: bytes):
            self._stream = io.BytesIO(data)

        def read(self, size: int = 65537) -> bytes:
            return self._stream.read(size)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    class FakeOpener:
        def open(self, request, timeout=30):
            action = request.full_url.split("/v2/gateway/api/")[-1]
            body_bytes = request.data if isinstance(request.data, bytes) else request.data.encode()
            req_data = json.loads(body_bytes.decode("utf-8"))
            requests.append((action, req_data))
            if action not in responses:
                raise OSError("404 Not Found")
            payload = {key: req_data[key] for key in ("orderId", "requestId", "partnerCode") if key in req_data}
            body = json.dumps({**payload, **responses[action]}).encode()
            return FakeResponse(body)

    monkeypatch.setattr(momo, "build_opener", lambda *args, **kwargs: FakeOpener())
    yield responses, requests


def notification(adapter, **overrides):
    body = dict(partnerCode=adapter.partner_code, orderId=ORDER, requestId=REQUEST, amount=AMOUNT,
                extraData="", message="Fixture", orderInfo="AI FLOWER order", orderType="momo_wallet",
                payType="qr", responseTime=1770000000000, resultCode=0, transId=739)
    body.update(overrides)
    raw = (f"accessKey={adapter.access_key}&amount={body['amount']}&extraData={body['extraData']}"
           f"&message={body['message']}&orderId={body['orderId']}&orderInfo={body['orderInfo']}"
           f"&orderType={body['orderType']}&partnerCode={body['partnerCode']}&payType={body['payType']}"
           f"&requestId={body['requestId']}&responseTime={body['responseTime']}"
           f"&resultCode={body['resultCode']}&transId={body['transId']}")
    body["signature"] = sign(adapter, raw)
    return body


def verify(adapter, body):
    return adapter.verify_ipn(body, order_id=ORDER, request_id=REQUEST, amount=AMOUNT)


def test_create_signs_collection_link_and_returns_only_sandbox_pay_url(adapter, mock_server):
    responses, requests = mock_server
    responses["create"] = {"amount": AMOUNT, "resultCode": 0, "payUrl": PAY_URL}
    assert adapter.create(ORDER, REQUEST, AMOUNT, redirect_url=REDIRECT, ipn_url=IPN) == PAY_URL
    action, sent = requests[0]
    assert action == "create" and sent["autoCapture"] is True and sent["requestType"] == "payWithMethod"
    raw = (f"accessKey={adapter.access_key}&amount={AMOUNT}&extraData=&ipnUrl={IPN}&orderId={ORDER}"
           f"&orderInfo=AI FLOWER order&partnerCode={adapter.partner_code}&redirectUrl={REDIRECT}"
           f"&requestId={REQUEST}&requestType=payWithMethod")
    assert sent["signature"] == sign(adapter, raw)
    assert set(sent).isdisjoint({"accessKey", "secretKey", "userInfo"})
    responses["create"]["payUrl"] = "https://payment.momo.vn/v2/gateway/pay?t=mock"
    with pytest.raises(momo.MoMoProtocolError):
        adapter.create(ORDER, REQUEST, AMOUNT, redirect_url=REDIRECT, ipn_url=IPN)


@pytest.mark.parametrize(("code", "state"), [(0, "SUCCESS"), (1002, "FAILED"), (1003, "CANCELLED"),
                                             (1005, "EXPIRED"), (7002, "PENDING"), (9000, "PENDING")])
def test_signed_ipn_observations(adapter, code, state):
    assert verify(adapter, notification(adapter, resultCode=code)).state == state


@pytest.mark.parametrize("fields", [{"amount": AMOUNT + 1}, {"amount": str(AMOUNT)}, {"orderId": "other"},
                                    {"requestId": "other"}, {"partnerCode": "OTHER"}, {"transId": 0}])
def test_ipn_rejects_even_validly_signed_but_unbound_or_invalid_data(adapter, fields):
    with pytest.raises(momo.MoMoProtocolError):
        verify(adapter, notification(adapter, **fields))


def test_ipn_rejects_tampering_and_other_merchant_keys(adapter):
    body = notification(adapter, resultCode=1003)
    body["resultCode"] = 0
    with pytest.raises(momo.MoMoProtocolError):
        verify(adapter, body)
    unauthorized = momo.MoMoSandbox(adapter.partner_code, adapter.access_key, secrets.token_hex(32))
    with pytest.raises(momo.MoMoProtocolError):
        verify(adapter, notification(unauthorized))


def test_duplicate_and_concurrent_ipn_produce_same_observation_without_io(adapter):
    body = notification(adapter)
    first = verify(adapter, body)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(lambda _: verify(adapter, body), range(12))) == [first] * 12


def test_missing_callback_is_reconciled_by_bound_query(adapter, mock_server):
    responses, requests = mock_server
    responses["query"] = {"amount": AMOUNT, "resultCode": 0, "transId": 739}
    query_id = "test-query-37"
    assert adapter.query(ORDER, query_id, AMOUNT) == momo.MoMoResult(0, 739)
    raw = f"accessKey={adapter.access_key}&orderId={ORDER}&partnerCode={adapter.partner_code}&requestId={query_id}"
    assert requests[0][1]["signature"] == sign(adapter, raw)
    responses["query"]["amount"] = AMOUNT + 1
    with pytest.raises(momo.MoMoProtocolError):
        adapter.query(ORDER, query_id, AMOUNT)


def test_timeout_or_unknown_outcome_does_not_repeat_mutation(adapter, monkeypatch):
    class SlowGateway:
        def open(self, request, *, timeout):
            calls.append(request.full_url)
            assert timeout == 30
            raise TimeoutError

    calls = []
    monkeypatch.setattr(momo, "build_opener", lambda *_args: SlowGateway())
    with pytest.raises(momo.MoMoUnavailable):
        adapter.refund("test-refund-37", "refund-request-37", 25000, 739)
    assert len(calls) == 1


def test_refund_has_new_reference_and_query_checks_unique_matching_entry(adapter, mock_server):
    responses, requests = mock_server
    refund_id, request_id, partial = "test-refund-37", "refund-request-37", 25000
    responses["refund"] = {"amount": partial, "resultCode": 7002, "transId": 0}
    assert adapter.refund(refund_id, request_id, partial, 739).state == "PENDING"
    action, sent = requests[0]
    assert action == "refund" and sent["orderId"] == refund_id and sent["transId"] == 739
    raw = (f"accessKey={adapter.access_key}&amount={partial}&description=AI FLOWER refund&orderId={refund_id}"
           f"&partnerCode={adapter.partner_code}&requestId={request_id}&transId=739")
    assert sent["signature"] == sign(adapter, raw)
    entry = {"orderId": refund_id, "amount": partial, "resultCode": 0, "transId": 999}
    responses["refund/query"] = {"resultCode": 0, "refundTrans": [entry]}
    assert adapter.query_refund(refund_id, "refund-query-37", partial) == momo.MoMoResult(0, 999)
    responses["refund/query"]["refundTrans"] = [entry, entry]
    with pytest.raises(momo.MoMoProtocolError):
        adapter.query_refund(refund_id, "refund-query-37", partial)
