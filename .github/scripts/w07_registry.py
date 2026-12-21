"""Publish a W07 pair only after certification, then certify anonymous pulls."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from business_pg_closure import full_certification
from demo_public_registry import fetch_manifest, inspect, loaded_config_digest, get
from demo_public_image_audit import audit
from w07_certification import verify_manifest, verify_pair
from w07_evidence import require, run_context, validate_seal, atomic_json
from w07_go_database import canonical_requested, validate as validate_go_upstream
from w07_scan import scan_pair


PUSH_TIMEOUT_SECONDS = 300
PUSH_DEADLINE_MARGIN_SECONDS = 30


def canonical_publication_window(evidence, required_seconds=0):
    if canonical_requested():
        record = json.loads((evidence / "go-evidence.json").read_text())
        deadline = validate_go_upstream(evidence, record, run_context())
        require(
            datetime.now(timezone.utc) + timedelta(seconds=required_seconds) < deadline,
            "Canonical Go snapshot window too short for registry operation",
        )


def verify_anonymous_blobs(repository, manifest):
    response, _ = get(
        "https://ghcr.io/token?"
        + urlencode({"service": "ghcr.io", "scope": f"repository:{repository}:pull"}),
        {},
    )
    token = json.loads(response)["token"]
    for descriptor in (manifest["config"], *manifest["layers"]):
        request = Request(
            f"https://ghcr.io/v2/{repository}/blobs/{descriptor['digest']}",
            headers={"Authorization": "Bearer " + token},
        )
        checksum = hashlib.sha256()
        size = 0
        with urlopen(request, timeout=120) as stream:
            for block in iter(lambda: stream.read(1 << 20), b""):
                checksum.update(block)
                size += len(block)
                if size > descriptor["size"]:
                    raise ValueError("Oversized anonymous OCI blob")
        if (
            size != descriptor["size"]
            or "sha256:" + checksum.hexdigest() != descriptor["digest"]
        ):
            raise ValueError("Anonymous OCI blob digest mismatch")


def require_publication_scope():
    full = full_certification()
    if not full and os.environ.get("GITHUB_REF_NAME") not in {"codex/w07-security-hotfix", "codex/w07-official-commerce-test", "codex/w08-urgent-final-test", "codex/official-cod-release-candidate", "codex/business-qa"}:
        raise ValueError("Hotfix registry branch required")
    if (
        os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
        or os.environ.get("W07_PUBLISH_APPROVED") != "true"
        or os.environ.get("GITHUB_ACTOR") != "phucd3"
        or os.environ.get("FLOWER_TRIGGERING_ACTOR", os.environ.get("GITHUB_ACTOR")) != "phucd3"
        or os.environ.get("GITHUB_REPOSITORY") != "phucd3/AI-FLOWER"
    ):
        raise ValueError("Owner-authorized manual publication required")


def run():
    evidence = Path(os.environ["RUNNER_TEMP"]) / "demo-public-images"
    revision = os.environ["GITHUB_SHA"]
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("Invalid application revision")
    require_publication_scope()
    (evidence / "w07-registry-certification.json").unlink(missing_ok=True)
    bindings = json.loads((evidence / "w07-image-bindings.json").read_text())
    artifacts = validate_seal(evidence, bindings)["artifacts"]
    credential = os.environ.pop("GHCR_TOKEN")
    actor = os.environ["GITHUB_ACTOR"]
    token = f"{actor}:{credential}"
    repositories = {
        component: "phucd3/ai-flower-demo-" + component
        for component in ("backend", "frontend")
    }
    tag_prefixes = {
        "codex/business-qa": "functional-sha-",
        "codex/official-cod-release-candidate": "cod-sha-",
        "codex/w08-urgent-final-test": "w08-sha-",
    }
    prefix = "w08-sha-" if full_certification() else tag_prefixes.get(os.environ["GITHUB_REF_NAME"], "w07-sha-")
    tag = prefix + revision
    loaded_ids = {}
    # Validate both archives before the first externally visible mutation.
    for component in repositories:
        archive = evidence / (component + ".tar")
        with archive.open("rb") as source:
            if (
                hashlib.file_digest(source, "sha256").hexdigest()
                != artifacts[component]["archive_sha256"]
            ):
                raise ValueError("Artifact archive checksum mismatch")
        if audit(archive, component, revision) != json.loads(
            (evidence / f"{component}-content.json").read_text()
        ):
            raise ValueError("Artifact audit mismatch")
        subprocess.run(
            ["docker", "load", "-i", str(archive)],
            check=True,
            stdout=subprocess.DEVNULL,
            timeout=180,
        )
        transfer = f"ai-flower-w07-certified:{component}-{revision}"
        if artifacts[component]["transfer_tag"] != transfer:
            raise ValueError("Unexpected archive transfer tag")
        local = inspect(transfer)
        inventory = json.loads((evidence / f"{component}-content.json").read_text())
        if (
            local["Config"]["Labels"]["org.opencontainers.image.revision"] != revision
            or loaded_config_digest(transfer) != inventory["config_digest"]
            or local["RootFS"]["Layers"] != inventory["diff_ids"]
        ):
            raise ValueError("Loaded image revision mismatch")
        loaded_ids[component] = local["Id"]
        os.environ[
            f"COMMERCIAL_TEST_{'API' if component=='backend' else 'WEB'}_IMAGE"
        ] = local["Id"]
    verify_pair(evidence, revision, transferred=True)
    existing = {}
    for component, repository in repositories.items():
        try:
            raw, _ = fetch_manifest(repository, tag, login=token)
        except HTTPError as error:
            status = error.code
            error.close()
            if status != 404:
                raise RuntimeError("Cannot establish registry tag absence") from None
        else:
            digest = "sha256:" + hashlib.sha256(raw).hexdigest()
            verify_manifest(
                raw,
                digest,
                json.loads((evidence / f"{component}-content.json").read_text()),
            )
            existing[component] = digest
    results = {}
    attempts = {}

    def attempted(component, digest=None):
        attempts[component] = {
            "status": "DIGEST_OBSERVED" if digest else "PUSH_ATTEMPTED"
        }
        if digest:
            require(
                re.fullmatch(r"sha256:[a-f0-9]{64}", digest), "Invalid observed digest"
            )
            attempts[component]["manifest_digest"] = digest
        atomic_json(
            evidence / "w07-registry-attempt.json",
            {
                "status": "NOT_CERTIFIED",
                "context": run_context(),
                "images": attempts,
            },
        )

    with tempfile.TemporaryDirectory(prefix="w07-docker-") as config:
        authenticated = {**os.environ, "DOCKER_CONFIG": config}
        subprocess.run(
            ["docker", "login", "ghcr.io", "-u", actor, "--password-stdin"],
            input=credential.encode(),
            env=authenticated,
            check=True,
            capture_output=True,
            timeout=60,
        )
        for component, repository in repositories.items():
            reference = "ghcr.io/" + repository + ":" + tag
            if component not in existing:
                subprocess.run(
                    ["docker", "tag", loaded_ids[component], reference],
                    check=True,
                    timeout=30,
                )
                canonical_publication_window(evidence, PUSH_TIMEOUT_SECONDS + PUSH_DEADLINE_MARGIN_SECONDS)
                attempted(component)
                # Capture output privately. Never store registry auth output in artifacts.
                pushed = subprocess.check_output(
                    ["docker", "push", reference],
                    env=authenticated,
                    stderr=subprocess.PIPE,
                    timeout=PUSH_TIMEOUT_SECONDS,
                ).decode()
                matches = re.findall(r"digest: (sha256:[a-f0-9]{64})\b", pushed)
                if len(matches) != 1:
                    raise ValueError("Registry did not confirm an immutable digest")
                digest = matches[0]
            else:
                digest = existing[component]
            attempted(component, digest)
            raw, headers = fetch_manifest(repository, digest)
            if headers.get("Docker-Content-Digest") != digest:
                raise ValueError("Anonymous registry digest mismatch")
            inventory = json.loads((evidence / f"{component}-content.json").read_text())
            manifest = verify_manifest(raw, digest, inventory)
            verify_anonymous_blobs(repository, manifest)
            immutable = "ghcr.io/" + repository + "@" + digest
            with tempfile.TemporaryDirectory(prefix="w07-anonymous-") as anonymous:
                subprocess.run(
                    ["docker", "pull", "--platform", "linux/amd64", immutable],
                    env={**os.environ, "DOCKER_CONFIG": anonymous},
                    check=True,
                    timeout=300,
                )
            pulled = inspect(immutable)
            if (
                pulled["Os"],
                pulled["Architecture"],
                loaded_config_digest(immutable),
                pulled["RootFS"]["Layers"],
            ) != ("linux", "amd64", inventory["config_digest"], inventory["diff_ids"]):
                raise ValueError("Anonymous pull identity mismatch")
            os.environ[
                f"COMMERCIAL_TEST_{'API' if component=='backend' else 'WEB'}_IMAGE"
            ] = pulled["Id"]
            results[component] = {
                "reference": immutable,
                "config_digest": inventory["config_digest"],
                "diff_ids": inventory["diff_ids"],
                "anonymous_pull": True,
                "manifest_digest": digest,
                "compressed_layers": manifest["layers"],
                "config_descriptor": manifest["config"],
                "anonymous_blobs": True,
            }
        registries = {
            component: row["manifest_digest"] for component, row in results.items()
        }
        scan_pair(evidence, "post", registries)
        verify_pair(
            evidence, revision, post=True, registries=registries, transferred=True
        )
        # Detect a concurrent tag replacement after upload, pull and scanning.
        for component, repository in repositories.items():
            raw, headers = fetch_manifest(repository, tag)
            digest = results[component]["manifest_digest"]
            require(
                headers.get("Docker-Content-Digest") == digest
                and "sha256:" + hashlib.sha256(raw).hexdigest() == digest,
                "Registry tag changed during certification",
            )
    canonical_publication_window(evidence)
    (evidence / "w07-registry-certification.json").write_text(
        json.dumps(
            {
                "status": "PASS",
                "context": run_context(),
                "revision": revision,
                "images": results,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        raise SystemExit(
            "W07 registry certification BLOCKED (" + type(error).__name__ + ")"
        ) from None
