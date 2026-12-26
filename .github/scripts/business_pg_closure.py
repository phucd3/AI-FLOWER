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
from tempfile import TemporaryDirectory
import time
from xml.etree import ElementTree as ET

from w08_browser_closure import PROFILES as BROWSER_PROFILES


ROOT = Path(__file__).resolve().parents[2]

FULL_CERTIFICATION = "FLOWER_FULL_CERTIFICATION"
CATALOG_GROUP = ("catalog_fixture", "catalog_upgrade_test", 5432, [])
PAYMENT_SUITES = {
    "test_payos_checkout": 38,
    "test_prepaid_driver_payos_pg": 11,
    "test_external_mixed_cart": 10,
    "test_local_shipping_checkout_pg": 8,
    "test_local_shipping_funding_pg": 6,
    "test_local_shipping_settlement_pg": 8,
    "test_minimum_order_payable_pg": 5,
    "payos_migration_rehearsal": 2,
}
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
        first = next((i for i, part in enumerate(parts)
                      if part.startswith("test_") or part == "payos_migration_rehearsal"), None)
        if first is None:
            raise ValueError("JUnit test node has no recognized source module")
        key = "::".join([*parts[first:], case.attrib["name"]])
        if key in result:
            raise ValueError("Duplicate JUnit test node")
        skipped = case.find("skipped")
        result[key] = ("SKIP", skipped.attrib.get("message", "")) if skipped is not None else (
            ("FAIL", "") if case.find("failure") is not None or case.find("error") is not None else ("PASS", ""))
    if not result:
        raise ValueError("Empty JUnit result")
    return result


def full_certification():
    if os.environ.get(FULL_CERTIFICATION) != "1":
        return False
    if (os.environ.get("GITHUB_EVENT_NAME"), os.environ.get("GITHUB_REPOSITORY"),
            os.environ.get("GITHUB_REF_TYPE"), os.environ.get("GITHUB_ACTOR"),
            os.environ.get("FLOWER_TRIGGERING_ACTOR")) != (
                "workflow_dispatch", "phucd3/AI-FLOWER", "branch", "phucd3", "phucd3"):
        raise ValueError("Full certification requires an Owner-dispatched branch")
    revision = os.environ.get("GITHUB_SHA", "")
    if not re.fullmatch("[a-f0-9]{40}", revision) or revision != os.environ.get("FLOWER_CERTIFICATION_SHA"):
        raise ValueError("Invalid full certification revision")
    return True


def requires_browser(node, reason):
    reason = reason.lower()
    return node in BROWSER_PROFILES or any(
        browser in reason for browser in ("browser", "actual chrome", "actual edge", "playwright"))


def sanitize_junit(source, destination):
    """Keep test identity and outcomes without failure text or captured output."""
    parsed = ET.parse(source)
    for node in parsed.iter():
        for child in list(node):
            if child.tag in {"failure", "error", "skipped"}:
                child.clear()
            elif child.tag not in {"testsuite", "testcase"}:
                node.remove(child)
    parsed.write(destination, encoding="utf-8")


def groups_for(skipped):
    plans = {group: (role, db, port, list(tests)) for group, (role, db, port, tests) in GROUPS.items()}
    plans["catalog"] = (*CATALOG_GROUP[:3], ["payos_migration_rehearsal.py"])
    for module in PAYMENT_SUITES:
        if module not in {"test_payos_checkout", "payos_migration_rehearsal"}:
            plans["catalog"][3].append(module + ".py")
    mapping = {test.removesuffix(".py"): group for group, (_, _, _, tests) in plans.items() for test in tests}
    for node, reason in sorted(skipped.items()):
        module, *parts = node.split("::")
        if requires_browser(node, reason):
            # Browser bridges remain an explicit blocker until their own
            # admitted fixture produces an exact passing node receipt.
            continue
        if not re.fullmatch(r"test_[a-z0-9_]+", module) or not parts:
            raise ValueError("Cannot bind skipped node to a source test")
        group = mapping.get(module, "image-vector" if module.startswith(
            ("test_image_", "test_standalone_visual_search", "test_self_hosted_runtime")) else "catalog")
        tests = plans[group][3]
        filename = module + ".py"
        if filename not in tests:
            tests.append("::".join([filename, *parts]))
    return plans


def isolate_catalog_modules(plans):
    """A failed setup or teardown must not leave schema for unrelated suites."""
    isolated = {}
    for group, (role, database, port, tests) in plans.items():
        if group != "catalog":
            isolated[group] = (role, database, port, tests)
            continue
        modules = {}
        for test in tests:
            module = test.partition("::")[0].removesuffix(".py")
            modules.setdefault(module, []).append(test)
        for module, selected in modules.items():
            isolated[f"catalog-{module.replace('_', '-')}"] = (role, database, port, selected)
    return isolated


def test_command(tests, junit):
    base = ROOT / "backend/tests"
    return [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=no",
            "--junitxml=" + str(junit), *[
                str(ROOT / ".github/scripts" / test) if test == "payos_migration_rehearsal.py"
                else str(base / test) for test in tests
            ]]


def main(local_preflight=False):
    if local_preflight and os.environ.get("GITHUB_ACTIONS"):
        raise ValueError("Local preflight is unavailable in Hosted CI")
    full = local_preflight or full_certification()
    if not full and os.environ.get("GITHUB_REF_NAME") != "codex/business-qa":
        raise ValueError("Explicit business QA branch required")
    revision = os.environ["GITHUB_SHA"]
    if full and subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, timeout=10).strip() != revision:
        raise ValueError("Checked-out revision differs from certification revision")
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("Full revision required")
    out = Path(os.environ["BUSINESS_PG_EVIDENCE"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    baseline = cases(Path(os.environ["BUSINESS_UNIT_JUNIT"]))
    if any(status == "FAIL" for status, _ in baseline.values()):
        raise ValueError("Backend unit suite failed")
    skipped = {key: reason for key, (status, reason) in baseline.items() if status == "SKIP"}
    expected = set(skipped)
    planned = isolate_catalog_modules(groups_for(skipped)) if full else GROUPS
    if not expected:
        raise ValueError("Expected the real PostgreSQL-dependent unit inventory")
    subprocess.run(["docker", "pull", POSTGRES], check=True, timeout=120)
    # Exact hostname checks in the two unit fixtures remain enabled. These
    # aliases address loopback-only ports in this ephemeral hosted Linux runner.
    aliases = "127.0.0.1 image-vector-test-db operations-upgrade-test-db\n"
    if not local_preflight:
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

    for group, (role, database, port, tests) in planned.items():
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
            env.update(APP_ENV="test", DATABASE_URL="sqlite:///:memory:",
                       PYTHONPATH=os.pathsep.join(map(str, (ROOT/"backend", ROOT/"backend/tests"))),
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
            elif group.startswith("catalog-"):
                # Fixture checks exact database/user/loopback and an empty
                # schema before creating anything. The host publish is loopback.
                env.update(CATALOG_UPGRADE_POSTGRES_URL=f"postgresql+psycopg://{role}@127.0.0.1:{port}/{database}",
                           CATALOG_UPGRADE_NETWORK_NONE="1")
            else:
                env["OPERATIONS_UPGRADE_POSTGRES_URL"] = f"postgresql+psycopg://{role}@operations-upgrade-test-db:{port}/{database}"
            directory = out/group
            directory.mkdir()
            started = datetime.now(timezone.utc).isoformat()
            with TemporaryDirectory(prefix="flower-pg-junit-") as private:
                raw_junit = Path(private) / "raw-results.xml"
                command = test_command(tests, raw_junit)
                result = subprocess.run(command, env=env, cwd=ROOT/"backend", capture_output=True, timeout=1200)
                actual = cases(raw_junit)
                sanitize_junit(raw_junit, directory/"results.xml")
            passed = {node for node, (value, _) in actual.items() if value == "PASS"}
            assertions = {node: value for node, (value, _) in actual.items()}
            reports.append(dict(group=group, identity=identity, started=started,
                                passed=len(passed), skipped=sum(value == "SKIP" for value in assertions.values()),
                                exit=result.returncode))
            completed.update(assertions)
        finally:
            if created:
                label = docker(["inspect", "--format", '{{index .Config.Labels "flower.business-pg"}}', name], text=True).stdout.strip()
                if label != run_id:
                    raise ValueError("Refuse cleanup of a foreign PostgreSQL fixture")
                docker(["rm", "--force", name])
    browser_nodes = {key for key in expected if requires_browser(key, skipped[key])}
    browser = {}
    if full and browser_nodes and os.environ.get("W08_BROWSER_CLOSURE") == "1":
        from w08_browser_closure import run_bridges
        browser = run_bridges(ROOT, revision, browser_nodes, cases, POSTGRES)
        for key, receipt in browser.items():
            if receipt["status"] == "PASS":
                completed[key] = "PASS"
    missing = {key: "Requires admitted browser evidence" if key in browser_nodes
               else "Selected PostgreSQL fixture did not pass"
               for key in sorted(expected) if completed.get(key) != "PASS"}
    suite_results = {module: sum(node.startswith(module + "::") and value == "PASS"
                                 for node, value in completed.items())
                     for module in PAYMENT_SUITES} if full else {}
    failed = sorted(node for node, value in completed.items() if value != "PASS")
    missing_suites = {module: minimum for module, minimum in PAYMENT_SUITES.items()
                      if full and suite_results[module] < minimum}
    report = dict(sha=revision, scope="LOCAL_PREFLIGHT" if local_preflight else "HOSTED_CI",
                  postgres=POSTGRES, expected_skips=sorted(expected), groups=reports,
                  passed_skipped_nodes=sorted(expected - set(missing)), unresolved=missing, failed_or_skipped=failed,
                  browser_receipts=browser,
                  required_payments=suite_results, missing_payment_suites=missing_suites,
                  completed_at=datetime.now(timezone.utc).isoformat())
    (out/"closure.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if missing or missing_suites or failed or any(report["exit"] for report in reports):
        raise ValueError("Backend SKIP or mandatory payment proof remains unverified")
    print(f"PASS {len(expected)} Backend SKIP nodes executed on real PostgreSQL, {len(completed)} total selected tests")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--sanitize-junit":
        sanitize_junit(Path(sys.argv[2]), Path(sys.argv[3]))
    elif sys.argv[1:] == ["--local-preflight"]:
        main(local_preflight=True)
    elif len(sys.argv) == 1:
        main()
    else:
        raise SystemExit("Invalid arguments")
