"""Identical pixels never authorize contradictory catalog declarations."""
import pytest
from sqlalchemy import text
from app.models import Category, Product, ProductVariant, User, Seller, Shop
from app.services import image_vector_store as store
from app.services.image_match_policy import image_family_metadata_conflict
from test_image_vector_store import image_pg, migrate, index, unit


@pytest.mark.parametrize('left,right,reason', [
    ({'flower_type':'Hoa hồng'}, {'flower_type':'Hoa ly'}, 'composition'),
    ({'flower_type':'Hoa hồng'}, {'flower_type':'Hoa hồng, baby'}, 'composition'),
    ({'color':'Đỏ'}, {'color':'Hồng nhạt'}, 'color'),
    ({'color':'pink pastel'}, {'color':'Blue'}, 'color'),
    ({'color':'Đỏ'}, {'color':'Green'}, 'color'),
    ({'color':'Đỏ'}, {'color':'Xanh'}, 'color'),
    ({'category':'Hoa bó'}, {'category':'Giỏ hoa'}, 'arrangement'),
    ({'material_type':'FRESH'}, {'material_type':'ARTIFICIAL'}, 'material'),
])
def test_same_image_explicit_contradictions_are_not_compatible(left, right, reason):
    assert image_family_metadata_conflict([left,right]) == 'conflicting_declared_' + ('flower_composition' if reason=='composition' else reason)


@pytest.mark.parametrize('rows', [
    [{'flower_type':'Rose','color':'red'},{'flower_type':'Hoa hồng','color':'Đỏ'}],
    [{'color':'Xanh'},{'color':'blue'}],
    [{'color':'Xanh'},{'color':'green'}],
    [{'category':'Bó hoa'},{'category':'Bouquet'}],
    [{},{'flower_type':'Hoa hồng','color':'Đỏ'}],
])
def test_aliases_and_unknown_attributes_do_not_invent_contradictions(rows):
    assert image_family_metadata_conflict(rows) is None


@pytest.mark.parametrize('rows', [[], None, ['red'], [{'color':1}]])
def test_invalid_family_metadata_fails_closed(rows):
    with pytest.raises(ValueError): image_family_metadata_conflict(rows)


def prepare(sessions, engine, difference):
    migrate(engine)
    with sessions.begin() as db:
        db.add_all([Category(id=1,name='Bó hoa'), Category(id=2,name='Giỏ hoa')])
        for pid in (1,2):
            p=db.get(Product,pid);p.flower_type='Hoa hồng';p.color='Đỏ';p.category_id=1;p.material_type='FRESH'
        if difference=='species': db.get(Product,2).flower_type='Hoa ly'
        if difference=='color': db.get(Product,2).color='Xanh'
        if difference=='shape': db.get(Product,2).category_id=2
        if difference=='material': db.get(Product,2).material_type='ARTIFICIAL'
        db.flush()
        index(db,1,unit(),sha='1'*64);index(db,2,unit(),sha='1'*64)


@pytest.mark.parametrize('difference',['species','color','shape','material'])
def test_postgres_exact_family_conflict_blocks_even_filtered_or_limited_member(image_pg,difference):
    sessions,engine=image_pg;prepare(sessions,engine,difference)
    with sessions() as db:
        # Neither eligibility filtering nor a small response limit may hide the
        # conflicting active declaration from a shared public image family.
        for ids in ([1],[1,2]):
            result=store.match_image_candidates(db,unit(),ids,image_sha256='1'*64,limit=1)
            assert result.status=='AMBIGUOUS' and not result.matches
            assert result.reason.startswith('conflicting_declared_')
        assert db.scalar(text('SELECT count(*) FROM orders'))==0
        assert db.scalar(text('SELECT count(*) FROM wallet_transactions'))==0


def test_postgres_compatible_shops_accept_but_updated_metadata_is_checked_without_reindex(image_pg):
    sessions,engine=image_pg;prepare(sessions,engine,'none')
    with sessions.begin() as db:
        db.add(User(id=4,full_name='Second TEST Seller',email='same-model-seller@example.com',password_hash='unused',role='SELLER'))
        db.flush();db.add(Seller(id=2,user_id=4,business_name='Second TEST Seller'));db.flush()
        db.add(Shop(id=2,seller_id=2,name='Second TEST Shop',status='ACTIVE'));db.flush()
        db.get(Product,2).shop_id=2;db.get(ProductVariant,2).price=120000;db.get(ProductVariant,2).stock_quantity=7;db.flush()
        result=store.match_image_candidates(db,unit(),[1,2],image_sha256='1'*64)
        assert result.status=='EXACT_MATCH' and [pid for pid,_ in result.matches]==[1,2]
        assert db.get(Product,1).shop_id!=db.get(Product,2).shop_id
        assert db.get(ProductVariant,1).price==100000 and db.get(ProductVariant,2).price==120000
        assert db.get(ProductVariant,1).stock_quantity==2 and db.get(ProductVariant,2).stock_quantity==7
        db.get(Product,2).color='Blue';db.flush()
        result=store.match_image_candidates(db,unit(),[1])
        assert result.status=='AMBIGUOUS' and not result.matches
        db.get(Product,2).status='HIDDEN';db.flush()
        assert store.match_image_candidates(db,unit(),[1]).matches==((1,1.),)


def test_postgres_family_conflict_cannot_hide_past_twenty_member_ranking_cap(image_pg):
    sessions,engine=image_pg;prepare(sessions,engine,'none')
    with sessions.begin() as db:
        for pid in range(5,25):
            db.add(Product(id=pid,shop_id=1,name=f'Synthetic duplicate {pid}',base_price=100000,
                image_url='/media/'+str(pid).zfill(32)+'.jpg',flower_type='Hoa hồng',color='Đỏ'))
            db.flush();db.add(ProductVariant(id=pid,product_id=pid,name='Test',price=100000,stock_quantity=2));db.flush()
            index(db,pid,unit(),sha='1'*64)
        db.get(Product,24).flower_type='Hoa ly';db.flush()
        result=store.match_image_candidates(db,unit(),[1,2,*range(5,25)])
        assert result.status=='AMBIGUOUS' and not result.matches


def test_postgres_runtime_read_only_family_guard_reads_current_categories(image_pg):
    sessions,engine=image_pg;prepare(sessions,engine,'shape')
    with engine.begin() as db:
        db.execute(text('GRANT SELECT ON products,product_variants,shops,categories TO flower_commercial_api'))
    with sessions() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        result=store.match_image_candidates(db,unit(),[1])
        assert result.status=='AMBIGUOUS' and not result.matches
        assert db.scalar(text("SELECT has_table_privilege(current_user,'product_image_embeddings','SELECT')"))
        assert not db.scalar(text("SELECT has_table_privilege(current_user,'product_image_embeddings','INSERT')"))


def test_actual_api_exact_family_contradiction_returns_no_cards_or_catalog_fallback(image_pg,monkeypatch):
    import asyncio,json
    from pathlib import Path
    import httpx2
    from fastapi import FastAPI
    from app.api import routes
    from app.auth import ACADEMIC_SESSION,create_token
    from app.config import settings
    from app.database import get_db
    from app.models import User
    from app.services import commercial_vision
    from app.services.image_domain_service import classify_image_domain
    sessions,engine=image_pg;prepare(sessions,engine,'species')
    photo=json.loads((Path(__file__).with_name('fixtures')/'local_image_flower_vector.json').read_text(encoding='utf8'))
    assert classify_image_domain(photo['vector']).status=='IN_DOMAIN'
    with sessions.begin() as db:
        db.add(User(id=3,full_name='Synthetic Customer',email='metadata-customer@example.com',password_hash='unused',role='CUSTOMER'))
        for pid in (1,2):index(db,pid,photo['vector'],sha=photo['sha256'])
        db.flush();token=create_token(db.get(User,3))
    monkeypatch.setattr(settings,'app_env','commercial_live')
    monkeypatch.setattr(settings,'ai_local_visual_search_enabled',True)
    monkeypatch.setattr(settings,'recovery_mode',False)
    monkeypatch.setattr(commercial_vision,'analyze_customer_image',lambda *a,**k:pytest.fail('No provider for local search'))
    app=FastAPI();app.include_router(routes.router,prefix='/api/v1')
    def session():
        with sessions() as db:yield db
    app.dependency_overrides[get_db]=session
    async def request():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app),base_url='http://isolated-test') as client:
            client.cookies.set(ACADEMIC_SESSION,token)
            return await client.post('/api/v1/ai/image-search',data={
                'local_embedding':json.dumps(photo['vector']),'local_model':json.dumps(routes._local_visual_descriptor()),
                'local_image_sha256':photo['sha256'],'conversation':'[]'})
    response=asyncio.run(request());assert response.status_code==200,response.text
    result=response.json()
    assert result['vision_status']=='AMBIGUOUS' and result['vision_reason']=='conflicting_declared_flower_composition'
    assert result['products']==[] and result['intent']=='NO_MATCH'

def test_postgres_owner_confirmed_same_model_metadata_repair_preserves_two_offers(image_pg):
    # Owner confirmed the same Lily Mix model is intentionally sold by two Shops.
    # These are disposable TEST IDs, not production IDs or a runtime exception.
    sessions,engine=image_pg;prepare(sessions,engine,'none')
    correct={'flower_type':'Lily kép hồng, hoa hồng kem, cẩm chướng hồng và hoa phụ',
             'color':'Hồng pastel, kem, trắng'}
    with sessions.begin() as db:
        db.add(User(id=4,full_name='Model TEST Seller',email='model-seller@example.com',password_hash='unused',role='SELLER'))
        db.flush();db.add(Seller(id=2,user_id=4,business_name='Model TEST Seller'));db.flush()
        db.add(Shop(id=2,seller_id=2,name='Model TEST Shop',status='ACTIVE'));db.flush()
        first,second=db.get(Product,1),db.get(Product,2)
        second.shop_id=2
        first.flower_type=correct['flower_type'];first.color=correct['color']
        second.flower_type='Hoa Ly';second.color='Xanh'
        first.material_type=second.material_type=None
        db.get(ProductVariant,2).price=120000;db.get(ProductVariant,2).stock_quantity=7;db.flush()
        before=store.match_image_candidates(db,unit(),[1,2],image_sha256='1'*64)
        assert before.status=='AMBIGUOUS' and not before.matches
        # Apply only the confirmed descriptive fields, never merge offers or
        # copy commercial facts from the other Shop. No material inference.
        for field,value in correct.items():setattr(second,field,value)
        db.flush()
        after=store.match_image_candidates(db,unit(),[1,2],image_sha256='1'*64)
        assert after.status=='EXACT_MATCH' and [pid for pid,_ in after.matches]==[1,2]
        assert first.shop_id==1 and second.shop_id==2
        assert first.material_type is None and second.material_type is None
        assert [(v.id,v.product_id,int(v.price),v.stock_quantity) for v in
                (db.get(ProductVariant,1),db.get(ProductVariant,2))]==[(1,1,100000,2),(2,2,120000,7)]
        assert db.scalar(text('SELECT count(*) FROM orders'))==0
        assert db.scalar(text('SELECT count(*) FROM wallet_transactions'))==0


@pytest.mark.parametrize('row',[{}, {'flower_type':'Hoa hồng'}, {'color':'Đỏ'},
    {'flower_type':'Chưa xác định','color':'Đỏ'}, {'flower_type':'Hoa hồng','color':'Chưa xác định'}])
def test_unknown_species_or_color_cannot_authorize_same_photo(row):
    from app.services.image_match_policy import image_family_metadata_reason
    assert image_family_metadata_reason([row])=='insufficient_declared_flower_or_color'
