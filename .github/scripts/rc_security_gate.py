"""Fail closed on missing security evidence for the Commercial TEST candidate."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys


def load(directory, report, allowed_exit=(0,)):
    if int((directory / (report + ".exit")).read_text()) not in allowed_exit:
        raise ValueError("scanner exit")
    return json.loads((directory / (report + ".json")).read_text(encoding="utf-8"))


def npm(directory):
    report = load(directory, "npm-audit", (0, 1))
    counts = report["metadata"]["vulnerabilities"]
    buckets = [counts[name] for name in ("info", "low", "moderate", "high", "critical")]
    if any(type(count) is not int or count < 0 for count in buckets) or sum(buckets) != counts["total"]:
        raise ValueError("invalid audit totals")
    findings = counts["high"] + counts["critical"]
    expected_exit = int(bool(findings))
    if int((directory / "npm-audit.exit").read_text()) != expected_exit:
        raise ValueError("npm report and exit status disagree")
    return [f"{findings} High/Critical npm findings"] if findings else []


def pip(directory):
    report = load(directory, "python-audit", (0, 1))
    packages = report["dependencies"]
    if not isinstance(packages, list) or not packages or any(
        not isinstance(package.get("vulns"), list) or package.get("skip_reason") for package in packages
    ):
        raise ValueError("incomplete Python dependency scan")
    ids = sorted({vuln["id"] for package in packages for vuln in package["vulns"]})
    if int((directory / "python-audit.exit").read_text()) != int(bool(ids)):
        raise ValueError("pip report and exit status disagree")
    return ids


def image(directory, component):
    version = json.loads((directory / "trivy-version.json").read_text(encoding="utf-8"))
    db = version["VulnerabilityDB"]
    updated = datetime.fromisoformat(db["UpdatedAt"].replace("Z", "+00:00"))
    next_update = datetime.fromisoformat(db["NextUpdate"].replace("Z", "+00:00"))
    if not version["Version"] or not updated <= datetime.now(timezone.utc) <= next_update:
        raise ValueError("CVE database is missing or stale")
    report = load(directory, component + "-os")
    metadata = report["Metadata"]
    image_id = (directory / (component + "-os.id")).read_text().strip()
    if (not image_id.startswith("sha256:") or metadata["ImageID"] != image_id
            or not metadata["OS"]["Family"] or metadata["OS"].get("EOSL")):
        raise ValueError("unsupported or unidentified image OS")
    results = [row for row in report["Results"] if row.get("Class") == "os-pkgs"]
    if not results or not all(row.get("Packages") for row in results):
        raise ValueError("no OS package inventory")
    return sorted({
        f'{item["VulnerabilityID"]} {item["PkgName"]} {item["InstalledVersion"]} {item["Severity"]} fixed={item.get("FixedVersion") or "unknown"}'
        for result in results for item in result.get("Vulnerabilities", [])
        if item["Severity"] in {"HIGH", "CRITICAL", "UNKNOWN"}
    })


def evaluate(directory):
    results = {}
    for name, scanner in (
        ("npm", npm), ("pip", pip),
        ("backend-os", lambda path: image(path, "backend")),
        ("frontend-os", lambda path: image(path, "frontend")),
    ):
        try:
            blockers = scanner(directory)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            results[name] = {"status": "NOT_CHECKED", "blockers": []}
        else:
            results[name] = {"status": "FINDINGS" if blockers else "PASS", "blockers": blockers}
    return results


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    results = evaluate(directory)
    summary = json.dumps(results, indent=2)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "rc-policy.json").write_text(summary + "\n", encoding="utf-8")
    print(summary)
    sys.exit(any(result["status"] != "PASS" for result in results.values()))
