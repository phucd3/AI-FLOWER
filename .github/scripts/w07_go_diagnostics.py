"""Bounded, allowlisted Go failure summaries. Never certification evidence."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat

MAX_REPORT = 16 << 20
MAX_RECORD = 1 << 20
MAX_RECORDS = 4096
MAX_IDS = 256
STDERR_CATEGORIES = {
    "NONE",
    "UNCLASSIFIED_STDERR",
    "MESSAGE_PERMISSION",
    "MESSAGE_READ_ONLY",
    "MESSAGE_DISK_SPACE",
    "MESSAGE_TOOLCHAIN",
    "MESSAGE_MEMORY",
}
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
HASH = re.compile(r"[a-f0-9]{64}")
ADVISORY = re.compile(r"GO-20[0-9]{2}-[0-9]{4,8}")
STAGES = {
    "initializing",
    "builder",
    "provisioning",
    "database",
    "extracting",
    "source",
    "binary",
    "recording",
    "finished",
}
CATEGORIES = {
    "NONE",
    "NOT_RUN",
    "IN_PROGRESS",
    "SCANNER_NONZERO",
    "DOCKER_INVOCATION",
    "DOCKER_ATTACH",
    "SIGNAL",
    "TIMEOUT",
    "INTERRUPTED",
    "CONTAINER_INCOMPLETE",
    "INSPECT_UNAVAILABLE",
    "CAPTURE_ERROR",
    "EVIDENCE_ERROR",
    "REPORT_INVALID",
    "UPSTREAM_FAILURE",
}


class EvidenceError(ValueError):
    def __init__(self, category):
        self.category = category
        super().__init__(category)


def bounded_bytes(path, limit):
    """Fixed-path reads: reject links, devices and changed/oversized files."""
    path = Path(path)
    try:
        before = path.lstat()
    except FileNotFoundError:
        raise EvidenceError("MISSING") from None
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise EvidenceError("UNSAFE_FILE")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise EvidenceError("CHANGED_FILE")
            if opened.st_size > limit:
                raise EvidenceError("OVERSIZED")
            raw = stream.read(limit + 1)
            after = os.fstat(stream.fileno())
            if len(raw) > limit:
                raise EvidenceError("OVERSIZED")
            if (opened.st_size, opened.st_mtime_ns) != (
                after.st_size,
                after.st_mtime_ns,
            ) or len(raw) != opened.st_size:
                raise EvidenceError("CHANGED_FILE")
    except OSError:
        raise EvidenceError("UNREADABLE") from None
    return raw


def pairs(items):
    value = {}
    for key, item in items:
        if key in value:
            raise EvidenceError("DUPLICATE_KEY")
        value[key] = item
    return value


def invalid_number(_value):
    raise EvidenceError("INVALID_NUMBER")


def stderr_category(raw):
    """Message indicators, not proof of OOM, timeout or an actual root cause."""
    if not raw:
        return "NONE"
    text = raw.decode("utf-8", errors="replace").lower()
    for marker, category in (
        ("permission denied", "MESSAGE_PERMISSION"),
        ("read-only file system", "MESSAGE_READ_ONLY"),
        ("no space left on device", "MESSAGE_DISK_SPACE"),
        ("requires go >=", "MESSAGE_TOOLCHAIN"),
        ("out of memory", "MESSAGE_MEMORY"),
    ):
        if marker in text:
            return category
    return "UNCLASSIFIED_STDERR"


def strict_json(raw):
    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid_number)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise EvidenceError("MALFORMED") from None


def utc(value):
    if not isinstance(value, str) or len(value) > 40:
        raise EvidenceError("INVALID_TIMESTAMP")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset().total_seconds() != 0:
            raise ValueError()
    except (ValueError, OverflowError):
        raise EvidenceError("INVALID_TIMESTAMP") from None
    return parsed.isoformat()


def parse_report(path, mode):
    """Parse concatenated pretty-printed JSON objects, not JSON-per-line."""
    result = {
        "validity": "UNKNOWN",
        "finding_count": None,
        "advisory_ids": [],
        "records": 0,
        "truncated": False,
        "osv_duplicate_records": 0,
    }
    try:
        raw = bounded_bytes(path, MAX_REPORT)
        result["bytes"] = len(raw)
        result["sha256"] = hashlib.sha256(raw).hexdigest()
        if not raw.strip():
            raise EvidenceError("EMPTY")
        text = raw.decode("utf-8")
        decoder = json.JSONDecoder(
            object_pairs_hook=pairs, parse_constant=invalid_number
        )
        position = 0
        counts = {}
        ids = set()
        osv_ids = {}
        finding_hashes = set()
        findings = 0
        while position < len(text):
            while position < len(text) and text[position].isspace():
                position += 1
            if position == len(text):
                break
            start = position
            try:
                event, position = decoder.raw_decode(text, position)
            except json.JSONDecodeError:
                # Malformed and truncated streams cannot always be distinguished.
                result["truncated"] = None
                raise EvidenceError("MALFORMED_OR_TRUNCATED") from None
            if len(text[start:position].encode("utf-8")) > MAX_RECORD:
                raise EvidenceError("OVERSIZED_RECORD")
            result["records"] += 1
            if result["records"] > MAX_RECORDS:
                raise EvidenceError("TOO_MANY_RECORDS")
            if not isinstance(event, dict) or len(event) != 1:
                raise EvidenceError("UNEXPECTED_RECORD")
            key, body = next(iter(event.items()))
            if key not in {
                "config",
                "SBOM",
                "progress",
                "osv",
                "finding",
            } or not isinstance(body, dict):
                raise EvidenceError("UNEXPECTED_RECORD")
            if result["records"] == 1 and key != "config":
                raise EvidenceError("MISSING_CONFIG")
            counts[key] = counts.get(key, 0) + 1
            if key in {"config", "SBOM"} and counts[key] != 1:
                raise EvidenceError("DUPLICATE_RECORD")
            if key == "config":
                if (
                    body.get("scanner_name"),
                    body.get("scanner_version"),
                    body.get("protocol_version"),
                    body.get("scan_mode"),
                    body.get("scan_level"),
                ) != ("govulncheck", "v1.10.0", "v1.0.0", mode, "symbol"):
                    raise EvidenceError("SCANNER_PROVENANCE")
                result["scanner_version"] = "v1.10.0"
                result["database_modified"] = utc(body.get("db_last_modified"))
                if body.get("go_version") not in {None, "go1.27.4"}:
                    raise EvidenceError("TOOLCHAIN_MISMATCH")
            elif key == "SBOM":
                modules = body.get("modules")
                if (
                    body.get("go_version") != "go1.27.4"
                    or not isinstance(modules, list)
                    or not 1 <= len(modules) <= MAX_RECORDS
                ):
                    raise EvidenceError("INVALID_INVENTORY")
                names = set()
                for module in modules:
                    if (
                        not isinstance(module, dict)
                        or not isinstance(module.get("path"), str)
                        or not 1 <= len(module["path"]) <= 256
                        or module["path"] in names
                    ):
                        raise EvidenceError("INVALID_INVENTORY")
                    names.add(module["path"])
                if (
                    "github.com/caddyserver/caddy/v2" not in names
                    or "stdlib" not in names
                ):
                    raise EvidenceError("INVALID_INVENTORY")
                result["toolchain"] = "go1.27.4"
                result["module_count"] = len(modules)
            elif key in {"osv", "finding"}:
                identifier = body.get("id" if key == "osv" else "osv")
                if not isinstance(identifier, str) or not ADVISORY.fullmatch(
                    identifier
                ):
                    raise EvidenceError("INVALID_ADVISORY")
                if key == "osv":
                    fingerprint = hashlib.sha256(
                        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
                    ).digest()
                    if identifier in osv_ids:
                        # Actual govulncheck v1.10 emits identical advisory bodies
                        # for several module queries. Count, do not treat as findings.
                        if osv_ids[identifier] != fingerprint:
                            raise EvidenceError("CONFLICTING_OSV_RECORD")
                        result["osv_duplicate_records"] += 1
                    osv_ids[identifier] = fingerprint
                else:
                    if not isinstance(body.get("trace"), list):
                        raise EvidenceError("INVALID_FINDING")
                    fingerprint = hashlib.sha256(
                        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
                    ).digest()
                    if fingerprint in finding_hashes:
                        raise EvidenceError("DUPLICATE_RECORD")
                    finding_hashes.add(fingerprint)
                    findings += 1
                    ids.add(identifier)
                    if len(ids) > MAX_IDS:
                        raise EvidenceError("TOO_MANY_ADVISORIES")
        if counts.get("config") != 1 or counts.get("SBOM") != 1:
            raise EvidenceError("INCOMPLETE_REPORT")
        result.update(
            validity="VALID",
            finding_count=findings,
            advisory_ids=sorted(ids),
            category="NONE",
            osv_unique_records=len(osv_ids),
        )
    except EvidenceError as error:
        result.update(validity="INVALID", category=error.category)
        if error.category in {
            "OVERSIZED",
            "OVERSIZED_RECORD",
            "TOO_MANY_RECORDS",
            "TOO_MANY_ADVISORIES",
        }:
            result["truncated"] = True
    except (UnicodeError, RecursionError, ValueError, TypeError, OverflowError):
        result.update(validity="INVALID", category="MALFORMED")
    return result


def valid_context(value, expected):
    return isinstance(value, dict) and value == expected


def subject(value):
    if not isinstance(value, dict):
        raise EvidenceError("IMAGE_IDENTITY_MISSING")
    result = {}
    for key in ("daemon_id", "config_digest"):
        item = value.get(key)
        if not isinstance(item, str) or not DIGEST.fullmatch(item):
            raise EvidenceError("IMAGE_IDENTITY_INVALID")
        result[key] = item
    layers = value.get("diff_ids")
    revision = value.get("revision")
    if (
        not isinstance(layers, list)
        or not 1 <= len(layers) <= 256
        or any(not isinstance(x, str) or not DIGEST.fullmatch(x) for x in layers)
    ):
        raise EvidenceError("IMAGE_IDENTITY_INVALID")
    if (
        not isinstance(revision, str)
        or not re.fullmatch(r"[a-f0-9]{40}", revision)
        or value.get("platform") != "linux/amd64"
    ):
        raise EvidenceError("IMAGE_IDENTITY_INVALID")
    return {
        **result,
        "diff_ids": layers,
        "revision": revision,
        "platform": "linux/amd64",
    }


def numeric(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise EvidenceError("INVALID_FIELD")
    return value


def summarize_go(root, expected):
    """Never export raw exception strings, inspect objects, stderr or traces."""
    root = Path(root)
    value = {
        "status": "DIAGNOSTIC_ONLY",
        "context_match": False,
        "image_match": False,
        "missing_evidence": [],
        "stages": {},
    }
    try:
        raw = strict_json(bounded_bytes(root / "go-diagnostic-state.json", 65536))
        if not isinstance(raw, dict) or not valid_context(raw.get("context"), expected):
            raise EvidenceError("CONTEXT_MISMATCH")
        value["context_match"] = True
        bindings = strict_json(bounded_bytes(root / "w07-image-bindings.json", 262144))
        if not isinstance(bindings, dict) or not valid_context(
            bindings.get("context"), expected
        ):
            raise EvidenceError("CONTEXT_MISMATCH")
        image = subject(raw.get("frontend"))
        if (
            image != subject(bindings.get("subjects", {}).get("frontend"))
            or image["daemon_id"] != os.environ.get("COMMERCIAL_TEST_WEB_IMAGE")
            or image["revision"] != expected["revision"]
        ):
            raise EvidenceError("IMAGE_IDENTITY_MISMATCH")
        value.update(image_match=True, frontend=image)
        stage = raw.get("stage")
        if stage not in STAGES:
            raise EvidenceError("INVALID_STAGE")
        value["stage"] = stage
        if raw.get("wrapper_exit") is not None:
            value["wrapper_exit"] = numeric(raw["wrapper_exit"], 0, 255)
        for key in ("started", "finished"):
            if raw.get(key) is not None:
                value[key] = utc(raw[key])
        if raw.get("builder_id") is not None:
            if not isinstance(raw["builder_id"], str) or not DIGEST.fullmatch(
                raw["builder_id"]
            ):
                raise EvidenceError("BUILDER_IDENTITY_INVALID")
            value["builder_id"] = raw["builder_id"]
        value["resource_limits"] = {
            "cpus": 2,
            "memory_bytes": 1500 * 1024 * 1024,
            "pids": 180,
            "scanner_timeout_seconds": None,
            "job_timeout_minutes": 65,
        }
        if raw.get("resource_limits") != value["resource_limits"]:
            raise EvidenceError("RESOURCE_CONTEXT_MISMATCH")
        for key in (
            "binary_sha256",
            "go_mod_sha256",
            "go_sum_sha256",
            "scanner_build_info_sha256",
            "db_archive_sha256",
            "db_metadata_sha256",
        ):
            item = raw.get(key)
            if item is None:
                value["missing_evidence"].append(key)
            elif not isinstance(item, str) or not HASH.fullmatch(item):
                raise EvidenceError("INVALID_DIGEST")
            else:
                value[key] = item
        if raw.get("database_modified") is not None:
            value["database_modified"] = utc(raw["database_modified"])
        else:
            value["missing_evidence"].append("database_modified")
        value["scanner_version"] = (
            "v1.10.0" if raw.get("scanner_version") == "v1.10.0" else None
        )
        value["toolchain"] = "go1.27.4" if raw.get("toolchain") == "go1.27.4" else None
        for mode in ("source", "binary"):
            item = raw.get("stages", {}).get(mode)
            if not isinstance(item, dict) or item.get("status") not in {
                "NOT_RUN",
                "RUNNING",
                "SUCCESS",
                "FAILED",
                "INTERRUPTED",
            }:
                raise EvidenceError("INVALID_STAGE")
            row = {
                "mode": mode,
                "status": item["status"],
                "status_scope": "SCANNER_EXECUTION_ONLY",
                "certification_evidence": False,
            }
            for key in (
                "docker_exit",
                "container_exit",
                "signal_received",
                "process_signal",
                "duration_ms",
                "cleanup_exit",
            ):
                x = item.get(key)
                row[key] = (
                    None
                    if x is None
                    else numeric(
                        x,
                        -255 if key in {"docker_exit", "cleanup_exit"} else 0,
                        86400000 if key == "duration_ms" else 255,
                    )
                )
            for key in (
                "timed_out",
                "oom_killed",
                "capture_truncated",
                "stderr_truncated",
                "container_running",
                "process_started",
            ):
                x = item.get(key)
                if x is not None and type(x) is not bool:
                    raise EvidenceError("INVALID_FIELD")
                row[key] = x
            lifecycle = item.get("container_lifecycle")
            if lifecycle not in {
                None,
                "created",
                "running",
                "paused",
                "restarting",
                "removing",
                "exited",
                "dead",
            }:
                raise EvidenceError("INVALID_FIELD")
            row["container_lifecycle"] = lifecycle
            cleanup = item.get("cleanup_status", "NOT_ATTEMPTED")
            if cleanup not in {
                "NOT_ATTEMPTED",
                "REMOVED",
                "ABSENT_CONFIRMED",
                "FAILED",
                "UNKNOWN",
            }:
                raise EvidenceError("INVALID_FIELD")
            row["cleanup_status"] = cleanup
            stderr_kind = item.get("stderr_category")
            if stderr_kind is not None and stderr_kind not in STDERR_CATEGORIES:
                raise EvidenceError("INVALID_FIELD")
            row["stderr_category"] = stderr_kind
            stderr_size = item.get("stderr_bytes_kept")
            row["stderr_bytes_kept"] = (
                None if stderr_size is None else numeric(stderr_size, 0, 65537)
            )
            category = item.get("error_category", "NOT_RUN")
            if category not in CATEGORIES:
                raise EvidenceError("INVALID_FIELD")
            row["error_category"] = category
            if row["status"] == "SUCCESS" and (
                row["docker_exit"] != 0
                or row["container_exit"] != 0
                or row["container_running"] is not False
                or row["oom_killed"] is not False
                or row["timed_out"] is not False
                or row["capture_truncated"] is not False
                or category != "NONE"
                or cleanup not in {"REMOVED", "ABSENT_CONFIRMED"}
            ):
                raise EvidenceError("STAGE_CONSISTENCY_MISMATCH")
            for key in ("started", "finished"):
                row[key] = None if item.get(key) is None else utc(item[key])
            row["report"] = parse_report(root / f"go-{mode}.jsonl", mode)
            row["report"]["finding_count_scope"] = "OBSERVED_RECORDS_ONLY"
            row["scan_completion"] = (
                "PROCESS_COMPLETED_REPORT_VALID"
                if row["status"] == "SUCCESS" and row["report"]["validity"] == "VALID"
                else "UNKNOWN"
            )
            report_db = row["report"].get("database_modified")
            row["database_binding"] = (
                "UNKNOWN"
                if report_db is None or value.get("database_modified") is None
                else "MATCH" if report_db == value["database_modified"] else "MISMATCH"
            )
            if row["report"]["validity"] != "VALID":
                value["missing_evidence"].append(mode + ":" + row["report"]["category"])
            value["stages"][mode] = row
    except EvidenceError as error:
        value["error_category"] = error.category
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        value["error_category"] = "INVALID_ENVELOPE"
    return value
