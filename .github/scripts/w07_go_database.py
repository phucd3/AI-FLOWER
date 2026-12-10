"""Fresh official downloads and a bounded, Owner-authorized upstream-age exception.

Go documents that index/db.json modified must not be compared to wall-clock time.
We retain the existing 48h rule by default; this release exception requires a new
HTTPS retrieval of the unchanged canonical database and expires at a fixed time.
The checksum below is locally observed integrity evidence, not an upstream signature.
"""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import sys
from urllib.request import Request, build_opener, HTTPRedirectHandler
from zipfile import ZipFile

from w07_evidence import atomic_json, file_hash, require, run_context

BASE = "https://vuln.go.dev/"
URLS = {"archive": BASE + "vulndb.zip", "before": BASE + "index/db.json",
        "after": BASE + "index/db.json"}
POLICY = "OWNER-COMMERCE-20261210-REVIEWED-UPSTREAM-4H"
RELEASE_BRANCH = "codex/official-cod-release-candidate"
START = datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc)
DEADLINE = datetime(2026, 12, 10, 5, 59, 59, tzinfo=timezone.utc)
MAX_RECEIPT_AGE = 4 * 60 * 60


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(parsed.tzinfo is not None and parsed.utcoffset().total_seconds() == 0,
            "Go database timestamp must be UTC")
    return parsed


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        raise ValueError("Canonical Go database unexpectedly redirected")


def fetch(url, maximum):
    request = Request(url, headers={"Cache-Control": "no-cache", "Pragma": "no-cache"})
    with build_opener(NoRedirect()).open(request, timeout=120) as response:
        require(response.status == 200 and response.geturl() == url,
                "Canonical Go database HTTPS provenance mismatch")
        body = response.read(maximum + 1)
        require(0 < len(body) <= maximum, "Go database response exceeds bound")
        return body


def metadata(raw):
    value = json.loads(raw)
    require(isinstance(value, dict) and set(value) == {"modified"},
            "Unexpected canonical Go metadata")
    timestamp(value["modified"])
    return value


def safe_archive(archive):
    names = set()
    total = 0
    for item in archive.infolist():
        path = PurePosixPath(item.filename)
        require(not path.is_absolute() and ".." not in path.parts
                and "\\" not in item.filename and item.filename not in names
                and not stat.S_ISLNK(item.external_attr >> 16),
                "Unsafe vulnerability database path")
        names.add(item.filename)
        total += item.file_size
        require(item.file_size <= 4 << 20 and total <= 256 << 20,
                "Expanded Go database exceeds bound")
    require("index/db.json" in names, "Go archive metadata missing")


def download(directory, work):
    directory, work = Path(directory), Path(work)
    require(not any((directory / name).exists() for name in
                    ("go-db-upstream.json", "go-db.zip", "go-db-metadata.json")),
            "Go database evidence must be new")
    started = datetime.now(timezone.utc)
    bodies = {"before": fetch(URLS["before"], 16384)}
    bodies["archive"] = fetch(URLS["archive"], 128 << 20)
    bodies["after"] = fetch(URLS["after"], 16384)
    before, after = metadata(bodies["before"]), metadata(bodies["after"])
    require(before == after, "Canonical Go database changed during retrieval; retry fresh")
    (work / "db.zip").write_bytes(bodies["archive"])
    with ZipFile(work / "db.zip") as archive:
        safe_archive(archive)
        raw_metadata = archive.read("index/db.json")
        require(metadata(raw_metadata) == before,
                "Go archive differs from freshly retrieved canonical metadata")
        archive.extractall(work / "db")
    finished = datetime.now(timezone.utc)
    require(timestamp(before["modified"]) <= finished,
            "Canonical Go database metadata is from the future")
    for name, raw in (("go-db-upstream-before.json", bodies["before"]),
                      ("go-db-upstream-after.json", bodies["after"]),
                      ("go-db.zip", bodies["archive"]),
                      ("go-db-metadata.json", raw_metadata)):
        (directory / name).write_bytes(raw)
    digest = hashlib.sha256(bodies["archive"]).hexdigest()
    (directory / "go-db.sha256").write_text(digest + "  go-db.zip\n")
    atomic_json(directory / "go-db-upstream.json", {
        "policy": POLICY, "context": run_context(), "urls": URLS,
        "branch": os.environ.get("GITHUB_REF_NAME", ""),
        "started": started.isoformat(), "finished": finished.isoformat(),
        "modified": before["modified"], "expires": DEADLINE.isoformat(),
        "transport": "verified-https-no-redirect-no-cache-request",
        "files": {name: file_hash(directory / name) for name in
                  ("go-db.zip", "go-db-metadata.json", "go-db-upstream-before.json",
                   "go-db-upstream-after.json")},
    })


def validate(directory, record, context, now=None):
    """Validate receipt bytes and run binding; return whether age exemption applies."""
    directory = Path(directory)
    now = now or datetime.now(timezone.utc)
    receipt_path = directory / "go-db-upstream.json"
    if not receipt_path.exists():
        require("db_upstream_sha256" not in record, "Missing Go upstream receipt")
        return False
    require(record.get("db_upstream_sha256") == file_hash(receipt_path),
            "Go upstream provenance receipt replaced")
    receipt = json.loads(receipt_path.read_text())
    require(receipt["context"] == context and receipt["policy"] == POLICY
            and receipt["branch"] == os.environ.get("GITHUB_REF_NAME", "")
            and receipt["urls"] == URLS and receipt["expires"] == DEADLINE.isoformat()
            and receipt["transport"] == "verified-https-no-redirect-no-cache-request",
            "Go upstream provenance or policy mismatch")
    started, finished = timestamp(receipt["started"]), timestamp(receipt["finished"])
    require(started <= finished <= now and (finished-started).total_seconds() <= 600
            and (now-finished).total_seconds() <= MAX_RECEIPT_AGE,
            "Go upstream download receipt is stale or from the future")
    names = {"go-db.zip", "go-db-metadata.json", "go-db-upstream-before.json",
             "go-db-upstream-after.json"}
    require(set(receipt["files"]) == names and all(
        receipt["files"][name] == file_hash(directory / name) for name in names),
        "Go upstream bytes replaced")
    expected = metadata((directory / "go-db-metadata.json").read_bytes())
    require(all(metadata((directory / name).read_bytes()) == expected for name in
                ("go-db-upstream-before.json", "go-db-upstream-after.json"))
            and expected["modified"] == receipt["modified"],
            "Go upstream changed or does not match the scanned database")
    require(timestamp(expected["modified"]) <= finished,
            "Go database metadata is from the future")
    with ZipFile(directory / "go-db.zip") as archive:
        safe_archive(archive)
        require(metadata(archive.read("index/db.json")) == expected,
                "Go archive metadata differs from upstream")
    return (receipt["branch"] == RELEASE_BRANCH
            and START <= started <= now <= DEADLINE)


if __name__ == "__main__":
    download(sys.argv[1], sys.argv[2])
