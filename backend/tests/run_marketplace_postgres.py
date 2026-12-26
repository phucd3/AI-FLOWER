"""Disposable local PostgreSQL, no ports/network/provider or shared database."""
from pathlib import Path
from datetime import datetime, timezone
from hashlib import sha256
from uuid import uuid4
import json, os, secrets, subprocess as sp, time, sys

ROOT=Path(__file__).resolve().parents[2]
out=ROOT/'output/marketplace-upgrade'/('postgres-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid4().hex[:12])
out.mkdir(parents=True)
name='flower-marketplace-pg-'+uuid4().hex[:12]
label=uuid4().hex
image=os.environ.get('FLOWER_BROWSER_POSTGRES_IMAGE','pgvector/pgvector:0.8.7-pg16-bookworm')
tools='ai-flower-w07-ci04:test-tools'
password=secrets.token_hex(24)
tests=['tests/test_catalog_taxonomy.py','tests/test_catalog_verified_sales_search.py',
       'tests/test_marketplace_catalog_intent.py','tests/test_marketplace_sales_evidence.py',
       'tests/test_marketplace_location_confirmation.py','tests/test_marketplace_admin_accounts.py',
       'tests/test_marketplace_postgres_migrations.py','tests/test_merchant_sla.py']
image_only=sys.argv[1:]==['image']
standalone_visual_browser=sys.argv[1:]==['standalone-visual-browser']
image_domain_browser=sys.argv[1:]==['image-domain-browser'] or standalone_visual_browser
inventory_only=sys.argv[1:]==['inventory']
costing_only=sys.argv[1:]==['inventory-costing']
freight_only=sys.argv[1:]==['freight']
external_orders=sys.argv[1:]==['external-orders']
lifecycle_only=sys.argv[1:]==['external-lifecycle']
external_stock=sys.argv[1:]==['external-stock']
external_claims=sys.argv[1:]==['external-claims']
preorder_browser=sys.argv[1:]==['external-preorder-browser']
nonbatch_browser=sys.argv[1:]==['external-nonbatch-browser'] or preorder_browser
claims_browser=sys.argv[1:]==['external-claims-browser'] or nonbatch_browser
external_finance=sys.argv[1:]==['external-finance']
finance_browser=sys.argv[1:]==['external-finance-browser']
external_costing=sys.argv[1:]==['external-costing']
costing_drift=sys.argv[1:]==['external-costing-drift']
costing_browser=sys.argv[1:]==['external-costing-browser']
refund_return=sys.argv[1:]==['external-refund-return']
refund_temporal=sys.argv[1:]==['external-refund-temporal']
nonbatch_returns=sys.argv[1:]==['external-nonbatch-returns']
mixed_cart=sys.argv[1:]==['external-mixed-cart']
reverse_finance=sys.argv[1:]==['external-reverse-finance']
grouped_browser=sys.argv[1:]==['checkout-groups-browser']
mixed_voucher_browser=sys.argv[1:]==['mixed-voucher-browser']
stacked_voucher_browser=sys.argv[1:] in (['stacked-voucher-browser-chrome'], ['stacked-voucher-browser-edge'])
shipping_order_browser=stacked_voucher_browser or sys.argv[1:] in (['shipping-voucher-order-browser-chrome'], ['shipping-voucher-order-browser-edge'])
shipping_preview_browser=shipping_order_browser or sys.argv[1:] in (['shipping-voucher-browser-chrome'], ['shipping-voucher-browser-edge'])
mixed_browser=sys.argv[1:]==['external-mixed-browser'] or grouped_browser or mixed_voucher_browser or shipping_preview_browser
external_inbox_browser=sys.argv[1:]==['external-admin-inbox-browser']
external_admin_inbox=sys.argv[1:]==['external-admin-inbox'] or external_inbox_browser
community_browser=sys.argv[1:]==['community-browser']
community_runtime=sys.argv[1:]==['community-runtime']
community_redemption=sys.argv[1:]==['community-redemption']
marketplace_operations=sys.argv[1:]==['marketplace-operations']
community_publication_browser=sys.argv[1:]==['community-publication-browser']
community_only=sys.argv[1:]==['community'] or community_browser
grant_browser=sys.argv[1:] in (['freight-reversal-browser-chrome'], ['freight-reversal-browser-edge'])
refund_browser=sys.argv[1:]==['external-refund-browser'] or grant_browser
refund_workflow=sys.argv[1:]==['external-refund-workflow']
refund_allocation=sys.argv[1:]==['external-refund-allocation']
assert not sys.argv[1:] or image_only or inventory_only or costing_only or freight_only or external_orders or lifecycle_only or external_stock or external_claims or claims_browser or external_finance or finance_browser or external_costing or refund_allocation or costing_browser or costing_drift or refund_workflow or refund_browser or refund_return or refund_temporal or nonbatch_returns or mixed_cart or image_domain_browser or mixed_browser or external_admin_inbox or community_only or reverse_finance or community_runtime or community_publication_browser or community_redemption or marketplace_operations
if image_domain_browser:tests=['tests/test_image_domain_browser.py::test_actual_image_domain_browser']
if image_only:tests=['tests/test_image_vector_store.py','tests/test_marketplace_image_match.py','tests/test_image_family_metadata.py','tests/test_image_multiseller_api.py','tests/test_standalone_visual_search.py']
if inventory_only:tests=['tests/test_marketplace_sale_dates.py','tests/test_inventory_calendar.py','tests/test_seller_inventory_qa05.py','tests/test_seller_product_contract.py','tests/test_seller_product_ownership.py']
if costing_only:tests=['tests/test_marketplace_sale_dates.py::test_pg_costed_receipt_and_good_return_keep_closed_sale_stock_and_financial_history']
if freight_only:tests=['tests/test_external_shipping_tariffs.py']
if external_orders:tests=['tests/test_external_checkout.py']
if lifecycle_only:tests=['tests/test_external_lifecycle.py']
if external_stock:tests=['tests/test_external_stock_issue.py','tests/test_external_lifecycle.py']
if external_claims:tests=['tests/test_external_claims.py']
if external_finance:tests=['tests/test_external_finance.py']
if finance_browser:tests=['tests/test_external_finance.py::test_browser_real_finance_fixture']
if external_costing:tests=['tests/test_external_costing.py','tests/test_external_costing_temporal.py']
if refund_return:tests=['tests/test_external_refund_workflow.py::test_verified_partial_return_before_first_receipt_uses_only_remaining_physical_units']
if mixed_cart:tests=['tests/test_external_mixed_cart.py','tests/test_mixed_voucher_reservations_pg.py']
if reverse_finance:tests=['tests/test_external_reverse_finance.py']
if external_admin_inbox:tests=['tests/test_external_admin_inbox.py::test_browser_external_inbox'] if external_inbox_browser else ['tests/test_external_admin_inbox.py']
if community_only:tests=['tests/test_marketplace_community.py::test_actual_community_browser'] if community_browser else ['tests/test_marketplace_community.py']
if community_runtime:tests=['tests/test_marketplace_community_runtime.py']
if community_redemption:tests=['tests/test_marketplace_community_redemption.py']
if marketplace_operations:tests=['tests/test_marketplace_admin_accounts.py','tests/test_marketplace_location_confirmation.py','tests/test_merchant_sla.py','tests/test_marketplace_sales_evidence.py']
if community_publication_browser:tests=['tests/test_marketplace_community_runtime.py::test_actual_admin_seller_publication_browser']
if mixed_browser:
    tests=['tests/test_external_mixed_browser.py::test_customer_real_checkout_groups_browser' if grouped_browser
           else 'tests/test_external_mixed_browser.py::test_customer_real_mixed_voucher_browser' if mixed_voucher_browser
           else 'tests/test_external_mixed_browser.py::test_customer_real_shipping_preview_browser' if shipping_preview_browser
           else 'tests/test_external_mixed_browser.py::test_customer_real_mixed_cart_browser']
if nonbatch_returns:tests=['tests/test_external_nonbatch_returns.py']
if refund_temporal:tests=['tests/test_external_refund_temporal.py']
if refund_browser:
    tests=['tests/test_mixed_voucher_reservations_pg.py::test_freight_grant_reversal_admin_browser' if grant_browser
           else 'tests/test_external_refund_workflow.py::test_browser_real_refund_fixture']
if refund_workflow:tests=['tests/test_external_refund_workflow.py']
if refund_allocation:tests=['tests/test_external_refund_allocation.py','tests/test_external_refund_postgres.py']
if costing_drift:tests=['tests/test_external_costing_temporal.py::test_trigger_shape_drift_fails_closed_before_stock_movement']
if costing_browser:tests=['tests/test_external_costing.py::test_browser_real_costing_fixture']
if claims_browser:tests=['tests/test_external_nonbatch_returns.py::test_browser_nonbatch_fixture[PRE_ORDER]' if preorder_browser else 'tests/test_external_nonbatch_returns.py::test_browser_nonbatch_fixture[VARIANT]' if nonbatch_browser else 'tests/test_external_claims.py::test_browser_real_api_fixture']

env=dict(APP_ENV='test',DATABASE_URL='sqlite:///:memory:',MEDIA_ROOT='/tmp/media',PYTHONDONTWRITEBYTECODE='1',
         CATALOG_UPGRADE_POSTGRES_URL=f'postgresql://catalog_fixture:{password}@127.0.0.1:5432/catalog_upgrade_test',
         CATALOG_UPGRADE_NETWORK_NONE='1',PYTHONPATH='/source:/opt/ci-tools')
for key in ('JWT_SECRET','DELIVERY_OTP_SECRET','DELIVERY_OTP_LEGACY_SECRET'):env[key]=secrets.token_hex(32)
if claims_browser:env['FLOWER_CLAIMS_BROWSER']='1'
if finance_browser:env['FLOWER_FINANCE_BROWSER']='1'
if costing_browser:env['FLOWER_COSTING_BROWSER']='1'
if refund_browser:env['FLOWER_REFUND_BROWSER']='1'
if grant_browser:env['FLOWER_FREIGHT_REVERSAL_BROWSER']=sys.argv[1].rsplit('-',1)[1]
if mixed_browser:env['FLOWER_MIXED_BROWSER']='1'
if shipping_preview_browser:env['FLOWER_SHIP_PREVIEW_BROWSER']=sys.argv[1].rsplit('-',1)[1]
if shipping_order_browser:env['FLOWER_SHIP_ORDER_BROWSER']='1'
if stacked_voucher_browser:env['FLOWER_STACKED_VOUCHER_BROWSER']='1'
if external_inbox_browser:env['FLOWER_EXTERNAL_INBOX_BROWSER']='1'
if community_browser:env['FLOWER_COMMUNITY_BROWSER']='1'
if community_publication_browser:env['FLOWER_COMMUNITY_PUBLICATION_BROWSER']='1'
if image_domain_browser:env['FLOWER_IMAGE_DOMAIN_BROWSER']='1'
if standalone_visual_browser:env['FLOWER_STANDALONE_VISUAL_BROWSER']='1'
if image_only or image_domain_browser:
    env.update(IMAGE_VECTOR_POSTGRES_URL=f'postgresql://image_vector_fixture:{password}@127.0.0.1:5432/image_vector_test',
               IMAGE_VECTOR_NETWORK_NONE='1')
def source_hashes():
    sources=[p for p in (ROOT/'backend').rglob('*.py') if '__pycache__' not in p.parts]
    if mixed_cart or mixed_voucher_browser or shipping_preview_browser:
        sources += list((ROOT/'backend/migrations').glob('*.sql'))
    sources += list((ROOT/'backend/migrations').glob('2026121[567]*sql'))
    sources += list((ROOT/'backend/app/services').glob('image_*policy.json'))
    sources += list((ROOT/'backend/app/services').glob('image_domain_prototypes.json'))
    sources += list((ROOT/'backend/tests/fixtures').glob('*.json'))
    sources += list((ROOT/'backend/tests/fixtures').glob('*.sql'))
    if claims_browser or finance_browser or costing_browser or refund_browser or image_domain_browser or mixed_browser or external_inbox_browser or community_browser or community_publication_browser:
        sources += [p for folder in ('frontend/src','frontend/e2e') for p in (ROOT/folder).rglob('*') if p.is_file()]
    return {str(p.relative_to(ROOT)):sha256(p.read_bytes()).hexdigest() for p in sources}
before=source_hashes()
receipt=dict(started=datetime.now(timezone.utc).isoformat(),scope='Source under development; PostgreSQL fixture and selected related regressions, not immutable certification',
             certified_baseline='7aa6c000bf5a6616af007e7fb95456369251c0ab',
             worktree_head=sp.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip(),source_before=before,tests=tests,
             resources=dict(postgres=name,ownership=label,network='none',ports=[]),cloud_actions=False)
def command(*args,**kwargs):
    result=sp.run(['docker',*args],capture_output=True,timeout=kwargs.pop('timeout',120),**kwargs)
    if result.returncode:
        (out/'setup-error.log').write_bytes(result.stderr.replace(password.encode(),b'[REDACTED_TEST_SECRET]'))
        raise RuntimeError('Docker operation failed: '+args[0])
    return result
try:
    postgres_image=json.loads(command('image','inspect',image).stdout)[0]
    if '@' in image:
        assert image in postgres_image['RepoDigests']
    receipt['postgres_image_ref']=image
    receipt['postgres_image']=postgres_image['Id']
    receipt['tools_image']=json.loads(command('image','inspect',tools).stdout)[0]['Id']
    command('run','-d','--pull=never','--name',name,'--label','ai-flower.marketplace='+label,'--network','none',
            '--memory','512m','--cpus','1','--pids-limit','100','--tmpfs','/var/lib/postgresql/data:rw,nosuid,size=512m',
            '--env','POSTGRES_PASSWORD','--env','POSTGRES_USER=catalog_fixture','--env','POSTGRES_DB=catalog_upgrade_test',
            image,env={**os.environ,'POSTGRES_PASSWORD':password})
    for _ in range(60):
        ready=sp.run(['docker','exec',name,'pg_isready','-h','127.0.0.1','-U','catalog_fixture','-d','catalog_upgrade_test'],capture_output=True,timeout=10)
        if ready.returncode==0:break
        time.sleep(.2)
    else:raise RuntimeError('Fresh TEST PostgreSQL not ready')
    metadata=json.loads(command('inspect',name).stdout)[0]
    assert metadata['HostConfig']['NetworkMode']=='none' and not metadata['HostConfig'].get('PortBindings')
    assert metadata['Config']['Labels']['ai-flower.marketplace']==label
    receipt['postgres_running_image']=metadata['Image']
    assert receipt['postgres_running_image']==receipt['postgres_image']
    identity=command('exec',name,'psql','-XqAt','-U','catalog_fixture','-d','catalog_upgrade_test','-c',
                     "SELECT json_build_object('database',current_database(),'user',current_user,'system',(pg_control_system()).system_identifier::text,'tables',(SELECT count(*) FROM pg_tables WHERE schemaname='public'))").stdout
    receipt['database_identity']=json.loads(identity)
    assert receipt['database_identity']['tables']==0
    assert receipt['database_identity']['system']!='7710514030705856546'
    if image_only or image_domain_browser:
        sql="CREATE ROLE image_vector_fixture LOGIN PASSWORD '"+password+"'; CREATE DATABASE image_vector_test OWNER image_vector_fixture; ALTER ROLE image_vector_fixture SUPERUSER;"
        command('exec','-i',name,'psql','-XqAt','-v','ON_ERROR_STOP=1','-U','catalog_fixture','-d','catalog_upgrade_test',input=sql.encode())
    if image_domain_browser:
        source=Path('C:/AI-FLOWER.tmp/live-ux-ai-upgrade')
        public=json.loads((source/'catalog-image-vectors.json').read_text(encoding='utf8'))['results']
        unique=list({row['image_sha256']:row for row in public}.values())[:4]
        assert len(unique)==4
        (out/'browser-public-input.json').write_text(json.dumps(dict(catalog=unique)),encoding='utf8')
    args=['run','--rm','--pull=never','--name',name+'-tests','--label','ai-flower.marketplace='+label,
          '--network','container:'+name,'--read-only','--cap-drop=ALL','--security-opt=no-new-privileges',
          '--memory','1g','--cpus','2','--pids-limit','120','--tmpfs','/tmp:rw,nosuid,nodev,size=64m,mode=1777',
          '--mount',f'type=bind,source={ROOT / "backend"},target=/source,readonly','--workdir','/source']
    # Exact test IDs/results are exported into this newly owned evidence directory only.
    assert out.resolve().is_relative_to((ROOT/'output/marketplace-upgrade').resolve())
    args+=['--mount',f'type=bind,source={out},target=/evidence']
    for key in env:args+=['--env',key]
    args+=['--entrypoint','python',tools,'-B','-m','pytest',*tests,'-q','-p','no:cacheprovider','--junitxml=/evidence/junit.xml']
    with (out/'pytest.log').open('xb') as log:
        if claims_browser or finance_browser or costing_browser or refund_browser or image_domain_browser or mixed_browser or external_inbox_browser or community_browser or community_publication_browser:
            process=sp.Popen(['docker',*args],env={**os.environ,**env},stdout=log,stderr=sp.STDOUT)
            try:
                deadline=time.monotonic()+60
                while not (out/'browser-ready.json').exists():
                    if process.poll() is not None or time.monotonic()>deadline:raise RuntimeError('Real TEST browser fixture not ready')
                    time.sleep(.2)
                browser=sp.run(['node',str(ROOT/('frontend/e2e/community-publication-real.mjs' if community_publication_browser else 'frontend/e2e/community-real.mjs' if community_browser else 'frontend/e2e/admin-external-inbox-real.mjs' if external_inbox_browser else 'frontend/e2e/external-mixed-real.mjs' if mixed_browser else 'frontend/e2e/standalone-visual-real.mjs' if standalone_visual_browser else 'frontend/e2e/image-domain-real.mjs' if image_domain_browser else 'frontend/e2e/external-refund-real.mjs' if refund_browser else 'frontend/e2e/external-costing-real.mjs' if costing_browser else 'frontend/e2e/external-finance-real.mjs' if finance_browser else 'frontend/e2e/external-claims-real.mjs')),name+'-tests',str(out)],capture_output=True,timeout=180)
                (out/'browser-command.log').write_bytes(browser.stdout+browser.stderr)
                (out/'browser-result.json').write_text(json.dumps(dict(exit_code=browser.returncode)),encoding='utf-8')
                result=sp.CompletedProcess(process.args,process.wait(timeout=30))
            finally:
                if process.poll() is None:process.terminate()
        else:
            result=sp.run(['docker',*args],env={**os.environ,**env},stdout=log,stderr=sp.STDOUT,timeout=180)
    receipt['test_exit']=result.returncode
    receipt['status']='PASS_SELECTED_POSTGRES_TESTS' if result.returncode==0 else 'FAIL_TESTS'
except Exception as e:
    receipt.update(status='FAIL_SETUP_OR_EXECUTION',error=type(e).__name__+': '+str(e))
finally:
    for resource in (name+'-tests',name):
        item=sp.run(['docker','inspect',resource],capture_output=True,timeout=10)
        if item.returncode==0:
            assert json.loads(item.stdout)[0]['Config']['Labels']['ai-flower.marketplace']==label
            sp.run(['docker','rm','-f',resource],capture_output=True,timeout=20)
    receipt['source_after']=source_hashes()
    receipt['source_unchanged_during_run']=before==receipt['source_after']
    receipt['finished']=datetime.now(timezone.utc).isoformat()
    receipt['files']={p.name:sha256(p.read_bytes()).hexdigest() for p in out.iterdir() if p.is_file()}
    (out/'receipt.json').write_bytes((json.dumps(receipt,indent=2)+'\n').encode())
    print(json.dumps(dict(path=str(out/'receipt.json'),status=receipt['status'],error=receipt.get('error'))))
raise SystemExit(0 if receipt['status'].startswith('PASS') and receipt['source_unchanged_during_run'] else 1)
