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
    # Legacy W07 evidence is synthetic and must not inherit a hosted COD branch.
    # Dedicated COD tests override this and require the complete COD proof.
    "GITHUB_REF_NAME": "codex/w07-security-hotfix",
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
            "default_uid": 10001,
            "docker_liveness": True,
            "db_outage_readiness_closed": True,
            "socket_recovery": True,
            "graceful_shutdown": True,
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
    health = [
        {
            "component": role,
            "case": case,
            "status": "PASS",
            "initial_exit": 0 if case == "ok" else 1,
            "seconds": 0.1,
            "docker_state": "healthy" if case in {"ok", "slow-start"} else "unhealthy",
            "redirect_target_requests": 0 if case == "redirect" else None,
        }
        for role in ("backend", "frontend")
        for case in (
            "ok",
            "404",
            "500",
            "redirect",
            "badbody",
            "truncated",
            "incomplete-json-frame",
            "timeout",
            "wrong-port",
            "slow-start",
        )
    ]
    health += [
        {"component": "frontend", "case": case, "status": "PASS", "docker_state": state}
        for case, state in (
            ("hold-ok-app-dead", "unhealthy"),
            ("stopped", "stopped"),
            ("default-app", "healthy"),
            ("wrapped-app", "healthy"),
            ("invalid-port-env", "unhealthy"),
            ("empty-port-env", "unhealthy"),
            ("multiline-port-env", "unhealthy"),
            ("ambiguous-caddy", "unhealthy"),
            ("non-caddy-listener", "unhealthy"),
        )
    ]
    volumes = []
    snapshots = {}
    prefix = "delivery_photos/commercial-live/"
    for case, compatible in {
        "fresh": True,
        "uid10001": True,
        "root-legacy": False,
        "root-shared": False,
        "insufficient": False,
    }.items():
        owner = 10001 if case == "uid10001" else 20002 if case == "insufficient" else 0
        files = (
            {}
            if case == "fresh"
            else {
                prefix
                + name: {
                    "sha256": sha256(("ci04-" + name).encode()).hexdigest(),
                    "uid": owner,
                    "gid": owner,
                    "mode": "0o644" if name == "public.dat" else "0o600",
                }
                for name in (
                    "public.dat",
                    "nested/private.dat",
                    "delivery_photos/proof.dat",
                )
            }
        )
        directories = {
            "delivery_photos": {"uid": 0, "gid": 0, "mode": "0o755"},
            prefix.rstrip("/"): {
                "uid": 10001 if case == "fresh" else owner,
                "gid": 10001 if case == "fresh" else owner,
                "mode": "0o755" if case == "root-shared" else "0o750",
            },
        }
        if case != "fresh":
            for name in ("nested", "delivery_photos"):
                directories[prefix + name] = {
                    "uid": owner,
                    "gid": owner,
                    "mode": "0o755" if case == "root-shared" else "0o750",
                }
        after_directories = dict(directories)
        added = [prefix + "delivery_photos"] if case == "fresh" else []
        for name in added:
            after_directories[name] = {"uid": 10001, "gid": 10001, "mode": "0o755"}
        snapshots[case] = {
            "before": {"files": files, "directories": directories},
            "after": {"files": files, "directories": after_directories},
        }
        volumes.append(
            {
                "case": case,
                "runtime_compatible": compatible,
                "test": "PASS",
                "sha256_unchanged": True,
                "metadata_unchanged": True,
                "deployment_gate": (
                    "PASS" if compatible else "OWNER_OWNERSHIP_PLAN_REQUIRED"
                ),
                "read_compatibility": {
                    name: case == "uid10001"
                    or (case == "root-shared" and name == "public.dat")
                    for name in (
                        "public.dat",
                        "nested/private.dat",
                        "delivery_photos/proof.dat",
                    )
                },
                "old_image_cap_drop_all_readable": (
                    None if case == "fresh" else case in {"root-legacy", "root-shared"}
                ),
                "preserved_file_count": len(files),
                "new_directories": added,
            }
        )
    save(
        root / "ci04-health-volume.json",
        {
            "context": CONTEXT,
            "subjects": subjects,
            "scope": "LOCAL/TEST ONLY",
            "health": health,
            "volume": volumes,
            "synthetic_media": snapshots,
            "rollback_subject": {
                "daemon_id": "sha256:" + "6" * 64,
                "config_digest": "sha256:cc3f666859ac02fe27d388adfbeba25c2fbd883dcca19469239016a74ae9395c",
                "revision": "31ee38d2cf8c5c9151dc916b3aeb0d61890e36b0",
                "platform": "linux/amd64",
            },
            "rollback_scope": "READ_ONLY_MEDIA_CAP_DROP_ALL",
            "rollback_reference": "ghcr.io/phucd3/ai-flower-demo-backend@sha256:42cf8e375fa2a692ecdeb6b4a4a639bb29f5fd5c6ce6850407b42600b4c8f5aa",
            "health_config": {
                role: {
                    "Test": (
                        ["CMD", "python", "/usr/local/bin/aiflower-healthcheck.py"]
                        if role == "backend"
                        else ["CMD", "/usr/local/bin/aiflower-frontend-healthcheck"]
                    ),
                    "Interval": 30_000_000_000,
                    "Timeout": 3_000_000_000,
                    "StartPeriod": 30_000_000_000,
                    "Retries": 3,
                }
                for role in ("backend", "frontend")
            },
        },
    )
    from w07_timezone_contract import SAMPLES

    rows = []
    for value in SAMPLES:
        at = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
        local = at.astimezone(timezone(timedelta(hours=7)))
        day = local.replace(hour=0, minute=0, second=0)
        month = day.replace(day=1)
        end = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
        rows.append(
            {
                "expiration_utc_naive": value,
                "unix_from_naive": int(at.timestamp()),
                "unix_from_aware_utc": int(at.timestamp()),
                "otp_hash": "a" * 64,
                "prior_otp": "MATCH",
                "expired_at_boundary": True,
                "business_date": str(local.date()),
                "business_windows": [
                    x.isoformat() for x in (day, day + timedelta(days=1), month, end)
                ],
                "session_exp": int(at.timestamp()) + 1800,
                "session_exp_expected": int(at.timestamp()) + 1800,
                "session_valid_before_expiry": True,
                "session_expired_at_boundary": True,
                "voucher_at_end_inclusive": True,
                "voucher_after_end_rejected": True,
                "financial_utc_naive": value,
                "receipt_utc": at.isoformat(),
                "express_sla": [
                    value,
                    (at + timedelta(hours=2)).replace(tzinfo=None).isoformat(),
                ],
            }
        )
    profile = {
        "scope": "SYNTHETIC_NO_DB_NO_PROVIDER",
        "TZ": None,
        "tzname": ["UTC", "UTC"],
        "timezone_seconds_west": 0,
        "schedule_utc": ["2026-12-07T01:00:00+00:00", "2026-12-07T02:00:00+00:00"],
        "rows": rows,
    }
    ci04 = json.loads((root / "ci04-health-volume.json").read_text())
    save(
        root / "timezone-compatibility.json",
        {
            "context": CONTEXT,
            "backend": subjects["backend"],
            "legacy": ci04["rollback_subject"],
            "profiles": {
                stage: profile for stage in ("legacy", "candidate", "rollback")
            },
        },
    )
    return subjects, registries
