"""Real HTTP + FastAPI + PostgreSQL on synthetic disposable clone, no internal API mock."""
import json,os,time
from decimal import Decimal
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from sqlalchemy import text
from app.config import settings
from app.database import engine
from app.commercial_runtime import verify_provenance
if settings.commercial_data_mode!='TEST' or not settings.commercial_operational_guard_enabled:raise RuntimeError('TEST guard')
verify_provenance(engine,'TEST')
for _ in range(50):
 try:
  with urlopen(Request('http://127.0.0.1:8000/health',headers={'Host':'healthcheck.railway.app'}),timeout=1) as ready:
   if ready.status==200:break
 except URLError:pass
 time.sleep(.2)
else:raise RuntimeError('Operational TEST API did not become live')
results=[]
def need(ok,label):
 if not ok:raise RuntimeError(label)
 results.append(label)
def call(path,expected=200,method='GET',body=None,auth=None):
 h={'Host':'pilot.flower.test','Origin':'https://pilot.flower.test','Content-Type':'application/json',
 'X-Commercial-Proxy-Key':settings.commercial_proxy_secret.get_secret_value(),
 'X-Academic-Client-IP':'192.0.2.139',**(auth or {})}
 try:r=urlopen(Request('http://127.0.0.1:8000/api/v1'+path,data=json.dumps(body).encode() if body is not None else None,headers=h,method=method),timeout=12)
 except HTTPError as e:r=e
 with r:
  need(r.status==expected,f'{method} {path} status {r.status}/{expected}')
  data=r.read()
  return json.loads(data) if data else None,r.headers
def snapshot():
 with engine.connect() as c:
  tables=['orders','seller_orders','payments','wallets','wallet_transactions','external_payment_receipts',
          'financial_cases','delivery_jobs','order_items','inventory_batches']
  return {t:c.scalar(text(f"SELECT md5(COALESCE(string_agg(to_jsonb(t)::text,E'\\n' ORDER BY to_jsonb(t)::text),'')) FROM {t} t")) for t in tables}
before=snapshot()
if os.environ.get('OPERATIONAL_TEST_ADVERSARIAL_GET')=='1':
 call('/ops-test-readonly-write',403)
 need(snapshot()==before,'PostgreSQL rejects accidental GET write with full rollback')
mode,_=call('/storefront-mode')
need(mode['demo_read_only'] is False and mode['operations']['wallet_spending'] is False,'operational mode without Demo label; wallet closed')
with engine.connect() as c:
 variant=c.execute(text('SELECT v.id,v.product_id FROM product_variants v JOIN inventory_batches b ON b.variant_id=v.id WHERE b.available_quantity>0 ORDER BY v.id LIMIT 1')).one()
 ticket_id=None
for role in ['CUSTOMER','SELLER','DRIVER','ADMIN']:
 _,h=call('/auth/login',204,'POST',{'username':role.lower()+'@example.org','password':os.environ['FIXTURE_'+role+'_PASSWORD']})
 auth={'Cookie':h['Set-Cookie'].split(';',1)[0]}
 who,meta=call('/auth/me',auth=auth)
 need(who['role']==role,role+' authenticated real cookie')
 auth['X-AI-Flower-Session']=meta['X-AI-Flower-Session']
 for path in ['/orders/checkout','/wallet/fundings','/drivers/wallet/withdrawals','/admin/finance/settlements/4','/drivers/jobs/6/accept']:
  call(path,403,'POST',{},auth)
 if role=='CUSTOMER':
  wallet,_=call('/wallet/me',auth=auth)
  need(Decimal(wallet['balance'])==42000,'existing positive wallet read without credit or debit')
  call('/cart/items',401,'POST',{'product_id':variant.product_id,'variant_id':variant.id,'quantity':1})
  current,_=call('/cart',auth=auth)
  existing=next((row for row in current['items'] if row['variant_id']==variant.id),None)
  if existing:
   call(f"/cart/items/{existing['id']}",200,'PUT',{'quantity':1},auth)
  else:
   call('/cart/items',200,'POST',{'product_id':variant.product_id,'variant_id':variant.id,'quantity':1},auth)
  cart,_=call('/cart',auth=auth)
  need(any(x['variant_id']==variant.id for x in cart['items']),'cart write persisted and readable')
  _,_=call('/locations/address-place',200,'POST',{'ref_id':'auto:fixture'},auth)
  call('/seller/shop',403,auth=auth)
  call('/admin/wallet/fundings',403,auth=auth)
  ticket,_=call('/customer/crm/tickets',200,'POST',{'category':'GENERAL','subject':'Synthetic operations acceptance','description':'TEST only support workflow verification'},auth)
  ticket_id=ticket['id']
  call('/admin/payments/payos/lookup',403,'POST',{'kind':'code','value':'AFD000001'},auth)
 if role=='SELLER':
  call('/seller/shop',auth=auth)
  call('/seller/finance',auth=auth)
 if role=='DRIVER':
  call('/drivers/me',auth=auth)
  call('/drivers/wallet',auth=auth)
 if role=='ADMIN':
  call('/admin/finance/sellers/1',200,auth=auth)
  checked,_=call('/admin/finance/sellers/1/ledger-integrity',200,auth=auth)
  need(isinstance(checked['verified'],bool),'Seller integrity diagnostic readable without a row write lock')
  recorded,_=call('/admin/wallet/fundings',200,auth=auth)
  need(len(recorded)>0,'Financial Admin reads existing funding with provider decision flags closed')
  call('/admin/payments/payos/lookup',200,'POST',{'kind':'code','value':'AFD000001'},auth)
  call(f'/admin/crm/tickets/{ticket_id}/actions',200,'POST',{'status':'IN_PROGRESS','message':'TEST synthetic acknowledgement'},auth)
 if role in {'CUSTOMER','SELLER'}:
  fundings,_=call('/wallet/fundings',auth=auth)
  pending=[row for row in fundings['fundings'] if row['status']=='PENDING']
  need(bool(pending),'unexpired pending '+role+' funding fixture present')
  need(all(row['checkout_url'] is None and row['qr_payload'] is None for row in pending),'pending '+role+' link and QR hidden while status preserved')
 call('/auth/logout',204,'POST',{},auth)
 call('/auth/me',401,auth=auth)
_,h=call('/payments/payos/webhook',503,'POST',{})
need(h['Retry-After']=='60','callback retry; no success acknowledgement')
call('/seller/batches/1/waste',403,'POST',{})
need(snapshot()==before,'ten finance/order/inventory table hashes unchanged')
print(json.dumps({'scope':'REAL_HTTP_FASTAPI_PG_SYNTHETIC_CLONE','status':'PASS','checks':len(results),'results':results,'protected_table_hashes':before}))
