"""Legacy UTC/OTP compatibility on exact immutable LOCAL/TEST images."""

from datetime import datetime, timedelta, timezone
import json
import re
from pathlib import Path
import secrets
import subprocess

from w07_evidence import export_identity, require

SAMPLES = (
    "2026-12-06T16:59:59",
    "2026-12-06T17:00:00",
    "2026-12-06T23:59:59",
    "2026-12-07T00:00:00",
)
BOOTSTRAP = """import json,os,runpy,sys
request=json.load(sys.stdin); os.environ.update(request['environment']); sys.path.insert(0,'/app')
profile=runpy.run_path('/fixture.py')['profile'](request['prior'])
print(json.dumps(profile,sort_keys=True))
"""


def validate(proof, backend, legacy, context):
    require(
        proof["context"] == context
        and proof["backend"] == backend
        and proof["legacy"] == legacy,
        "Timezone evidence identity differs",
    )
    profiles = proof["profiles"]
    require(
        set(profiles) == {"legacy", "candidate", "rollback"}, "Timezone stages missing"
    )
    original = profiles["legacy"]
    require(
        all(profile == original for profile in profiles.values()),
        "Cross-upgrade/rollback clock or OTP drift",
    )
    require(
        set(original)
        == {"scope", "TZ", "tzname", "timezone_seconds_west", "schedule_utc", "rows"},
        "Timezone profile incomplete",
    )
    require(
        original["scope"] == "SYNTHETIC_NO_DB_NO_PROVIDER"
        and original["TZ"] in (None, "UTC")
        and original["tzname"] == ["UTC", "UTC"]
        and original["timezone_seconds_west"] == 0,
        "W07 runtime UTC default changed",
    )
    require(
        original["schedule_utc"]
        == ["2026-12-07T01:00:00+00:00", "2026-12-07T02:00:00+00:00"],
        "Vietnam delivery calendar changed",
    )
    rows = original["rows"]
    require(
        [row["expiration_utc_naive"] for row in rows] == list(SAMPLES),
        "Timezone boundaries missing",
    )
    expected_fields = {
        "expiration_utc_naive",
        "unix_from_naive",
        "unix_from_aware_utc",
        "otp_hash",
        "prior_otp",
        "expired_at_boundary",
        "business_date",
        "business_windows",
        "session_exp",
        "session_exp_expected",
        "session_valid_before_expiry",
        "session_expired_at_boundary",
        "voucher_at_end_inclusive",
        "voucher_after_end_rejected",
        "financial_utc_naive",
        "receipt_utc",
        "express_sla",
    }
    for row in rows:
        require(set(row) == expected_fields, "Timezone row evidence incomplete")
        expiry = datetime.fromisoformat(row["expiration_utc_naive"]).replace(
            tzinfo=timezone.utc
        )
        require(
            row["unix_from_naive"]
            == row["unix_from_aware_utc"]
            == int(expiry.timestamp()),
            "Legacy OTP epoch drift",
        )
        require(
            row["prior_otp"] == "MATCH"
            and isinstance(row["otp_hash"], str)
            and re.fullmatch(r"[0-9a-f]{64}", row["otp_hash"]) is not None,
            "OTP cross-upgrade verification failed",
        )
        for key in (
            "expired_at_boundary",
            "session_valid_before_expiry",
            "session_expired_at_boundary",
            "voucher_at_end_inclusive",
            "voucher_after_end_rejected",
        ):
            require(row[key] is True, "Expiry boundary failed: " + key)
        require(
            type(row["session_exp"]) is int
            and row["session_exp"]
            == row["session_exp_expected"]
            == int(expiry.timestamp()) + 1800,
            "Session UTC expiry drift",
        )
        local = expiry.astimezone(timezone(timedelta(hours=7)))
        require(row["business_date"] == str(local.date()), "Vietnam midnight changed")
        day = local.replace(hour=0, minute=0, second=0)
        month = day.replace(day=1)
        ends = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
        require(
            row["business_windows"]
            == [x.isoformat() for x in (day, day + timedelta(days=1), month, ends)],
            "Financial day/month boundary drift",
        )
        require(
            row["financial_utc_naive"] == row["expiration_utc_naive"]
            and row["receipt_utc"] == expiry.isoformat(),
            "Financial timestamp drift",
        )
        require(
            row["express_sla"]
            == [
                expiry.replace(tzinfo=None).isoformat(),
                (expiry + timedelta(hours=2)).replace(tzinfo=None).isoformat(),
            ],
            "Express deadline drift",
        )


def record(directory, backend, legacy, context):
    environment = {
        "APP_ENV": "test",
        "JWT_EXPIRE_MINUTES": "30",
        "DATABASE_URL": "sqlite:///:memory:",
        "MEDIA_ROOT": "/tmp/timezone-fixture",
        "JWT_SECRET": secrets.token_urlsafe(48),
        "DELIVERY_OTP_SECRET": secrets.token_urlsafe(48),
        "DELIVERY_OTP_LEGACY_SECRET": secrets.token_urlsafe(48),
    }
    fixture = Path(__file__).resolve().parent / "w07_contract/timezone_fixture.py"

    def observe(subject, prior):
        require(
            export_identity(subject["daemon_id"], subject["revision"]) == subject,
            "Timezone image identity changed",
        )
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-i",
                "--pull",
                "never",
                "--network",
                "none",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--cpus",
                "1",
                "--memory",
                "512m",
                "--pids-limit",
                "80",
                "--tmpfs",
                "/tmp:rw,nosuid,nodev,size=16m",
                "--mount",
                f"type=bind,source={fixture},target=/fixture.py,readonly",
                "--entrypoint",
                "python",
                subject["daemon_id"],
                "-B",
                "-c",
                BOOTSTRAP,
            ],
            input=json.dumps({"environment": environment, "prior": prior}).encode(),
            capture_output=True,
            timeout=45,
        )
        require(result.returncode == 0, "Timezone synthetic fixture failed")
        return json.loads(result.stdout)

    original = observe(legacy, {})
    old_hashes = {
        row["expiration_utc_naive"]: row["otp_hash"] for row in original["rows"]
    }
    candidate = observe(backend, old_hashes)
    new_hashes = {
        row["expiration_utc_naive"]: row["otp_hash"] for row in candidate["rows"]
    }
    rollback = observe(legacy, new_hashes)
    proof = {
        "context": context,
        "backend": backend,
        "legacy": legacy,
        "profiles": {"legacy": original, "candidate": candidate, "rollback": rollback},
    }
    path = Path(directory) / "timezone-compatibility.json"
    # Retain a sanitized rejected profile as reproduction; never return PASS.
    path.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
    validate(proof, backend, legacy, context)
    print(
        "PASS legacy UTC / OTP cross-upgrade and rollback; VN day, session, voucher, financial clocks"
    )
