import asyncio
import json
from pathlib import Path
from secrets import token_hex
from types import SimpleNamespace
import pytest
from pydantic import ValidationError

from app.api import routes
from app.auth import ACADEMIC_SESSION
from app.config import Settings, settings
from app.models import Product, ProductVariant
from app.schemas import AISearchIn
from app.services import academic_gemini
from app.services.intent_model import FlowerVision, IntentQuotaError
from test_full_demo_acceptance import demo_db


def academic(monkeypatch, **flags):
    monkeypatch.setattr(settings, "app_env", "academic_demo")
    for key, value in flags.items():
        monkeypatch.setattr(settings, key, value)


def demo_rose(db):
    product = db.get(Product, 1)
    product.shop.code = academic_gemini.DEMO_SHOP
    product.flower_type = "Hoa hồng"
    product.color = "Đỏ"
    product.description = "Private person and address"
    variant = db.get(ProductVariant, 1)
    variant.sku = "DEMO-ROSE"
    variant.stock_quantity = 5
    variant.price = 180000
    db.commit()
    return product, variant


def test_academic_semantic_routes_send_controlled_fields_and_obey_live_stock(demo_db, monkeypatch):
    academic(monkeypatch, ai_semantic_search_enabled=True, ai_gemini_embedding_enabled=True)
    db = demo_db["db"]
    product, variant = demo_rose(db)
    inputs = []
    provider = SimpleNamespace(model_name="gemini-embedding-2", version="gemini-retrieval-academic-v1",
                               embed_text=lambda text: inputs.append(text) or [1.0])
    monkeypatch.setattr(routes, "configured_embedding_provider", lambda: provider)
    monkeypatch.setattr(routes, "semantic_candidate_ids", lambda *args: [(product.id, .9)])
    customer = demo_db["users"]["customer"]
    payload = AISearchIn(message="Hoa hồng đỏ dưới 250k, email private@example.org")
    result = routes.ai_search(payload, customer, db)
    assert result.retrieval_mode == "semantic"
    assert [p.id for p in result.products] == [product.id]
    assert inputs == ["Tìm bó hoa Hoa hồng Đỏ"]
    assert academic_gemini.controlled_document(product) == academic_gemini.DEMO_DOCUMENTS["DEMO-ROSE"]
    assert not routes.ai_search(AISearchIn(message="Hoa hồng đỏ dưới 10k"), customer, db).products
    variant.stock_quantity = 0
    db.commit()
    assert not routes.ai_search(payload, customer, db).products
    monkeypatch.setattr(settings, "ai_semantic_search_enabled", False)
    count = len(inputs)
    assert routes.ai_search(payload, customer, db).retrieval_mode == "deterministic_fallback"
    assert len(inputs) == count


def test_only_reviewed_jpeg_can_reach_gemini_vision(demo_db, monkeypatch):
    academic(monkeypatch, ai_gemini_vision_enabled=True)
    db = demo_db["db"]
    product, variant = demo_rose(db)
    path = Path(__file__).resolve().parents[2] / "frontend/public/academic/vision/roses-09.jpg"
    raw = path.read_bytes()
    payloads = []

    def predict(mode, *values):
        payloads.append((mode, values))
        return FlowerVision(flowers_present="yes", species=["rose"], tones=["red"], palette="vivid",
                            arrangement="single_species", shape="round", style="classic")

    monkeypatch.setattr(academic_gemini, "_generate", predict)
    user = demo_db["users"]["customer"]
    request = SimpleNamespace(cookies={ACADEMIC_SESSION: routes.create_token(user)})

    def run(image, history=None, authenticated=True):
        async def read(_limit):
            return image
        file = SimpleNamespace(read=read, content_type="image/jpeg")
        return asyncio.run(routes.ai_image_search(
            file, json.dumps(history or []), db, request if authenticated else None,
        ))

    unauthenticated = run(raw, authenticated=False)
    assert unauthenticated.retrieval_mode == "image_domain_unavailable"
    assert unauthenticated.vision_status == "AMBIGUOUS" and unauthenticated.products == []
    assert payloads == []
    unreviewed = run(raw + b"private metadata")
    assert unreviewed.retrieval_mode == "image_domain_unavailable"
    assert unreviewed.vision_status == "AMBIGUOUS" and unreviewed.products == []
    assert payloads == []
    response = run(raw)
    assert response.retrieval_mode == "gemini_vision_attributes"
    assert [card.id for card in response.products] == [product.id]
    assert "hoa hồng" in response.reply and "cổ điển" in response.reply
    assert payloads == [("vision", (raw, "image/jpeg"))]
    variant.stock_quantity = 0
    db.commit()
    assert not run(raw).products


def test_academic_card_passes_enums_only_and_generation_budget_honors_429(demo_db, monkeypatch):
    academic(monkeypatch, ai_gemini_llm_enabled=True)
    seen = []
    monkeypatch.setattr(academic_gemini, "_generate",
                        lambda mode, *args: seen.append((mode, args)) or "Chúc mẹ sinh nhật vui vẻ!")
    result = routes.ai_search(AISearchIn(message="Viết lời chúc sinh nhật cho mẹ private@example.org"),
                              demo_db["users"]["customer"], demo_db["db"])
    assert result.retrieval_mode == "gemini_card"
    assert seen == [("card", ("birthday", "mother"))]
    clock = [1000]
    monkeypatch.setattr(academic_gemini, "monotonic", lambda: clock[0])
    budget = academic_gemini.GenerationBudget()
    assert budget.reserve() and not budget.reserve()
    budget.finish(IntentQuotaError(120))
    clock[0] += 119
    assert not budget.reserve()
    clock[0] += 1
    assert budget.reserve()


def test_academic_flag_settings_isolate_generation_and_require_a_search_cutoff():
    base = {
        "app_env": "academic_demo",
        "database_url": "postgresql://flower_academic_api:fixture@db.railway.internal/ai_flower_academic_demo",
        "cors_frontend_origins": "https://academic.example.org",
        "jwt_expire_minutes": 30,
        **{field: token_hex(32) for field in (
            "jwt_secret", "delivery_otp_secret", "delivery_otp_legacy_secret", "academic_proxy_secret",
        )},
    }
    enabled_vision = Settings(**base, ai_gemini_vision_enabled=True, ai_gemini_api_key="fixture-key")
    assert enabled_vision.ai_gemini_vision_enabled and not enabled_vision.ai_semantic_search_enabled
    embedding = {
        "ai_gemini_embedding_enabled": True,
        "ai_embedding_provider": "gemini",
        "ai_embedding_api_key": "embedding-fixture-key",
        "ai_embedding_model": "gemini-embedding-2",
        "ai_embedding_version": "gemini-retrieval-academic-v1",
    }
    assert Settings(**base, **embedding).ai_gemini_embedding_enabled
    with pytest.raises(ValidationError, match="calibrated cosine threshold"):
        Settings(**base, **embedding, ai_semantic_search_enabled=True)
    enabled_search = Settings(**base, **embedding, ai_semantic_search_enabled=True,
                              ai_embedding_min_cosine=.75, ai_hybrid_retrieval=True)
    assert enabled_search.ai_hybrid_retrieval and not enabled_search.ai_gemini_vision_enabled
