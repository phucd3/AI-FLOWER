"""Bounded owner-approved real Gemini → admin reindex → pgvector → search smoke."""

from datetime import date, timedelta
import os

from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest
from sqlalchemy import select, text

from app.api import routes
from app.auth import create_token
from app.database import SessionLocal
from app.main import app
from app.models import InventoryBatch, Product, ProductVariant, Seller, Shop, User


@pytest.mark.skipif(os.environ.get("AI_PHASE2_LIVE_GEMINI_APPROVED") != "1",
                    reason="Requires explicit free-tier confirmation for a synthetic test")
def test_gemini_live_admin_reindex_and_semantic_search(monkeypatch):
    key = os.environ.get("AI_EMBEDDING_API_KEY")
    assert key
    for field, value in {
        "ai_embedding_provider": "gemini", "ai_embedding_url": "",
        "ai_embedding_api_key": SecretStr(key), "ai_embedding_model": "gemini-embedding-2",
        "ai_embedding_version": "gemini-retrieval-phase2-text", "ai_embedding_dimensions": 1536,
        "ai_hybrid_retrieval": True,
    }.items():
        monkeypatch.setattr(routes.settings, field, value)
    with SessionLocal.begin() as db:
        assert not db.scalar(select(Product.id).limit(1)), "Live smoke expects a fresh synthetic catalog"
        customer, admin, merchant = [User(full_name=f"Fixture {role}", email=f"phase2-live-{role}@example.com",
                                          password_hash="unused", role=role, status="ACTIVE")
                                     for role in ("CUSTOMER", "ADMIN", "SELLER")]
        shop = Shop(seller=Seller(user=merchant, business_name="Vườn hoa mẫu", verification_status="APPROVED"),
                    name="Vườn hoa mẫu", status="ACTIVE", city="Hà Nội")
        product = Product(shop=shop, name="Bó tulip trắng", flower_type="Tulip", color="Trắng",
                          occasion="Tặng mẹ", base_price=320_000, status="ACTIVE")
        variant = ProductVariant(product=product, name="Một bó", stock_quantity=8, price=320_000)
        db.add_all([customer, admin, InventoryBatch(variant=variant, batch_code="PHASE2-GEMINI-LIVE",
                                                   expires_at=date.today() + timedelta(days=15),
                                                   quantity=8, available_quantity=8)])
        db.flush()
        id_ = product.id
        admin_token = create_token(admin)
        customer_token = create_token(customer)

    with TestClient(app) as http:
        url = "/api/v1/admin/ai/product-embeddings/reindex?limit=1"
        admin_headers = {"Authorization": "Bearer " + admin_token}
        first = http.post(url, headers=admin_headers)
        assert first.status_code == 200 and first.json()["indexed"] == 1
        unchanged = http.post(url, headers=admin_headers)
        assert unchanged.status_code == 200 and unchanged.json()["unchanged"] == 1
        answer = http.post("/api/v1/ai/search", headers={"Authorization": "Bearer " + customer_token},
                           json={"message": "Tìm tulip trắng dưới 450k tặng mẹ"})
        assert answer.status_code == 200
        result = answer.json()
        assert result["retrieval_mode"] == "semantic"
        assert result["products"][0]["id"] == id_
        assert result["products"][0]["relevance_score"] is not None
    with SessionLocal() as db:
        row = db.execute(text("""
            SELECT vector_dims(embedding), embedding_model, embedding_version, embedding <=> embedding
            FROM product_embeddings WHERE product_id=:product_id
        """), {"product_id": id_}).one()
        assert row == (1536, "gemini-embedding-2", "gemini-retrieval-phase2-text", 0.0)
