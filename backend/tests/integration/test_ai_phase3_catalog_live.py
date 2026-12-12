"""Real Gemini evaluation against 60 generated products in guarded PostgreSQL."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path
from statistics import mean, median
from time import monotonic, perf_counter, sleep

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, text, update

from app.api import routes
from app.auth import create_token
from app.database import SessionLocal
from app.main import app
from app.models import Product, ProductVariant, User
from app.services.embedding_service import EmbeddingProviderError, GeminiEmbeddingProvider, sanitize_embedding_text
from app.services.vector_search_service import semantic_candidate_ids
from safety import verify_target
from test_ai_phase2_catalog import seed_phase2_catalog


REPORTS = Path(__file__).resolve().parents[4] / "phase3-results"
VALIDATION = (
    ("Tìm tulip trắng", "Tulip", "Trắng"),
    ("Tìm hoa màu tím loại cúc", "Cúc", "Tím"),
    ("Gợi ý lan đỏ", "Lan", "Đỏ"),
    ("Tìm cây xương rồng để bàn", None, None),
    ("Tìm một giỏ trái cây tươi", None, None),
    ("Tôi muốn mua hạt giống cà chua", None, None),
)
HOLDOUT = (
    ("Cho mình hướng dương vàng", "Hướng dương", "Vàng"),
    ("Hoa ly trắng có mẫu nào?", "Ly", "Trắng"),
    ("Tìm bó cẩm chướng đỏ", "Cẩm chướng", "Đỏ"),
    ("Muốn mua hoa hồng màu hồng", "Hoa hồng", "Hồng"),
    ("Cho tôi vài bó hoa lavender xanh", None, None),
    ("Có cây sen đá mini không?", None, None),
    ("Tìm bó tulip trắng dưới 90k", None, None),
    ("Cửa hàng có bán bình thủy tinh rỗng không?", None, None),
)

# Independent prompts for regressions in catalog intent, with near-neighbor positives.
ACCESSORY_HOLDOUT = (
    ("Shop có lọ sứ không kèm hoa không?", None, None),
    ("Mua riêng chậu gốm rỗng được không?", None, None),
    ("Có mẫu tulip trắng cắm trong bình thủy tinh không?", "Tulip", "Trắng"),
    ("Có mẫu tulip trắng cắm trong bình thủy tinh rộng không?", "Tulip", "Trắng"),
    ("Tôi muốn hoa ly trắng cắm trong bình riêng", "Ly", "Trắng"),
    ("Tôi cần hoa ly trắng, không cần bình.", "Ly", "Trắng"),
)


class EvaluationProvider:
    model_name = "gemini-embedding-2"
    version = "gemini-retrieval-phase3-text-v1"
    dimensions = 1536

    def __init__(self, *, cache_only=False):
        self.inner = None if cache_only else GeminiEmbeddingProvider(
            self.version, os.environ["AI_EMBEDDING_API_KEY"], 5, self.model_name)
        self.budget = 0 if cache_only else int(os.environ["AI_PHASE3_REQUESTS"])
        self.interval = 0 if cache_only else float(os.environ["AI_PHASE3_PACING_SECONDS"])
        self.calls = 0
        self.cache_hits = 0
        self.last_start = None
        self.stopped = None
        self.network_ms = []
        self.cache = REPORTS / "synthetic-embedding-cache"
        self.cache.mkdir(parents=True, exist_ok=True)

    def cached(self, purpose, value):
        value = sanitize_embedding_text(value)
        digest = sha256(f"{self.model_name}\n{self.version}\n{purpose}\n{value}".encode()).hexdigest()
        target = self.cache / f"{digest}.json"
        if target.is_file():
            vector = json.loads(target.read_text(encoding="utf-8"))
            if (isinstance(vector, list) and len(vector) == self.dimensions
                    and all(type(x) in (int, float) and math.isfinite(x) for x in vector)
                    and abs(math.hypot(*vector) - 1) < 0.001):
                self.cache_hits += 1
                return vector
        if self.stopped or self.calls >= self.budget:
            self.stopped = self.stopped or "local_request_cap"
            raise EmbeddingProviderError("Evaluation requests paused")
        if self.last_start is not None:
            sleep(max(0, self.interval - (monotonic() - self.last_start)))
        self.last_start = monotonic()
        self.calls += 1
        started = perf_counter()
        try:
            vector = (self.inner.embed_document(value) if purpose == "document" else self.inner.embed_text(value))
        except EmbeddingProviderError as error:
            self.stopped = type(error).__name__
            raise
        finally:
            self.network_ms.append(round((perf_counter() - started) * 1000, 3))
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(vector, separators=(",", ":")), encoding="utf-8")
        temporary.replace(target)
        return vector

    def embed_text(self, value):
        return self.cached("query", value)

    def embed_document(self, value):
        return self.cached("document", value)


class FixtureProvider:
    model_name = "phase3-fixture"
    version = "deterministic-transport-fixture"
    dimensions = 1536
    stopped = None
    cache_hits = 0
    network_ms = ()

    def __init__(self):
        self.calls = 0

    def embed_text(self, value):
        self.calls += 1
        return [1.0] + [0.0] * (self.dimensions - 1)

    embed_document = embed_text


def lookup_ids(catalog, flower, color):
    return {id_ for id_, kind, tone in catalog if (kind, tone) == (flower, color)}


def calibrate(provider, catalog):
    with SessionLocal() as db:
        observations = []
        for prompt, flower, color in VALIDATION:
            vector = provider.embed_text(prompt)
            scores = dict(semantic_candidate_ids(db, vector, provider.model_name, provider.version, 60))
            positives = lookup_ids(catalog, flower, color)
            candidates = (scores[id_] for id_ in positives if id_ in scores) if positives else scores.values()
            score = max(candidates, default=None)
            observations.append((bool(positives), score))
    thresholds = sorted({-1.0, 1.0, *(score for _, score in observations if score is not None)})

    def balanced(cutoff):
        true = mean(score is not None and score >= cutoff for has_answer, score in observations if has_answer)
        negative = mean(score is None or score < cutoff for has_answer, score in observations if not has_answer)
        return (true + negative) / 2
    best = max(thresholds, key=lambda cutoff: (balanced(cutoff), cutoff))
    return best, balanced(best)


def score(rows):
    positive = [row for row in rows if row["positive"]]
    negative = [row for row in rows if not row["positive"]]
    times = sorted(row["latency_ms"] for row in rows)
    return {"positive": len(positive), "negative": len(negative),
            "hit_at_5": mean(row["hit"] for row in positive),
            "precision_at_5": mean(row["precision"] for row in rows),
            "recall_at_5": mean(row["recall"] for row in positive),
            "mrr_at_5": mean(row["rr"] for row in positive),
            "no_answer_fpr": mean(row["has_results"] for row in negative),
            "constraint_violation_rate": mean(row["constraint_violation"] for row in rows),
            "latency_p50_ms": median(times), "latency_p95_ms": times[math.ceil(len(times) * .95) - 1]}


@pytest.mark.skipif(os.environ.get("AI_FLOWER_IT_TARGET") != Path(__file__).name,
                    reason="Run this catalog benchmark in its own disposable PostgreSQL database")
def test_phase3_catalog(monkeypatch):
    verify_target()
    live = os.environ.get("AI_PHASE3_EMBEDDING_APPROVED") == "1"
    replay = os.environ.get("AI_PHASE3_CACHE_REPLAY") == "1"
    provider = EvaluationProvider(cache_only=replay) if live or replay else FixtureProvider()
    evidence = {"status": "incomplete", "model": provider.model_name, "version": provider.version}
    evidence["provider_verified_live"] = live
    evidence["source"] = "gemini_cache_replay" if replay else ("gemini_live_with_cache" if live else "fixture")
    REPORTS.mkdir(exist_ok=True)
    monkeypatch.setattr(routes, "configured_embedding_provider", lambda: provider)
    with SessionLocal.begin() as db:
        assert db.scalar(select(Product.id).limit(1)) is None
        seed_phase2_catalog(db)
        users = [User(full_name=role, email=f"phase3-{role}@example.com", password_hash="unused",
                      role=role, status="ACTIVE") for role in ("ADMIN", "CUSTOMER")]
        db.add_all(users)
        db.flush()
        admin, customer = ({"Authorization": "Bearer " + create_token(user)} for user in users)
        catalog = db.execute(select(Product.id, Product.flower_type, Product.color)).all()
    assert len(catalog) == 60

    try:
        with TestClient(app) as client:
            for offset in range(0, 60, 5):
                route = f"/api/v1/admin/ai/product-embeddings/reindex?limit=5&offset={offset}"
                response = client.post(route, headers=admin)
                assert response.status_code == 200, "Reindex paused or rejected, see evidence"
                assert response.json()["indexed"] == 5
                before = provider.calls
                repeated = client.post(route, headers=admin)
                assert repeated.status_code == 200 and repeated.json()["unchanged"] == 5
                assert provider.calls == before
            with SessionLocal() as db:
                vector_count, dim, duplicate_spaces = db.execute(text("""
                    SELECT count(*), min(vector_dims(embedding)), count(DISTINCT (embedding_model, embedding_version))
                    FROM product_embeddings WHERE embedding_model=:model AND embedding_version=:version
                """), {"model": provider.model_name, "version": provider.version}).one()
            assert (vector_count, dim, duplicate_spaces) == (60, 1536, 1)
            evidence.update(coverage=vector_count, dimensions=dim, denominator=len(catalog))
            if replay:
                with SessionLocal() as db:
                    documents = []
                    for product in db.scalars(select(Product).order_by(Product.id)):
                        value = sanitize_embedding_text(routes.product_embedding_document(product))
                        digest = sha256(f"{provider.model_name}\n{provider.version}\ndocument\n{value}".encode()).hexdigest()
                        documents.append({"cache_key": digest, "flower_type": product.flower_type,
                                          "stocked": any(variant.is_active and variant.stock_quantity > 0
                                                         for variant in product.variants)})
                    evidence["catalog_document_cache_keys"] = documents
            cutoff, validation_balanced_accuracy = calibrate(provider, catalog)
            evidence.update(cosine_cutoff=cutoff, validation_balanced_accuracy=validation_balanced_accuracy)
            # Warm all query vectors once to compare semantic and hybrid without unequal request pacing.
            for prompt, _, _ in HOLDOUT:
                provider.embed_text(prompt)
            benchmarks = {}
            for mode in ("keyword", "deterministic", "semantic", "hybrid"):
                rows = []
                monkeypatch.setattr(routes.settings, "ai_embedding_min_cosine", cutoff)
                monkeypatch.setattr(routes.settings, "ai_hybrid_retrieval", mode == "hybrid")
                monkeypatch.setattr(routes, "configured_embedding_provider",
                                    lambda: None if mode == "deterministic" else provider)
                route = "/api/v1/ai/search"
                prompts = HOLDOUT if live or replay else (*HOLDOUT, *ACCESSORY_HOLDOUT)
                for prompt, flower, color in prompts:
                    positives = lookup_ids(catalog, flower, color)
                    started = perf_counter()
                    if mode == "keyword":
                        response = client.get("/api/v1/products", params={"q": prompt})
                    else:
                        response = client.post(route, headers=customer, json={"message": prompt, "max_products": 5})
                    elapsed = (perf_counter() - started) * 1000
                    assert response.status_code == 200, "Search failed"
                    assert not provider.stopped, "Provider stopped during evaluation"
                    data = response.json()
                    cards = data[:5] if mode == "keyword" else data["products"]
                    ids = [card["id"] for card in cards]
                    assert set(ids) <= {row[0] for row in catalog}
                    hits = [rank for rank, id_ in enumerate(ids, 1) if id_ in positives]
                    budget = routes._parse_ai_context(prompt, [])["budget_max"]
                    violation = any(
                        (budget is not None and card.get("min_price") is not None and float(card["min_price"]) > budget)
                        or (card.get("eligible_to_order") is True and card["stock_quantity"] == 0)
                        for card in cards
                    )
                    rows.append({"prompt": prompt, "positive": bool(positives), "hit": int(bool(hits)), "has_results": bool(ids),
                                 "precision": len(hits) / 5, "recall": len(hits) / len(positives) if positives else 0,
                                 "rr": 1 / hits[0] if hits else 0, "latency_ms": round(elapsed, 3),
                                 "constraint_violation": violation,
                                 "retrieval_mode": "keyword" if mode == "keyword" else data["retrieval_mode"]})
                benchmarks[mode] = {**score(rows), "rows": rows}
            evidence["benchmarks"] = benchmarks
            assert any(row["retrieval_mode"] == "semantic" for row in benchmarks["semantic"]["rows"])
            if not live and not replay:
                for mode in ("deterministic", "semantic", "hybrid"):
                    rows = benchmarks[mode]["rows"]
                    unexpected = [row["prompt"] for row in rows if not row["positive"] and row["has_results"]]
                    assert not unexpected, (mode, unexpected)
                    assert all(row["hit"] for row in rows if row["positive"]), mode
                    assert not any(row["constraint_violation"] for row in rows), mode
            if replay:
                assert all(not row["has_results"] for row in benchmarks["deterministic"]["rows"] if not row["positive"])
                assert all(not row["constraint_violation"] for row in benchmarks["deterministic"]["rows"])
                stale_index = []
                for prompt, flower, color in HOLDOUT:
                    positives = lookup_ids(catalog, flower, color)
                    if not positives:
                        continue
                    with SessionLocal.begin() as db:
                        db.execute(update(ProductVariant).where(ProductVariant.product_id.in_(positives))
                                   .values(is_active=False))
                    row = {"case": prompt}
                    try:
                        for mode in ("deterministic", "semantic", "hybrid"):
                            monkeypatch.setattr(routes.settings, "ai_hybrid_retrieval", mode == "hybrid")
                            monkeypatch.setattr(routes, "configured_embedding_provider",
                                                lambda: None if mode == "deterministic" else provider)
                            response = client.post("/api/v1/ai/search", headers=customer,
                                                   json={"message": prompt, "max_products": 5})
                            assert response.status_code == 200
                            row[mode] = len(response.json()["products"])
                            assert row[mode] == 0, "Stale vectors or fallback must not return unavailable products"
                    finally:
                        with SessionLocal.begin() as db:
                            db.execute(update(ProductVariant).where(ProductVariant.product_id.in_(positives))
                                       .values(is_active=True))
                    stale_index.append(row)
                evidence["stale_index_abstention"] = stale_index
                expanded = json.loads((REPORTS.parent / "PHASE4_RETRIEVAL_DATASET.json").read_text(encoding="utf-8"))
                with SessionLocal() as db:
                    by_sku = dict(db.execute(select(ProductVariant.sku, ProductVariant.product_id)).all())
                monkeypatch.setattr(routes, "configured_embedding_provider", lambda: None)
                evidence["expanded_holdout"] = {}
                for mode in ("keyword", "deterministic"):
                    rows = []
                    for case in expanded["holdout"]:
                        eligible = {by_sku[sku] for sku in case["eligible_skus"]}
                        started = perf_counter()
                        if mode == "keyword":
                            response = client.get("/api/v1/products", params={"q": case["query"]})
                        else:
                            response = client.post("/api/v1/ai/search", headers=customer,
                                                   json={"message": case["query"], "max_products": 5})
                        elapsed = (perf_counter() - started) * 1000
                        assert response.status_code == 200
                        data = response.json()
                        ids = [card["id"] for card in (data[:5] if mode == "keyword" else data["products"])]
                        ranks = [rank for rank, id_ in enumerate(ids, 1) if id_ in eligible]
                        rows.append({"id": case["id"], "positive": bool(eligible), "hit": int(bool(ranks)),
                                     "has_results": bool(ids), "precision": len(ranks) / 5,
                                     "recall": len(ranks) / len(eligible) if eligible else 0,
                                     "rr": 1 / ranks[0] if ranks else 0, "latency_ms": round(elapsed, 3),
                                     "constraint_violation": bool(set(ids) - eligible)})
                    evidence["expanded_holdout"][mode] = {**score(rows), "rows": rows}
                assert provider.calls == 0
            evidence["status"] = "benchmark_completed"
    finally:
        evidence.update(requests=provider.calls, cache_hits=provider.cache_hits, stopped=provider.stopped)
        if provider.network_ms:
            times = sorted(provider.network_ms)
            evidence["embedding_http_p50_ms"] = median(times)
            evidence["embedding_http_p95_ms"] = times[math.ceil(len(times) * .95) - 1]
        name = "phase4-catalog-cache-replay.json" if replay else ("catalog-semantic.json" if live else "rc-catalog-fixture.json")
        file = REPORTS / name
        file.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
