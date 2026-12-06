"""Mutate one field of otherwise complete evidence and exercise the real gate."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from w07_certification import verify_pair
from w07_fixture import fixture, ENV, REVISION, save, refresh_receipt


class BoundEvidence(unittest.TestCase):
    def test_unrelated_scan_inventory_rejected_even_after_rebinding_report_hash(self):
        from w07_evidence import file_hash

        path = self.root / "go-source.jsonl"
        events = [json.loads(line) for line in path.read_text().splitlines()]
        events[1]["SBOM"]["modules"] = [{"path": "unrelated", "version": "v1.0"}]
        path.write_text("\n".join(json.dumps(event) for event in events))
        self.change(
            "go-evidence.json",
            lambda row: row["reports"].update(source=file_hash(path)),
        )
        with self.assertRaisesRegex(ValueError, "Caddy module missing"):
            self.gate()

    def test_compiled_module_checksum_is_compared_to_source_lock(self):
        from w07_go_record import build_modules

        path = self.root / "caddy-build-info.txt"
        path.write_text(path.read_text().replace("h1:", "h1:CORRUPTED"))
        with self.assertRaisesRegex(ValueError, "Compiled dependency checksum"):
            build_modules(path)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.subjects, self.registries = fixture(self.root)
        from w07_go_record import BINARY_HASH
        from w07_evidence import file_hash

        patch(
            "w07_certification.observe_caddy",
            return_value={
                "binary_sha256": BINARY_HASH,
                "build_info_sha256": file_hash(self.root / "caddy-build-info.txt"),
            },
        ).start()
        self.addCleanup(patch.stopall)
        patch.dict("os.environ", ENV).start()
        patch(
            "w07_certification.observe_pair",
            side_effect=lambda _: deepcopy(self.subjects),
        ).start()

    def gate(self, post=False):
        return verify_pair(
            self.root, REVISION, post=post, registries=self.registries if post else None
        )

    def change(self, name, mutate):
        path = self.root / name
        value = json.loads(path.read_text())
        mutate(value)
        save(path, value)

    def test_complete_pre_and_post(self):
        self.assertEqual(self.gate()["status"], "PASS")
        self.assertEqual(self.gate(True)["status"], "PASS")

    def test_runtime_image_a_scan_image_b(self):
        self.change(
            "frontend-content.json",
            lambda row: row.update(config_digest="sha256:" + "b" * 64),
        )
        with self.assertRaisesRegex(ValueError, "config_digest"):
            self.gate()

    def test_bindings_and_runtime_replaced_together(self):
        for name in ("w07-image-bindings.json", "runtime-contract.json"):
            self.change(
                name,
                lambda row: row["subjects"]["frontend"].update(
                    daemon_id="sha256:" + "e" * 64
                ),
            )
        with self.assertRaisesRegex(ValueError, "daemon/export"):
            self.gate()

    def test_swapped_pair(self):
        self.change(
            "w07-image-bindings.json",
            lambda row: row.update(
                subjects={
                    "backend": self.subjects["frontend"],
                    "frontend": self.subjects["backend"],
                }
            ),
        )
        with self.assertRaisesRegex(ValueError, "daemon/export"):
            self.gate()

    def test_wrong_diffids_revision_platform(self):
        original = deepcopy(self.subjects)
        for key, value in (
            ("diff_ids", ["sha256:" + "f" * 64]),
            ("revision", "f" * 40),
            ("platform", "linux/arm64"),
        ):
            with self.subTest(key=key):
                self.subjects["frontend"][key] = value
                with self.assertRaisesRegex(ValueError, "daemon/export"):
                    self.gate()
                self.subjects = deepcopy(original)

    def test_foreign_run_bindings_and_seal(self):
        for name in ("w07-image-bindings.json", "w07-artifacts.json"):
            with self.subTest(name=name):
                original = (self.root / name).read_text()
                self.change(name, lambda row: row["context"].update(run_id="999"))
                with self.assertRaisesRegex(ValueError, "workflow run"):
                    self.gate()
                (self.root / name).write_text(original)

    def test_go_wrong_binary_checksum_image_and_build_info(self):
        for key, value in (
            ("binary_sha256", "f" * 64),
            ("subject", self.subjects["backend"]),
            ("build_info_sha256", "a" * 64),
            ("toolchain", "go1.1"),
        ):
            original = (self.root / "go-evidence.json").read_text()
            with self.subTest(key=key):
                self.change("go-evidence.json", lambda row: row.update({key: value}))
                with self.assertRaises(ValueError):
                    self.gate()
                (self.root / "go-evidence.json").write_text(original)

    def test_go_unrelated_graph_and_replaced_report(self):
        self.change(
            "go-evidence.json", lambda row: row.update(modules={"unrelated": "v1.0"})
        )
        with self.assertRaisesRegex(ValueError, "module evidence"):
            self.gate()

    def test_go_changed_source_checksum(self):
        path = self.root / "caddy-build-info.txt"
        path.write_text(path.read_text().replace("h1:", "h1:BAD"))
        self.change(
            "go-evidence.json",
            lambda row: row.update(
                build_info_sha256=__import__("w07_evidence").file_hash(path)
            ),
        )
        with self.assertRaisesRegex(ValueError, "checksum|extracted binary"):
            self.gate()

    def test_missing_post_exit_or_report(self):
        scan = self.root / ("scan-post-" + "1" * 32)
        for name in ("backend-os.exit", "frontend-full.json"):
            original = (scan / name).read_bytes()
            with self.subTest(name=name):
                (scan / name).unlink()
                with self.assertRaises(OSError):
                    self.gate(True)
                (scan / name).write_bytes(original)

    def test_post_does_not_accept_pre_or_wrong_registry(self):
        self.change(
            "scan-location-post.json",
            lambda row: row.update(directory="scan-pre-" + "0" * 32),
        )
        with self.assertRaisesRegex(ValueError, "location"):
            self.gate(True)
        save(
            self.root / "scan-location-post.json",
            {"directory": "scan-post-" + "1" * 32},
        )
        self.registries["frontend"] = "sha256:" + "e" * 64
        with self.assertRaisesRegex(ValueError, "registry binding"):
            self.gate(True)

    def test_stale_report_even_with_updated_hash(self):
        scan = self.root / ("scan-post-" + "1" * 32)
        self.change(
            str(scan.relative_to(self.root)) + "/backend-os.json",
            lambda row: row.update(CreatedAt="2020-01-01T00:00:00+00:00"),
        )
        refresh_receipt(scan)
        with self.assertRaisesRegex(ValueError, "Stale scanner"):
            self.gate(True)

    def test_each_runtime_field_missing_or_changed(self):
        path = self.root / "runtime-contract.json"
        original = path.read_text()
        for field in json.loads(original):
            for remove in (True, False):
                with self.subTest(field=field, remove=remove):
                    value = json.loads(original)
                    if remove:
                        del value[field]
                    else:
                        value[field] = None
                    save(path, value)
                    with self.assertRaises((ValueError, KeyError)):
                        self.gate()
        path.write_text(original)

    def test_absent_or_failed_misconfiguration_blocks(self):
        scan = self.root / ("scan-pre-" + "0" * 32)
        path = scan / "frontend-full.json"
        original = path.read_text()
        for checks in ([], [{"ID": "DS-0002", "Status": "FAIL"}]):
            report = json.loads(original)
            report["Results"][2]["Misconfigurations"] = checks
            save(path, report)
            refresh_receipt(scan)
            with self.assertRaisesRegex(
                ValueError, "Misconfiguration|misconfiguration|security findings"
            ):
                self.gate()

    def test_sealed_archive_changed(self):
        with (self.root / "frontend.tar").open("ab") as output:
            output.write(b"replaced")
        with self.assertRaisesRegex(ValueError, "archive checksum"):
            self.gate()


if __name__ == "__main__":
    unittest.main()
