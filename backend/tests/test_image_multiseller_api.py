"""Real HTTP/PG eligibility preserves distinct offers for identical public pixels."""
import asyncio,json
from pathlib import Path
from datetime import timedelta
from decimal import Decimal
import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from app.api import routes
from app.auth import ACADEMIC_SESSION,create_token
from app.config import settings
from app.database import get_db
from app.models import User,Seller,Shop,Product,ProductVariant,DeliverySlot,ShopDeliveryClosure
from app.services import commercial_vision
from app.services.image_domain_service import classify_image_domain
from test_image_vector_store import image_pg,index
from test_image_family_metadata import prepare


@pytest.mark.parametrize('condition,expected,status',[
    ('both',[1,2],'EXACT_MATCH'),('out_of_stock',[1],'EXACT_MATCH'),
    ('all_out_of_stock',[],'NO_MATCH'),('shop_locked',[1],'EXACT_MATCH'),
    ('product_hidden',[1],'EXACT_MATCH'),('variant_inactive',[1],'EXACT_MATCH'),
    ('budget',[1],'EXACT_MATCH'),('area',[1],'EXACT_MATCH'),
    ('delivery_closed',[1],'EXACT_MATCH'),('wrong_species',[],'NO_MATCH'),
    ('wrong_color',[],'NO_MATCH'),('unknown_species',[],'AMBIGUOUS'),
    ('unknown_color',[],'AMBIGUOUS'),('ood',[],'OUT_OF_DOMAIN'),('unindexed',[],'NO_MATCH'),
])
def test_actual_api_same_model_offers_and_hard_eligibility(image_pg,monkeypatch,condition,expected,status):
    sessions,engine=image_pg;prepare(sessions,engine,'none')
    photo=json.loads((Path(__file__).with_name('fixtures')/'local_image_flower_vector.json').read_text(encoding='utf8'))
    assert classify_image_domain(photo['vector']).status=='IN_DOMAIN'
    query_photo=photo if condition!='ood' else json.loads((Path(__file__).with_name('fixtures')/'local_image_car_vector.json').read_text(encoding='utf8'))
    context=[]
    with sessions.begin() as db:
        db.add_all([User(id=3,full_name='Synthetic Customer',email='offers-customer@example.com',password_hash='unused',role='CUSTOMER'),
                    User(id=4,full_name='Second Seller',email='offers-seller@example.com',password_hash='unused',role='SELLER')]);db.flush()
        db.add(Seller(id=2,user_id=4,business_name='Second Seller'));db.flush()
        db.add(Shop(id=2,seller_id=2,name='Second Shop',status='ACTIVE',city='TP. Hồ Chí Minh'));db.flush()
        db.get(Shop,1).city='Hà Nội';db.get(Product,2).shop_id=2
        for pid in (1,2):
            db.get(Product,pid).name='Bó hoa thử nghiệm'
            variant=db.get(ProductVariant,pid);variant.sku='TEST-OFFER-'+str(pid)
            variant.price=100000 if pid==1 else 120000
            variant.stock_quantity=2 if pid==1 else 7
            index(db,pid,photo['vector'],sha=photo['sha256'])
        if condition=='unindexed':db.execute(text('DELETE FROM product_image_embeddings'))
        if condition=='out_of_stock':db.get(ProductVariant,2).stock_quantity=0
        if condition=='all_out_of_stock':
            for pid in (1,2):db.get(ProductVariant,pid).stock_quantity=0
        if condition=='shop_locked':db.get(Shop,2).status='SUSPENDED'
        if condition=='product_hidden':db.get(Product,2).status='HIDDEN'
        if condition=='variant_inactive':db.get(ProductVariant,2).is_active=False
        if condition=='unknown_species':db.get(Product,2).flower_type=None
        if condition=='unknown_color':db.get(Product,2).color='Chưa xác định'
        query={'budget':'Hoa hồng đỏ dưới 110000 đồng','area':'Hoa hồng đỏ ở Hà Nội',
               'wrong_species':'Chỉ hoa ly','wrong_color':'Hoa hồng màu vàng',
               'delivery_closed':'Hoa hồng giao ngày mai lúc 17h'}.get(condition)
        if query:context=[{'role':'user','content':query}]
        if condition=='delivery_closed':
            tomorrow=routes._business_today()+timedelta(days=1)
            parsed=routes._parse_ai_context('Tìm hoa tương tự ảnh này',context)
            assert parsed['requested_date']==tomorrow and parsed['requested_time_slot']=='17:00-18:00'
            for shop in (1,2):db.add(DeliverySlot(shop_id=shop,time_slot='17:00-18:00',capacity=5,is_active=True))
            db.add(ShopDeliveryClosure(shop_id=2,date=tomorrow))
        db.flush();token=create_token(db.get(User,3))
    monkeypatch.setattr(settings,'app_env','commercial_live')
    monkeypatch.setattr(settings,'ai_local_visual_search_enabled',True)
    monkeypatch.setattr(settings,'recovery_mode',False)
    if condition=='delivery_closed':monkeypatch.setattr(settings,'delivery_calendar_enabled',True)
    monkeypatch.setattr(commercial_vision,'analyze_customer_image',lambda *a,**k:pytest.fail('No paid provider'))
    app=FastAPI();app.include_router(routes.router,prefix='/api/v1')
    def session():
        with sessions() as db:yield db
    app.dependency_overrides[get_db]=session
    async def call():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app),base_url='http://isolated-test') as client:
            client.cookies.set(ACADEMIC_SESSION,token)
            return await client.post('/api/v1/ai/image-search',data={
                'local_embedding':json.dumps(query_photo['vector']),'local_model':json.dumps(routes._local_visual_descriptor()),
                'local_image_sha256':query_photo['sha256'],'conversation':json.dumps(context)})
    response=asyncio.run(call());assert response.status_code==200,response.text
    result=response.json()
    assert result['vision_status']==status,result
    assert result['image_domain_status']==('OUT_OF_DOMAIN' if condition=='ood' else 'IN_DOMAIN')
    assert result['image_match_status']==(None if condition=='ood' else status)
    assert [p['id'] for p in result['products']]==expected,result
    if not expected:assert not result.get('shops') and not result.get('suggestions') and result['intent']=='NO_MATCH'
    if condition=='both':
        offers=result['products']
        assert [p['shop_id'] for p in offers]==[1,2]
        assert [Decimal(p['min_price']) for p in offers]==[100000,120000]
        assert [p['stock_quantity'] for p in offers]==[2,7]
        assert [p['variants'][0]['id'] for p in offers]==[1,2]
    with sessions() as db:
        assert [db.get(ProductVariant,pid).sku for pid in (1,2)]==['TEST-OFFER-1','TEST-OFFER-2']
        assert db.scalar(text('SELECT count(*) FROM orders'))==0
        assert db.scalar(text('SELECT count(*) FROM wallet_transactions'))==0
