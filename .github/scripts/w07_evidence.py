"""Observe the Docker daemon and exported OCI config independently of reports."""

from datetime import datetime, timezone
import hashlib
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run_context():
    result = {
        key: os.environ[name]
        for key, name in (
            ("revision", "GITHUB_SHA"),
            ("run_id", "GITHUB_RUN_ID"),
            ("attempt", "GITHUB_RUN_ATTEMPT"),
            ("repository", "GITHUB_REPOSITORY"),
        )
    }
    require(re.fullmatch("[a-f0-9]{40}", result["revision"]), "Full revision required")
    require(
        result["run_id"].isdigit()
        and result["attempt"].isdigit()
        and int(result["attempt"]) > 0,
        "Workflow run and attempt required",
    )
    require(result["repository"] == "phucd3/AI-FLOWER", "Unexpected repository")
    return result


def file_hash(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def atomic_json(path, value):
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=path.name + ".",
            delete=False,
        ) as output:
            temporary = Path(output.name)
            json.dump(value, output, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def export_identity(image, revision, *, destination=None):
    require(
        re.fullmatch(r"sha256:[a-f0-9]{64}", image),
        "Immutable daemon identity required",
    )
    metadata = json.loads(
        subprocess.check_output(["docker", "image", "inspect", image], timeout=30)
    )[0]
    require(metadata["Id"] == image, "Daemon resolved a different image")
    with tempfile.TemporaryDirectory(prefix="w07-observe-") as directory:
        archive = Path(destination) if destination else Path(directory) / "image.tar"
        require(not archive.exists(), "Export path must be fresh")
        require(
            shutil.disk_usage(archive.parent).free
            > max(metadata["Size"] * 3, 512 << 20),
            "Insufficient disk for bounded image export",
        )
        subprocess.run(
            ["docker", "save", "-o", str(archive), image], check=True, timeout=180
        )
        require(
            archive.stat().st_size <= 4 << 30,
            "Image archive exceeds certification bound",
        )
        with tarfile.open(archive) as saved:
            entries = json.load(saved.extractfile("manifest.json"))
            require(len(entries) == 1, "Single-platform archive required")
            config_file = saved.extractfile(entries[0]["Config"])
            raw = config_file.read((4 << 20) + 1)
            require(len(raw) <= 4 << 20, "Oversized OCI config")
            config = json.loads(raw)
        require(
            config["rootfs"]["diff_ids"] == metadata["RootFS"]["Layers"],
            "Inspect/export layer mismatch",
        )
        require(
            (
                metadata["Os"],
                metadata["Architecture"],
                config["os"],
                config["architecture"],
            )
            == ("linux", "amd64", "linux", "amd64"),
            "Unsupported image platform",
        )
        require(
            config["config"]["Labels"].get("org.opencontainers.image.revision")
            == revision,
            "Exported image revision mismatch",
        )
        require(
            metadata["Config"]["Labels"].get("org.opencontainers.image.revision")
            == revision,
            "Daemon image revision mismatch",
        )
        return {
            "daemon_id": image,
            "config_digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
            "diff_ids": config["rootfs"]["diff_ids"],
            "revision": revision,
            "platform": "linux/amd64",
            "user": config["config"].get("User", ""),
            "healthcheck": config["config"]
            .get("Healthcheck", {})
            .get("Test", ["NONE"])[0]
            in {"CMD", "CMD-SHELL"},
        }


def observe_pair(revision):
    return {
        component: export_identity(os.environ[f"COMMERCIAL_TEST_{key}_IMAGE"], revision)
        for component, key in (("backend", "API"), ("frontend", "WEB"))
    }


def observe_caddy(image):
    """Extract from the selected runtime without starting its process."""
    with tempfile.TemporaryDirectory(prefix="w07-caddy-") as directory:
        container = (
            subprocess.check_output(
                ["docker", "create", "--network", "none", image], timeout=30
            )
            .decode()
            .strip()
        )
        try:
            for name, source in (
                ("caddy", "/usr/bin/caddy"),
                ("build-info.txt", "/usr/share/doc/caddy/build-info.txt"),
            ):
                destination = Path(directory) / name
                subprocess.run(
                    ["docker", "cp", container + ":" + source, str(destination)],
                    check=True,
                    capture_output=True,
                    timeout=60,
                )
                require(
                    destination.is_file()
                    and not destination.is_symlink()
                    and 0 < destination.stat().st_size <= 128 << 20,
                    "Invalid Caddy evidence file",
                )
            return {
                "binary_sha256": file_hash(Path(directory) / "caddy"),
                "build_info_sha256": file_hash(Path(directory) / "build-info.txt"),
            }
        finally:
            subprocess.run(
                ["docker", "rm", container], check=True, capture_output=True, timeout=30
            )


def validate_subject(inventory, subject):
    require(inventory["status"] == "PASS", "Unsuccessful layer audit")
    for key in ("config_digest", "diff_ids", "revision", "platform"):
        require(inventory[key] == subject[key], f"Image inventory {key} mismatch")
    require(
        inventory["layers"] == len(subject["diff_ids"]),
        "Image inventory layer count mismatch",
    )


def validate_seal(directory, bindings):
    directory = Path(directory)
    envelope = json.loads((directory / "w07-artifacts.json").read_text())
    require(
        envelope["context"] == run_context(), "Archive came from another workflow run"
    )
    require(
        envelope["subjects"] == bindings["subjects"],
        "Sealed producer identity mismatch",
    )
    for component, subject in bindings["subjects"].items():
        entry = envelope["artifacts"][component]
        require(
            entry["transfer_tag"]
            == f"ai-flower-w07-certified:{component}-{run_context()['revision']}",
            "Unexpected sealed transfer tag",
        )
        archive = directory / (component + ".tar")
        require(
            archive.stat().st_size <= 4 << 30
            and file_hash(archive) == entry["archive_sha256"],
            "Sealed archive checksum mismatch",
        )
        with tarfile.open(archive) as saved:
            (manifest,) = json.load(saved.extractfile("manifest.json"))
            raw = saved.extractfile(manifest["Config"]).read((4 << 20) + 1)
            require(len(raw) <= 4 << 20, "Oversized sealed image config")
            config = json.loads(raw)
            require(
                len(manifest["Layers"]) == len(subject["diff_ids"]),
                "Seal layer count mismatch",
            )
            total = 0
            for name, expected in zip(manifest["Layers"], subject["diff_ids"]):
                stream = saved.extractfile(name)
                magic = stream.read(2)
                stream.seek(0)
                if magic == b"\x1f\x8b":
                    stream = gzip.GzipFile(fileobj=stream)
                checksum = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    total += len(chunk)
                    require(
                        total <= 8 << 30, "Expanded seal exceeds certification bound"
                    )
                    checksum.update(chunk)
                require(
                    "sha256:" + checksum.hexdigest() == expected,
                    "Sealed layer bytes differ from DiffIDs",
                )
        require(
            "sha256:" + hashlib.sha256(raw).hexdigest() == subject["config_digest"]
            and config["rootfs"]["diff_ids"] == subject["diff_ids"],
            "Seal config/layer mismatch",
        )
        require(
            config["config"]["Labels"]["org.opencontainers.image.revision"]
            == subject["revision"]
            and (config["os"], config["architecture"]) == ("linux", "amd64"),
            "Seal provenance mismatch",
        )
        require(entry["id"] == subject["daemon_id"], "Seal daemon identity mismatch")
    return envelope


def validate_scanner_receipt(directory, subjects, phase, registries=None):
    from w07_certification import load

    directory = Path(directory)
    receipt = load(directory / "scan-receipt.json")
    require(
        receipt["context"] == run_context(),
        "Scanner evidence from another workflow run",
    )
    require(
        receipt["subjects"] == subjects and receipt["phase"] == phase,
        "Scanner subject/phase mismatch",
    )
    require(
        receipt["registry"] == (registries or {}), "Post-pull registry binding mismatch"
    )
    started = datetime.fromisoformat(receipt["started"])
    finished = datetime.fromisoformat(receipt["finished"])
    now = datetime.now(timezone.utc)
    require(
        started <= finished <= now and (now - started).total_seconds() <= 14400,
        "Stale scanner receipt",
    )
    expected = {
        "trivy-version.json",
        "npm-audit.json",
        "npm-audit.exit",
        "python-audit.json",
        "python-audit.exit",
        "backend-runtime.txt",
    }
    for component in ("backend", "frontend"):
        for name in (
            "os.json",
            "os.exit",
            "full.json",
            "full.exit",
            "sbom.json",
            "sbom.exit",
            "secrets.json",
            "secrets.exit",
            "dockerfile.json",
            "dockerfile.exit",
        ):
            expected.add(f"{component}-{name}")
    require(set(receipt["files"]) == expected, "Incomplete scanner receipts")
    for name, digest in receipt["files"].items():
        require(
            file_hash(directory / name) == digest,
            "Scanner output replaced or incomplete",
        )
        if name.endswith(".exit"):
            require(
                (directory / name).read_text().strip() == "0", "Scanner exit failed"
            )
    return receipt
