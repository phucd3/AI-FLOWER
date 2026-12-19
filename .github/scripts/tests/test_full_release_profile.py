"""Regression for explicit release request admission and complete PostgreSQL selection."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from business_pg_closure import cases, full_certification, groups_for, sanitize_junit
from w07_registry import require_publication_scope


class FullReleaseProfile(unittest.TestCase):
    revision = "1" * 40
    context = {
        "FLOWER_FULL_CERTIFICATION": "1",
        "GITHUB_SHA": revision,
        "FLOWER_CERTIFICATION_SHA": revision,
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REF_TYPE": "branch",
        "GITHUB_REF_NAME": "codex/no-deploy-payos-closure",
        "GITHUB_ACTOR": "phucd3",
        "FLOWER_TRIGGERING_ACTOR": "phucd3",
        "GITHUB_REPOSITORY": "phucd3/AI-FLOWER",
        "W07_PUBLISH_APPROVED": "false",
    }

    def test_full_mode_has_no_branch_name_dependency_and_publish_is_separate(self):
        with patch.dict(os.environ, self.context, clear=True):
            self.assertTrue(full_certification())
            with self.assertRaises(ValueError):
                require_publication_scope()
            with patch.dict(os.environ, {"W07_PUBLISH_APPROVED": "true"}):
                require_publication_scope()
                os.environ["GITHUB_REF_NAME"] = "codex/another-isolated-candidate"
                require_publication_scope()

    def test_wrong_sha_actor_event_ref_or_repository_refuse_full_mode(self):
        values = {"GITHUB_SHA": "2" * 40, "FLOWER_CERTIFICATION_SHA": self.revision[:7],
                  "GITHUB_EVENT_NAME": "push", "GITHUB_REF_TYPE": "tag",
                  "GITHUB_ACTOR": "someone", "FLOWER_TRIGGERING_ACTOR": "someone",
                  "GITHUB_REPOSITORY": "different/repository"}
        for key, value in values.items():
            with self.subTest(key=key), patch.dict(os.environ, {**self.context, key: value}, clear=True):
                with self.assertRaises(ValueError):
                    full_certification()

    def test_full_profile_selects_required_finance_suites_and_only_supported_pg_nodes(self):
        tests = groups_for({
            "test_external_refund_workflow::test_concurrency": "Requires PostgreSQL",
            "test_external_refund_workflow::test_browser": "Requires actual browser",
            "test_customer_checkout::test_bridge": "Requires actual Chrome or Edge and admitted PostgreSQL",
            "test_standalone_visual_search::test_exact_vectors": "Requires image-vector PostgreSQL",
            "test_finance_migration_pg::test_same_node[id1]": "Requires PostgreSQL",
        })
        pg_cases = tests["catalog"][3]
        self.assertIn("test_external_refund_workflow.py::test_concurrency", pg_cases)
        self.assertNotIn("test_external_refund_workflow.py::test_browser", pg_cases)
        self.assertNotIn("test_customer_checkout.py::test_bridge", pg_cases)
        self.assertIn("test_finance_migration_pg.py::test_same_node[id1]", pg_cases)
        self.assertIn("test_standalone_visual_search.py::test_exact_vectors", tests["image-vector"][3])
        self.assertIn("test_payos_checkout.py", tests["payos"][3])
        for module in ("test_prepaid_driver_payos_pg", "test_external_mixed_cart", "test_local_shipping_checkout_pg",
                       "test_local_shipping_funding_pg", "test_local_shipping_settlement_pg",
                       "test_minimum_order_payable_pg", "payos_migration_rehearsal"):
            self.assertIn(module + ".py", pg_cases)

    def test_shareable_junit_keeps_outcomes_without_fixture_output(self):
        with tempfile.TemporaryDirectory() as directory:
            source, public = (Path(directory) / name for name in ("source.xml", "public.xml"))
            source.write_text(
                '<testsuite><testcase classname="test_order" name="refund">'
                '<failure message="fixture private">fixture private</failure>'
                '<system-out>fixture private</system-out></testcase>'
                '<properties><property name="fixture private"/></properties></testsuite>',
                encoding="utf-8",
            )
            sanitize_junit(source, public)
            self.assertEqual(cases(public), {"test_order::refund": ("FAIL", "")})
            self.assertNotIn("fixture private", public.read_text(encoding="utf-8"))
