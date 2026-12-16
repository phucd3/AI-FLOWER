"""Actual TEST PostgreSQL non-BATCH physical proof; no synthetic batch/cost."""
import pytest
from sqlalchemy import text,select
from app.models import ProductVariant,CartItem,OrderItem,User,VariantShippingProfile
from test_external_finance import carrier_finance,apply,finance
from test_external_claims import claims,append,upload,open_claim
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle,action,path
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog

@pytest.fixture(params=['VARIANT','PRE_ORDER'])
def variant_returns(claims,request):
    target,bid=claims
    with target[1].begin() as db:
        variant=db.get(ProductVariant,2);variant.price=400000;variant.shipping_method='EXTERNAL'
        db.add(VariantShippingProfile(variant_id=2,mass_g=800,length_mm=400,width_mm=300,height_mm=200))
        cart=db.scalar(select(CartItem));cart.variant_id=2;cart.quantity=2
        if request.param=='PRE_ORDER':
            from app.models import AvailabilityCalendar
            from datetime import date
            variant.availability_type='PRE_ORDER';variant.minimum_preorder_days=1;variant.stock_quantity=0
            db.add(AvailabilityCalendar(variant_id=2,available_date=date.fromisoformat(target[4]['external_dispatch_date']),capacity=2,reserved_quantity=0,is_closed=False,sale_mode='PRE_ORDER'))
    return target

@pytest.mark.parametrize('condition',['GOOD','DAMAGED','EXPIRED','UNSALEABLE'])
def test_nonbatch_physical_inspection_restock_or_waste_is_exact_and_replay_safe(variant_returns,condition):
    target=variant_returns;client,sessions,_,actor,_=target
    oid,pid,root,lines=open_claim(target)
    item=lines[0]['order_item_id'];one=[dict(order_item_id=item,quantity=1)]
    with sessions() as db:
        original=db.get(OrderItem,item).inventory_reservation
        source=original['source'];assert source in {'VARIANT','PRE_ORDER'} and original['stock_quantity']==(2 if source=='VARIANT' else 0)
        assert db.get(ProductVariant,2).stock_quantity==(18 if source=='VARIANT' else 0)
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    authorized=append(target,pid,'AUTHORIZE_RETURN',dict(document_ids=[doc['id']],lines=one),root=root,admin=True)[0]
    assert authorized.status_code==200,authorized.text
    returned=[dict(order_item_id=item,quantity=1,condition=condition)]
    actor[0]=3;report=append(target,pid,'REPORT_RETURN',dict(document_ids=[doc['id']],return_lines=returned),root=root)[0]
    assert report.status_code==200,report.text
    with sessions() as db:assert db.get(ProductVariant,2).stock_quantity==(18 if source=='VARIANT' else 0)
    actor[0]=1;verified,body,headers=append(target,pid,'VERIFY_RETURN',dict(document_ids=[doc['id']],return_lines=returned,report_event_id=report.json()['event_id']),root=root,admin=True)
    assert verified.status_code==200,verified.text
    import json
    repeat=client.post(f'/api/v1/admin/external-parcels/{pid}/claims/events',content=json.dumps(body,ensure_ascii=False,separators=(',',':')).encode(),headers=headers)
    assert repeat.status_code==200 and repeat.json()['replayed']
    with sessions() as db:
        proof=db.execute(text('SELECT quantity,condition,source,stock_delta FROM external_nonbatch_returns')).one()
        assert tuple(proof)==(1,condition,source,1 if condition=='GOOD' and source=='VARIANT' else 0)
        assert db.get(ProductVariant,2).stock_quantity==((19 if condition=='GOOD' else 18) if source=='VARIANT' else 0)
        if source=='PRE_ORDER':assert db.scalar(text('SELECT reserved_quantity FROM availability_calendar WHERE variant_id=2'))==2
        assert db.scalar(text('SELECT count(*) FROM inventory_issues'))==0
        assert db.scalar(text('SELECT count(*) FROM inventory_movements'))==0
        assert db.get(OrderItem,item).inventory_reservation==original
        assert db.scalar(text('SELECT count(*) FROM delivery_jobs'))==0
        assert db.scalar(text('SELECT count(*) FROM seller_settlements'))==0
        assert db.scalar(text('SELECT count(*) FROM wallet_transactions'))==0
    from app.api.inventory_costing import report,report_csv
    from datetime import date,timedelta
    today=date.today()
    actor[0]=3
    with sessions() as db:
        user=db.get(User,3);actual=report(1,today-timedelta(days=1),today+timedelta(days=1),user,db)
        sku=next(row for row in actual['skus'] if row['variant_id']==2)
        assert sku['returned_units']==1 and sku['waste_units']==(0 if condition=='GOOD' else 1)
        assert sku['known'] is False and sku['cogs'] is None
        csv=report_csv(1,today-timedelta(days=1),today+timedelta(days=1),user,db).body.decode('utf-8-sig')
        import csv as csv_module,io
        rows=list(csv_module.reader(io.StringIO(csv)));data=next(row for row in rows if len(row)>4 and row[2]=='SKU' and row[4]=='Hồng Đỏ Tình Yêu')
        assert data[6]=='1' and data[7]==('0' if condition=='GOOD' else '1') and data[8]==''
    actor[0]=2;view=client.get(path(pid)).json();assert view['receipt_lines']==one
    actor[0]=3;physical=client.get(f'/api/v1/orders/external/parcels/{pid}/claims').json()['physical_returns']
    assert physical[0]['remaining']==0 and physical[0]['record_condition']==condition
    for command in ['UPDATE external_nonbatch_returns SET quantity=2','DELETE FROM external_nonbatch_returns','TRUNCATE external_nonbatch_returns']:
        with sessions() as db:
            with pytest.raises(Exception,match='Nonbatch'):
                db.execute(text(command));db.commit()
            db.rollback()


@pytest.mark.skipif(__import__('os').getenv('FLOWER_CLAIMS_BROWSER')!='1',reason='Requires admitted real HTTP/browser bridge; external-nonbatch-browser, no LIVE')
def test_browser_nonbatch_fixture(variant_returns):
    from test_external_claims import test_browser_real_api_fixture
    test_browser_real_api_fixture((variant_returns,None))


@pytest.mark.parametrize('corruption',['overquantity','fakebatch','missingcapture'])
def test_nonbatch_report_rejects_invalid_scope_or_missing_proof_without_stock_change(variant_returns,corruption):
    target=variant_returns;client,sessions,_,actor,_=target
    _,pid,root,lines=open_claim(target);item=lines[0]['order_item_id']
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    authorized=append(target,pid,'AUTHORIZE_RETURN',dict(document_ids=[doc['id']],lines=[dict(order_item_id=item,quantity=1)]),root=root,admin=True)[0]
    assert authorized.status_code==200,authorized.text
    returned=dict(order_item_id=item,quantity=2 if corruption=='overquantity' else 1,condition='GOOD')
    if corruption=='fakebatch':returned['batch_id']=2147483647
    with sessions() as db:
        before=db.get(ProductVariant,2).stock_quantity
    if corruption=='missingcapture':
        with sessions.begin() as db:db.execute(text('ALTER TABLE external_claim_events DISABLE TRIGGER capture_external_nonbatch_return'))
    actor[0]=3
    try:
        result=append(target,pid,'REPORT_RETURN',dict(document_ids=[doc['id']],return_lines=[returned]),root=root)[0]
        assert result.status_code==(503 if corruption=='missingcapture' else 409),result.text
    finally:
        if corruption=='missingcapture':
            with sessions.begin() as db:db.execute(text('ALTER TABLE external_claim_events ENABLE TRIGGER capture_external_nonbatch_return'))
    with sessions() as db:
        assert db.get(ProductVariant,2).stock_quantity==before
        assert db.scalar(text('SELECT count(*) FROM external_nonbatch_returns'))==0
        assert db.scalar(text("SELECT count(*) FROM external_claim_events WHERE action IN ('REPORT_RETURN','VERIFY_RETURN')"))==0
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        with pytest.raises(Exception,match='permission denied'):
            db.execute(text('INSERT INTO external_nonbatch_returns(inspection_event_id,order_item_id,variant_id,quantity,condition,source,stock_delta) VALUES(1,1,2,1,\'GOOD\',\'VARIANT\',1)'))
        db.rollback()


def reported_return(target):
    client,_,_,actor,_=target
    _,pid,root,lines=open_claim(target);item=lines[0]['order_item_id'];one=[dict(order_item_id=item,quantity=1)]
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    response=append(target,pid,'AUTHORIZE_RETURN',dict(document_ids=[doc['id']],lines=one),root=root,admin=True)[0]
    assert response.status_code==200,response.text
    actor[0]=3;returned=[dict(order_item_id=item,quantity=1,condition='GOOD')]
    report=append(target,pid,'REPORT_RETURN',dict(document_ids=[doc['id']],return_lines=returned),root=root)[0]
    assert report.status_code==200,report.text
    return pid,root,dict(document_ids=[doc['id']],return_lines=returned,report_event_id=report.json()['event_id'])

@pytest.mark.parametrize('drift',['history_oid','truncate_when'])
def test_nonbatch_wrong_guard_shape_is_not_ready(variant_returns,drift):
    from app.services.external_claims import nonbatch_ready
    target=variant_returns;pid,root,details=reported_return(target);client,sessions,_,actor,_=target
    with sessions.begin() as db:
        before=db.get(ProductVariant,2).stock_quantity
        if drift=='history_oid':
            db.execute(text('CREATE OR REPLACE FUNCTION public.wrong_nonbatch_guard() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$'))
            db.execute(text('DROP TRIGGER protect_external_nonbatch_return ON external_nonbatch_returns'))
            db.execute(text('CREATE TRIGGER protect_external_nonbatch_return BEFORE INSERT OR UPDATE OR DELETE ON external_nonbatch_returns FOR EACH ROW EXECUTE FUNCTION public.wrong_nonbatch_guard()'))
        else:
            db.execute(text('DROP TRIGGER nonbatch_return_truncate ON external_nonbatch_returns'))
            db.execute(text('CREATE TRIGGER nonbatch_return_truncate AFTER TRUNCATE ON external_nonbatch_returns FOR EACH STATEMENT EXECUTE FUNCTION public.reject_external_nonbatch_truncate()'))
        assert not nonbatch_ready(db)
    actor[0]=1
    result=append(target,pid,'VERIFY_RETURN',details,root=root,admin=True)[0]
    assert result.status_code==503,result.text
    with sessions() as db:
        assert db.get(ProductVariant,2).stock_quantity==before
        assert db.scalar(text('SELECT count(*) FROM external_nonbatch_returns'))==0


def test_nonbatch_verification_requires_admin_stepup_and_concurrent_replay_captures_once(variant_returns):
    import json
    from uuid import uuid4
    from concurrent.futures import ThreadPoolExecutor
    target=variant_returns;pid,root,details=reported_return(target);client,sessions,_,actor,_=target
    actor[0]=2
    denied=append(target,pid,'VERIFY_RETURN',details,root=root)[0];assert denied.status_code==403,denied.text
    actor[0]=1
    view=client.get(f'/api/v1/admin/external-parcels/{pid}/claims').json()
    body=dict(action='VERIFY_RETURN',root_id=root,expected_revision=view['revision'],reason='TEST thiếu xác thực bổ sung',idempotency_key=uuid4().hex,details=details)
    absent=client.post(f'/api/v1/admin/external-parcels/{pid}/claims/events',json=body)
    assert absent.status_code==403,absent.text
    def verify():return append(target,pid,'VERIFY_RETURN',details,root=root,admin=True)[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(verify);b=pool.submit(verify);statuses=sorted([a.result().status_code,b.result().status_code])
    assert statuses==[200,409],statuses
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM external_nonbatch_returns'))==1
        assert db.scalar(text("SELECT count(*) FROM external_claim_events WHERE action='VERIFY_RETURN'"))==1
        assert db.get(ProductVariant,2).stock_quantity in {0,19}


@pytest.mark.parametrize('overflow',[False,True])
@pytest.mark.parametrize('variant_returns',['VARIANT'],indirect=True)
def test_runtime_sql_verified_nonbatch_capture_and_overflow_atomic_rollback(variant_returns,overflow):
    import json
    from uuid import uuid4
    target=variant_returns;pid,root,details=reported_return(target);client,sessions,_,actor,_=target
    actor[0]=1;revision=client.get(f'/api/v1/admin/external-parcels/{pid}/claims').json()['revision']
    with sessions.begin() as db:
        if overflow:db.get(ProductVariant,2).stock_quantity=2147483647
        dispute=db.scalar(text('SELECT dispute_event_id FROM external_claim_events WHERE id=:id'),dict(id=root))
    query=text("""INSERT INTO external_claim_events(parcel_id,root_id,dispute_event_id,actor_id,revision,action,reason,details,idempotency_key,request_fingerprint)
       VALUES(:pid,:root,:dispute,1,:revision,'VERIFY_RETURN','TEST direct runtime verified physical return',CAST(:details AS json),:key,:fingerprint) RETURNING id""")
    params=dict(pid=pid,root=root,dispute=dispute,revision=revision+1,details=json.dumps(details),key=uuid4().hex,fingerprint='a'*64)
    with sessions() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        if overflow:
            with pytest.raises(Exception,match='integer out of range'):
                db.execute(query,params);db.commit()
            db.rollback()
        else:
            event=db.execute(query,params).scalar_one();db.commit()
            assert db.scalar(text('SELECT stock_delta FROM external_nonbatch_returns WHERE inspection_event_id=:id'),dict(id=event))==1
    with sessions() as db:
        assert db.get(ProductVariant,2).stock_quantity==(2147483647 if overflow else 19)
        assert db.scalar(text('SELECT count(*) FROM external_nonbatch_returns'))==(0 if overflow else 1)
        assert db.scalar(text("SELECT count(*) FROM external_claim_events WHERE action='VERIFY_RETURN'"))==(0 if overflow else 1)


@pytest.fixture(params=['VARIANT','PRE_ORDER'])
def financed_returns(carrier_finance,request):
    return variant_returns.__wrapped__(carrier_finance,request)


def test_nonbatch_physical_return_refund_receipt_and_settlement_preserve_unknown_cost(financed_returns):
    from decimal import Decimal
    from test_external_refund_workflow import intake
    from test_external_costing import report
    target=financed_returns;client,sessions,_,actor,_=target
    pid,root,details=reported_return(target);item=details['return_lines'][0]['order_item_id'];one=[dict(order_item_id=item,quantity=1)]
    actor[0]=1
    verified=append(target,pid,'VERIFY_RETURN',details,root=root,admin=True)[0];assert verified.status_code==200,verified.text
    resolved=append(target,pid,'RESOLVE',dict(outcome='REFUND_AUTHORIZED',responsibility='CARRIER',goods_vnd=400000,freight_vnd=0,document_ids=details['document_ids'],refund_units=one),root=root,admin=True)[0]
    assert resolved.status_code==200,resolved.text
    pending=intake(target,pid,resolved.json()['event_id'],item)[0];assert pending.status_code==201,pending.text
    apply(target,pending.json()['id'],400000)
    actor[0]=2;view=client.get(path(pid)).json();assert view['receipt_lines']==one
    received=action(client,pid,'RECEIVE_DISPUTED',handoff_event_id=view['handoff_event_id'],receipt_lines=one)[0]
    assert received.status_code==200,received.text
    with sessions() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        row=finance.reconcile_parcel(db,pid,1,'PLATFORM','external-doc:'+details['document_ids'][0],Decimal(55000),Decimal(900000));db.commit()
        assert row.credit==480000
    actual=report(target)
    assert actual['seller_net_revenue_vnd']==480000 and actual['cogs_vnd'] is None and actual['gross_profit_vnd'] is None
    sku=next(row for row in actual['skus'] if row['variant_id']==2)
    assert sku['returned_units']==1 and sku['waste_units']==0 and sku['known'] is False
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM inventory_issues'))==0
        assert db.scalar(text('SELECT count(*) FROM inventory_movements'))==0
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==1
