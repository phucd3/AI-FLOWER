"""UI qualification inherits every COD safety gate; registry publication stays closed."""
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'.github/scripts'))
from w07_registry import require_publication_scope

class CommercialUIWorkflow(unittest.TestCase):
    def test_exact_ui_branch_keeps_quality_and_no_deploy_or_publication(self):
        source=(ROOT/'.github/workflows/checkout-address-release-regression.yml').read_text(encoding='utf8')
        pre,post=source.split('  w07-hotfix-registry:\n',1)
        self.assertIn('branches: [codex/w08-urgent-final-test, codex/commercial-ui-ux-test]',pre)
        for proof in ('commercial-ui-ux.mjs','test_pending_refund_dispatch.py','test_commercial_cod_fence.py',
                      'w07_p2_contract.py','w07_ci04_contract.py','w07_runtime_contract.py','w07_go_scan.sh',
                      'w07_scan.py','w07_seal.py','w07_cod_contract.py'):
            self.assertIn(proof,pre)
        self.assertNotIn('codex/commercial-ui-ux-test',post.split('steps:',1)[0])
        self.assertIn('default: false',source)
        self.assertIn('cancel-in-progress: false',source)
        self.assertNotRegex(source.lower(),r'railway (?:up|deploy|redeploy|variables)|deploy-hook')
        with patch.dict(os.environ,{'GITHUB_REF_NAME':'codex/commercial-ui-ux-test',
                'GITHUB_EVENT_NAME':'workflow_dispatch','W07_PUBLISH_APPROVED':'true',
                'GITHUB_ACTOR':'phucd3','GITHUB_REPOSITORY':'phucd3/AI-FLOWER'},clear=True):
            with self.assertRaises(ValueError):require_publication_scope()

    @unittest.skipIf(os.name=='nt','Executes the hosted Linux Bash condition')
    def test_real_postgres_fences_run_for_exact_ui_and_cod_names_only(self):
        source=(ROOT/'.github/workflows/checkout-address-release-regression.yml').read_text(encoding='utf8')
        condition=re.search(r'(?m)^\s*(if \[\[.*\]\]; then)\n\s*extra\+=\(tests/test_pending_refund_dispatch.py tests/test_commercial_cod_fence.py\)',source)
        self.assertIsNotNone(condition)
        script=condition[1]+"\nprintf 'enabled'\nelse\nprintf 'closed'\nfi"
        for branch,expected in [('codex/commercial-ui-ux-test','enabled'),('codex/official-cod-release-candidate','enabled'),
                                ('codex/commercial-ui-ux-test-other','closed'),('main','closed')]:
            result=subprocess.run(['bash','-eu','-c',script],env={'PATH':os.environ['PATH'],'GITHUB_REF_NAME':branch},capture_output=True,text=True,timeout=5)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout,expected)
