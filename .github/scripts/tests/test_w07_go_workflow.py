"""Execute the sanitizer and model only the small GitHub condition subset in scope.
This is LOCAL workflow contract simulation, never a hosted Actions PASS claim.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_w07_go_diagnostics import CANARY, IMAGE, RUN_ENV, events
from w07_fixture import CONTEXT, save
from w07_diagnostics import summarize
from w07_go_run import initialize

ROOT = Path(__file__).resolve().parents[3]


def workflow_step(name):
    content = (
        ROOT / ".github/workflows/checkout-address-release-regression.yml"
    ).read_text()
    job = content.split("  w07-hotfix-certification:\n", 1)[1].split(
        "  w07-hotfix-registry:\n", 1
    )[0]
    block = job.split("      - name: " + name + "\n", 1)[1].split("      - ", 1)[0]
    match = re.search(r"^        if: (.+)$", block, re.M)
    condition = match.group(1) if match else None
    return condition, block


def runs(condition, outcome):
    # Actual GitHub implicit success() semantics; do not evaluate arbitrary YAML/code.
    if condition == "always()":
        return True
    if condition is None:
        return outcome == "success"
    if condition == "always() && !cancelled()":
        return outcome != "cancelled"
    if (
        condition
        == ("github.event_name == 'workflow_dispatch' && inputs.publish_hotfix && !inputs.export_certified_pair && github.actor == github.repository_owner"
            " && github.triggering_actor == github.repository_owner")
    ):
        return outcome == "success"  # permitted event/input/actor in this fixture
    if condition == "success() && steps.w08_archive_export.outcome == 'success'":
        return outcome == "success"
    raise ValueError("Unexpected workflow condition; contract needs review")


class GoWorkflowFailures(unittest.TestCase):
    def test_archive_export_requires_success_and_cannot_publish_to_ghcr(self):
        stage, _ = workflow_step("Stage verified archives for archive-only export")
        upload, block = workflow_step("Export certified archives without GHCR")
        for required in (
            "success()", "inputs.export_certified_pair", "!inputs.publish_hotfix",
            "inputs.full_certification", "inputs.expected_sha == github.sha",
            "github.run_attempt == '1'", "github.actor == github.repository_owner",
            "github.triggering_actor == github.repository_owner",
            "needs.secret-scan.result == 'success'", "needs.backend-unit.result == 'success'",
            "needs.regression.result == 'success'", "steps.w07_certify.outcome == 'success'",
        ):
            self.assertIn(required, stage)
        self.assertIn("retention-days: 1", block)
        text = (ROOT / ".github/workflows/checkout-address-release-regression.yml").read_text()
        registry = text.split("  w07-hotfix-registry:\n", 1)[1].split("    needs:", 1)[0]
        self.assertIn("inputs.publish_hotfix && !inputs.export_certified_pair", registry)
        self.assertTrue(runs(upload, "success"))

    def test_failure_cancel_timeout_skip_upload_only_allowlisted_diagnostic(self):
        generate, _ = workflow_step("Produce sanitized pre diagnostics")
        upload, block = workflow_step("Upload sanitized pre diagnostics")
        certified, _ = workflow_step("Upload certification evidence")
        archives, _ = workflow_step("Upload certified archives")
        archive_only, _ = workflow_step("Export certified archives without GHCR")
        path_line = re.search(r"^          path: (.+)$", block, re.M).group(1)
        for outcome in ("success", "failure", "cancelled", "timeout", "skipped"):
            with self.subTest(
                outcome=outcome
            ), tempfile.TemporaryDirectory() as d, patch.dict(os.environ, RUN_ENV):
                parent = Path(d)
                root = parent / "demo-public-images"
                root.mkdir()
                save(
                    root / "w07-image-bindings.json",
                    {"context": CONTEXT, "subjects": {"frontend": IMAGE}},
                )
                initialize(root)
                # Raw failure input must not be selected by the artifact path.
                (root / "go-source.jsonl").write_text(CANARY)
                self.assertTrue(runs(generate, outcome))
                with patch.dict(
                    os.environ,
                    {
                        "W07_STAGE_OUTCOMES": json.dumps(
                            {"go": "failure" if outcome != "success" else "success"}
                        )
                    },
                ):
                    summarize(root, "pre")
                self.assertTrue(runs(upload, outcome))
                destination = Path(path_line.replace("${{ runner.temp }}", str(parent)))
                self.assertTrue(destination.is_file())
                safe = destination.read_text()
                self.assertNotIn(CANARY, safe)
                self.assertEqual(json.loads(safe)["status"], "DIAGNOSTIC_ONLY")
                if outcome != "success":
                    self.assertFalse(runs(certified, outcome))
                    self.assertFalse(runs(archives, outcome))
                    self.assertFalse(runs(archive_only, outcome))

    @unittest.skipIf(os.name == "nt", "Bash shell integration runs on Linux")
    def test_stale_init_failure_does_not_finish_or_mutate_old_evidence(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, RUN_ENV):
            root = Path(d)
            state = root / "go-diagnostic-state.json"
            state.write_text('{"preserve":"fixture"}')
            before = state.read_bytes()
            env = {
                "PATH": os.environ["PATH"],
                "RUNNER_TEMP": d,
                "PYTHONDONTWRITEBYTECODE": "1",
                "TMPDIR": d,
                **RUN_ENV,
            }
            # Linux newline form is what checkout produces on hosted Ubuntu.
            script = root / "candidate.sh"
            script.write_bytes(
                (ROOT / ".github/scripts/w07_go_scan.sh")
                .read_bytes()
                .replace(b"\r\n", b"\n")
            )
            result = subprocess.run(
                ["bash", str(script), str(root)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                timeout=10,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(state.read_bytes(), before)
            self.assertFalse(list(root.glob("w07-go.*")))


if __name__ == "__main__":
    unittest.main()
