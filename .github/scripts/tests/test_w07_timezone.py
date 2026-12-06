"""Fail closed on cross-upgrade clock and historical OTP drift."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from w07_fixture import fixture, CONTEXT
from w07_timezone_contract import validate


class TimezoneContract(unittest.TestCase):
    def test_malformed_hashes_replaced_in_all_profiles_are_rejected(self):
        bad_values = (
            "z" * 64,
            ["a"] * 64,
            "a" * 63,
            "a" * 65,
            "A" * 64,
            "a" * 64 + "\n",
            None,
            64,
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subjects, _ = fixture(root)
            proof = json.loads((root / "timezone-compatibility.json").read_text())
            for bad in bad_values:
                changed = deepcopy(proof)
                for profile in changed["profiles"].values():
                    profile["rows"][0]["otp_hash"] = deepcopy(bad)
                with self.subTest(
                    value_type=type(bad).__name__, value=bad
                ), self.assertRaises(ValueError):
                    validate(changed, subjects["backend"], proof["legacy"], CONTEXT)

    def test_valid_hex_hash_changed_in_each_stage_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subjects, _ = fixture(root)
            proof = json.loads((root / "timezone-compatibility.json").read_text())
            for stage in ("legacy", "candidate", "rollback"):
                changed = deepcopy(proof)
                changed["profiles"][stage]["rows"][0]["otp_hash"] = "b" * 64
                with self.subTest(stage=stage), self.assertRaises(ValueError):
                    validate(changed, subjects["backend"], proof["legacy"], CONTEXT)

    def test_missing_or_tampered_cross_upgrade_evidence_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subjects, _ = fixture(root)
            proof = json.loads((root / "timezone-compatibility.json").read_text())
            validate(proof, subjects["backend"], proof["legacy"], CONTEXT)
            for stage in ("legacy", "candidate", "rollback"):
                changed = deepcopy(proof)
                del changed["profiles"][stage]
                with self.subTest(stage=stage), self.assertRaises(ValueError):
                    validate(changed, subjects["backend"], proof["legacy"], CONTEXT)
            for key in proof["profiles"]["candidate"]["rows"][0]:
                changed = deepcopy(proof)
                del changed["profiles"]["candidate"]["rows"][0][key]
                with self.subTest(key=key), self.assertRaises(ValueError):
                    validate(changed, subjects["backend"], proof["legacy"], CONTEXT)
            for key in ("TZ", "timezone_seconds_west", "schedule_utc", "tzname"):
                changed = deepcopy(proof)
                changed["profiles"]["candidate"][key] = "tampered"
                with self.subTest(key=key), self.assertRaises(ValueError):
                    validate(changed, subjects["backend"], proof["legacy"], CONTEXT)

    def test_matching_but_wrong_utc_profiles_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subjects, _ = fixture(root)
            proof = json.loads((root / "timezone-compatibility.json").read_text())
            for profile in proof["profiles"].values():
                profile["timezone_seconds_west"] = -25200
            with self.assertRaises(ValueError):
                validate(proof, subjects["backend"], proof["legacy"], CONTEXT)

    def test_runtime_does_not_override_legacy_zone(self):
        root = Path(__file__).resolve().parents[3]
        dockerfile = (root / "backend/Dockerfile.commercial").read_text()
        self.assertNotRegex(dockerfile, r"(?m)^ENV .*\bTZ=")
