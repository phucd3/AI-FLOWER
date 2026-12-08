"""Actual ASGI request/response validation with synthetic isolated TEST records."""

import asyncio
import json

from fastapi import FastAPI
import httpx2
import pytest

from app.api import routes
from app.auth import ACADEMIC_SESSION, create_token
from app.config import settings
from app.database import get_db
from app.models import Order, Payment, Product, ProductVariant, WalletTransaction
from app.schemas import AISearchIn
from app.services import commercial_vision as vision
from test_full_demo_acceptance import demo_db
from test_vision_customer_core import attributes, photo


@pytest.fixture
def vision_api(demo_db, monkeypatch):
    for name, value in dict(app_env="commercial_live", recovery_mode=False, ai_gemini_vision_enabled=True,
                            commercial_vision_customer_uploads_enabled=True,
                            ai_semantic_search_enabled=False, ai_gemini_llm_enabled=False).items():
        monkeypatch.setattr(settings, name, value)
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    db = demo_db["db"]
    def disposable_db():
        yield db
    app.dependency_overrides[get_db] = disposable_db
    monkeypatch.setattr(routes, "analyze_flower_palette", lambda *args: pytest.fail("New mode must not substitute HSV"))
    async def post(user=None, consent="true", conversation=None, cookie=None, file_present=True):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://fixture") as client:
            token = cookie if cookie is not None else create_token(user) if user is not None else None
            if token:
                client.cookies.set(ACADEMIC_SESSION, token)
            return await client.post("/api/v1/ai/image-search",
                                     files={"file": ("fixture.png", photo(), "image/png")} if file_present else None,
                                     data={"consent": consent, "conversation": json.dumps(conversation or [])})
    return demo_db, post


def test_actual_api_rejects_missing_customer_photo_before_provider(vision_api, monkeypatch):
    data, post = vision_api
    monkeypatch.setattr(vision, 'analyze_customer_image', lambda *args, **kwargs: pytest.fail('Missing image reached provider'))
    assert asyncio.run(post(data['users']['customer'], file_present=False)).status_code == 422


def test_actual_api_authentication_roles_and_active_customer_are_enforced(vision_api, monkeypatch):
    data, post = vision_api
    monkeypatch.setattr(vision, "analyze_customer_image", lambda *args, **kwargs: pytest.fail("Unauthorized provider access"))
    assert asyncio.run(post()).status_code == 401
    assert asyncio.run(post(cookie="forged")).status_code == 401
    for role in ("seller", "driver", "admin"):
        assert asyncio.run(post(data["users"][role])).status_code == 403
    customer = data["users"]["customer"]
    customer.status = "INACTIVE"
    data["db"].commit()
    assert asyncio.run(post(customer)).status_code in {401, 403}


def test_actual_api_consent_quota_and_structured_failure_contract(vision_api, monkeypatch):
    data, post = vision_api
    monkeypatch.setattr(vision, "GeminiIntentProvider", lambda *args, **kwargs: pytest.fail("Consent gate leaked image"))
    missing = asyncio.run(post(data["users"]["customer"], consent="false"))
    assert missing.status_code == 422
    assert missing.json()["vision_status"] == "rejected"
    assert missing.json()["vision_reason"] == "consent_required"
    assert missing.json()["vision_provider"] is None and missing.json()["products"] == []
    monkeypatch.setattr(vision, "analyze_customer_image", lambda *args, **kwargs:
                        vision.CommercialVisionResult("unavailable", "provider_quota", retry_after_seconds=120, http_status=429))
    limited = asyncio.run(post(data["users"]["customer"]))
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "120"
    assert limited.json()["vision_reason"] == "provider_quota"
    assert limited.json()["retrieval_mode"] == "vision_unavailable"
    assert limited.json()["products"] == []


def test_actual_api_recognition_catalog_constraints_followups_and_no_business_writes(vision_api, monkeypatch):
    data, post = vision_api
    db = data["db"]
    customer = data["users"]["customer"]
    product, variant = db.get(Product, 1), db.get(ProductVariant, 1)
    product.flower_type, product.color = "Hoa hồng", "Hồng"
    variant.price = 200000
    db.commit()
    sent = []
    def analyze(raw, content_type, *, customer_id, consent):
        sent.append((customer_id, consent))
        return vision.CommercialVisionResult("recognized", "attributes_recognized", attributes(),
                                             provider="gemini", model="gemini-3.1-flash-lite")
    monkeypatch.setattr(vision, "analyze_customer_image", analyze)
    before = [db.query(model).count() for model in (Order, Payment, WalletTransaction)]
    initial = asyncio.run(post(customer))
    assert initial.status_code == 200
    body = initial.json()
    assert body["vision_status"] == "recognized" and body["vision_provider"] == "gemini"
    assert body["vision_model"] == "gemini-3.1-flash-lite"
    assert body["vision_attributes"]["primary_species"] == "rose"
    assert [card["id"] for card in body["products"]] == [1]
    assert sent == [(customer.id, True)]
    expensive = asyncio.run(post(customer, conversation=[{"role": "user", "content": "Dưới 100k"}])).json()
    assert expensive["products"] == [] and expensive["vision_reason"] == "no_eligible_catalog_match"
    # Image cards become normal grounded references. Follow-ups re-read price
    # and stock; no model can authorize a stale price or add to cart itself.
    history = [{"role": "assistant", "content": body["reply"], "product_ids": [1]}]
    variant.price = 150000
    db.commit()
    followup = routes.ai_search(AISearchIn(message="Mẫu nào rẻ hơn?", conversation=history), customer, db)
    assert [card.id for card in followup.products] == [1]
    assert followup.products[0].min_price == 150000
    variant.stock_quantity = 0
    db.commit()
    assert not routes.ai_search(AISearchIn(message="Mẫu nào rẻ hơn?", conversation=history), customer, db).products
    assert not asyncio.run(post(customer)).json()["products"]
    assert [db.query(model).count() for model in (Order, Payment, WalletTransaction)] == before
