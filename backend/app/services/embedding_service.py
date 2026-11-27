from __future__ import annotations

import hashlib
import json
import math
import re
import socket
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.config import settings


class EmbeddingProviderError(RuntimeError):
    """Provider unavailable or returned an invalid embedding."""


class EmbeddingProvider(Protocol):
    model_name: str
    version: str
    dimensions: int

    def embed_text(self, text: str) -> list[float]: ...
    def embed_image(self, image: bytes, content_type: str) -> list[float] | None: ...


def sanitize_embedding_text(value: str | None) -> str:
    """Remove contact/address/credential-like fields before external embedding calls."""
    text = str(value or "")
    text = re.sub(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", " ", text, flags=re.I)
    text = re.sub(r"(?:\+?84|0084|0)[\s().-]*\d(?:[\s().-]*\d){8,10}", " ", text)
    text = re.sub(r"\b(?:https?://|www\.)\S+", " ", text, flags=re.I)
    text = re.sub(r"\b(?:api[_ -]?key|token|password|secret)\s*[:=]\s*\S+", " ", text, flags=re.I)
    text = re.sub(r"\b(?:địa chỉ|dia chi|address)\s*[:=]?\s*[^,;.!?]+", " ", text, flags=re.I)
    return " ".join(text.split())[:4000]


class OpenAICompatibleEmbeddingProvider:
    """Configurable embeddings HTTP endpoint; no vendor or key is hard-coded."""
    def __init__(self, url: str, model_name: str, version: str, dimensions: int,
                 api_key: str = "", timeout_seconds: float = 5.0):
        self.url = url
        self.model_name = model_name
        self.version = version
        self.dimensions = dimensions
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds

    def embed_text(self, text: str) -> list[float]:
        safe_text = sanitize_embedding_text(text)
        if not safe_text:
            raise EmbeddingProviderError("Embedding text is empty after privacy filtering")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = Request(self.url, data=json.dumps({"model": self.model_name, "input": safe_text}).encode(),
                          headers=headers, method="POST")
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                payload = json.loads(response.read())
        except (TimeoutError, socket.timeout) as exc:
            raise EmbeddingProviderError("Embedding provider timed out") from exc
        except HTTPError as exc:
            raise EmbeddingProviderError(f"Embedding provider returned HTTP {exc.code}") from exc
        except URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise EmbeddingProviderError("Embedding provider timed out") from exc
            raise EmbeddingProviderError("Embedding provider is unavailable or returned invalid JSON") from exc
        except (OSError, json.JSONDecodeError) as exc:
            raise EmbeddingProviderError("Embedding provider is unavailable or returned invalid JSON") from exc

        try:
            raw = payload["data"][0]["embedding"] if isinstance(payload.get("data"), list) else payload["embedding"]
            vector = [float(value) for value in raw]
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            raise EmbeddingProviderError("Embedding provider response has an invalid shape") from exc
        if len(vector) != self.dimensions or not vector or not all(math.isfinite(value) for value in vector):
            raise EmbeddingProviderError("Embedding provider returned an invalid vector dimension/value")
        return vector

    def embed_image(self, image: bytes, content_type: str) -> list[float] | None:
        # Image vision embeddings are deliberately not claimed in Phase 6A.
        return None


def configured_embedding_provider() -> EmbeddingProvider | None:
    if not all((settings.ai_embedding_url, settings.ai_embedding_model, settings.ai_embedding_version)):
        return None
    if settings.ai_embedding_dimensions != 1536:
        # Database migration v4.0 fixes a single HNSW-compatible vector dimension.
        return None
    return OpenAICompatibleEmbeddingProvider(
        settings.ai_embedding_url, settings.ai_embedding_model, settings.ai_embedding_version,
        settings.ai_embedding_dimensions, settings.ai_embedding_api_key.get_secret_value(),
        settings.ai_embedding_timeout_seconds,
    )


def product_embedding_document(product) -> str:
    shop = product.shop
    category = product.category
    parts = [
        product.name,
        product.description,
        category.name if category else None,
        category.description if category else None,
        product.flower_type,
        product.color,
        product.occasion,
        shop.name if shop else None,
        shop.city if shop else None,
        shop.district if shop else None,
    ]
    parts.extend(
        f"{variant.name}; {variant.price}; {variant.availability_type}; {variant.stock_quantity}; "
        f"{variant.minimum_preorder_days}; {variant.preparation_time_days}; {variant.daily_capacity}"
        for variant in (product.variants or []) if variant.is_active
    )
    parts.extend(f"{option.name}; {option.price}" for option in (product.options or []))
    return sanitize_embedding_text(" | ".join(str(part) for part in parts if part))


def product_document_hash(document: str) -> str:
    return hashlib.sha256(document.encode("utf-8")).hexdigest()
