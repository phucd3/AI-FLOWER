from app.services.catalog_search import parse_query,matches,suggestions
import pytest
ROWS=[
 (1,'Bó hoa hồng đỏ','Bó tươi','Hoa hồng','Sinh nhật','Đỏ',1,'Vườn Hoa'),
 (2,'Bó hồng Sofia','Quà sinh nhật','Hoa hồng','Sinh nhật','Hồng',1,'Vườn Hoa'),
 (3,'Bó hồng Nhật Mix','Mix hoa thật','Hoa hồng, cẩm chướng','Sinh nhật','Hồng',1,'Vườn Hoa'),
 (4,'Bó hoa ly màu hồng','Hồng dịu','Hoa ly','Sinh nhật','Hồng',2,'Shop Ly'),
 (5,'Cúc hồng','Hồng đẹp','Hoa cúc','Sinh nhật','Hồng',2,'Shop Ly'),
 (6,'Bó thông Noel','Tặng người yêu hoa hồng','Cành thông','Noel','Hồng, đỏ',2,'Shop Ly'),
 (7,'Hoa lan','Lan tím','Lan hồ điệp','Khai trương','Tím',2,'Shop Ly'),
 (8,'Hoa tulip','Hoa đẹp','Tulip','Sinh nhật','Vàng',1,'Vườn Hoa')]
@pytest.mark.parametrize('query,expected',[
 ('hoa hồng',{1,2,3}),('hoa hong',{1,2,3}),('hồng',{1,2,3}),
 ('màu hồng',{2,3,4,5,6}),('hoa ly',{4}),('hoa lan',{7}),('hoa tulip',{8}),('hoa mix',{3}),
 ('hoa hồng đỏ',{1}),('hoa h',{1,2,3,4,5,6,7,8})])
def test_species_and_color_are_different_intents(query,expected):
 terms,_,_=parse_query(query)
 found={r[0] for r in ROWS if matches(terms,r[1:],flower=r[3],color=r[5])}
 # Incomplete h is a lexical prefix, not a full species claim.
 if query=='hoa h':assert {1,2,3,4,5}<=found
 else:assert found==expected
 result=suggestions(ROWS,query,12)['items']
 assert {row['product_id'] for row in result if row['type']=='product'}==found
 assert not any(row['type']=='color' for row in result)
 if query in ('hoa hồng','hoa hong','hồng'):
  assert all(row['label']=='Hoa hồng' for row in result if row['type']=='flower')

def test_budget_does_not_destroy_the_flower_phrase():
 assert parse_query('tìm hoa hồng từ 300k đến 500k')==(['hoa hong'],300000,500000)
 assert parse_query('màu hồng dưới 500k')==(['mau hong'],None,500000)
 assert not matches(['hoa hong'],('Hoa ly màu hồng','Hoa hồng là lời quảng cáo','Lily','Hồng'),flower='Lily',color='Hồng')


def test_ai_type_uses_same_canonical_species_without_description_false_positive(monkeypatch):
 from app.api import routes
 from app.config import settings
 from types import SimpleNamespace
 monkeypatch.setattr(settings,'app_env','commercial_live')
 rose=SimpleNamespace(occasion=None,name='Bó hồng Sofia',flower_type='Hoa hồng',color='Hồng',description='Không sử dụng hoa cúc')
 assert not routes._matches_ai_flower_type(rose,'khong su dung hoa cuc','Cúc')
 lily=SimpleNamespace(occasion=None,name='Bó ly hồng',flower_type='Lily hồng',color='Hồng',description='Hoa đẹp')
 assert routes._matches_ai_flower_type(lily,'hoa dep','Ly')
 assert not routes._matches_ai_flower_type(lily,'hoa dep','Hoa hồng')
 mix=SimpleNamespace(occasion=None,name='Bó hỗn hợp',flower_type='Hoa ly, Hoa hồng',color='Hồng',description='Hai loài')
 assert routes._matches_ai_flower_type(mix,'hai loai','Hoa hồng')
 assert not routes._primary_catalog_flower(mix,'Hoa hồng')
 assert routes._primary_catalog_flower(mix,'Ly')
 for separator in (';', '/', '+', '&'):
  mix.flower_type='Hoa ly '+separator+' Hoa hồng'
  assert not routes._primary_catalog_flower(mix,'Hoa hồng')
  assert routes._primary_catalog_flower(mix,'Ly')


def test_component_taxonomy_and_explicit_budget():
 from app.services.catalog_search import flower_species
 assert flower_species('Ly hồng')=={'hoa ly'}
 assert flower_species('Hoa ly, màu hồng')=={'hoa ly'}
 assert flower_species('Màu hồng')==set()
 assert flower_species('Hoa ly, hồng')=={'hoa ly','hoa hong'}
 assert flower_species('Lily hồng, hoa hồng kem')=={'hoa ly','hoa hong'}
 assert parse_query('hoa hồng ngân sách 500k')==(['hoa hong'],None,500000)
 assert parse_query('hoa tulip khoảng 1 triệu')==(['hoa tulip'],None,1000000)


def test_text_and_palette_search_do_not_classify_every_catalog_row(monkeypatch):
 from app.services import catalog_search
 def unexpected(*args,**kwargs):raise AssertionError('No taxonomy pass for ordinary text or palette')
 monkeypatch.setattr(catalog_search,'product_species',unexpected)
 for terms in (['do','quyen'], ['mau hong'], []):
  assert matches(terms,('Mẫu Đỗ Quyên TEST','','Hoa ly','','Hồng','Shop'),flower='Hoa ly',color='Hồng')
 assert not matches(['trang','tri'],('Mẫu Đỗ Quyên TEST','','Hoa ly','','Hồng','Shop'),flower='Hoa ly',color='Hồng')
