from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from business_pg_closure import POSTGRES, cases
from w08_browser_closure import PROFILES, admitted_receipt, run_bridges


class BrowserClosure(unittest.TestCase):
    node = "test_external_finance::test_browser_real_finance_fixture"
    sha = "a" * 40

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.path = self.root / "postgres-disposable" / "receipt.json"
        self.path.parent.mkdir()
        self.now = datetime.now(timezone.utc)
        self.artifacts = {
            "junit.xml": '<testsuite><testcase classname="tests.test_external_finance" name="test_browser_real_finance_fixture"/></testsuite>',
            "browser-result.json": '{"exit_code":0}',
        }
        self.report = {
            "worktree_head": self.sha, "test_exit": 0, "status": "PASS_SELECTED_POSTGRES_TESTS",
            "cloud_actions": False, "source_unchanged_during_run": True,
            "source_before": {"test.py": "x"}, "source_after": {"test.py": "x"},
            "resources": {"network": "none", "ports": []},
            "postgres_image_ref": POSTGRES,
            "postgres_image": "sha256:" + "e" * 64,
            "postgres_running_image": "sha256:" + "e" * 64,
            "database_identity": {"database": "catalog_upgrade_test", "user": "catalog_fixture", "tables": 0},
            "started": self.now.isoformat(), "finished": self.now.isoformat(),
        }

    def write(self):
        self.report["files"] = {}
        for name, value in self.artifacts.items():
            payload = value.encode()
            (self.path.parent / name).write_bytes(payload)
            self.report["files"][name] = hashlib.sha256(payload).hexdigest()
        self.path.write_text(json.dumps(self.report), encoding="utf8")

    def admit(self, before=()):
        return admitted_receipt(self.path, self.root, self.sha, self.node, self.now, before, cases, POSTGRES)

    def test_accepts_only_fresh_evidence_for_one_passing_exact_id(self):
        self.write()
        self.assertEqual(self.admit()["profile"], PROFILES[self.node])

    def test_rejects_foreign_revision_stale_and_reused_receipts(self):
        self.write()
        with self.assertRaises(ValueError):
            self.admit(before={self.path.parent})
        for key, wrong in (("worktree_head", "b" * 40), ("started", (self.now - timedelta(seconds=1)).isoformat())):
            with self.subTest(key=key):
                expected = self.report[key]
                self.report[key] = wrong
                self.write()
                with self.assertRaises(ValueError):
                    self.admit()
                self.report[key] = expected

    def test_rejects_missing_or_tampered_artifacts(self):
        self.write()
        target = self.path.parent / "browser-result.json"
        target.unlink()
        with self.assertRaises(ValueError):
            self.admit()
        target.write_text('{"exit_code":1}', encoding="utf8")
        with self.assertRaises(ValueError):
            self.admit()

    def test_rejects_real_browser_failure_even_when_pytest_says_pass(self):
        self.artifacts["browser-result.json"] = '{"exit_code":1}'
        self.write()
        with self.assertRaises(ValueError):
            self.admit()

    def test_rejects_browser_output_from_another_postgres_image(self):
        for key, alternate in (("postgres_image_ref", "pgvector/pgvector:latest"),
                               ("postgres_running_image", "sha256:" + "b" * 64)):
            with self.subTest(key=key):
                expected = self.report[key]
                self.report[key] = alternate
                self.write()
                with self.assertRaises(ValueError):
                    self.admit()
                self.report[key] = expected

    def test_rejects_duplicate_or_skipped_nodes(self):
        xml = self.artifacts["junit.xml"]
        node = xml.removeprefix("<testsuite>").removesuffix("</testsuite>")
        for testcases in (node + node, node.replace("/>", "><skipped/></testcase>")):
            with self.subTest(testcases=testcases):
                self.artifacts["junit.xml"] = "<testsuite>" + testcases + "</testsuite>"
                self.write()
                with self.assertRaises(ValueError):
                    self.admit()

    def test_does_not_run_profile_from_dirty_checkout_with_matching_head(self):
        responses = [Mock(stdout=self.sha + '\n'), Mock(stdout=' M frontend/src/components/AIChat.jsx\n')]
        with patch('w08_browser_closure.subprocess.run', side_effect=responses) as run:
            result = run_bridges(self.root, self.sha, {self.node}, cases, POSTGRES)
        self.assertEqual(result[self.node]['status'], 'BLOCKED')
        self.assertEqual(run.call_count, 2)
        self.assertTrue(all(call.args[0][0] == 'git' for call in run.call_args_list))

    def test_does_not_admit_profile_when_checkout_changed_during_run(self):
        responses = [Mock(stdout=self.sha + '\n'), Mock(stdout=''), Mock(stdout=b'{}'),
                     Mock(stdout=self.sha + '\n'), Mock(stdout=' M frontend/src/components/AIChat.jsx\n')]
        with (patch('w08_browser_closure.subprocess.run', side_effect=responses) as run,
              patch('w08_browser_closure.admitted_receipt') as admit):
            result = run_bridges(self.root, self.sha, {self.node}, cases, POSTGRES)
        self.assertEqual(result[self.node]['status'], 'BLOCKED')
        self.assertEqual(run.call_count, 5)
        admit.assert_not_called()
