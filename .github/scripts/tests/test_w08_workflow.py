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


if __name__ == '__main__':
    unittest.main()
