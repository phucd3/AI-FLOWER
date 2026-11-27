import json
import socket
from types import SimpleNamespace

import pytest

from app.services.embedding_service import (
    EmbeddingProviderError,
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
