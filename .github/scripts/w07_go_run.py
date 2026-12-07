"""Collect Go stage telemetry before cleanup, without changing certification policy."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time
from uuid import uuid4

from w07_evidence import atomic_json, run_context
from w07_go_diagnostics import (
    MAX_REPORT,
    DIGEST,
    EvidenceError,
    bounded_bytes,
    strict_json,
    subject,
    stderr_category,
    utc,
)
from w07_go_record import BINARY_HASH, lock_hash

LIMITS = {
    "cpus": 2,
    "memory_bytes": 3072 * 1024 * 1024,
    "pids": 180,
    "scanner_timeout_seconds": None,
    "job_timeout_minutes": 65,
}


def now():
    return datetime.now(timezone.utc).isoformat()


def state_path(root):
    return Path(root) / "go-diagnostic-state.json"


def read_state(root):
    value = strict_json(bounded_bytes(state_path(root), 65536))
    if value["context"] != run_context():
        raise EvidenceError("CONTEXT_MISMATCH")
    return value


def write_state(root, value):
    atomic_json(state_path(root), value)


def initialize(root):
    root = Path(root)
    if any(
        (root / name).exists()
        for name in (
            "go-diagnostic-state.json",
            "go-evidence.json",
            "go-source.jsonl",
            "go-binary.jsonl",
            "go-source.exit",
            "go-binary.exit",
        )
    ):
        raise EvidenceError("STALE_EVIDENCE")
    context = run_context()
    bindings = strict_json(bounded_bytes(root / "w07-image-bindings.json", 262144))
    if bindings["context"] != context:
        raise EvidenceError("CONTEXT_MISMATCH")
    image = subject(bindings["subjects"]["frontend"])
    if (
        image["daemon_id"] != os.environ["COMMERCIAL_TEST_WEB_IMAGE"]
        or image["revision"] != context["revision"]
    ):
        raise EvidenceError("IMAGE_IDENTITY_MISMATCH")
    value = {
        "status": "DIAGNOSTIC_ONLY",
        "context": context,
        "frontend": image,
        "stage": "initializing",
        "started": now(),
        "finished": None,
        "resource_limits": LIMITS,
        "stages": {
            mode: {"status": "NOT_RUN", "error_category": "NOT_RUN"}
            for mode in ("source", "binary")
        },
    }
    write_state(root, value)


def stage(root, name):
    value = read_state(root)
    value["stage"] = name
    write_state(root, value)


def inspect_selected(container):
    # Explicit projection; never read Config.Env, labels, mounts or raw State.Error.
    template = '{"exit":{{json .State.ExitCode}},"oom":{{json .State.OOMKilled}},"running":{{json .State.Running}},"lifecycle":{{json .State.Status}},"started":{{json .State.StartedAt}},"image":{{json .Image}}}'
    result = subprocess.run(
        ["docker", "inspect", "--format", template, container],
        capture_output=True,
        timeout=30,
        check=True,
    )
    if len(result.stdout) > 4096:
        raise EvidenceError("INSPECT_INVALID")
    value = strict_json(result.stdout)
    if (
        type(value.get("exit")) is not int
        or not 0 <= value["exit"] <= 255
        or type(value.get("oom")) is not bool
        or type(value.get("running")) is not bool
        or not isinstance(value.get("image"), str)
        or not DIGEST.fullmatch(value["image"])
    ):
        raise EvidenceError("INSPECT_INVALID")
    if value.get("lifecycle") not in {
        "created",
        "running",
        "paused",
        "restarting",
        "removing",
        "exited",
        "dead",
    }:
        raise EvidenceError("INSPECT_INVALID")
    value["process_started"] = value.get("started") != "0001-01-01T00:00:00Z"
    if value["process_started"]:
        utc(value.get("started"))
    return value


def metadata(root, work, builder):
    root, work = Path(root), Path(work)
    value = read_state(root)
    template = '{"id":{{json .Id}},"os":{{json .Os}},"arch":{{json .Architecture}}}'
    result = subprocess.run(
        ["docker", "image", "inspect", "--format", template, builder],
        capture_output=True,
        timeout=30,
        check=True,
    )
    image = strict_json(result.stdout)
    if (
        not isinstance(image.get("id"), str)
        or not DIGEST.fullmatch(image["id"])
        or (image.get("os"), image.get("arch")) != ("linux", "amd64")
    ):
        raise EvidenceError("BUILDER_IDENTITY_INVALID")
    if value.get("builder_id") not in {None, image["id"]}:
        raise EvidenceError("BUILDER_IDENTITY_MISMATCH")
    value["builder_id"] = image["id"]
    write_state(root, value)
    for field, path, limit in (
        ("binary_sha256", work / "caddy", 128 << 20),
        ("scanner_build_info_sha256", root / "govulncheck-build-info.txt", 65536),
        ("db_archive_sha256", root / "go-db.zip", 128 << 20),
        ("db_metadata_sha256", root / "go-db-metadata.json", 16384),
    ):
        if path.exists():
            value[field] = hashlib.sha256(bounded_bytes(path, limit)).hexdigest()
            write_state(root, value)
    value.update(
        go_mod_sha256=lock_hash("frontend/caddy/go.mod"),
        go_sum_sha256=lock_hash("frontend/caddy/go.sum"),
    )
    if (root / "govulncheck-build-info.txt").exists():
        tool = bounded_bytes(root / "govulncheck-build-info.txt", 65536).decode("utf-8")
        if (
            not tool.splitlines()
            or not re.search(r"(?m)^\s*mod\s+golang.org/x/vuln\s+v1\.10\.0\s+h1:", tool)
            or "go1.27.4" not in tool.splitlines()[0]
        ):
            raise EvidenceError("SCANNER_PROVENANCE")
        value.update(scanner_version="v1.10.0", toolchain="go1.27.4")
    if (root / "go-db-metadata.json").exists():
        value["database_modified"] = utc(
            strict_json(bounded_bytes(root / "go-db-metadata.json", 16384))["modified"]
        )
    write_state(root, value)


def prepare(root, work, builder):
    metadata(root, work, builder)
    value = read_state(root)
    if value.get("binary_sha256") != BINARY_HASH:
        raise EvidenceError("BINARY_MISMATCH")
    if any(
        value.get(key) is None
        for key in (
            "scanner_build_info_sha256",
            "db_archive_sha256",
            "db_metadata_sha256",
            "database_modified",
            "scanner_version",
            "toolchain",
        )
    ):
        raise EvidenceError("INCOMPLETE_PROVENANCE")


def capture(command, report, stderr, *, timeout=None):
    """Drain both pipes, retaining bounded raw data only in the private workspace."""
    flags = {
        "truncated": False,
        "stderr_truncated": False,
        "timed_out": False,
        "capture_error": False,
    }
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0
    )
    threads = []

    def reap():
        if process.poll() is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        return process.wait(timeout=10)

    def drain(pipe, path, limit, truncated_key):
        try:
            with path.open("xb") as output:
                kept = 0
                while True:
                    chunk = pipe.read(65536)
                    if not chunk:
                        break
                    count = min(len(chunk), max(0, limit + 1 - kept))
                    output.write(chunk[:count])
                    kept += count
                    if kept > limit:
                        flags[truncated_key] = True
        except (OSError, ValueError):
            flags["capture_error"] = True
        finally:
            pipe.close()

    try:
        # Popen ownership includes construction/start of BOTH readers. Failed
        # startup must not leave an attached Docker client or open pipe behind.
        for pipe, path, limit, truncated_key in (
            (process.stdout, report, MAX_REPORT, "truncated"),
            (process.stderr, stderr, 65536, "stderr_truncated"),
        ):
            thread = threading.Thread(
                target=drain,
                args=(pipe, path, limit, truncated_key),
                daemon=True,
            )
            threads.append(thread)
            thread.start()
        code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        flags["timed_out"] = True
        code = reap()
    except (RuntimeError, MemoryError):
        flags["capture_error"] = True
        code = reap()
    except BaseException:
        reap()
        raise
    finally:
        # Also handles exceptional Thread construction and partial start failure.
        if process.poll() is None:
            reap()
        for thread in threads:
            if thread.ident is not None:
                thread.join(timeout=10)
        if any(t.is_alive() for t in threads):
            flags["capture_error"] = True
        for pipe in (process.stdout, process.stderr):
            pipe.close()
    try:
        raw_stderr = bounded_bytes(stderr, 65537)
        flags["stderr_bytes_kept"] = len(raw_stderr)
        flags["stderr_category"] = stderr_category(raw_stderr)
    except (EvidenceError, OSError):
        flags["capture_error"] = True
    return code, flags


def execute(root, work, mode):
    if mode not in {"source", "binary"}:
        raise EvidenceError("INVALID_MODE")
    root, work = Path(root), Path(work)
    value = read_state(root)
    if value["stages"][mode]["status"] != "NOT_RUN" or (
        mode == "binary" and value["stages"]["source"]["status"] != "SUCCESS"
    ):
        raise EvidenceError("INVALID_STAGE_ORDER")
    value["stage"] = mode
    started = time.monotonic()
    row = {
        "status": "RUNNING",
        "started": now(),
        "finished": None,
        "docker_exit": None,
        "container_exit": None,
        "container_running": None,
        "oom_killed": None,
        "timed_out": False,
        "signal_received": None,
        "process_signal": None,
        "capture_truncated": False,
        "error_category": "IN_PROGRESS",
        "cleanup_status": "NOT_ATTEMPTED",
        "cleanup_exit": None,
    }
    value["stages"][mode] = row
    write_state(root, value)
    # A preselected private name permits cleanup even if create succeeds but its
    # client is interrupted before returning the container ID.
    container = "w07-go-" + uuid4().hex
    create_attempted = False
    code = 1
    previous_handlers = {}

    def interrupted(signum, _frame):
        row.update(
            signal_received=signum, status="INTERRUPTED", error_category="INTERRUPTED"
        )
        # Persist before kill/wait/inspect/cleanup, which may themselves be cut short.
        try:
            write_state(root, value)
        except OSError:
            pass
        raise InterruptedError()

    for signum in (signal.SIGTERM, signal.SIGINT):
        previous_handlers[signum] = signal.signal(signum, interrupted)
    try:
        args = (
            ["./cmd/caddy"] if mode == "source" else ["-mode", "binary", "/input/caddy"]
        )
        create_attempted = True
        created = subprocess.run(
            [
                "docker",
                "create",
                "--name",
                container,
                "--network",
                "none",
                "--cpus",
                "2",
                "--memory",
                str(LIMITS["memory_bytes"] // (1024 * 1024)) + "m",
                "--pids-limit",
                "180",
                "--mount",
                f"type=bind,source={work.resolve()},target=/input,readonly",
                "--entrypoint",
                "/input/govulncheck",
                value["builder_id"],
                "-db",
                "file:///input/db",
                "-format",
                "json",
                *args,
            ],
            capture_output=True,
            timeout=30,
        )
        if created.returncode:
            row.update(
                docker_exit=created.returncode, error_category="DOCKER_INVOCATION"
            )
            code = created.returncode
        else:
            identifier = created.stdout.decode("ascii").strip()
            if not re.fullmatch(r"[a-f0-9]{64}", identifier):
                raise EvidenceError("INVALID_CONTAINER")
            # Raw stderr must never enter the directory uploaded as certified archives.
            row["docker_exit"], flags = capture(
                ["docker", "start", "--attach", container],
                root / f"go-{mode}.jsonl",
                work / f"go-{mode}.stderr",
            )
            row.update(
                timed_out=flags["timed_out"],
                capture_truncated=flags["truncated"],
                stderr_truncated=flags.get("stderr_truncated", False),
                stderr_bytes_kept=flags.get("stderr_bytes_kept"),
                stderr_category=flags.get("stderr_category"),
            )
            if row["docker_exit"] < 0:
                row["process_signal"] = -row["docker_exit"]
            row["error_category"] = (
                "TIMEOUT"
                if flags["timed_out"]
                else (
                    "CAPTURE_ERROR"
                    if flags["capture_error"] or flags["truncated"]
                    else "SIGNAL" if row["process_signal"] else "NONE"
                )
            )
    except subprocess.TimeoutExpired:
        row.update(timed_out=True, error_category="TIMEOUT")
    except InterruptedError:
        row.update(status="INTERRUPTED", error_category="INTERRUPTED")
    except (RuntimeError, MemoryError):
        row["error_category"] = "CAPTURE_ERROR"
    except (EvidenceError, ValueError, OSError, UnicodeError):
        row["error_category"] = "EVIDENCE_ERROR"
    finally:
        for signum in previous_handlers:
            signal.signal(signum, signal.SIG_IGN)
        cleanup_ok = True
        observed_container = False
        try:
            if create_attempted:
                observed = inspect_selected(container)
                observed_container = True
                if observed["image"] != value["builder_id"]:
                    raise EvidenceError("BUILDER_IDENTITY_MISMATCH")
                row.update(
                    container_exit=(
                        observed["exit"]
                        if not observed["running"] and observed["process_started"]
                        else None
                    ),
                    container_running=observed["running"],
                    oom_killed=observed["oom"],
                    container_lifecycle=observed["lifecycle"],
                    process_started=observed["process_started"],
                )
                if row["error_category"] == "NONE":
                    if row["container_exit"] not in {None, 0}:
                        row["error_category"] = "SCANNER_NONZERO"
                    elif row["docker_exit"]:
                        row["error_category"] = "DOCKER_ATTACH"
                if not observed["process_started"] and row["error_category"] == "NONE":
                    row["error_category"] = "DOCKER_ATTACH"
                if observed["running"] and row["error_category"] == "NONE":
                    row["error_category"] = "CONTAINER_INCOMPLETE"
        except (ValueError, OSError, subprocess.SubprocessError):
            if row["error_category"] == "NONE":
                row["error_category"] = "INSPECT_UNAVAILABLE"
        finally:
            if create_attempted:
                try:
                    removed = subprocess.run(
                        ["docker", "rm", "-f", container],
                        capture_output=True,
                        timeout=30,
                    )
                    row["cleanup_exit"] = removed.returncode
                    if removed.returncode == 0:
                        row["cleanup_status"] = "REMOVED"
                    elif observed_container:
                        row["cleanup_status"] = "FAILED"
                    else:
                        # Nonzero inspect/remove may mean missing OR daemon error.
                        # Only a successful, exact-name empty list confirms absence.
                        absent = subprocess.run(
                            [
                                "docker",
                                "ps",
                                "--all",
                                "--filter",
                                f"name=^/{container}$",
                                "--format",
                                "{{.ID}}",
                            ],
                            capture_output=True,
                            timeout=30,
                        )
                        row["cleanup_status"] = (
                            "ABSENT_CONFIRMED"
                            if absent.returncode == 0 and not absent.stdout.strip()
                            else "UNKNOWN"
                        )
                    cleanup_ok = row["cleanup_status"] in {
                        "REMOVED",
                        "ABSENT_CONFIRMED",
                    }
                except (OSError, subprocess.SubprocessError):
                    cleanup_ok = False
                    row["cleanup_status"] = "UNKNOWN"
        success = (
            row["docker_exit"] == 0
            and row["container_exit"] == 0
            and row["container_running"] is False
            and row["oom_killed"] is False
            and row["error_category"] == "NONE"
            and cleanup_ok
        )
        if row["status"] != "INTERRUPTED":
            row["status"] = "SUCCESS" if success else "FAILED"
        row.update(finished=now(), duration_ms=int((time.monotonic() - started) * 1000))
        code = (
            0
            if success
            else next(
                (
                    abs(x) + 128 if x < 0 else x
                    for x in (row["docker_exit"], row["container_exit"])
                    if type(x) is int and x != 0
                ),
                1,
            )
        )
        (root / f"go-{mode}.exit").write_text(str(code) + "\n", encoding="utf-8")
        write_state(root, value)
        for signum, previous in previous_handlers.items():
            signal.signal(signum, previous)
    if code:
        # Numeric/enum-only line; original exit is no longer hidden behind exit1.
        print(
            json.dumps(
                {
                    "go_mode": mode,
                    "docker_exit": row["docker_exit"],
                    "container_exit": row["container_exit"],
                    "category": row["error_category"],
                    "oom_killed": row["oom_killed"],
                    "timed_out": row["timed_out"],
                }
            ),
            file=sys.stderr,
        )
    return code


def finish(root, exit_code):
    value = read_state(root)
    value["finished"] = now()
    value["wrapper_exit"] = int(exit_code)
    if not exit_code:
        value["stage"] = "finished"
    write_state(root, value)


def main(args):
    action, root, *rest = args
    if action == "init":
        initialize(root)
    elif action == "stage":
        stage(root, rest[0])
    elif action == "prepare":
        prepare(root, *rest)
    elif action == "metadata":
        metadata(root, *rest)
    elif action == "run":
        return execute(root, *rest)
    elif action == "finish":
        finish(root, int(rest[0]))
    else:
        raise EvidenceError("INVALID_ACTION")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError, OSError, KeyError, subprocess.SubprocessError):
        # No exception text: subprocess and paths can contain sensitive material.
        print(
            "Go diagnostic orchestration failed; raw data was not exported",
            file=sys.stderr,
        )
        sys.exit(1)
