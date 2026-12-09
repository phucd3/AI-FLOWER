"""Bind Caddy reports to the inspected image, binary, build info and source locks."""

import json
import os
from pathlib import Path
import sys

from w07_evidence import export_identity, file_hash, run_context

CADDY = "github.com/caddyserver/caddy/v2"
BINARY_HASH = "015642816cacc8e0494941d9174a2538c1952f2eba1b7a934231df0432c45747"
CADDY_COMMIT = "23ef0d17ecbf79da414e48e2918886d4d1356d34"


def lock_hash(path):
    import hashlib

    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def build_modules(path):
    text = Path(path).read_text()
    if text.splitlines()[0].split()[-1] != "go1.27.5":
        raise ValueError("Unexpected Caddy Go toolchain")
    modules = {CADDY: "(devel)", "stdlib": "go1.27.5"}
    sums = set(Path("frontend/caddy/go.sum").read_text().splitlines())
    root = None
    for line in text.splitlines()[1:]:
        parts = line.split()
        if parts and parts[0] == "path":
            root = parts[1]
        if parts and parts[0] == "dep":
            if len(parts) != 4 or not parts[3].startswith("h1:") or parts[1] in modules:
                raise ValueError("Incomplete or replaced Caddy dependency")
            if " ".join(parts[1:]) not in sums:
                raise ValueError(
                    "Compiled dependency checksum differs from source lock"
                )
            modules[parts[1]] = parts[2]
    if root != CADDY + "/cmd/caddy" or len(modules) < 3:
        raise ValueError("Caddy build info is incomplete")
    # Every linked module must be present at the exact version in the pinned source graph.
    lock = Path("frontend/caddy/go.mod").read_text().splitlines()
    required = {}
    for line in lock:
        parts = line.split()
        if len(parts) >= 2 and parts[1].startswith("v"):
            required[parts[0]] = parts[1]
    if any(
        required.get(name) != version
        for name, version in modules.items()
        if name not in {CADDY, "stdlib"}
    ):
        raise ValueError("Compiled module differs from source graph")
    return modules


def record(directory, binary):
    directory = Path(directory)
    if file_hash(binary) != BINARY_HASH:
        raise ValueError("Caddy binary checksum mismatch")
    result = {
        "context": run_context(),
        "subject": export_identity(
            os.environ["COMMERCIAL_TEST_WEB_IMAGE"], os.environ["GITHUB_SHA"]
        ),
        "binary_sha256": file_hash(binary),
        "build_info_sha256": file_hash(directory / "caddy-build-info.txt"),
        "source_commit": CADDY_COMMIT,
        "toolchain": "go1.27.5",
        "modules": build_modules(directory / "caddy-build-info.txt"),
        "go_mod_sha256": lock_hash("frontend/caddy/go.mod"),
        "go_sum_sha256": lock_hash("frontend/caddy/go.sum"),
        "reports": {
            mode: file_hash(directory / f"go-{mode}.jsonl")
            for mode in ("source", "binary")
        },
        "scanner_build_info_sha256": file_hash(
            directory / "govulncheck-build-info.txt"
        ),
        "db_metadata_sha256": file_hash(directory / "go-db-metadata.json"),
        "db_archive_sha256": (directory / "go-db.sha256").read_text().split()[0],
        "db_upstream_sha256": file_hash(directory / "go-db-upstream.json"),
    }
    (directory / "go-evidence.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    record(sys.argv[1], sys.argv[2])
