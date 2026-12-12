"""Bind prospective COD acceptance to the exact certified pair and workflow run."""
import json,os,re,shutil,subprocess,sys,tempfile
from pathlib import Path
from w07_evidence import atomic_json,file_hash,observe_pair,require,run_context

BRANCH='codex/official-cod-release-candidate'
CHECKS=('p2_only','real_browser_http','four_roles','checkout_ui','direct_settlement_ui','failed_return',
        'protected_history_unchanged','positive_wallet_and_ledger_unchanged','provider_and_wallet_closed')
REPORT_KEYS={'status','scope','order_id','parcel_id','job_id','checks','roles','viewports','checkout_ui','direct_settlement_ui'}
LIFECYCLE=(
    'prospective COD with Wallet closed',
    'historical HTTP writes and callback/funding refused',
    'new COD checkout, same-key replay, non-COD denial',
    'Seller prepare, Admin assign, Driver OTP/photos, cash evidence, DIRECT settlement with zero wallet credit',
)
PROTECTED={'orders','parcels','items','payments','deliveries','jobs','events','cases','receipts','wallets','wallet_ledger',
           'origin','attempts','photos','issues','movements','driver_credits','driver_earnings','settlements','obligations','public_media'}


def validate_history(history):
    require(set(history)=={'status','scope','p2_topology_steps','wallet_schema_present','before','after'}
            and history['status']=='PASS' and history['scope']=='SYNTHETIC_TEST_ONLY'
            and type(history['p2_topology_steps']) is int and history['p2_topology_steps']==14
            and history['wallet_schema_present'] is False,'Invalid COD schema/history scope')
    require(history['before']==history['after'] and set(history['before'])==PROTECTED,'COD protected projections changed or missing')
    require(all(isinstance(v,str) and re.fullmatch('[a-f0-9]{64}',v) for k,v in history['before'].items() if k!='public_media'),'Invalid COD projection checksum')
    require(set(history['before']['public_media'])=={'fixture-cover.png','fixture-product.webm'}
            and all(isinstance(v,str) and re.fullmatch('[a-f0-9]{64}',v) for v in history['before']['public_media'].values()),'COD media missing or invalid')


def validate_stock(row, failed):
    require(set(row)=={'status','failed_return','issued_lines','before','after','no_driver_wallet_credit'}
            and row['status']=='PASS' and row['failed_return'] is failed
            and type(row['issued_lines']) is int and row['issued_lines']>0
            and row['no_driver_wallet_credit'] is True,'Invalid COD stock readback')
    require(isinstance(row['before'],dict) and bool(row['before'])
            and set(row['before'])==set(row['after']),'Missing COD stock inventory')
    delta=0
    for key,before in row['before'].items():
        after=row['after'][key]
        for values in (before,after):
            require(set(values)=={'available','wasted','status'}
                    and all(type(values[k]) is int and values[k]>=0 for k in ('available','wasted'))
                    and values['status'] in {'ACTIVE','DEPLETED','CLOSED'},'Invalid COD stock quantity')
        require(before['wasted']==after['wasted'] and before['available']>=after['available'],'Unexpected COD stock direction')
        delta+=before['available']-after['available']
    require(row['before']==row['after'] if failed else delta>0,'COD stock delta inconsistent with lifecycle')


def validate(directory,subjects,context):
    directory=Path(directory)
    proof=json.loads((directory/'cod-contract.json').read_text())
    report=json.loads((directory/'cod-browser-report.json').read_text())
    history_path=directory/'cod-protected-history.json'
    history=json.loads(history_path.read_text())
    require(set(proof)=={'status','context','subjects','checks','report_sha256','history_sha256','failed_return_sha256','failed_history_sha256','stock_sha256','failed_stock_sha256'},'Unexpected COD evidence schema')
    require(proof['status']=='PASS' and proof['context']==context,'COD evidence from another run or failed acceptance')
    require(proof['subjects']==subjects,'COD evidence belongs to another image pair')
    require(set(proof['checks'])==set(CHECKS) and all(type(x) is bool and x for x in proof['checks'].values()),'COD acceptance incomplete')
    require(isinstance(proof['report_sha256'],str) and re.fullmatch('[a-f0-9]{64}',proof['report_sha256']) is not None,'Invalid COD report digest')
    require(proof['report_sha256']==file_hash(directory/'cod-browser-report.json'),'COD Browser report replaced')
    require(proof['history_sha256']==file_hash(history_path),'COD history receipt replaced')
    validate_history(history)
    require(set(report)==REPORT_KEYS and report['status']=='PASS','COD Browser result incomplete')
    require(report['scope']=='SYNTHETIC_TEST_REAL_BROWSER_HTTP_FASTAPI_POSTGRES_NO_INTERNAL_API_MOCK','Unexpected COD fixture scope')
    require(type(report['roles']) is int and report['roles']==4 and report['viewports']==[360,1440],'COD role or responsive coverage missing')
    require(report['checkout_ui'] is True and report['direct_settlement_ui'] is True,'COD user controls not exercised')
    require(report['checks']==list(LIFECYCLE),'Missing COD lifecycle results')
    require(all(type(report[k]) is int and report[k]>6 for k in ('order_id','parcel_id','job_id')),'New COD cohort identifiers invalid')
    failure_path=directory/'cod-failed-return.json'
    failure=json.loads(failure_path.read_text())
    require(proof['failed_return_sha256']==file_hash(failure_path),'Failed-return receipt replaced')
    require(set(failure)=={'status','scope','mode','order_id','parcel_id','job_id','stock_returned','wallet_credit'}
            and failure['status']=='PASS' and failure['scope']==report['scope'] and failure['mode']=='FAILED_RETURN'
            and failure['stock_returned'] is True and failure['wallet_credit'] is False
            and all(type(failure[k]) is int and failure[k]>6 for k in ('order_id','parcel_id','job_id')),'Failed COD return not verified')
    failed_history=directory/'cod-failed-history.json'
    require(proof['failed_history_sha256']==file_hash(failed_history),'Failed-return history replaced')
    restored=json.loads(failed_history.read_text())
    validate_history(restored)
    for name,key,failed in [('cod-stock.json','stock_sha256',False),('cod-failed-stock.json','failed_stock_sha256',True)]:
        path=directory/name
        require(proof[key]==file_hash(path),'COD stock readback replaced')
        validate_stock(json.loads(path.read_text()),failed)
    return proof


def run(directory):
    require(os.environ.get('GITHUB_REF_NAME')in {BRANCH, 'codex/commercial-ui-ux-test', 'codex/business-qa'},'COD release branch required')
    directory=Path(directory)
    # Never retain a PASS receipt if retry, cancellation or the child fails.
    (directory/'cod-contract.json').unlink(missing_ok=True)
    (directory/'cod-browser-report.json').unlink(missing_ok=True)
    (directory/'cod-protected-history.json').unlink(missing_ok=True)
    (directory/'cod-failed-return.json').unlink(missing_ok=True)
    (directory/'cod-failed-history.json').unlink(missing_ok=True)
    (directory/'cod-stock.json').unlink(missing_ok=True)
    (directory/'cod-failed-stock.json').unlink(missing_ok=True)
    context=run_context();subjects=observe_pair(context['revision'])
    bindings=json.loads((directory/'w07-image-bindings.json').read_text())
    require(bindings=={'context':context,'subjects':subjects},'COD initial binding mismatch')
    browser=Path(tempfile.mkdtemp(prefix='cod-browser-',dir=directory.parent))
    root=Path(__file__).resolve().parents[2]
    subprocess.run([sys.executable,str(root/'backend/tests/integration/run_commercial_release.py'),
                    '--reuse-staging','--cod-only'],cwd=root,env={**os.environ,'COD_BROWSER_EVIDENCE':str(browser),'COD_BROWSER_FAILED_RETURN':'0'},check=True,timeout=600)
    failed_browser=Path(tempfile.mkdtemp(prefix='cod-browser-return-',dir=directory.parent))
    subprocess.run([sys.executable,str(root/'backend/tests/integration/run_commercial_release.py'),
                    '--reuse-staging','--cod-only'],cwd=root,
                   env={**os.environ,'COD_BROWSER_EVIDENCE':str(failed_browser),'COD_BROWSER_FAILED_RETURN':'1'},check=True,timeout=600)
    require(observe_pair(context['revision'])==subjects,'COD image pair changed during acceptance')
    shutil.copyfile(browser/'results.json',directory/'cod-browser-report.json')
    shutil.copyfile(browser/'protected-history.json',directory/'cod-protected-history.json')
    shutil.copyfile(failed_browser/'results.json',directory/'cod-failed-return.json')
    shutil.copyfile(failed_browser/'protected-history.json',directory/'cod-failed-history.json')
    shutil.copyfile(browser/'stock-readback.json',directory/'cod-stock.json')
    shutil.copyfile(failed_browser/'stock-readback.json',directory/'cod-failed-stock.json')
    proof={'status':'PASS','context':context,'subjects':subjects,'checks':{key:True for key in CHECKS},
           'report_sha256':file_hash(directory/'cod-browser-report.json'),
           'history_sha256':file_hash(directory/'cod-protected-history.json'),
           'failed_return_sha256':file_hash(directory/'cod-failed-return.json'),
           'failed_history_sha256':file_hash(directory/'cod-failed-history.json'),
           'stock_sha256':file_hash(directory/'cod-stock.json'),
           'failed_stock_sha256':file_hash(directory/'cod-failed-stock.json')}
    atomic_json(directory/'cod-contract.json',proof)
    validate(directory,subjects,context)


if __name__=='__main__':run(sys.argv[1])
