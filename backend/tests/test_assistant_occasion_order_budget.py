"""Regression: occasion dates are not delivery commitments; counted budgets are totals."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from app.services.assistant_constraints import budget_price, budget_scope, numeric_delivery_date
from test_full_demo_acceptance import demo_db


@pytest.mark.parametrize(('text', 'expected'), [
    ('Tư vấn hoa dịp 8/3', None),
    ('Hoa nhân ngày 8/3', None),
    ('Hoa dịp ngày 20/10', None),
    ('Hoa dịp 8/3, giao ngày 9/3/2027', date(2027, 3, 9)),
    ('Hoa giao ngày 8/3', date(2026, 3, 8)),
    ('Hoa nhận ngày 8/3', date(2026, 3, 8)),
    ('Giao ngày 9/3/2027, dịp 8/3', date(2027, 3, 9)),
    ('Giao đúng dịp 8/3', date(2026, 3, 8)),
    ('Giao ngày 31/2/2027', None),
    ('Hoa giá 10-12 nghìn', None),
])
def test_numeric_delivery_date(text, expected):
    assert numeric_delivery_date(text, date(2026, 12, 25)) == expected


@pytest.mark.parametrize(('unit_price', 'packs', 'expected'), [
    (27500, 20, 550000), (295000, 2, 590000), (225000, 2, 450000),
    (450000, 1, 450000), (Decimal('21000'), 20, 420000),
])
def test_merchandise_subtotal(unit_price, packs, expected):
    assert budget_price(unit_price, packs, order_total=True) == expected
    assert budget_price(unit_price, packs, order_total=False) == unit_price


@pytest.mark.parametrize('quantity', [0, -1, 1.5, True])
def test_subtotal_rejects_invalid_pack_count(quantity):
    with pytest.raises(ValueError):
        budget_price(10000, quantity, order_total=True)


@pytest.mark.parametrize(('text', 'scope'), [
    ('2 bó, mỗi bó 10 bông, tổng dưới 450k', 'order_total'),
    ('20 bông giá mỗi bông dưới 25k', 'explicit_unit'),
    ('20 bông dưới 450k', None),
    ('25k/bông', 'explicit_unit'),
    ('Hoa tông màu đỏ giá mỗi bông dưới 25k', 'explicit_unit'),
    ('Tổng tối đa 450k, cỡ 20k/bông', 'ambiguous'),
])
def test_total_scope(text, scope):
    assert budget_scope(text) == scope


def test_route_context_and_variant_budget(monkeypatch):
    from app.api import routes
    monkeypatch.setattr(routes, '_business_today', lambda: date(2026, 12, 25))
    monkeypatch.setattr(routes, 'availability_for_variant', lambda *a, **kw: (True, None, 50, None))
    ctx = routes._parse_ai_context('Tư vấn 20 bông hoa hồng tổng dưới 450.000 ₫ dịp 8/3', [])
    assert ctx['requested_date'] is None
    assert ctx['budget'] == Decimal(450000) and ctx['budget_mode'] == 'max'
    assert ctx['quantity_requirement'].quantity == 20 and ctx['budget_order_total']
    for price, packs, expected in [(27500, 20, False), (295000, 2, False),
                                    (225000, 2, True), (21000, 20, True)]:
        variant = SimpleNamespace(price=Decimal(price), availability_type='IN_STOCK',
                                  minimum_preorder_days=0, preparation_time_days=0)
        decision = dict(selected_variant=variant, eligible_to_order=True, order_quantity=packs)
        assert bool(routes._eligible_ai_variants([variant], ctx, decision, None)) == expected
    decision = dict(selected_variant=variant, eligible_to_order=True, order_quantity=None)
    assert not routes._eligible_ai_variants([variant], ctx, decision, None)


def test_route_date_and_budget_followup(monkeypatch):
    from app.api import routes
    monkeypatch.setattr(routes, '_business_today', lambda: date(2026, 12, 25))
    context = routes._parse_ai_context('Hoa dưới 450k, cần 20 bông dịp 8/3', [])
    assert context['budget'] == Decimal(450000) and context['requested_date'] is None
    history = [{'role': 'user', 'content': 'Tôi cần 20 bông tổng dưới 450k, giao ngày 9/3/2027'}]
    context = routes._parse_ai_context('Dịp 8/3', history)
    assert context['requested_date'] == date(2027, 3, 9)
    assert context['budget'] == Decimal(450000)
    assert context['quantity_requirement'].quantity == 20
    assert routes._parse_ai_context('20 bông giá mỗi bông dưới 25k', [])['budget_unit_clarification']
    price_range = routes._parse_ai_context('Hoa giá 10-12 nghìn', [])
    assert price_range['budget_mode'] == 'range' and price_range['budget_min'] == 10000
    assert price_range['budget_max'] == 12000 and price_range['requested_date'] is None


def test_route_reply_uses_subtotal(monkeypatch):
    from app.api import routes
    ctx = routes._parse_ai_context('20 bông hoa hồng tổng dưới 450k', [])
    card = SimpleNamespace(name='Bó TEST', selected_variant_id=7, selected_variant_order_quantity=2,
                           variants=[{'id': 7, 'price': Decimal(210000)}])
    reply = routes._commercial_budget_reply(ctx, [card])
    assert '420.000 ₫' in reply and 'chưa gồm phí giao' in reply
    assert 'tổng tiền hoa' in routes._commercial_budget_reply(ctx, [])


@pytest.mark.parametrize('price_bound', [
    'tối đa là 450k', 'dưới mức 450k', 'không quá: 450k', 'thấp hơn 450k',
    'đừng quá 450k', '<= 450k', '<=450k',
])
def test_hard_total_cap_keeps_adjacent_price_qualifier(price_bound):
    from app.api import routes
    ctx = routes._parse_ai_context(f'Tổng {price_bound}, tôi cần 20 bông', [])
    assert ctx['budget_mode'] == 'max' and ctx['budget_max'] == Decimal(450000)
    assert ctx['budget_order_total']
    assert not routes._parse_ai_context('20 bông hoa hồng dưới 450k', [])['budget_order_total']


def test_holiday_change_is_limited_to_march_eighth(monkeypatch):
    from app.api import routes
    from app.config import settings

    monkeypatch.setattr(settings, 'app_env', 'commercial_live')
    monkeypatch.setattr(routes, '_business_today', lambda: date(2026, 12, 25))
    march = routes._parse_ai_context('Hoa dịp 8/3, giao ngày 9/3/2027', [])
    assert march['catalog_occasion'] == '8/3' and march['requested_date'] == date(2027, 3, 9)
    october = routes._parse_ai_context('Hoa dịp 20/10', [])
    assert october['catalog_occasion'] is None and october['requested_date'] == date(2026, 10, 20)


@pytest.mark.parametrize('mode', ['deterministic_fallback', 'semantic', 'hybrid'])
def test_assistant_uses_womens_day_catalog_tag_and_verified_order_budget(demo_db, monkeypatch, mode):
    from app.api import routes
    from app.commercial_runtime import EMBEDDING_NAMESPACE
    from app.config import settings
    from app.models import Product, ProductVariant
    from app.schemas import AIChatMessageIn, AISearchIn

    db = demo_db['db']
    monkeypatch.setattr(routes, '_business_today', lambda: date(2026, 12, 25))
    monkeypatch.setattr(settings, 'app_env', 'commercial_live')
    monkeypatch.setattr(settings, 'ai_hybrid_retrieval', mode == 'hybrid')
    monkeypatch.setattr(settings, 'ai_semantic_search_enabled', mode != 'deterministic_fallback')
    monkeypatch.setattr(settings, 'ai_embedding_min_cosine', .8)

    def bouquet(name, occasion, price, stock=3):
        product = Product(shop_id=demo_db['shop'].id, name=name, flower_type='Hoa hồng',
                          color='Hồng', occasion=occasion, base_price=price,
                          variants=[ProductVariant(name='Bó 10 bông', price=price, stock_quantity=stock)])
        db.add(product)
        db.flush()
        return product

    holiday = bouquet('Hồng tháng ba', 'Sinh nhật; 8/3', 295000)
    over = bouquet('Hồng tốt nghiệp cao giá', 'Tốt nghiệp', 275000)
    affordable = bouquet('Hồng tốt nghiệp vừa giá', 'Tốt nghiệp', 225000, stock=2)
    db.commit()
    provider = SimpleNamespace(model_name='gemini-embedding-2', version=EMBEDDING_NAMESPACE,
                               embed_text=lambda _: [1.0])
    monkeypatch.setattr(routes, 'configured_embedding_provider',
                        lambda: None if mode == 'deterministic_fallback' else provider)
    ranked = [(over.id, .99), (holiday.id, .97), (affordable.id, .92)]
    monkeypatch.setattr(routes, 'semantic_candidate_ids',
                        lambda *_: ranked[:2] if mode == 'hybrid' else ranked)
    customer = demo_db['users']['customer']

    def responses(message):
        return (routes.ai_chat(AIChatMessageIn(message=message), db),
                routes.ai_search(AISearchIn(message=message), customer, db))

    occasion = 'Tôi muốn hoa hồng màu hồng dịp 8/3 dưới 350k'
    for result in responses(occasion):
        assert [card.id for card in result.products] == [holiday.id]
        assert result.products[0].requested_delivery_date is None

    quantity = 'Tôi cần 20 bông hoa hồng màu hồng tặng tốt nghiệp, tổng dưới 450k'
    for result in responses(quantity):
        assert [card.id for card in result.products] == [affordable.id]
        assert result.products[0].selected_variant_order_quantity == 2
        assert '450.000 ₫ tiền hoa' in result.reply and 'chưa gồm phí giao' in result.reply

    affordable.variants[0].stock_quantity = 1
    db.commit()
    assert all(not result.products for result in responses(quantity))
