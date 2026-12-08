from __future__ import annotations

import hashlib
import base64
import json
import math
import re
import socket
from collections import deque
from functools import lru_cache
from threading import Lock
from time import monotonic, time
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from app.config import settings
from app.services.image_search_service import ImageSearchError, prepare_model_image


class EmbeddingProviderError(RuntimeError):
    """Provider unavailable or returned an invalid embedding."""


class EmbeddingQuotaError(EmbeddingProviderError):
    """Gemini returned HTTP 429."""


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


class NoEmbeddingRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


class GeminiRequestBudget:
    """Shared process-local evaluation guard for query and reindex calls."""

    def __init__(self):
        self.lock = Lock()
        self.day = None
        self.calls = self.failures = 0
        self.open_until = 0.0
        self.minute = deque()

    def reserve(self, daily_limit, minute_limit=None):
        day = int(time() // 86_400)
        now = monotonic()
        with self.lock:
            if day != self.day:
                self.day, self.calls = day, 0
            while self.minute and self.minute[0] <= now - 60:
                self.minute.popleft()
            if (now < self.open_until or self.calls >= daily_limit
                    or (minute_limit is not None and len(self.minute) >= minute_limit)):
                raise EmbeddingProviderError("Gemini evaluation budget is temporarily unavailable")
            self.calls += 1
            self.minute.append(now)

    def record(self, success, retry_after=None):
        with self.lock:
            if retry_after is not None:
                self.open_until = max(self.open_until, monotonic() + max(60, retry_after))
                self.failures = 0
                return
            self.failures = 0 if success else self.failures + 1
            if self.failures >= 3:
                self.open_until = monotonic() + 60
                self.failures = 0


GEMINI_BUDGET = GeminiRequestBudget()


class GeminiEmbeddingProvider:
    """Native text retrieval with distinct Gemini query and document task types."""

    model_name = "gemini-embedding-001"
    multimodal_model = "gemini-embedding-2"
    dimensions = 1536
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:embedContent"
    max_response_bytes = 128 * 1024

    def __init__(self, version: str, api_key: str, timeout_seconds: float, model: str = "gemini-embedding-001",
                 daily_limit: int | None = None, *, minute_limit: int | None = None):
        if model not in {self.model_name, self.multimodal_model}:
            raise ValueError("Unsupported Gemini embedding model")
        self.version = version
        self.model_name = model
        self.url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent"
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.daily_limit = daily_limit
        self.minute_limit = minute_limit
        self.academic_query = lru_cache(maxsize=128)(self.embed_text) if minute_limit else self.embed_text
        self.opener = build_opener(NoEmbeddingRedirect())

    def embed_text(self, text: str) -> list[float]:
        return self._embed(text, "RETRIEVAL_QUERY")

    def embed_document(self, text: str) -> list[float]:
        return self._embed(text, "RETRIEVAL_DOCUMENT")

    def embed_image(self, image: bytes, content_type: str) -> list[float] | None:
        if self.model_name != self.multimodal_model:
            return None
        try:
            clean = prepare_model_image(image, content_type)
        except ImageSearchError:
            raise EmbeddingProviderError("Invalid embedding image") from None
        part = {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(clean).decode("ascii")}}
        return self._request([part])

    def _embed(self, value: str, task: str) -> list[float]:
        text_value = sanitize_embedding_text(value)
        if not text_value:
            raise EmbeddingProviderError("Embedding text is empty after privacy filtering")
        if self.model_name == self.multimodal_model:
            prefix = "task: search result | query: " if task == "RETRIEVAL_QUERY" else "title: none | text: "
            return self._request([{"text": prefix + text_value}])
        return self._request([{"text": text_value}], task)

    def _request(self, parts, task=None) -> list[float]:
        payload = {"model": f"models/{self.model_name}", "content": {"parts": parts},
                   "outputDimensionality": self.dimensions}
        if task:
            payload["taskType"] = task
        request = Request(self.url, data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json", "x-goog-api-key": self.api_key})
        if self.daily_limit is not None:
            GEMINI_BUDGET.reserve(self.daily_limit, self.minute_limit)
        try:
            with self.opener.open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(self.max_response_bytes + 1)
            if len(raw) > self.max_response_bytes:
                raise EmbeddingProviderError("Embedding provider response exceeded size limit")
            vector = json.loads(raw)["embedding"]["values"]
            if (not isinstance(vector, list) or len(vector) != self.dimensions
                    or any(type(item) not in (float, int) or not math.isfinite(item) for item in vector)):
                raise EmbeddingProviderError("Embedding provider returned an invalid vector")
            magnitude = math.hypot(*vector)
            if not magnitude or not math.isfinite(magnitude):
                raise EmbeddingProviderError("Embedding provider returned an invalid vector magnitude")
        except HTTPError as error:
            if self.daily_limit is not None:
                if error.code == 429:
                    from app.services.intent_model import _retry_after_seconds
                    header = error.headers.get("Retry-After") if error.headers else None
                    GEMINI_BUDGET.record(False, _retry_after_seconds(header) or 60)
                else:
                    GEMINI_BUDGET.record(False)
            if error.code == 429:
                raise EmbeddingQuotaError("Gemini embedding quota reached") from None
            raise EmbeddingProviderError(f"Gemini embedding unavailable (HTTP {error.code})") from None
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError, EmbeddingProviderError):
            if self.daily_limit is not None:
                GEMINI_BUDGET.record(False)
            raise EmbeddingProviderError("Gemini embedding unavailable or invalid") from None
        if self.daily_limit is not None:
            GEMINI_BUDGET.record(True)
        return [item / magnitude for item in vector]


@lru_cache(maxsize=4)
def _bounded_gemini_provider(version, key, timeout, daily_limit, minute_limit):
    return GeminiEmbeddingProvider(version, key, timeout, "gemini-embedding-2", daily_limit,
                                   minute_limit=minute_limit)


def configured_embedding_provider() -> EmbeddingProvider | None:
    if settings.commercial_live and not settings.ai_gemini_free_tier_verified:
        # Zero-cost commercial policy also covers legacy semantic calls. The
        # local browser embedding index has a separate model/version namespace.
        return None
    if settings.academic_demo or settings.commercial_live:
        if settings.recovery_mode or not settings.ai_gemini_embedding_enabled:
            return None
        return _bounded_gemini_provider(settings.ai_embedding_version, settings.ai_embedding_api_key.get_secret_value(),
                                        settings.ai_embedding_timeout_seconds, settings.ai_embedding_daily_limit,
                                        settings.ai_gemini_embedding_rpm)
    if settings.ai_embedding_provider == "gemini":
        key = settings.ai_embedding_api_key.get_secret_value()
        if (
            settings.app_env.strip().lower() not in {"test", "integration-test"}
            or settings.recovery_mode or settings.ai_embedding_url
            or settings.ai_embedding_model not in {GeminiEmbeddingProvider.model_name, GeminiEmbeddingProvider.multimodal_model}
            or settings.ai_embedding_dimensions != GeminiEmbeddingProvider.dimensions
            or not re.fullmatch(r"gemini-retrieval-[a-z0-9-]{1,32}", settings.ai_embedding_version)
            or not key or not 0 < settings.ai_embedding_timeout_seconds <= 5
        ):
            return None
        return GeminiEmbeddingProvider(settings.ai_embedding_version, key, settings.ai_embedding_timeout_seconds,
                                       settings.ai_embedding_model, settings.ai_embedding_daily_limit)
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
