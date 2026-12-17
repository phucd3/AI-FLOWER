"""Authoritative carrier incidents must remain visible without internal jobs."""
import pytest
from sqlalchemy import text
from app.api import admin_accounts
from app.models import User
from test_external_claims import claims,open_claim,append,upload
from test_external_stock_issue import stock
from test_external_lifecycle import lifecycle,setup_order,handoff,action,path
from test_external_checkout import checkout
from test_external_shipping_tariffs import freight
from test_catalog_verified_sales_search import catalog
from test_marketplace_admin_accounts import test_operation_inbox_includes_parcels_without_internal_jobs_and_unknown_deadline


def inbox(target):
    client,_,_,actor,_=target;actor[0]=1
    response=client.get('/api/v1/admin/operations/inbox');assert response.status_code==200,response.text
    return response.json()


@pytest.mark.parametrize('incident,flag', [('REPORT_FAILED','EXTERNAL_DELIVERY_FAILED'),
    ('REPORT_RETURNED','EXTERNAL_RETURN_REPORTED'),('DISPUTE','EXTERNAL_DISPUTED')])
def test_real_carrier_incident_inbox_without_driver_job(claims,incident,flag):
    target,_=claims;client,sessions,_,actor,_=target
    client.app.include_router(admin_accounts.router,prefix='/api/v1')
    oid,pid=setup_order(target);handoff(target,pid)
    assert inbox(target)['total']==0
    actor[0]=2 if incident=='DISPUTE' else 3
    result,_=action(client,pid,incident);assert result.status_code==200,result.text
    result=inbox(target)
    assert result['total']==1 and len(result['items'])==1
    row=result['items'][0]
    assert row['parcel_id']==pid and row['has_job'] is False and row['job_id'] is None
    assert flag in row['flags'] and row['available_action']=='EXTERNAL_CLAIM_WORKSPACE'
    actor[0]=2;assert client.get('/api/v1/admin/operations/inbox').status_code==403
    with sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM delivery_jobs'))==0
        assert db.scalar(text('SELECT count(*) FROM wallet_transactions'))==0
        assert db.scalar(text('SELECT count(*) FROM seller_settlements'))==0


def test_real_closed_claim_is_not_a_permanent_external_inbox_alert(claims):
    target,_=claims;client,sessions,_,actor,_=target
    client.app.include_router(admin_accounts.router,prefix='/api/v1')
    _,pid,root,_=open_claim(target,received=True)
    assert inbox(target)['items'][0]['parcel_id']==pid
    actor[0]=3;doc,_=upload(target,pid);actor[0]=1
    response,_,_=append(target,pid,'RESOLVE',dict(document_ids=[doc['id']],outcome='RELEASE',responsibility='CUSTOMER'),root=root,admin=True)
    assert response.status_code==200,response.text
    with sessions() as db:assert db.scalar(text('SELECT external_claim_root_closed(:id)'),{'id':root})
    assert inbox(target)['total']==0


@pytest.mark.skipif(__import__('os').getenv('FLOWER_EXTERNAL_INBOX_BROWSER')!='1',reason='Requires admitted actual browser/API/PG bridge')
def test_browser_external_inbox(claims):
    import threading,time,json
    from pathlib import Path
    import uvicorn
    target,_=claims;client,sessions,_,actor,_=target
    client.app.include_router(admin_accounts.router,prefix='/api/v1')
    _,pid,root,_=open_claim(target);actor[0]=1
    evidence=Path('/evidence')
    server=uvicorn.Server(uvicorn.Config(client.app,host='127.0.0.1',port=8188,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    try:
        deadline=time.monotonic()+15
        while not server.started:
            assert time.monotonic()<deadline;time.sleep(.05)
        (evidence/'browser-ready.json').write_text(json.dumps({'parcel_id':pid,'root':root}),encoding='utf8')
        deadline=time.monotonic()+150
        while not (evidence/'browser-result.json').exists():
            assert time.monotonic()<deadline;time.sleep(.1)
        assert json.loads((evidence/'browser-result.json').read_text())['exit_code']==0
        with sessions() as db:
            assert db.scalar(text('SELECT count(*) FROM delivery_jobs'))==0
            assert db.scalar(text('SELECT count(*) FROM wallet_transactions'))==0
            assert db.scalar(text('SELECT count(*) FROM external_claim_events'))==1
    finally:
        server.should_exit=True;thread.join(5)
