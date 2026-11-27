import argparse

import pytest

import verify_staging as staging


@pytest.mark.parametrize("value", ["http://app.example", "https://user@app.example", "https://app.example/path"])
def test_staging_origin_rejects_insecure_or_ambiguous_target(value):
    with pytest.raises(argparse.ArgumentTypeError):
        staging.https_origin(value)


def test_missing_origin_blocks_before_network(monkeypatch, capsys):
    monkeypatch.delenv("FLOWER_STAGING_ORIGIN", raising=False)
    monkeypatch.setattr("sys.argv", ["verify_staging.py"])
    monkeypatch.setattr(staging, "smoke", lambda *args: pytest.fail("unexpected network"))
    assert staging.main() == 2
    assert "STAGING_ORIGIN_MISSING" in capsys.readouterr().out


@pytest.mark.parametrize("allow_checkout_idempotency", [True, False])
def test_smoke_contract_checks_origin_assets_and_media(allow_checkout_idempotency):
    frontend, api = "https://app.example.invalid", "https://api.example.invalid"
    shell = b'<script type="module" src="/assets/index.js"></script><link rel="stylesheet" href="/assets/index.css">'

    def fetch(origin, path, *, method="GET", headers=None):
        if origin == frontend:
            if path in {"/", "/seller"}:
                return 200, {"content-type": "text/html"}, shell
            if path == "/assets/index.js":
                return 200, {"content-type": "application/javascript"}, b"module"
            if path == "/assets/index.css":
                return 200, {"content-type": "text/html"}, b"unexpected SPA fallback"
        assert origin == api
        if method == "OPTIONS":
            assert headers["Origin"] == frontend and "idempotency-key" in headers["Access-Control-Request-Headers"]
            allowed = "Authorization, Content-Type" + (", Idempotency-Key" if allow_checkout_idempotency else "")
            return 204, {"access-control-allow-origin": frontend, "access-control-allow-methods": "POST",
                         "access-control-allow-headers": allowed}, b""
        if path == "/media/sample.png":
            return 200, {"content-type": "image/png"}, b"fixture"
        if path == "/media/delivery_photos/private.png":
            return 404, {}, b""
        return {
            "/health": (200, {"content-type": "application/json"}, b'{"status":"ok"}'),
            "/ready": (200, {"content-type": "application/json"}, b'{"status":"ready"}'),
            "/api/v1/__release_smoke_missing__": (404, {"content-type": "application/json"}, b'{"detail":"Not Found"}'),
        }[path]

    results = staging.smoke(frontend, api, "/media/sample.png", "/media/delivery_photos/private.png", fetch=fetch)
    failures = {"assets_css"} if allow_checkout_idempotency else {"assets_css", "cors_preflight"}
    assert {name for name, passed in results.items() if not passed} == failures
    assert results["public_image"] and results["private_image_denied_by_static_mount"]


def test_railway_smoke_detects_spa_masking_and_cross_origin_access():
    origin = "https://staging.example.invalid"
    shell = b'<script type="module" src="/assets/app.js"></script><link rel="stylesheet" href="/assets/app.css">'

    def fetch(url, path, *, method="GET", headers=None):
        assert url == origin
        if method == "OPTIONS":
            assert headers["Origin"] == "https://cross-origin-smoke.invalid"
            return 200, {"access-control-allow-origin": "*"}, b""
        return {
            "/health": (200, {"content-type": "application/json"}, b'{"status":"ok"}'),
            "/ready": (200, {"content-type": "application/json"}, b'{"status":"ready"}'),
            "/api/v1/__release_smoke_missing__": (404, {"content-type": "application/json"}, b'{"detail":"Not Found"}'),
            "/": (200, {"content-type": "text/html"}, shell),
            "/seller": (200, {"content-type": "text/html"}, shell),
            "/assets/app.js": (200, {"content-type": "text/javascript"}, b"module"),
            "/assets/app.css": (200, {"content-type": "text/css"}, b"body {}"),
            "/frontend-health": (200, {}, b"ok"),
            "/assets/__release_smoke_missing__.js": (200, {"content-type": "text/html"}, shell),
            "/api/v1/delivery-photos/7/content": (401, {}, b""),
        }[path]

    checks = staging.smoke(origin, origin, None, None, railway=True, private_photo_id=7, fetch=fetch)
    assert {name for name, passed in checks.items() if not passed} == {"missing_asset", "foreign_origin_denied"}
    assert checks["private_image_requires_auth"]
