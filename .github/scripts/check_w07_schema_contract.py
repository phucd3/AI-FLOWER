"""Verify the frozen W07 rehearsal manifest without touching a database."""
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "backend/migrations"
CONTRACT = MIGRATIONS / "w07_release_contract.json"
sys.path.insert(0, str(ROOT / "backend/tests/integration"))
from commercial_wallet_restore_w06 import STEPS, migration_manifest  # noqa: E402


DEPENDENCIES = (
    ("P2:14/14", "customer_wallet_fundings", "external_payment_receipts"),
    ("W02", "financial_cases", "wallet_transactions", "orders", "payments"),
    ("W03", "driver_wallet_credits", "seller_settlements"),
    ("W04", "external_payment_attempts", "external_payment_receipts"),
    ("W04.1", "driver_wallet_credits", "delivery_jobs", "delivery_events"),
)


def contract():
    p2 = json.loads((MIGRATIONS / "commercial_p2_manifest.json").read_text(encoding="utf-8"))
    if len(p2["steps"]) != 14:
        raise ValueError("Expected all 14 Commercial P2 steps")
    rows = []
    for name, up, down in migration_manifest(p2["steps"]):
        bodies = []
        for direction in ("up", "down"):
            lines = (MIGRATIONS / f"{name}.{direction}.sql").read_text(encoding="utf-8").strip().splitlines()
            if lines[0] != "BEGIN;" or lines[-1] != "COMMIT;":
                raise ValueError("Invalid P2 transaction wrapper")
            bodies.append("\n".join(lines[1:-1]))
        rows.append(dict(id=name, up_sha256=up, down_sha256=down,
                         journal_sha256=sha256("\0".join(bodies).encode("utf-8")).hexdigest()))
    wallet = [
        dict(id=name, up_sha256=up, down_sha256=down, requires=list(deps))
        for (name, up, down), deps in zip(migration_manifest(STEPS), DEPENDENCIES, strict=True)
    ]
    return dict(format=1, canonicalization="UTF-8/LF", deployment_status="BLOCKED",
                p2=dict(baseline=p2["baseline"], schema_revision=p2["schema_revision"], steps=rows),
                wallet_overlay=dict(scope="TEST_ONLY", database_pattern="^flower_w02_[a-z0-9_]+$",
                                    provenance="TEST", steps=wallet))


if __name__ == "__main__":
    actual = contract()
    expected = json.loads(CONTRACT.read_text(encoding="utf-8"))
    if actual != expected:
        raise SystemExit("W07 rehearsal manifest differs from the frozen migration contract")
    print("PASS W07 schema manifest: 14 P2 journal digests and 5 TEST-only migration pairs")
