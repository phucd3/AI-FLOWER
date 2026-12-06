"""Runtime invariants and health failures; no application/provider access."""

from pathlib import Path
import importlib.util
from unittest.mock import MagicMock, patch
import json
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


class HardenedDockerfiles(unittest.TestCase):
    def test_build_context_includes_probe_and_complete_manifest(self):
        content = (ROOT / "backend/Dockerfile.commercial.dockerignore").read_text()
        for required in ("!healthcheck.py", "!migrations/commercial_p2_manifest.json"):
            self.assertIn(required, content)
        self.assertIn("!healthcheck.sh", (ROOT / "frontend/.dockerignore").read_text())

    def test_backend_default_uid_and_liveness(self):
        content = (ROOT / "backend/Dockerfile.commercial").read_text()
        self.assertIn("USER 10001:10001", content)
        self.assertIn(
            "HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --retries=3",
            content,
        )
        self.assertIn("aiflower-healthcheck.py", content)

    def test_frontend_liveness_is_explicit(self):
        content = (ROOT / "frontend/Dockerfile").read_text()
        self.assertIn("USER 10001:10001", content)
        self.assertIn(
            "HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --retries=3",
            content,
        )
        self.assertIn("aiflower-frontend-healthcheck", content)


class BackendLiveness(unittest.TestCase):
    def test_ci04_cannot_strip_proof_or_replace_rollback(self):
        import sys
        from copy import deepcopy

        sys.path.insert(0, str(ROOT / ".github/scripts"))
        from w07_certification import ci04_contract
        from w07_fixture import fixture, CONTEXT

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subjects, _ = fixture(root)
            proof = json.loads((root / "ci04-health-volume.json").read_text())
            for key in (
                "health_config",
                "rollback_subject",
                "rollback_reference",
                "synthetic_media",
            ):
                changed = deepcopy(proof)
                del changed[key]
                with self.subTest(key=key), self.assertRaises((ValueError, KeyError)):
                    ci04_contract(changed, subjects, CONTEXT)
            changed = deepcopy(proof)
            changed["rollback_subject"]["config_digest"] = "sha256:" + "0" * 64
            with self.assertRaisesRegex(ValueError, "rollback artifact"):
                ci04_contract(changed, subjects, CONTEXT)
            changed = deepcopy(proof)
            changed["synthetic_media"]["fresh"]["before"]["directories"] = {}
            with self.assertRaisesRegex(ValueError, "directory inventory"):
                ci04_contract(changed, subjects, CONTEXT)

    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "ci04_healthcheck", ROOT / "backend/healthcheck.py"
        )
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_positive_uses_fixed_loopback_host_and_liveness(self):
        connection = MagicMock()
        response = connection.getresponse.return_value
        response.status = 200
        response.getheaders.return_value = [("Content-Length", "15")]
        response.read.return_value = b'{"status":"ok"}'
        with patch.object(
            self.module.http.client, "HTTPConnection", return_value=connection
        ) as factory:
            self.assertTrue(self.module.healthy())
        factory.assert_called_once_with("127.0.0.1", 8000, timeout=2)
        connection.request.assert_called_once_with(
            "GET", "/health", headers={"Host": "healthcheck.railway.app"}
        )
        connection.close.assert_called_once()

    def test_complete_json_with_truncated_http_length_is_unhealthy(self):
        connection = MagicMock()
        response = connection.getresponse.return_value
        response.status = 200
        response.getheaders.return_value = [("Content-Length", "99")]
        response.read.return_value = b'{"status":"ok"}'
        with patch.object(
            self.module.http.client, "HTTPConnection", return_value=connection
        ):
            self.assertFalse(self.module.healthy())

    def test_error_status_redirect_invalid_body_and_timeout_fail_closed(self):
        for status, body in (
            (404, b"{}"),
            (500, b"{}"),
            (302, b'{"status":"ok"}'),
            (200, b"not json"),
            (200, b"[]"),
            (200, b'{"status":"ready"}'),
            (200, b"x" * 1025),
        ):
            with self.subTest(status=status, body_kind=type(body).__name__):
                connection = MagicMock()
                connection.getresponse.return_value.status = status
                connection.getresponse.return_value.getheaders.return_value = [
                    ("Content-Length", str(len(body)))
                ]
                connection.getresponse.return_value.read.return_value = body
                with patch.object(
                    self.module.http.client, "HTTPConnection", return_value=connection
                ):
                    self.assertFalse(self.module.healthy())
                connection.close.assert_called_once()
        connection = MagicMock()
        connection.request.side_effect = TimeoutError()
        with patch.object(
            self.module.http.client, "HTTPConnection", return_value=connection
        ):
            self.assertFalse(self.module.healthy())
        connection.close.assert_called_once()

    def test_invalid_or_ambiguous_length_is_unhealthy(self):
        for headers in (
            [],
            [("Content-Length", "0")],
            [("Content-Length", "1025")],
            [("Content-Length", "15"), ("content-length", "15")],
            [("Content-Length", "15"), ("Transfer-Encoding", "chunked")],
            [("Content-Length", "15"), ("Content-Encoding", "gzip")],
            [("Content-Length", "-1")],
            [("Content-Length", "abc")],
        ):
            connection = MagicMock()
            response = connection.getresponse.return_value
            response.status = 200
            response.getheaders.return_value = headers
            response.read.return_value = b'{"status":"ok"}'
            with self.subTest(headers=headers), patch.object(
                self.module.http.client, "HTTPConnection", return_value=connection
            ):
                self.assertFalse(self.module.healthy())
            response.read.assert_not_called()

    def test_ci04_matrix_cannot_omit_or_change_controls(self):
        import sys

        sys.path.insert(0, str(ROOT / ".github/scripts"))
        from w07_certification import ci04_contract
        from w07_fixture import fixture, CONTEXT
        from copy import deepcopy

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subjects, _ = fixture(root)
            proof = json.loads((root / "ci04-health-volume.json").read_text())
            ci04_contract(proof, subjects, CONTEXT)
            for key in ("health", "volume"):
                changed = deepcopy(proof)
                changed[key].pop()
                with self.subTest(key=key), self.assertRaises(ValueError):
                    ci04_contract(changed, subjects, CONTEXT)
            for index in range(len(proof["health"])):
                changed = deepcopy(proof)
                changed["health"][index]["status"] = "FAIL"
                with self.subTest(health=index), self.assertRaises(ValueError):
                    ci04_contract(changed, subjects, CONTEXT)
            for index in range(len(proof["volume"])):
                changed = deepcopy(proof)
                changed["volume"][index]["sha256_unchanged"] = False
                with self.subTest(volume=index), self.assertRaises(ValueError):
                    ci04_contract(changed, subjects, CONTEXT)


if __name__ == "__main__":
    unittest.main()
