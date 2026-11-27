from io import BytesIO
from base64 import b64decode
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from http.client import IncompleteRead
import json
from socket import timeout
from urllib.error import HTTPError, URLError

import pytest

from app.services.intent_model import FlowerVision, GeminiIntentProvider, IntentModelError, IntentQuotaError


def response(**fields):
    return {"candidates": [{
        "finishReason": "STOP", "content": {"parts": [{"text": json.dumps(fields)}]},
    }]}


def test_intent_request_is_bounded_and_returns_typed_output(monkeypatch):
    provider = GeminiIntentProvider("gemini-2.5-flash-lite", "fixture-key")

    def call(request, timeout):
        assert timeout == 4
        assert request.full_url.startswith("https://generativelanguage.googleapis.com/")
        body = json.loads(request.data)
        assert "tools" not in body and body["generationConfig"]["maxOutputTokens"] == 512
        assert "thinkingConfig" not in body["generationConfig"]
        query = json.loads(body["contents"][0]["parts"][0]["text"])
        assert query["message"] == "Tặng mẹ dưới 450k"
        assert len(query["previous_user_turns"]) == 4
        return BytesIO(json.dumps(response(intent="recommendation", max_budget_vnd=450000)).encode())

    monkeypatch.setattr(provider.opener, "open", call)
    result = provider.extract("Tặng mẹ dưới 450k buyer@example.com", ("Hoa trắng",) * 8)
    assert result.max_budget_vnd == 450000 and result.intent == "recommendation"


@pytest.mark.parametrize("output", [
    response(intent="search", product_id=42),
    response(intent="recommendation", max_budget_vnd="300000"),
    response(intent="search", delivery_before="giao lúc nào cũng được"),
    response(intent="charge"),
    {"candidates": [{"finishReason": "MAX_TOKENS"}]},
])
def test_model_cannot_assert_business_data_or_return_invalid_schema(monkeypatch, output):
    provider = GeminiIntentProvider("gemini-2.5-flash-lite", "fixture-key")
    monkeypatch.setattr(provider.opener, "open", lambda *a, **kw: BytesIO(json.dumps(output).encode()))
    with pytest.raises(IntentModelError):
        provider.extract("Tặng mẹ")


def test_intent_timeout_does_not_leak_transport_data(monkeypatch):
    provider = GeminiIntentProvider("gemini-2.5-flash-lite", "fixture-key")

    def fail(*args, **kwargs):
        raise timeout("credential or input must not escape")

    monkeypatch.setattr(provider.opener, "open", fail)
    with pytest.raises(IntentModelError, match="Gemini intent unavailable or invalid") as caught:
        provider.extract("Tặng mẹ")
    assert caught.value.code == "timeout"


@pytest.mark.parametrize(("raw", "code"), [
    (b"not json", "envelope_json"),
    (b'{"candidates":[{"finishReason":"MAX_TOKENS"}]}', "truncated"),
    (json.dumps(response(intent="unknown")).encode(), "answer_schema"),
    (b'{"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"{"}]}}]}', "answer_json"),
])
def test_structured_generation_records_specific_error_codes(monkeypatch, raw, code):
    provider = GeminiIntentProvider("gemini-3.1-flash-lite", "fixture-key")
    monkeypatch.setattr(provider.opener, "open", lambda *args, **kwargs: BytesIO(raw))
    with pytest.raises(IntentModelError) as caught:
        provider.extract("Tặng mẹ")
    assert caught.value.code == code


@pytest.mark.parametrize(("error", "code", "status"), [
    (HTTPError("https://example.invalid", 429, "private", {}, None), "http_429", 429),
    (HTTPError("https://example.invalid", 503, "private", {}, None), "http_error", 503),
    (URLError(TimeoutError("private")), "timeout", None),
])
def test_transport_error_diagnostics_are_sanitized(monkeypatch, error, code, status):
    provider = GeminiIntentProvider("gemini-3.1-flash-lite", "fixture-key")

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(provider.opener, "open", fail)
    with pytest.raises(IntentModelError) as caught:
        provider.extract("Tặng mẹ")
    assert (caught.value.code, caught.value.http_status) == (code, status)
    assert "private" not in str(caught.value)


def test_structured_generation_joins_answer_parts_and_discards_thoughts(monkeypatch):
    provider = GeminiIntentProvider("gemini-3.1-flash-lite", "fixture-key")
    output = {"candidates": [{"finishReason": "STOP", "content": {"parts": [
        {"thought": True, "text": "internal"},
        {"text": '{"intent":'},
        {"text": '"search"}'},
    ]}}]}
    monkeypatch.setattr(provider.opener, "open", lambda *args, **kwargs: BytesIO(json.dumps(output).encode()))
    assert provider.extract("Hoa tulip").intent == "search"


def test_vision_unknown_flower_and_validation(monkeypatch):
    from PIL import Image

    provider = GeminiIntentProvider("gemini-3.1-flash-lite", "fixture-key")
    image = BytesIO()
    Image.new("RGB", (35, 35), "white").save(image, "PNG")
    result = dict(flowers_present="no", species=[], tones=[], palette="uncertain",
                  arrangement="uncertain", shape="uncertain", style="uncertain")

    def reply(request, timeout):
        body = json.loads(request.data)
        assert "inlineData" in body["contents"][0]["parts"][0]
        return BytesIO(json.dumps(response(**result)).encode())

    monkeypatch.setattr(provider.opener, "open", reply)
    assert provider.analyze_evaluation_image(image.getvalue(), "image/png").flowers_present == "no"
    result["species"] = ["rose"]
    with pytest.raises(IntentModelError):
        provider.analyze_evaluation_image(image.getvalue(), "image/png")


def test_vision_preparation_failure_is_local_and_clears_previous_usage(monkeypatch):
    from app.services import intent_model

    provider = GeminiIntentProvider("gemini-3.1-flash-lite", "fixture-key")
    provider.last_usage = {"promptTokenCount": 42}

    def broken_image(*args, **kwargs):
        raise AttributeError("decoder bug")

    def unexpected_network(*args, **kwargs):
        pytest.fail("Preparation errors must not reach Gemini")

    monkeypatch.setattr(intent_model, "prepare_model_image", broken_image)
    monkeypatch.setattr(provider.opener, "open", unexpected_network)
    with pytest.raises(intent_model.IntentImageError) as caught:
        provider.analyze_evaluation_image(b"fixture", "image/jpeg")
    assert caught.value.code == "image_preparation"
    assert provider.last_usage == {}


def test_vision_payload_contains_bounded_base64_jpeg_and_strict_schema(monkeypatch):
    from PIL import Image

    provider = GeminiIntentProvider("gemini-3.1-flash-lite", "fixture-key",
                                    timeout_seconds=20, vision_timeout_seconds=35, vision_max_edge=448)
    raw = BytesIO()
    Image.new("RGB", (800, 200), "yellow").save(raw, "PNG")

    def reply(request, timeout):
        assert timeout == 35
        assert request.full_url.endswith("/models/gemini-3.1-flash-lite:generateContent")
        assert request.get_method() == "POST"
        assert request.get_header("Content-type") == "application/json"
        assert "fixture-key" not in request.full_url
        body = json.loads(request.data)
        config = body["generationConfig"]
        assert config["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}
        assert config["responseMimeType"] == "application/json"
        assert config["maxOutputTokens"] == 512
        assert config["responseJsonSchema"] == FlowerVision.model_json_schema()
        [part] = body["contents"][0]["parts"]
        assert part["inlineData"]["mimeType"] == "image/jpeg"
        with Image.open(BytesIO(b64decode(part["inlineData"]["data"], validate=True))) as prepared:
            assert prepared.format == "JPEG" and prepared.size == (448, 112)
            prepared.load()
        return BytesIO(json.dumps(response(
            flowers_present="yes", species=["daisy"], tones=["yellow"], palette="vivid",
            arrangement="single_species", shape="round", style="uncertain",
        )).encode())

    monkeypatch.setattr(provider.opener, "open", reply)
    assert provider.analyze_evaluation_image(raw.getvalue(), "image/png").species == ["daisy"]
    metrics = provider.last_request_metrics
    assert metrics["image_max_edge"] == 448
    assert metrics["request_bytes"] > metrics["image_jpeg_bytes"] > 0
    assert metrics["open_ms"] >= 0 and metrics["read_ms"] >= 0


@pytest.mark.parametrize(("kind", "code"), [("timeout", "timeout"), ("incomplete", "response_incomplete")])
def test_intent_response_read_diagnostics(monkeypatch, kind, code):
    provider = GeminiIntentProvider("gemini-3.1-flash-lite", "fixture-key", timeout_seconds=20)

    class Response(BytesIO):
        def read(self, count):
            if kind == "timeout":
                raise TimeoutError
            raise IncompleteRead(b"private")

    def reply(request, timeout):
        assert timeout == 20
        return Response()

    monkeypatch.setattr(provider.opener, "open", reply)
    with pytest.raises(IntentModelError) as caught:
        provider.extract("Hoa tulip")
    assert (caught.value.code, caught.value.transport_phase) == (code, "read")
    assert "private" not in str(caught.value)


@pytest.mark.parametrize("header_kind", ["seconds", "date", "invalid", "missing"])
def test_quota_error_extracts_retry_after(monkeypatch, header_kind):
    provider = GeminiIntentProvider("gemini-3.1-flash-lite", "fixture-key")
    headers = {
        "seconds": {"Retry-After": "120"},
        "date": {"Retry-After": format_datetime(datetime.now(timezone.utc) + timedelta(seconds=120), usegmt=True)},
        "invalid": {"Retry-After": "bad header"},
        "missing": {},
    }[header_kind]

    def fail(*args, **kwargs):
        raise HTTPError("https://example.invalid", 429, "private", headers, None)

    monkeypatch.setattr(provider.opener, "open", fail)
    with pytest.raises(IntentQuotaError) as caught:
        provider.extract("Hoa tulip")
    retry_after = caught.value.retry_after_seconds
    if header_kind in {"seconds", "date"}:
        assert 117 <= retry_after <= 120
    else:
        assert retry_after is None


def test_vision_attribute_retrieval_distinguishes_same_color_species():
    from types import SimpleNamespace

    from app.services.intent_model import FlowerVision
    from app.services.vision_retrieval import rank_vision_attributes

    catalog = [SimpleNamespace(id=1, flower_type="Tulip", color="Đỏ"),
               SimpleNamespace(id=2, flower_type="Hoa hồng", color="Đỏ"),
               SimpleNamespace(id=3, flower_type="Cẩm chướng", color="Đỏ")]
    attributes = dict(tones=["red"], palette="vivid", arrangement="single_species",
                      shape="round", style="classic")
    assert rank_vision_attributes(FlowerVision(flowers_present="yes", species=["carnation"], **attributes),
                                  catalog) == [3]
    assert not rank_vision_attributes(FlowerVision(flowers_present="uncertain", species=[], **attributes),
                                      catalog)


def test_seller_draft_cannot_misstate_supplied_aggregate_signals(monkeypatch):
    from app.services.intent_model import SellerProductFacts

    provider = GeminiIntentProvider("gemini-3.1-flash-lite", "fixture-key")
    facts = SellerProductFacts(public_name="Tulip trắng", public_flower_type="Tulip", public_color="Trắng",
                               stock_units=0, units_sold_30d=4, public_review_count=0)
    output = dict(title="Tulip trắng", description="Bó tulip trang nhã.", suggestions=["review_stock"],
                  sales_signal="units_recorded", stock_signal="out_of_stock", review_signal="no_reviews")
    monkeypatch.setattr(provider.opener, "open", lambda *a, **kw: BytesIO(json.dumps(response(**output)).encode()))
    assert provider.draft_evaluation_seller_copy(facts).stock_signal == "out_of_stock"
    output["stock_signal"] = "in_stock"
    with pytest.raises(IntentModelError):
        provider.draft_evaluation_seller_copy(facts)


def test_card_message_uses_categorical_context_and_blocks_contact_output(monkeypatch):
    provider = GeminiIntentProvider("gemini-3.1-flash-lite", "fixture-key")
    output = {"message": "Chúc mẹ sinh nhật thật vui và nhiều sức khỏe!"}
    monkeypatch.setattr(provider.opener, "open", lambda *a, **kw: BytesIO(json.dumps(response(**output)).encode()))
    assert "Chúc mẹ" in provider.draft_evaluation_card_message("birthday", "mother").message
    output["message"] = "Chúc mừng! Gọi 0900000000 để nhận quà."
    with pytest.raises(IntentModelError):
        provider.draft_evaluation_card_message("birthday", "mother")
