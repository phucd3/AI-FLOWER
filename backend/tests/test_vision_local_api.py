import asyncio
from datetime import timedelta
import json
from pathlib import Path

from fastapi import FastAPI
import httpx2
import pytest
from sqlalchemy import event

from app.api import routes
from app.auth import ACADEMIC_SESSION, create_token
from app.config import settings
from app.database import get_db
from app.models import AvailabilityCalendar, InventoryBatch, Product, ProductVariant, ShopDeliveryClosure
from app.services import commercial_vision, image_vector_store
from app.services.image_match_policy import ImageMatchDecision
from test_full_demo_acceptance import demo_db


@pytest.fixture
def local_api(demo_db,monkeypatch):
    monkeypatch.setattr(settings,'app_env','commercial_live')
    monkeypatch.setattr(settings,'ai_local_visual_search_enabled',True)
    monkeypatch.setattr(settings,'commercial_vision_customer_uploads_enabled',True)
    monkeypatch.setattr(settings,'recovery_mode',False)
    monkeypatch.setattr(commercial_vision,'analyze_customer_image',lambda *a,**k:pytest.fail('Local image must not reach external provider'))
    monkeypatch.setattr(routes,'analyze_flower_palette',lambda *a:pytest.fail('Local embeddings must not be mislabeled color/species'))
    app=FastAPI();app.include_router(routes.router,prefix='/api/v1')
    db=demo_db['db']
    def session():yield db
    app.dependency_overrides[get_db]=session
    flower_vector=json.loads((Path(__file__).with_name('fixtures')/'local_image_flower_vector.json').read_text(encoding='utf8'))['vector']
    async def post(user=None,vector=None,descriptor=None,history=None):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app),base_url='http://fixture') as client:
            if user is not None:client.cookies.set(ACADEMIC_SESSION,create_token(user))
            return await client.post('/api/v1/ai/image-search',data={
                'local_embedding':json.dumps(vector if vector is not None else flower_vector),
                'local_model':json.dumps(descriptor if descriptor is not None else routes._local_visual_descriptor()),
                'conversation':json.dumps(history or [])})
    return demo_db,post,app


def test_local_request_without_file_requires_active_customer_and_flag(local_api,monkeypatch):
    data,post,_=local_api
    assert asyncio.run(post()).status_code==401
    for role in ('seller','driver','admin'):
        assert asyncio.run(post(data['users'][role])).status_code==403
    monkeypatch.setattr(settings,'ai_local_visual_search_enabled',False)
    assert asyncio.run(post(data['users']['customer'])).status_code==503


@pytest.mark.parametrize('vector',[[0.0]*768,[1.0]*768,[1.0]*767,[True]+[0.0]*767,
                                   [float('nan')]+[0.0]*767,[float('inf')]+[0.0]*767,[10**400]+[0.0]*767])
def test_local_invalid_vectors_never_query_index(local_api,monkeypatch,vector):
    data,post,_=local_api
    monkeypatch.setattr(image_vector_store,'match_image_candidates',lambda *a,**k:pytest.fail('Invalid vector reached index'))
    assert asyncio.run(post(data['users']['customer'],vector=vector)).status_code==422


def test_local_descriptor_is_pinned_and_capabilities_expose_no_secrets(local_api,monkeypatch):
    data,post,app=local_api
    descriptor=routes._local_visual_descriptor();descriptor['weights_sha256']='0'*64
    assert asyncio.run(post(data['users']['customer'],descriptor=descriptor)).status_code==422
    async def get():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app),base_url='http://fixture') as client:
            return await client.get('/api/v1/ai/capabilities')
    response=asyncio.run(get())
    assert response.status_code==200
    info=response.json()['local_visual_search']
    assert info['enabled'] is True and info['weights_bytes']==63267466
    assert info['descriptor']==routes._local_visual_descriptor() and info['dimensions']==768
    assert info['image_sent_to_provider'] is False and info['species_recognition'] is False
    assert 'api_key' not in response.text and 'customer_id' not in response.text


def test_local_ranker_receives_only_current_eligible_catalog_and_scores_are_not_confidence(local_api,monkeypatch):
    data,post,_=local_api;db=data['db'];today=routes._business_today()
    rose=db.get(Product,1);rose.flower_type='Hoa hồng';rose.color='Hồng'
    unavailable=Product(id=2,shop_id=1,name='Expired flowers',flower_type='Hoa hồng',color='Hồng',base_price=150000,status='ACTIVE')
    variant=ProductVariant(id=2,product=unavailable,name='Bouquet',price=150000,stock_quantity=100,is_active=True)
    db.add_all([unavailable,variant,InventoryBatch(variant=variant,batch_code='expired',expires_at=today-timedelta(days=1),
                  quantity=100,available_quantity=100,status='ACTIVE')]);db.commit()
    seen=[]
    def rank(db,vector,eligible_ids,**descriptor):
        seen.append((eligible_ids,descriptor));return ImageMatchDecision('HIGH_CONFIDENCE_SIMILAR',((1,1.0000001),(2,.99)),'test_scope')
    monkeypatch.setattr(image_vector_store,'match_image_candidates',rank)
    response=asyncio.run(post(data['users']['customer']))
    assert response.status_code==200
    body=response.json()
    assert seen[0][0]==[1] and [p['id'] for p in body['products']]==[1]
    assert body['products'][0]['relevance_score']==1.0
    assert body['retrieval_mode']=='local_image_similarity' and body['visual_similarity'] is True
    assert body['vision_status']=='HIGH_CONFIDENCE_SIMILAR' and body['vision_attributes'] is None
    assert 'chưa xác nhận' in body['reply']
    assert not asyncio.run(post(data['users']['customer'],history=[{'role':'user','content':'Dưới 100k'}])).json()['products']
    assert not asyncio.run(post(data['users']['customer'],history=[{'role':'user','content':'Tulip hồng'}])).json()['products']


def test_local_bulk_availability_has_bounded_queries_with_many_products(local_api,monkeypatch):
    data,post,_=local_api;db=data['db']
    for index in range(2,32):
        product=Product(id=index,shop_id=1,name=f'Fixture {index}',flower_type='Hoa hồng',color='Hồng',base_price=200000,status='ACTIVE')
        db.add(ProductVariant(id=index,product=product,name='Bouquet',price=200000,stock_quantity=10,is_active=True))
    db.commit()
    monkeypatch.setattr(image_vector_store,'match_image_candidates',lambda db,vector,eligible_ids,**kwargs:
                        ImageMatchDecision('HIGH_CONFIDENCE_SIMILAR',tuple((id_,.98) for id_ in eligible_ids[:6]),'test_scope'))
    queries=[]
    def observe(*args):queries.append(args[2])
    event.listen(db.get_bind(),'before_cursor_execute',observe)
    try:response=asyncio.run(post(data['users']['customer']))
    finally:event.remove(db.get_bind(),'before_cursor_execute',observe)
    assert response.status_code==200 and len(response.json()['products'])==6
    assert len(queries)<=8


def test_local_date_calendar_and_shop_closure_remain_authoritative(local_api,monkeypatch):
    data,post,_=local_api;db=data['db'];tomorrow=routes._business_today()+timedelta(days=1)
    db.add(AvailabilityCalendar(variant_id=1,available_date=tomorrow,capacity=10,reserved_quantity=0,is_closed=False))
    db.commit()
    monkeypatch.setattr(image_vector_store,'match_image_candidates',lambda db,vector,eligible_ids,**kwargs:
                        ImageMatchDecision('HIGH_CONFIDENCE_SIMILAR',tuple((id_,.98) for id_ in eligible_ids[:6]),'test_scope'))
    history=[{'role':'user','content':'Giao ngày mai lúc 10h'}]
    response=asyncio.run(post(data['users']['customer'],history=history))
    assert response.status_code==200 and len(response.json()['products'])==1
    db.add(ShopDeliveryClosure(shop_id=1,date=tomorrow));db.commit()
    monkeypatch.setattr(settings,'delivery_calendar_enabled',True)
    response=asyncio.run(post(data['users']['customer'],history=history))
    assert response.status_code==200 and response.json()['products']==[]


@pytest.mark.parametrize('status,matches',[('EXACT_MATCH',((1,1.),)),
    ('HIGH_CONFIDENCE_SIMILAR',((1,.98),)),('NO_MATCH',()),('AMBIGUOUS',())])
def test_visual_decision_is_not_overwritten_by_quantity_decision(local_api,monkeypatch,status,matches):
    data,post,_=local_api
    monkeypatch.setattr(image_vector_store,'match_image_candidates',lambda *a,**k:
        ImageMatchDecision(status,matches,'targeted_regression'))
    response=asyncio.run(post(data['users']['customer']))
    assert response.status_code==200
    assert response.json()['vision_status']==status
    assert [p['id'] for p in response.json()['products']]==[p[0] for p in matches]
    assert response.json()['vision_attributes'] is None
