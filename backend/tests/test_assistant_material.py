"""Material constraints apply before ranking catalog recommendations."""
from datetime import date

import pytest

from app.api import routes
from app.config import settings
from app.models import Product, ProductVariant
from app.schemas import AIChatMessageIn, AISearchIn
from app.services.assistant_constraints import material_intent
from test_full_demo_acceptance import demo_db


@pytest.mark.parametrize(("turns", "required", "preferred"), [
    (["Cho tôi hoa sáp", "Loại nào rẻ hơn?"], {"WAX"}, None),
    (["Tôi cần hoa hồng sáp", "Đổi sang hoa tươi nhé"], {"FRESH"}, None),
    (["Ưu tiên hoa sáp, hoa tươi cũng được"], set(), "WAX"),
    (["Chỉ chọn hoa tươi, ưu tiên hoa sáp nếu có"], {"FRESH"}, "WAX"),
    (["Cần hoa sáp", "Chất liệu nào cũng được"], set(), None),
])
def test_material_intent_across_turns(turns, required, preferred):
    intent = material_intent(turns)
    assert intent.required == required
    assert intent.preferred == preferred


def test_explicitly_excluded_material():
    intent = material_intent(["Ưu tiên hoa sáp nhưng không lấy hoa tươi"])
    assert intent.preferred == "WAX"
    assert intent.allows("WAX")
    assert not intent.allows("FRESH")


def test_assistant_material_preserves_catalog_constraints(demo_db, monkeypatch):
    db = demo_db["db"]
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "ai_semantic_search_enabled", False)
    monkeypatch.setattr(routes, "_business_today", lambda: date(2026, 12, 25))

    def bouquet(name, material, occasion, price, stock):
        product = Product(shop_id=demo_db["shop"].id, name=name, material_type=material,
                          flower_type="Hoa hồng", color="hồng", occasion=occasion, base_price=price,
                          variants=[ProductVariant(name="Bó 10 bông", price=price, stock_quantity=stock)])
        db.add(product)
        db.flush()
        return product.id

    wax = bouquet("Bó sáp vừa giá", "WAX", "Sinh nhật; 8/3", 200000, 3)
    fresh = bouquet("Bó tươi vừa giá", "FRESH", "Sinh nhật; 8/3", 195000, 3)
    bouquet("Bó sáp vượt giá", "WAX", "8/3", 240000, 3)
    bouquet("Bó sáp thiếu tồn", "WAX", "8/3", 120000, 1)
    bouquet("Bó sáp sai dịp", "WAX", "Tốt nghiệp", 120000, 3)
    db.commit()

    context = [{"role": "user", "content": "Tôi chỉ lấy hoa hồng sáp"}]
    query = "Tư vấn 20 bông hoa hồng dịp 8/3 tổng dưới 420k"
    chat = routes.ai_chat(AIChatMessageIn(message=query, conversation=context), db)
    search = routes.ai_search(AISearchIn(message=query, conversation=context), demo_db["users"]["customer"], db)
    for result in (chat, search):
        assert [card.id for card in result.products] == [wax]
        assert result.products[0].selected_variant_order_quantity == 2
        assert result.products[0].material_type == "WAX"

    current = routes.ai_chat(AIChatMessageIn(
        message="Đổi sang hoa tươi, 20 bông hoa hồng dịp 8/3 tổng dưới 420k", conversation=context), db)
    assert [card.id for card in current.products] == [fresh]

    no_match = routes.ai_chat(AIChatMessageIn(message="20 bông hoa hồng sáp dịp 8/3, tổng dưới 100k"), db)
    assert not no_match.products and "hoa sáp" in no_match.reply and "chất liệu" in no_match.reply

    preference = routes.ai_chat(AIChatMessageIn(message="Tư vấn hoa hồng dịp 8/3, ưu tiên hoa sáp"), db)
    assert preference.products[0].material_type == "WAX"
    assert any(card.material_type == "FRESH" for card in preference.products)
    assert "Chất liệu ưu tiên là hoa sáp" in preference.reply
