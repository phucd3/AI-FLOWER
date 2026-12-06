from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text

from app.api import routes
from app.auth import create_token
from app.database import SessionLocal
from app.main import app
from app.models import (CustomerAddress, DeliverySlot, Product, ProductVariant, Seller, Shop, User)
from app.services import inventory_service
from app.services.embedding_service import EmbeddingProviderError, product_embedding_document
from app.services.vector_search_service import semantic_candidate_ids, upsert_product_embedding


def _unit_vector(index):
    values = [0.0] * 1536
    values[index] = 1.0
    return values


class _FixtureProvider:
    model_name = "phase6a-fixture"
    version = "test-v1"
    dimensions = 1536

    def __init__(self):
        self.received = []

    def embed_text(self, value):
        self.received.append(value)
        normalized = routes._norm_text(value)
        if "17h delivery bouquet" in normalized:
            return _unit_vector(4)
        if "hanoi delivery bouquet" in normalized or "hanoi remote bouquet" in normalized:
            return _unit_vector(3)
        if "white wedding bouquet" in normalized:
            return _unit_vector(2)
        if "luxury mother bouquet" in normalized:
            return _unit_vector(1)
        if "birthday bouquet" in normalized:
            return _unit_vector(0)
        if "express" in normalized or "sang hon" in normalized or "sang trong" in normalized or "tang me" in normalized or "luxury" in normalized:
            return _unit_vector(1)
        if "sinh nhat" in normalized or "birthday" in normalized:
            return _unit_vector(0)
        if "trang" in normalized or "white" in normalized or "wedding" in normalized:
            return _unit_vector(2)
        if "ha noi" in normalized or "hanoi" in normalized:
            return _unit_vector(3)
        if "17h" in normalized or "17:00" in normalized:
            return _unit_vector(4)
        return _unit_vector(5)

    def embed_image(self, image, content_type):
        return None


@pytest.mark.parametrize(("instant", "expected_day"), [
    (datetime(2026, 12, 6, 16, 59, 59, tzinfo=timezone.utc), date(2026, 12, 6)),
    (datetime(2026, 12, 6, 17, 0, 0, tzinfo=timezone.utc), date(2026, 12, 7)),
    (datetime(2026, 12, 31, 17, 0, 0, tzinfo=timezone.utc), date(2027, 1, 1)),
])
def test_pgvector_semantic_search_filters_auth_context_and_marketplace_constraints(monkeypatch, instant, expected_day):
    # Pin the authoritative UTC clock only in this TEST process. The business
    # contract is Vietnam's date, never the runner's local date or runtime TZ.
    class FixtureClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(inventory_service, "datetime", FixtureClock)
    suffix = uuid4().hex[:12]
    db = SessionLocal()
    user_ids = []
    shop_ids = []
    product_ids = []
    address_ids = []
    reindex_product_id = None
    reindex_embedding_added = False
    provider = _FixtureProvider()
    customer_token = seller_token = admin_token = None
    try:
        customer = User(full_name="AI Search Customer", email=f"ai-search-customer-{suffix}@example.com",
                        password_hash="test", role="CUSTOMER", status="ACTIVE")
        seller_user = User(full_name="AI Search Seller", email=f"ai-search-seller-{suffix}@example.com",
                           password_hash="test", role="SELLER", status="ACTIVE")
        admin = User(full_name="AI Search Admin", email=f"ai-search-admin-{suffix}@example.com",
                     password_hash="test", role="ADMIN", status="ACTIVE")
        other_customer = User(full_name="Other AI Customer", email=f"ai-search-other-{suffix}@example.com",
                              password_hash="test", role="CUSTOMER", status="ACTIVE")
        db.add_all([customer, seller_user, admin, other_customer])
        db.flush()
        user_ids = [customer.id, seller_user.id, admin.id, other_customer.id]
        seller = Seller(user_id=seller_user.id, business_name=f"AI Search Seller {suffix}")
        db.add(seller)
        db.flush()

        hanoi = Shop(seller_id=seller.id, name=f"AI Hanoi Shop {suffix}", city="Hà Nội", district="Ba Đình",
                     latitude=Decimal("21.0285000"), longitude=Decimal("105.8542000"),
                     express_radius_km=Decimal("20"), delivery_radius_km=Decimal("30"),
                     express_enabled=True, status="ACTIVE", hourly_delivery_capacity=50)
        hcm = Shop(seller_id=seller.id, name=f"AI HCMC Shop {suffix}", city="Hồ Chí Minh", district="Quận 1",
                   status="ACTIVE", hourly_delivery_capacity=50)
        db.add_all([hanoi, hcm])
        db.flush()
        shop_ids = [hanoi.id, hcm.id]
        db.add(DeliverySlot(shop_id=hanoi.id, time_slot="17:00-18:00", is_active=True, capacity=50))

        definitions = [
            (hanoi, "Birthday Bouquet", "Hoa sinh nhật tươi cho bạn gái", "Hoa hồng", "Hồng", "Sinh nhật", 450000, 5),
            (hanoi, "Luxury Mother Bouquet", "Bó hoa sang trọng để tặng mẹ", "Hoa hồng", "Đỏ", "Tặng mẹ", 700000, 5),
            (hanoi, "White Wedding Bouquet", "Hoa cưới màu trắng thanh lịch", "Tulip", "Trắng", "Cưới", 280000, 5),
            (hanoi, "Hanoi Delivery Bouquet", "Bó hoa giao tại Hà Nội", "Hoa hồng", "Vàng", "Sinh nhật", 350000, 5),
            (hanoi, "17h Delivery Bouquet", "Bó hoa giao lúc 17h tại Hà Nội", "Hoa hồng", "Hồng", "Sinh nhật", 500000, 5),
            (hcm, "Hanoi Remote Bouquet", "Hoa tại Hà Nội nhưng shop đặt ở TP Hồ Chí Minh", "Hoa hồng", "Hồng", "Sinh nhật", 200000, 5),
            (hanoi, "Birthday Out Of Stock", "Hoa sinh nhật hết hàng", "Hoa hồng", "Hồng", "Sinh nhật", 100000, 0),
        ]
        products = []
        for index, (shop, name, description, flower, color, occasion, price, stock) in enumerate(definitions):
            product = Product(shop_id=shop.id, name=f"{name} {suffix}", description=description,
                              flower_type=flower, color=color, occasion=occasion,
                              base_price=Decimal(price), status="ACTIVE", rating=Decimal("4.8"), review_count=4)
            db.add(product)
            products.append((product, price, stock, index))
        address = CustomerAddress(customer_id=customer.id, recipient_name="Test Recipient", recipient_phone=f"090{suffix[:7]}",
                                  city="Hà Nội", district="Ba Đình", address="Public test address",
                                  latitude=Decimal("21.0300000"), longitude=Decimal("105.8560000"))
        foreign_address = CustomerAddress(customer_id=other_customer.id, recipient_name="Other Recipient",
                                          recipient_phone=f"091{suffix[:7]}", city="Hà Nội", district="Ba Đình",
                                          address="Other test address", latitude=Decimal("21.0300000"),
                                          longitude=Decimal("105.8560000"))
        db.add_all([address, foreign_address])
        db.flush()
        address_ids = [address.id, foreign_address.id]
        variants = []
        for product, price, stock, index in products:
            variant = ProductVariant(product_id=product.id, name="Standard", price=Decimal(price),
                                     sku=f"AI-SEM-{suffix}-{index}", stock_quantity=stock,
                                     is_active=True, availability_type="IN_STOCK", daily_capacity=20,
                                     minimum_preorder_days=0, preparation_time_days=0)
            variants.append(variant)
        db.add_all(variants)
        db.flush()
        product_ids = [product.id for product, _, _, _ in products]
        for product, _, _, _ in products:
            assert upsert_product_embedding(db, product.id, product_embedding_document(product), provider)
            assert not upsert_product_embedding(db, product.id, product_embedding_document(product), provider)
        db.commit()
        customer_token = create_token(customer)
        seller_token = create_token(seller_user)
        admin_token = create_token(admin)

        # Verify actual pgvector cosine ranking before exercising the HTTP contract.
        nearest = semantic_candidate_ids(db, _unit_vector(0), provider.model_name, provider.version, 20)
        similarity_by_id = dict(nearest)
        assert products[0][0].id in similarity_by_id
        assert similarity_by_id[products[0][0].id] > similarity_by_id[products[1][0].id]

        monkeypatch.setattr(routes, "configured_embedding_provider", lambda: provider)
        client = TestClient(app)
        root = "/api/v1/ai/search"

        assert client.post(root, json={"message": "hoa sinh nhật"}).status_code == 401
        assert client.post(root, headers={"Authorization": f"Bearer {seller_token}"},
                           json={"message": "hoa sinh nhật"}).status_code == 403

        def search(message, conversation=None, **extra):
            return client.post(root, headers={"Authorization": f"Bearer {customer_token}"}, json={
                "message": message, "conversation": conversation or [], "max_products": 10, **extra,
            })

        # The seven requested Vietnamese demos reach the vector query path and then backend filters.
        birthday = search("Tôi cần hoa sinh nhật dưới 500k")
        assert birthday.status_code == 200, birthday.text
        assert birthday.json()["semantic_enabled"] is True
        assert products[0][0].id in [item["id"] for item in birthday.json()["products"]]
        assert products[6][0].id not in [item["id"] for item in birthday.json()["products"]]
        assert products[1][0].id not in [item["id"] for item in birthday.json()["products"]]

        mother = search("Tôi muốn hoa sang trọng tặng mẹ")
        assert products[1][0].id in [item["id"] for item in mother.json()["products"]]

        white = search("Có hoa màu trắng dưới 300k không?")
        assert white.json()["semantic_enabled"] is True
        assert [item["id"] for item in white.json()["products"]] == [products[2][0].id]
        with monkeypatch.context() as hybrid:
            hybrid.setattr(routes.settings, "ai_hybrid_retrieval", True)
            hybrid.setattr(routes.settings, "ai_embedding_candidate_limit", 1)
            filtered = search("Có hoa màu trắng dưới 300k không?").json()
            assert filtered["retrieval_mode"] == "semantic"
            assert [card["id"] for card in filtered["products"]] == [products[2][0].id]
            assert filtered["products"][0]["relevance_score"] is not None
            hybrid.setattr(routes.settings, "ai_embedding_min_cosine", 0.9)
            hybrid.setattr(provider, "embed_text", lambda query: _unit_vector(10))
            absent = search("Mẫu chậu cây không có trong danh mục").json()
            assert absent["intent"] == "NO_MATCH" and absent["products"] == []

        hanoi_today = search("Tìm hoa ở Hà Nội giao hôm nay")
        hanoi_ids = [item["id"] for item in hanoi_today.json()["products"]]
        hanoi_ctx = routes._parse_ai_context("Tìm hoa ở Hà Nội giao hôm nay", [])
        hanoi_vectors = semantic_candidate_ids(db, provider.embed_text(hanoi_ctx["context"]),
                                               provider.model_name, provider.version, 20)
        hanoi_slot = routes._shop_slot_state(hanoi, expected_day, "17:00-18:00", db, "STANDARD")
        hanoi_available = routes.availability_for_variant(variants[3], expected_day, db)
        assert hanoi_ctx["city"] == "Hà Nội", hanoi_ctx
        assert hanoi_ctx["requested_date"] == expected_day, hanoi_ctx
        assert products[3][0].id in [pid for pid, _ in hanoi_vectors], hanoi_vectors
        assert hanoi_slot[0] is True, hanoi_slot
        assert hanoi_available[0] is True, hanoi_available
        assert hanoi_today.json()["semantic_enabled"] is True, hanoi_today.text
        assert products[5][0].id not in hanoi_ids
        assert all(item["shop_city"] == "Hà Nội" for item in hanoi_today.json()["products"])

        slot = search("Tìm hoa 500k giao lúc 17h")
        slot_ids = [item["id"] for item in slot.json()["products"]]
        assert slot.json()["semantic_enabled"] is True
        assert products[4][0].id in slot_ids
        assert slot.json()["products"][slot_ids.index(products[4][0].id)]["eligible_to_order"] is True

        refs = [{"role": "assistant", "content": "Mẫu tham khảo", "product_ids": [products[0][0].id, products[1][0].id]}]
        richer = search("Cho tôi mẫu sang hơn", refs)
        richer_ctx = routes._parse_ai_context("Cho tôi mẫu sang hơn", refs)
        richer_vectors = semantic_candidate_ids(db, provider.embed_text(richer_ctx["context"]),
                                                provider.model_name, provider.version, 20)
        assert products[1][0].id in [pid for pid, _ in richer_vectors], richer_vectors
        assert richer_ctx["referenced_product_ids"] == [products[0][0].id, products[1][0].id], richer_ctx
        assert richer.json()["semantic_enabled"] is True, richer.json()
        assert richer.json()["products"][0]["id"] == products[1][0].id
        compare = search("So sánh mẫu thứ 2 với mẫu thứ 1.", refs).json()
        assert {item["id"] for item in compare["products"]} == set(refs[0]["product_ids"])
        assert set(compare["comparison"]["product_ids"]) == set(refs[0]["product_ids"])
        assert search("Mẫu thứ 3", refs).json()["products"] == []

        express = search("Mẫu thứ 2 giao Express được không?", refs, address_id=address_ids[0])
        assert express.json()["semantic_enabled"] is True
        assert [item["id"] for item in express.json()["products"]] == [products[1][0].id]
        assert express.json()["products"][0]["eligible_to_order"] is True
        express_without_address = search("Mẫu thứ 2 giao Express được không?", refs)
        assert express_without_address.json()["products"] == []
        assert express_without_address.json()["intent"] == "DELIVERY_CLARIFICATION"
        assert search("Mẫu thứ 2 giao Express được không?", refs, address_id=address_ids[1]).status_code == 404

        # The provider receives a privacy-filtered query and the response never returns vectors or PII.
        private_query = "hoa sinh nhật buyer@example.com phone 0912345678, Địa chỉ: 12 Nguyễn Du"
        privacy_response = search(private_query)
        assert privacy_response.status_code == 200
        last_query = provider.received[-1]
        for sensitive in ("buyer@example.com", "0912345678", "Nguyễn Du"):
            assert sensitive not in last_query
            assert sensitive not in privacy_response.text
        assert "embedding" not in privacy_response.text

        class BrokenProvider(_FixtureProvider):
            def embed_text(self, value):
                raise EmbeddingProviderError("test timeout")

        monkeypatch.setattr(routes, "configured_embedding_provider", lambda: BrokenProvider())
        fallback = search("hoa sinh nhật")
        assert fallback.status_code == 200
        assert fallback.json()["retrieval_mode"] == "deterministic_fallback"
        assert fallback.json()["semantic_enabled"] is False

        monkeypatch.setattr(routes, "configured_embedding_provider", lambda: None)
        assert client.post("/api/v1/admin/ai/product-embeddings/reindex",
                           headers={"Authorization": f"Bearer {seller_token}"}).status_code == 403
        assert client.post("/api/v1/admin/ai/product-embeddings/reindex",
                           headers={"Authorization": f"Bearer {admin_token}"}).status_code == 503
        assert client.post("/api/v1/admin/ai/product-embeddings/reindex").status_code == 401

        # Exercise a successful admin reindex batch without leaving its fixture vector behind.
        reindex_product_id = db.scalar(select(Product.id).join(Shop).where(
            Product.status == "ACTIVE", Shop.status == "ACTIVE").order_by(Product.id).limit(1))
        reindex_row_existed = bool(db.execute(text("""SELECT 1 FROM product_embeddings
            WHERE product_id=:product_id AND embedding_model=:model AND embedding_version=:version"""), {
                "product_id": reindex_product_id, "model": provider.model_name, "version": provider.version,
            }).first())
        monkeypatch.setattr(routes, "configured_embedding_provider", lambda: provider)
        indexed = client.post("/api/v1/admin/ai/product-embeddings/reindex?limit=1&offset=0",
                              headers={"Authorization": f"Bearer {admin_token}"})
        if indexed.status_code == 200:
            reindex_embedding_added = not reindex_row_existed and indexed.json().get("indexed") == 1
        assert indexed.status_code == 200, indexed.text
        assert indexed.json()["indexed"] + indexed.json()["unchanged"] == 1
        assert indexed.json()["next_offset"] == 1
        assert "embedding" not in indexed.text

    finally:
        db.rollback()
        cleanup = SessionLocal()
        try:
            if reindex_product_id and reindex_embedding_added:
                cleanup.execute(text("""DELETE FROM product_embeddings
                    WHERE product_id=:product_id AND embedding_model=:model AND embedding_version=:version"""), {
                        "product_id": reindex_product_id, "model": provider.model_name, "version": provider.version,
                    })
            if product_ids:
                cleanup.execute(delete(ProductVariant).where(ProductVariant.product_id.in_(product_ids)))
                cleanup.execute(delete(Product).where(Product.id.in_(product_ids)))
            if shop_ids:
                cleanup.execute(delete(DeliverySlot).where(DeliverySlot.shop_id.in_(shop_ids)))
                cleanup.execute(delete(Shop).where(Shop.id.in_(shop_ids)))
            if user_ids:
                cleanup.execute(delete(CustomerAddress).where(CustomerAddress.customer_id.in_(user_ids)))
                cleanup.execute(delete(Seller).where(Seller.user_id.in_(user_ids)))
                cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()
        except Exception:
            cleanup.rollback()
            raise
        finally:
            cleanup.close()
            db.close()
