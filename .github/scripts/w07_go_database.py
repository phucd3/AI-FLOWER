"""Fresh official downloads and a bounded, Owner-authorized upstream-age exception.

Go documents that index/db.json modified must not be compared to wall-clock time.
We retain the existing 48h rule by default; this release exception requires a new
HTTPS retrieval of the unchanged canonical database and expires at a fixed time.
The checksum below is locally observed integrity evidence, not an upstream signature.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
import stat
import sys
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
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
CANONICAL_POLICY = "W08-CANONICAL-SNAPSHOT-20261221"
CANONICAL_BRANCH = "codex/no-deploy-payos-closure"
CANONICAL_START = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
CANONICAL_END = datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)
CANONICAL_WORKFLOW = "phucd3/AI-FLOWER/.github/workflows/checkout-address-release-regression.yml@refs/heads/" + CANONICAL_BRANCH
INDEX_FILES = ("index/modules.json", "index/vulns.json")
MAX_INDEX_BYTES = 16 << 20


def canonical_requested():
    return os.environ.get("FLOWER_GO_CANONICAL_SNAPSHOT") == "1"


def canonical_admission(context):
    witness = {
        "event": os.environ.get("GITHUB_EVENT_NAME"),
        "actor": os.environ.get("GITHUB_ACTOR"),
        "triggering_actor": os.environ.get("FLOWER_TRIGGERING_ACTOR"),
        "workflow_ref": os.environ.get("GITHUB_WORKFLOW_REF"),
        "workflow_sha": os.environ.get("GITHUB_WORKFLOW_SHA"),
        "expected_sha": os.environ.get("FLOWER_CERTIFICATION_SHA"),
    }
    require(canonical_requested() and context["attempt"] == "1"
            and os.environ.get("FLOWER_FULL_CERTIFICATION") == "1"
            and os.environ.get("GITHUB_REF_NAME") == CANONICAL_BRANCH
            and witness == {"event": "workflow_dispatch", "actor": "phucd3", "triggering_actor": "phucd3",
                            "workflow_ref": CANONICAL_WORKFLOW, "workflow_sha": context["revision"],
                            "expected_sha": context["revision"]},
            "Canonical Go snapshot requires Owner full certification on the exact approved branch and SHA")
    return witness


def index_evidence(archive, official):
    require(archive.testzip() is None, "Canonical Go archive failed CRC validation")
    for name, raw in official.items():
        archived = archive.getinfo(name)
        require(archived.file_size <= MAX_INDEX_BYTES and json.loads(archive.read(archived)) == json.loads(raw),
                "Canonical Go archive index differs from live index")
    vulns = json.loads(official["index/vulns.json"])
    ids = set()
    require(isinstance(vulns, list) and vulns, "Canonical Go vulnerability index empty or malformed")
    for row in vulns:
        identifier = row["id"]
        require(re.fullmatch(r"GO-[0-9]{4}-[0-9]+", identifier) and identifier not in ids, "Invalid or duplicate Go advisory")
        ids.add(identifier)
        record = json.loads(archive.read("ID/" + identifier + ".json"))
        require(record["id"] == identifier and timestamp(record["modified"]) == timestamp(row["modified"]),
                "Canonical Go advisory does not match its index")
    modules = json.loads(official["index/modules.json"])
    require(isinstance(modules, list) and modules, "Canonical Go module index empty or malformed")
    for module in modules:
        require(all(vuln["id"] in ids for vuln in module["vulns"]), "Canonical Go module references a missing advisory")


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
    handlers = (ProxyHandler({}), NoRedirect()) if canonical_requested() else (NoRedirect(),)
    with build_opener(*handlers).open(request, timeout=120) as response:
        require(response.status == 200 and response.geturl() == url,
                "Canonical Go database HTTPS provenance mismatch")
        body = response.read(maximum + 1)
        require(0 < len(body) <= maximum, "Go database response exceeds bound")
        return body


def transport_policy(canonical):
    if canonical:
        return "direct-verified-https-no-proxy-no-redirect-no-cache-request"
    return "verified-https-no-redirect-no-cache-request"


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
    canonical = canonical_requested()
    context = run_context()
    admission = canonical_admission(context) if canonical else None
    if canonical:
        require(CANONICAL_START <= started <= CANONICAL_END, "Canonical Go snapshot window closed")
    indices_before = {name: fetch(BASE + name, MAX_INDEX_BYTES) for name in INDEX_FILES} if canonical else {}
    bodies = {"before": fetch(URLS["before"], 16384)}
    bodies["archive"] = fetch(URLS["archive"], 128 << 20)
    bodies["after"] = fetch(URLS["after"], 16384)
    indices_after = {name: fetch(BASE + name, MAX_INDEX_BYTES) for name in INDEX_FILES} if canonical else {}
    require(indices_before == indices_after, "Canonical Go index changed during retrieval; retry fresh")
    before, after = metadata(bodies["before"]), metadata(bodies["after"])
    require(before == after, "Canonical Go database changed during retrieval; retry fresh")
    (work / "db.zip").write_bytes(bodies["archive"])
    with ZipFile(work / "db.zip") as archive:
        safe_archive(archive)
        raw_metadata = archive.read("index/db.json")
        require(metadata(raw_metadata) == before,
                "Go archive differs from freshly retrieved canonical metadata")
        if canonical:
            index_evidence(archive, indices_before)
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
    extra_names = []
    for name in indices_before:
        for phase, observations in (("before", indices_before), ("after", indices_after)):
            file = f"go-db-{phase}-{PurePosixPath(name).name}"
            (directory / file).write_bytes(observations[name])
            extra_names.append(file)
    if canonical:
        require(CANONICAL_START <= started <= finished <= CANONICAL_END, "Canonical Go snapshot window closed")
    atomic_json(directory / "go-db-upstream.json", {
        "policy": CANONICAL_POLICY if canonical else POLICY, "context": context,
        "urls": URLS | {name: BASE + name for name in indices_before},
        **({"admission": admission} if canonical else {}),
        "branch": os.environ.get("GITHUB_REF_NAME", ""),
        "started": started.isoformat(), "finished": finished.isoformat(),
        "modified": before["modified"], "expires": (CANONICAL_END if canonical else DEADLINE).isoformat(),
        "transport": transport_policy(canonical),
        "files": {name: file_hash(directory / name) for name in
                  ("go-db.zip", "go-db-metadata.json", "go-db-upstream-before.json",
                   "go-db-upstream-after.json", *extra_names)},
    })


def validate(directory, record, context, now=None):
    """Validate receipt bytes and run binding; return whether age exemption applies."""
    directory = Path(directory)
    now = now or datetime.now(timezone.utc)
    receipt_path = directory / "go-db-upstream.json"
    if not receipt_path.exists():
        require("db_upstream_sha256" not in record and not canonical_requested(), "Missing Go upstream receipt")
        return False
    require(record.get("db_upstream_sha256") == file_hash(receipt_path),
            "Go upstream provenance receipt replaced")
    receipt = json.loads(receipt_path.read_text())
    canonical = canonical_requested()
    urls = URLS | ({name: BASE + name for name in INDEX_FILES} if canonical else {})
    if canonical:
        require(receipt.get("admission") == canonical_admission(context), "Go canonical workflow identity mismatch")
    require(receipt["context"] == context and receipt["policy"] == (CANONICAL_POLICY if canonical else POLICY)
            and receipt["branch"] == os.environ.get("GITHUB_REF_NAME", "")
            and receipt["urls"] == urls and receipt["expires"] == (CANONICAL_END if canonical else DEADLINE).isoformat()
            and receipt["transport"] == transport_policy(canonical),
            "Go upstream provenance or policy mismatch")
    started, finished = timestamp(receipt["started"]), timestamp(receipt["finished"])
    require(started <= finished <= now and (finished-started).total_seconds() <= 600
            and (now-finished).total_seconds() <= MAX_RECEIPT_AGE,
            "Go upstream download receipt is stale or from the future")
    names = {"go-db.zip", "go-db-metadata.json", "go-db-upstream-before.json",
             "go-db-upstream-after.json"}
    if canonical:
        names.update(f"go-db-{phase}-{PurePosixPath(name).name}" for phase in ("before", "after") for name in INDEX_FILES)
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
        if canonical:
            indices = {name: (directory / f"go-db-before-{PurePosixPath(name).name}").read_bytes() for name in INDEX_FILES}
            require(all((directory / f"go-db-after-{PurePosixPath(name).name}").read_bytes() == raw
                        for name, raw in indices.items()), "Canonical Go index drift")
            index_evidence(archive, indices)
    if canonical:
        require(CANONICAL_START <= started <= now <= CANONICAL_END, "Canonical Go snapshot window closed")
        return min(CANONICAL_END, finished + timedelta(seconds=MAX_RECEIPT_AGE))
    return (receipt["branch"] == RELEASE_BRANCH
            and START <= started <= now <= DEADLINE)


if __name__ == "__main__":
    download(sys.argv[1], sys.argv[2])
