"""Fail-closed scanner lifecycle with no network or registry side effects."""

import ast
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from w07_fixture import fixture, ENV, REVISION, save, refresh_receipt, observation
from w07_certification import verify_pair
import w07_scan
from w07_diagnostics import summarize


class ScanLifecycle(unittest.TestCase):
    def test_early_failure_and_interrupted_attempt_still_have_safe_diagnostics(self):
        for phase in ("pre", "post"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "w07-registry-attempt.json").write_text('{"SENSITIVE_FIXTURE":')
                with patch.dict(
                    os.environ,
                    {
                        **ENV,
                        "W07_STAGE_OUTCOMES": json.dumps(
                            {
                                "build": "failure",
                                "certify": "skipped",
                                "registry": "failure",
                                "not_allowed": "SENSITIVE_FIXTURE",
                            }
                        ),
                    },
                ):
                    value = json.loads(summarize(root, phase).read_text())
                self.assertEqual(value["stages"]["build"], "failure")
                self.assertEqual(value["stages"]["certify"], "skipped")
                self.assertNotIn("SENSITIVE_FIXTURE", json.dumps(value))
                if phase == "post":
                    self.assertEqual(value["publication_error"], "JSONDecodeError")

    def test_atomic_attempt_write_preserves_previous_record_after_failure(self):
        from w07_evidence import atomic_json

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "attempt.json"
            atomic_json(path, {"old": True})
            with patch(
                "w07_evidence.os.replace",
                side_effect=OSError("TEST interrupted replace"),
            ):
                with self.assertRaises(OSError):
                    atomic_json(path, {"new": True})
            self.assertEqual(json.loads(path.read_text()), {"old": True})
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_diagnostics_handle_nullable_arrays_and_go_identifiers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scan = root / ("scan-pre-" + "0" * 32)
            scan.mkdir()
            save(
                scan / "backend-full.json",
                {
                    "Results": [
                        {"Vulnerabilities": None, "Misconfigurations": None},
                        {
                            "Vulnerabilities": [
                                {"VulnerabilityID": "GO-2026-1234", "Severity": "HIGH"}
                            ]
                        },
                    ]
                },
            )
            with patch.dict(os.environ, ENV):
                value = json.loads(summarize(root, "pre").read_text())
            self.assertEqual(
                value["reports"][0]["findings"],
                [{"id": "GO-2026-1234", "severity": "HIGH"}],
            )

    def test_each_scanner_nonzero_exit_blocks_post_pull(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subjects, registries = fixture(root)
            scan = root / ("scan-post-" + "1" * 32)
            for path in scan.glob("*.exit"):
                with self.subTest(scanner=path.name):
                    path.write_text("1")
                    refresh_receipt(scan)
                    with patch.dict(os.environ, ENV), observation(root, subjects):
                        with self.assertRaisesRegex(ValueError, "Scanner exit failed"):
                            verify_pair(
                                root, REVISION, post=True, registries=registries
                            )
                    path.write_text("0")
                    refresh_receipt(scan)

    def test_diagnostics_never_copy_config_or_matched_material(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scan = root / ("scan-pre-" + "0" * 32)
            scan.mkdir()
            marker = "SENSITIVE_FIXTURE_DO_NOT_EXPORT"
            save(
                scan / "backend-full.json",
                {
                    "Metadata": {"ImageConfig": {"Env": [marker]}},
                    "Results": [
                        {
                            "Vulnerabilities": [
                                {
                                    "VulnerabilityID": "CVE-2026-12345",
                                    "Severity": "HIGH",
                                    "Description": marker,
                                    "Secret": marker,
                                },
                                {"VulnerabilityID": marker, "Severity": marker},
                            ],
                            "Misconfigurations": [
                                {
                                    "ID": "DS-0002",
                                    "Status": "FAIL",
                                    "Severity": "HIGH",
                                    "CauseMetadata": {"Code": marker},
                                }
                            ],
                        }
                    ],
                },
            )
            with patch.dict(os.environ, ENV):
                output = summarize(root, "pre").read_text()
            self.assertNotIn(marker, output)
            self.assertIn("CVE-2026-12345", output)
            self.assertIn("UNKNOWN", output)
            self.assertNotIn("ImageConfig", output)

    def test_actual_extracted_binary_must_match_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subjects, _ = fixture(root)
            with patch.dict(os.environ, ENV), observation(root, subjects), patch(
                "w07_certification.observe_caddy",
                return_value={"binary_sha256": "b" * 64, "build_info_sha256": "c" * 64},
            ):
                with self.assertRaisesRegex(ValueError, "another extracted binary"):
                    verify_pair(root, REVISION)

    def test_layer_tamper_is_rejected_even_after_updating_archive_checksum(self):
        import io
        import tarfile
        from w07_evidence import file_hash

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subjects, _ = fixture(root)
            archive = root / "frontend.tar"
            with tarfile.open(archive) as source:
                files = {
                    member.name: source.extractfile(member).read()
                    for member in source.getmembers()
                }
            files["layer.tar"] = b"swapped layer"
            with tarfile.open(archive, "w") as target:
                for name, data in files.items():
                    member = tarfile.TarInfo(name)
                    member.size = len(data)
                    target.addfile(member, io.BytesIO(data))
            envelope = json.loads((root / "w07-artifacts.json").read_text())
            envelope["artifacts"]["frontend"]["archive_sha256"] = file_hash(archive)
            save(root / "w07-artifacts.json", envelope)
            with patch.dict(os.environ, ENV), observation(root, subjects):
                with self.assertRaisesRegex(ValueError, "layer bytes differ"):
                    verify_pair(root, REVISION)

    def test_retry_cancel_and_timeout_invalidate_previous_pointer(self):
        for error in (
            RuntimeError("cancelled"),
            subprocess.TimeoutExpired("fixture", 1),
        ):
            with self.subTest(
                error=type(error).__name__
            ), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                save(root / "scan-location-post.json", {"directory": "old"})
                with patch.dict(os.environ, ENV), patch.object(
                    w07_scan, "observe_pair", side_effect=error
                ):
                    with self.assertRaises(type(error)):
                        w07_scan.scan_pair(root, "post", {})
                self.assertFalse((root / "scan-location-post.json").exists())

    def test_scanner_failure_or_incomplete_output_has_no_receipt_pointer(self):
        for fail in (True, False):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with patch.dict(os.environ, ENV), patch.object(
                    w07_scan,
                    "observe_pair",
                    return_value={"backend": {"daemon_id": "sha256:" + "a" * 64}},
                ), patch.object(
                    w07_scan,
                    "audit_command",
                    side_effect=RuntimeError("scanner failed") if fail else None,
                ), patch.object(
                    w07_scan.subprocess, "run"
                ):
                    with self.assertRaises((RuntimeError, OSError)):
                        w07_scan.scan_pair(root, "pre")
                self.assertFalse((root / "scan-location-pre.json").exists())

    def test_request_cannot_be_empty_or_wrong_scan_id(self):
        for value in ({}, {"context": {}}):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                subjects, _ = fixture(root)
                save(root / "scan-request-pre.json", value)
                with patch.dict(os.environ, ENV), patch(
                    "w07_certification.observe_pair", return_value=subjects
                ):
                    with self.assertRaisesRegex(ValueError, "Scanner request"):
                        verify_pair(root, REVISION)

    def test_python_inventory_cannot_omit_package(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subjects, _ = fixture(root)
            scan = root / ("scan-pre-" + "0" * 32)
            (scan / "backend-runtime.txt").write_text("fixture==1.0\nomitted==2.0\n")
            refresh_receipt(scan)
            with patch.dict(os.environ, ENV), observation(root, subjects):
                with self.assertRaisesRegex(ValueError, "omitted runtime"):
                    verify_pair(root, REVISION)

    def test_post_gate_requires_runtime_and_p2_too(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subjects, registries = fixture(root)
            (root / "runtime-contract.json").unlink()
            with patch.dict(os.environ, ENV), observation(root, subjects):
                with self.assertRaises(OSError):
                    verify_pair(root, REVISION, post=True, registries=registries)

    def test_critical_scripts_have_no_optimized_asserts(self):
        scripts = Path(__file__).resolve().parents[1]
        for name in (
            "w07_certification.py",
            "w07_evidence.py",
            "w07_registry.py",
            "w07_p2_contract.py",
            "w07_runtime_contract.py",
            "w07_contract/probe.py",
            "w07_contract/upstream.py",
        ):
            tree = ast.parse((scripts / name).read_text())
            with self.subTest(name=name):
                self.assertFalse(
                    any(isinstance(node, ast.Assert) for node in ast.walk(tree))
                )
                for node in ast.walk(tree):
                    if (
                        isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and "async def smoke" in node.value
                    ):
                        self.assertFalse(
                            any(
                                isinstance(item, ast.Assert)
                                for item in ast.walk(ast.parse(node.value))
                            )
                        )

    def test_transfer_allows_daemon_translation_only_for_identical_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subjects, _ = fixture(root)
            consumer = deepcopy(subjects)
            consumer["backend"]["daemon_id"] = "sha256:" + "f" * 64
            with patch.dict(os.environ, ENV), observation(root, consumer):
                self.assertEqual(
                    verify_pair(root, REVISION, transferred=True)["status"], "PASS"
                )
                consumer["backend"]["diff_ids"] = ["sha256:" + "e" * 64]
                with self.assertRaisesRegex(ValueError, "Transferred image"):
                    verify_pair(root, REVISION, transferred=True)


if __name__ == "__main__":
    unittest.main()
