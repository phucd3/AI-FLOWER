"""P2 writes under the launch guard, synthetic clone only, real HTTP/PG."""
import json,os,runpy
from uuid import uuid4
from sqlalchemy import text
from app.database import engine
from app.services.inventory_service import business_date

# Run and reuse the guarded four-role HTTP checks first; no API is mocked.
ns=runpy.run_path('/fixtures/operational_launch_rehearsal.py')
call,need=ns['call'],ns['need']
before=ns['snapshot']()
with engine.connect() as db:
 prior_batches=dict(db.execute(text('SELECT id,to_jsonb(b)::text FROM inventory_batches b')).all())
 variant=db.execute(text('SELECT v.id,p.shop_id FROM product_variants v JOIN products p ON p.id=v.product_id ORDER BY v.id LIMIT 1')).one()
_,headers=call('/auth/login',204,'POST',{'username':'seller@example.org','password':os.environ['FIXTURE_SELLER_PASSWORD']})
auth={'Cookie':headers['Set-Cookie'].split(';',1)[0]}
_,meta=call('/auth/me',auth=auth)
auth['X-AI-Flower-Session']=meta['X-AI-Flower-Session']
code='OPS-'+uuid4().hex[:12]
base=f'/seller/inventory-costing/{variant.shop_id}'
supplier,_=call(base+'/suppliers/'+code,200,'PUT',{'code':code,'name':'Synthetic operational TEST supplier'},auth)
payload={'variant_id':variant.id,'supplier_id':supplier['id'],'code':code,'quantity':4,'unit_cost':10000,
         'received_on':business_date().isoformat(),'policy':'LONG_LIFE','evidence':'TEST-ONLY-OPS-RECEIPT'}
key=str(uuid4());write_auth={**auth,'Idempotency-Key':key}
receipt,_=call(base+'/lots',201,'POST',payload,write_auth)
replay,_=call(base+'/lots',201,'POST',payload,write_auth)
need(receipt==replay,'inventory receipt replay returns same movement')
with engine.connect() as db:
 batch=db.scalar(text('SELECT id FROM inventory_batches WHERE batch_code=:code'),{'code':code})
key=str(uuid4());write_auth={**auth,'Idempotency-Key':key}
adjustment={'action':'COUNT_OUT','quantity':1,'evidence':'TEST-ONLY-OPS-COUNT'}
applied,_=call(base+f'/lots/{batch}/adjust',200,'POST',adjustment,write_auth)
replay,_=call(base+f'/lots/{batch}/adjust',200,'POST',adjustment,write_auth)
need(applied==replay,'inventory adjustment replay returns same movement')
with engine.connect() as db:
 after_batches=dict(db.execute(text('SELECT id,to_jsonb(b)::text FROM inventory_batches b')).all())
 need(all(after_batches.get(key)==value for key,value in prior_batches.items()),'all pre-existing lot rows unchanged')
 count=db.execute(text('SELECT quantity,available_quantity FROM inventory_batches WHERE id=:id'),{'id':batch}).one()
 need(tuple(count)==(3,3),'only new TEST lot changed by exactly one unit')
 need(db.scalar(text('SELECT count(*) FROM inventory_movements WHERE batch_id=:id'),{'id':batch})==2,'one receipt and one adjustment, no duplicate movement')
after=ns['snapshot']()
need(all(after[key]==value for key,value in before.items() if key!='inventory_batches'),'financial obligations and order history unchanged by inventory writes')
call('/auth/logout',204,'POST',{},auth)
print(json.dumps({'scope':'REAL_HTTP_P2_SYNTHETIC_CLONE_INVENTORY','status':'PASS','checks':len(ns['results']),
 'old_inventory_rows_preserved':len(prior_batches),'new_lots':1,'new_movements':2}))
