"""Fail-closed contracts for W07 artifacts. Never contacts a payment provider."""

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from zipfile import ZipFile
from w07_evidence import (
    file_hash,
    observe_pair,
    observe_caddy,
    require,
    run_context,
    validate_scanner_receipt,
    validate_subject,
    validate_seal,
)
from w07_go_record import BINARY_HASH, CADDY, CADDY_COMMIT, build_modules, lock_hash


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def go_scan(path, mode, expected_modules=None, database_modified=None, *, upstream_exception=False):
    content = Path(path).read_text(encoding="utf-8-sig").strip()
    events = []
    decoder = json.JSONDecoder()
    while content:
        event, end = decoder.raw_decode(content)
        events.append(event)
        content = content[end:].lstrip()
    configs = [event["config"] for event in events if "config" in event]
    if len(configs) != 1 or any("finding" in event for event in events):
        raise ValueError("Incomplete or vulnerable Go scan")
    config = configs[0]
    if (config["scanner_name"], config["scanner_version"], config["scan_mode"]) != (
        "govulncheck",
        "v1.10.0",
        mode,
    ):
        raise ValueError("Unexpected Go scanner")
    require(
        config.get("scan_level") == "symbol"
        and config.get("protocol_version") == "v1.0.0",
        "Incomplete Go scanner mode",
    )
    require(
        database_modified is None or config["db_last_modified"] == database_modified,
        "Go database provenance mismatch",
    )
    inventories = [event["SBOM"] for event in events if "SBOM" in event]
    if len(inventories) != 1 or not inventories[0].get("modules"):
        raise ValueError("Missing Go module scan inventory")
    inventory = inventories[0]
    require(
        inventory.get("go_version") == "go1.27.5", "Unexpected scanned Go toolchain"
    )
    modules = {}
    for module in inventory["modules"]:
        name, version = module["path"], module.get("version")
        require(name not in modules, "Duplicate Go module evidence")
        if name == CADDY and version is None:
            version = "(devel)"
        if name == "stdlib" and version == "v1.27.5":
            version = "go1.27.5"
        modules[name] = version
    require(modules.get(CADDY) == "(devel)", "Caddy module missing from scan")
    require(
        modules.get("stdlib") == "go1.27.5", "Go standard library missing from scan"
    )
    if expected_modules is not None:
        require(
            modules == expected_modules, "Go scanner module graph differs from binary"
        )
    modified = datetime.fromisoformat(config["db_last_modified"].replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)
    if upstream_exception is True:
        from w07_go_database import START, DEADLINE
        require(START <= now <= DEADLINE, "Go upstream exception expired")
    elif upstream_exception:
        require(now <= upstream_exception, "Canonical Go snapshot receipt expired")
    age = (now - modified).total_seconds()
    if age < 0 or (age > 172800 and not upstream_exception):
        raise ValueError("Stale Go vulnerability database")
    return modules


def require_jobs(results):
    expected = {"secret-scan", "backend-unit", "regression"}
    if set(results) != expected or any(
        result != "success" for result in results.values()
    ):
        raise ValueError("Every mandatory prerequisite must succeed")


def image_scan(report, inventory, database, now=None):
    now = now or datetime.now(timezone.utc)
    db = database["VulnerabilityDB"]
    updated = datetime.fromisoformat(db["UpdatedAt"].replace("Z", "+00:00"))
    deadline = datetime.fromisoformat(db["NextUpdate"].replace("Z", "+00:00"))
    if not updated <= now <= deadline or (now - updated).total_seconds() > 86400:
        raise ValueError("CVE database missing, stale or from the future")
    metadata = report["Metadata"]
    if (
        metadata["ImageID"] != inventory["config_digest"]
        or metadata["DiffIDs"] != inventory["diff_ids"]
    ):
        raise ValueError("Security evidence belongs to another image")
    if metadata["OS"].get("EOSL"):
        raise ValueError("End-of-life image OS")
    results = report["Results"]
    if not any(
        result.get("Class") == "os-pkgs" and result.get("Packages")
        for result in results
    ):
        raise ValueError("Missing OS inventory")
    if not any(
        result.get("Class") == "lang-pkgs" and result.get("Packages")
        for result in results
    ):
        raise ValueError("Missing application dependency inventory")
    if any(
        result.get("Vulnerabilities")
        or result.get("Secrets")
        or any(
            check.get("Status") != "PASS"
            for check in result.get("Misconfigurations", [])
        )
        for result in results
    ):
        raise ValueError("Unresolved image security findings")


def sbom_matches(bom, inventory):
    components = bom.get("components")
    if (
        bom.get("bomFormat") != "CycloneDX"
        or not isinstance(components, list)
        or not components
    ):
        raise ValueError("Missing SBOM components")
    # Trivy encodes the image config digest in the root BOM component.
    root = bom["metadata"]["component"]
    ids = [
        item["value"]
        for item in root.get("properties", [])
        if item.get("name") == "aquasecurity:trivy:ImageID"
    ]
    if ids != [inventory["config_digest"]]:
        raise ValueError("SBOM identity mismatch")


def verify_manifest(raw, digest, inventory):
    if (
        not re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
        or "sha256:" + sha256(raw).hexdigest() != digest
    ):
        raise ValueError("Registry manifest digest mismatch")
    manifest = json.loads(raw)
    if (
        manifest.get("schemaVersion") != 2
        or manifest["config"]["digest"] != inventory["config_digest"]
    ):
        raise ValueError("Registry config mismatch")
    if len(manifest["layers"]) != inventory["layers"] or not manifest["layers"]:
        raise ValueError("Registry layer count mismatch")
    require(
        type(manifest["config"].get("size")) is int
        and 0 < manifest["config"]["size"] <= 4 << 20,
        "Invalid registry config size",
    )
    if any(
        not re.fullmatch(r"sha256:[a-f0-9]{64}", item["digest"])
        or type(item["size"]) is not int
        or not 0 < item["size"] <= 4 << 30
        for item in manifest["layers"]
    ):
        raise ValueError("Invalid registry layer descriptors")
    require(
        sum(item["size"] for item in manifest["layers"]) <= 4 << 30,
        "Registry component exceeds transfer bound",
    )
    return manifest


def misconfiguration_scan(report, *, image=False, dockerfile=None):
    if image:
        require(
            "ImageConfig" in report["Metadata"],
            "Image config scanner did not observe OCI config",
        )
    target = report.get("ArtifactName") if image else dockerfile
    require(isinstance(target, str) and bool(target), "Misconfiguration target missing")
    rows = [
        row
        for row in report.get("Results", [])
        if row.get("Type") == "dockerfile"
        and row.get("Class") == "config"
        and row.get("Target") == target
    ]
    require(len(rows) == 1, "Misconfiguration scan did not detect the required target")
    checks = [check for row in rows for check in row.get("Misconfigurations", [])]
    detected = {check["ID"] for check in checks}
    require(
        {"DS-0002", "DS-0026"} <= detected,
        "Mandatory misconfiguration checks were not executed",
    )
    require(
        all(check.get("Status") == "PASS" for check in checks),
        "Unresolved misconfiguration findings",
    )
    require(
        len(detected) == len(checks)
        and all(
            row["MisconfSummary"].get(key, 0) == 0
            for row in rows
            for key in ("Failures", "Exceptions")
        ),
        "Incomplete misconfiguration summary",
    )
    require(
        sum(row.get("MisconfSummary", {}).get("Successes", 0) for row in rows) > 0,
        "Misconfiguration scanner returned no successful check evidence",
    )


def runtime_contract(proof, subjects, context):
    require(
        proof["context"] == context and proof["subjects"] == subjects,
        "Runtime evidence identity mismatch",
    )
    required = {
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
    for key, value in required.items():
        require(
            type(proof.get(key)) is type(value) and proof[key] == value,
            "Incomplete runtime control " + key,
        )


def ci04_contract(proof, subjects, context):
    from w07_ci04_contract import ROLLBACK_REFERENCE, ROLLBACK_CONFIG, ROLLBACK_REVISION

    require(
        proof["context"] == context
        and proof["subjects"] == subjects
        and proof["scope"] == "LOCAL/TEST ONLY",
        "CI04 proof identity mismatch",
    )
    configs = proof["health_config"]
    require(set(configs) == {"backend", "frontend"}, "CI04 health config missing")
    for role in configs:
        expected_test = (
            ["CMD", "python", "/usr/local/bin/aiflower-healthcheck.py"]
            if role == "backend"
            else ["CMD", "/usr/local/bin/aiflower-frontend-healthcheck"]
        )
        require(
            configs[role]["Test"] == expected_test
            and all(
                configs[role].get(key) == value
                for key, value in {
                    "Interval": 30_000_000_000,
                    "Timeout": 3_000_000_000,
                    "StartPeriod": 30_000_000_000,
                    "Retries": 3,
                }.items()
            ),
            "CI04 Docker health config mismatch",
        )
    cases = (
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
    expected = {(role, case) for role in ("backend", "frontend") for case in cases}
    expected |= {
        ("frontend", "hold-ok-app-dead"),
        ("frontend", "stopped"),
        ("frontend", "default-app"),
        ("frontend", "wrapped-app"),
        *(
            ("frontend", case)
            for case in (
                "invalid-port-env",
                "empty-port-env",
                "multiline-port-env",
                "ambiguous-caddy",
                "non-caddy-listener",
            )
        ),
    }
    require(
        len(proof["health"]) == len(expected)
        and {(row["component"], row["case"]) for row in proof["health"]} == expected,
        "Incomplete CI04 health matrix",
    )
    for row in proof["health"]:
        case = row["case"]
        state = (
            "healthy"
            if case in {"ok", "slow-start", "default-app", "wrapped-app"}
            else "stopped" if case == "stopped" else "unhealthy"
        )
        require(
            row["status"] == "PASS" and row["docker_state"] == state,
            "CI04 Docker health result differs",
        )
        if case in cases:
            require(
                type(row["initial_exit"]) is int
                and ((row["initial_exit"] == 0) == (case == "ok")),
                "CI04 health exit mismatch",
            )
            require(
                type(row["seconds"]) in (int, float)
                and 0 < row["seconds"] < (4 if case == "timeout" else 6),
                "CI04 health timing invalid",
            )
            require(
                row["redirect_target_requests"] == (0 if case == "redirect" else None),
                "CI04 health followed redirect",
            )
    expected_volumes = {
        "fresh": True,
        "uid10001": True,
        "root-legacy": False,
        "root-shared": False,
        "insufficient": False,
    }
    require(
        len(proof["volume"]) == 5
        and {row["case"]: row["runtime_compatible"] for row in proof["volume"]}
        == expected_volumes,
        "Incomplete CI04 volume matrix",
    )
    require(
        set(proof["synthetic_media"]) == set(expected_volumes),
        "CI04 media snapshots missing",
    )
    require(
        proof["rollback_scope"] == "READ_ONLY_MEDIA_CAP_DROP_ALL",
        "CI04 rollback scope missing",
    )
    old = proof["rollback_subject"]
    require(
        proof["rollback_reference"] == ROLLBACK_REFERENCE
        and old["config_digest"] == ROLLBACK_CONFIG
        and old["revision"] == ROLLBACK_REVISION,
        "CI04 rollback artifact not approved",
    )
    require(
        all(
            re.fullmatch(r"sha256:[a-f0-9]{64}", old[key])
            for key in ("daemon_id", "config_digest")
        )
        and re.fullmatch(r"[a-f0-9]{40}", old["revision"])
        and old["platform"] == "linux/amd64",
        "CI04 rollback identity missing",
    )
    prefix = "delivery_photos/commercial-live/"
    expected_paths = {
        prefix + name
        for name in ("public.dat", "nested/private.dat", "delivery_photos/proof.dat")
    }
    for row in proof["volume"]:
        case = row["case"]
        compatible = expected_volumes[case]
        require(
            type(row["runtime_compatible"]) is bool
            and row["test"] == "PASS"
            and row["sha256_unchanged"] is True
            and row["metadata_unchanged"] is True,
            "CI04 media invariant failed",
        )
        require(
            row["deployment_gate"]
            == ("PASS" if compatible else "OWNER_OWNERSHIP_PLAN_REQUIRED"),
            "CI04 Owner volume gate omitted",
        )
        expected_reads = {
            name: case == "uid10001" or (case == "root-shared" and name == "public.dat")
            for name in (
                "public.dat",
                "nested/private.dat",
                "delivery_photos/proof.dat",
            )
        }
        require(
            row["read_compatibility"] == expected_reads,
            "CI04 private read evidence missing",
        )
        count = 0 if case == "fresh" else 3
        require(
            row["preserved_file_count"] == count, "CI04 legacy file count incomplete"
        )
        require(
            (
                row["old_image_cap_drop_all_readable"] is None
                if case == "fresh"
                else row["old_image_cap_drop_all_readable"]
                is (case in {"root-legacy", "root-shared"})
            ),
            "CI04 rollback read not performed",
        )
        snapshots = proof["synthetic_media"][case]
        before = snapshots["before"]
        after = snapshots["after"]
        require(
            set(before["files"]) == (set() if case == "fresh" else expected_paths)
            and after["files"] == before["files"],
            "CI04 preserved file inventory differs",
        )
        owner = 10001 if case == "uid10001" else 20002 if case == "insufficient" else 0
        for name, item in before["files"].items():
            short = name.removeprefix(prefix)
            require(
                item
                == {
                    "sha256": sha256(("ci04-" + short).encode()).hexdigest(),
                    "uid": owner,
                    "gid": owner,
                    "mode": "0o644" if short == "public.dat" else "0o600",
                },
                "CI04 seed metadata differs",
            )
        directory_owner = 10001 if case == "fresh" else owner
        expected_directories = {
            "delivery_photos": {"uid": 0, "gid": 0, "mode": "0o755"},
            prefix.rstrip("/"): {
                "uid": directory_owner,
                "gid": directory_owner,
                "mode": "0o755" if case == "root-shared" else "0o750",
            },
        }
        if case != "fresh":
            for name in ("nested", "delivery_photos"):
                expected_directories[prefix + name] = {
                    "uid": owner,
                    "gid": owner,
                    "mode": "0o755" if case == "root-shared" else "0o750",
                }
        require(
            before["directories"] == expected_directories,
            "CI04 directory inventory incomplete",
        )
        require(
            all(
                after["directories"].get(name) == value
                for name, value in before["directories"].items()
            ),
            "CI04 retained directory metadata differs",
        )
        added = sorted(set(after["directories"]) - set(before["directories"]))
        require(
            row["new_directories"] == added
            and added == ([prefix + "delivery_photos"] if case == "fresh" else []),
            "CI04 unexpected new directory",
        )
        if case == "fresh":
            require(
                after["directories"][prefix + "delivery_photos"]
                == {"uid": 10001, "gid": 10001, "mode": "0o755"},
                "CI04 created directory permissions differ",
            )


def verify_pair(
    directory, revision, *, post=False, registries=None, transferred=False, sealed=True
):
    directory = Path(directory)
    context = run_context()
    require(revision == context["revision"], "Workflow revision mismatch")
    observed = observe_pair(revision)
    bindings = load(directory / "w07-image-bindings.json")
    require(bindings["context"] == context, "Bindings came from another workflow run")
    producer = bindings["subjects"]
    if os.environ.get("GITHUB_REF_NAME") in {"codex/official-cod-release-candidate", "codex/commercial-ui-ux-test", "codex/business-qa"}:
        from w07_cod_contract import validate as validate_cod
        validate_cod(directory, producer, context)
    require(set(producer) == {"backend", "frontend"}, "Incomplete image pair")
    for component, actual in observed.items():
        if transferred:
            require(
                all(
                    actual[key] == value
                    for key, value in producer[component].items()
                    if key != "daemon_id"
                ),
                "Transferred image config differs from inspected producer",
            )
        else:
            require(
                actual == producer[component],
                "Bindings differ from daemon/export observation",
            )
    if sealed:
        validate_seal(directory, bindings)
    require(
        not post or registries and set(registries) == {"backend", "frontend"},
        "Post-pull evidence requires both registry digests",
    )
    require(
        not post
        or all(
            re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
            for digest in registries.values()
        ),
        "Invalid post-pull registry digest",
    )
    subjects = observed if post else producer
    phase = "post" if post else "pre"
    location = load(directory / f"scan-location-{phase}.json")["directory"]
    require(
        re.fullmatch(r"scan-" + phase + r"-[a-f0-9]{32}", location),
        "Invalid scan evidence location",
    )
    scan = directory / location
    receipt = validate_scanner_receipt(scan, subjects, phase, registries)
    request = load(directory / f"scan-request-{phase}.json")
    expected_request = {
        "context",
        "subjects",
        "phase",
        "registry",
        "scan_id",
        "started",
    }
    require(
        set(request) == expected_request
        and location == f"scan-{phase}-{request['scan_id']}"
        and all(receipt[key] == value for key, value in request.items()),
        "Scanner request was replaced or interrupted",
    )
    if load(scan / "npm-audit.json")["metadata"]["vulnerabilities"]["total"] != 0:
        raise ValueError("Unresolved npm dependency findings")
    dependencies = load(scan / "python-audit.json")["dependencies"]
    require(
        dependencies
        and all(
            isinstance(row.get("vulns"), list)
            and not row["vulns"]
            and not row.get("skip_reason")
            for row in dependencies
        ),
        "Incomplete or vulnerable Python dependency audit",
    )
    normalize = lambda name: re.sub(r"[-_.]+", "-", name).lower()
    observed_packages = {}
    for line in (scan / "backend-runtime.txt").read_text().splitlines():
        name, version = line.split("==")
        require(normalize(name) not in observed_packages, "Duplicate runtime package")
        observed_packages[normalize(name)] = version
    require(
        observed_packages
        == {normalize(row["name"]): row["version"] for row in dependencies}
        and len(dependencies) == len(observed_packages),
        "Python audit omitted runtime packages",
    )
    database = load(scan / "trivy-version.json")
    require(database["Version"] == "0.76.2", "Unexpected Trivy version")
    for component in ("backend", "frontend"):
        inventory = load(directory / f"{component}-content.json")
        validate_subject(inventory, subjects[component])
        require(
            re.fullmatch(r"[1-9][0-9]*(?::[1-9][0-9]*)?", subjects[component]["user"]),
            "Image default user is root or unverified",
        )
        require(
            subjects[component]["healthcheck"] is True,
            "Image healthcheck missing or disabled",
        )
        full = load(scan / f"{component}-full.json")
        image_scan(full, inventory, database)
        os_report = load(scan / f"{component}-os.json")
        require(
            any(
                row.get("Class") == "os-pkgs" and row.get("Packages")
                for row in os_report["Results"]
            ),
            "OS scanner returned no package coverage",
        )
        require(
            os_report["Metadata"]["ImageID"] == inventory["config_digest"]
            and os_report["Metadata"]["DiffIDs"] == inventory["diff_ids"],
            "OS evidence identity mismatch",
        )
        require(
            not any(row.get("Vulnerabilities") for row in os_report["Results"]),
            "OS vulnerabilities remain",
        )
        misconfiguration_scan(full, image=True)
        misconfiguration_scan(
            load(scan / f"{component}-dockerfile.json"),
            dockerfile=(
                "Dockerfile.commercial" if component == "backend" else "Dockerfile"
            ),
        )
        for report in (full, os_report, load(scan / f"{component}-dockerfile.json")):
            created = datetime.fromisoformat(report["CreatedAt"].replace("Z", "+00:00"))
            require(
                datetime.fromisoformat(receipt["started"])
                <= created
                <= datetime.fromisoformat(receipt["finished"]),
                "Stale scanner output",
            )
        sbom_matches(load(scan / f"{component}-sbom.json"), inventory)
        secret = load(scan / f"{component}-secrets.json")
        if secret != {
            "status": "PASS",
            "config_digest": inventory["config_digest"],
            "findings": 0,
        }:
            raise ValueError("Missing image secret scan")
    go = load(directory / "go-evidence.json")
    extracted = observe_caddy(observed["frontend"]["daemon_id"])
    require(
        all(go[key] == value for key, value in extracted.items()),
        "Go evidence belongs to another extracted binary",
    )
    require(
        go["context"] == context and go["subject"] == producer["frontend"],
        "Go evidence image/run mismatch",
    )
    require(
        go["binary_sha256"] == BINARY_HASH
        and go["source_commit"] == CADDY_COMMIT
        and go["toolchain"] == "go1.27.5",
        "Caddy binary provenance mismatch",
    )
    require(
        go["build_info_sha256"] == file_hash(directory / "caddy-build-info.txt"),
        "Caddy build info replaced",
    )
    require(
        go["modules"] == build_modules(directory / "caddy-build-info.txt"),
        "Caddy build module evidence mismatch",
    )
    require(
        go["go_mod_sha256"] == lock_hash("frontend/caddy/go.mod")
        and go["go_sum_sha256"] == lock_hash("frontend/caddy/go.sum"),
        "Go source lock mismatch",
    )
    require(
        go["db_metadata_sha256"] == file_hash(directory / "go-db-metadata.json")
        and go["db_archive_sha256"]
        == (directory / "go-db.sha256").read_text().split()[0]
        == file_hash(directory / "go-db.zip")
        and re.fullmatch("[a-f0-9]{64}", go["db_archive_sha256"]),
        "Go database evidence replaced",
    )
    with ZipFile(directory / "go-db.zip") as database_archive:
        require(
            json.loads(database_archive.read("index/db.json"))
            == load(directory / "go-db-metadata.json"),
            "Go database metadata differs from archive",
        )
    require(
        go["scanner_build_info_sha256"]
        == file_hash(directory / "govulncheck-build-info.txt"),
        "Go scanner build evidence replaced",
    )
    tool_info = (directory / "govulncheck-build-info.txt").read_text()
    require(
        "go1.27.5" in tool_info.splitlines()[0]
        and re.search(r"(?m)^\s*mod\s+golang.org/x/vuln\s+v1\.10\.0\s+h1:", tool_info),
        "Go scanner module build provenance mismatch",
    )
    from w07_go_database import validate as validate_go_upstream

    upstream_exception = validate_go_upstream(directory, go, context)
    for name in ("source", "binary"):
        if (directory / f"go-{name}.exit").read_text().strip() != "0":
            raise ValueError("Go vulnerability scan failed")
        require(
            file_hash(directory / f"go-{name}.jsonl") == go["reports"][name],
            "Go report belongs to another binary",
        )
        go_scan(
            directory / f"go-{name}.jsonl",
            name,
            go["modules"],
            load(directory / "go-db-metadata.json")["modified"],
            upstream_exception=upstream_exception,
        )
    runtime = load(directory / "runtime-contract.json")
    runtime_contract(runtime, producer, context)
    ci04_contract(load(directory / "ci04-health-volume.json"), producer, context)
    from w07_timezone_contract import validate as validate_timezone

    ci04 = load(directory / "ci04-health-volume.json")
    validate_timezone(
        load(directory / "timezone-compatibility.json"),
        producer["backend"],
        ci04["rollback_subject"],
        context,
    )
    p2 = load(directory / "p2-contract.json")
    if p2 != {
        "status": "PASS",
        "subject": producer["backend"],
        "context": context,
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
    }:
        raise ValueError("P2 compatibility contract incomplete")
    return {
        "status": "PASS",
        "revision": revision,
        "phase": "post-pull" if post else "pre-publish",
    }


if __name__ == "__main__":
    try:
        result = verify_pair(sys.argv[1], sys.argv[2], post="--post" in sys.argv[3:])
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        raise SystemExit(
            "W07 certification BLOCKED (" + type(error).__name__ + ")"
        ) from None
    print(json.dumps(result))
