"""Original-channel carrier refunds and Seller entitlement on real isolated PG TEST."""
import json
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import pytest
from fastapi import Response,Request
from sqlalchemy import select,func,text
from app.database import get_db
from app.models import User,Seller,SellerOrder,Order,FinancialCase,SellerSettlement,WalletTransaction,InventoryBatch
from app.api import seller_finance as api
from app.services import finance_approval,seller_finance_service as finance,financial_reconciliation as reconcile
from test_external_claims import claims,upload,image,append,open_claim
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle,setup_order,handoff,action,path
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog

@pytest.fixture
def carrier_finance(claims,tmp_path,monkeypatch):
    from test_marketplace_postgres_migrations import script
    target,bid=claims;client,sessions,engine,actor,base=target
    migrations=Path(__file__).resolve().parents[1]/'migrations'
    client.app.include_router(api.router,prefix="/api/v1")
    from app.api.commercial_mis import router as mis_router
    client.app.include_router(mis_router,prefix="/api/v1")
    monkeypatch.setattr(api,'_MEDIA_DIR',tmp_path)
    raw=['commercial_voucher_funding_refunds','commercial_parcel_subsidy_commission',
         'commercial_voucher_item_funding','commercial_voucher_funding_drafts']
    with sessions.begin() as db:
        # Claims owns genuine checkout-funding prerequisites for unit decisions.
        for table in raw:assert db.scalar(text('SELECT to_regclass(:table)'),dict(table='public.'+table))
        # Install real pre-existing ledger/history guards, not weaker ORM substitutes.
        source=(migrations/'20261124_seller_finance_delivery_calendar.up.sql').read_text()
        ledger=source[source.index('CREATE FUNCTION reject_seller_finance_ledger_mutation()'):].replace('COMMIT;','').replace('CREATE FUNCTION','CREATE OR REPLACE FUNCTION')
        for name,table in [('seller_wallet_entries_append_only','wallet_transactions'),('seller_finance_events_append_only','seller_finance_events')]:db.execute(text('DROP TRIGGER IF EXISTS '+name+' ON '+table))
        db.execute(text(ledger))
        script(db,'20261205_commercial_single_admin_decision.up.sql')
        db.execute(text('CREATE TRIGGER financial_case_history_guard BEFORE UPDATE OR DELETE ON financial_cases FOR EACH ROW EXECUTE FUNCTION protect_financial_case_history()'))
        db.execute(text('CREATE TRIGGER seller_obligations_append_only BEFORE UPDATE OR DELETE ON seller_obligation_entries FOR EACH ROW EXECUTE FUNCTION reject_seller_finance_ledger_mutation()'))
        db.execute(text('GRANT SELECT ON ALL TABLES IN SCHEMA public TO flower_commercial_api'))
        db.execute(text('GRANT UPDATE(status) ON users TO flower_commercial_api'))
        # Existing full-cancel voucher reservation release; no ownership switch
        # or permission to rewrite financial/ledger history. Disposable TEST only.
        db.execute(text('GRANT UPDATE(used_count) ON vouchers TO flower_commercial_api'))
        db.execute(text('GRANT DELETE ON voucher_redemptions TO flower_commercial_api'))
        db.execute(text('GRANT UPDATE(inventory_reservation) ON order_items TO flower_commercial_api'))
        db.execute(text('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO flower_commercial_api'))
        db.execute(text('GRANT INSERT ON financial_cases,seller_finance_events,seller_settlements,wallets,wallet_transactions,seller_obligation_entries,commercial_voucher_funding_refunds TO flower_commercial_api'))
        db.execute(text('GRANT UPDATE ON financial_cases,orders,payments,seller_orders,wallets,inventory_batches,product_variants TO flower_commercial_api'))
        script(db,'20261215_external_finance.up.sql');script(db,'20261215_external_finance.up.sql')
    original=client.app.dependency_overrides[get_db]
    def runtime(request:Request):
        with sessions() as db:
            if request.url.path.startswith("/api/v1/admin/finance/"):db.execute(text("SET LOCAL ROLE flower_commercial_api"))
            yield db
    client.app.dependency_overrides[get_db]=runtime
    try:yield target,bid
    finally:
        client.app.dependency_overrides[get_db]=original
        with sessions.begin() as db:
            db.execute(text('DROP TABLE external_refund_verifications'))
            for name in raw:db.execute(text('DROP TABLE '+name))

def confirmed(target,url,payload):
    client,sessions,_,actor,_=target
    raw=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode();key=uuid4().hex
    with sessions() as db:
        token=finance_approval.issue_confirmation(finance_approval.ConfirmOperationIn(password='Synthetic-stepup-test-only',
            path=url.removeprefix("/api/v1"),fingerprint=sha256(raw).hexdigest(),idempotency_key=key),db.get(User,actor[0]),Response())['confirmation']
    headers={'Content-Type':'application/json','Idempotency-Key':key,'X-Finance-Confirmation':token}
    return client.post(url,content=raw,headers=headers),raw,headers

def delivered(target):
    client,_,_,actor,_=target;oid,pid=setup_order(target);handoff(target,pid);actor[0]=2
    view=client.get(path(pid)).json()
    result,_=action(client,pid,'RECEIVE',handoff_event_id=view['handoff_event_id'],receipt_lines=view['receipt_lines'])
    assert result.status_code==200,result.text
    return oid,pid

def settle(target,pid,cost=55000):
    client,_,_,actor,_=target;actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    payload=dict(custody='PLATFORM',evidence_ref='external-doc:'+doc['id'],shipping_cost=cost,confirmed_amount=460000)
    return confirmed(target,f'/api/v1/admin/finance/settlements/{pid}',payload)

def submit(target,pid,**patch):
    client,_,_,actor,_=target;actor[0]=1
    body=dict(kind='REFUND',reason='CUSTOMER_RETURN',evidence_ref='carrier-case-test',goods=400000,freight=60000,
        seller_share=0,seller_freight_share=0,cancel_unfulfilled=True,channel='PAYOS',funded_by='PLATFORM')|patch
    key=uuid4().hex;result=client.post(f'/api/v1/admin/finance/parcels/{pid}/reconciliation',json=body,headers={'Idempotency-Key':key})
    return result,body,key

def decision(target,cid,status,amount,**patch):
    payload=dict(status=status,reason='EVIDENCE_VERIFIED',evidence_ref='carrier-decision-test',verified_amount=amount)|patch
    return confirmed(target,f'/api/v1/admin/finance/reconciliation/{cid}/decision',payload)

def apply(target,cid,amount):
    approved=decision(target,cid,'APPROVED',amount)[0];assert approved.status_code==200,approved.text
    applied,raw,headers=decision(target,cid,'APPLIED',amount,movement_ref='test-refund-'+uuid4().hex,transfer_image=image())
    assert applied.status_code==200,applied.text
    return applied,raw,headers

def test_verified_receipt_freight_is_seller_payable_not_commission_or_driver(carrier_finance):
    target,_=carrier_finance;client,sessions,_,actor,_=target;_,pid=delivered(target)
    result,raw,headers=settle(target,pid);assert result.status_code==200,result.text
    assert client.post(f'/api/v1/admin/finance/settlements/{pid}',content=raw,headers=headers).status_code==200
    with sessions() as db:
        row=db.get(SellerSettlement,pid)
        assert (row.goods,row.commission,row.shipping_charge,row.shipping_cost,row.seller_net,row.credit)==(400000,20000,60000,55000,380000,440000)
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==1
        assert finance.available(db,db.scalar(select(WalletTransaction.wallet_id)))==440000
        summary=finance.seller_summary(db,db.get(Seller,1))
        assert Decimal(summary['recognized_net'])==440000 and Decimal(summary['recognized_outside_platform'])==0
        assert Decimal(summary['reconciliation_difference'])==0
        from app.api.commercial_mis import _finance_rows,_finance_summary
        from datetime import date,timedelta
        today=date.today();rows=_finance_rows(db,today-timedelta(days=1),today+timedelta(days=2))
        assert len(rows)==1
        row=rows[0];summary=_finance_summary(rows)
        assert Decimal(row['seller_freight_vnd'])==60000 and Decimal(row['shipping_cost_vnd'])==55000
        assert Decimal(row['gross_platform_profit_vnd'])==Decimal(row['gross_profit_after_refunds_vnd'])==20000
        assert Decimal(summary['platform_revenue_vnd'])==20000 and Decimal(summary['shipping_revenue_vnd'])==0
        assert Decimal(summary['seller_revenue_settled_vnd'])==440000
    from datetime import date,timedelta
    import csv,io
    today=date.today();query=dict(start=(today-timedelta(days=1)).isoformat(),end=(today+timedelta(days=2)).isoformat())
    report=client.get('/api/v1/admin/mis/finance',params=query);assert report.status_code==200,report.text
    data=report.json()
    assert sum(Decimal(row['platform_revenue_vnd']) for row in data['trends'])==20000
    assert sum(Decimal(row['shipping_revenue_vnd']) for row in data['trends'])==0
    assert sum(Decimal(row['seller_net_vnd']) for row in data['trends'])==440000
    export=client.get('/api/v1/admin/mis/finance',params=query|dict(format='csv'));assert export.status_code==200,export.text
    csvrow=list(csv.DictReader(io.StringIO(export.text.lstrip('\ufeff'))))[0]
    assert Decimal(csvrow['Doanh thu phí giao nền tảng VND'])==0 and Decimal(csvrow['Cước còn thuộc Seller VND'])==60000
    assert Decimal(csvrow['Lãi gộp VND'])==20000

def test_pre_handoff_full_original_refund_releases_same_stock_once(carrier_finance):
    target,bid=carrier_finance;client,sessions,_,actor,_=target;oid,pid=setup_order(target)
    submitted,body,key=submit(target,pid);assert submitted.status_code==201,submitted.text
    cid=submitted.json()['id']
    assert client.post(f'/api/v1/admin/finance/parcels/{pid}/reconciliation',json=body,headers={'Idempotency-Key':key}).json()['id']==cid
    result,raw,headers=apply(target,cid,460000)
    assert client.post(f'/api/v1/admin/finance/reconciliation/{cid}/decision',content=raw,headers=headers).status_code==200
    with sessions() as db:
        assert db.get(Order,oid).payment_status=='REFUNDED' and db.get(SellerOrder,pid).status=='CANCELLED'
        assert db.get(InventoryBatch,bid).available_quantity==20
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0
        row=db.get(FinancialCase,cid)
        assert row.outcome['refund_destination']=='ORIGINAL' and row.outcome['amount']=='460000.00'

@pytest.mark.parametrize('patch',[dict(freight=59999),dict(goods=399999),dict(seller_share=1),dict(seller_freight_share=1),dict(channel='WALLET'),dict(funded_by='SELLER')])
def test_pre_handoff_policy_rejects_partial_fees_and_unsupported_money_paths(carrier_finance,patch):
    target,_=carrier_finance;_,sessions,_,_,_=target;_,pid=setup_order(target)
    result,_,_=submit(target,pid,**patch);assert result.status_code==409,result.text
    with sessions() as db:assert db.scalar(select(func.count()).select_from(FinancialCase))==0

def test_seller_report_or_dispute_cannot_release_finance(carrier_finance):
    target,_=carrier_finance;client,sessions,_,actor,_=target;_,pid=setup_order(target);handoff(target,pid)
    assert action(client,pid,'REPORT_DELIVERED')[0].status_code==200
    result,_,_=settle(target,pid);assert result.status_code==409,result.text
    with sessions() as db:assert db.scalar(select(func.count()).select_from(SellerSettlement))==0

def freight_resolution(target,*,settled=False):
    client,sessions,_,actor,_=target
    if settled:
        oid,pid=delivered(target)
        result,_,_=settle(target,pid);assert result.status_code==200,result.text
        actor[0]=2;assert action(client,pid,'DISPUTE')[0].status_code==200
        lines=client.get(path(pid)).json()['receipt_lines']
        opened=append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=lines,document_ids=[]))[0]
        assert opened.status_code==200,opened.text
        root=opened.json()['event_id']
    else:oid,pid,root,_=open_claim(target,received=True)
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    result=append(target,pid,'RESOLVE',dict(document_ids=[doc['id']],outcome='REFUND_AUTHORIZED',responsibility='CARRIER',goods_vnd=0,freight_vnd=60000),root=root,admin=True)[0]
    assert result.status_code==200,result.text
    return oid,pid,result.json()['event_id'],doc

@pytest.mark.parametrize('settled',[False,True])
def test_freight_refund_before_or_after_settlement_has_same_liability_and_platform_profit(carrier_finance,settled):
    from app.services import external_claims,external_finance
    from app.api.commercial_mis import _finance_rows,_finance_summary
    from datetime import date,timedelta
    target,_=carrier_finance;client,sessions,_,actor,_=target
    oid,pid,rid,doc=freight_resolution(target,settled=settled)
    result,_,_=submit(target,pid,goods=0,freight=60000,seller_freight_share=60000,cancel_unfulfilled=False,external_resolution_id=rid)
    assert result.status_code==201,result.text
    cid=result.json()['id'];apply(target,cid,60000)
    with sessions() as db:
        assert not external_claims.holds(db,pid)
        assert external_finance.remaining(db,db.get(SellerOrder,pid))==(400000,0)
    if not settled:
        actor[0]=1
        result,_,_=confirmed(target,f'/api/v1/admin/finance/settlements/{pid}',dict(custody='PLATFORM',evidence_ref='external-doc:'+doc['id'],shipping_cost=55000,confirmed_amount=460000))
        assert result.status_code==200,result.text
    with sessions() as db:
        assert db.get(Order,oid).payment_status=='PARTIALLY_REFUNDED'
        assert finance.available(db,db.scalar(select(WalletTransaction.wallet_id).limit(1)))==380000
        assert Decimal(finance.seller_summary(db,db.get(Seller,1))['reconciliation_difference'])==0
        assert reconcile.audit_seller_ledger(db,db.get(Seller,1))['verified']
        today=date.today();rows=_finance_rows(db,today-timedelta(days=1),today+timedelta(days=2));summary=_finance_summary(rows)
        assert Decimal(rows[0]['seller_revenue_after_refunds_vnd'])==380000
        assert Decimal(summary['gross_profit_after_refunds_vnd'])==20000
        assert Decimal(summary['refunds_vnd'])==60000

def test_freight_refund_missing_recovery_or_authorization_does_not_change_money(carrier_finance):
    target,_=carrier_finance;_,sessions,_,_,_=target;_,pid,rid,_=freight_resolution(target)
    for patch in [dict(seller_freight_share=0),dict(external_resolution_id=rid+100),dict(freight=60001,seller_freight_share=60001)]:
        result,_,_=submit(target,pid,**(dict(goods=0,freight=60000,seller_freight_share=60000,cancel_unfulfilled=False,external_resolution_id=rid)|patch))
        assert result.status_code==409,result.text
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(FinancialCase))==0
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0

def test_multi_shop_filtered_mis_keeps_complete_payment_allocation(carrier_finance):
    from app.models import Cart,CartItem,ProductVariant
    from test_external_shipping_tariffs import body
    from app.api.commercial_mis import _finance_rows
    from datetime import date,timedelta
    target,_=carrier_finance;client,sessions,_,actor,base=target
    actor[0]=3
    tariff=client.post('/seller/shops/2/external-tariffs',json=body(origin_code='79',destination_code='79',carrier='GHN',divisor=5000))
    assert tariff.status_code==200,tariff.text
    with sessions.begin() as db:
        db.get(ProductVariant,3).shipping_method='EXTERNAL'
        db.add(CartItem(cart_id=db.scalar(select(Cart.id)),product_id=2,variant_id=3,quantity=1))
    base['external_tariffs']['2']=tariff.json()['id']
    oid,pid=setup_order(target)
    with sessions() as db:
        assert db.get(Order,oid).total_amount==1330000
        today=date.today();args=(db,today-timedelta(days=1),today+timedelta(days=2))
        rows=_finance_rows(*args);a=_finance_rows(*args,shop_id=1);b=_finance_rows(*args,shop_id=2)
        actual={row['shop_id']:Decimal(row['collected_allocated_vnd']) for row in rows}
        assert actual=={1:Decimal(460000),2:Decimal(870000)}
        assert Decimal(a[0]['collected_allocated_vnd'])==actual[1]
        assert Decimal(b[0]['collected_allocated_vnd'])==actual[2]

def test_goods_refund_after_handoff_requires_exact_authorized_unit_allocation(carrier_finance):
    target,_=carrier_finance;_,sessions,_,_,_=target;_,pid,rid,_=freight_resolution(target)
    result,_,_=submit(target,pid,goods=100000,freight=0,cancel_unfulfilled=False,external_resolution_id=rid)
    assert result.status_code==409,result.text
    with sessions() as db:assert db.scalar(select(func.count()).select_from(FinancialCase))==0

def test_partial_authorization_stays_held_until_all_applied_then_customer_can_claim_remaining_goods(carrier_finance):
    from app.services import external_claims
    target,_=carrier_finance;client,sessions,_,actor,_=target;_,pid,rid,_=freight_resolution(target)
    for index in range(2):
        result,_,_=submit(target,pid,goods=0,freight=30000,seller_freight_share=30000,cancel_unfulfilled=False,external_resolution_id=rid)
        assert result.status_code==201,result.text
        with sessions() as db:assert external_claims.holds(db,pid)
        apply(target,result.json()['id'],30000)
        actor[0]=2;view=client.get(f'/api/v1/orders/external/parcels/{pid}/claims').json()
        assert view['hold'] is (index==0) and view['can_open'] is (index==1)
        if index==0:
            result=append(target,pid,'OPEN',dict(claim_type='WRONG_ITEM',lines=view['lines'] and [dict(order_item_id=view['lines'][0]['order_item_id'],quantity=1)],document_ids=[]))[0]
            assert result.status_code==409,result.text
    result=append(target,pid,'OPEN',dict(claim_type='WRONG_ITEM',lines=[dict(order_item_id=view['lines'][0]['order_item_id'],quantity=1)],document_ids=[]))[0]
    assert result.status_code==200,result.text
    with sessions() as db:assert external_claims.holds(db,pid)

@pytest.mark.parametrize('table,privilege',[('financial_cases','INSERT'),('financial_cases','UPDATE'),('seller_settlements','INSERT')])
def test_missing_individual_runtime_privilege_fails_closed_without_writing(carrier_finance,table,privilege):
    target,_=carrier_finance;client,sessions,_,actor,_=target;_,pid=setup_order(target)
    with sessions.begin() as db:db.execute(text(f'REVOKE {privilege} ON {table} FROM flower_commercial_api'))
    result,_,_=submit(target,pid);assert result.status_code==503,result.text
    with sessions() as db:assert db.scalar(select(func.count()).select_from(FinancialCase))==0

@pytest.mark.parametrize('table,trigger',[('financial_cases','financial_case_history_guard'),('wallet_transactions','seller_wallet_entries_append_only'),('seller_finance_events','seller_finance_events_append_only'),('seller_obligation_entries','seller_obligations_append_only')])
def test_missing_legacy_financial_history_guard_fails_closed(carrier_finance,table,trigger):
    target,_=carrier_finance;_,sessions,_,_,_=target;_,pid=setup_order(target)
    with sessions.begin() as db:db.execute(text(f'ALTER TABLE {table} DISABLE TRIGGER {trigger}'))
    result,_,_=submit(target,pid);assert result.status_code==503,result.text
    with sessions() as db:assert db.scalar(select(func.count()).select_from(FinancialCase))==0

def test_seller_approval_event_cannot_authorize_an_original_channel_refund(carrier_finance):
    from app.models import SellerFinanceEvent
    target,_=carrier_finance;_,sessions,_,_,_=target;_,pid=setup_order(target)
    submitted,_,_=submit(target,pid);assert submitted.status_code==201,submitted.text
    cid=submitted.json()['id']
    with sessions.begin() as db:
        db.add(SellerFinanceEvent(actor_id=3,subject_type='RECONCILE',subject_id=cid,action='APPROVED',evidence_ref='forged-seller-approval'))
        db.add(SellerFinanceEvent(actor_id=1,subject_type='RECONCILE',subject_id=cid,action='SINGLE_ADMIN_REVIEW',reason_code='APPLIED'))
    with pytest.raises(Exception,match='Original-channel refund movement'):
        with sessions.begin() as db:
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            row=db.get(FinancialCase,cid);row.status='APPLIED';row.reviewed_by=1;row.reviewed_at=finance.utc_now()
            row.movement_ref='forged-transfer-'+uuid4().hex;row.outcome=dict(amount='460000',refund_destination='ORIGINAL',proof_sha256='a'*64)
    with sessions() as db:
        assert db.get(FinancialCase,cid).status=='PENDING'
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0

def test_runtime_cannot_overcredit_seller_with_matching_forged_ledger_and_atomic_rollback(carrier_finance):
    target,_=carrier_finance;_,sessions,_,actor,_=target;_,pid=delivered(target);actor[0]=3;doc,_=upload(target,pid)
    with pytest.raises(Exception,match='immutable goods entitlement'):
        with sessions.begin() as db:
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            wallet=finance.locked_wallet(db,3);ledger=finance.movement(db,wallet,finance.CREDIT,pid,1059000,1059000)
            db.add(SellerSettlement(seller_order_id=pid,goods=400000,commission=20000,shipping_charge=60000,shipping_cost=55000,
                seller_net=999000,credit=1059000,custody='PLATFORM',evidence_ref='external-doc:'+doc['id'],reviewed_by=1,ledger_id=ledger.id))
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(SellerSettlement))==0
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0

def test_runtime_cannot_insert_applied_refund_even_with_shaped_original_channel_proof(carrier_finance):
    target,_=carrier_finance;_,sessions,_,_,_=target;_,pid=setup_order(target)
    with pytest.raises(Exception,match='unreviewed pending'):
        with sessions.begin() as db:
            db.execute(text('SET LOCAL ROLE flower_commercial_api'))
            db.add(FinancialCase(id=uuid4().hex,parcel_id=pid,kind='REFUND',status='APPLIED',request_key=uuid4().hex,submitted_by=1,
                reason_code='CUSTOMER_RETURN',evidence_ref='synthetic-forgery',movement_ref='synthetic-forgery-'+uuid4().hex,
                details=dict(goods='400000',freight='60000',seller_share='0',seller_freight_share='0',cancel_unfulfilled=True,channel='PAYOS',funded_by='PLATFORM'),
                outcome=dict(amount='460000',refund_destination='ORIGINAL',proof_sha256='a'*64)))
    with sessions() as db:assert db.scalar(select(func.count()).select_from(FinancialCase))==0

def test_concurrent_pre_handoff_intakes_reserve_captured_funds_only_once(carrier_finance):
    from concurrent.futures import ThreadPoolExecutor
    target,_=carrier_finance;client,sessions,_,actor,_=target;_,pid=setup_order(target);actor[0]=1
    _,body,_=submit(target,pid,freight=59999)  # refused input does not reserve money
    body['freight']=60000
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda _:client.post(f'/api/v1/admin/finance/parcels/{pid}/reconciliation',json=body,headers={'Idempotency-Key':uuid4().hex}),range(2)))
    assert sorted(row.status_code for row in results)==[201,409],[row.text for row in results]
    with sessions() as db:assert db.scalar(select(func.count()).select_from(FinancialCase))==1

def test_concurrent_settlement_and_lost_ack_retry_create_one_credit(carrier_finance):
    from concurrent.futures import ThreadPoolExecutor
    target,_=carrier_finance;client,sessions,_,_,_=target;_,pid=delivered(target)
    result,raw,headers=settle(target,pid);assert result.status_code==200,result.text
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda _:client.post(f'/api/v1/admin/finance/settlements/{pid}',content=raw,headers=headers),range(2)))
    assert [row.status_code for row in results]==[200,200]
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(SellerSettlement))==1
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==1

def test_failure_after_ledger_insert_rolls_back_settlement_and_retry_is_safe(carrier_finance,monkeypatch):
    target,_=carrier_finance;_,sessions,_,_,_=target;_,pid=delivered(target)
    original=finance.event
    def fail(*args,**kwargs):
        if args[2]=='SETTLEMENT':raise RuntimeError('Synthetic failure after carrier ledger insert')
        return original(*args,**kwargs)
    with monkeypatch.context() as fault:
        fault.setattr(finance,'event',fail)
        with pytest.raises(RuntimeError,match='after carrier ledger insert'):settle(target,pid)
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(SellerSettlement))==0
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0
    result,_,_=settle(target,pid);assert result.status_code==200,result.text

def test_duplicate_paid_observation_after_refund_does_not_recapture_or_reopen_stock(carrier_finance):
    from app.services import payos_orders
    from app.services.payment_attempts import payos_attempt
    from app.services.payment_providers import PaymentObservation,PaymentStatus
    target,bid=carrier_finance;_,sessions,_,_,_=target;oid,pid=setup_order(target)
    result,_,_=submit(target,pid);assert result.status_code==201,result.text
    apply(target,result.json()['id'],460000)
    with sessions.begin() as db:
        order=payos_orders.lock_order(db,oid);attempt=payos_attempt(db,oid,lock=True)
        transaction=db.scalar(text("SELECT transaction_id FROM external_payment_receipts WHERE disposition='APPLIED'"))
        payos_orders.apply_observation(db,order,attempt,PaymentObservation(PaymentStatus.PAID,transaction))
    with sessions() as db:
        assert db.get(Order,oid).payment_status=='REFUNDED' and db.get(SellerOrder,pid).status=='CANCELLED'
        assert db.get(InventoryBatch,bid).available_quantity==20
        assert db.scalar(text("SELECT count(*) FROM external_payment_receipts WHERE disposition='APPLIED'"))==1

@pytest.mark.parametrize('role',[2,3])
def test_customer_or_seller_cannot_intake_admin_carrier_refund(carrier_finance,role):
    target,_=carrier_finance;client,sessions,_,actor,_=target;_,pid=setup_order(target)
    body=dict(kind='REFUND',reason='CUSTOMER_RETURN',evidence_ref='unauthorized-case',goods=400000,freight=60000,
        seller_share=0,seller_freight_share=0,cancel_unfulfilled=True,channel='PAYOS',funded_by='PLATFORM')
    actor[0]=role
    result=client.post(f'/api/v1/admin/finance/parcels/{pid}/reconciliation',json=body,headers={'Idempotency-Key':uuid4().hex})
    assert result.status_code==403,result.text
    with sessions() as db:assert db.scalar(select(func.count()).select_from(FinancialCase))==0

def test_reverse_hcm_to_hanoi_real_checkout_stock_receipt_and_settlement(carrier_finance):
    from app.models import Shop,CustomerAddress
    from test_external_shipping_tariffs import body
    target,_=carrier_finance;client,sessions,_,actor,base=target
    with sessions.begin() as db:
        db.get(Shop,1).city='Hồ Chí Minh';db.get(CustomerAddress,1).city='Hà Nội'
    actor[0]=3
    tariff=client.post('/seller/shops/1/external-tariffs',json=body(origin_code='79',destination_code='01'))
    assert tariff.status_code==200,tariff.text
    base['external_tariffs']['1']=tariff.json()['id']
    oid,pid=delivered(target)
    result,_,_=settle(target,pid);assert result.status_code==200,result.text
    with sessions() as db:
        from app.external_shipping_models import ExternalShipment
        snapshot=db.get(ExternalShipment,pid).snapshot
        assert snapshot['tariff']['origin_code']=='79' and snapshot['tariff']['destination_code']=='01'
        assert db.get(SellerSettlement,pid).credit==440000
        assert db.scalar(text('SELECT count(*) FROM inventory_issues WHERE parcel_id=:pid'),dict(pid=pid))==1

def test_multi_seller_partial_order_refund_does_not_freeze_other_shop_delivery_or_settlement(carrier_finance):
    from app.models import Shop,Cart,CartItem,ProductVariant,DeliveryJob
    from test_external_shipping_tariffs import body
    from app.services import external_shipment_lifecycle as lifecycle_service
    target,_=carrier_finance;client,sessions,_,actor,base=target
    with sessions.begin() as db:
        db.add(User(id=4,full_name='Nhà bán TEST thứ hai',email='second-seller@example.invalid',password_hash='TEST no login',role='SELLER'))
        db.flush();db.add(Seller(id=2,user_id=4,business_name='Nhà bán TEST thứ hai'));db.flush()
        db.get(Shop,2).seller_id=2;db.get(ProductVariant,3).shipping_method='EXTERNAL'
        db.add(CartItem(cart_id=db.scalar(select(Cart.id)),product_id=2,variant_id=3,quantity=1))
    actor[0]=4
    tariff=client.post('/seller/shops/2/external-tariffs',json=body(origin_code='79',destination_code='79',carrier='GHN',divisor=5000))
    assert tariff.status_code==200,tariff.text
    base['external_tariffs']['2']=tariff.json()['id']
    oid,pid=setup_order(target)
    result,_,_=submit(target,pid);assert result.status_code==201,result.text
    apply(target,result.json()['id'],460000)
    with sessions() as db:
        other=db.scalar(select(SellerOrder.id).where(SellerOrder.order_id==oid,SellerOrder.shop_id==2))
        assert db.get(Order,oid).payment_status=='PARTIALLY_REFUNDED'
        assert lifecycle_service.view(db,db.get(User,4),other)['actions']==['CONFIRM']
    actor[0]=3;assert client.get(path(other)).status_code==404
    actor[0]=4
    for name in ('CONFIRM','PREPARE','PACK'):assert action(client,other,name)[0].status_code==200
    assert action(client,other,'HANDOFF',carrier='GHN',tracking_code='TEST-MULTI-'+uuid4().hex[:10].upper())[0].status_code==200
    actor[0]=2;view=client.get(path(other)).json()
    assert action(client,other,'RECEIVE',handoff_event_id=view['handoff_event_id'],receipt_lines=view['receipt_lines'])[0].status_code==200
    actor[0]=4;doc,_=upload(target,other);actor[0]=1
    result,_,_=confirmed(target,f'/api/v1/admin/finance/settlements/{other}',dict(custody='PLATFORM',evidence_ref='external-doc:'+doc['id'],shipping_cost=65000,confirmed_amount=870000))
    assert result.status_code==200,result.text
    with sessions() as db:
        assert db.get(SellerSettlement,other).credit==830000
        assert db.get(SellerSettlement,pid) is None
        assert db.scalar(select(func.count()).select_from(DeliveryJob))==0

@pytest.mark.skipif(__import__('os').getenv('FLOWER_FINANCE_BROWSER')!='1',reason='Requires isolated real Admin HTTP/browser bridge, no LIVE target')
def test_browser_real_finance_fixture(carrier_finance):
    import threading,time
    import uvicorn
    from fastapi import Request,HTTPException
    from app.auth import current_user,session_user,_session_from_token
    from app.main import storefront_mode
    from app.api import routes
    from app.models import Cart,CartItem
    target,bid=carrier_finance;client,sessions,_,actor,_=target
    oid,pid=delivered(target);actor[0]=3;doc,_=upload(target,pid)
    with sessions.begin() as db:
        db.get(User,1).email='synthetic-admin@example.com'  # Reserved example domain accepted by the real UserOut validator.
        db.add(CartItem(cart_id=db.scalar(select(Cart.id)),product_id=1,variant_id=1,quantity=1))
    cancel_oid,cancel_pid=setup_order(target)
    client.app.include_router(routes.router,prefix='/api/v1')
    client.app.add_api_route('/api/v1/storefront-mode',storefront_mode,methods=['GET'])
    def authenticated(request:Request):
        try:uid,version=_session_from_token(request.headers.get('Authorization','').removeprefix('Bearer '))
        except ValueError:raise HTTPException(401,'Phiên TEST không hợp lệ.') from None
        with sessions() as db:
            user=db.get(User,uid)
            if not user or user.status!='ACTIVE' or user.session_version!=version:raise HTTPException(401,'Phiên TEST đã thay đổi.')
            return user
    client.app.dependency_overrides[current_user]=authenticated
    client.app.dependency_overrides[session_user]=authenticated
    server=uvicorn.Server(uvicorn.Config(client.app,host='127.0.0.1',port=8188,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start();root=Path('/evidence')
    try:
        for _ in range(100):
            if server.started:break
            time.sleep(.05)
        assert server.started
        (root/'browser-ready.json').write_text(json.dumps(dict(settle_order=oid,settle_parcel=pid,invoice_document=doc['id'],cancel_order=cancel_oid,cancel_parcel=cancel_pid,synthetic_png=image())),encoding='utf-8')
        deadline=time.monotonic()+200
        while not (root/'browser-result.json').exists():
            assert time.monotonic()<deadline,'Real finance browser timed out';time.sleep(.2)
        assert json.loads((root/'browser-result.json').read_text())['exit_code']==0
        with sessions() as db:
            assert db.get(SellerSettlement,pid).credit==440000
            assert db.get(SellerSettlement,cancel_pid) is None
            assert db.get(Order,cancel_oid).payment_status=='REFUNDED' and db.get(SellerOrder,cancel_pid).status=='CANCELLED'
            assert db.get(InventoryBatch,bid).available_quantity==19
            assert db.scalar(select(func.count()).select_from(WalletTransaction))==1
            assert db.scalar(select(func.count()).select_from(FinancialCase).where(FinancialCase.status=='APPLIED'))==1
    finally:server.should_exit=True;thread.join(timeout=5)
