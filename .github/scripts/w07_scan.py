"""Create a fresh, phase-specific set of scanner results and hash every output."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from w07_evidence import file_hash, observe_pair, require, run_context


def audit_command(args, destination, allowed=(0,)):
    with Path(destination).open("wb") as output:
        result = subprocess.run(
            args, stdout=output, stderr=subprocess.PIPE, timeout=300
        )
    Path(str(destination).replace(".json", ".exit")).write_text(str(result.returncode))
    require(result.returncode in allowed, "Dependency scanner failed")


def scan_pair(root, phase, registries=None):
    root = Path(root)
    require(phase in {"pre", "post"}, "Unknown scan phase")
    (root / f"scan-location-{phase}.json").unlink(missing_ok=True)
    context = run_context()
    subjects = observe_pair(context["revision"])
    scan_id = uuid4().hex
    directory = root / f"scan-{phase}-{scan_id}"
    directory.mkdir()
    request = {
        "context": context,
        "subjects": subjects,
        "phase": phase,
        "registry": registries or {},
        "scan_id": scan_id,
        "started": datetime.now(timezone.utc).isoformat(),
    }
    (root / f"scan-request-{phase}.json").write_text(json.dumps(request))
    audit_command(
        [
            "npm",
            "audit",
            "--json",
            "--audit-level=high",
            "--package-lock-only",
            "--prefix",
            "frontend",
        ],
        directory / "npm-audit.json",
        allowed=(0, 1),
    )
    inventory = directory / "backend-runtime.txt"
    code = (
        "from importlib.metadata import distributions; "
        'print("\\n".join(sorted("{}=={}".format(p.metadata["Name"],p.version) for p in distributions())))'
    )
    with inventory.open("wb") as output:
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--entrypoint",
                "python",
                subjects["backend"]["daemon_id"],
                "-c",
                code,
            ],
            stdout=output,
            check=True,
            timeout=60,
        )
    audit_command(
        [
            sys.executable,
            "-m",
            "pip_audit",
            "--strict",
            "--no-deps",
            "--disable-pip",
            "--format",
            "json",
            "-r",
            str(inventory),
        ],
        directory / "python-audit.json",
        allowed=(0, 1),
    )
    child = {**os.environ, "W07_FULL_SCAN": "1", "FLOWER_SCAN_IMAGE_SECRETS": "1"}
    child.pop("GHCR_TOKEN", None)
    subprocess.run(
        ["bash", ".github/scripts/rc_security_scan.sh", str(directory)],
        env=child,
        check=True,
        timeout=1500,
    )
    require(
        observe_pair(context["revision"]) == subjects,
        "Scanner images changed during scan",
    )
    expected = {
        "trivy-version.json",
        "npm-audit.json",
        "npm-audit.exit",
        "python-audit.json",
        "python-audit.exit",
        "backend-runtime.txt",
    }
    for component in subjects:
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
    receipt = {
        **request,
        "finished": datetime.now(timezone.utc).isoformat(),
        "files": {name: file_hash(directory / name) for name in expected},
    }
    (directory / "scan-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    # The pointer is published only after the entire scanner process completes.
    (root / f"scan-location-{phase}.json").write_text(
        json.dumps({"directory": directory.name})
    )
    return directory


if __name__ == "__main__":
    print(scan_pair(sys.argv[1], sys.argv[2]))
