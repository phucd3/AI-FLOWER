"""Fail-closed contracts for W07 artifacts. Never contacts a payment provider."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))

def go_scan(path, mode):
    content = Path(path).read_text(encoding="utf-8-sig").strip()
    events = []
    decoder = json.JSONDecoder()
    while content:
        event, end = decoder.raw_decode(content)
        events.append(event)
        content = content[end:].lstrip()
    configs = [event["config"] for event in events if "config" in event]
    if len(configs) != 1 or any("finding" in event for event in events):
        raise ValueError("Incomplete or vulnerable Go scan")
    config = configs[0]
    if (config["scanner_name"], config["scanner_version"], config["scan_mode"]) != (
            "govulncheck", "v1.10.0", mode):
        raise ValueError("Unexpected Go scanner")
    if not any(event.get("SBOM", {}).get("modules") for event in events):
        raise ValueError("Missing Go module scan inventory")
    modified = datetime.fromisoformat(config["db_last_modified"].replace("Z", "+00:00"))
    if not 0 <= (datetime.now(timezone.utc)-modified).total_seconds() <= 172800:
        raise ValueError("Stale Go vulnerability database")


def require_jobs(results):
    expected = {"secret-scan", "backend-unit", "regression"}
    if set(results) != expected or any(result != "success" for result in results.values()):
        raise ValueError("Every mandatory prerequisite must succeed")


def image_scan(report, inventory, database, now=None):
    now = now or datetime.now(timezone.utc)
    db = database["VulnerabilityDB"]
    updated = datetime.fromisoformat(db["UpdatedAt"].replace("Z", "+00:00"))
    deadline = datetime.fromisoformat(db["NextUpdate"].replace("Z", "+00:00"))
    if not updated <= now <= deadline or (now-updated).total_seconds() > 86400:
        raise ValueError("CVE database missing, stale or from the future")
    metadata = report["Metadata"]
    if metadata["ImageID"] != inventory["config_digest"] or metadata["DiffIDs"] != inventory["diff_ids"]:
        raise ValueError("Security evidence belongs to another image")
    if metadata["OS"].get("EOSL"):
        raise ValueError("End-of-life image OS")
    results = report["Results"]
    if not any(result.get("Class") == "os-pkgs" and result.get("Packages") for result in results):
        raise ValueError("Missing OS inventory")
    if not any(result.get("Class") == "lang-pkgs" and result.get("Packages") for result in results):
        raise ValueError("Missing application dependency inventory")
    if any(result.get("Vulnerabilities") or result.get("Secrets") or result.get("Misconfigurations")
           for result in results):
        raise ValueError("Unresolved image security findings")


def sbom_matches(bom, inventory):
    components = bom.get("components")
    if bom.get("bomFormat") != "CycloneDX" or not isinstance(components, list) or not components:
        raise ValueError("Missing SBOM components")
    # Trivy encodes the image config digest in the root BOM component.
    root = bom["metadata"]["component"]
    ids = [item["value"] for item in root.get("properties", [])
           if item.get("name") == "aquasecurity:trivy:ImageID"]
    if ids != [inventory["config_digest"]]:
        raise ValueError("SBOM identity mismatch")


def verify_manifest(raw, digest, inventory):
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest) or "sha256:"+sha256(raw).hexdigest() != digest:
        raise ValueError("Registry manifest digest mismatch")
    manifest = json.loads(raw)
    if manifest.get("schemaVersion") != 2 or manifest["config"]["digest"] != inventory["config_digest"]:
        raise ValueError("Registry config mismatch")
    if len(manifest["layers"]) != inventory["layers"] or not manifest["layers"]:
        raise ValueError("Registry layer count mismatch")
    if any(not re.fullmatch(r"sha256:[a-f0-9]{64}", item["digest"]) or item["size"] <= 0
           for item in manifest["layers"]):
        raise ValueError("Invalid registry layer descriptors")
    return manifest


def verify_pair(directory, revision, *, post=False):
    directory = Path(directory)
    policy = load(directory/"rc-policy.json")
    if set(policy) != {"npm", "pip", "backend-os", "frontend-os"} or any(
        row.get("status") != "PASS" for row in policy.values()
    ):
        raise ValueError("Dependency policy did not pass")
    if load(directory/"npm-audit.json")["metadata"]["vulnerabilities"]["total"] != 0:
        raise ValueError("Unresolved npm dependency findings")
    database = load(directory/"trivy-version.json")
    for component in ("backend", "frontend"):
        inventory = load(directory/f"{component}-content.json")
        if inventory["revision"] != revision or inventory["platform"] != "linux/amd64" or inventory["status"] != "PASS":
            raise ValueError("Artifact provenance mismatch")
        image_scan(load(directory/f"{component}-full.json"), inventory, database)
        sbom_matches(load(directory/f"{component}-sbom.json"), inventory)
        secret = load(directory/f"{component}-secrets.json")
        if secret != {"status": "PASS", "config_digest": inventory["config_digest"], "findings": 0}:
            raise ValueError("Missing image secret scan")
    if not post:
        for name in ("source", "binary"):
            if (directory/f"go-{name}.exit").read_text().strip() != "0":
                raise ValueError("Go vulnerability scan failed")
            go_scan(directory/f"go-{name}.jsonl", name)
        runtime = load(directory/"runtime-contract.json")
        if (runtime.get("status") != "PASS" or runtime.get("uid") != 10001 or
                runtime.get("listeners") != [8080, 8081] or not runtime.get("graceful_shutdown")):
            raise ValueError("Runtime contract incomplete")
        bindings = load(directory/"w07-image-bindings.json")
        for component in ("backend", "frontend"):
            if runtime[component] != bindings[component]:
                raise ValueError("Runtime contract belongs to another build")
        p2 = load(directory/"p2-contract.json")
        if p2 != {"status": "PASS", "backend": runtime["backend"], "p2_steps": 14,
                  "wallet_overlay": False, "demo_write_denied": True, "recovery_callback_retry": True}:
            raise ValueError("P2 compatibility contract incomplete")
    return {"status": "PASS", "revision": revision, "phase": "post-pull" if post else "pre-publish"}


if __name__ == "__main__":
    try:
        result = verify_pair(sys.argv[1], sys.argv[2], post="--post" in sys.argv[3:])
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        raise SystemExit("W07 certification BLOCKED ("+type(error).__name__+")") from None
    print(json.dumps(result))
