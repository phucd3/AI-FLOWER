"""Complete synthetic evidence. No real registry, payment or user data."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import tarfile
from zipfile import ZipFile
from contextlib import contextmanager
from unittest.mock import patch

from w07_evidence import file_hash
from w07_go_record import CADDY, CADDY_COMMIT, BINARY_HASH, build_modules, lock_hash

REVISION = "a" * 40
ENV = {
    "GITHUB_SHA": REVISION,
    "GITHUB_RUN_ID": "123",
    "GITHUB_RUN_ATTEMPT": "1",
    "GITHUB_REPOSITORY": "phucd3/AI-FLOWER",
}
CONTEXT = {
    "revision": REVISION,
    "run_id": "123",
    "attempt": "1",
    "repository": ENV["GITHUB_REPOSITORY"],
}


def save(path, value):
    path.write_text(json.dumps(value))


@contextmanager
def observation(root, subjects):
    extracted = {
        "binary_sha256": BINARY_HASH,
        "build_info_sha256": file_hash(Path(root) / "caddy-build-info.txt"),
    }
    with patch("w07_certification.observe_pair", return_value=subjects), patch(
        "w07_certification.observe_caddy", return_value=extracted
    ):
        yield


def refresh_receipt(directory):
    receipt = json.loads((directory / "scan-receipt.json").read_text())
    for name in receipt["files"]:
        if (directory / name).exists():
            receipt["files"][name] = file_hash(directory / name)
    save(directory / "scan-receipt.json", receipt)


def fixture(root):
    root = Path(root)
    now = datetime.now(timezone.utc) - timedelta(seconds=2)
    subjects, artifacts = {}, {}
    for component, number in (("backend", "1"), ("frontend", "2")):
        layer_bytes = (component + " synthetic layer").encode()
        config = {
            "os": "linux",
            "architecture": "amd64",
            "rootfs": {"diff_ids": ["sha256:" + sha256(layer_bytes).hexdigest()]},
            "config": {
                "User": "10001",
                "Labels": {"org.opencontainers.image.revision": REVISION},
                "Healthcheck": {"Test": ["CMD", "true"]},
            },
        }
        raw = json.dumps(config).encode()
        digest = "sha256:" + sha256(raw).hexdigest()
        subjects[component] = {
            "daemon_id": "sha256:" + str(int(number) + 2) * 64,
            "config_digest": digest,
            "diff_ids": config["rootfs"]["diff_ids"],
            "revision": REVISION,
            "platform": "linux/amd64",
            "user": "10001",
            "healthcheck": True,
        }
        inventory = {
            key: subjects[component][key]
            for key in ("config_digest", "diff_ids", "revision", "platform")
        }
        inventory.update(status="PASS", layers=1)
        save(root / f"{component}-content.json", inventory)
        archive = root / f"{component}.tar"
        manifest = [{"Config": "config.json", "Layers": ["layer.tar"]}]
        with tarfile.open(archive, "w") as output:
            for name, data in (
                ("config.json", raw),
                ("manifest.json", json.dumps(manifest).encode()),
                ("layer.tar", layer_bytes),
            ):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                output.addfile(info, io.BytesIO(data))
        artifacts[component] = {
            "id": subjects[component]["daemon_id"],
            "archive_sha256": file_hash(archive),
            "transfer_tag": f"ai-flower-w07-certified:{component}-{REVISION}",
        }
    save(root / "w07-image-bindings.json", {"context": CONTEXT, "subjects": subjects})
    save(
        root / "w07-artifacts.json",
        {"context": CONTEXT, "subjects": subjects, "artifacts": artifacts},
    )
    runtime = {
        "context": CONTEXT,
        "subjects": subjects,
        "status": "PASS",
        "uid": 10001,
        "listeners": [8080, 8081],
        "restart": True,
        "graceful_shutdown": True,
        "routing": ["SPA", "API", "media", "WebSocket", "callback"],
        "upstream": "mock",
        "network": "isolated-loopback",
        "maintenance_headers": True,
        "health_readiness": True,
        "filesystem_permissions": True,
        "cap_drop_all": True,
        "no_new_privileges": True,
        "no_published_ports": True,
    }
    save(root / "runtime-contract.json", runtime)
    save(
        root / "p2-contract.json",
        {
            "status": "PASS",
            "subject": subjects["backend"],
            "context": CONTEXT,
            "p2_steps": 14,
            "wallet_overlay": False,
            "demo_write_denied": True,
            "recovery_callback_retry": True,
            "recovery_mode": True,
            "health_readiness": True,
        },
    )
    # Real source lock entries; synthetic build info is labelled fixture by this module.
    lines = Path("frontend/caddy/go.sum").read_text().splitlines()
    declared = Path("frontend/caddy/go.mod").read_text()
    dep = next(
        line
        for line in lines
        if "/go.mod " not in line
        and all(piece in declared for piece in line.split()[:2])
    )
    buildinfo = root / "caddy-build-info.txt"
    buildinfo.write_text(
        "fixture: go1.27.4\n\tpath\t"
        + CADDY
        + "/cmd/caddy\n\tdep\t"
        + dep.replace(" ", "\t")
        + "\n"
    )
    modules = build_modules(buildinfo)
    for mode in ("source", "binary"):
        events = [
            {
                "config": {
                    "scanner_name": "govulncheck",
                    "scanner_version": "v1.10.0",
                    "scan_mode": mode,
                    "scan_level": "symbol",
                    "protocol_version": "v1.0.0",
                    "db_last_modified": now.isoformat(),
                }
            },
            {
                "SBOM": {
                    "go_version": "go1.27.4",
                    "modules": [
                        {"path": name, "version": version}
                        for name, version in modules.items()
                    ],
                }
            },
        ]
        (root / f"go-{mode}.jsonl").write_text(
            "\n".join(json.dumps(row) for row in events)
        )
        (root / f"go-{mode}.exit").write_text("0")
    (root / "govulncheck-build-info.txt").write_text(
        "fixture: go1.27.4\n\tmod\tgolang.org/x/vuln\tv1.10.0\th1:fixture\n"
    )
    save(root / "go-db-metadata.json", {"modified": now.isoformat()})
    with ZipFile(root / "go-db.zip", "w") as database:
        database.writestr("index/db.json", json.dumps({"modified": now.isoformat()}))
    db_hash = file_hash(root / "go-db.zip")
    (root / "go-db.sha256").write_text(db_hash)
    save(
        root / "go-evidence.json",
        {
            "context": CONTEXT,
            "subject": subjects["frontend"],
            "binary_sha256": BINARY_HASH,
            "source_commit": CADDY_COMMIT,
            "toolchain": "go1.27.4",
            "build_info_sha256": file_hash(buildinfo),
            "modules": modules,
            "go_mod_sha256": lock_hash("frontend/caddy/go.mod"),
            "go_sum_sha256": lock_hash("frontend/caddy/go.sum"),
            "reports": {
                mode: file_hash(root / f"go-{mode}.jsonl")
                for mode in ("source", "binary")
            },
            "scanner_build_info_sha256": file_hash(root / "govulncheck-build-info.txt"),
            "db_metadata_sha256": file_hash(root / "go-db-metadata.json"),
            "db_archive_sha256": db_hash,
        },
    )
    registries = {
        component: "sha256:" + number * 64
        for component, number in (("backend", "8"), ("frontend", "9"))
    }
    for phase in ("pre", "post"):
        scan = root / f"scan-{phase}-{'0'*32 if phase=='pre' else '1'*32}"
        scan.mkdir()
        started = (now - timedelta(seconds=10)).isoformat()
        finished = (now + timedelta(seconds=1)).isoformat()
        request = {
            "context": CONTEXT,
            "subjects": subjects,
            "phase": phase,
            "registry": registries if phase == "post" else {},
            "scan_id": scan.name.rsplit("-", 1)[1],
            "started": started,
        }
        save(root / f"scan-request-{phase}.json", request)
        save(root / f"scan-location-{phase}.json", {"directory": scan.name})
        save(
            scan / "trivy-version.json",
            {
                "Version": "0.76.2",
                "VulnerabilityDB": {
                    "UpdatedAt": (now - timedelta(hours=1)).isoformat(),
                    "NextUpdate": (now + timedelta(hours=8)).isoformat(),
                },
            },
        )
        save(scan / "npm-audit.json", {"metadata": {"vulnerabilities": {"total": 0}}})
        save(
            scan / "python-audit.json",
            {"dependencies": [{"name": "fixture", "version": "1.0", "vulns": []}]},
        )
        (scan / "backend-runtime.txt").write_text("fixture==1.0\n")
        for component in subjects:
            subject = subjects[component]
            config_checks = {
                "Type": "dockerfile",
                "Class": "config",
                "Target": "/fixture/image.tar",
                "MisconfSummary": {"Successes": 2},
                "Misconfigurations": [
                    {"ID": name, "Status": "PASS"} for name in ("DS-0002", "DS-0026")
                ],
            }
            report = {
                "ArtifactName": "/fixture/image.tar",
                "CreatedAt": now.isoformat(),
                "Metadata": {
                    "ImageID": subject["config_digest"],
                    "DiffIDs": subject["diff_ids"],
                    "OS": {"Family": "alpine"},
                    "ImageConfig": {},
                },
                "Results": [
                    {"Class": "os-pkgs", "Packages": [{"Name": "fixture-os"}]},
                    {"Class": "lang-pkgs", "Packages": [{"Name": "fixture-lib"}]},
                    config_checks,
                ],
            }
            save(scan / f"{component}-full.json", report)
            save(scan / f"{component}-os.json", report)
            save(
                scan / f"{component}-dockerfile.json",
                {
                    "CreatedAt": now.isoformat(),
                    "Results": [
                        {
                            **config_checks,
                            "Target": (
                                "Dockerfile.commercial"
                                if component == "backend"
                                else "Dockerfile"
                            ),
                        }
                    ],
                },
            )
            save(
                scan / f"{component}-sbom.json",
                {
                    "bomFormat": "CycloneDX",
                    "components": [{"name": "fixture"}],
                    "metadata": {
                        "component": {
                            "properties": [
                                {
                                    "name": "aquasecurity:trivy:ImageID",
                                    "value": subject["config_digest"],
                                }
                            ]
                        }
                    },
                },
            )
            save(
                scan / f"{component}-secrets.json",
                {
                    "status": "PASS",
                    "config_digest": subject["config_digest"],
                    "findings": 0,
                },
            )
            for scanner in ("os", "full", "dockerfile", "sbom", "secrets"):
                (scan / f"{component}-{scanner}.exit").write_text("0")
        for scanner in ("npm", "python"):
            (scan / f"{scanner}-audit.exit").write_text("0")
        save(
            scan / "scan-receipt.json",
            {
                **request,
                "finished": finished,
                "files": {path.name: file_hash(path) for path in scan.iterdir()},
            },
        )
    return subjects, registries
