"""Real PostgreSQL claims/documents/inspection and exact Admin confirmation, no financial guard bypass."""
import base64,json
from hashlib import sha256
from io import BytesIO
from uuid import uuid4
import pytest
from cryptography.fernet import Fernet
from fastapi import Response
from PIL import Image,PngImagePlugin
from pydantic import SecretStr
from sqlalchemy import select,func,text
from app.config import settings
from app.models import User,SellerSettlement,WalletTransaction,OrderItem,InventoryBatch
from app.external_shipping_models import ExternalDocument,ExternalClaimEvent
from app.api import external_claims as api
from app.services import finance_approval,external_claims as claims_service
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle,setup_order,handoff,action,path
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog

@pytest.fixture
def claims(stock,monkeypatch):
    from test_marketplace_postgres_migrations import script
    from app.auth import hash_password
    from app import academic_limits
    target,bid=stock;client,sessions,engine,actor,base=target
    client.app.include_router(api.router,prefix='/api/v1')
    from app.api.inventory_costing import router as costing_router
    client.app.include_router(costing_router,prefix='/api/v1')
    monkeypatch.setattr(academic_limits,'SessionLocal',sessions)
    for key,value in dict(seller_finance_enabled=True,financial_reconciliation_enabled=True,financial_admin_user_ids={1},
            commercial_finance_approval_mode='SINGLE_ADMIN',seller_bank_encryption_key=SecretStr(Fernet.generate_key().decode())).items():monkeypatch.setattr(settings,key,value)
    with sessions.begin() as db:
        script(db,'20261204_commercial_voucher_funding.up.sql')
        funding_sql=(__import__('pathlib').Path(__file__).resolve().parents[1]/'migrations/20261205_commercial_voucher_approvals.up.sql').read_text(encoding='utf-8')
        for table in ('commercial_voucher_funding_refunds','commercial_parcel_subsidy_commission'):
            db.execute(text('CREATE TABLE public.'+table+' ('+funding_sql.split('CREATE TABLE public.'+table+' (',1)[1].split(');',1)[0]+');'))
        script(db,'20261130_cod_failed_advance.up.sql')
        script(db,'20261215_external_claims.up.sql');script(db,'20261215_external_claims.up.sql')
        script(db,'20261215_external_return_cost_basis.up.sql');script(db,'20261215_external_return_cost_basis.up.sql')
        script(db,'20261216_external_nonbatch_returns.up.sql');script(db,'20261216_external_nonbatch_returns.up.sql')
        db.get(User,1).password_hash=hash_password('Synthetic-stepup-test-only')
        db.execute(text('CREATE TABLE academic_rate_buckets(scope varchar(100) NOT NULL,subject char(64) NOT NULL,window_end bigint NOT NULL,hits integer NOT NULL CHECK(hits>0),PRIMARY KEY(scope,subject,window_end))'))
    try:yield target,bid
    finally:
        with sessions.begin() as db:
            db.execute(text('DROP TRIGGER capture_external_nonbatch_return ON external_claim_events'))
            db.execute(text('DROP TABLE external_nonbatch_returns'))
            for function in ('capture_external_nonbatch_return','protect_external_nonbatch_return','reject_external_nonbatch_truncate'):db.execute(text('DROP FUNCTION public.'+function+'()'))
            db.execute(text('DROP TRIGGER capture_external_return_cost_basis ON inventory_movements'))
            db.execute(text('DROP TABLE external_return_cost_basis'))
            for function in ('capture_external_return_cost_basis','guard_external_return_cost_basis','reject_external_return_cost_truncate'):db.execute(text('DROP FUNCTION public.'+function+'()'))
            db.execute(text('DROP TABLE academic_rate_buckets'))
            db.execute(text('DROP TABLE cod_failed_advance_events'))
            for table in ('commercial_voucher_funding_refunds','commercial_parcel_subsidy_commission','commercial_voucher_item_funding','commercial_voucher_funding_drafts'):db.execute(text('DROP TABLE IF EXISTS '+table))

def claim_path(pid,admin=False):return f'/api/v1/admin/external-parcels/{pid}/claims' if admin else f'/api/v1/orders/external/parcels/{pid}/claims'

def image():
    data=BytesIO();info=PngImagePlugin.PngInfo();info.add_text('PRIVATE_METADATA','EXIF GPS TEST must be stripped')
    Image.new('RGB',(16,16),'red').save(data,format='PNG',pnginfo=info)
    return base64.b64encode(data.getvalue()).decode()

def upload(target,pid,**patch):
    client,_,_,_,_=target
    payload=dict(image=image(),idempotency_key=uuid4().hex)|patch
    result=client.post(claim_path(pid)+'/documents',json=payload)
    assert result.status_code==200,result.text
    return result.json(),payload

def append(target,pid,action_name,details,*,root=None,admin=False,**patch):
    client,sessions,_,actor,_=target
    current=client.get(claim_path(pid,admin));assert current.status_code==200,current.text
    payload=dict(action=action_name,expected_revision=current.json()['revision'],root_id=root,
        reason='Chứng từ giao nhận tổng hợp TEST',idempotency_key=uuid4().hex,details=details)|patch
    raw=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode();url=claim_path(pid,admin)+'/events'
    headers={'Content-Type':'application/json','Idempotency-Key':payload['idempotency_key']}
    if admin:
        with sessions() as db:
            user=db.get(User,actor[0])
            token=finance_approval.issue_confirmation(finance_approval.ConfirmOperationIn(password='Synthetic-stepup-test-only',
                path=url.removeprefix('/api/v1'),fingerprint=sha256(raw).hexdigest(),idempotency_key=payload['idempotency_key']),user,Response())['confirmation']
            headers['X-Finance-Confirmation']=token
    return client.post(url,content=raw,headers=headers),payload,headers

def open_claim(target,kind='DAMAGED',*,received=False):
    client,_,_,actor,_=target;oid,pid=setup_order(target);handoff(target,pid);actor[0]=2
    if received:
        view=client.get(path(pid)).json();response,_=action(client,pid,'RECEIVE',handoff_event_id=view['handoff_event_id'],receipt_lines=view['receipt_lines'])
        assert response.status_code==200,response.text
    assert action(client,pid,'DISPUTE')[0].status_code==200
    lines=client.get(path(pid)).json()['receipt_lines']
    result,_,_=append(target,pid,'OPEN',dict(claim_type=kind,lines=lines,document_ids=[]))
    assert result.status_code==200,result.text
    return oid,pid,result.json()['event_id'],lines

@pytest.mark.parametrize('kind',['NOT_RECEIVED','DAMAGED','WRONG_ITEM','MISSING_ITEMS'])
def test_customer_classified_claim_and_private_evidence_do_not_move_money(claims,kind):
    target,bid=claims;client,sessions,_,actor,_=target;_,pid,root,lines=open_claim(target,kind)
    doc,payload=upload(target,pid)
    assert client.post(claim_path(pid)+'/documents',json=payload).json()['id']==doc['id']
    got=client.get(claim_path(pid)+'/documents/'+doc['id']);assert got.status_code==200
    assert got.headers['cache-control']=='no-store' and got.headers['x-content-type-options']=='nosniff'
    assert b'PRIVATE_METADATA' not in got.content and sha256(got.content).hexdigest()==doc['sha256']
    result,body,headers=append(target,pid,'EVIDENCE',dict(document_ids=[doc['id']]),root=root)
    assert result.status_code==200,result.text
    assert client.post(claim_path(pid)+'/events',content=json.dumps(body,ensure_ascii=False,separators=(',',':')).encode(),headers=headers).json()['replayed']
    with sessions() as db:
        stored=db.get(ExternalDocument,doc['id'])
        assert bytes(stored.encrypted_content)!=got.content and not bytes(stored.encrypted_content).startswith(b'\x89PNG')
        assert claims_service.holds(db,pid)
        assert db.scalar(select(func.count()).select_from(SellerSettlement))==db.scalar(select(func.count()).select_from(WalletTransaction))==0
        assert db.get(InventoryBatch,bid).available_quantity==19

def test_seller_evidence_admin_return_authorization_report_verification_is_not_restock_or_refund(claims):
    target,bid=claims;client,sessions,_,actor,_=target;_,pid,root,lines=open_claim(target)
    actor[0]=3;doc,_=upload(target,pid)
    evidence=append(target,pid,'EVIDENCE',dict(document_ids=[doc['id']]),root=root)[0];assert evidence.status_code==200,evidence.text
    actor[0]=1
    authorize=append(target,pid,'AUTHORIZE_RETURN',dict(document_ids=[doc['id']],lines=lines),root=root,admin=True)[0]
    assert authorize.status_code==200,authorize.text
    actor[0]=3
    return_lines=[dict(**lines[0],batch_id=bid,condition='DAMAGED')]
    report=append(target,pid,'REPORT_RETURN',dict(document_ids=[doc['id']],return_lines=return_lines),root=root)[0]
    assert report.status_code==200,report.text
    actor[0]=1
    verified=append(target,pid,'VERIFY_RETURN',dict(document_ids=[doc['id']],return_lines=return_lines,report_event_id=report.json()['event_id']),root=root,admin=True)[0]
    assert verified.status_code==200,verified.text
    resolution=append(target,pid,'RESOLVE',dict(document_ids=[doc['id']],outcome='REFUND_AUTHORIZED',responsibility='SELLER',goods_vnd=400000,freight_vnd=60000,refund_units=lines),root=root,admin=True)[0]
    assert resolution.status_code==200,resolution.text
    with sessions() as db:
        assert claims_service.holds(db,pid)
        assert db.get(InventoryBatch,bid).available_quantity==19
        assert db.scalar(text('SELECT count(*) FROM inventory_movements'))==0
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0

def test_admin_release_requires_real_customer_receipt_and_cannot_use_seller_report_alone(claims):
    target,_=claims;_,sessions,_,actor,_=target;_,pid,root,_=open_claim(target)
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    result=append(target,pid,'RESOLVE',dict(document_ids=[doc['id']],outcome='RELEASE',responsibility='CUSTOMER'),root=root,admin=True)[0]
    assert result.status_code==409,result.text
    with sessions() as db:assert claims_service.holds(db,pid)

def test_received_claim_can_be_resolved_with_single_admin_bound_confirmation(claims):
    target,_=claims;client,sessions,_,actor,_=target;_,pid,root,_=open_claim(target,received=True)
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    result,payload,headers=append(target,pid,'RESOLVE',dict(document_ids=[doc['id']],outcome='RELEASE',responsibility='CUSTOMER'),root=root,admin=True)
    assert result.status_code==200,result.text
    raw=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
    assert client.post(claim_path(pid,True)+'/events',content=raw,headers={k:v for k,v in headers.items() if k!='X-Finance-Confirmation'}).status_code==403
    changed=payload|dict(reason='Nội dung thay đổi sau xác thực TEST')
    assert client.post(claim_path(pid,True)+'/events',content=json.dumps(changed,ensure_ascii=False,separators=(',',':')).encode(),headers=headers).status_code==403
    with sessions() as db:assert not claims_service.holds(db,pid) and db.scalar(select(func.count()).select_from(SellerSettlement))==0

def test_late_customer_receipt_keeps_claim_hold_until_admin_resolves(claims):
    target,_=claims;client,sessions,_,actor,_=target;_,pid,root,_=open_claim(target,'NOT_RECEIVED')
    state=client.get(path(pid)).json();assert 'RECEIVE_DISPUTED' in state['actions']
    receipt,_=action(client,pid,'RECEIVE_DISPUTED',handoff_event_id=state['handoff_event_id'],receipt_lines=state['receipt_lines'])
    assert receipt.status_code==200,receipt.text
    assert receipt.json()['shipment']['state']=='DISPUTED'
    with sessions() as db:assert claims_service.holds(db,pid)
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    resolved=append(target,pid,'RESOLVE',dict(document_ids=[doc['id']],outcome='RELEASE',responsibility='CARRIER'),root=root,admin=True)[0]
    assert resolved.status_code==200,resolved.text
    with sessions() as db:assert not claims_service.holds(db,pid)

def test_claim_doc_and_admin_routes_enforce_ownership_and_role(claims):
    target,_=claims;client,sessions,_,actor,_=target;_,pid,root,_=open_claim(target)
    doc,_=upload(target,pid)
    actor[0]=3
    forged=append(target,pid,'EVIDENCE',dict(document_ids=[doc['id']]),root=root)[0]
    assert forged.status_code==404
    with sessions.begin() as db:db.add(User(id=4,role='CUSTOMER',status='ACTIVE',full_name='Khách khác TEST',email='other-claim@example.invalid',password_hash='TEST no login'))
    actor[0]=4
    assert client.get(claim_path(pid)).status_code==404
    assert client.get(claim_path(pid)+'/documents/'+doc['id']).status_code==404
    actor[0]=2;assert client.get(claim_path(pid,True)).status_code==403
    assert client.post(claim_path(pid,True)+'/events',json=dict(action='RESOLVE',root_id=root,expected_revision=1,reason='Không được giả Admin',idempotency_key=uuid4().hex,
        details=dict(document_ids=[doc['id']],outcome='RELEASE',responsibility='CUSTOMER'))).status_code==403

@pytest.mark.parametrize('bad',['image','oversize','type','key'])
def test_invalid_documents_or_missing_key_do_not_create_rows(claims,monkeypatch,bad):
    target,_=claims;client,sessions,_,_,_=target;_,pid,_,_=open_claim(target)
    payload=dict(image=image(),idempotency_key=uuid4().hex)
    if bad=='image':payload['image']='not-valid-base64!'
    if bad=='oversize':payload['image']='A'*1400001
    if bad=='type':payload['image']=None
    if bad=='key':monkeypatch.setattr(settings,'seller_bank_encryption_key',SecretStr(''))
    result=client.post(claim_path(pid)+'/documents',json=payload)
    assert result.status_code==(503 if bad=='key' else 422),result.text
    with sessions() as db:assert db.scalar(select(func.count()).select_from(ExternalDocument))==0

def test_wrong_key_or_context_and_checksum_fail_closed(claims,monkeypatch):
    target,_=claims;client,sessions,_,_,_=target;_,pid,_,_=open_claim(target);doc,_=upload(target,pid)
    original=settings.seller_bank_encryption_key
    monkeypatch.setattr(settings,'seller_bank_encryption_key',SecretStr(Fernet.generate_key().decode()))
    assert client.get(claim_path(pid)+'/documents/'+doc['id']).status_code==503
    monkeypatch.setattr(settings,'seller_bank_encryption_key',original)
    with sessions.begin() as db:
        # Simulate historical storage corruption only on this admitted disposable fixture.
        db.execute(text('ALTER TABLE external_documents DISABLE TRIGGER protect_external_claim_document'))
        db.execute(text("UPDATE external_documents SET sha256=:sha WHERE id=:id"),dict(sha='0'*64,id=doc['id']))
        db.execute(text('ALTER TABLE external_documents ENABLE TRIGGER protect_external_claim_document'))
    assert client.get(claim_path(pid)+'/documents/'+doc['id']).status_code==503

def test_document_quota_is_serialized_between_two_uploaders(claims):
    from concurrent.futures import ThreadPoolExecutor
    target,_=claims;client,sessions,_,actor,_=target;_,pid,_,_=open_claim(target)
    for _ in range(19):upload(target,pid)
    actor[0]=3
    def write(_):return client.post(claim_path(pid)+'/documents',json=dict(image=image(),idempotency_key=uuid4().hex)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(write,range(2)))
    assert sorted(statuses)==[200,409]
    with sessions() as db:assert db.scalar(select(func.count()).select_from(ExternalDocument))==20

def test_partial_returns_keep_each_verified_report_and_reject_overreturn(claims):
    from app.models import CartItem
    target,bid=claims;client,sessions,_,actor,_=target
    with sessions.begin() as db:db.scalar(select(CartItem)).quantity=2
    _,pid,root,lines=open_claim(target)
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    assert append(target,pid,'AUTHORIZE_RETURN',dict(document_ids=[doc['id']],lines=lines),root=root,admin=True)[0].status_code==200
    verified_ids=[]
    for condition in ('GOOD','DAMAGED'):
        actor[0]=3;returned=[dict(order_item_id=lines[0]['order_item_id'],batch_id=bid,quantity=1,condition=condition)]
        report=append(target,pid,'REPORT_RETURN',dict(document_ids=[doc['id']],return_lines=returned),root=root)[0];assert report.status_code==200,report.text
        actor[0]=1
        verified=append(target,pid,'VERIFY_RETURN',dict(document_ids=[doc['id']],return_lines=returned,report_event_id=report.json()['event_id']),root=root,admin=True)[0]
        assert verified.status_code==200,verified.text;verified_ids.append(verified.json()['event_id'])
    actor[0]=3;extra=append(target,pid,'REPORT_RETURN',dict(document_ids=[doc['id']],return_lines=returned),root=root)[0]
    assert extra.status_code==409,extra.text
    with sessions() as db:
        evidence=[db.get(ExternalClaimEvent,id) for id in verified_ids]
        assert [event.details['return_lines'][0]['condition'] for event in evidence]==['GOOD','DAMAGED']
        assert db.get(InventoryBatch,bid).available_quantity==18

def test_claim_events_stale_revision_replay_and_notifications_are_atomic(claims):
    from app.admin_operations_models import OperationNotification
    target,_=claims;client,sessions,_,_,_=target;_,pid,root,_=open_claim(target);doc,_=upload(target,pid)
    stale=append(target,pid,'EVIDENCE',dict(document_ids=[doc['id']]),root=root,expected_revision=0)[0]
    assert stale.status_code==409
    response,payload,headers=append(target,pid,'EVIDENCE',dict(document_ids=[doc['id']]),root=root);assert response.status_code==200
    repeat=client.post(claim_path(pid)+'/events',content=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode(),headers=headers)
    assert repeat.status_code==200 and repeat.json()['replayed']
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(ExternalClaimEvent))==2
        assert db.scalar(select(func.count()).select_from(OperationNotification).where(OperationNotification.external_claim_event_id.is_not(None)))==2

@pytest.mark.parametrize('weak',['trigger','insert','function','sequence'])
def test_unprotected_schema_stays_read_only_and_rejects_claim_writes(claims,weak):
    target,_=claims;client,sessions,_,_,_=target;_,pid,root,_=open_claim(target);doc,_=upload(target,pid)
    with sessions.begin() as db:
        if weak=='trigger':db.execute(text('ALTER TABLE external_claim_events DISABLE TRIGGER protect_external_claim'))
        if weak=='insert':db.execute(text('REVOKE INSERT ON external_claim_events FROM flower_commercial_api'))
        if weak=='function':db.execute(text('REVOKE EXECUTE ON FUNCTION protect_external_claim() FROM flower_commercial_api'))
        if weak=='sequence':db.execute(text('DROP SEQUENCE external_claim_events_id_seq CASCADE'))
    state=client.get(claim_path(pid));assert state.status_code==200 and state.json()['business_write_allowed'] is False
    response=append(target,pid,'EVIDENCE',dict(document_ids=[doc['id']]),root=root)[0]
    assert response.status_code==503

def verified_return(target,bid,condition='GOOD'):
    client,_,_,actor,_=target;_,pid,root,lines=open_claim(target)
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    assert append(target,pid,'AUTHORIZE_RETURN',dict(document_ids=[doc['id']],lines=lines),root=root,admin=True)[0].status_code==200
    actor[0]=3;rows=[dict(**lines[0],batch_id=bid,condition=condition)]
    reported=append(target,pid,'REPORT_RETURN',dict(document_ids=[doc['id']],return_lines=rows),root=root)[0];assert reported.status_code==200,reported.text
    actor[0]=1
    checked=append(target,pid,'VERIFY_RETURN',dict(document_ids=[doc['id']],return_lines=rows,report_event_id=reported.json()['event_id']),root=root,admin=True)[0]
    assert checked.status_code==200,checked.text
    return pid,lines[0]['order_item_id'],checked.json()['event_id']

@pytest.mark.parametrize('condition',['GOOD','DAMAGED','EXPIRED','UNSALEABLE'])
def test_verified_physical_return_uses_original_movement_writer_once(claims,condition):
    target,bid=claims;client,sessions,_,actor,_=target;pid,item,proof=verified_return(target,bid,condition)
    actor[0]=3;payload=dict(batch_id=bid,quantity=1,external_inspection_event_id=proof,condition=condition,evidence=f'INSPECTION-{proof}')
    url=f'/api/v1/seller/inventory-costing/1/returns/{item}';headers={'Idempotency-Key':uuid4().hex}
    moved=client.post(url,json=payload,headers=headers);assert moved.status_code==200,moved.text
    assert client.post(url,json=payload,headers=headers).json()==moved.json()
    assert client.post(url,json=payload,headers={'Idempotency-Key':uuid4().hex}).status_code==409
    with sessions() as db:
        batch=db.get(InventoryBatch,bid)
        assert batch.available_quantity==(20 if condition=='GOOD' else 19) and batch.wasted_quantity==(0 if condition=='GOOD' else 1)
        row=db.execute(text('SELECT action,quantity,external_inspection_event_id FROM inventory_movements')).one()
        assert row==('RETURN' if condition=='GOOD' else 'RETURN_WASTE',1,proof)
        assert db.scalar(text('SELECT quantity FROM inventory_issues'))==1
        assert claims_service.holds(db,pid) and db.scalar(select(func.count()).select_from(WalletTransaction))==0

def test_unverified_report_wrong_condition_and_wrong_actor_cannot_restock(claims):
    target,bid=claims;client,sessions,_,actor,_=target;pid,item,proof=verified_return(target,bid,'DAMAGED')
    payload=dict(batch_id=bid,quantity=1,external_inspection_event_id=proof,condition='GOOD',evidence='BAD-DISPOSITION')
    url=f'/api/v1/seller/inventory-costing/1/returns/{item}'
    actor[0]=3;assert client.post(url,json=payload,headers={'Idempotency-Key':uuid4().hex}).status_code==409
    payload['condition']='DAMAGED';payload['external_inspection_event_id']=proof-1
    assert client.post(url,json=payload,headers={'Idempotency-Key':uuid4().hex}).status_code==409
    actor[0]=2;payload['external_inspection_event_id']=proof
    assert client.post(url,json=payload,headers={'Idempotency-Key':uuid4().hex}).status_code==403
    with sessions() as db:assert db.scalar(text('SELECT count(*) FROM inventory_movements'))==0 and db.get(InventoryBatch,bid).available_quantity==19

@pytest.mark.parametrize('setting,value',[('seller_finance_enabled',False),('financial_reconciliation_enabled',False),('commercial_finance_approval_mode','MULTI_ADMIN')])
def test_admin_readiness_matches_writer_prerequisites(claims,monkeypatch,setting,value):
    target,_=claims;client,_,_,actor,_=target;_,pid,root,_=open_claim(target);doc,_=upload(target,pid);actor[0]=1
    monkeypatch.setattr(settings,setting,value)
    state=client.get(claim_path(pid,True));assert state.status_code==200
    assert state.json()['business_write_allowed'] is False and state.json()['cases'][0]['actions']==[]
    from app.api.external_claims import ClaimEventIn
    with pytest.raises(Exception) as rejected:
        with target[1]() as db:claims_service.event(db,db.get(User,1),pid,ClaimEventIn(action='EVIDENCE',root_id=root,expected_revision=1,
            reason='Điều kiện chưa sẵn sàng TEST',idempotency_key=uuid4().hex,details=dict(document_ids=[doc['id']])),admin=True)
    assert getattr(rejected.value,'status_code',None)==503

def test_disabled_return_truncate_fence_blocks_inventory_write(claims):
    target,bid=claims;client,sessions,_,actor,_=target;_,item,proof=verified_return(target,bid);actor[0]=3
    with sessions.begin() as db:db.execute(text('ALTER TABLE inventory_movements DISABLE TRIGGER external_inventory_movement_truncate'))
    response=client.post(f'/api/v1/seller/inventory-costing/1/returns/{item}',json=dict(batch_id=bid,quantity=1,external_inspection_event_id=proof,condition='GOOD',evidence='PARTIAL-SCHEMA'),headers={'Idempotency-Key':uuid4().hex})
    assert response.status_code==503
    with sessions() as db:assert db.get(InventoryBatch,bid).available_quantity==19 and db.scalar(text('SELECT count(*) FROM inventory_movements'))==0

def test_two_return_requests_cannot_exceed_verified_quantity(claims):
    from concurrent.futures import ThreadPoolExecutor
    target,bid=claims;client,sessions,_,actor,_=target;_,item,proof=verified_return(target,bid);actor[0]=3
    payload=dict(batch_id=bid,quantity=1,external_inspection_event_id=proof,condition='GOOD',evidence='CONCURRENT-RETURN')
    def write(_):return client.post(f'/api/v1/seller/inventory-costing/1/returns/{item}',json=payload,headers={'Idempotency-Key':uuid4().hex}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(write,range(2)))
    assert sorted(statuses)==[200,409]
    with sessions() as db:assert db.get(InventoryBatch,bid).available_quantity==20 and db.scalar(text('SELECT count(*) FROM inventory_movements'))==1

def test_movement_insert_failure_rolls_back_batch_change(claims):
    target,bid=claims;client,sessions,_,actor,_=target;_,item,proof=verified_return(target,bid);actor[0]=3
    with sessions.begin() as db:
        db.execute(text("CREATE FUNCTION fixture_reject_return() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Fixture interrupted movement'; END $$"))
        db.execute(text('CREATE TRIGGER fixture_reject_return BEFORE INSERT ON inventory_movements FOR EACH ROW EXECUTE FUNCTION fixture_reject_return()'))
    try:
        with pytest.raises(Exception,match='Fixture interrupted movement'):
            client.post(f'/api/v1/seller/inventory-costing/1/returns/{item}',json=dict(batch_id=bid,quantity=1,external_inspection_event_id=proof,condition='GOOD',evidence='ROLLBACK-TEST'),headers={'Idempotency-Key':uuid4().hex})
        with sessions() as db:assert db.get(InventoryBatch,bid).available_quantity==19 and db.scalar(text('SELECT count(*) FROM inventory_movements'))==0
    finally:
        with sessions.begin() as db:db.execute(text('DROP TRIGGER fixture_reject_return ON inventory_movements'));db.execute(text('DROP FUNCTION fixture_reject_return()'))

def test_runtime_claim_and_document_history_and_return_proofs_are_protected(claims):
    from test_marketplace_postgres_migrations import script
    target,bid=claims;_,sessions,_,_,_=target;pid,item,proof=verified_return(target,bid)
    with sessions() as db:
        for table,column in [('external_claim_events','reason'),('external_documents','sha256'),('inventory_movements','quantity')]:
            for query in (f'UPDATE {table} SET {column}={column}',f'DELETE FROM {table}',f'TRUNCATE {table} CASCADE'):
                with pytest.raises(Exception,match='permission denied'):
                    db.execute(text('SET LOCAL ROLE flower_commercial_api'));db.execute(text(query))
                db.rollback()
        with pytest.raises(Exception,match='history'):script(db,'20261215_external_claims.down.sql')
        db.rollback()
        db.execute(text('GRANT SELECT ON inventory_movements,inventory_issues,external_claim_events,external_shipments,users,seller_orders,order_items,sellers,orders TO flower_commercial_api'))
        db.commit()
        for values in (dict(actor=2,condition='GOOD',event=proof),dict(actor=3,condition='DAMAGED',event=proof),dict(actor=3,condition='GOOD',event=proof-1)):
            with pytest.raises(Exception,match='Verified external inspection|differs from verified'):
                db.execute(text('SET LOCAL ROLE flower_commercial_api'))
                db.execute(text("INSERT INTO inventory_movements(batch_id,actor_id,order_item_id,action,quantity,evidence_ref,request_key,disposition,external_inspection_event_id) VALUES(:batch,:actor,:item,'RETURN',1,'FORGED-TEST',:key,:condition,:event)"),dict(batch=bid,item=item,key=uuid4().hex,**values))
            db.rollback()

def test_good_inspection_later_expiry_records_waste_without_relisting_or_double_return(claims):
    from datetime import timedelta
    from app.services.inventory_service import business_date
    target,bid=claims;client,sessions,_,actor,_=target;pid,item,proof=verified_return(target,bid,'GOOD');actor[0]=3
    with sessions.begin() as db:db.get(InventoryBatch,bid).expires_at=business_date()-timedelta(days=1)
    with sessions() as db:
        with pytest.raises(Exception,match='Expired or closed stock'):
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.execute(text("INSERT INTO inventory_movements(batch_id,actor_id,order_item_id,action,quantity,evidence_ref,request_key,disposition,external_inspection_event_id) VALUES(:batch,3,:item,'RETURN',1,'EXPIRED-FORGE',:key,'GOOD',:proof)"),dict(batch=bid,item=item,key=uuid4().hex,proof=proof))
        db.rollback()
    state=client.get(claim_path(pid)).json();assert state['physical_returns'][0]['record_condition']=='EXPIRED'
    body=dict(batch_id=bid,quantity=1,external_inspection_event_id=proof,condition='GOOD',evidence='LATE-EXPIRED-RETURN')
    headers={'Idempotency-Key':uuid4().hex};url=f'/api/v1/seller/inventory-costing/1/returns/{item}'
    response=client.post(url,json=body,headers=headers);assert response.status_code==200,response.text
    assert client.post(url,json=body,headers=headers).json()==response.json()
    assert client.post(url,json=body,headers={'Idempotency-Key':uuid4().hex}).status_code==409
    with sessions() as db:
        batch=db.get(InventoryBatch,bid);assert batch.available_quantity==19 and batch.wasted_quantity==1
        assert db.get(ExternalClaimEvent,proof).details['return_lines'][0]['condition']=='GOOD'
        assert db.execute(text('SELECT action,disposition,quantity FROM inventory_movements')).one()==('RETURN_WASTE','EXPIRED',1)

def test_good_return_replay_after_expiry_keeps_original_movement(claims):
    from datetime import timedelta
    from app.services.inventory_service import business_date
    target,bid=claims;client,sessions,_,actor,_=target;_,item,proof=verified_return(target,bid,'GOOD');actor[0]=3
    body=dict(batch_id=bid,quantity=1,external_inspection_event_id=proof,condition='GOOD',evidence='GOOD-THEN-EXPIRED')
    headers={'Idempotency-Key':uuid4().hex};url=f'/api/v1/seller/inventory-costing/1/returns/{item}'
    before=client.post(url,json=body,headers=headers);assert before.status_code==200,before.text
    with sessions.begin() as db:db.get(InventoryBatch,bid).expires_at=business_date()-timedelta(days=1)
    assert client.post(url,json=body,headers=headers).json()==before.json()
    with sessions() as db:assert db.execute(text('SELECT action,disposition,quantity FROM inventory_movements')).one()==('RETURN','GOOD',1)

def test_existing_2581_schema_history_upgrades_and_accepts_late_receipt(claims):
    from pathlib import Path
    from test_marketplace_postgres_migrations import script
    target,_=claims;client,sessions,_,actor,_=target;_,pid=setup_order(target);handoff(target,pid)
    old=(Path(__file__).parent/'fixtures/external_lifecycle_2581b5e.sql').read_text(encoding='utf-8')
    with sessions.begin() as db:
        before=db.execute(text('SELECT id,parcel_id,actor_id,action,state,receipt_json::text,created_at FROM external_shipment_events ORDER BY id')).all()
        db.execute(text('\n'.join(line for line in old.splitlines() if line not in {'BEGIN;','COMMIT;'})))
        # CREATE IF NOT EXISTS cannot replace an installed2581CHECK: install its actual old contract.
        db.execute(text("ALTER TABLE external_shipment_events DROP CONSTRAINT external_shipment_events_action_check; ALTER TABLE external_shipment_events ADD CONSTRAINT external_shipment_events_action_check CHECK(action IN ('CONFIRM','PREPARE','PACK','HANDOFF','REPORT_DELIVERED','REPORT_FAILED','REPORT_RETURNED','RECEIVE','DISPUTE')); ALTER TABLE external_shipment_events DROP CONSTRAINT ck_external_event_receipt; ALTER TABLE external_shipment_events ADD CONSTRAINT ck_external_event_receipt CHECK((action='RECEIVE')=(receipt_json IS NOT NULL))"))
        script(db,'20261215_external_lifecycle.up.sql');script(db,'20261215_external_claims.up.sql')
        assert db.execute(text('SELECT id,parcel_id,actor_id,action,state,receipt_json::text,created_at FROM external_shipment_events ORDER BY id')).all()==before
    actor[0]=2;assert action(client,pid,'DISPUTE')[0].status_code==200
    state=client.get(path(pid)).json()
    result,_=action(client,pid,'RECEIVE_DISPUTED',handoff_event_id=state['handoff_event_id'],receipt_lines=state['receipt_lines'])
    assert result.status_code==200 and result.json()['shipment']['state']=='DISPUTED',result.text

@pytest.mark.skipif(__import__('os').getenv('FLOWER_CLAIMS_BROWSER')!='1',reason='Requires isolated HTTP/browser bridge; run external-claims-browser, no LIVE target')
def test_browser_real_api_fixture(claims):
    from pathlib import Path
    import threading,time
    import uvicorn
    from fastapi import Depends,Request,HTTPException
    from app.auth import current_user,_session_from_token
    from app.api import routes
    target,bid=claims;client,sessions,_,actor,_=target
    oid,pid=setup_order(target);handoff(target,pid)
    # Real application routers and PostgreSQL. Only auth transport and provider availability are TEST adapters.
    client.app.include_router(routes.router,prefix='/api/v1')
    from app.api.external_shipping import router as shipping_router
    client.app.include_router(shipping_router,prefix='/api/v1')
    def authenticated(request:Request):
        try:uid,version=_session_from_token(request.headers.get('Authorization','').removeprefix('Bearer '))
        except ValueError:raise HTTPException(401,'Phiên TEST không hợp lệ.') from None
        with sessions() as db:
            user=db.get(User,uid)
            if not user or user.status!='ACTIVE' or user.session_version!=version:raise HTTPException(401,'Phiên TEST đã thay đổi.')
            return user
    client.app.dependency_overrides[current_user]=authenticated
    @client.app.get('/api/v1/admin/finance/approval-policy')
    def policy(user=Depends(current_user)):
        if user.role!='ADMIN':raise HTTPException(403,'Cần Admin.')
        return dict(single_admin=finance_approval.single_admin(),limit_vnd=settings.commercial_finance_transaction_limit_vnd)
    @client.app.post('/api/v1/admin/finance/confirmation')
    def confirm(payload:finance_approval.ConfirmOperationIn,response:Response,user=Depends(current_user)):
        return finance_approval.issue_confirmation(payload,user,response)
    server=uvicorn.Server(uvicorn.Config(client.app,host='127.0.0.1',port=8188,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    root=Path('/evidence')
    try:
        for _ in range(100):
            if server.started:break
            time.sleep(.05)
        assert server.started
        (root/'browser-ready.json').write_text(json.dumps(dict(order_id=oid,parcel_id=pid,batch_id=bid,nonbatch=bid is None)),encoding='utf-8')
        deadline=time.monotonic()+200
        while not (root/'browser-result.json').exists():
            assert time.monotonic()<deadline,'Browser bridge timed out';time.sleep(.2)
        assert json.loads((root/'browser-result.json').read_text())['exit_code']==0
        with sessions() as db:
            verified=db.scalar(select(ExternalClaimEvent).where(ExternalClaimEvent.action=='VERIFY_RETURN'))
            assert verified and verified.details['return_lines'][0]['condition']=='DAMAGED'
            if bid is None:
                assert db.execute(text('SELECT quantity,condition,stock_delta FROM external_nonbatch_returns')).one()==(1,'DAMAGED',0)
                assert db.scalar(text('SELECT count(*) FROM inventory_movements'))==0
            else:
                assert db.scalar(text("SELECT count(*) FROM inventory_movements WHERE action='RETURN_WASTE'"))==1
                assert db.get(InventoryBatch,bid).wasted_quantity==1
            assert db.scalar(select(func.count()).select_from(WalletTransaction))==db.scalar(select(func.count()).select_from(SellerSettlement))==0
    finally:server.should_exit=True;thread.join(timeout=5)
