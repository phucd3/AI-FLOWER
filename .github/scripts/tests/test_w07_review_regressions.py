"""Regression cases for the independently reproduced W07 certification gaps."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from w07_certification import verify_pair


def baseline_fixture(root):
    now = datetime.now(timezone.utc)
    inventory = {
        "config_digest": "sha256:" + "c" * 64,
        "diff_ids": ["sha256:" + "d" * 64],
        "layers": 1,
        "revision": "a" * 40,
        "platform": "linux/amd64",
        "status": "PASS",
    }
    values = {
        "rc-policy.json": {
            key: {"status": "PASS"}
            for key in ("npm", "pip", "backend-os", "frontend-os")
        },
        "npm-audit.json": {"metadata": {"vulnerabilities": {"total": 0}}},
        "trivy-version.json": {
            "VulnerabilityDB": {
                "UpdatedAt": now.isoformat(),
                "NextUpdate": (now + timedelta(hours=8)).isoformat(),
            }
        },
        "runtime-contract.json": {
            "status": "PASS",
            "uid": 10001,
            "listeners": [8080, 8081],
            "graceful_shutdown": True,
            "backend": "image-A",
            "frontend": "image-B",
        },
        "w07-image-bindings.json": {"backend": "image-A", "frontend": "image-B"},
        "p2-contract.json": {
            "status": "PASS",
            "backend": "image-A",
            "p2_steps": 14,
            "wallet_overlay": False,
            "demo_write_denied": True,
            "recovery_callback_retry": True,
        },
    }
    for component in ("backend", "frontend"):
        values[component + "-content.json"] = deepcopy(inventory)
        values[component + "-full.json"] = {
            "Metadata": {
                "ImageID": inventory["config_digest"],
                "DiffIDs": inventory["diff_ids"],
                "OS": {"Family": "alpine"},
            },
            "Results": [
                {"Class": "os-pkgs", "Packages": [{"Name": "fixture-os"}]},
                {"Class": "lang-pkgs", "Packages": [{"Name": "fixture-lib"}]},
            ],
        }
        values[component + "-sbom.json"] = {
            "bomFormat": "CycloneDX",
            "metadata": {
                "component": {
                    "properties": [
                        {
                            "name": "aquasecurity:trivy:ImageID",
                            "value": inventory["config_digest"],
                        }
                    ]
                }
            },
            "components": [{"name": "unrelated"}],
        }
        values[component + "-secrets.json"] = {
            "status": "PASS",
            "config_digest": inventory["config_digest"],
            "findings": 0,
        }
    for name, value in values.items():
        (root / name).write_text(json.dumps(value))
    for mode in ("source", "binary"):
        (root / f"go-{mode}.exit").write_text("0")
        (root / f"go-{mode}.jsonl").write_text(
            json.dumps(
                {
                    "config": {
                        "scanner_name": "govulncheck",
                        "scanner_version": "v1.10.0",
                        "scan_mode": mode,
                        "db_last_modified": now.isoformat(),
                    }
                }
            )
            + "\n"
            + json.dumps({"SBOM": {"modules": [{"path": "unrelated"}]}})
        )


class ReviewRegressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        baseline_fixture(self.root)

    def test_runtime_and_bindings_replaced_together(self):
        for file in ("runtime-contract.json", "w07-image-bindings.json"):
            value = json.loads((self.root / file).read_text())
            value["frontend"] = "different-image-not-scanned"
            (self.root / file).write_text(json.dumps(value))
        with self.assertRaises((ValueError, OSError, KeyError)):
            verify_pair(self.root, "a" * 40)

    def test_go_inventory_unrelated_to_caddy(self):
        with self.assertRaises((ValueError, OSError, KeyError)):
            verify_pair(self.root, "a" * 40)

    def test_missing_os_exit_status_after_pull(self):
        with self.assertRaises((ValueError, OSError, KeyError)):
            verify_pair(self.root, "a" * 40, post=True)

    def test_old_reports_accepted_as_post_pull(self):
        with self.assertRaises((ValueError, OSError, KeyError)):
            verify_pair(self.root, "a" * 40, post=True)

    def test_runtime_missing_routing_restart_network_and_headers(self):
        with self.assertRaises((ValueError, OSError, KeyError)):
            verify_pair(self.root, "a" * 40)


if __name__ == "__main__":
    unittest.main()
