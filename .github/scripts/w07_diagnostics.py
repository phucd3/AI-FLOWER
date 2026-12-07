"""Failure-safe diagnostics. Never copy raw config, source, matches or text."""

import json
import os
from pathlib import Path
import re
import sys

from w07_evidence import atomic_json, run_context
from w07_go_diagnostics import summarize_go


def summarize(root, phase):
    root = Path(root)
    if phase not in {"pre", "post"}:
        raise ValueError("Unknown phase")
    rows = []
    for directory in sorted(root.glob(f"scan-{phase}-*")):
        if not re.fullmatch(r"scan-" + phase + r"-[a-f0-9]{32}", directory.name):
            continue
        for component in ("backend", "frontend"):
            for kind in ("os", "full", "dockerfile"):
                path = directory / f"{component}-{kind}.json"
                if not path.exists():
                    continue
                row = {
                    "scan_id": directory.name.rsplit("-", 1)[1],
                    "component": component,
                    "scanner": kind,
                }
                try:
                    if path.stat().st_size > 64 << 20:
                        raise ValueError("Oversized report")
                    report = json.loads(path.read_text())
                    findings = []
                    for result in report.get("Results") or []:
                        for key in ("Vulnerabilities", "Misconfigurations"):
                            for finding in result.get(key) or []:
                                if (
                                    key == "Misconfigurations"
                                    and finding.get("Status") == "PASS"
                                ):
                                    continue
                                identifier = finding.get(
                                    "VulnerabilityID", finding.get("ID", "")
                                )
                                if not re.fullmatch(
                                    r"(?:(?:CVE|GO)-[0-9]{4}-[0-9]+|GHSA-[a-z0-9-]+|DS-[0-9]+)",
                                    identifier,
                                ):
                                    identifier = "OTHER"
                                severity = finding.get("Severity")
                                if severity not in {
                                    "LOW",
                                    "MEDIUM",
                                    "HIGH",
                                    "CRITICAL",
                                    "UNKNOWN",
                                }:
                                    severity = "UNKNOWN"
                                findings.append(
                                    {"id": identifier, "severity": severity}
                                )
                    row["findings"] = findings
                except (ValueError, TypeError, AttributeError, OSError) as error:
                    row["error_type"] = type(error).__name__
                rows.append(row)
    value = {
        "status": "DIAGNOSTIC_ONLY",
        "context": run_context(),
        "phase": phase,
        "reports": rows,
    }
    if phase == "pre":
        value["go"] = summarize_go(root, value["context"])
    allowed_stages = {
        "checkout",
        "python",
        "node",
        "tools",
        "download",
        "prerequisites",
        "unit",
        "build",
        "bind",
        "go",
        "p2",
        "runtime",
        "certify",
        "registry",
        "ci04",
        "operational",
    }
    value["stages"] = {}
    try:
        outcomes = json.loads(os.environ.get("W07_STAGE_OUTCOMES", "{}"))
        for key in allowed_stages:
            outcome = outcomes.get(key)
            if outcome in {"success", "failure", "cancelled", "skipped", ""}:
                value["stages"][key] = outcome or "not_run"
    except (ValueError, AttributeError, TypeError):
        value["stage_error"] = "INVALID_STAGE_ENVELOPE"
    attempt = root / "w07-registry-attempt.json"
    if phase == "post" and attempt.exists():
        try:
            if attempt.stat().st_size > 16384:
                raise ValueError("Oversized attempt")
            raw = json.loads(attempt.read_text())
            if raw.get("context") != run_context():
                raise ValueError("Foreign attempt")
            value["publication"] = {}
            for component in ("backend", "frontend"):
                row = raw.get("images", {}).get(component, {})
                status = row.get("status")
                if status in {"PUSH_ATTEMPTED", "DIGEST_OBSERVED"}:
                    value["publication"][component] = {"status": status}
                    digest = row.get("manifest_digest", "")
                    if re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
                        value["publication"][component]["manifest_digest"] = digest
        except (ValueError, TypeError, AttributeError, OSError) as error:
            value["publication_error"] = type(error).__name__
    root.mkdir(parents=True, exist_ok=True)
    destination = root / f"w07-diagnostic-{phase}.json"
    atomic_json(destination, value)
    return destination


if __name__ == "__main__":
    root, phase = Path(sys.argv[1]), sys.argv[2]
    if phase not in {"pre", "post"}:
        raise SystemExit("Unknown diagnostic phase")
    destination = root / f"w07-diagnostic-{phase}.json"
    destination.unlink(missing_ok=True)
    try:
        summarize(root, phase)
    except (ValueError, OSError, TypeError, KeyError, AttributeError):
        root.mkdir(parents=True, exist_ok=True)
        atomic_json(
            destination,
            {
                "status": "DIAGNOSTIC_ONLY",
                "phase": phase,
                "generation_error": "DIAGNOSTICS_GENERATION_FAILED",
            },
        )
        raise SystemExit(1) from None
