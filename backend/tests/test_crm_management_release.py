from fastapi import FastAPI,Header
from fastapi.testclient import TestClient
from app.api import commercial_mis as mis
from app.auth import current_user
from app.database import get_db
from app.config import settings
from app.production_policy import ProductionWritePolicy
from test_full_demo_acceptance import demo_db

RFM={'new_order_count':1,'returning_order_count_min':2,'loyal_order_count_min':5,'loyal_window_days':180,
     'vip_spend_min_vnd':5000000,'vip_window_days':365,'at_risk_days':90,'inactive_days':180}
def test_guarded_crm_draft_preview_activation_and_denied_roles_via_api(demo_db,monkeypatch):
    db=demo_db['db'];users=demo_db['users']
    monkeypatch.setattr(settings,'app_env','commercial_live')
    monkeypatch.setattr(settings,'commercial_operational_guard_enabled',True)
    monkeypatch.setattr(settings,'recovery_mode',False)
    app=FastAPI();app.include_router(mis.router,prefix='/api/v1');app.add_middleware(ProductionWritePolicy)
    def database():yield db
    def principal(x_test_role:str=Header(default='customer')):return users[x_test_role]
    app.dependency_overrides[get_db]=database;app.dependency_overrides[current_user]=principal
    client=TestClient(app);path='/api/v1/admin/crm/policies';admin={'X-Test-Role':'admin'}
    for role in ('customer','seller','driver'):
        denied=client.post(path+'/drafts',headers={'X-Test-Role':role},json={'policy_type':'RFM','policy_json':RFM})
        assert denied.status_code==403
    for value in (True,1.5,0,-1,1000000000000):
        invalid=client.post(path+'/drafts',headers=admin,json={'policy_type':'RFM','policy_json':{**RFM,'vip_spend_min_vnd':value}})
        assert invalid.status_code==422
    created=client.post(path+'/drafts',headers=admin,json={'policy_type':'RFM','policy_json':RFM})
    assert created.status_code==200 and created.json()['status']=='DRAFT';identity=created.json()['id']
    preview=client.get(f'{path}/{identity}/preview',headers=admin)
    assert preview.status_code==200 and preview.json()['status']=='DRAFT_PREVIEW'
    denied=client.post(f'{path}/{identity}/confirm',headers={'X-Test-Role':'seller'})
    assert denied.status_code==403
    confirmed=client.post(f'{path}/{identity}/confirm',headers=admin)
    assert confirmed.status_code==200 and confirmed.json()['approved_by']==users['admin'].id
    assert client.post(f'{path}/{identity}/confirm',headers=admin).status_code==409
    loyalty=client.post(path+'/drafts',headers=admin,json={'policy_type':'LOYALTY','policy_json':{'earn_vnd':10000,'earn_points':1,'redeem_vnd':100,'expiry_days':365,'max_redeem_percent':10}})
    assert loyalty.status_code==200
    assert client.post(f"{path}/{loyalty.json()['id']}/confirm",headers=admin).status_code==409
    assert client.post(f"{path}/{loyalty.json()['id']}/confirm-loyalty",headers=admin).status_code==403
    assert client.post('/api/v1/wallet/fundings',headers=admin,json={}).status_code==403
