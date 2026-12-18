"""Real TEST PG/HTTP financial units, no live provider or business data."""
from decimal import Decimal
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import text,select,func
from app.models import CartItem,FinancialCase,Order,SellerOrder,SellerSettlement,WalletTransaction,User
from app.services import external_claims,external_refund_workflow as workflow,seller_finance_service as finance
from test_external_finance import carrier_finance,delivered,settle,submit,decision,apply,confirmed
from test_external_claims import claims,append,upload
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle,action,path
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog


def resolution(target,*,quantity=1,settled=False,authorized=None):
    client,sessions,_,actor,_=target
    with sessions.begin() as db:db.scalar(select(CartItem)).quantity=quantity
    oid,pid=delivered(target)
    if settled:
        actor[0]=3;doc,_=upload(target,pid);actor[0]=1
        result=confirmed(target,f'/api/v1/admin/finance/settlements/{pid}',dict(custody='PLATFORM',evidence_ref='external-doc:'+doc['id'],shipping_cost=55000,confirmed_amount=quantity*400000+(60000 if quantity==1 else 100000)))[0]
        assert result.status_code==200,result.text
    actor[0]=2;assert action(client,pid,'DISPUTE')[0].status_code==200
    lines=client.get(path(pid)).json()['receipt_lines']
    opened=append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=lines,document_ids=[]))[0]
    assert opened.status_code==200,opened.text
    root=opened.json()['event_id'];actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    count=quantity if authorized is None else authorized
    resolved=append(target,pid,'RESOLVE',dict(outcome='REFUND_AUTHORIZED',responsibility='CARRIER',goods_vnd=count*400000,freight_vnd=0,document_ids=[doc['id']],refund_units=[dict(order_item_id=lines[0]['order_item_id'],quantity=count)]),root=root,admin=True)[0]
    assert resolved.status_code==200,resolved.text
    return oid,pid,resolved.json()['event_id'],lines[0]['order_item_id']


def intake(target,pid,rid,item,qty=1):
    return submit(target,pid,goods=qty*400000,freight=0,seller_share=qty*380000,cancel_unfulfilled=False,external_resolution_id=rid,refund_lines=[dict(item_id=item,quantity=qty,goods_vnd=qty*400000)])


def test_reservation_is_exact_and_approval_is_not_executed_refund(carrier_finance):
    target,_=carrier_finance;client,sessions,_,actor,_=target
    oid,pid,rid,item=resolution(target)
    result,body,key=intake(target,pid,rid,item);assert result.status_code==201,result.text
    cid=result.json()['id']
    assert client.post(f'/api/v1/admin/finance/parcels/{pid}/reconciliation',json=body,headers={'Idempotency-Key':key}).json()['id']==cid
    lines=client.get(f'/api/v1/admin/finance/parcels/{pid}/refund-lines').json()
    assert (lines[0]['reserved_quantity'],lines[0]['refunded_quantity'],lines[0]['remaining_quantity'])==(1,0,0)
    assert intake(target,pid,rid,item)[0].status_code==409
    approved=decision(target,cid,'APPROVED',400000)[0];assert approved.status_code==200,approved.text
    assert approved.json()['execution_state']=='APPROVED'
    with sessions() as db:
        assert db.get(Order,oid).payment_status=='PAID'
        assert db.get(FinancialCase,cid).status=='PENDING'
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==0
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0
    applied,raw,headers=apply_after_approval(target,cid,400000)
    assert client.post(f'/api/v1/admin/finance/reconciliation/{cid}/decision',content=raw,headers=headers).status_code==200
    with sessions() as db:
        assert db.get(Order,oid).payment_status=='PARTIALLY_REFUNDED'
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==1
        assert db.get(FinancialCase,cid).outcome['refund_destination']=='ORIGINAL'
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0


def apply_after_approval(target,cid,amount):
    from test_external_claims import image
    result,raw,headers=decision(target,cid,'APPLIED',amount,movement_ref='test-verified-'+uuid4().hex,transfer_image=image())
    assert result.status_code==200,result.text
    return result,raw,headers


@pytest.mark.parametrize('settled',[False,True])
def test_partial_goods_refund_reconciles_before_after_settlement_without_rewriting_credit(carrier_finance,settled):
    from test_external_costing import report
    from app.api.commercial_mis import _finance_rows
    from datetime import date,timedelta
    target,_=carrier_finance;client,sessions,_,actor,_=target
    oid,pid,rid,item=resolution(target,quantity=2,authorized=1,settled=settled)
    with sessions() as db:original=db.scalar(text('SELECT to_jsonb(s)::text FROM seller_settlements s WHERE seller_order_id=:id'),dict(id=pid))
    result,_,_=intake(target,pid,rid,item);assert result.status_code==201,result.text
    apply(target,result.json()['id'],400000)
    if not settled:
        actor[0]=3;doc,_=upload(target,pid);actor[0]=1
        response=confirmed(target,f'/api/v1/admin/finance/settlements/{pid}',dict(custody='PLATFORM',evidence_ref='external-doc:'+doc['id'],shipping_cost=55000,confirmed_amount=900000))[0]
        assert response.status_code==200,response.text
    with sessions() as db:
        ledger=finance.available(db,db.scalar(select(WalletTransaction.wallet_id)))
        assert ledger==480000
        if settled:assert db.scalar(text('SELECT to_jsonb(s)::text FROM seller_settlements s WHERE seller_order_id=:id'),dict(id=pid))==original
        row=db.scalar(select(FinancialCase));assert row.outcome['platform_subsidy_reversed_vnd']=='0'
        today=date.today();rows=_finance_rows(db,today-timedelta(days=1),today+timedelta(days=2))
        assert Decimal(rows[0]['seller_revenue_after_refunds_vnd'])==480000
        assert Decimal(rows[0]['gross_profit_after_refunds_vnd'])==20000
    actual=report(target);assert Decimal(str(actual['seller_net_revenue_vnd']))==480000


def test_reject_releases_reserved_units_but_uncertain_execution_cannot_be_rejected(carrier_finance):
    target,_=carrier_finance;client,sessions,_,_,_=target
    _,pid,rid,item=resolution(target)
    result,_,_=intake(target,pid,rid,item);assert result.status_code==201,result.text
    cid=result.json()['id']
    rejected=decision(target,cid,'REJECTED',None,reason='EVIDENCE_REJECTED')[0];assert rejected.status_code==200,rejected.text
    result,_,_=intake(target,pid,rid,item);assert result.status_code==201,result.text
    new=result.json()['id'];assert decision(target,new,'APPROVED',400000)[0].status_code==200
    process=decision(target,new,'PROCESSING',None,reason='EVIDENCE_INCOMPLETE')[0];assert process.status_code==200,process.text
    # Domain boundary test after HTTP step-up quota; no disabled rate-limit.
    from app.services import financial_reconciliation as service
    from fastapi import HTTPException
    with sessions() as db:
        with pytest.raises(HTTPException) as caught:service.decide_case(db,new,1,'REJECTED','NOT_EXECUTED','test-reject',None,None)
        assert caught.value.status_code==409
        db.rollback()
    with sessions() as db:
        assert db.get(FinancialCase,new).status=='PENDING'
        assert workflow.availability(db,db.get(SellerOrder,pid))[0]['reserved_quantity']==1


def test_concurrent_refund_requests_reserve_same_units_once(carrier_finance):
    target,_=carrier_finance
    _,pid,rid,item=resolution(target)
    with ThreadPoolExecutor(max_workers=2) as pool:responses=list(pool.map(lambda _:intake(target,pid,rid,item)[0],range(2)))
    assert sorted(r.status_code for r in responses)==[201,409]
    with target[1]() as db:assert db.scalar(select(func.count()).select_from(FinancialCase))==1


@pytest.mark.parametrize('budget_policy',['RETAIN','PRORATE_VERIFIED_LINES'])
def test_original_platform_voucher_and_loyalty_reversal_does_not_confuse_budget_with_economics(funded_checkout,budget_policy):
    from app.services import commercial_loyalty
    from app.api.commercial_mis import _finance_rows
    from datetime import date,timedelta
    target=funded_checkout;client,sessions,_,actor,_=target
    with sessions.begin() as db:db.execute(text('UPDATE commercial_voucher_funding_drafts SET refund_budget=:policy'),dict(policy=budget_policy))
    oid,pid=delivered(target)
    with sessions() as db:
        items=db.execute(text('SELECT id,line_total FROM order_items ORDER BY id')).all()
        assert [int(row.line_total) for row in items]==[399998,399999]
    actor[0]=2;assert action(client,pid,'DISPUTE')[0].status_code==200
    opened=append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=[dict(order_item_id=items[0].id,quantity=1)],document_ids=[]))[0]
    assert opened.status_code==200,opened.text
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    resolved=append(target,pid,'RESOLVE',dict(outcome='REFUND_AUTHORIZED',responsibility='CARRIER',goods_vnd=399998,freight_vnd=0,document_ids=[doc['id']],refund_units=[dict(order_item_id=items[0].id,quantity=1)]),root=opened.json()['event_id'],admin=True)[0]
    assert resolved.status_code==200,resolved.text
    submitted,_,_=submit(target,pid,goods=399998,freight=0,seller_share=379998,cancel_unfulfilled=False,external_resolution_id=resolved.json()['event_id'],refund_lines=[dict(item_id=items[0].id,quantity=1,goods_vnd=399998)])
    assert submitted.status_code==201,submitted.text
    cid=submitted.json()['id'];apply(target,cid,399998)
    with sessions() as db:
        case=db.get(FinancialCase,cid)
        assert Decimal(case.outcome['platform_subsidy_reversed_vnd'])==2
        assert Decimal(case.outcome['points_subsidy_reversed_vnd'])==1
        row=db.execute(text('SELECT goods_vnd,seller_vnd,platform_vnd FROM commercial_voucher_funding_refunds WHERE case_id=:id'),dict(id=cid)).one()
        assert row==(399998,0,1 if budget_policy=='PRORATE_VERIFIED_LINES' else 0)
        # Cash-ratio legacy path would restore0 points here, despite one exact
        # redeemed point belonging to the returned SKU. Correct item target=1.
        assert db.scalar(text("SELECT sum(points_quantity) FROM crm_loyalty_ledger WHERE entry_type='RESTORE'"))==1
    actor[0]=3;invoice,_=upload(target,pid);actor[0]=1
    settled=confirmed(target,f'/api/v1/admin/finance/settlements/{pid}',dict(custody='PLATFORM',evidence_ref='external-doc:'+invoice['id'],shipping_cost=55000,confirmed_amount=899997))[0]
    assert settled.status_code==200,settled.text
    with sessions() as db:
        assert db.get(SellerSettlement,pid).credit==480000
        today=date.today();row=_finance_rows(db,today-timedelta(days=1),today+timedelta(days=2))[0]
        assert Decimal(row['seller_revenue_after_refunds_vnd'])==480000
        assert Decimal(row['gross_profit_after_refunds_vnd'])==19999


from test_external_refund_postgres import funded_checkout


def test_multiple_partial_refunds_consume_exact_units_once_and_close_only_when_complete(carrier_finance):
    target,_=carrier_finance;client,sessions,_,actor,_=target
    oid,pid,rid,item=resolution(target,quantity=3)
    first,_,_=intake(target,pid,rid,item,1);assert first.status_code==201,first.text
    apply(target,first.json()['id'],400000)
    with sessions() as db:assert external_claims.holds(db,pid)
    second,body,key=intake(target,pid,rid,item,2);assert second.status_code==201,second.text
    apply(target,second.json()['id'],800000)
    with sessions() as db:
        assert not external_claims.holds(db,pid)
        assert quantities_total(db,pid)==3
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==2
        assert sum(Decimal(row.details['goods']) for row in db.scalars(select(FinancialCase)))==1200000
        assert sum(Decimal(row.details['seller_share']) for row in db.scalars(select(FinancialCase)))==1140000
    actor[0]=1
    replay=client.post(f'/api/v1/admin/finance/parcels/{pid}/reconciliation',json=body,headers={'Idempotency-Key':key})
    assert replay.status_code==201 and replay.json()['id']==second.json()['id']
    assert intake(target,pid,rid,item,1)[0].status_code==409


def quantities_total(db,pid):
    return sum(row['quantity'] for case in workflow.cases(db,db.get(SellerOrder,pid),statuses=('APPLIED',)) for row in case.details['unit_allocation'])


@pytest.mark.parametrize('patch',[{'quantity':2},{'quantity':True},{'item_id':2147483647},{'goods_vnd':399999},{'quantity':None}])
def test_bad_unit_cash_or_foreign_item_preserves_money_and_reservation(carrier_finance,patch):
    target,_=carrier_finance;_,sessions,_,_,_=target
    _,pid,rid,item=resolution(target)
    line=dict(item_id=item,quantity=1,goods_vnd=400000)|patch
    result,_,_=submit(target,pid,goods=400000,freight=0,seller_share=380000,cancel_unfulfilled=False,external_resolution_id=rid,refund_lines=[line])
    assert result.status_code in (409,422),result.text
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(FinancialCase))==0
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==0


def test_unknown_keeps_reservation_and_cannot_be_rejected_or_retried(carrier_finance):
    target,_=carrier_finance;client,sessions,_,_,_=target
    _,pid,rid,item=resolution(target)
    row,_,_=intake(target,pid,rid,item);cid=row.json()['id']
    assert decision(target,cid,'APPROVED',400000)[0].status_code==200
    assert decision(target,cid,'PROCESSING',None,reason='EVIDENCE_INCOMPLETE')[0].status_code==200
    unknown=decision(target,cid,'UNKNOWN',None,reason='EVIDENCE_INCOMPLETE')[0]
    assert unknown.status_code==200 and unknown.json()['execution_state']=='UNKNOWN'
    rejected=decision(target,cid,'REJECTED',None,reason='NOT_EXECUTED')[0]
    assert rejected.status_code==409,rejected.text
    assert intake(target,pid,rid,item)[0].status_code==409
    with sessions() as db:
        assert db.get(FinancialCase,cid).status=='PENDING'
        assert workflow.availability(db,db.get(SellerOrder,pid))[0]['reserved_quantity']==1
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==0


def test_verified_unexecuted_failure_requires_private_evidence_then_releases_units(carrier_finance):
    from app.api import seller_finance as api
    from fastapi import HTTPException
    target,_=carrier_finance;_,sessions,_,actor,_=target
    _,pid,rid,item=resolution(target)
    row,_,_=intake(target,pid,rid,item);cid=row.json()['id']
    assert decision(target,cid,'APPROVED',400000)[0].status_code==200
    assert decision(target,cid,'PROCESSING',None,reason='EVIDENCE_INCOMPLETE')[0].status_code==200
    assert decision(target,cid,'UNKNOWN',None,reason='EVIDENCE_INCOMPLETE')[0].status_code==200
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    failed=decision(target,cid,'FAILED_VERIFIED',None,reason='NOT_EXECUTED',evidence_ref='external-doc:'+doc['id'])[0]
    assert failed.status_code==200,failed.text
    assert failed.json()['execution_state']=='FAILED_VERIFIED'
    # Domain state invariant after actual five HTTP step-ups; no limiter change.
    with sessions() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        with pytest.raises(HTTPException):workflow.verify_transfer(db,db.get(Order,db.get(SellerOrder,pid).order_id),db.get(FinancialCase,cid),1,'test-contradictory-success',Decimal(400000),{'proof_sha256':'a'*64})
        db.rollback()
    with sessions() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        payload=api.CaseDecisionIn(status='REJECTED',reason='NOT_EXECUTED',evidence_ref='external-doc:'+doc['id'])
        rejected=api._apply_finance_decision(db,cid,payload,1,None);assert rejected.status=='REJECTED';db.commit()
    with sessions() as db:
        assert workflow.availability(db,db.get(SellerOrder,pid))[0]['remaining_quantity']==1
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==0


def test_cross_role_and_missing_stepup_cannot_execute_refund(carrier_finance):
    target,_=carrier_finance;client,sessions,_,actor,_=target
    _,pid,rid,item=resolution(target)
    response,_,_=intake(target,pid,rid,item);cid=response.json()['id']
    body=dict(status='APPROVED',reason='EVIDENCE_VERIFIED',evidence_ref='test-no-stepup',verified_amount=400000)
    assert client.post(f'/api/v1/admin/finance/reconciliation/{cid}/decision',json=body).status_code in (401,403)
    for uid in (2,3):
        actor[0]=uid
        assert client.get(f'/api/v1/admin/finance/parcels/{pid}/refund-lines').status_code==403
        assert client.post(f'/api/v1/admin/finance/parcels/{pid}/refund-preview',json={'lines':[dict(item_id=item,quantity=1)]}).status_code==403
        assert client.post(f'/api/v1/admin/finance/reconciliation/{cid}/decision',json=body).status_code in (401,403)
    with sessions() as db:
        assert db.get(FinancialCase,cid).status=='PENDING'
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==0


@pytest.mark.parametrize('drift',['execution-trigger','verification-truncate','verification-update','calculator-execute'])
def test_new_finance_readiness_refuses_guard_or_acl_drift_before_new_case(carrier_finance,drift):
    target,_=carrier_finance;_,sessions,_,_,_=target
    _,pid,rid,item=resolution(target)
    mutations={'execution-trigger':('ALTER TABLE seller_finance_events DISABLE TRIGGER external_refund_execution_guard','ALTER TABLE seller_finance_events ENABLE TRIGGER external_refund_execution_guard'),
      'verification-truncate':('ALTER TABLE external_refund_verifications DISABLE TRIGGER external_refund_verification_truncate','ALTER TABLE external_refund_verifications ENABLE TRIGGER external_refund_verification_truncate'),
      'verification-update':('GRANT UPDATE ON external_refund_verifications TO flower_commercial_api','REVOKE UPDATE ON external_refund_verifications FROM flower_commercial_api'),
      'calculator-execute':('REVOKE EXECUTE ON FUNCTION check_external_refund_units(integer,varchar,jsonb) FROM flower_commercial_api','GRANT EXECUTE ON FUNCTION check_external_refund_units(integer,varchar,jsonb) TO flower_commercial_api')}
    change,undo=mutations[drift]
    with sessions.begin() as db:db.execute(text(change))
    try:
        assert intake(target,pid,rid,item)[0].status_code==503
        with sessions() as db:assert db.scalar(select(func.count()).select_from(FinancialCase))==0
    finally:
        with sessions.begin() as db:db.execute(text(undo))


@pytest.mark.parametrize('kind',['SELLER','PLATFORM'])
def test_seller_or_platform_voucher_and_zero_cash_unit_use_original_commission_sources(funded_checkout,kind):
    from datetime import date, timedelta
    from app.api import commercial_mis

    target=funded_checkout;client,sessions,_,actor,base=target
    with sessions.begin() as db:
        db.execute(text("UPDATE vouchers SET discount_value=400000"))
        db.execute(text("UPDATE commercial_voucher_terms SET funded_by=:kind,product_ids='[]',variant_ids='[1]'"),dict(kind=kind))
        db.execute(text('UPDATE commercial_voucher_funding_drafts SET funded_by=:kind,platform_bps=:bps'),dict(kind=kind,bps=10000 if kind=='PLATFORM' else 0))
    base['loyalty_points']=0
    oid,pid=delivered(target)
    with sessions() as db:
        original,commission=workflow.facts(db,db.get(SellerOrder,pid));item=original[0].item_id
        assert original[0].cash_vnd==0
        assert commission==(40000 if kind=='PLATFORM' else 20000)
        assert sum(row["units"] for row in commercial_mis.sold_products(db, Order.id == oid)) == 2
    actor[0]=2;assert action(client,pid,'DISPUTE')[0].status_code==200
    opened=append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=[dict(order_item_id=item,quantity=1)],document_ids=[]))[0]
    assert opened.status_code==200,opened.text
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    resolved=append(target,pid,'RESOLVE',dict(outcome='REFUND_AUTHORIZED',responsibility='CARRIER',goods_vnd=0,freight_vnd=0,document_ids=[doc['id']],refund_units=[dict(order_item_id=item,quantity=1)]),root=opened.json()['event_id'],admin=True)[0]
    assert resolved.status_code==200,resolved.text
    submitted,_,_=submit(target,pid,goods=0,freight=0,seller_share=0,cancel_unfulfilled=False,external_resolution_id=resolved.json()['event_id'],refund_lines=[dict(item_id=item,quantity=1,goods_vnd=0)])
    assert submitted.status_code==201,submitted.text
    cid=submitted.json()['id'];assert decision(target,cid,'APPROVED',0)[0].status_code==200
    assert decision(target,cid,'PROCESSING',None,reason='EVIDENCE_INCOMPLETE')[0].status_code==409
    result=decision(target,cid,'APPLIED',0)[0];assert result.status_code==200,result.text
    with sessions() as db:
        assert db.get(Order,oid).payment_status=='PAID'
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==0
        row=db.get(FinancialCase,cid);assert row.movement_ref is None
        assert Decimal(row.outcome['platform_subsidy_reversed_vnd'])==(400000 if kind=='PLATFORM' else 0)
        assert Decimal(row.outcome['subsidy_commission_relief_vnd'])==(20000 if kind=='PLATFORM' else 0)
        budget=db.execute(text('SELECT seller_vnd,platform_vnd FROM commercial_voucher_funding_refunds WHERE case_id=:id'),dict(id=cid)).one()
        assert budget==((400000,0) if kind=='SELLER' else (0,400000))
        assert not external_claims.holds(db,pid)
        assert commercial_mis.sold_products(db, Order.id == oid) == []
    today = date.today()
    report = client.get("/api/v1/admin/mis/finance", params={
        "start": (today-timedelta(days=1)).isoformat(), "end": (today+timedelta(days=2)).isoformat()})
    assert report.status_code == 200, report.text
    measured = report.json()
    assert len(measured["rows"]) == 1 and Decimal(measured["rows"][0]["refund_goods_vnd"]) == 0
    assert measured["summary"]["quantity_review_parcels"] == 1
    assert measured["summary"]["products_sold"] == 0


@pytest.mark.parametrize('already_received',[False,True])
def test_full_cash_refund_keeps_unreturned_funded_line_and_its_points_entitlement(funded_checkout,already_received):
    from test_external_lifecycle import setup_order,handoff
    from app.models import VariantShippingProfile
    target=funded_checkout;client,sessions,_,actor,_=target
    # Legitimate10% points policy + cumulative rounding: post-voucher4,1,15;
    # redeem2 points gives per-line0,1,1, leaving buyer cash4,0,14.
    with sessions.begin() as db:
        db.execute(text('UPDATE vouchers SET discount_value=399996'))
        db.execute(text("UPDATE commercial_voucher_terms SET product_ids='[]',variant_ids='[1]'"))
        db.execute(text('UPDATE product_variants SET price=1 WHERE id=2'))
        db.execute(text("UPDATE product_variants SET price=15,shipping_method='EXTERNAL' WHERE id=4"))
        db.add(VariantShippingProfile(variant_id=4,mass_g=800,length_mm=400,width_mm=300,height_mm=200))
        db.add(CartItem(cart_id=db.scalar(select(CartItem.cart_id)),product_id=3,variant_id=4,quantity=1))
    oid,pid=setup_order(target);handoff(target,pid);actor[0]=2
    initial=client.get(path(pid)).json()
    if already_received:
        assert action(client,pid,'RECEIVE',handoff_event_id=initial['handoff_event_id'],receipt_lines=initial['receipt_lines'])[0].status_code==200
    assert action(client,pid,'DISPUTE')[0].status_code==200
    with sessions() as db:
        facts,commission=workflow.facts(db,db.get(SellerOrder,pid));assert [line.cash_vnd for line in facts]==[4,0,14]
        assert [line.loyalty_vnd for line in facts]==[0,1,1] and commission==20001
        assert db.get(Order,oid).total_amount==140018
    selected=[dict(order_item_id=line.item_id,quantity=1) for line in (facts[0],facts[2])]
    opened=append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=selected,document_ids=[]))[0]
    assert opened.status_code==200,opened.text
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    resolved=append(target,pid,'RESOLVE',dict(outcome='REFUND_AUTHORIZED',responsibility='CARRIER',goods_vnd=18,freight_vnd=140000,document_ids=[doc['id']],refund_units=selected),root=opened.json()['event_id'],admin=True)[0]
    assert resolved.status_code==200,resolved.text
    result,_,_=submit(target,pid,goods=18,freight=140000,seller_share=17,seller_freight_share=140000,cancel_unfulfilled=False,external_resolution_id=resolved.json()['event_id'],refund_lines=[dict(item_id=facts[0].item_id,quantity=1,goods_vnd=4),dict(item_id=facts[2].item_id,quantity=1,goods_vnd=14)])
    assert result.status_code==201,result.text
    apply(target,result.json()['id'],140018)
    with sessions() as db:
        assert db.get(Order,oid).payment_status=='REFUNDED'
        assert db.scalar(text("SELECT sum(points_quantity) FROM crm_loyalty_ledger WHERE entry_type='RESTORE'"))==1
        remaining=workflow.availability(db,db.get(SellerOrder,pid));assert [row['remaining_quantity'] for row in remaining]==[0,1,0]
    if not already_received:
        actor[0]=2;view=client.get(path(pid)).json()
        result=action(client,pid,'RECEIVE_DISPUTED',handoff_event_id=view['handoff_event_id'],receipt_lines=view['receipt_lines'])[0]
        assert result.status_code==200,result.text
    actor[0]=3;invoice,_=upload(target,pid);actor[0]=1
    settled=confirmed(target,f'/api/v1/admin/finance/settlements/{pid}',dict(custody='PLATFORM',evidence_ref='external-doc:'+invoice['id'],shipping_cost=55000,confirmed_amount=140018))[0]
    assert settled.status_code==200,settled.text
    with sessions() as db:assert db.get(SellerSettlement,pid).credit==1


@pytest.mark.parametrize('corruption',['quantity','cash','cash-commission','funding','budget','missing-plan','pricing-mode-bypass'])
def test_runtime_sql_cannot_forge_unit_reservation_plan(carrier_finance,corruption):
    import copy
    target,_=carrier_finance;_,sessions,_,_,_=target
    _,pid,rid,item=resolution(target)
    with sessions() as db:quote=workflow.preview(db,db.get(SellerOrder,pid),[dict(item_id=item,quantity=1)])
    details=dict(goods='400000.00',freight='0.00',seller_share='380000.00',seller_freight_share='0.00',channel='PAYOS',funded_by='PLATFORM',cancel_unfulfilled=False,external_resolution_id=rid,refund_lines=quote['refund_lines'],unit_allocation=copy.deepcopy(quote['unit_allocation']))
    key={'quantity':'quantity','cash':'cash_vnd','cash-commission':'cash_commission_vnd','funding':'platform_voucher_vnd','budget':'budget_platform_vnd'}.get(corruption)
    if key:details['unit_allocation'][0][key]+=1
    elif corruption=='pricing-mode-bypass':details['check_pricing_only']=True;details['unit_allocation'][0]['cash_commission_vnd']=0
    else:details.pop('unit_allocation')
    with sessions() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        with pytest.raises(Exception,match='evidence-bound carrier freight|qualified|Unexpected carrier refund intent field'):
            db.add(FinancialCase(id=uuid4().hex,parcel_id=pid,kind='REFUND',status='PENDING',request_key=uuid4().hex,submitted_by=1,reason_code='CUSTOMER_RETURN',evidence_ref='test-sql-forgery',details=details));db.flush()
        db.rollback()
    with sessions() as db:assert db.scalar(select(func.count()).select_from(FinancialCase))==0


def test_applied_sql_cannot_replace_verified_transfer_with_admin_approval_and_hash(carrier_finance):
    from app.models import SellerFinanceEvent
    target,_=carrier_finance;_,sessions,_,_,_=target
    _,pid,rid,item=resolution(target)
    result,_,_=intake(target,pid,rid,item);cid=result.json()['id']
    assert decision(target,cid,'APPROVED',400000)[0].status_code==200
    with sessions() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        case=db.get(FinancialCase,cid);workflow.budget(db,case)
        finance.event(db,1,'RECONCILE',cid,'SINGLE_ADMIN_REVIEW',reason='APPLIED',evidence='test-fake-executed');db.flush()
        outcome=dict(amount='400000',refund_destination='ORIGINAL',platform_subsidy_reversed_vnd='0',points_subsidy_reversed_vnd='0',subsidy_commission_relief_vnd='0',recovered_from_wallet='0',refund_debt='0',proof_sha256='a'*64)
        import json
        with pytest.raises(Exception,match='Original-channel refund movement'):
            db.execute(text("UPDATE financial_cases SET status='APPLIED',reviewed_by=1,reviewed_at=clock_timestamp(),movement_ref=:ref,outcome=CAST(:outcome AS json) WHERE id=:id"),dict(ref='test-fake-'+uuid4().hex,outcome=json.dumps(outcome),id=cid))
        db.rollback()
    with sessions() as db:
        assert db.get(FinancialCase,cid).status=='PENDING'
        assert db.scalar(text('SELECT count(*) FROM commercial_voucher_funding_refunds'))==0
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==0


def test_refund_transaction_failure_rolls_back_verification_budget_ledger_and_debt(carrier_finance,monkeypatch):
    import json
    from hashlib import sha256
    from fastapi import Response
    from app.services import finance_approval
    from test_external_claims import image
    target,_=carrier_finance;client,sessions,_,_,_=target
    oid,pid,rid,item=resolution(target,settled=True)
    result,_,_=intake(target,pid,rid,item);cid=result.json()['id']
    assert decision(target,cid,'APPROVED',400000)[0].status_code==200
    path=f'/api/v1/admin/finance/reconciliation/{cid}/decision'
    payload=dict(status='APPLIED',reason='EVIDENCE_VERIFIED',evidence_ref='test-rollback-refund',verified_amount=400000,movement_ref='test-rollback-'+uuid4().hex,transfer_image=image())
    raw=json.dumps(payload,separators=(',',':')).encode();key=uuid4().hex
    with sessions() as db:token=finance_approval.issue_confirmation(finance_approval.ConfirmOperationIn(password='Synthetic-stepup-test-only',path=path.removeprefix('/api/v1'),fingerprint=sha256(raw).hexdigest(),idempotency_key=key),db.get(User,1),Response())['confirmation']
    headers={'Content-Type':'application/json','Idempotency-Key':key,'X-Finance-Confirmation':token}
    original=finance.movement
    def injected(*args,**kwargs):
        row=original(*args,**kwargs);args[0].flush();raise RuntimeError('Injected refund recovery failure')
    monkeypatch.setattr(finance,'movement',injected)
    with pytest.raises(RuntimeError,match='Injected refund recovery failure'):client.post(path,content=raw,headers=headers)
    with sessions() as db:
        assert db.get(FinancialCase,cid).status=='PENDING' and db.get(Order,oid).payment_status=='PAID'
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==0
        assert db.scalar(text('SELECT count(*) FROM commercial_voucher_funding_refunds'))==0
        assert db.scalar(text('SELECT count(*) FROM seller_obligation_entries'))==0
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==1
    monkeypatch.setattr(finance,'movement',original)
    retry=client.post(path,content=raw,headers=headers);assert retry.status_code==200,retry.text
    with sessions() as db:
        assert db.get(FinancialCase,cid).status=='APPLIED'
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==1
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==2


@pytest.mark.skipif(__import__('os').getenv('FLOWER_REFUND_BROWSER')!='1',reason='Requires isolated real Admin refund HTTP/browser bridge, no LIVE target')
def test_browser_real_refund_fixture(carrier_finance):
    import json,threading,time
    from pathlib import Path
    import uvicorn
    from fastapi import Request,HTTPException
    from app.auth import current_user,session_user,_session_from_token
    from app.api import routes
    from app.main import storefront_mode
    from test_external_claims import image
    target,_=carrier_finance;client,sessions,_,actor,_=target
    with sessions.begin() as db:db.scalar(select(CartItem)).quantity=2
    oid,pid=delivered(target);actor[0]=2
    assert action(client,pid,'DISPUTE')[0].status_code==200
    lines=client.get(path(pid)).json()['receipt_lines'];item=lines[0]['order_item_id']
    opened=append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=lines,document_ids=[]))[0]
    assert opened.status_code==200,opened.text
    root_id=opened.json()['event_id'];actor[0]=3;doc,_=upload(target,pid)
    with sessions.begin() as db:db.get(User,1).email='synthetic-admin@example.com'
    client.app.include_router(routes.router,prefix='/api/v1')
    client.app.add_api_route('/api/v1/storefront-mode',storefront_mode,methods=['GET'])
    def authenticated(request:Request):
        try:uid,version=_session_from_token(request.headers.get('Authorization','').removeprefix('Bearer '))
        except ValueError:raise HTTPException(401,'Phiên TEST không hợp lệ.') from None
        with sessions() as db:
            user=db.get(User,uid)
            if not user or user.status!='ACTIVE' or user.session_version!=version:raise HTTPException(401,'Phiên TEST đã thay đổi.')
            return user
    client.app.dependency_overrides[current_user]=authenticated;client.app.dependency_overrides[session_user]=authenticated
    server=uvicorn.Server(uvicorn.Config(client.app,host='127.0.0.1',port=8188,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start();root=Path('/evidence')
    try:
        for _ in range(100):
            if server.started:break
            time.sleep(.05)
        assert server.started
        (root/'browser-ready.json').write_text(json.dumps(dict(order=oid,parcel=pid,resolution_id=None,claim_root=root_id,item_id=item,invoice_document=doc['id'],synthetic_png=image())),encoding='utf-8')
        deadline=time.monotonic()+200
        while not (root/'browser-result.json').exists():
            assert time.monotonic()<deadline,'Real refund browser timed out';time.sleep(.2)
        assert json.loads((root/'browser-result.json').read_text())['exit_code']==0
        with sessions() as db:
            assert db.get(SellerSettlement,pid).credit==480000
            assert db.scalar(select(func.count()).select_from(FinancialCase).where(FinancialCase.status=='APPLIED'))==1
            assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==1
            assert db.scalar(select(func.count()).select_from(WalletTransaction))==1
            assert db.get(Order,oid).payment_status=='PARTIALLY_REFUNDED'
    finally:server.should_exit=True;thread.join(timeout=5)


def test_verified_partial_return_before_first_receipt_uses_only_remaining_physical_units(carrier_finance):
    from test_external_claims import open_claim
    target,bid=carrier_finance;client,sessions,_,actor,_=target
    with sessions.begin() as db:db.scalar(select(CartItem)).quantity=2
    oid,pid,root,lines=open_claim(target)
    item=lines[0]['order_item_id'];one=[dict(order_item_id=item,quantity=1)]
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    authorized=append(target,pid,'AUTHORIZE_RETURN',dict(document_ids=[doc['id']],lines=one),root=root,admin=True)[0]
    assert authorized.status_code==200,authorized.text
    returned=[dict(order_item_id=item,batch_id=bid,quantity=1,condition='GOOD')];actor[0]=3
    reported=append(target,pid,'REPORT_RETURN',dict(document_ids=[doc['id']],return_lines=returned),root=root)[0]
    assert reported.status_code==200,reported.text
    actor[0]=1
    inspected=append(target,pid,'VERIFY_RETURN',dict(document_ids=[doc['id']],return_lines=returned,report_event_id=reported.json()['event_id']),root=root,admin=True)[0]
    assert inspected.status_code==200,inspected.text
    actor[0]=3
    moved=client.post(f'/api/v1/seller/inventory-costing/1/returns/{item}',json=dict(batch_id=bid,quantity=1,external_inspection_event_id=inspected.json()['event_id'],condition='GOOD',evidence='TEST-PARTIAL-PHYSICAL-RETURN'),headers={'Idempotency-Key':uuid4().hex})
    assert moved.status_code==200,moved.text
    actor[0]=2;view=client.get(path(pid)).json()
    assert view['receipt_lines']==one,view  # No false receipt of the returned unit.
    actor[0]=1
    resolved=append(target,pid,'RESOLVE',dict(outcome='REFUND_AUTHORIZED',responsibility='CARRIER',goods_vnd=400000,freight_vnd=0,document_ids=[doc['id']],refund_units=one),root=root,admin=True)[0]
    assert resolved.status_code==200,resolved.text
    submitted,_,_=intake(target,pid,resolved.json()['event_id'],item)
    assert submitted.status_code==201,submitted.text
    apply(target,submitted.json()['id'],400000)
    actor[0]=2;view=client.get(path(pid)).json()
    received=action(client,pid,'RECEIVE_DISPUTED',handoff_event_id=view['handoff_event_id'],receipt_lines=view['receipt_lines'])[0]
    assert received.status_code==200,received.text
    # Five genuine HTTP confirmations already used. Exercise only the same
    # settlement domain/SQL invariant here, not an extra HTTP step-up claim.
    with sessions() as db:
        db.execute(text('SET LOCAL ROLE flower_commercial_api'))
        settlement=finance.reconcile_parcel(db,pid,1,'PLATFORM','external-doc:'+doc['id'],Decimal(55000),Decimal(900000));db.commit()
        assert settlement.credit==480000
    from test_external_costing import report
    actual=report(target)
    assert int(actual['units_returned_before_settlement'])==1 and int(actual['cogs_vnd'])==25000
    with sessions() as db:
        assert db.scalar(text('SELECT sum(quantity) FROM inventory_issues'))==2
        assert db.scalar(text('SELECT sum(quantity) FROM inventory_movements'))==1
        assert db.scalar(text('SELECT observed_settlement_id FROM external_return_cost_basis')) is None


def test_refund_and_settlement_concurrent_claim_hold_never_releases_money(carrier_finance):
    target,_=carrier_finance;client,sessions,_,actor,_=target
    _,pid,rid,item=resolution(target,quantity=2,authorized=1)
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    def attempt_settlement():
        return confirmed(target,f'/api/v1/admin/finance/settlements/{pid}',dict(custody='PLATFORM',evidence_ref='external-doc:'+doc['id'],shipping_cost=55000,confirmed_amount=900000))[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        first=pool.submit(lambda:intake(target,pid,rid,item)[0]);second=pool.submit(attempt_settlement)
        assert first.result().status_code==201
        held=second.result();assert held.status_code==409,held.text
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(SellerSettlement))==0
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0
        assert workflow.availability(db,db.get(SellerOrder,pid))[0]['reserved_quantity']==1


def test_refund_after_synthetic_verified_seller_payout_appends_debt_and_never_rewrites_credit(carrier_finance):
    from app.models import SellerBankAccount,Seller, SellerWithdrawal
    from app.api.seller_finance import WithdrawalReviewIn
    from datetime import datetime,timezone
    target,_=carrier_finance;client,sessions,_,actor,_=target
    oid,pid=delivered(target);result,_,_=settle(target,pid);assert result.status_code==200,result.text
    # Existing manual payout domain with synthetic beneficiary/receipt only;
    # no bank/provider call or payout configuration activation.
    with sessions.begin() as db:
        bank=SellerBankAccount(seller_id=1,bank_code='TEST',last_four='1234',encrypted_details=b'SYNTHETIC-TEST-NO-ACCOUNT',verified_at=datetime.now(timezone.utc).replace(tzinfo=None),verified_by=1)
        db.add(bank);db.flush();bankid=bank.id
    with sessions() as db:
        row=finance.request_withdrawal(db,db.get(Seller,1),bankid,Decimal(440000),uuid4().hex);wid=row.id;db.commit()
    for status in ('APPROVED','PROCESSING','PAID'):
        with sessions() as db:
            terms=WithdrawalReviewIn(status=status,**(dict(evidence_ref='test-seller-payout-'+wid,amount=440000,beneficiary_last_four='1234') if status=='PAID' else {}))
            finance.review_withdrawal(db,wid,1,terms);db.commit()
    with sessions() as db:
        original=db.scalar(text('SELECT to_jsonb(s)::text FROM seller_settlements s WHERE seller_order_id=:id'),dict(id=pid))
        assert finance.available(db,db.scalar(select(WalletTransaction.wallet_id)))==0
    actor[0]=2;assert action(client,pid,'DISPUTE')[0].status_code==200
    item=client.get(path(pid)).json()['receipt_lines'][0]['order_item_id'];units=[dict(order_item_id=item,quantity=1)]
    opened=append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=units,document_ids=[]))[0];assert opened.status_code==200,opened.text
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    resolved=append(target,pid,'RESOLVE',dict(outcome='REFUND_AUTHORIZED',responsibility='CARRIER',goods_vnd=400000,freight_vnd=0,refund_units=units,document_ids=[doc['id']]),root=opened.json()['event_id'],admin=True)[0]
    assert resolved.status_code==200,resolved.text
    submitted,_,_=intake(target,pid,resolved.json()['event_id'],item);assert submitted.status_code==201,submitted.text
    apply(target,submitted.json()['id'],400000)
    with sessions() as db:
        row=db.get(FinancialCase,submitted.json()['id'])
        assert Decimal(row.outcome['recovered_from_wallet'])==0 and Decimal(row.outcome['refund_debt'])==380000
        assert db.scalar(text("SELECT sum(amount) FROM seller_obligation_entries WHERE parcel_id=:id AND kind='REFUND'"),dict(id=pid))==380000
        assert db.scalar(text('SELECT to_jsonb(s)::text FROM seller_settlements s WHERE seller_order_id=:id'),dict(id=pid))==original
        assert db.get(SellerWithdrawal,wid).status=='PAID'
        assert finance.available(db,db.scalar(select(WalletTransaction.wallet_id)))==0


def test_refund_authorization_duplicate_units_rejects_before_audit_or_reservation(carrier_finance):
    target,_=carrier_finance;client,sessions,_,actor,_=target
    oid,pid=delivered(target);actor[0]=2;assert action(client,pid,'DISPUTE')[0].status_code==200
    units=client.get(path(pid)).json()['receipt_lines']
    opened=append(target,pid,'OPEN',dict(claim_type='DAMAGED',lines=units,document_ids=[]))[0];assert opened.status_code==200
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    duplicate=append(target,pid,'RESOLVE',dict(outcome='REFUND_AUTHORIZED',responsibility='CARRIER',goods_vnd=400000,freight_vnd=0,refund_units=units+units,document_ids=[doc['id']]),root=opened.json()['event_id'],admin=True)[0]
    assert duplicate.status_code==422,duplicate.text
    with sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM external_claim_events WHERE action='RESOLVE'"))==0
        assert db.scalar(select(func.count()).select_from(FinancialCase))==0


@pytest.mark.parametrize('claim_type,responsibility',[('NOT_RECEIVED','CARRIER'),('DAMAGED','SELLER')])
def test_whole_parcel_loss_or_seller_fault_refunds_all_actual_cash_and_freight_without_fake_stock_return(carrier_finance,claim_type,responsibility):
    from test_external_claims import open_claim
    from app.services import payos_orders
    from app.services.payment_providers import PaymentObservation,PaymentStatus
    target,bid=carrier_finance;client,sessions,_,actor,_=target
    oid,pid,root,lines=open_claim(target,kind=claim_type)
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    data=dict(outcome='REFUND_AUTHORIZED',responsibility=responsibility,goods_vnd=400000,freight_vnd=59999,refund_units=lines,document_ids=[doc['id']])
    invalid=append(target,pid,'RESOLVE',data,root=root,admin=True)[0]
    assert invalid.status_code==409,invalid.text
    resolved=append(target,pid,'RESOLVE',dict(data,freight_vnd=60000),root=root,admin=True)[0]
    assert resolved.status_code==200,resolved.text
    item=lines[0]['order_item_id']
    submitted,_,_=submit(target,pid,goods=400000,freight=60000,seller_share=380000,seller_freight_share=60000,cancel_unfulfilled=False,external_resolution_id=resolved.json()['event_id'],refund_lines=[dict(item_id=item,quantity=1,goods_vnd=400000)])
    assert submitted.status_code==201,submitted.text
    apply(target,submitted.json()['id'],460000)
    with sessions() as db:
        assert db.get(Order,oid).payment_status=='REFUNDED'
        assert not external_claims.holds(db,pid)
        assert db.scalar(text('SELECT available_quantity FROM inventory_batches WHERE id=:id'),dict(id=bid))==19
        assert db.scalar(text('SELECT count(*) FROM inventory_movements'))==0
        assert db.scalar(select(func.count()).select_from(WalletTransaction))==0
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==1
        original=payos_orders.lock_order(db,oid)
        from app.services.payment_attempts import payos_attempt
        attempt=payos_attempt(db,oid)
        payos_orders.apply_observation(db,original,attempt,PaymentObservation(PaymentStatus.PAID,'TEST-LIFECYCLE-'+str(oid)));db.commit()
    with sessions() as db:
        assert db.get(Order,oid).payment_status=='REFUNDED'
        assert db.scalar(text('SELECT count(*) FROM external_refund_verifications'))==1
