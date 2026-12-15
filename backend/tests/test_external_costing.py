"""Seller carrier income/expense/COGS oracles through real TEST APIs and PG."""
from datetime import timedelta
from decimal import Decimal
from test_external_finance import carrier_finance,delivered,settle
from test_external_claims import claims
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog
from app.services.inventory_service import business_date
import pytest
from sqlalchemy import text
from uuid import uuid4
from test_external_claims import verified_return

def report(target):
    client,_,_,actor,_=target;actor[0]=3;today=business_date()
    result=client.get('/api/v1/seller/inventory-costing/1/report',params=dict(start=today.isoformat(),end=(today+timedelta(days=1)).isoformat()))
    assert result.status_code==200,result.text
    return result.json()

def declare(target,freight,packing=0,operations=0):
    client,_,_,actor,_=target;actor[0]=3;today=business_date()
    result=client.post('/api/v1/seller/inventory-costing/1/expense-declarations',json=dict(start=today.isoformat(),end=(today+timedelta(days=1)).isoformat(),packing=packing,seller_freight=freight,operations=operations,evidence_ref='SYNTHETIC-CARRIER-PERIOD'))
    assert result.status_code==200,result.text

def test_carrier_seller_report_includes_freight_and_charges_carrier_cost_exactly_once(carrier_finance):
    target,_=carrier_finance;_,pid=delivered(target)
    response,_,_=settle(target,pid);assert response.status_code==200,response.text
    declare(target,55000)
    actual=report(target)
    assert Decimal(str(actual['seller_net_revenue_vnd']))==440000
    assert Decimal(str(actual['cogs_vnd']))==25000
    assert Decimal(str(actual['gross_profit_vnd']))==415000
    assert Decimal(str(actual['operating_profit_vnd']))==360000

@pytest.mark.parametrize('condition',['GOOD','DAMAGED'])
def test_real_return_captures_pre_settlement_null_once_without_reclassifying_replay(carrier_finance,condition):
    target,bid=carrier_finance;client,sessions,_,actor,_=target
    pid,item,proof=verified_return(target,bid,condition);actor[0]=3
    payload=dict(batch_id=bid,quantity=1,external_inspection_event_id=proof,condition=condition,evidence='COST-BASIS-RETURN')
    url=f'/api/v1/seller/inventory-costing/1/returns/{item}';headers={'Idempotency-Key':uuid4().hex}
    moved=client.post(url,json=payload,headers=headers);assert moved.status_code==200,moved.text
    assert client.post(url,json=payload,headers=headers).json()==moved.json()
    with sessions() as db:
        row=db.execute(text('SELECT * FROM external_return_cost_basis')).mappings().one()
        assert row['movement_id']==moved.json()['id'] and row['parcel_id']==pid and row['observed_settlement_id'] is None
        assert db.scalar(text('SELECT count(*) FROM external_return_cost_basis'))==1
        for statement in ['UPDATE external_return_cost_basis SET observed_settlement_id=NULL','DELETE FROM external_return_cost_basis','TRUNCATE external_return_cost_basis']:
            with pytest.raises(Exception,match='append-only|cannot be truncated'):
                db.execute(text(statement))
            db.rollback()

@pytest.mark.parametrize('amount',[0,54999,55000,65000])
def test_declared_total_freight_must_cover_invoice_and_is_deducted_only_once(carrier_finance,amount):
    target,_=carrier_finance;_,pid=delivered(target)
    result,_,_=settle(target,pid);assert result.status_code==200,result.text
    declare(target,amount)
    data=report(target)
    assert Decimal(str(data['verified_seller_freight_floor_vnd']))==55000
    assert data['declared_freight_covers_verified'] is (amount>=55000)
    assert (Decimal(str(data['operating_profit_vnd']))==415000-amount) if amount>=55000 else data['operating_profit_vnd'] is None

def test_missing_expenses_does_not_manufacture_operating_profit(carrier_finance):
    target,_=carrier_finance;_,pid=delivered(target)
    result,_,_=settle(target,pid);assert result.status_code==200,result.text
    data=report(target)
    assert Decimal(str(data['gross_profit_vnd']))==415000
    assert data['operating_profit_vnd'] is None and data['declared_freight_covers_verified'] is None


@pytest.mark.skipif(__import__('os').getenv('FLOWER_COSTING_BROWSER')!='1',reason='Requires isolated real Seller HTTP/browser bridge, no LIVE target')
def test_browser_real_costing_fixture(carrier_finance):
    import json,threading,time
    from pathlib import Path
    import uvicorn
    from fastapi import Request,HTTPException
    from app.auth import current_user,session_user,_session_from_token
    from app.api import routes
    from app.main import storefront_mode
    from app.models import User,SellerSettlement,WalletTransaction
    from sqlalchemy import select,func
    target,_=carrier_finance;client,sessions,_,_,_=target
    _,pid=delivered(target);response,_,_=settle(target,pid)
    assert response.status_code==200,response.text
    with sessions.begin() as db:db.get(User,3).email='synthetic-seller@example.com'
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
        today=business_date()
        (root/'browser-ready.json').write_text(json.dumps(dict(start=today.isoformat(),end=(today+timedelta(days=1)).isoformat())),encoding='utf-8')
        deadline=time.monotonic()+200
        while not (root/'browser-result.json').exists():
            assert time.monotonic()<deadline,'Real costing browser timed out';time.sleep(.2)
        assert json.loads((root/'browser-result.json').read_text())['exit_code']==0
        from app.auth import create_token
        with sessions() as db:client.headers['Authorization']='Bearer '+create_token(db.get(User,3))
        actual=report(target)
        assert int(actual['seller_net_revenue_vnd'])==440000 and int(actual['cogs_vnd'])==25000
        assert int(actual['gross_profit_vnd'])==415000 and int(actual['operating_profit_vnd'])==360000
        with sessions() as db:
            assert db.get(SellerSettlement,pid).credit==440000
            assert db.scalar(select(func.count()).select_from(WalletTransaction))==1
            assert db.scalar(text('SELECT count(*) FROM inventory_period_expenses'))==1
    finally:server.should_exit=True;thread.join(timeout=5)
