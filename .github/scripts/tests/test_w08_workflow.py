"""W08 must retain the shared security contract without scheduling W07 or LIVE."""

from pathlib import Path
from hashlib import sha256
import re
import unittest

ROOT = Path(__file__).resolve().parents[3]


class W08Workflow(unittest.TestCase):
    def test_history_policy_is_exactly_the_existing_approved_three_fingerprints(self):
        policy = (ROOT / '.gitleaksignore').read_bytes().replace(b'\r\n', b'\n')
        self.assertEqual(sha256(policy).hexdigest(), '53cbc8b3876fd85836b533eaf37d8656963f46f9e7c6daf268e8623700a2b6ed')
        rows = [line for line in policy.decode().splitlines() if line and not line.startswith('#')]
        self.assertEqual(len(rows), 3)

    def test_complete_runtime_fixture_is_tracked_and_readable(self):
        directory = ROOT / '.github/scripts/w07_contract'
        for name in ('hold.caddy', 'upstream.py', 'probe.py', 'health_server.py', 'timezone_fixture.py'):
            with self.subTest(name=name):
                self.assertTrue((directory / name).is_file())
                self.assertTrue((directory / name).read_bytes())

    def test_only_w08_push_and_manual_publication_never_deploy(self):
        text = (ROOT / '.github/workflows/checkout-address-release-regression.yml').read_text()
        triggers = text.split('permissions:', 1)[0]
        self.assertIn('branches: [codex/w08-urgent-final-test, codex/commercial-ui-ux-test]', triggers)
        self.assertNotIn('pull_request:', triggers)
        self.assertIn('default: false', triggers)
        self.assertNotRegex(text.lower(), r'railway (up|deploy|redeploy|variables)|deploy-hook|curl.*railway')
        self.assertIn('group: w08-final-release-certification', text)
        self.assertIn('cancel-in-progress: false', text)
        self.assertIn('needs: [secret-scan, backend-unit, regression]', text)
        self.assertIn('node --test test/*.test.js', text)
        self.assertIn('run: node e2e/account-wallet.mjs', text)
        self.assertIn('name: w08-wallet-clock-regression', text)
        self.assertIn('python -B backend/tests/integration/run_academic_public.py', text)
        self.assertIn('ACADEMIC_TEST_API_IMAGE="$COMMERCIAL_TEST_API_IMAGE"', text)
        self.assertIn('args+=(--wallet-rehearsal)', text)
        rehearsal = text.split('args=(--reuse-staging --rehearsal)', 1)[1].split('python -B backend/tests/integration/run_commercial_release.py', 1)[0]
        self.assertIn('codex/w08-urgent-final-test', rehearsal)
        self.assertIn('check_w07_schema_contract.py', rehearsal)
        for step in ('-W06Browser', '-W084', 'w07_p2_contract.py', 'w07_runtime_contract.py',
                     'w07_ci04_contract.py', 'w07_go_scan.sh', 'w07_scan.py', 'w07_seal.py'):
            with self.subTest(step=step):
                self.assertIn(step, text)
        for action in re.findall(r'uses:\s+([^\s]+)', text):
            self.assertRegex(action, r'^[^@]+@[a-f0-9]{40}$')

    def test_registry_is_separate_from_live_and_old_w07_tags(self):
        text = (ROOT / '.github/scripts/w07_registry.py').read_text()
        self.assertIn('"codex/w08-urgent-final-test", "codex/official-cod-release-candidate"', text)
        self.assertIn('"cod-sha-"', text)
        self.assertIn('"w08-sha-"', text)
        self.assertNotIn('tag = "w07-sha-"', text)
        self.assertIn('verify_pair(evidence, revision, transferred=True)', text)
        self.assertIn('scan_pair(', text)

    def test_mandatory_uploads_follow_their_successful_producers(self):
        workflow = (ROOT / '.github/workflows/checkout-address-release-regression.yml').read_text()
        steps = {}
        for section in workflow.split('      - name: ')[1:]:
            name, body = section.split('\n', 1)
            steps[name] = body
        expected = {
            'Upload isolated Academic regression evidence': ['academic_regression'],
            'Upload PREP-03C browser evidence': ['commercial_browser'],
            'Upload W08 wallet four-role screenshots': ['wallet_regression'],
            'Upload operational Browser evidence': ['w07_operational'],
            'Upload Business QA qualification evidence': ['business_admin', 'business_voucher', 'business_auth'],
        }
        for step, producer_ids in expected.items():
            with self.subTest(upload=step):
                conditions = steps[step].splitlines()[0].strip()
                for producer in producer_ids:
                    self.assertIn(f"steps.{producer}.outcome == 'success'", conditions)
                    self.assertEqual(workflow.count(f'        id: {producer}\n'), 1)
                self.assertIn('if-no-files-found: error', steps[step])
        self.assertIn('if: always()', steps['Enforce Final TEST RC security policy'])
        self.assertIn('rc_security_gate.py', steps['Enforce Final TEST RC security policy'])

    def test_local_preflight_requires_the_bound_scan_gate(self):
        script = (ROOT / '.github/scripts/w08_linux_preflight.sh').read_text()
        self.assertIn('if "$go_done" && "$scan_done"; then', script)
        self.assertIn('run_gate scanner-and-runtime-admission', script)
        self.assertIn('verify_pair(sys.argv[1], sys.argv[2], sealed=False)', script)
        self.assertIn('blocked scanner-and-runtime-admission', script)
        self.assertIn("! -name '*-raw.xml' ! -name 'raw-*.xml'", script)

    def test_pg_raw_junit_stays_outside_the_published_evidence_tree(self):
        script = (ROOT / '.github/scripts/business_pg_closure.py').read_text()
        self.assertIn('with TemporaryDirectory(prefix="flower-pg-junit-") as private:', script)
        self.assertIn('raw_junit = Path(private) / "raw-results.xml"', script)
        self.assertIn('sanitize_junit(raw_junit, directory/"results.xml")', script)


if __name__ == '__main__':
    unittest.main()
