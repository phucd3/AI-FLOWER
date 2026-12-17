"""Actual admitted TEST PostgreSQL/HTTP; save never spends voucher budget."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import pytest
from fastapi import HTTPException
from sqlalchemy import select,text
from app.models import User,Shop,Voucher
from app.config import settings
from app.api.marketplace_community import router
from app.services import marketplace_community as service
from test_external_refund_postgres import funded_checkout
from test_external_finance import carrier_finance
from test_external_claims import claims
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog


@pytest.fixture
def community(funded_checkout,monkeypatch):
    from test_marketplace_postgres_migrations import script
    monkeypatch.setattr(settings,'marketplace_community_enabled',True)
    target=funded_checkout;client,sessions,engine,actor,base=target
    with sessions.begin() as db:
        for table in ('marketplace_customer_vouchers','marketplace_voucher_publications','marketplace_shop_follows'):
            db.execute(text('DROP TABLE IF EXISTS '+table))
        script(db,'20261217_marketplace_community.up.sql')
        script(db,'20261217_marketplace_community.up.sql')
        voucher_id=db.scalar(select(Voucher.id))
    client.app.include_router(router,prefix='/api/v1')
    try:yield target,voucher_id
    finally:
        # Only the already verified disposable fixture, after all API probes.
        # Keep the marker while running; remove owned DDL on fixture teardown.
        with sessions.begin() as db:db.execute(text('DROP FUNCTION IF EXISTS public.protect_marketplace_publication() CASCADE'))


def test_follow_idempotence_ownership_and_unfollow_locked_shop(community):
    target,_=community;client,sessions,_,actor,_=target
    actor[0]=2
    for _ in range(2):assert client.put('/api/v1/marketplace/shops/1/follow').json()['following'] is True
    assert len(client.get('/api/v1/marketplace/following').json()['items'])==1
    assert client.put('/api/v1/marketplace/shops/3/follow').status_code==404
    actor[0]=3;assert client.put('/api/v1/marketplace/shops/1/follow').status_code==403
    with sessions.begin() as db:db.get(Shop,1).status='SUSPENDED'
    actor[0]=2
    assert client.get('/api/v1/marketplace/following').json()['items']==[]
    assert client.delete('/api/v1/marketplace/shops/1/follow').status_code==200
    with sessions() as db:assert db.scalar(text('SELECT count(*) FROM marketplace_shop_follows'))==0


def test_follower_publication_save_and_current_checkout_eligibility(community):
    target,vid=community;client,sessions,_,actor,_=target
    actor[0]=2
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True}).status_code==403
    actor[0]=3
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True}).status_code==200
    actor[0]=2
    assert client.get('/api/v1/marketplace/vouchers').json()['items'][0]['status']=='FOLLOW_REQUIRED'
    assert client.put(f'/api/v1/marketplace/vouchers/{vid}/save').status_code==409
    assert client.put('/api/v1/marketplace/shops/1/follow').status_code==200
    for _ in range(2):assert client.put(f'/api/v1/marketplace/vouchers/{vid}/save').json()['saved'] is True
    assert len(client.get('/api/v1/marketplace/vouchers?saved=true').json()['items'])==1
    with sessions() as db:
        service.require_follower_eligibility(db,db.get(Voucher,vid),2)
        assert db.scalar(text('SELECT count(*) FROM marketplace_customer_vouchers'))==1
        assert db.scalar(text('SELECT count(*) FROM voucher_redemptions'))==0
        assert db.get(Voucher,vid).used_count==0
    client.delete('/api/v1/marketplace/shops/1/follow')
    with sessions() as db:
        with pytest.raises(HTTPException) as error:service.require_follower_eligibility(db,db.get(Voucher,vid),2)
        assert error.value.status_code==409
    saved=client.get('/api/v1/marketplace/vouchers?saved=true').json()['items'][0]
    assert saved['saved'] and saved['status']=='FOLLOW_REQUIRED'
    actor[0]=3
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':False}).status_code==409


@pytest.mark.parametrize('condition',['expired','not-started','quota','customer-quota','funding','shop-locked'])
def test_save_refuses_current_engine_prerequisites(community,condition):
    target,vid=community;client,sessions,_,actor,_=target;actor[0]=1
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={}).status_code==200
    if condition=='customer-quota':
        from test_external_checkout import quote_and_checkout
        actor[0]=2;quote_and_checkout(target)
    with sessions.begin() as db:
        v=db.get(Voucher,vid)
        if condition=='expired':v.ends_at=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(days=1)
        if condition=='not-started':v.starts_at=datetime.now(timezone.utc).replace(tzinfo=None)+timedelta(days=1)
        if condition=='quota':v.used_count=v.usage_limit
        if condition=='customer-quota':v.per_customer_limit=1
        if condition=='funding':db.execute(text('DELETE FROM commercial_voucher_funding_approvals'))
        if condition=='shop-locked':db.get(Shop,1).status='SUSPENDED'
    actor[0]=2
    assert client.put(f'/api/v1/marketplace/vouchers/{vid}/save').status_code==409
    with sessions() as db:assert db.scalar(text('SELECT count(*) FROM marketplace_customer_vouchers'))==0


def test_concurrent_follow_and_save_are_one_relationship_not_redemption(community):
    target,vid=community;client,sessions,_,actor,_=target;actor[0]=1
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={}).status_code==200
    actor[0]=2
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert [r.status_code for r in pool.map(lambda _:client.put('/api/v1/marketplace/shops/1/follow'),range(2))]==[200,200]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert [r.status_code for r in pool.map(lambda _:client.put(f'/api/v1/marketplace/vouchers/{vid}/save'),range(2))]==[200,200]
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM marketplace_shop_follows'))==1
        assert db.scalar(text('SELECT count(*) FROM marketplace_customer_vouchers'))==1
        assert db.scalar(text('SELECT count(*) FROM voucher_redemptions'))==0


def test_no_cross_customer_inventory_and_no_live_academic_write(community,monkeypatch):
    target,vid=community;client,sessions,_,actor,_=target
    with sessions.begin() as db:db.add(User(id=4,full_name='Other TEST Customer',email='other-community@example.com',password_hash='unused',role='CUSTOMER'))
    actor[0]=1;client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={})
    actor[0]=2;assert client.put(f'/api/v1/marketplace/vouchers/{vid}/save').status_code==200
    actor[0]=4;assert client.get('/api/v1/marketplace/vouchers?saved=true').json()['items']==[]
    monkeypatch.setattr(settings,'commercial_data_mode','LIVE')
    assert client.put('/api/v1/marketplace/shops/1/follow').status_code==503
    monkeypatch.setattr(settings,'app_env','academic_demo')
    assert client.put('/api/v1/marketplace/shops/1/follow').status_code==503


@pytest.mark.parametrize('follower',[False,True])
def test_genuine_checkout_rechecks_follower_and_does_not_require_saving(community,follower):
    from uuid import uuid4
    from test_external_checkout import quote_and_checkout
    target,vid=community;client,sessions,_,actor,base=target;actor[0]=1
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':follower}).status_code==200
    actor[0]=2
    if follower:
        assert client.post('/orders/external/quote',json=base).status_code==409
        client.put('/api/v1/marketplace/shops/1/follow')
        quoted=client.post('/orders/external/quote',json=base)
        assert quoted.status_code==200,quoted.text
        client.delete('/api/v1/marketplace/shops/1/follow')
        denied=client.post('/orders/checkout',json=base|dict(delivery_quote_token=quoted.json()['delivery_quote_token'],expected_total=quoted.json()['total_amount']),headers={'Idempotency-Key':uuid4().hex})
        assert denied.status_code==409,denied.text
        with sessions() as db:
            assert db.scalar(text('SELECT count(*) FROM orders'))==0
            assert db.scalar(text('SELECT count(*) FROM voucher_redemptions'))==0
        client.put('/api/v1/marketplace/shops/1/follow')
    order,_,_,_=quote_and_checkout(target)
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM marketplace_customer_vouchers'))==0
        assert db.scalar(text('SELECT count(*) FROM voucher_redemptions'))==1
        assert db.scalar(text('SELECT discount_amount FROM voucher_redemptions WHERE order_id=:id'),dict(id=order['id']))==1


def test_checkout_follower_lock_serializes_unfollow(community):
    import threading,time
    target,vid=community;client,sessions,_,actor,_=target;actor[0]=1
    client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True})
    actor[0]=2;client.put('/api/v1/marketplace/shops/1/follow')
    with sessions() as checkout_db:
        service.require_follower_eligibility(checkout_db,checkout_db.get(Voucher,vid),2)
        started=threading.Event()
        def unfollow():
            with sessions() as db:
                started.set();return service.set_follow(db,db.get(User,2),1,False)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending=pool.submit(unfollow);assert started.wait(2)
            time.sleep(.15);assert not pending.done()
            checkout_db.commit()
            assert pending.result(timeout=5)['following'] is False
    with sessions() as db:
        with pytest.raises(HTTPException):service.require_follower_eligibility(db,db.get(Voucher,vid),2)


@pytest.mark.skipif(__import__('os').getenv('FLOWER_COMMUNITY_BROWSER')!='1',reason='Requires admitted real HTTP/browser community bridge')
def test_actual_community_browser(community):
    import json,threading,time
    from pathlib import Path
    import uvicorn
    from app.main import storefront_mode
    target,vid=community;client,sessions,_,actor,_=target
    actor[0]=1
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True}).status_code==200
    with sessions.begin() as db:db.get(User,2).email='community-customer@example.com'
    actor[0]=2;client.app.get('/storefront-mode')(storefront_mode)
    with sessions() as db:meta={'customer':2,'voucher':db.get(Voucher,vid).code,'shop':db.get(Shop,1).name}
    evidence=Path('/evidence');server=uvicorn.Server(uvicorn.Config(client.app,host='127.0.0.1',port=8188,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    try:
        deadline=time.monotonic()+15
        while not server.started:assert time.monotonic()<deadline;time.sleep(.05)
        (evidence/'browser-ready.json').write_text(json.dumps(meta),encoding='utf8')
        deadline=time.monotonic()+180
        while not (evidence/'browser-result.json').exists():assert time.monotonic()<deadline;time.sleep(.1)
        assert json.loads((evidence/'browser-result.json').read_text())['exit_code']==0
        with sessions() as db:
            assert db.scalar(text('SELECT count(*) FROM marketplace_customer_vouchers'))==1
            assert db.scalar(text('SELECT count(*) FROM marketplace_shop_follows'))==0
            assert db.scalar(text('SELECT count(*) FROM voucher_redemptions'))==0
            assert db.scalar(text('SELECT count(*) FROM orders'))==0
    finally:server.should_exit=True;thread.join(5)


@pytest.mark.parametrize('drift',['trigger','truncate','acl','pk','fk','body'])
def test_community_schema_drift_fails_closed_before_follow_or_save(community,drift):
    target,_=community;client,sessions,_,actor,_=target
    sql={'trigger':'ALTER TABLE marketplace_voucher_publications DISABLE TRIGGER marketplace_publication_guard',
         'truncate':'ALTER TABLE marketplace_voucher_publications DISABLE TRIGGER marketplace_publication_truncate_guard',
         'acl':'GRANT UPDATE ON marketplace_voucher_publications TO flower_commercial_api',
         'pk':'ALTER TABLE marketplace_shop_follows DROP CONSTRAINT marketplace_shop_follows_pkey',
         'fk':'ALTER TABLE marketplace_shop_follows DROP CONSTRAINT marketplace_shop_follows_customer_id_fkey',
         'body':"CREATE OR REPLACE FUNCTION public.protect_marketplace_publication() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$BEGIN RETURN NEW; END$$"}[drift]
    with sessions.begin() as db:db.execute(text(sql))
    actor[0]=2;assert client.put('/api/v1/marketplace/shops/1/follow').status_code==503
    with sessions() as db:assert db.scalar(text('SELECT count(*) FROM marketplace_shop_follows'))==0


def test_already_used_ordinary_voucher_cannot_gain_retrospective_follower_restriction(community):
    from test_external_checkout import quote_and_checkout
    target,vid=community;client,sessions,_,actor,_=target;actor[0]=2
    quote_and_checkout(target)
    with sessions() as db:
        before=db.scalar(text('SELECT jsonb_agg(to_jsonb(r))::text FROM voucher_redemptions r'))
        funding=db.scalar(text('SELECT jsonb_agg(to_jsonb(f))::text FROM commercial_voucher_item_funding f'))
    actor[0]=1
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True}).status_code==409
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM marketplace_voucher_publications'))==0
        assert db.scalar(text('SELECT jsonb_agg(to_jsonb(r))::text FROM voucher_redemptions r'))==before
        assert db.scalar(text('SELECT jsonb_agg(to_jsonb(f))::text FROM commercial_voucher_item_funding f'))==funding
        service.require_follower_eligibility(db,db.get(Voucher,vid),2)


def test_genuine_checkout_and_save_share_user_then_voucher_lock_order(community):
    from uuid import uuid4
    import threading,time
    target,vid=community;client,sessions,_,actor,base=target;actor[0]=1
    client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True})
    actor[0]=2;client.put('/api/v1/marketplace/shops/1/follow')
    quote=client.post('/orders/external/quote',json=base);assert quote.status_code==200,quote.text
    payload=base|dict(delivery_quote_token=quote.json()['delivery_quote_token'],expected_total=quote.json()['total_amount'])
    with sessions() as blocker:
        blocker.execute(select(User.id).where(User.id==2).with_for_update())
        started=[threading.Event(),threading.Event()]
        def save():started[0].set();return client.put(f'/api/v1/marketplace/vouchers/{vid}/save')
        def checkout_now():started[1].set();return client.post('/orders/checkout',json=payload,headers={'Idempotency-Key':uuid4().hex})
        with ThreadPoolExecutor(max_workers=2) as pool:
            saved=pool.submit(save);ordered=pool.submit(checkout_now)
            assert all(e.wait(2) for e in started);time.sleep(.15)
            assert not saved.done() and not ordered.done()
            blocker.commit()
            a,b=saved.result(timeout=15),ordered.result(timeout=15)
            assert a.status_code==200,a.text
            assert b.status_code==201,b.text
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM marketplace_customer_vouchers'))==1
        assert db.scalar(text('SELECT count(*) FROM voucher_redemptions'))==1


def test_unfollow_after_funded_order_preserves_historical_original_channel_refund(community):
    from test_external_checkout import quote_and_checkout
    from test_external_finance import submit,apply
    from app.services import payos_orders
    from app.services.payment_providers import PaymentObservation,PaymentStatus
    target,vid=community;client,sessions,_,actor,_=target;actor[0]=1
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True}).status_code==200
    actor[0]=2;client.put('/api/v1/marketplace/shops/1/follow')
    order,_,_,_=quote_and_checkout(target);oid=order['id'];pid=order['seller_orders'][0]['id']
    with sessions() as db:
        snapshot=db.execute(text('SELECT snapshot::text,snapshot_hash FROM external_shipments WHERE parcel_id=:id'),dict(id=pid)).one()
    assert client.delete('/api/v1/marketplace/shops/1/follow').status_code==200
    with sessions() as db:
        parent=payos_orders.lock_order(db,oid);attempt=payos_orders.reserve_attempt(db,parent)
        payos_orders.apply_observation(db,parent,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-COMMUNITY-REFUND'));db.commit()
    created,_,_=submit(target,pid,goods=799997,freight=100000);assert created.status_code==201,created.text
    cid=created.json()['id'];executed,raw,headers=apply(target,cid,899997)
    assert client.post(f'/api/v1/admin/finance/reconciliation/{cid}/decision',content=raw,headers=headers).status_code==200
    with sessions() as db:
        assert db.execute(text('SELECT snapshot::text,snapshot_hash FROM external_shipments WHERE parcel_id=:id'),dict(id=pid)).one()==snapshot
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==1
        assert db.scalar(text('SELECT sum(platform_vnd) FROM commercial_voucher_funding_refunds'))==1
        assert db.scalar(text('SELECT count(*) FROM wallet_transactions'))==0
        assert db.scalar(text('SELECT payment_status FROM orders WHERE id=:id'),dict(id=oid))=='REFUNDED'


@pytest.mark.parametrize('follower',[False,True])
def test_disabling_feature_keeps_historical_follower_policy_fail_closed(community,monkeypatch,follower):
    from test_external_checkout import quote_and_checkout
    target,vid=community;client,sessions,_,actor,base=target;actor[0]=1
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':follower}).status_code==200
    actor[0]=2;client.put('/api/v1/marketplace/shops/1/follow')
    quoted=client.post('/orders/external/quote',json=base);assert quoted.status_code==200,quoted.text
    monkeypatch.setattr(settings,'marketplace_community_enabled',False)
    if follower:
        from uuid import uuid4
        assert client.post('/orders/external/quote',json=base).status_code==503
        assert client.post('/orders/checkout',json=base|dict(delivery_quote_token=quoted.json()['delivery_quote_token'],expected_total=quoted.json()['total_amount']),headers={'Idempotency-Key':uuid4().hex}).status_code==503
        with sessions() as db:
            assert db.scalar(text('SELECT count(*) FROM orders'))==0
            assert db.scalar(text('SELECT count(*) FROM voucher_redemptions'))==0
    else:
        quote_and_checkout(target)
        with sessions() as db:assert db.scalar(text('SELECT count(*) FROM voucher_redemptions'))==1


@pytest.mark.parametrize('drift',['partial-drop','disabled-guard'])
def test_disabled_feature_cannot_hide_partial_follower_schema(community,monkeypatch,drift):
    target,vid=community;client,sessions,_,actor,base=target;actor[0]=1
    assert client.post(f'/api/v1/marketplace/vouchers/{vid}/publication',json={'followers_only':True}).status_code==200
    with sessions.begin() as db:
        db.execute(text('DROP TABLE marketplace_voucher_publications CASCADE' if drift=='partial-drop' else 'ALTER TABLE marketplace_voucher_publications DISABLE TRIGGER marketplace_publication_guard'))
    monkeypatch.setattr(settings,'marketplace_community_enabled',False)
    actor[0]=2
    assert client.post('/orders/external/quote',json=base).status_code==503
    with sessions() as db:assert db.scalar(text('SELECT count(*) FROM orders'))==0
