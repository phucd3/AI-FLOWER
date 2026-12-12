from datetime import date, timedelta
from decimal import Decimal
import pytest

from app.api.routes import (
    _business_today, _norm_text, _parse_ai_context, _passes_hard_budget_filter,
    _shop_matches_area,
)


def test_all_phase_6a_demo_queries_parse_their_structured_constraints():
    birthday = _parse_ai_context("Tôi cần hoa sinh nhật dưới 500k", [])
    assert birthday["budget"] == 500000
    assert birthday["budget_mode"] == "max"
    assert birthday["occasion"] == "Sinh nhật"

    luxury_for_mother = _parse_ai_context("Tôi muốn hoa sang trọng tặng mẹ", [])
    assert luxury_for_mother["occasion"] == "Tặng mẹ"
    assert "sang trong" in _norm_text(luxury_for_mother["context"])

    white = _parse_ai_context("Có hoa màu trắng dưới 300k không?", [])
    assert white["color"] == "Trắng"
    assert white["budget"] == 300000
    assert white["budget_mode"] == "max"

    hanoi_today = _parse_ai_context("Tìm hoa ở Hà Nội giao hôm nay", [])
    assert hanoi_today["city"] == "Hà Nội"
    assert hanoi_today["requested_date"] == _business_today()
    assert hanoi_today["color"] is None
    assert _parse_ai_context("Tìm hoa màu tím", [])["color"] == "Tím"

    at_five = _parse_ai_context("Tìm hoa 500k giao lúc 17h", [])
    assert at_five["budget"] == 500000
    assert at_five["requested_time_slot"] == "17:00-18:00"

    richer_followup = _parse_ai_context(
        "Cho tôi mẫu sang hơn",
        [{"role": "assistant", "content": "Đây là các mẫu.", "product_ids": [41, 42]}],
    )
    assert richer_followup["referenced_product_ids"] == [41, 42]
    assert "sang hon" in richer_followup["current_norm"]
    assert richer_followup["city"] is None

    express_followup = _parse_ai_context(
        "Mẫu thứ 2 giao Express được không?",
        [{"role": "assistant", "content": "Đây là các mẫu.", "product_ids": [41, 42]}],
    )
    assert express_followup["referenced_product_ids"] == [41, 42]
    assert express_followup["followup_index"] == 2
    assert express_followup["delivery_type"] == "EXPRESS"


def test_requested_date_parsing_uses_local_today_and_tomorrow():
    tomorrow = _parse_ai_context("hoa giao ngày mai", [])
    assert tomorrow["requested_date"] == _business_today() + timedelta(days=1)


@pytest.mark.parametrize(
    ("query", "city", "district"),
    [
        ("Express hôm nay tại Quận 3", None, "Quận 3"),
        ("Express ngày mai tại Hải Châu", None, "Hải Châu"),
        ("Hoa giao tại Nam Từ Liêm", None, "Nam Từ Liêm"),
        ("Hoa giao hôm nay tại Hà Nội", "Hà Nội", None),
    ],
)
def test_city_and_district_constraints_parse(query, city, district):
    parsed = _parse_ai_context(query, [])
    assert parsed["city"] == city
    assert parsed["district"] == district


def test_shop_area_filter_matches_city_and_district_independently():
    from types import SimpleNamespace

    shop = SimpleNamespace(city="Hồ Chí Minh", district="Quận 3", service_area=None)
    assert _shop_matches_area(shop, district="Quận 3")
    assert _shop_matches_area(shop, city="Hồ Chí Minh", district="Quận 3")
    assert not _shop_matches_area(shop, district="Hải Châu")


@pytest.mark.parametrize(
    ("message", "budget", "mode", "budget_min", "budget_max"),
    [
        ("hoa dưới 500 nghìn", 500_000, "max", None, 500_000),
        ("hoa dưới ba trăm nghìn", 300_000, "max", None, 300_000),
        ("hoa dưới 500k", 500_000, "max", None, 500_000),
        ("hoa giá thấp hơn 300k", 300_000, "max", None, 300_000),
        ("hoa không quá 500.000", 500_000, "max", None, 500_000),
        ("hoa tối đa 500k", 500_000, "max", None, 500_000),
        ("hoa trên 500k", 500_000, "min", 500_000, None),
        ("hoa từ 300 đến 500 nghìn", 500_000, "range", 300_000, 500_000),
        ("hoa 300-500k", 500_000, "range", 300_000, 500_000),
        ("hoa khoảng 400 nghìn", 400_000, "target", None, None),
        ("hoa tầm 500k", 500_000, "target", None, None),
        ("hoa 1 triệu", 1_000_000, "target", None, None),
        ("hoa một triệu", 1_000_000, "target", None, None),
        ("hoa 1 triệu đồng", 1_000_000, "target", None, None),
        ("hoa 1,5 triệu", 1_500_000, "target", None, None),
        ("hoa 1.5 triệu", 1_500_000, "target", None, None),
        ("hoa 1.000.000 đồng", 1_000_000, "target", None, None),
        ("hoa 500,000", 500_000, "target", None, None),
        ("hoa 1000000", 1_000_000, "target", None, None),
        ("hoa 500 K", 500_000, "target", None, None),
        ("hoa 500 ngàn", 500_000, "target", None, None),
        ("hoa 500 nghìn đồng", 500_000, "target", None, None),
        ("hoa 500.000 đồng", 500_000, "target", None, None),
        ("hoa 5 trăm nghìn", 500_000, "target", None, None),
        ("hoa từ 300k đến 500k", 500_000, "range", 300_000, 500_000),
    ],
)
def test_vietnamese_budget_parser_amounts_and_semantics(message, budget, mode, budget_min, budget_max):
    parsed = _parse_ai_context(message, [])
    assert parsed["budget"] == Decimal(budget)
    assert parsed["budget_mode"] == mode
    assert parsed["budget_min"] == (Decimal(budget_min) if budget_min is not None else None)
    assert parsed["budget_max"] == (Decimal(budget_max) if budget_max is not None else None)


def test_vietnamese_budget_parser_ignores_unrelated_delivery_hours():
    parsed = _parse_ai_context("Giao hoa lúc 17h, ngân sách tối đa 500 nghìn", [])
    assert parsed["budget"] == Decimal(500_000)
    assert parsed["budget_mode"] == "max"
    assert parsed["requested_time_slot"] == "17:00-18:00"


def test_hard_budget_filter_checks_variant_prices_and_range_on_same_variant():
    prices = [Decimal(250_000), Decimal(520_000)]
    assert _passes_hard_budget_filter(prices, Decimal(500_000), "max") is True
    assert _passes_hard_budget_filter([Decimal(520_000)], Decimal(500_000), "max") is False
    assert _passes_hard_budget_filter([Decimal(550_000)], Decimal(500_000), "min") is True
    assert _passes_hard_budget_filter(
        [Decimal(250_000), Decimal(520_000)], Decimal(500_000), "range",
        Decimal(300_000), Decimal(500_000),
    ) is False
    assert _passes_hard_budget_filter(
        [Decimal(350_000)], Decimal(500_000), "range", Decimal(300_000), Decimal(500_000)
    ) is True
    # “around” remains a soft target and does not become a hard cap.
    assert _passes_hard_budget_filter([Decimal(700_000)], Decimal(400_000), "target") is True


def test_delivery_cutoff_cannot_be_converted_to_a_later_delivery_slot(monkeypatch):
    from types import SimpleNamespace
    from app.api import routes
    from app.schemas import AIChatMessageIn, AISearchIn

    def unexpected(*args, **kwargs):
        raise AssertionError("Ambiguous deadline must stop before querying provider or catalog")

    monkeypatch.setattr(routes, "configured_embedding_provider", unexpected)
    for message in ("Giao trước 17h", "Nhận hoa chậm nhất 17h30"):
        payload = {"message": message, "conversation": [], "max_products": 3}
        assert routes._parse_ai_context(message, [])["requested_time_slot"] is None
        chat = routes.ai_chat(AIChatMessageIn(**payload), SimpleNamespace(scalars=unexpected))
        semantic = routes.ai_search(AISearchIn(**payload), SimpleNamespace(role="CUSTOMER"),
                                    SimpleNamespace(scalars=unexpected))
        assert chat == semantic and chat.intent == "DELIVERY_CLARIFICATION" and not chat.products


def test_prompt_p07_has_a_deterministic_fallback():
    context = _parse_ai_context("Tìm hoa cho mẹ, mẹ thích trắng.", [])
    assert (context["color"], context["occasion"]) == ("Trắng", "Tặng mẹ")


@pytest.mark.parametrize("message", [
    "Cửa hàng có bán bình thủy tinh rỗng không?",
    "Shop có lọ sứ không kèm hoa không?",
    "Mua riêng chậu gốm rỗng được không?",
    "Ban co binh rong khong?",
])
def test_standalone_accessories_do_not_inherit_flower_recommendations(message, monkeypatch):
    from types import SimpleNamespace

    from app.api import routes
    from app.schemas import AIChatMessageIn, AISearchIn

    def unexpected(*args, **kwargs):
        raise AssertionError("A standalone purchase cannot be answered with an unrelated bouquet")

    monkeypatch.setattr(routes, "configured_embedding_provider", unexpected)
    history = [
        {"role": "user", "content": "Tulip trắng dưới 450k"},
        {"role": "assistant", "content": "Các bó tulip", "product_ids": [42]},
    ]
    db = SimpleNamespace(scalars=unexpected)
    chat = routes.ai_chat(AIChatMessageIn(message=message, conversation=history), db)
    search = routes.ai_search(AISearchIn(message=message, conversation=history),
                              SimpleNamespace(role="CUSTOMER"), db)
    assert chat == search
    assert search.intent == "NO_MATCH"
    assert search.products == []
    assert not search.semantic_enabled


@pytest.mark.parametrize("message", [
    "Có mẫu tulip trắng cắm trong bình thủy tinh rộng không?",
    "Tôi muốn hoa ly trắng cắm trong bình riêng",
    "Tôi cần hoa ly trắng, không cần bình.",
])
def test_container_qualifiers_do_not_intercept_flower_searches(message):
    from app.api.routes import _standalone_container_request

    assert not _standalone_container_request(message)


def test_followup_amount_retains_hard_budget_until_explicitly_cleared():
    history = [{"role": "user", "content": "Tulip dưới 450k."}]
    updated = _parse_ai_context("Nâng lên 520k.", history)
    assert updated["budget_mode"] == "max" and updated["budget_max"] == 520000
    assert _parse_ai_context("Bỏ giới hạn giá.", history)["budget"] is None


def test_commercial_flower_and_price_restates_search_and_price_followup_inherits_it(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "app_env", "commercial_live")
    history = [{"role": "user", "content": "Hoa hồng đỏ dưới 500k, giao Đà Nẵng ngày mai lúc 17h"}]
    fresh = "Bó hoa ly giá tầm 200k thì sao"
    context = _parse_ai_context(fresh, history)
    assert (context["flower_type"], context["budget_mode"], context["budget"]) == ("Ly", "target", 200_000)
    assert all(context[key] is None for key in ("color", "city", "requested_date", "requested_time_slot"))
    history.append({"role": "user", "content": fresh})
    context = _parse_ai_context("vậy giá trên 300k", history)
    assert (context["flower_type"], context["budget_mode"], context["budget"]) == ("Ly", "min", 300_000)
    assert not _passes_hard_budget_filter([Decimal(300_000)], context["budget"], context["budget_mode"],
                                          strict_min=context["budget_strict_min"])
    assert _passes_hard_budget_filter([Decimal(320_000)], context["budget"], context["budget_mode"],
                                      strict_min=context["budget_strict_min"])


def test_commercial_budget_reply_distinguishes_leading_flowers_from_mixed_bouquets(monkeypatch):
    from types import SimpleNamespace
    from app.api.routes import _commercial_budget_reply, _primary_catalog_flower
    from app.config import settings

    monkeypatch.setattr(settings, "app_env", "commercial_live")
    lily = SimpleNamespace(name="Ly Mix Pastel", flower_type="Ly kép, hoa hồng",
                           min_price=Decimal(300_000), variants=[{"price": 300_000}])
    mixed = SimpleNamespace(name="Pink Melody", flower_type="Hoa hồng kiểu Nhật, lily hồng",
                             min_price=Decimal(280_000), variants=[{"price": 280_000}])
    assert _primary_catalog_flower(lily, "Ly")
    assert not _primary_catalog_flower(mixed, "Ly")
    context = _parse_ai_context("Bó hoa ly giá tầm 200k thì sao", [])
    reply = _commercial_budget_reply(context, [lily, mixed])
    assert "Ly Mix Pastel với giá 300.000 ₫, cao hơn 100.000 ₫" in reply
    assert "bó phối có hoa ly, Pink Melody có giá từ 280.000 ₫" in reply


def test_rose_name_is_not_a_color_and_existing_academic_catalog_can_match():
    from types import SimpleNamespace
    from app.api.routes import _matches_ai_flower_type, _parse_ai_context

    parsed = _parse_ai_context("Tìm hoa hồng", [])
    assert parsed["flower_type"] == "Hoa hồng" and parsed["color"] is None
    assert _parse_ai_context("Tìm hoa hồng màu hồng", [])["color"] == "Hồng"
    assert _matches_ai_flower_type(SimpleNamespace(flower_type=None, name="Bó hồng Academic"),
                                   "bo hong academic", "Hoa hồng")
    assert not _matches_ai_flower_type(SimpleNamespace(flower_type="Tulip", name="Tulip hồng"),
                                       "tulip hong", "Hoa hồng")

def test_commercial_delivery_chat_distinguishes_bouquet_reference_from_order_quantity(monkeypatch):
    from app.api import routes
    from app.config import settings
    from app.schemas import AIChatMessageIn

    monkeypatch.setattr(settings, "app_env", "commercial_live")
    first = "Bó hoa mà tầm dưới 400k giao được ngay lúc 7h sáng được không"
    followup = "3 bó bạn gửi có bó nào có thể giao vào lúc 7h sáng hôm nay không"
    history = [{"role": "user", "content": first}, {"role": "assistant", "product_ids": [3, 8, 9]}]
    ctx = routes._parse_ai_context(followup, history)
    assert ctx["quantity_requirement"].status == "NOT_SPECIFIED"
    assert ctx["requested_time_slot"] == "07:00-08:00"
    assert ctx["requested_date"] == routes._business_today()
    assert ctx["budget_max"] == 400000
    assert routes._ai_reference_filter(ctx) == {3, 8, 9}
    assert routes._parse_ai_context("Tôi muốn đặt 3 bó", history)["quantity_requirement"].quantity == 3
    assert routes._parse_ai_context("Giao hoa lúc 7h tối", [])["requested_time_slot"] == "19:00-20:00"

    class EmptyDB:
        def scalars(self, _query):
            return self
        def all(self):
            return []

    answer = routes.ai_chat(AIChatMessageIn(message=first), EmptyDB())
    assert answer.intent == "DELIVERY_CLARIFICATION"
    assert "07:00-08:00 hôm nay" in answer.reply
    assert answer.products == []
