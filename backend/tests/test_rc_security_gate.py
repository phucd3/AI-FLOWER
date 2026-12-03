from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import runpy


evaluate = runpy.run_path(str(Path(__file__).resolve().parents[2] / ".github/scripts/rc_security_gate.py"))["evaluate"]


def write(directory, label, value, status=0):
    (directory / (label + ".json")).write_text(json.dumps(value), encoding="utf-8")
    (directory / (label + ".exit")).write_text(str(status), encoding="ascii")


def test_gate_blocks_absent_or_invalid_and_reports_findings(tmp_path):
    assert {row["status"] for row in evaluate(tmp_path).values()} == {"NOT_CHECKED"}
    counts = dict(info=0, low=1, moderate=0, high=0, critical=0, total=1)
    write(tmp_path, "npm-audit", {"metadata":{"vulnerabilities":counts}})
    assert evaluate(tmp_path)["npm"]["status"] == "PASS"
    counts.update(high=1, total=2)
    write(tmp_path, "npm-audit", {"metadata":{"vulnerabilities":counts}}, 1)
    assert evaluate(tmp_path)["npm"]["status"] == "FINDINGS"
    write(tmp_path, "npm-audit", {"error":{"code":"TEST_REGISTRY_UNAVAILABLE"}}, 1)
    assert evaluate(tmp_path)["npm"]["status"] == "NOT_CHECKED"
    write(tmp_path, "python-audit", {"dependencies":[{"name":"fixture","vulns":[]}]})
    assert evaluate(tmp_path)["pip"]["status"] == "PASS"
    write(tmp_path, "python-audit", {"dependencies":[{"name":"fixture","skip_reason":"no feed"}]})
    assert evaluate(tmp_path)["pip"]["status"] == "NOT_CHECKED"


def test_os_gate_binds_scan_to_image_and_cve_database(tmp_path):
    now = datetime.now(timezone.utc)
    write(tmp_path, "trivy-version", {"Version":"0.76.2", "VulnerabilityDB": {
        "UpdatedAt":(now-timedelta(hours=1)).isoformat(), "NextUpdate":(now+timedelta(hours=1)).isoformat(),
    }})
    image_id = "sha256:" + "b" * 64
    (tmp_path / "backend-os.id").write_text(image_id)
    os_result = {"Metadata":{"ImageID":image_id,"OS":{"Family":"debian"}},
                 "Results":[{"Class":"os-pkgs","Packages":[{"Name":"fixture"}]}]}
    write(tmp_path,"backend-os",os_result)
    assert evaluate(tmp_path)["backend-os"]["status"] == "PASS"
    os_result["Results"][0]["Vulnerabilities"] = [
        {"VulnerabilityID":"TEST-ADVISORY","PkgName":"fixture","InstalledVersion":"1","Severity":"HIGH"}]
    write(tmp_path,"backend-os",os_result)
    assert evaluate(tmp_path)["backend-os"]["status"] == "FINDINGS"
    (tmp_path / "backend-os.id").write_text("sha256:" + "c" * 64)
    assert evaluate(tmp_path)["backend-os"]["status"] == "NOT_CHECKED"
