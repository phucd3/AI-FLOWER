"""New community paths execute as the real API SQL role, never fixture owner."""
import os,json,time,threading
from pathlib import Path
import pytest
from fastapi import Request
from sqlalchemy import text
from app.auth import current_user
from app.database import get_db
from app.models import User,Seller,Shop,Voucher
from test_marketplace_community import community
from test_external_refund_postgres import funded_checkout
from test_external_finance import carrier_finance
from test_external_claims import claims
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog


@pytest.fixture
def runtime_community(community):
    target,vid=community;client,sessions,_,actor,_=target
    original=client.app.dependency_overrides[get_db];trace=[]
    # funded_checkout recreates this table after the parent SELECT-ALL grant.
    # Restore only the canonical read prerequisite needed by existing funding
    # policy lookup; this scope neither grants nor exercises approval writers.
    with sessions.begin() as db:
        db.execute(text('GRANT SELECT ON commercial_voucher_funding_approvals TO flower_commercial_api'))
    with sessions() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        assert db.scalar(text("SELECT has_table_privilege(current_user,'commercial_voucher_funding_approvals','SELECT')"))
        assert not db.scalar(text("SELECT has_table_privilege(current_user,'commercial_voucher_funding_approvals','UPDATE')"))
        assert not db.scalar(text("SELECT has_table_privilege(current_user,'commercial_voucher_funding_approvals','DELETE')"))

    def runtime(request:Request):
        with sessions() as db:
            if request.url.path.startswith('/api/v1/marketplace/'):
                db.execute(text('SET LOCAL ROLE flower_commercial_api'))
                role=db.scalar(text('SELECT current_user'))
                assert role=='flower_commercial_api'
                trace.append({'path':request.url.path,'role':role,'method':request.method})
            yield db
    client.app.dependency_overrides[get_db]=runtime
    try:yield target,vid,trace
    finally:client.app.dependency_overrides[get_db]=original


def test_actual_runtime_role_publication_follow_save_and_inventory(runtime_community):
    target,vid,trace=runtime_community;client,sessions,_,actor,_=target
    actor[0]=3
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True}).status_code==200
    actor[0]=2
    assert client.put('/api/v1/marketplace/shops/1/follow').status_code==200
    assert client.get('/api/v1/marketplace/shops/1/follow').json()['following'] is True
    assert len(client.get('/api/v1/marketplace/following').json()['items'])==1
    assert client.get('/api/v1/marketplace/vouchers').json()['items'][0]['status']=='AVAILABLE_TO_SAVE'
    assert client.put(f'/api/v1/marketplace/vouchers/{vid}/save').status_code==200
    assert client.get('/api/v1/marketplace/vouchers?saved=true').json()['items'][0]['saved'] is True
    assert client.delete('/api/v1/marketplace/shops/1/follow').status_code==200
    assert len(trace)==8 and all(t['role']=='flower_commercial_api' for t in trace)
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM marketplace_customer_vouchers'))==1
        assert db.scalar(text('SELECT count(*) FROM voucher_redemptions'))==0


def test_actual_runtime_role_rbac_cross_owner_and_immutable_policy(runtime_community):
    target,vid,trace=runtime_community;client,sessions,_,actor,_=target
    with sessions.begin() as db:
        db.add(User(id=4,full_name='Other TEST Seller',email='other-publisher@example.com',password_hash='unused',role='SELLER'))
        db.flush();db.add(Seller(id=2,user_id=4,business_name='Other TEST Seller'));db.flush();db.get(Shop,2).seller_id=2
    actor[0]=4
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True}).status_code==404
    actor[0]=2
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True}).status_code==403
    actor[0]=1
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True}).status_code==200
    actor[0]=3
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':False}).status_code==409
    assert client.put('/api/v1/marketplace/shops/1/follow').status_code==403
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM marketplace_shop_follows'))==0
        assert db.scalar(text('SELECT published_by FROM marketplace_voucher_publications'))==1
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        with pytest.raises(Exception,match='permission denied'):
            db.execute(text('UPDATE marketplace_voucher_publications SET followers_only=false'));db.commit()
        db.rollback()
    assert len(trace)==5 and all(t['role']=='flower_commercial_api' for t in trace)


@pytest.mark.skipif(os.getenv('FLOWER_COMMUNITY_PUBLICATION_BROWSER')!='1',reason='Requires actual publication browser/HTTP bridge')
def test_actual_admin_seller_publication_browser(runtime_community):
    import uvicorn
    from app.main import storefront_mode
    target,vid,trace=runtime_community;client,sessions,_,actor,_=target
    # The legacy Seller list intentionally shows Seller-created or platform
    # vouchers, not Admin-created Shop vouchers. Create a genuine own voucher
    # through the existing API instead of rewriting ownership for this test.
    actor[0]=3
    created=client.post('/vouchers',json=dict(code='TEST-SELLER-PUBLISH',name='Own Seller TEST offer',
        scope='SHOP',shop_id=1,discount_type='FIXED',discount_value=10000,min_subtotal=0,
        per_customer_limit=1,usage_limit=10,is_active=True))
    assert created.status_code==201,created.text
    seller_vid=created.json()['id']
    with sessions() as db:assert db.get(Voucher,seller_vid).seller_id==1
    original=client.app.dependency_overrides[current_user]
    # Synthetic identities only, inside the admitted network-none TEST fixture.
    def browser_principal(request:Request):
        identity=int(request.headers.get('x-community-test-actor','1'))
        assert identity in {1,3,4}
        with sessions() as db:return db.get(User,identity)
    client.app.dependency_overrides[current_user]=browser_principal
    with sessions.begin() as db:
        for identity in (1,3):db.get(User,identity).email=f'publisher-{identity}@example.com'
        db.add(User(id=4,full_name='Other TEST Seller',email='other-publisher@example.com',password_hash='unused',role='SELLER'))
        db.flush();db.add(Seller(id=2,user_id=4,business_name='Other TEST Seller'));db.flush();db.get(Shop,2).seller_id=2
    client.app.get('/storefront-mode')(storefront_mode)
    evidence=Path('/evidence');meta={'voucher_id':vid,'code':'TEST-M2-FUND','seller_voucher_id':seller_vid,'seller_code':'TEST-SELLER-PUBLISH'}
    server=uvicorn.Server(uvicorn.Config(client.app,host='127.0.0.1',port=8188,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    try:
        deadline=time.monotonic()+15
        while not server.started:assert time.monotonic()<deadline;time.sleep(.05)
        (evidence/'browser-ready.json').write_text(json.dumps(meta),encoding='utf8')
        deadline=time.monotonic()+180
        while not (evidence/'browser-result.json').exists():assert time.monotonic()<deadline;time.sleep(.1)
        assert json.loads((evidence/'browser-result.json').read_text())['exit_code']==0
        with sessions() as db:
            assert db.scalar(text('SELECT count(*) FROM marketplace_voucher_publications'))==2
            assert db.scalar(text('SELECT published_by FROM marketplace_voucher_publications WHERE voucher_id=:id'),dict(id=vid))==1
            assert db.scalar(text('SELECT published_by FROM marketplace_voucher_publications WHERE voucher_id=:id'),dict(id=seller_vid))==3
            assert db.scalar(text('SELECT count(*) FROM voucher_redemptions'))==0
            assert db.scalar(text('SELECT count(*) FROM orders'))==0
        assert len(trace)==3 and all(t['role']=='flower_commercial_api' for t in trace)
        (evidence/'runtime-role-trace.json').write_text(json.dumps(trace,indent=2)+'\n',encoding='utf8')
    finally:
        server.should_exit=True;thread.join(5);client.app.dependency_overrides[current_user]=original


@pytest.mark.parametrize('grant,revoke',[
    ('GRANT UPDATE(followers_only) ON marketplace_voucher_publications TO flower_commercial_api',
     'REVOKE UPDATE(followers_only) ON marketplace_voucher_publications FROM flower_commercial_api'),
    ('GRANT SELECT(customer_id) ON marketplace_shop_follows TO PUBLIC',
     'REVOKE SELECT(customer_id) ON marketplace_shop_follows FROM PUBLIC'),
])
def test_column_acl_drift_fails_closed_before_community_mutation(runtime_community,grant,revoke):
    target,_,_=runtime_community;client,sessions,_,actor,_=target
    with sessions.begin() as db:db.execute(text(grant))
    actor[0]=2
    try:
        response=client.put('/api/v1/marketplace/shops/1/follow')
        assert response.status_code==503,response.text
        with sessions() as db:
            assert db.scalar(text('SELECT count(*) FROM marketplace_shop_follows'))==0
            assert db.scalar(text('SELECT count(*) FROM orders'))==0
    finally:
        with sessions.begin() as db:db.execute(text(revoke))
    assert client.put('/api/v1/marketplace/shops/1/follow').status_code==200
