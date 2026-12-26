"""Admit same-invocation browser evidence for exact PostgreSQL SKIP nodes."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from xml.etree.ElementTree import ParseError


PROFILES = {
    "test_external_admin_inbox::test_browser_external_inbox": "external-admin-inbox-browser",
    "test_external_claims::test_browser_real_api_fixture": "external-claims-browser",
    "test_external_costing::test_browser_real_costing_fixture": "external-costing-browser",
    "test_external_finance::test_browser_real_finance_fixture": "external-finance-browser",
    "test_external_mixed_browser::test_customer_real_mixed_cart_browser": "external-mixed-browser",
    "test_external_mixed_browser::test_customer_real_checkout_groups_browser": "checkout-groups-browser",
    "test_external_mixed_browser::test_customer_real_mixed_voucher_browser": "mixed-voucher-browser",
    "test_external_mixed_browser::test_customer_real_shipping_preview_browser": "shipping-voucher-browser-chrome",
    "test_external_nonbatch_returns::test_browser_nonbatch_fixture[VARIANT]": "external-nonbatch-browser",
    "test_external_nonbatch_returns::test_browser_nonbatch_fixture[PRE_ORDER]": "external-preorder-browser",
    "test_external_refund_workflow::test_browser_real_refund_fixture": "external-refund-browser",
    "test_image_domain_browser::test_actual_image_domain_browser": "image-domain-browser",
    "test_marketplace_community::test_actual_community_browser": "community-browser",
    "test_marketplace_community_runtime::test_actual_admin_seller_publication_browser": "community-publication-browser",
    "test_mixed_voucher_reservations_pg::test_freight_grant_reversal_admin_browser": "freight-reversal-browser-chrome",
}


def admitted_receipt(path, source_root, revision, node, started, before, parse_cases, postgres_image):
    path = Path(path)
    if (path.name != "receipt.json" or path.is_symlink() or path.resolve() != path
            or path.parent.parent != source_root or path.parent in before):
        raise ValueError("Browser receipt is outside this invocation's output")
    report = json.loads(path.read_text(encoding="utf8"))
    observed = datetime.fromisoformat(report["started"])
    finished = datetime.fromisoformat(report["finished"])
    if not started <= observed <= finished <= datetime.now(timezone.utc):
        raise ValueError("Browser receipt is stale or precedes this invocation")
    if (report["worktree_head"] != revision or report["test_exit"] != 0
            or report["status"] != "PASS_SELECTED_POSTGRES_TESTS"
            or report["cloud_actions"] is not False
            or report["source_unchanged_during_run"] is not True
            or not report["source_before"] or report["source_before"] != report["source_after"]
            or report["resources"]["network"] != "none" or report["resources"]["ports"] != []
            or report["postgres_image_ref"] != postgres_image
            or report["postgres_running_image"] != report["postgres_image"]
            or report["database_identity"]["database"] != "catalog_upgrade_test"
            or report["database_identity"]["user"] != "catalog_fixture"
            or report["database_identity"]["tables"] != 0):
        raise ValueError("Browser receipt does not bind the selected source and disposable PostgreSQL")
    for name in ("junit.xml", "browser-result.json"):
        artifact = path.parent / name
        if artifact.is_symlink() or not artifact.is_file() or artifact.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Browser artifact is missing or outside size limits")
        with artifact.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if digest != report["files"][name]:
            raise ValueError("Browser artifact checksum mismatch")
    browser = json.loads((path.parent / "browser-result.json").read_text(encoding="utf8"))
    if browser != {"exit_code": 0} or parse_cases(path.parent / "junit.xml") != {node: ("PASS", "")}:
        raise ValueError("Browser receipt did not execute and pass this one node")
    return {"profile": PROFILES[node], "junit_sha256": report["files"]["junit.xml"],
            "browser_result_sha256": report["files"]["browser-result.json"], "started": report["started"]}


def check_candidate_checkout(root, revision):
    def git(*args):
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                              check=True, timeout=15).stdout.strip()

    if git("rev-parse", "HEAD") != revision or git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Browser profile requires the exact clean tracked candidate")


def run_bridges(root, revision, nodes, parse_cases, postgres_image):
    """Only consume receipts from processes started here, never uploaded substitutes."""
    results = {}
    output = (root / "output" / "marketplace-upgrade").resolve()
    runner = root / "backend" / "tests" / "run_marketplace_postgres.py"
    keep = {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA",
            "TEMP", "TMP", "TMPDIR", "BROWSER_EXECUTABLE", "FLOWER_IMAGE_BROWSER_FIXTURE_ROOT"}
    env = {key: value for key, value in os.environ.items() if key.upper() in keep}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["FLOWER_BROWSER_POSTGRES_IMAGE"] = postgres_image
    try:
        check_candidate_checkout(root, revision)
    except (OSError, ValueError, subprocess.SubprocessError):
        return dict.fromkeys(nodes, {"status": "BLOCKED", "reason": "Exact clean candidate is unavailable"})
    for node in sorted(nodes):
        if node not in PROFILES:
            results[node] = {"status": "BLOCKED", "reason": "No admitted browser profile"}
            continue
        started = datetime.now(timezone.utc)
        before = set(output.iterdir()) if output.is_dir() else set()
        try:
            completed = subprocess.run([sys.executable, "-B", str(runner), PROFILES[node]], env=env, cwd=root,
                                       capture_output=True, check=True, timeout=410)
            check_candidate_checkout(root, revision)
            path = json.loads(completed.stdout.decode("utf8").splitlines()[-1])["path"]
            evidence = admitted_receipt(path, output, revision, node, started, before, parse_cases, postgres_image)
            results[node] = {"status": "PASS", **evidence}
        except (OSError, ValueError, KeyError, TypeError, IndexError, ParseError, subprocess.SubprocessError):
            results[node] = {"status": "BLOCKED", "reason": "Exact browser profile failed or lacked admissible evidence"}
    return results
