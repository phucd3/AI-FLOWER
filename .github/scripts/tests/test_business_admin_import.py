"""The Admin fixture must load in the isolated Hosted script entry point."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / '.github/scripts/business_admin_browser.py'


class AdminFixtureImport(unittest.TestCase):
    def test_real_fixture_loads_without_pythonpath_or_pytest_import_side_effects(self):
        source = '''
import importlib.util, subprocess, sys
from pathlib import Path
from unittest.mock import patch
path = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location('isolated_admin', path)
admin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin)
before = list(sys.path)
assert str(admin.ROOT / 'backend/tests/integration') not in before
assert 'browser_transport_readiness' not in sys.modules
with patch.object(subprocess, 'run', side_effect=AssertionError('Import must not run processes')), patch.object(subprocess, 'check_output', side_effect=AssertionError('Import must not inspect Docker')):
    fixture = admin.load_fixture()
assert sys.path == before
assert fixture.ORIGIN == 'https://pilot.flower.test'
assert callable(fixture.main) and callable(fixture.wait_browser_transport)
assert Path(fixture.wait_browser_transport.__globals__['__file__']).resolve() == admin.ROOT / 'backend/tests/integration/browser_transport_readiness.py'
'''
        result = subprocess.run([sys.executable, '-I', '-c', source, str(SCRIPT)],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_import_failure_restores_path_and_preserves_original_exception(self):
        spec = importlib.util.spec_from_file_location('failing_admin', SCRIPT)
        admin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(admin)
        before = list(sys.path)
        original = RuntimeError('fixture import failed')
        with patch.object(admin.importlib.machinery.SourceFileLoader, 'exec_module', side_effect=original):
            with self.assertRaises(RuntimeError) as error:
                admin.load_fixture()
        self.assertIs(error.exception, original)
        self.assertEqual(sys.path, before)


if __name__ == '__main__':
    unittest.main()
