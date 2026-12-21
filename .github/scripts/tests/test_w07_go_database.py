"""Bounded exception never waives findings, changed bytes or provenance."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w07_go_database as db
from w07_certification import go_scan
from w07_evidence import file_hash
from w07_fixture import ENV, CONTEXT


NOW = datetime(2026, 12, 10, 2, 5, tzinfo=timezone.utc)
OLD = {"modified": "2026-12-04T21:00:00Z"}


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


def archive(metadata=OLD, extra=None):
    raw = io.BytesIO()
    with ZipFile(raw, "w") as output:
        output.writestr("index/db.json", json.dumps(metadata))
        output.writestr("index/vulns.json", "[]")
        if extra:
            output.writestr(extra, "fixture")
    return raw.getvalue()


class UpstreamPolicy(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.evidence, self.work = self.root / "evidence", self.root / "work"
        self.evidence.mkdir()
        self.work.mkdir()
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {**ENV, "GITHUB_REF_NAME": db.RELEASE_BRANCH}).start()
        patch.object(db, "datetime", Clock).start()

    def provision(self, values=None):
        values = values or [json.dumps(OLD).encode(), archive(), json.dumps(OLD).encode()]
        with patch.object(db, "fetch", side_effect=values) as fetch:
            db.download(self.evidence, self.work)
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         [db.URLS[k] for k in ("before", "archive", "after")])
        self.record = {"db_upstream_sha256": file_hash(self.evidence / "go-db-upstream.json")}

    def validate(self, **kwargs):
        return db.validate(self.evidence, self.record, CONTEXT, now=kwargs.get("now", NOW))

    def mutate_receipt(self, change):
        path = self.evidence / "go-db-upstream.json"
        value = json.loads(path.read_text())
        change(value)
        path.write_text(json.dumps(value))
        self.record["db_upstream_sha256"] = file_hash(path)

    def test_latest_unchanged_old_database_qualifies_with_accurate_timestamp(self):
        self.provision()
        self.assertTrue(self.validate())
        self.assertEqual(json.loads((self.evidence / "go-db-metadata.json").read_text()), OLD)
        self.assertTrue((self.work / "db/index/db.json").is_file())

    def test_receipt_missing_preserves_default_not_exception(self):
        self.record = {}
        self.assertFalse(self.validate())
        self.record = {"db_upstream_sha256": "0" * 64}
        with self.assertRaises(ValueError):
            self.validate()

    def test_expiry_future_and_old_download_fail_closed(self):
        self.provision()
        for moment in (NOW - timedelta(seconds=1), NOW + timedelta(hours=4, seconds=1)):
            with self.subTest(moment=moment), self.assertRaises(ValueError):
                self.validate(now=moment)

    def test_valid_recent_receipt_after_exception_expiry_cannot_exempt(self):
        self.provision()
        self.mutate_receipt(lambda r: r.update(
            started=(db.DEADLINE + timedelta(seconds=1)).isoformat(),
            finished=(db.DEADLINE + timedelta(seconds=1)).isoformat()))
        self.assertFalse(self.validate(now=db.DEADLINE + timedelta(seconds=2)))

    def test_wrong_source_run_policy_or_deadline_is_rejected(self):
        self.provision()
        original = (self.evidence / "go-db-upstream.json").read_bytes()
        changes = (
            lambda r: r["urls"].update(archive="https://example.invalid/vulndb.zip"),
            lambda r: r["context"].update(run_id="999999"),
            lambda r: r.update(branch="codex/unapproved"),
            lambda r: r.update(policy="ignore-age"),
            lambda r: r.update(expires="2099-01-01T00:00:00Z"),
            lambda r: r.update(transport="http"),
            lambda r: r.update(modified="2026-12-01T00:00:00Z"),
        )
        for change in changes:
            (self.evidence / "go-db-upstream.json").write_bytes(original)
            self.mutate_receipt(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.validate()

    def test_receipt_and_every_downloaded_file_are_hash_bound(self):
        self.provision()
        for name in ("go-db-upstream.json", "go-db.zip", "go-db-metadata.json",
                     "go-db-upstream-before.json", "go-db-upstream-after.json"):
            path = self.evidence / name
            raw = path.read_bytes()
            path.write_bytes(raw + b" ")
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.validate()
            path.write_bytes(raw)

    def test_other_branch_cannot_use_stale_modified_exception(self):
        self.provision()
        with patch.dict(os.environ, {"GITHUB_REF_NAME": "codex/other"}):
            self.mutate_receipt(lambda r: r.update(branch="codex/other"))
            self.assertFalse(self.validate())

    def test_changed_upstream_or_archive_is_rejected_without_receipt(self):
        newer = {"modified": "2026-12-05T00:00:00Z"}
        cases = (
            [json.dumps(OLD).encode(), archive(), json.dumps(newer).encode()],
            [json.dumps(OLD).encode(), archive(newer), json.dumps(OLD).encode()],
            [json.dumps(OLD).encode(), archive(extra="../escape"), json.dumps(OLD).encode()],
        )
        for values in cases:
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.provision(values)
            self.assertFalse((self.evidence / "go-db-upstream.json").exists())

    def test_future_metadata_is_rejected_without_receipt(self):
        future = {"modified": (NOW + timedelta(seconds=1)).isoformat()}
        with self.assertRaises(ValueError):
            self.provision([json.dumps(future).encode(), archive(future), json.dumps(future).encode()])
        self.assertFalse((self.evidence / "go-db-upstream.json").exists())

    def test_default48h_and_all_findings_remain_fail_closed(self):
        rows = [{"config": {"scanner_name": "govulncheck", "scanner_version": "v1.10.0",
                 "scan_mode": "source", "scan_level": "symbol", "protocol_version": "v1.0.0",
                 "db_last_modified": OLD["modified"]}},
                {"SBOM": {"go_version": "go1.27.5", "modules": [
                    {"path": "github.com/caddyserver/caddy/v2"},
                    {"path": "stdlib", "version": "go1.27.5"}]}}]
        path = self.root / "go.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in rows))
        with patch("w07_certification.datetime", Clock):
            with self.assertRaises(ValueError):
                go_scan(path, "source")
            go_scan(path, "source", upstream_exception=True)
            path.write_text("\n".join(json.dumps(row) for row in rows +
                                      [{"finding": {"osv": "FIXTURE-ANY-SEVERITY"}}]))
            with self.assertRaises(ValueError):
                go_scan(path, "source", upstream_exception=True)


class CanonicalSnapshot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.evidence, self.work = root / "evidence", root / "work"
        self.evidence.mkdir()
        self.work.mkdir()
        self.now = db.CANONICAL_START + timedelta(minutes=10)
        self.env = {**ENV, "FLOWER_FULL_CERTIFICATION":"1", "FLOWER_GO_CANONICAL_SNAPSHOT":"1",
                    "GITHUB_REF_NAME":db.CANONICAL_BRANCH, "GITHUB_EVENT_NAME":"workflow_dispatch",
                    "GITHUB_ACTOR":"phucd3", "FLOWER_TRIGGERING_ACTOR":"phucd3",
                    "GITHUB_WORKFLOW_REF":db.CANONICAL_WORKFLOW,
                    "GITHUB_WORKFLOW_SHA":CONTEXT["revision"], "FLOWER_CERTIFICATION_SHA":CONTEXT["revision"]}
        self.indices = {"index/modules.json":[{"path":"example.test/module","vulns":[{"id":"GO-2026-1"}]}],
                        "index/vulns.json":[{"id":"GO-2026-1","modified":OLD["modified"]}]}

    def fixture(self, disagree=False, missing_entry=False):
        raw = io.BytesIO()
        with ZipFile(raw,"w") as packed:
            packed.writestr("index/db.json",json.dumps(OLD))
            for name,index in self.indices.items():
                packed.writestr(name,json.dumps([] if disagree else index))
            if not missing_entry:
                packed.writestr("ID/GO-2026-1.json",json.dumps({"id":"GO-2026-1",**OLD}))
        return raw.getvalue()

    def provision(self, fixture=None):
        clock = self.now
        class CanonicalClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock
        payloads = {db.BASE+name:json.dumps(value).encode() for name,value in self.indices.items()}
        payloads.update({db.URLS["before"]:json.dumps(OLD).encode(),
                        db.URLS["archive"]: fixture if fixture is not None else self.fixture()})
        with patch.dict(os.environ,self.env), patch.object(db,"datetime",CanonicalClock), \
             patch.object(db,"fetch",side_effect=lambda url, _:payloads[url]):
            db.download(self.evidence,self.work)
        return {"db_upstream_sha256":file_hash(self.evidence/"go-db-upstream.json")}

    def test_canonical_compares_indices_and_preserves_original_advisory_age(self):
        receipt=self.provision()
        with patch.dict(os.environ,self.env):
            self.assertEqual(db.validate(self.evidence,receipt,CONTEXT,self.now),self.now+timedelta(hours=4))
            self.assertEqual(json.loads((self.evidence/"go-db-metadata.json").read_text()),OLD)
            with self.assertRaises(ValueError):
                db.validate(self.evidence,receipt,CONTEXT,self.now+timedelta(hours=4,seconds=1))

    def test_ref_actor_sha_and_missing_receipt_fail_closed(self):
        receipt=self.provision()
        with patch.dict(os.environ,self.env):
            for key in ("GITHUB_WORKFLOW_SHA","GITHUB_ACTOR","GITHUB_REF_NAME","FLOWER_CERTIFICATION_SHA","FLOWER_TRIGGERING_ACTOR"):
                with self.subTest(key=key), patch.dict(os.environ,{key:"wrong"}), self.assertRaises(ValueError):
                    db.validate(self.evidence,receipt,CONTEXT,self.now)
            (self.evidence/"go-db-upstream.json").unlink()
            with self.assertRaises(ValueError):
                db.validate(self.evidence,{},CONTEXT,self.now)

    def test_disagreeing_index_and_missing_advisory_refused(self):
        with self.assertRaises(ValueError):
            self.provision(self.fixture(disagree=True))
        with self.assertRaises(KeyError):
            self.provision(self.fixture(missing_entry=True))
        self.assertFalse((self.evidence/"go-db-upstream.json").exists())

    def test_tampered_before_index_refused(self):
        receipt=self.provision()
        (self.evidence/"go-db-before-vulns.json").write_text("[]")
        with patch.dict(os.environ,self.env), self.assertRaises(ValueError):
            db.validate(self.evidence,receipt,CONTEXT,self.now)


if __name__ == "__main__":
    unittest.main()
