"""Seal the certified pair for transfer between jobs of the same workflow run."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from w07_certification import verify_pair
from w07_evidence import run_context, observe_pair


def seal(directory):
    directory = Path(directory)
    revision = os.environ["GITHUB_SHA"]
    verify_pair(directory, revision, sealed=False)
    subjects = observe_pair(revision)
    artifacts = {}
    for component, key in (("backend", "API"), ("frontend", "WEB")):
        image = os.environ[f"COMMERCIAL_TEST_{key}_IMAGE"]
        archive = directory / (component + ".tar")
        transfer = f"ai-flower-w07-certified:{component}-{revision}"
        subprocess.run(["docker", "tag", image, transfer], check=True, timeout=30)
        subprocess.run(
            ["docker", "save", "-o", str(archive), transfer], check=True, timeout=180
        )
        with archive.open("rb") as source:
            checksum = hashlib.file_digest(source, "sha256").hexdigest()
        artifacts[component] = {
            "id": image,
            "transfer_tag": transfer,
            "archive_sha256": checksum,
        }
    (directory / "w07-artifacts.json").write_text(
        json.dumps(
            {"context": run_context(), "subjects": subjects, "artifacts": artifacts},
            indent=2,
        )
        + "\n"
    )
    verify_pair(directory, revision)


if __name__ == "__main__":
    seal(sys.argv[1])
