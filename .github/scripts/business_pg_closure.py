"""Prove every unit-suite SKIP ran and passed on a fresh PostgreSQL fixture."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import time
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]
POSTGRES = "pgvector/pgvector@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f"
GROUPS = {
    "dispatch": ("flower_dispatch_fixture", "ai_flower_dispatch_cutoff_test", 55433,
                 ["test_commercial_cod_fence.py", "test_commercial_demo_read_only.py",
                  "test_dispatch_cutoff.py", "test_pending_refund_dispatch.py"]),
    "payos": ("postgres", "ai_flower_staging", 5432, ["test_payos_checkout.py"]),
    "image-vector": ("image_vector_fixture", "image_vector_test", 5432, ["test_image_vector_store.py"]),
    "operations": ("operations_fixture", "operations_upgrade_test", 5432, ["test_operations_capabilities.py"]),
}


def cases(path):
    result = {}
    for case in ET.parse(path).iter("testcase"):
        parts = case.attrib["classname"].split(".")
        first = next(i for i, part in enumerate(parts) if part.startswith("test_"))
        key = "::".join([*parts[first:], case.attrib["name"]])
        result[key] = "SKIP" if case.find("skipped") is not None else "FAIL" if (
            case.find("failure") is not None or case.find("error") is not None) else "PASS"
    return result


def main():
    if os.environ.get("GITHUB_REF_NAME") != "codex/business-qa":
        raise ValueError("Explicit business QA branch required")
    revision = os.environ["GITHUB_SHA"]
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("Full revision required")
    out = Path(os.environ["BUSINESS_PG_EVIDENCE"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    baseline = cases(Path(os.environ["BUSINESS_UNIT_JUNIT"]))
    if "FAIL" in baseline.values():
        raise ValueError("Backend unit suite failed")
    expected = {key for key, status in baseline.items() if status == "SKIP"}
    if not expected:
        raise ValueError("Expected the real PostgreSQL-dependent unit inventory")
    subprocess.run(["docker", "pull", POSTGRES], check=True, timeout=120)
    # Exact hostname checks in the two unit fixtures remain enabled. These
    # aliases address loopback-only ports in this ephemeral hosted Linux runner.
    aliases = "127.0.0.1 image-vector-test-db operations-upgrade-test-db\n"
    subprocess.run(["sudo", "tee", "-a", "/etc/hosts"], input=aliases, text=True,
                   check=True, stdout=subprocess.DEVNULL, timeout=10)
    for alias in ("image-vector-test-db", "operations-upgrade-test-db"):
        if socket.gethostbyname(alias) != "127.0.0.1":
            raise ValueError("Disposable PostgreSQL alias is not loopback")
    completed = {}
    reports = []
    run_id = secrets.token_hex(8)

    def docker(args, **kwargs):
        return subprocess.run(["docker", *args], check=True, timeout=60, capture_output=True, **kwargs)

    for group, (role, database, port, tests) in GROUPS.items():
        name = "flower-business-pg-" + run_id + "-" + group
        created = False
        try:
            docker(["run", "--rm", "--detach", "--pull=never", "--name", name,
                    "--label", "flower.business-pg=" + run_id,
                    "--tmpfs", "/var/lib/postgresql/data:rw,noexec,nosuid,size=512m",
                    "-p", f"127.0.0.1:{port}:5432", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
                    "-e", "POSTGRES_USER=" + role, "-e", "POSTGRES_DB=" + database, POSTGRES])
            created = True
            for attempt in range(100):
                probe = subprocess.run(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", role, "-d", database],
                                       capture_output=True, timeout=10)
                if probe.returncode == 0:
                    break
                time.sleep(.2)
            else:
                raise RuntimeError("Disposable PostgreSQL readiness timed out")
            query = ["exec", "-i", name, "psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", role, "-d", database]
            identity = docker([*query, "-c", "SELECT current_database(),current_user,version()"], text=True).stdout.strip()
            if not identity.startswith(database + "|" + role + "|PostgreSQL 16."):
                raise ValueError("PostgreSQL fixture identity mismatch")
            marker = secrets.token_hex(20)
            env = {key: value for key, value in os.environ.items() if key in ("PATH", "HOME", "TMPDIR", "SYSTEMROOT")}
            env.update(APP_ENV="test", DATABASE_URL="sqlite:///:memory:", PYTHONPATH=str(ROOT/"backend"),
                       MEDIA_ROOT=str(out/group/"media"), PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
            for secret in ("JWT_SECRET", "DELIVERY_OTP_SECRET", "DELIVERY_OTP_LEGACY_SECRET"):
                env[secret] = secrets.token_hex(32)
            if group == "dispatch":
                docker(query, input=b"ALTER DATABASE ai_flower_dispatch_cutoff_test SET flower.dispatch_fixture='disposable_cutoff_v1';")
                env.update(FLOWER_DISPATCH_DISPOSABLE_DSN=f"postgresql+psycopg://{role}@127.0.0.1:{port}/{database}",
                           FLOWER_REQUIRE_DISPATCH_POSTGRES="1")
            elif group == "payos":
                docker(query, input=("CREATE TABLE payos_test_sentinel(marker text); INSERT INTO payos_test_sentinel VALUES ('" + marker + "');").encode())
                env.update(FLOWER_PAYOS_TEST_DSN=f"postgresql://{role}@127.0.0.1:{port}/{database}", FLOWER_PAYOS_TEST_MARKER=marker)
            elif group == "image-vector":
                env["IMAGE_VECTOR_POSTGRES_URL"] = f"postgresql+psycopg://{role}@image-vector-test-db:{port}/{database}"
            else:
                env["OPERATIONS_UPGRADE_POSTGRES_URL"] = f"postgresql+psycopg://{role}@operations-upgrade-test-db:{port}/{database}"
            directory = out/group
            directory.mkdir()
            junit = directory/"results.xml"
            started = datetime.now(timezone.utc).isoformat()
            command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-vv", "-rs", "--tb=short",
                       "--junitxml=" + str(junit), *[str(ROOT/"backend/tests"/test) for test in tests]]
            result = subprocess.run(command, env=env, cwd=ROOT/"backend", capture_output=True, timeout=600)
            (directory/"pytest.log").write_bytes((result.stdout+result.stderr).replace(marker.encode(), b"[fixture-marker]"))
            actual = cases(junit)
            if result.returncode or any(value != "PASS" for value in actual.values()):
                raise ValueError("Every selected PostgreSQL test must actually pass")
            completed.update(actual)
            reports.append(dict(group=group, identity=identity, started=started, passed=len(actual), skipped=0, exit=0))
        finally:
            if created:
                label = docker(["inspect", "--format", '{{index .Config.Labels "flower.business-pg"}}', name], text=True).stdout.strip()
                if label != run_id:
                    raise ValueError("Refuse cleanup of a foreign PostgreSQL fixture")
                docker(["rm", "--force", name])
    missing = sorted(key for key in expected if completed.get(key) != "PASS")
    report = dict(sha=revision, postgres=POSTGRES, expected_skips=sorted(expected), groups=reports,
                  passed_skipped_nodes=sorted(expected - set(missing)), unresolved=missing,
                  completed_at=datetime.now(timezone.utc).isoformat())
    (out/"closure.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if missing:
        raise ValueError("Backend SKIP node IDs remain unverified")
    print(f"PASS {len(expected)} Backend SKIP nodes executed on real PostgreSQL, {len(completed)} total selected tests")


if __name__ == "__main__":
    main()
