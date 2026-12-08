"""LOCAL branch/publication contract; never a hosted CI or registry PASS."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from w07_registry import require_publication_scope

ROOT=Path(__file__).resolve().parents[3]
BRANCH='codex/official-cod-release-candidate'

class OperationalWorkflow(unittest.TestCase):
    def test_owner_manual_scope_only_for_the_two_qualified_branch_names(self):
        env={'GITHUB_REF_NAME':BRANCH,'GITHUB_EVENT_NAME':'workflow_dispatch',
             'W07_PUBLISH_APPROVED':'true','GITHUB_ACTOR':'phucd3','GITHUB_REPOSITORY':'phucd3/AI-FLOWER'}
        for branch in (BRANCH,'codex/w07-security-hotfix','codex/w07-official-commerce-test','codex/w08-urgent-final-test'):
            with patch.dict(os.environ,{**env,'GITHUB_REF_NAME':branch},clear=True):require_publication_scope()
        for key,bad in [('GITHUB_REF_NAME','main'),('GITHUB_REF_NAME',BRANCH+'-other'),
                        ('GITHUB_EVENT_NAME','push'),('W07_PUBLISH_APPROVED','false'),
                        ('GITHUB_ACTOR','not-owner'),('GITHUB_REPOSITORY','some/fork')]:
            with self.subTest(key=key,bad=bad),patch.dict(os.environ,{**env,key:bad},clear=True):
                with self.assertRaises(ValueError):require_publication_scope()

    def test_workflow_has_the_same_release_gates_and_safe_defaults(self):
        text=(ROOT/'.github/workflows/checkout-address-release-regression.yml').read_text(encoding='utf-8')
        self.assertIn('branches: [codex/w08-urgent-final-test]',text)
        self.assertIn('default: false',text)
        self.assertIn('cancel-in-progress: false',text)
        self.assertIn("continue-on-error: ${{ !contains(fromJSON('[\"codex/w08-urgent-final-test\",\"codex/official-cod-release-candidate\"]'), github.ref_name) }}",text)
        self.assertIn('node --test test/*.test.js',text)
        self.assertIn('--reuse-staging --operational-only',text)
        pre=text.split('  w07-hotfix-certification:\n',1)[1].split('  w07-hotfix-registry:\n',1)[0]
        self.assertIn(BRANCH,pre)
        self.assertLess(pre.index('id: w07_bind'),pre.index('id: w07_operational'))
        setup=pre.split('      - name: Prepare operational Browser and pinned disposable PostgreSQL\n',1)[1].split('      - name:',1)[0]
        for prerequisite in ('npm ci','playwright install --with-deps chromium','BROWSER_EXECUTABLE=','docker pull pgvector/pgvector@sha256:484e8380'):
            self.assertIn(prerequisite,setup)
        self.assertLess(pre.index('id: w07_operational'),pre.index('id: w07_certify'))
        self.assertIn('COMMERCIAL_TEST_API_IMAGE=$DEMO_RELEASE_BACKEND_ID',pre)
        self.assertIn('COMMERCIAL_TEST_WEB_IMAGE=$DEMO_RELEASE_FRONTEND_ID',pre)
        self.assertIn('\"operational\":\"${{ steps.w07_operational.outcome }}\"',pre)
        self.assertIn('needs: [secret-scan, backend-unit, regression]',pre)
        for required in ('w07_go_scan.sh','w07_p2_contract.py','w07_runtime_contract.py','w07_ci04_contract.py','w07_scan.py','w07_seal.py'):
            self.assertIn(required,pre)
        self.assertIn('w07_go_run.py',(ROOT/'.github/scripts/w07_go_scan.sh').read_text(encoding='utf-8'))
        post=text.split('  w07-hotfix-registry:\n',1)[1]
        for required in ('workflow_dispatch','inputs.publish_hotfix','github.actor == github.repository_owner',BRANCH):
            self.assertIn(required,post)
        self.assertIn('needs: [w07-hotfix-certification]',post)
        self.assertIn('python .github/scripts/w07_registry.py',post)

if __name__=='__main__':unittest.main()
