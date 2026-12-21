from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from contextlib import ExitStack

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from w07_certification import (
    go_scan,
    image_scan,
    require_jobs,
    sbom_matches,
    verify_manifest,
    verify_pair,
)
import w07_registry
from w07_fixture import fixture, ENV, REVISION, observation
from w07_go_record import CADDY


class Certification(unittest.TestCase):
    def test_canonical_push_needs_enough_time_and_final_check_rejects_expiry(self):
        now = datetime.now(timezone.utc)
        limit = w07_registry.PUSH_TIMEOUT_SECONDS + w07_registry.PUSH_DEADLINE_MARGIN_SECONDS
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            (evidence / "go-evidence.json").write_text("{}")
            with patch.object(w07_registry, "canonical_requested", return_value=True), \
                 patch.object(w07_registry, "run_context", return_value={}), \
                 patch.object(w07_registry, "validate_go_upstream") as validate:
                validate.return_value = now + timedelta(seconds=limit - 1)
                with self.assertRaisesRegex(ValueError, "too short"):
                    w07_registry.canonical_publication_window(evidence, limit)
                validate.return_value = now + timedelta(seconds=limit + 60)
                w07_registry.canonical_publication_window(evidence, limit)
                validate.return_value = now - timedelta(seconds=1)
                with self.assertRaisesRegex(ValueError, "too short"):
                    w07_registry.canonical_publication_window(evidence)

    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.dict("os.environ", ENV).start()
        self.now = datetime.now(timezone.utc)
        self.inventory = {
            "config_digest": "sha256:" + "c" * 64,
            "diff_ids": ["sha256:" + "d" * 64],
            "layers": 1,
        }
        self.database = {
            "VulnerabilityDB": {
                "UpdatedAt": self.now.isoformat(),
                "NextUpdate": (self.now + timedelta(hours=8)).isoformat(),
            }
        }
        self.report = {
            "Metadata": {
                "ImageID": self.inventory["config_digest"],
                "DiffIDs": self.inventory["diff_ids"],
                "OS": {"Family": "alpine"},
            },
            "Results": [
                {"Class": "os-pkgs", "Packages": [{"Name": "alpine"}]},
                {"Class": "lang-pkgs", "Packages": [{"Name": "caddy"}]},
            ],
        }

    def test_all_prerequisites_must_have_run(self):
        good = {
            name: "success" for name in ("secret-scan", "backend-unit", "regression")
        }
        require_jobs(good)
        for state in ("skipped", "failure", "cancelled", "pending", ""):
            with self.subTest(state=state), self.assertRaises(ValueError):
                require_jobs({**good, "regression": state})
        with self.assertRaises(ValueError):
            require_jobs({"secret-scan": "success"})

    def test_fresh_complete_image(self):
        image_scan(self.report, self.inventory, self.database, self.now)

    def test_each_severity_is_blocked(self):
        for severity in ("CRITICAL", "HIGH", "UNKNOWN", "MEDIUM", "LOW"):
            report = deepcopy(self.report)
            report["Results"][1]["Vulnerabilities"] = [{"Severity": severity}]
            with self.subTest(severity=severity), self.assertRaises(ValueError):
                image_scan(report, self.inventory, self.database, self.now)

    def test_secrets_and_missing_library_fail(self):
        for field in ("Secrets", "Misconfigurations"):
            report = deepcopy(self.report)
            report["Results"][0][field] = [{"ID": "fixture"}]
            with self.subTest(field=field), self.assertRaises(ValueError):
                image_scan(report, self.inventory, self.database, self.now)
        self.report["Results"].pop()
        with self.assertRaises(ValueError):
            image_scan(self.report, self.inventory, self.database, self.now)

    def test_identity_and_layer_order(self):
        for field in ("ImageID", "DiffIDs"):
            report = deepcopy(self.report)
            report["Metadata"][field] = "different"
            with self.subTest(field=field), self.assertRaises(ValueError):
                image_scan(report, self.inventory, self.database, self.now)

    def test_old_and_future_database_fail(self):
        for offset in (-48, 1):
            db = deepcopy(self.database)
            db["VulnerabilityDB"]["UpdatedAt"] = (
                self.now + timedelta(hours=offset)
            ).isoformat()
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                image_scan(self.report, self.inventory, db, self.now)

    def test_bom_identity(self):
        bom = {
            "bomFormat": "CycloneDX",
            "metadata": {
                "component": {
                    "properties": [
                        {
                            "name": "aquasecurity:trivy:ImageID",
                            "value": self.inventory["config_digest"],
                        }
                    ]
                }
            },
            "components": [{"name": "caddy"}],
        }
        sbom_matches(bom, self.inventory)
        bom["metadata"]["component"] = {}
        with self.assertRaises(ValueError):
            sbom_matches(bom, self.inventory)

    def test_registry_digest_config_and_layer_failures(self):
        manifest = {
            "schemaVersion": 2,
            "config": {"digest": self.inventory["config_digest"], "size": 1},
            "layers": [{"digest": "sha256:" + "a" * 64, "size": 1}],
        }
        raw = json.dumps(manifest).encode()
        digest = "sha256:" + sha256(raw).hexdigest()
        verify_manifest(raw, digest, self.inventory)
        with self.assertRaises(ValueError):
            verify_manifest(raw + b" ", digest, self.inventory)
        for changed in ({"config_digest": "wrong"}, {"layers": 0}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                verify_manifest(raw, digest, {**self.inventory, **changed})

    def test_go_pretty_stream_findings_missing_and_mode(self):
        config = {
            "scanner_name": "govulncheck",
            "scanner_version": "v1.10.0",
            "scan_mode": "source",
            "scan_level": "symbol",
            "protocol_version": "v1.0.0",
            "db_last_modified": self.now.isoformat(),
        }
        events = [
            {"config": config},
            {
                "SBOM": {
                    "go_version": "go1.27.5",
                    "modules": [
                        {"path": CADDY, "version": "(devel)"},
                        {"path": "stdlib", "version": "go1.27.5"},
                    ],
                }
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "go.json"
            path.write_text("\n".join(json.dumps(row, indent=2) for row in events))
            go_scan(path, "source")
            for toolchain, stdlib in [("go1.27.4", "go1.27.5"), ("go1.27.5", "go1.27.4")]:
                stale = json.loads(json.dumps(events))
                stale[1]["SBOM"]["go_version"] = toolchain
                stale[1]["SBOM"]["modules"][1]["version"] = stdlib
                path.write_text("\n".join(json.dumps(row) for row in stale))
                with self.subTest(toolchain=toolchain, stdlib=stdlib), self.assertRaises(ValueError):
                    go_scan(path, "source")
            path.write_text("\n".join(json.dumps(row) for row in events))
            with self.assertRaises(ValueError):
                go_scan(path, "binary")
            path.write_text(
                "\n".join(
                    json.dumps(row)
                    for row in events + [{"finding": {"osv": "FIXTURE"}}]
                )
            )
            with self.assertRaises(ValueError):
                go_scan(path, "source")
            path.write_text(json.dumps({"config": config}))
            with self.assertRaises(ValueError):
                go_scan(path, "source")

    def test_missing_evidence_cannot_publish_or_call_registry(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "w07_certification.observe_pair", return_value={}
            ), self.assertRaises(OSError):
                verify_pair(directory, "a" * 40, sealed=False)
            with patch.dict(
                "os.environ",
                {
                    "RUNNER_TEMP": directory,
                    "GITHUB_SHA": "a" * 40,
                    "GITHUB_REF_NAME": "codex/w08-urgent-final-test",
                    "GITHUB_EVENT_NAME": "workflow_dispatch",
                    "W07_PUBLISH_APPROVED": "true",
                    "GITHUB_ACTOR": "phucd3",
                    "GITHUB_REPOSITORY": "phucd3/AI-FLOWER",
                },
            ), patch.object(w07_registry.subprocess, "run") as command, patch.object(
                w07_registry, "fetch_manifest"
            ) as registry:
                with self.assertRaises(OSError):
                    w07_registry.run()
                command.assert_not_called()
                registry.assert_not_called()

    def test_wrong_branch_does_not_publish(self):
        with patch.dict(
            "os.environ",
            {
                "RUNNER_TEMP": ".",
                "GITHUB_SHA": "a" * 40,
                "GITHUB_REF_NAME": "main",
            },
        ), patch.object(w07_registry.subprocess, "run") as command:
            with self.assertRaises(ValueError):
                w07_registry.run()
            command.assert_not_called()

    def test_anonymous_blob_verification_ignores_local_docker_cache(self):
        blob = b"isolated OCI fixture"
        descriptor = {"digest": "sha256:" + sha256(blob).hexdigest(), "size": len(blob)}
        for received in (blob, b"wrong bytes"):
            with self.subTest(valid=received == blob), patch.object(
                w07_registry, "get", return_value=(b'{"token":"public-fixture"}', {})
            ), patch.object(
                w07_registry,
                "urlopen",
                side_effect=lambda *args, **kwargs: io.BytesIO(received),
            ):
                if received == blob:
                    w07_registry.verify_anonymous_blobs(
                        "fixture/image", {"config": descriptor, "layers": [descriptor]}
                    )
                else:
                    with self.assertRaises(ValueError):
                        w07_registry.verify_anonymous_blobs(
                            "fixture/image",
                            {"config": descriptor, "layers": [descriptor]},
                        )

    def test_complete_pair_and_missing_p2_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subjects, registries = fixture(root)
            with observation(root, subjects):
                self.assertEqual(verify_pair(root, REVISION)["status"], "PASS")
                p2_original = (root / "p2-contract.json").read_text()
                (root / "p2-contract.json").unlink()
                with self.assertRaises(OSError):
                    verify_pair(root, REVISION)
                (root / "p2-contract.json").write_text(p2_original)
                self.assertEqual(
                    verify_pair(root, REVISION, post=True, registries=registries)[
                        "phase"
                    ],
                    "post-pull",
                )

    def test_registry_orchestration_mock_success_and_post_scan_failure(self):
        for fail_scan, existing, tag_changed, wrong_existing in (
            (False, False, False, False),
            (True, False, False, False),
            (False, True, False, False),
            (False, False, True, False),
            (False, True, False, True),
        ):
            with self.subTest(
                fail_scan=fail_scan,
                existing=existing,
                tag_changed=tag_changed,
                wrong_existing=wrong_existing,
            ), tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
                evidence = Path(directory) / "demo-public-images"
                evidence.mkdir()
                revision = "a" * 40
                inventory = {**self.inventory, "revision": revision}
                artifacts = {}
                (evidence / "w07-image-bindings.json").write_text("{}")
                for component in ("backend", "frontend"):
                    data = (component + "-fixture").encode()
                    (evidence / (component + ".tar")).write_bytes(data)
                    (evidence / (component + "-content.json")).write_text(
                        json.dumps(inventory)
                    )
                    artifacts[component] = {
                        "id": component,
                        "transfer_tag": f"ai-flower-w07-certified:{component}-{revision}",
                        "archive_sha256": sha256(data).hexdigest(),
                    }
                (evidence / "w07-artifacts.json").write_text(
                    json.dumps({"artifacts": artifacts})
                )
                stack.enter_context(
                    patch.object(
                        w07_registry,
                        "validate_seal",
                        return_value={"artifacts": artifacts},
                    )
                )
                manifest = {
                    "schemaVersion": 2,
                    "config": {"digest": self.inventory["config_digest"], "size": 1},
                    "layers": [{"digest": "sha256:" + "f" * 64, "size": 1}],
                }
                raw = json.dumps(manifest).encode()
                digest = "sha256:" + sha256(raw).hexdigest()
                stack.enter_context(
                    patch.dict(
                        "os.environ",
                        {
                            "RUNNER_TEMP": directory,
                            "GITHUB_SHA": revision,
                            "GITHUB_REF_NAME": "codex/w08-urgent-final-test",
                            "GITHUB_EVENT_NAME": "workflow_dispatch",
                            "W07_PUBLISH_APPROVED": "true",
                            "GITHUB_ACTOR": "phucd3",
                            "GITHUB_REPOSITORY": "phucd3/AI-FLOWER",
                            "GHCR_TOKEN": "fixture-no-real-token",
                        },
                    )
                )
                gate = stack.enter_context(
                    patch.object(
                        w07_registry, "verify_pair", return_value={"status": "PASS"}
                    )
                )
                stack.enter_context(
                    patch.object(w07_registry, "audit", return_value=inventory)
                )
                stack.enter_context(
                    patch.object(
                        w07_registry,
                        "loaded_config_digest",
                        return_value=self.inventory["config_digest"],
                    )
                )
                stack.enter_context(
                    patch.object(
                        w07_registry,
                        "inspect",
                        return_value={
                            "Id": "fixture-loaded-id",
                            "Os": "linux",
                            "Architecture": "amd64",
                            "RootFS": {"Layers": self.inventory["diff_ids"]},
                            "Config": {
                                "Labels": {
                                    "org.opencontainers.image.revision": revision
                                }
                            },
                        },
                    )
                )
                tag_calls = {}

                def fetch(repository, reference, **kwargs):
                    tag_calls[repository] = tag_calls.get(repository, 0) + int(
                        reference.startswith("w08-sha-")
                    )
                    if (
                        reference.startswith("w08-sha-")
                        and not existing
                        and tag_calls[repository] == 1
                    ):
                        raise HTTPError("fixture", 404, "absent", {}, None)
                    if reference.startswith("w08-sha-") and wrong_existing:
                        bad = json.loads(raw)
                        bad["config"]["digest"] = "sha256:" + "0" * 64
                        bad_raw = json.dumps(bad).encode()
                        return bad_raw, {
                            "Docker-Content-Digest": "sha256:"
                            + sha256(bad_raw).hexdigest()
                        }
                    if (
                        reference.startswith("w08-sha-")
                        and tag_changed
                        and tag_calls[repository] > 1
                    ):
                        return raw, {"Docker-Content-Digest": "sha256:" + "0" * 64}
                    return raw, {"Docker-Content-Digest": digest}

                stack.enter_context(
                    patch.object(w07_registry, "fetch_manifest", side_effect=fetch)
                )
                stack.enter_context(
                    patch.object(w07_registry, "verify_anonymous_blobs")
                )
                pushes = stack.enter_context(
                    patch.object(
                        w07_registry.subprocess,
                        "check_output",
                        return_value=("digest: " + digest).encode(),
                    )
                )
                stack.enter_context(patch.object(w07_registry.subprocess, "run"))
                stack.enter_context(
                    patch.object(
                        w07_registry,
                        "scan_pair",
                        side_effect=(
                            RuntimeError("TEST scanner unavailable")
                            if fail_scan
                            else None
                        ),
                    )
                )
                if fail_scan or tag_changed or wrong_existing:
                    with self.assertRaises(RuntimeError if fail_scan else ValueError):
                        w07_registry.run()
                    self.assertFalse(
                        (evidence / "w07-registry-certification.json").exists()
                    )
                else:
                    w07_registry.run()
                    result = json.loads(
                        (evidence / "w07-registry-certification.json").read_text()
                    )
                    self.assertEqual(result["status"], "PASS")
                    self.assertEqual(len(result["images"]), 2)
                    self.assertTrue(gate.call_args.kwargs["post"])
                self.assertEqual(pushes.call_count, 0 if existing else 2)


if __name__ == "__main__":
    unittest.main()
