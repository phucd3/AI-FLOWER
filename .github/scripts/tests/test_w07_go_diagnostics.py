"""R11 real parsing/telemetry/CLI contracts; all payments/registry remain absent."""

from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from w07_fixture import ENV, CONTEXT, REVISION, fixture, observation, save
from w07_certification import verify_pair, require_jobs
from w07_diagnostics import summarize
import w07_go_diagnostics as diag
import w07_go_run as runner

CANARY = "PRIVATE_TEST_CANARY_credential_dsn_person@example.invalid"
IMAGE = {
    "daemon_id": "sha256:" + "b" * 64,
    "config_digest": "sha256:" + "c" * 64,
    "diff_ids": ["sha256:" + "d" * 64],
    "revision": REVISION,
    "platform": "linux/amd64",
}
RUN_ENV = {**ENV, "COMMERCIAL_TEST_WEB_IMAGE": IMAGE["daemon_id"]}


def events(mode="source", finding=False):
    result = [
        {
            "config": {
                "scanner_name": "govulncheck",
                "scanner_version": "v1.10.0",
                "protocol_version": "v1.0.0",
                "scan_level": "symbol",
                "scan_mode": mode,
                "go_version": "go1.27.5",
                "db_last_modified": datetime.now(timezone.utc).isoformat(),
            }
        },
        {
            "SBOM": {
                "go_version": "go1.27.5",
                "modules": [
                    {"path": "github.com/caddyserver/caddy/v2"},
                    {"path": "stdlib", "version": "v1.27.5"},
                ],
            }
        },
    ]
    if finding:
        result += [
            {"osv": {"id": "GO-2026-1234", "summary": CANARY}},
            {"finding": {"osv": "GO-2026-1234", "trace": [{"function": CANARY}]}},
        ]
    return result


def report(path, mode="source", finding=False):
    path.write_text(
        "\n".join(json.dumps(item, indent=2) for item in events(mode, finding)),
        encoding="utf-8",
    )


class GoReportParsing(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "source.jsonl"

    def test_source_pretty_stream_success(self):
        report(self.path)
        value = diag.parse_report(self.path, "source")
        self.assertEqual((value["validity"], value["finding_count"]), ("VALID", 0))

    def test_binary_pretty_stream_success(self):
        report(self.path, "binary")
        self.assertEqual(diag.parse_report(self.path, "binary")["validity"], "VALID")

    def test_findings_are_counted_without_trace_or_description_export(self):
        report(self.path, finding=True)
        value = diag.parse_report(self.path, "source")
        self.assertEqual(value["finding_count"], 1)
        self.assertEqual(value["advisory_ids"], ["GO-2026-1234"])
        self.assertNotIn(CANARY, json.dumps(value))

    def test_missing_empty_malformed_truncated_never_zero_findings(self):
        for content in (
            None,
            "",
            "not-json " + CANARY,
            '{"config":',
            json.dumps(events()[0]) + '\n{"SBOM":',
        ):
            with self.subTest(content=content is None):
                self.path.unlink(missing_ok=True)
                if content is not None:
                    self.path.write_text(content)
                value = diag.parse_report(self.path, "source")
                self.assertEqual(value["validity"], "INVALID")
                self.assertIsNone(value["finding_count"])
                self.assertNotIn(CANARY, json.dumps(value))

    def test_oversized_report_and_record_are_bounded(self):
        with patch.object(diag, "MAX_REPORT", 64):
            self.path.write_text("x" * 65)
            value = diag.parse_report(self.path, "source")
            self.assertEqual(value["category"], "OVERSIZED")
            self.assertTrue(value["truncated"])
        report(self.path)
        with patch.object(diag, "MAX_RECORD", 32):
            self.assertEqual(
                diag.parse_report(self.path, "source")["category"], "OVERSIZED_RECORD"
            )

    def test_duplicate_and_unexpected_records_are_invalid(self):
        for extra in (
            events()[0],
            {"unexpected": {"secret": CANARY}},
            {"SBOM": events()[1]["SBOM"]},
        ):
            self.path.write_text(
                "\n".join(json.dumps(item) for item in [*events(), extra])
            )
            value = diag.parse_report(self.path, "source")
            self.assertEqual(value["validity"], "INVALID")
            self.assertIsNone(value["finding_count"])
        self.path.write_text('{"config":{},"config":{}}')
        self.assertEqual(
            diag.parse_report(self.path, "source")["category"], "DUPLICATE_KEY"
        )

    def test_duplicate_findings_and_conflicting_osv_are_invalid(self):
        rows = events(finding=True)
        rows.append(deepcopy(rows[3]))
        self.path.write_text("\n".join(json.dumps(row) for row in rows))
        self.assertEqual(
            diag.parse_report(self.path, "source")["category"], "DUPLICATE_RECORD"
        )
        rows = events(finding=True)
        conflicting = deepcopy(rows[2])
        conflicting["osv"]["summary"] = "changed body for the same advisory"
        rows.append(conflicting)
        self.path.write_text("\n".join(json.dumps(row) for row in rows))
        self.assertEqual(
            diag.parse_report(self.path, "source")["category"], "CONFLICTING_OSV_RECORD"
        )

    def test_identical_osv_duplicates_from_real_scanner_are_counted_not_findings(self):
        rows = events(finding=True)
        rows.append(deepcopy(rows[2]))
        self.path.write_text("\n".join(json.dumps(row) for row in rows))
        value = diag.parse_report(self.path, "source")
        self.assertEqual(
            (
                value["validity"],
                value["finding_count"],
                value["osv_duplicate_records"],
                value["osv_unique_records"],
            ),
            ("VALID", 1, 1, 1),
        )

    def test_invalid_advisory_and_invalid_inventory_are_not_exported(self):
        rows = events(finding=True)
        rows[-1]["finding"]["osv"] = CANARY
        self.path.write_text("\n".join(json.dumps(x) for x in rows))
        value = diag.parse_report(self.path, "source")
        self.assertEqual(value["category"], "INVALID_ADVISORY")
        self.assertNotIn(CANARY, json.dumps(value))
        rows = events()
        rows[1]["SBOM"]["modules"] = [{"path": "unrelated"}]
        self.path.write_text("\n".join(json.dumps(x) for x in rows))
        self.assertEqual(
            diag.parse_report(self.path, "source")["category"], "INVALID_INVENTORY"
        )

    def test_foreign_scanner_and_mode_are_explicit(self):
        report(self.path, "binary")
        self.assertEqual(
            diag.parse_report(self.path, "source")["category"], "SCANNER_PROVENANCE"
        )
        rows = events()
        rows[0]["config"]["scanner_version"] = CANARY
        self.path.write_text("\n".join(json.dumps(x) for x in rows))
        value = diag.parse_report(self.path, "source")
        self.assertEqual(value["category"], "SCANNER_PROVENANCE")
        self.assertNotIn(CANARY, json.dumps(value))

    def test_record_count_and_advisory_count_bounds(self):
        report(self.path)
        with patch.object(diag, "MAX_RECORDS", 1):
            self.assertEqual(
                diag.parse_report(self.path, "source")["validity"], "INVALID"
            )
        report(self.path, finding=True)
        with patch.object(diag, "MAX_IDS", 0):
            self.assertEqual(
                diag.parse_report(self.path, "source")["category"],
                "TOO_MANY_ADVISORIES",
            )

    @unittest.skipIf(
        os.name == "nt", "Symlink creation requires separate Windows privilege"
    )
    def test_symlink_and_fifo_are_not_followed(self):
        other = self.root / "private"
        other.write_text(CANARY)
        self.path.symlink_to(other)
        self.assertEqual(
            diag.parse_report(self.path, "source")["category"], "UNSAFE_FILE"
        )
        self.path.unlink()
        os.mkfifo(self.path)
        self.assertEqual(
            diag.parse_report(self.path, "source")["category"], "UNSAFE_FILE"
        )


class GoStageTelemetry(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "evidence"
        self.root.mkdir()
        self.work = Path(self.temp.name) / "private"
        self.work.mkdir()
        self.env = patch.dict(os.environ, RUN_ENV)
        self.env.start()
        self.addCleanup(self.env.stop)
        save(
            self.root / "w07-image-bindings.json",
            {"context": CONTEXT, "subjects": {"frontend": IMAGE}},
        )
        runner.initialize(self.root)
        self.change(lambda v: v.update(builder_id="sha256:" + "e" * 64))

    def change(self, update):
        value = runner.read_state(self.root)
        update(value)
        runner.write_state(self.root, value)

    def invoke(
        self,
        code=0,
        *,
        oom=False,
        finding=False,
        timeout=False,
        running=False,
        docker_failure=False,
        capture_error=False
    ):
        def command(args, **_kwargs):
            if args[:2] == ["docker", "create"]:
                return subprocess.CompletedProcess(
                    args,
                    code if docker_failure else 0,
                    b"f" * 64 + b"\n",
                    CANARY.encode(),
                )
            return subprocess.CompletedProcess(args, 0, b"", b"")

        def captured(args, path, stderr):
            report(path, finding=finding)
            stderr.write_text(CANARY)
            return code, {
                "truncated": False,
                "timed_out": timeout,
                "capture_error": capture_error,
            }

        observed = {
            "exit": abs(code),
            "oom": oom,
            "running": running,
            "image": "sha256:" + "e" * 64,
            "lifecycle": "running" if running else "exited",
            "process_started": True,
        }
        with patch.object(
            runner.subprocess, "run", side_effect=command
        ) as commands, patch.object(
            runner, "capture", side_effect=captured
        ), patch.object(
            runner,
            "inspect_selected",
            return_value=observed,
            side_effect=OSError("fixture no container") if docker_failure else None,
        ):
            result = runner.execute(self.root, self.work, "source")
        return result, runner.read_state(self.root), commands

    def test_source_execution_success_and_binary_success(self):
        result, value, _ = self.invoke()
        self.assertEqual(result, 0)
        self.assertEqual(value["stages"]["source"]["status"], "SUCCESS")
        self.assertEqual(value["stages"]["binary"]["status"], "NOT_RUN")

        # Exercise the binary path independently with its actual argument contract.
        def capture(args, path, err):
            report(path, "binary")
            err.write_text("")
            return 0, {"truncated": False, "timed_out": False, "capture_error": False}

        with patch.object(
            runner.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, b"f" * 64, b""),
        ), patch.object(runner, "capture", side_effect=capture), patch.object(
            runner,
            "inspect_selected",
            return_value={
                "exit": 0,
                "oom": False,
                "running": False,
                "image": "sha256:" + "e" * 64,
                "lifecycle": "exited",
                "process_started": True,
            },
        ):
            self.assertEqual(runner.execute(self.root, self.work, "binary"), 0)
        with patch.dict(os.environ, RUN_ENV):
            safe = diag.summarize_go(self.root, CONTEXT)
        self.assertEqual(safe["stages"]["binary"]["report"]["validity"], "VALID")

    def test_nonzero_with_finding_preserves_exit_and_no_secret(self):
        result, state, _ = self.invoke(42, finding=True)
        self.assertEqual(result, 42)
        self.assertEqual((self.root / "go-source.exit").read_text().strip(), "42")
        safe = diag.summarize_go(self.root, CONTEXT)
        self.assertEqual(safe["stages"]["source"]["docker_exit"], 42)
        self.assertEqual(
            safe["stages"]["source"]["report"]["advisory_ids"], ["GO-2026-1234"]
        )
        self.assertEqual(state["stages"]["binary"]["status"], "NOT_RUN")
        self.assertNotIn(CANARY, json.dumps(safe))
        with self.assertRaises(ValueError):
            runner.execute(self.root, self.work, "binary")

    def test_finite_memory_profile_is_bound_to_daemon_arguments(self):
        result, value, commands = self.invoke()
        self.assertEqual(result, 0)
        create = next(call.args[0] for call in commands.call_args_list
                      if call.args[0][:2] == ["docker", "create"])
        self.assertEqual(value["resource_limits"]["memory_bytes"], 3072 * 1024 * 1024)
        self.assertEqual(create[create.index("--memory") + 1], "3072m")
        self.assertEqual(create[create.index("--cpus") + 1], "2")
        self.assertEqual(create[create.index("--pids-limit") + 1], "180")
        self.assertEqual(create[create.index("--network") + 1], "none")
        self.assertEqual(value["resource_limits"]["job_timeout_minutes"], 65)
        self.assertIn("./cmd/caddy", create)

    def test_old_or_unknown_resource_profile_is_rejected(self):
        for amount in (1500 * 1024 * 1024, 0, None, True):
            self.change(lambda value: value["resource_limits"].update(memory_bytes=amount))
            self.assertEqual(diag.summarize_go(self.root, CONTEXT)["error_category"],
                             "RESOURCE_CONTEXT_MISMATCH")

    def test_nonzero_without_finding_is_not_called_a_cve(self):
        result, _, _ = self.invoke(2)
        safe = diag.summarize_go(self.root, CONTEXT)
        self.assertEqual(result, 2)
        row = safe["stages"]["source"]
        self.assertEqual(row["report"]["finding_count"], 0)
        self.assertEqual(row["error_category"], "SCANNER_NONZERO")

    def test_docker_invocation_failure_and_missing_report(self):
        result, _, _ = self.invoke(125, docker_failure=True)
        self.assertEqual(result, 125)
        safe = diag.summarize_go(self.root, CONTEXT)
        self.assertEqual(
            safe["stages"]["source"]["error_category"], "DOCKER_INVOCATION"
        )
        self.assertIsNone(safe["stages"]["source"]["report"]["finding_count"])

    def test_exit137_without_oom_is_not_inferred_as_oom(self):
        _, _, _ = self.invoke(137)
        self.assertIs(
            diag.summarize_go(self.root, CONTEXT)["stages"]["source"]["oom_killed"],
            False,
        )

    def test_actual_oom_indicator_is_preserved(self):
        _, _, _ = self.invoke(137, oom=True)
        self.assertIs(
            diag.summarize_go(self.root, CONTEXT)["stages"]["source"]["oom_killed"],
            True,
        )

    def test_timeout_and_cli_signal_are_distinct(self):
        _, state, _ = self.invoke(-15, timeout=True)
        row = state["stages"]["source"]
        self.assertEqual(row["process_signal"], 15)
        self.assertTrue(row["timed_out"])
        self.assertEqual(row["error_category"], "TIMEOUT")

    def test_context_and_image_mismatch_do_not_export_foreign_data(self):
        self.change(lambda v: v["context"].update(run_id="999"))
        self.assertEqual(
            diag.summarize_go(self.root, CONTEXT)["error_category"], "CONTEXT_MISMATCH"
        )
        raw = json.loads((self.root / "go-diagnostic-state.json").read_text())
        raw["context"] = CONTEXT
        raw["frontend"]["daemon_id"] = "sha256:" + "0" * 64
        save(self.root / "go-diagnostic-state.json", raw)
        self.assertEqual(
            diag.summarize_go(self.root, CONTEXT)["error_category"],
            "IMAGE_IDENTITY_MISMATCH",
        )

    def test_missing_inspect_and_running_container_fail_closed_cleanup(self):
        result, _, commands = self.invoke(running=True)
        self.assertNotEqual(result, 0)
        self.assertTrue(
            any(
                call.args[0][:3] == ["docker", "rm", "-f"]
                for call in commands.call_args_list
            )
        )

    def test_capture_error_blocks_and_cleanup_failure_blocks(self):
        result, _, _ = self.invoke(capture_error=True)
        self.assertNotEqual(result, 0)

    def test_reinitialization_cannot_reuse_or_replace_failed_evidence(self):
        before = (self.root / "go-diagnostic-state.json").read_bytes()
        with self.assertRaises(ValueError):
            runner.initialize(self.root)
        self.assertEqual((self.root / "go-diagnostic-state.json").read_bytes(), before)

    def test_sanitizer_rejects_types_and_never_copies_unlisted_fields(self):
        self.change(lambda v: v.update(unlisted=CANARY))
        safe = diag.summarize_go(self.root, CONTEXT)
        self.assertNotIn(CANARY, json.dumps(safe))
        self.change(lambda v: v["stages"]["source"].update(docker_exit=True))
        self.assertEqual(
            diag.summarize_go(self.root, CONTEXT)["error_category"], "INVALID_FIELD"
        )

    def test_safe_diagnostics_generated_after_failed_scan_not_certification(self):
        self.invoke(42, finding=True)
        with patch.dict(
            os.environ,
            {"W07_STAGE_OUTCOMES": json.dumps({"go": "failure", "certify": "skipped"})},
        ):
            safe = json.loads(summarize(self.root, "pre").read_text())
        self.assertEqual(safe["status"], "DIAGNOSTIC_ONLY")
        self.assertEqual(safe["go"]["stages"]["source"]["docker_exit"], 42)
        self.assertFalse((self.root / "go-evidence.json").exists())

    def test_stderr_canary_is_outside_every_recursive_certified_upload(self):
        self.invoke(0)
        # The success archive uploads the whole evidence directory, recursively.
        uploads = [f for f in self.root.rglob("*") if f.is_file()]
        self.assertTrue((self.work / "go-source.stderr").exists())
        self.assertFalse(any(f.suffix == ".stderr" for f in uploads))
        self.assertFalse(any(CANARY.encode() in f.read_bytes() for f in uploads))

    def test_attach_failure_before_start_is_not_scanner_nonzero(self):
        def create(args, **kwargs):
            return subprocess.CompletedProcess(args, 0, b"f" * 64, b"")

        with patch.object(runner.subprocess, "run", side_effect=create), patch.object(
            runner,
            "capture",
            return_value=(
                125,
                {"timed_out": False, "truncated": False, "capture_error": False},
            ),
        ), patch.object(
            runner,
            "inspect_selected",
            return_value={
                "exit": 0,
                "oom": False,
                "running": False,
                "lifecycle": "created",
                "process_started": False,
                "image": "sha256:" + "e" * 64,
            },
        ):
            self.assertEqual(runner.execute(self.root, self.work, "source"), 125)
        row = runner.read_state(self.root)["stages"]["source"]
        self.assertEqual(row["error_category"], "DOCKER_ATTACH")
        self.assertIsNone(row["container_exit"])

    def test_attach_failure_after_zero_process_exit_is_transport_failure(self):
        with patch.object(
            runner.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, b"f" * 64, b""),
        ), patch.object(
            runner,
            "capture",
            return_value=(
                125,
                {"timed_out": False, "truncated": False, "capture_error": False},
            ),
        ), patch.object(
            runner,
            "inspect_selected",
            return_value={
                "exit": 0,
                "oom": False,
                "running": False,
                "lifecycle": "exited",
                "process_started": True,
                "image": "sha256:" + "e" * 64,
            },
        ):
            self.assertEqual(runner.execute(self.root, self.work, "source"), 125)
        row = runner.read_state(self.root)["stages"]["source"]
        self.assertEqual(
            (row["docker_exit"], row["container_exit"], row["error_category"]),
            (125, 0, "DOCKER_ATTACH"),
        )

    def test_signal_is_durable_before_container_cleanup(self):
        def interrupted_capture(*args):
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)

        def inspect_after_signal(_container):
            self.assertEqual(
                runner.read_state(self.root)["stages"]["source"]["status"],
                "INTERRUPTED",
            )
            return {
                "exit": 0,
                "oom": False,
                "running": True,
                "lifecycle": "running",
                "process_started": True,
                "image": "sha256:" + "e" * 64,
            }

        with patch.object(
            runner.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, b"f" * 64, b""),
        ), patch.object(
            runner, "capture", side_effect=interrupted_capture
        ), patch.object(
            runner, "inspect_selected", side_effect=inspect_after_signal
        ):
            self.assertNotEqual(runner.execute(self.root, self.work, "source"), 0)
        self.assertEqual(
            runner.read_state(self.root)["stages"]["source"]["signal_received"],
            signal.SIGTERM,
        )

    def test_container_cleanup_failure_never_produces_success(self):
        def commands(args, **kwargs):
            return subprocess.CompletedProcess(
                args, 1 if args[:3] == ["docker", "rm", "-f"] else 0, b"f" * 64, b""
            )

        with patch.object(runner.subprocess, "run", side_effect=commands), patch.object(
            runner,
            "capture",
            return_value=(
                0,
                {"timed_out": False, "truncated": False, "capture_error": False},
            ),
        ), patch.object(
            runner,
            "inspect_selected",
            return_value={
                "exit": 0,
                "oom": False,
                "running": False,
                "lifecycle": "exited",
                "process_started": True,
                "image": "sha256:" + "e" * 64,
            },
        ):
            self.assertNotEqual(runner.execute(self.root, self.work, "source"), 0)
        row = runner.read_state(self.root)["stages"]["source"]
        self.assertEqual(row["error_category"], "NONE")
        self.assertEqual(row["cleanup_status"], "FAILED")

    def test_failed_create_observed_container_failed_remove_is_not_masked(self):
        def commands(args, **kwargs):
            return subprocess.CompletedProcess(
                args, 125 if args[:2] == ["docker", "create"] else 1, b"", b""
            )

        with patch.object(runner.subprocess, "run", side_effect=commands), patch.object(
            runner,
            "inspect_selected",
            return_value={
                "exit": 0,
                "oom": False,
                "running": False,
                "lifecycle": "created",
                "process_started": False,
                "image": "sha256:" + "e" * 64,
            },
        ):
            self.assertEqual(runner.execute(self.root, self.work, "source"), 125)
        row = runner.read_state(self.root)["stages"]["source"]
        self.assertEqual(
            (row["error_category"], row["cleanup_status"], row["cleanup_exit"]),
            ("DOCKER_INVOCATION", "FAILED", 1),
        )

    def test_failed_scan_and_failed_cleanup_keep_both_outcomes(self):
        def commands(args, **kwargs):
            return subprocess.CompletedProcess(
                args, 1 if args[:3] == ["docker", "rm", "-f"] else 0, b"f" * 64, b""
            )

        with patch.object(runner.subprocess, "run", side_effect=commands), patch.object(
            runner,
            "capture",
            return_value=(
                42,
                {"timed_out": False, "truncated": False, "capture_error": False},
            ),
        ), patch.object(
            runner,
            "inspect_selected",
            return_value={
                "exit": 42,
                "oom": False,
                "running": False,
                "lifecycle": "exited",
                "process_started": True,
                "image": "sha256:" + "e" * 64,
            },
        ):
            self.assertEqual(runner.execute(self.root, self.work, "source"), 42)
        row = runner.read_state(self.root)["stages"]["source"]
        self.assertEqual(
            (row["docker_exit"], row["error_category"], row["cleanup_status"]),
            (42, "SCANNER_NONZERO", "FAILED"),
        )

    def test_provenance_is_retained_even_when_extracted_binary_is_wrong(self):
        (self.work / "caddy").write_bytes(b"wrong synthetic binary")
        (self.root / "govulncheck-build-info.txt").write_text(
            "scanner: go1.27.5\n\tmod golang.org/x/vuln v1.10.0 h1:SYNTHETIC\n"
        )
        (self.root / "go-db.zip").write_bytes(b"synthetic archive")
        save(self.root / "go-db-metadata.json", {"modified": "2026-12-06T00:00:00Z"})
        with patch.object(
            runner.subprocess,
            "run",
            return_value=subprocess.CompletedProcess(
                [],
                0,
                json.dumps(
                    {"id": "sha256:" + "e" * 64, "os": "linux", "arch": "amd64"}
                ).encode(),
                b"",
            ),
        ):
            with self.assertRaisesRegex(ValueError, "BINARY_MISMATCH"):
                runner.prepare(self.root, self.work, "fixture-builder")
        value = runner.read_state(self.root)
        for field in (
            "binary_sha256",
            "scanner_build_info_sha256",
            "db_archive_sha256",
            "db_metadata_sha256",
            "go_mod_sha256",
            "go_sum_sha256",
        ):
            self.assertRegex(value[field], r"^[a-f0-9]{64}$")

    def test_partial_valid_prefix_is_not_complete_after_failure(self):
        self.invoke(2)
        row = diag.summarize_go(self.root, CONTEXT)["stages"]["source"]
        self.assertEqual(row["report"]["finding_count"], 0)
        self.assertEqual(row["report"]["finding_count_scope"], "OBSERVED_RECORDS_ONLY")
        self.assertEqual(row["scan_completion"], "UNKNOWN")

    def test_execute_reader_start_failure_reports_capture_error_and_no_binary(self):
        original_capture = runner.capture
        children = []
        original_popen = runner.subprocess.Popen

        def popen(*args, **kwargs):
            child = original_popen(*args, **kwargs)
            children.append(child)
            return child

        def capture(_args, output, stderr):
            return original_capture(
                [sys.executable, "-c", "import time; time.sleep(30)"], output, stderr
            )

        try:
            with patch.object(
                runner.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0, b"f" * 64, b""),
            ), patch.object(
                runner.subprocess, "Popen", side_effect=popen
            ), patch.object(
                runner, "capture", side_effect=capture
            ), patch.object(
                runner.threading.Thread,
                "start",
                side_effect=RuntimeError("SYNTHETIC_READER_START_FAILURE"),
            ), patch.object(
                runner,
                "inspect_selected",
                return_value={
                    "exit": 0,
                    "oom": False,
                    "running": True,
                    "lifecycle": "running",
                    "process_started": True,
                    "image": "sha256:" + "e" * 64,
                },
            ):
                self.assertNotEqual(runner.execute(self.root, self.work, "source"), 0)
            state = runner.read_state(self.root)
            self.assertEqual(
                state["stages"]["source"]["error_category"], "CAPTURE_ERROR"
            )
            self.assertEqual(state["stages"]["source"]["status"], "FAILED")
            self.assertEqual(state["stages"]["binary"]["status"], "NOT_RUN")
            self.assertTrue(all(c.poll() is not None for c in children))
            self.assertTrue(all(c.stdout.closed and c.stderr.closed for c in children))
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=10)
                child.stdout.close()
                child.stderr.close()

    def test_database_timestamp_mismatch_is_explicit(self):
        self.invoke()
        self.change(lambda v: v.update(database_modified="2026-01-01T00:00:00Z"))
        self.assertEqual(
            diag.summarize_go(self.root, CONTEXT)["stages"]["source"][
                "database_binding"
            ],
            "MISMATCH",
        )

    def test_cli_generation_failure_removes_stale_report_and_writes_safe_error(self):
        path = self.root / "w07-diagnostic-pre.json"
        path.write_text(CANARY)
        env = {
            k: os.environ[k]
            for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")
            if k in os.environ
        }
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "w07_diagnostics.py"),
                str(self.root),
                "pre",
            ],
            env=env,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 1)
        value = json.loads(path.read_text())
        self.assertEqual(value["generation_error"], "DIAGNOSTICS_GENERATION_FAILED")
        self.assertNotIn(CANARY, path.read_text())


class CaptureAndGateContracts(unittest.TestCase):
    def test_reader_start_failures_reap_real_child_and_close_both_pipes(self):
        for failure_at in (1, 2):
            with self.subTest(
                failure_at=failure_at
            ), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                children, started = [], []
                original_popen = runner.subprocess.Popen
                original_start = runner.threading.Thread.start
                starts = 0

                def popen(*args, **kwargs):
                    child = original_popen(*args, **kwargs)
                    children.append(child)
                    return child

                def start(thread):
                    nonlocal starts
                    starts += 1
                    if starts == failure_at:
                        raise RuntimeError("SYNTHETIC_READER_START_FAILURE")
                    started.append(thread)
                    return original_start(thread)

                try:
                    with patch.object(
                        runner.subprocess, "Popen", side_effect=popen
                    ), patch.object(runner.threading.Thread, "start", start):
                        code, flags = runner.capture(
                            [sys.executable, "-c", "import time; time.sleep(30)"],
                            root / "stdout",
                            root / "stderr",
                        )
                    self.assertNotEqual(code, 0)
                    self.assertTrue(flags["capture_error"])
                    self.assertIsNotNone(children[0].poll())
                    self.assertTrue(children[0].stdout.closed)
                    self.assertTrue(children[0].stderr.closed)
                    self.assertFalse(any(t.is_alive() for t in started))
                finally:
                    # Also makes the before-fix reproduction safe.
                    for child in children:
                        if child.poll() is None:
                            child.kill()
                        child.wait(timeout=10)
                    for thread in started:
                        thread.join(timeout=10)
                    for child in children:
                        child.stdout.close()
                        child.stderr.close()

    def test_reader_construction_failure_reaps_real_child(self):
        with tempfile.TemporaryDirectory() as d:
            children = []
            original_popen = runner.subprocess.Popen

            def popen(*args, **kwargs):
                child = original_popen(*args, **kwargs)
                children.append(child)
                return child

            try:
                with patch.object(
                    runner.subprocess, "Popen", side_effect=popen
                ), patch.object(
                    runner.threading,
                    "Thread",
                    side_effect=MemoryError("SYNTHETIC_CONSTRUCTION_FAILURE"),
                ):
                    code, flags = runner.capture(
                        [sys.executable, "-c", "import time; time.sleep(30)"],
                        Path(d) / "stdout",
                        Path(d) / "stderr",
                    )
                self.assertNotEqual(code, 0)
                self.assertTrue(flags["capture_error"])
                self.assertIsNotNone(children[0].poll())
                self.assertTrue(children[0].stdout.closed)
                self.assertTrue(children[0].stderr.closed)
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=10)
                    child.stdout.close()
                    child.stderr.close()

    def test_real_subprocess_nonzero_and_private_stderr(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            code, flags = runner.capture(
                [
                    sys.executable,
                    "-c",
                    "import sys; print('fixture'); print('private',file=sys.stderr); sys.exit(42)",
                ],
                root / "stdout",
                root / "stderr",
            )
            self.assertEqual(code, 42)
            self.assertEqual((root / "stderr").read_text().strip(), "private")
            self.assertFalse(flags["truncated"])
            self.assertEqual(flags["stderr_category"], "UNCLASSIFIED_STDERR")
            self.assertEqual(
                flags["stderr_bytes_kept"], len((root / "stderr").read_bytes())
            )
            self.assertEqual(
                diag.stderr_category(("permission denied: " + CANARY).encode()),
                "MESSAGE_PERMISSION",
            )
            self.assertNotIn(
                CANARY, diag.stderr_category(("out of memory: " + CANARY).encode())
            )

    def test_real_process_timeout(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            code, flags = runner.capture(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                root / "stdout",
                root / "stderr",
                timeout=0.01,
            )
            self.assertNotEqual(code, 0)
            self.assertTrue(flags["timed_out"])

    @unittest.skipIf(os.name == "nt", "POSIX process signal behavior")
    def test_real_process_signal(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            code, flags = runner.capture(
                [
                    sys.executable,
                    "-c",
                    "import os,signal; os.kill(os.getpid(),signal.SIGTERM)",
                ],
                root / "stdout",
                root / "stderr",
            )
            self.assertEqual(code, -signal.SIGTERM)
            self.assertFalse(flags["timed_out"])

    def test_stdout_cap_is_real_and_continues_draining(self):
        with tempfile.TemporaryDirectory() as d, patch.object(runner, "MAX_REPORT", 64):
            root = Path(d)
            code, flags = runner.capture(
                [sys.executable, "-c", "print('x'*1000000)"],
                root / "stdout",
                root / "stderr",
            )
            self.assertEqual(code, 0)
            self.assertTrue(flags["truncated"])
            self.assertEqual((root / "stdout").stat().st_size, 65)

    def test_existing_pair_success_and_nonzero_missing_malformed_go_block(self):
        for kind in ("valid", "nonzero", "missing", "malformed"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                subjects, _ = fixture(root)
                if kind == "nonzero":
                    (root / "go-source.exit").write_text("42")
                elif kind == "missing":
                    (root / "go-source.jsonl").unlink()
                elif kind == "malformed":
                    (root / "go-source.jsonl").write_text('{"config":')
                with patch.dict(os.environ, ENV), observation(root, subjects):
                    if kind == "valid":
                        self.assertEqual(verify_pair(root, REVISION)["status"], "PASS")
                    else:
                        with self.assertRaises((ValueError, OSError)):
                            verify_pair(root, REVISION)
                if kind != "valid":
                    with self.assertRaises(ValueError):
                        require_jobs(
                            {
                                "secret-scan": "success",
                                "backend-unit": "success",
                                "regression": "failure",
                            }
                        )


if __name__ == "__main__":
    unittest.main()
