import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.api.routes import (
    _apply_quantity_eligibility,
    _business_today,
    _parse_ai_context,
    _quantity_eligibility,
)
import app.api.routes as routes
from app.schemas import AISearchIn
from app.schemas import AIProductCard
from app.models import Product, ProductVariant
from test_full_demo_acceptance import demo_db


class ReadOnlyAvailabilityStub:
    """Query-only stub: reports no batches and an optional preorder calendar."""

    def __init__(self, calendar=None):
        self.calendar = calendar

    def scalar(self, statement):
        sql = str(statement).lower()
        if "inventory_batches" in sql:
            return 0
        if "availability_calendar" in sql:
            return self.calendar
        return None


def _variant(name="1 bông", *, stock=20, kind="IN_STOCK", lead=0, prep=0,
             daily_capacity=None, variant_id=7):
    return SimpleNamespace(
        id=variant_id,
        name=name,
        is_active=True,
        price=100_000,
        stock_quantity=stock,
        availability_type=kind,
        minimum_preorder_days=lead,
        preparation_time_days=prep,
        daily_capacity=daily_capacity,
    )


def _card_for(product, decision, requirement):
    variants = [
        {"id": variant.id, "name": variant.name, "stock_quantity": variant.stock_quantity,
         "availability_type": variant.availability_type}
        for variant in product.variants if variant.is_active
    ]
    card = AIProductCard(
        id=product.id, name=product.name, shop_id=1, base_price=100_000,
        variants=variants,
    )
    return _apply_quantity_eligibility(card, requirement, decision)


def _evaluate(query, variants, *, calendar=None, requested_date=None):
    ctx = _parse_ai_context(query, [])
    product = SimpleNamespace(id=101, name="Sản phẩm test", variants=variants)
    decision = _quantity_eligibility(
        product, ctx["quantity_requirement"], ReadOnlyAvailabilityStub(calendar), requested_date,
    )
    return _card_for(product, decision, ctx["quantity_requirement"])


def test_30_roses_with_stock_below_requested_quantity_is_not_eligible():
    card = _evaluate("Tôi cần 30 hoa hồng", [_variant(stock=15)])

    assert card.id == 101
    assert card.requested_quantity == 30
    assert card.requested_unit == "stems"
    assert card.requested_unit_was_explicit is False
    assert card.selected_variant_name == "1 bông"
    assert card.selected_variant_order_quantity == 30
    assert card.eligible_to_order is False
    assert card.eligibility_status == "INSUFFICIENT_STOCK"
    assert card.eligibility_reason == "INSUFFICIENT_STOCK"
    assert card.eligibility_message
    assert card.variants[0]["selected"] is True


def test_25_sunflower_stems_with_stock_below_25_is_not_eligible():
    card = _evaluate("Tôi cần 25 bông hướng dương", [_variant(stock=24)])

    assert card.requested_quantity == 25
    assert card.requested_unit == "stems"
    assert card.selected_variant_name == "1 bông"
    assert card.selected_variant_order_quantity == 25
    assert card.eligible_to_order is False
    assert card.eligibility_status == "INSUFFICIENT_STOCK"
    assert card.eligibility_reason == "INSUFFICIENT_STOCK"


def test_50_stem_request_does_not_claim_default_variant_is_a_50_stem_variant():
    card = _evaluate("Tôi cần 50 bông", [_variant(name="Tiêu chuẩn", stock=100)])

    assert card.id == 101
    assert card.requested_quantity == 50
    assert card.requested_unit == "stems"
    assert card.selected_variant_id is None
    assert card.selected_variant_name is None
    assert card.eligible_to_order is False
    assert card.eligibility_status == "NO_MATCHING_VARIANT"
    assert card.eligibility_reason == "NO_MATCHING_VARIANT"


def test_quantity_lower_than_stock_selects_matching_pack_and_is_eligible():
    card = _evaluate("Tôi cần 20 bông hoa hồng đỏ", [_variant(name="10 bông", stock=3)])

    assert card.requested_quantity == 20
    assert card.selected_variant_name == "10 bông"
    assert card.selected_variant_order_quantity == 2
    assert card.eligible_to_order is True
    assert card.eligibility_status == "IN_STOCK"
    assert card.eligibility_reason is None


def test_quantity_equal_to_stock_is_eligible():
    card = _evaluate("Tôi cần 10 bông", [_variant(stock=10)])

    assert card.requested_quantity == 10
    assert card.selected_variant_order_quantity == 10
    assert card.eligible_to_order is True
    assert card.eligibility_status == "IN_STOCK"


def test_quantity_one_above_stock_is_not_eligible():
    card = _evaluate("Tôi cần 11 bông", [_variant(stock=10)])

    assert card.requested_quantity == 11
    assert card.selected_variant_order_quantity == 11
    assert card.eligible_to_order is False
    assert card.eligibility_status == "INSUFFICIENT_STOCK"
    assert card.eligibility_reason == "INSUFFICIENT_STOCK"


def test_no_variant_with_matching_stem_pack_fails_closed():
    card = _evaluate("Tôi cần 50 bông", [_variant(name="20 bông", stock=10)])

    assert card.selected_variant_id is None
    assert card.eligible_to_order is False
    assert card.eligibility_status == "NO_MATCHING_VARIANT"
    assert card.eligibility_reason == "NO_MATCHING_VARIANT"


def test_missing_quantity_does_not_claim_eligibility():
    card = _evaluate("Tìm hoa hồng đỏ", [_variant(stock=100)])

    assert card.requested_quantity is None
    assert card.requested_unit is None
    assert card.selected_variant_id is None
    assert card.eligible_to_order is None
    assert card.eligibility_status == "NOT_VERIFIED"
    assert card.eligibility_reason == "QUANTITY_NOT_SPECIFIED"
    assert card.eligibility_message


def test_quantity_without_unit_is_not_assumed_to_be_bouquets_or_stems():
    card = _evaluate("Tôi muốn mua 20", [_variant(stock=100)])

    assert card.requested_quantity == 20
    assert card.requested_unit is None
    assert card.selected_variant_id is None
    assert card.eligible_to_order is False
    assert card.eligibility_status == "QUANTITY_UNIT_UNCLEAR"
    assert card.eligibility_reason == "QUANTITY_UNIT_UNCLEAR"


def test_preorder_with_valid_lead_time_and_calendar_capacity_is_eligible():
    delivery_date = _business_today() + timedelta(days=2)
    calendar = SimpleNamespace(
        capacity=5, reserved_quantity=1, is_closed=False,
    )
    card = _evaluate(
        "Tôi cần 50 bông", [_variant(name="50 bông - Đặt trước", stock=0,
                                     kind="PRE_ORDER", lead=2, prep=1, daily_capacity=10)],
        calendar=calendar, requested_date=delivery_date,
    )

    assert card.requested_quantity == 50
    assert card.selected_variant_name == "50 bông - Đặt trước"
    assert card.selected_variant_order_quantity == 1
    assert card.eligible_to_order is True
    assert card.eligibility_status == "PRE_ORDER"
    assert card.eligibility_reason is None


def test_preorder_before_minimum_lead_time_is_not_eligible():
    delivery_date = _business_today() + timedelta(days=1)
    card = _evaluate(
        "Tôi cần 50 bông", [_variant(name="50 bông - Đặt trước", stock=0,
                                     kind="PRE_ORDER", lead=2, daily_capacity=10)],
        requested_date=delivery_date,
    )

    assert card.selected_variant_name == "50 bông - Đặt trước"
    assert card.eligible_to_order is False
    assert card.eligibility_status == "PREORDER_LEAD_TIME_NOT_MET"
    assert card.eligibility_reason == "PREORDER_LEAD_TIME_NOT_MET"


def test_preorder_without_date_calendar_fails_closed():
    card = _evaluate(
        "Tôi cần 50 bông", [_variant(name="50 bông - Đặt trước", stock=0,
                                     kind="PRE_ORDER", lead=2, daily_capacity=None)],
    )

    assert card.selected_variant_name == "50 bông - Đặt trước"
    assert card.eligible_to_order is False
    assert card.eligibility_status == "PREORDER_SCHEDULE_UNAVAILABLE"
    assert card.eligibility_reason == "PREORDER_SCHEDULE_UNAVAILABLE"


def test_missing_variant_or_stock_data_fails_closed():
    missing_variant = _evaluate("Tôi cần 10 bông", [])
    missing_stock = _evaluate("Tôi cần 10 bông", [_variant(stock=None)])
    unknown_availability = _evaluate(
        "Tôi cần 10 bông", [_variant(stock=100, kind="UNRECOGNIZED")],
    )

    assert missing_variant.selected_variant_id is None
    assert missing_variant.eligible_to_order is False
    assert missing_variant.eligibility_status == "VARIANT_DATA_MISSING"
    assert missing_variant.eligibility_reason == "VARIANT_DATA_MISSING"
    assert missing_stock.selected_variant_name == "1 bông"
    assert missing_stock.eligible_to_order is False
    assert missing_stock.eligibility_status == "STOCK_UNKNOWN"
    assert missing_stock.eligibility_reason == "STOCK_UNKNOWN"
    assert unknown_availability.eligible_to_order is False
    assert unknown_availability.eligibility_status == "AVAILABILITY_UNKNOWN"
    assert unknown_availability.eligibility_reason == "AVAILABILITY_UNKNOWN"


def test_three_bouquets_each_with_ten_stems_are_not_confused_with_thirty_variant_units():
    ctx = _parse_ai_context("Tôi cần 3 bó hoa, mỗi bó 10 bông", [])
    requirement = ctx["quantity_requirement"]
    assert requirement.quantity == 3
    assert requirement.unit == "bouquets"
    assert requirement.stems_per_bouquet == 10

    card = _evaluate(
        "Tôi cần 3 bó hoa, mỗi bó 10 bông", [_variant(name="10 bông", stock=2)],
    )
    assert card.requested_quantity == 3
    assert card.requested_unit == "bouquets"
    assert card.requested_stems_per_bouquet == 10
    assert card.selected_variant_order_quantity == 3
    assert card.eligible_to_order is False
    assert card.eligibility_status == "INSUFFICIENT_STOCK"


@pytest.mark.parametrize(
    ("query", "count", "unit"),
    [
        ("30 hoa hồng", 30, "stems"),
        ("25 bông hướng dương", 25, "stems"),
        ("50 bông", 50, "stems"),
        ("20 bông hoa hồng đỏ", 20, "stems"),
        ("3 bó hoa, mỗi bó 10 bông", 3, "bouquets"),
    ],
)
def test_quantity_parser_captures_supported_vietnamese_phrases(query, count, unit):
    requirement = _parse_ai_context(query, [])["quantity_requirement"]
    assert requirement.status == "CLEAR"
    assert requirement.quantity == count
    assert requirement.unit == unit


class ReadOnlyRouteDB(ReadOnlyAvailabilityStub):
    def __init__(self, products):
        super().__init__()
        self.products = products

    def scalars(self, statement):
        entity = statement.column_descriptions[0]["entity"]
        name = getattr(entity, "__name__", "")
        rows = self.products if name == "Product" else []
        return SimpleNamespace(all=lambda: rows)


def _product_for_route(name, flower_type, variant):
    shop = SimpleNamespace(
        id=1, name="Test Flower Shop", city=None, district=None,
        service_area=None, status="ACTIVE", express_enabled=False,
        express_radius_km=None, delivery_radius_km=None,
        latitude=None, longitude=None,
    )
    return SimpleNamespace(
        id=101, name=name, shop_id=1, shop=shop, variants=[variant], options=[],
        base_price=100_000, description="hoa tươi", flower_type=flower_type,
        color="Đỏ", occasion="Sinh nhật", status="ACTIVE", rating=4.8,
        review_count=0, image_url=None, image_urls=[],
    )


@pytest.mark.parametrize(
    ("query", "product_name", "flower_type", "variant", "expected_status", "selected", "eligible"),
    [
        # Phase 6A.10 catalog snapshot's unnamed/default variants have stock
        # counts but no flower-per-variant unit metadata. The safe route result
        # must therefore fail closed rather than reinterpret “Standard”.
        ("Tôi cần 30 hoa hồng", "Bó hoa hồng", "Hoa hồng", _variant(name="Tiêu chuẩn", stock=15),
         "NO_MATCHING_VARIANT", None, False),
        ("Tôi cần 25 bông hướng dương", "Hoa hướng dương", "Hướng dương", _variant(name="Tiêu chuẩn", stock=20),
         "NO_MATCHING_VARIANT", None, False),
        ("Tôi cần 50 bông", "Bó hoa hồng", "Hoa hồng", _variant(name="Tiêu chuẩn", stock=100),
         "NO_MATCHING_VARIANT", None, False),
        ("Tôi cần 20 bông", "Bó hoa test", "Hoa hồng", _variant(name="10 bông", stock=2),
         "IN_STOCK", "10 bông", True),
        ("Tôi cần 20 bông", "Bó hoa test", "Hoa hồng", _variant(name="10 bông", stock=1),
         "INSUFFICIENT_STOCK", "10 bông", False),
    ],
)
def test_semantic_search_route_returns_correct_quantity_variant_and_failure_reason(
    monkeypatch, query, product_name, flower_type, variant, expected_status, selected, eligible,
):
    product = _product_for_route(product_name, flower_type, variant)
    provider = SimpleNamespace(
        model_name="offline-test-provider", version="fixture",
        embed_text=lambda text: [0.1, 0.2],
    )
    monkeypatch.setattr(routes, "configured_embedding_provider", lambda: provider)
    monkeypatch.setattr(routes, "semantic_candidate_ids", lambda *args: [(product.id, 0.91)])
    monkeypatch.setattr(
        routes, "product_embedding_document",
        lambda item: f"{item.name} {item.flower_type} {item.color} {item.occasion}",
    )

    result = routes.ai_search(
        AISearchIn(message=query), SimpleNamespace(role="CUSTOMER", id=42),
        ReadOnlyRouteDB([product]),
    )

    assert result.retrieval_mode == "semantic"
    if not eligible:
        assert result.intent == "NO_MATCH"
        assert result.products == []
        return
    assert result.semantic_enabled is True
    assert len(result.products) == 1
    card = result.products[0]
    assert card.id == product.id
    assert card.eligibility_status == expected_status
    assert card.eligibility_reason == (None if eligible else expected_status)
    assert card.eligible_to_order is eligible
    assert card.eligibility_message
    assert card.requested_quantity == int(next(token for token in query.split() if token.isdigit()))
    if selected:
        assert card.selected_variant_name == selected
        assert card.selected_variant_order_quantity == 2
        assert card.variants[0]["selected"] is True
    else:
        assert card.selected_variant_id is None
        assert card.selected_variant_name is None
        assert card.selected_variant_order_quantity is None


def test_fallback_quantity_reads_real_catalog_and_leaves_inventory_unchanged(demo_db, monkeypatch):
    monkeypatch.setattr(routes.settings, "ai_embedding_url", "")
    db = demo_db["db"]
    product = db.get(Product, 1)
    product.name = "Bó hoa hồng"
    product.flower_type = "Hoa hồng"
    variant = db.get(ProductVariant, 1)
    variant.name = "10 bông"
    variant.stock_quantity = 2
    db.commit()
    for count, expected in [(20, "IN_STOCK"), (30, "INSUFFICIENT_STOCK")]:
        result = routes.ai_search(AISearchIn(message=f"Tôi cần {count} bông hoa hồng"),
                                  demo_db["users"]["customer"], db)
        assert result.retrieval_mode == "deterministic_fallback"
        assert result.semantic_enabled is False
        if expected == "INSUFFICIENT_STOCK":
            assert result.intent == "NO_MATCH"
            assert result.products == []
            continue
        assert [card.id for card in result.products] == [product.id]
        card = result.products[0]
        assert card.image_url is None and card.image_urls == []
        assert card.requested_quantity == count
        assert card.selected_variant_order_quantity == count // 10
        assert card.eligibility_status == expected
        assert card.eligible_to_order == (expected == "IN_STOCK")
    db.expire_all()
    assert db.get(ProductVariant, 1).stock_quantity == 2


def test_fallback_applies_all_constraints_to_the_same_variant(demo_db, monkeypatch):
    monkeypatch.setattr(routes, "configured_embedding_provider", lambda: None)
    db = demo_db["db"]
    product = db.get(Product, 1)
    product.name = "Bó tulip trắng"
    product.flower_type = "Tulip"
    product.color = "Trắng"
    variant = db.get(ProductVariant, 1)
    variant.name = "10 bông"
    variant.price = 80000
    variant.stock_quantity = 0
    db.add(ProductVariant(product_id=product.id, sku="strict-price-stock", name="20 bông",
                          price=150000, stock_quantity=5))
    db.commit()

    customer = demo_db["users"]["customer"]
    for message in ("Tulip trắng dưới 90k", "Hoa lavender trắng", "Mua hoa cát tường dưới 200k", "Có bình thủy tinh không?",
                    "Tulip trắng giao hỏa tốc", "Tulip trắng giao ngày mai lúc 10h30"):
        response = routes.ai_search(AISearchIn(message=message), customer, db)
        assert response.products == [], message

    response = routes.ai_search(AISearchIn(message="Tulip trắng dưới 200k"), customer, db)
    assert [card.id for card in response.products] == [product.id]
    assert response.products[0].min_price == 150000
    assert [variant["price"] for variant in response.products[0].variants] == [150000]


def test_approved_image_attributes_return_only_matching_eligible_products(demo_db, monkeypatch):
    import json

    db = demo_db["db"]
    product = db.get(Product, 1)
    product.flower_type = "Hoa hồng"
    product.color = "Đỏ"
    variant = db.get(ProductVariant, 1)
    variant.price = 120000
    variant.stock_quantity = 5
    db.commit()

    from pathlib import Path
    from app.config import settings
    from app.auth import ACADEMIC_SESSION, create_token
    from app.services import commercial_vision
    from test_vision_customer_core import attributes

    # The Owner prohibits authorizing product cards from color alone. Keep all
    # budget/species/delivery/stock expectations through approved attributes.
    # Provider observation is synthetic; this test never calls an AI service.
    for name,value in dict(app_env="commercial_live", recovery_mode=False,
                           commercial_vision_customer_uploads_enabled=True,
                           ai_gemini_vision_enabled=True).items():
        monkeypatch.setattr(settings,name,value)
    raw=(Path(__file__).resolve().parents[2]/"frontend/public/academic/vision/roses-09.jpg").read_bytes()
    async def read(size):
        return raw[:size]
    upload = SimpleNamespace(read=read, content_type="image/jpeg")
    request = SimpleNamespace(cookies={ACADEMIC_SESSION:create_token(demo_db["users"]["customer"])})
    monkeypatch.setattr(routes,"analyze_flower_palette",lambda *args:pytest.fail("Approved vision must not fall back to color"))
    monkeypatch.setattr(commercial_vision,"analyze_customer_image",lambda *args,**kwargs:
        commercial_vision.CommercialVisionResult("recognized","recognized",attributes(tones=["red"],palette="vivid"),
                                                 provider="gemini",model="synthetic-approved-test"))

    def search(query):
        history = json.dumps([{"role": "user", "content": query}], ensure_ascii=False)
        return asyncio.run(routes.ai_image_search(upload, history, db, request=request, consent=True))

    found = search("Hoa hồng dưới 150k")
    assert found.retrieval_mode == "gemini_vision_attributes"
    assert [card.id for card in found.products] == [product.id]
    assert not search("Hoa hồng dưới 90k").products
    assert not search("Tulip đỏ").products
    assert not search("Hoa hồng giao hỏa tốc").products
    variant.stock_quantity = 0
    db.commit()
    assert search("Hoa hồng dưới 150k").intent == "NO_MATCH"


def test_color_without_approved_domain_evidence_never_authorizes_product_cards(demo_db, monkeypatch):
    from pathlib import Path
    from app.config import settings
    from app.services import commercial_vision, academic_gemini
    for name,value in dict(app_env="test",ai_gemini_vision_enabled=False,
                           commercial_vision_customer_uploads_enabled=False).items():
        monkeypatch.setattr(settings,name,value)
    raw=(Path(__file__).resolve().parents[2]/"frontend/public/academic/vision/roses-09.jpg").read_bytes()
    async def read(size):return raw[:size]
    monkeypatch.setattr(commercial_vision,"analyze_customer_image",lambda *args,**kwargs:pytest.fail("No approved provider call"))
    monkeypatch.setattr(academic_gemini,"_generate",lambda *args,**kwargs:pytest.fail("No approved provider call"))
    monkeypatch.setattr(routes,"analyze_flower_palette",lambda *args:{"colors":["Đỏ"]})
    result=asyncio.run(routes.ai_image_search(SimpleNamespace(read=read,content_type="image/jpeg"),None,demo_db["db"]))
    assert result.intent=="NO_MATCH" and result.vision_status=="AMBIGUOUS"
    assert result.retrieval_mode=="image_domain_unavailable" and result.products==[]
