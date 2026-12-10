"""Prospective COD proof must bind UI, protected history, pair and producer run."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from w07_cod_contract import BRANCH, CHECKS, LIFECYCLE, PROTECTED, validate
from w07_certification import verify_pair
from w07_evidence import file_hash
from w07_fixture import CONTEXT, ENV, REVISION, fixture, observation, save


class CODContract(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.subjects, self.registries = fixture(self.root)
        self.report = dict(status='PASS', scope='SYNTHETIC_TEST_REAL_BROWSER_HTTP_FASTAPI_POSTGRES_NO_INTERNAL_API_MOCK',
                           order_id=7, parcel_id=7, job_id=7, roles=4, viewports=[360,1440],
                           checkout_ui=True, direct_settlement_ui=True, checks=list(LIFECYCLE))
        save(self.root/'cod-browser-report.json', self.report)
        self.history={key:'a'*64 for key in PROTECTED}
        self.history['public_media']={'fixture-cover.png':'b'*64,'fixture-product.webm':'c'*64}
        save(self.root/'cod-protected-history.json',dict(status='PASS',scope='SYNTHETIC_TEST_ONLY',p2_topology_steps=14,wallet_schema_present=False,before=self.history,after=self.history))
        save(self.root/'cod-failed-history.json',dict(status='PASS',scope='SYNTHETIC_TEST_ONLY',p2_topology_steps=14,wallet_schema_present=False,before=self.history,after=self.history))
        save(self.root/'cod-failed-return.json',dict(status='PASS',scope=self.report['scope'],mode='FAILED_RETURN',
             order_id=7,parcel_id=7,job_id=7,stock_returned=True,wallet_credit=False))
        for name,failed in [('cod-stock.json',False),('cod-failed-stock.json',True)]:
            save(self.root/name,dict(status='PASS',failed_return=failed,issued_lines=1,no_driver_wallet_credit=True,
                 before={'1':dict(available=7,wasted=0,status='ACTIVE')},
                 after={'1':dict(available=7 if failed else 6,wasted=0,status='ACTIVE')}))
        self.proof = dict(status='PASS', context=CONTEXT, subjects=self.subjects,
                          checks={key:True for key in CHECKS}, report_sha256=file_hash(self.root/'cod-browser-report.json'),
                          history_sha256=file_hash(self.root/'cod-protected-history.json'),
                          failed_return_sha256=file_hash(self.root/'cod-failed-return.json'),
                          failed_history_sha256=file_hash(self.root/'cod-failed-history.json'),
                          stock_sha256=file_hash(self.root/'cod-stock.json'),
                          failed_stock_sha256=file_hash(self.root/'cod-failed-stock.json'))
        save(self.root/'cod-contract.json',self.proof)

    def gate(self):
        with patch.dict('os.environ',{**ENV,'GITHUB_REF_NAME':BRANCH}), observation(self.root,self.subjects):
            return verify_pair(self.root,REVISION)

    def test_complete_pair_requires_cod_on_the_cod_branch(self):
        self.assertEqual(self.gate()['status'],'PASS')
        (self.root/'cod-contract.json').unlink()
        with self.assertRaises(FileNotFoundError):self.gate()

    def test_ui_release_requires_the_same_exact_pair_cod_proof(self):
        with patch.dict('os.environ',{**ENV,'GITHUB_REF_NAME':'codex/commercial-ui-ux-test'}), observation(self.root,self.subjects):
            self.assertEqual(verify_pair(self.root,REVISION)['status'],'PASS')
            (self.root/'cod-contract.json').unlink()
            with self.assertRaises(FileNotFoundError):verify_pair(self.root,REVISION)

    def test_each_gate_is_exact_boolean_true(self):
        for key in CHECKS:
            for bad in (False,1,None):
                row=deepcopy(self.proof);row['checks'][key]=bad
                save(self.root/'cod-contract.json',row)
                with self.subTest(key=key,bad=bad),self.assertRaises(ValueError):self.gate()

    def test_wrong_pair_run_revision_and_replaced_report(self):
        for key,bad in [('subjects',{'other':self.subjects['backend']}),('context',{**CONTEXT,'run_id':'999'}),
                        ('context',{**CONTEXT,'revision':'b'*40}),('report_sha256','f'*64),('report_sha256','z'*64)]:
            save(self.root/'cod-contract.json',{**self.proof,key:bad})
            with self.subTest(key=key),self.assertRaises(ValueError):self.gate()

    def test_incomplete_browser_report_even_when_rehashed(self):
        for key,bad in [('roles',3),('viewports',[1440]),('checkout_ui',False),('direct_settlement_ui',False),
                        ('order_id',6),('job_id','7'),('scope','MOCKED'),('checks',[]),('checks',['a','b','c','d'])]:
            save(self.root/'cod-browser-report.json',{**self.report,key:bad})
            save(self.root/'cod-contract.json',{**self.proof,'report_sha256':file_hash(self.root/'cod-browser-report.json')})
            with self.subTest(key=key),self.assertRaises(ValueError):self.gate()

    def test_changed_or_incomplete_protected_history_even_when_rehashed(self):
        for mutate in (lambda h:h['after'].update(wallets='f'*64),lambda h:h['before'].pop('origin'),
                       lambda h:h.update(p2_topology_steps=13),lambda h:h.update(wallet_schema_present=True)):
            row=dict(status='PASS',scope='SYNTHETIC_TEST_ONLY',p2_topology_steps=14,wallet_schema_present=False,
                     before=deepcopy(self.history),after=deepcopy(self.history))
            mutate(row);save(self.root/'cod-protected-history.json',row)
            save(self.root/'cod-contract.json',{**self.proof,'history_sha256':file_hash(self.root/'cod-protected-history.json')})
            with self.assertRaises(ValueError):self.gate()

    def test_failed_history_uses_same_digest_and_media_schema(self):
        for bad in ('wallets','public_media'):
            before=deepcopy(self.history)
            before[bad]='not-a-checksum' if bad=='wallets' else {}
            save(self.root/'cod-failed-history.json',dict(status='PASS',scope='SYNTHETIC_TEST_ONLY',p2_topology_steps=14,wallet_schema_present=False,before=before,after=before))
            save(self.root/'cod-contract.json',{**self.proof,'failed_history_sha256':file_hash(self.root/'cod-failed-history.json')})
            with self.subTest(field=bad),self.assertRaises(ValueError):self.gate()

    def test_stock_readback_missing_malformed_or_wrong_delta(self):
        original=json.loads((self.root/'cod-failed-stock.json').read_text())
        for key,bad in [('no_driver_wallet_credit',False),('failed_return',False),('issued_lines',True),
                        ('after',{'1':dict(available=6,wasted=0,status='ACTIVE')}),
                        ('after',{'1':dict(available=7,wasted=1,status='ACTIVE')})]:
            row=deepcopy(original);row[key]=bad
            save(self.root/'cod-failed-stock.json',row)
            save(self.root/'cod-contract.json',{**self.proof,'failed_stock_sha256':file_hash(self.root/'cod-failed-stock.json')})
            with self.subTest(field=key),self.assertRaises(ValueError):self.gate()


if __name__=='__main__':unittest.main()
