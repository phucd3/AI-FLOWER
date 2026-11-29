import json
import base64
from io import BytesIO
import socket
from types import SimpleNamespace

import pytest

from app.services.embedding_service import (
    EmbeddingProviderError,
    GeminiEmbeddingProvider,
    GeminiRequestBudget,
    OpenAICompatibleEmbeddingProvider,
    product_embedding_document,
    sanitize_embedding_text,
)


class FakeHTTPResponse:
    def __init__(self, payload):
        self.body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


def _install_response(monkeypatch, payload):
    requests = []

    def fake_urlopen(request, timeout):
        requests.append({
            "url": request.full_url,
            "method": request.get_method(),
            "payload": json.loads(request.data.decode("utf-8")),
            "authorization": request.get_header("Authorization"),
            "timeout": timeout,
        })
        return FakeHTTPResponse(payload)

    monkeypatch.setattr("app.services.embedding_service.urlopen", fake_urlopen)
    return requests


def test_provider_sends_only_sanitized_text_and_validates_vector(monkeypatch):
    requests = _install_response(monkeypatch, {"data": [{"embedding": [0.25, -0.5, 1.0]}]})
    provider = OpenAICompatibleEmbeddingProvider(
        "http://offline.invalid/embeddings", "test-model", "test-v1", 3, "local-test-secret", 1,
    )
    text = "Hoa hồng email buyer@example.com, phone 0912345678, Địa chỉ: 12 Nguyễn Du, API_KEY=secret123"
    assert provider.embed_text(text) == [0.25, -0.5, 1.0]
    sent = requests[0]["payload"]["input"]
    assert "Hoa hồng" in sent
    for sensitive in ("buyer@example.com", "0912345678", "Nguyễn Du", "secret123"):
        assert sensitive not in sent
    assert requests[0]["authorization"] == "Bearer local-test-secret"
    assert requests[0]["method"] == "POST"
    assert requests[0]["timeout"] == 1
    assert provider.embed_image(b"image", "image/png") is None


@pytest.mark.parametrize("payload", [
    {"message": "invalid shape"},
    {"data": [{"embedding": [1.0, 2.0]}]},
    {"data": [{"embedding": [1.0, float("nan"), 3.0]}]},
])
def test_provider_rejects_invalid_responses(monkeypatch, payload):
    _install_response(monkeypatch, payload)
    provider = OpenAICompatibleEmbeddingProvider("http://offline.invalid/embeddings", "model", "v1", 3)
    with pytest.raises(EmbeddingProviderError):
        provider.embed_text("hoa tươi")


def test_provider_timeout_is_reported_without_query_content(monkeypatch):
    def timeout(_request, timeout):
        raise socket.timeout("simulated timeout")

    monkeypatch.setattr("app.services.embedding_service.urlopen", timeout)
    provider = OpenAICompatibleEmbeddingProvider("http://offline.invalid/embeddings", "model", "v1", 3, timeout_seconds=0.03)
    with pytest.raises(EmbeddingProviderError, match="timed out"):
        provider.embed_text("secret customer query")


def test_gemini_uses_native_task_types_and_privacy_filter(monkeypatch):
    provider = GeminiEmbeddingProvider("gemini-retrieval-test", "fixture-key", 2)
    calls = []

    def open_response(request, timeout):
        calls.append(json.loads(request.data))
        assert request.full_url == GeminiEmbeddingProvider.url
        assert request.get_header("X-goog-api-key") == "fixture-key"
        assert timeout == 2
        return BytesIO(json.dumps({"embedding": {"values": [3, 4] + [0] * 1534}}).encode())

    monkeypatch.setattr(provider.opener, "open", open_response)
    assert provider.embed_text("hoa đỏ, buyer@example.com")[:2] == [0.6, 0.8]
    assert provider.embed_document("hoa hồng đỏ")[:2] == [0.6, 0.8]
    assert [item["taskType"] for item in calls] == ["RETRIEVAL_QUERY", "RETRIEVAL_DOCUMENT"]
    assert all(item["outputDimensionality"] == 1536 for item in calls)
    assert "buyer@example.com" not in str(calls)


@pytest.mark.parametrize("body", [
    pytest.param(b"{}", id="missing-embedding"),
    pytest.param(b"x" * (128 * 1024 + 1), id="oversize-response"),
    pytest.param(b'{"embedding":{"values":[true]}}', id="invalid-vector"),
])
def test_gemini_fails_closed_on_invalid_responses(monkeypatch, body):
    provider = GeminiEmbeddingProvider("gemini-retrieval-test", "fixture-key", 2)
    monkeypatch.setattr(provider.opener, "open", lambda *args, **kwargs: BytesIO(body))
    with pytest.raises(EmbeddingProviderError):
        provider.embed_text("hoa tươi")


def test_gemini_embedding_2_text_prefixes_and_image_metadata(monkeypatch):
    from PIL import Image, PngImagePlugin

    provider = GeminiEmbeddingProvider("gemini-retrieval-test2", "fixture-key", 2, "gemini-embedding-2")
    calls = []

    def open_response(request, timeout):
        calls.append(json.loads(request.data))
        return BytesIO(json.dumps({"embedding": {"values": [1] + [0] * 1535}}).encode())

    monkeypatch.setattr(provider.opener, "open", open_response)
    assert provider.embed_text("hoa hồng")[0] == 1
    assert provider.embed_document("bó hoa trắng")[0] == 1
    image = BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("private", "sample metadata")
    Image.new("RGB", (48, 48), "white").save(image, "PNG", pnginfo=metadata)
    assert provider.embed_image(image.getvalue(), "image/png")[0] == 1
    parts = [call["content"]["parts"][0] for call in calls]
    assert parts[0]["text"] == "task: search result | query: hoa hồng"
    assert parts[1]["text"] == "title: none | text: bó hoa trắng"
    clean = base64.b64decode(parts[2]["inlineData"]["data"])
    assert parts[2]["inlineData"]["mimeType"] == "image/jpeg" and b"sample metadata" not in clean
    assert all("taskType" not in call and call["outputDimensionality"] == 1536 for call in calls)
    with pytest.raises(EmbeddingProviderError):
        provider.embed_image(image.getvalue(), "image/jpeg")


def test_evaluation_budget_limits_calls_and_opens_circuit():
    budget = GeminiRequestBudget()
    budget.reserve(1)
    with pytest.raises(EmbeddingProviderError):
        budget.reserve(1)
    for _ in range(3):
        budget.record(False)
    with pytest.raises(EmbeddingProviderError):
        budget.reserve(20)


def test_product_document_contains_public_product_fields_and_filters_sensitive_text():
    product = SimpleNamespace(
        name="Premium bouquet",
        description="Soft roses for birthdays; email seller@example.com phone 0901234567",
        flower_type="Hoa hồng", color="Hồng", occasion="Sinh nhật",
        category=SimpleNamespace(name="Quà tặng", description="Hoa tươi"),
        shop=SimpleNamespace(name="Rose Shop", city="Hà Nội", district="Ba Đình", address="12 Private Road"),
        variants=[SimpleNamespace(name="Standard", price=250000, availability_type="IN_STOCK",
                                  stock_quantity=4, minimum_preorder_days=0, preparation_time_days=0,
                                  daily_capacity=10, is_active=True)],
        options=[SimpleNamespace(name="Thiệp", price=10000)],
    )
    document = product_embedding_document(product)
    assert all(term in document for term in ("Premium bouquet", "Hoa hồng", "Hồng", "Sinh nhật",
                                               "Rose Shop", "Hà Nội", "Ba Đình", "Standard", "Thiệp"))
    for sensitive in ("seller@example.com", "0901234567", "Private Road"):
        assert sensitive not in document
    assert "API_KEY=abc" not in sanitize_embedding_text("API_KEY=abc")
