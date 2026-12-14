"""R01 shared taxonomy contracts; synthetic catalogue, no provider/database."""
import pytest
from app.services.catalog_search import (FLOWER_LABELS, matches, matches_constraints,
    parse_query, product_taxonomy, query_intent, suggestions)


CATALOG = [
    (1, 'Bó hoa hồng đỏ', 'Hoa thật', 'Hoa hồng', 'Sinh nhật', 'Đỏ', 1, 'Vườn TEST'),
    (2, 'Bó hoa ly màu hồng', 'Quà tặng như hoa hồng', 'Hoa ly', 'Sinh nhật', 'Hồng', 1, 'Vườn TEST'),
    (3, 'Bó mix hoa hồng và baby', 'Hai thành phần', 'Hoa hồng, Hoa baby', 'Sinh nhật', 'Hồng', 1, 'Vườn TEST'),
    (4, 'Bó mix hoa ly và baby', 'Không phải hoa hồng', 'Hoa ly, Hoa baby', 'Sinh nhật', 'Hồng', 1, 'Vườn TEST'),
    (5, 'Mẫu hồng', 'Thành phần chưa đủ', 'Hoa hồng, hoa chưa rõ', 'Sinh nhật', 'Hồng', 1, 'Vườn TEST'),
]


def product_ids(query):
    terms, _, _ = parse_query(query)
    return {row[0] for row in CATALOG if matches(terms, row[1:], flower=row[3], color=row[5])}


@pytest.mark.parametrize('query', ['chỉ hoa hồng, không mix', 'CHI HOA HONG KHONG MIX',
                                  'only roses no mix', 'hoa hồng thuần', 'hoa hồng thôi'])
def test_explicit_pure_species_requires_complete_single_constituent(query):
    assert product_ids(query) == {1}
    assert {item['product_id'] for item in suggestions(CATALOG, query, 12)['items']
            if item['type'] == 'product'} == {1}


@pytest.mark.parametrize('query', ['hoa hồng', 'HOA HONG', 'hoa hog', 'hoa hnog', 'rose', 'roses'])
def test_species_not_marketing_palette_and_bounded_typo(query):
    assert product_ids(query) == {1, 3, 5}


@pytest.mark.parametrize('query', ['hoa ly hồng', 'hoa ly màu hồng', 'pink lilies'])
def test_lily_and_pink_are_species_and_color(query):
    assert product_ids(query) == {2, 4}


def test_negative_species_is_a_constraint_not_required_text():
    assert product_ids('hoa hồng không baby') == {1, 5}
    assert product_ids('hoa hồng không hoa ly') == {1, 3, 5}


def test_shared_constraint_helper_ignores_only_ordinary_relevance_words():
    intent = query_intent('tìm chỉ hoa hồng không mix dưới 500k')
    assert intent['required_species'] == ['hoa hong']
    assert intent['pure_species'] is True and intent['max_vnd'] == 500000
    assert FLOWER_LABELS[intent['required_species'][0]] == 'Hoa hồng'
    for row in CATALOG:
        assert matches_constraints(intent, row[1:], flower=row[3], color=row[5]) == (row[0] == 1)


def test_components_are_structured_and_unknown_is_retained():
    taxonomy = product_taxonomy('Bó mix', 'Hoa hồng và hoa ly', 'Hồng, trắng', 'Sinh nhật')
    assert taxonomy['species'] == ['hoa hong', 'hoa ly']
    assert taxonomy['mixed'] and taxonomy['colors'] == ['hong', 'trang']
    assert taxonomy['occasion'] == 'sinh nhat'
    unknown = product_taxonomy('Bó hoa hồng', 'Hoa hồng, hoa chưa rõ')
    assert unknown['unclassified_components'] == ['hoa chưa rõ']


def test_typo_repair_does_not_rewrite_exact_hong_to_pine_or_ordinary_prose():
    assert parse_query('hồng')[0] == ['hoa hong']
    assert parse_query('thông')[0] == ['canh thong']
    assert not product_ids('cửa hàng không có trong dữ liệu')


def test_missing_composition_may_match_species_but_cannot_prove_no_mix():
    from app.services.catalog_search import matches,parse_query
    fields=('Bó hồng TEST','','','','')
    assert matches(parse_query('hoa hồng')[0],fields,flower='',color='Đỏ')
    assert not matches(parse_query('chỉ hoa hồng không mix')[0],fields,flower='',color='Đỏ')
