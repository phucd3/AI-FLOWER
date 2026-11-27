"""Read-only post-deploy smoke for an explicitly supplied HTTPS staging origin."""
import argparse
from html.parser import HTMLParser
from http.client import HTTPSConnection, HTTPException
import json
import os
import re
from urllib.parse import urlsplit


def https_origin(value):
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise argparse.ArgumentTypeError("Use a canonical HTTPS origin") from None
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None
            or url.path or url.query or url.fragment or port == 443 or value != f"https://{url.netloc.lower()}"
            or any(char.isspace() for char in value)):
        raise argparse.ArgumentTypeError("Use a canonical HTTPS origin")
    return value


def staging_media_path(path, *, private):
    pattern = r"/media/delivery_photos/[A-Za-z0-9_-]+\.(?:png|jpg|jpeg|webp)" if private else (
        r"/media/[A-Za-z0-9_-]+\.(?:png|jpg|jpeg|webp)"
    )
    if path and not re.fullmatch(pattern, path):
        raise ValueError("Invalid staging media fixture path")


class BuildAssets(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.assets = set()
        self.feed(body.decode("utf-8", errors="replace"))

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script" and attributes.get("type") == "module":
            path = attributes.get("src")
        elif tag == "link" and attributes.get("rel") == "stylesheet":
            path = attributes.get("href")
        else:
            return
        if path and re.fullmatch(r"/assets/[A-Za-z0-9._-]+", path):
            self.assets.add(path)


def request(origin, path, *, method="GET", headers=None):
    url = urlsplit(origin)
    connection = HTTPSConnection(url.hostname, url.port, timeout=8)
    try:
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        return response.status, dict((key.lower(), value) for key, value in response.getheaders()), response.read(32768)
    finally:
        connection.close()


def smoke(frontend, api, public_media, private_media, *, railway=False, private_photo_id=None, fetch=request):
    def json_response(response, code, field, value=None):
        status, headers, body = response
        if status != code or not headers.get("content-type", "").startswith("application/json"):
            return False
        try:
            data = json.loads(body)
        except (ValueError, UnicodeError, RecursionError):
            return False
        return isinstance(data, dict) and field in data and (value is None or data[field] == value)

    checks = {}
    checks["health"] = json_response(fetch(api, "/health"), 200, "status", "ok")
    checks["ready"] = json_response(fetch(api, "/ready"), 200, "status", "ready")
    checks["api_404"] = json_response(fetch(api, "/api/v1/__release_smoke_missing__"), 404, "detail")
    root, nested = [fetch(frontend, path) for path in ("/", "/seller")]
    assets, nested_assets = [BuildAssets(response[2]).assets for response in (root, nested)]
    checks["spa_refresh"] = bool(assets and assets == nested_assets and all(
        response[0] == 200 and response[1].get("content-type", "").startswith("text/html")
        for response in (root, nested)
    ))
    for extension, mime in ((".js", ("text/javascript", "application/javascript")), (".css", ("text/css",))):
        paths = sorted(path for path in assets if path.endswith(extension))
        checks[f"assets_{extension[1:]}"] = bool(paths) and all(
            status == 200 and headers.get("content-type", "").split(";", 1)[0] in mime
            for status, headers, _ in (fetch(frontend, path) for path in paths)
        )
    if frontend != api:
        request_headers = {"authorization", "content-type", "idempotency-key"}
        status, headers, _ = fetch(api, "/api/v1/orders/checkout", method="OPTIONS", headers={
            "Origin": frontend, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": ", ".join(sorted(request_headers)),
        })
        allowed_methods = {value.strip() for value in headers.get("access-control-allow-methods", "").split(",")}
        allowed_headers = {value.strip().lower() for value in headers.get("access-control-allow-headers", "").split(",")}
        checks["cors_preflight"] = (status in {200, 204} and headers.get("access-control-allow-origin") == frontend
                                    and "POST" in allowed_methods and request_headers <= allowed_headers)
    if railway:
        status, _, body = fetch(frontend, "/frontend-health")
        checks["frontend_health"] = status == 200 and body == b"ok"
        checks["missing_asset"] = fetch(frontend, "/assets/__release_smoke_missing__.js")[0] == 404
        _, headers, _ = fetch(api, "/api/v1/orders/checkout", method="OPTIONS", headers={
            "Origin": "https://cross-origin-smoke.invalid",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, idempotency-key",
        })
        checks["foreign_origin_denied"] = "access-control-allow-origin" not in headers
    if public_media:
        status, headers, body = fetch(api, public_media)
        checks["public_image"] = status == 200 and headers.get("content-type", "").startswith("image/") and bool(body)
    if private_media:
        checks["private_image_denied_by_static_mount"] = fetch(api, private_media)[0] == 404
    if private_photo_id:
        checks["private_image_requires_auth"] = (
            fetch(api, f"/api/v1/delivery-photos/{private_photo_id}/content")[0] in {401, 403}
        )
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-origin", type=https_origin, help="separate approved staging API origin")
    parser.add_argument("--public-media", help="path of the non-sensitive staging image fixture under /media/")
    parser.add_argument("--private-media", help="path of a known existing private staging image fixture")
    parser.add_argument("--private-photo-id", type=int, help="ID of a known private staging image fixture")
    parser.add_argument("--railway", action="store_true", help="verify the same-origin Railway frontend proxy")
    args = parser.parse_args()
    origin = os.environ.get("FLOWER_STAGING_ORIGIN")
    if not origin:
        print(json.dumps({"status": "BLOCKED_EXTERNAL", "code": "STAGING_ORIGIN_MISSING"}))
        return 2
    try:
        origin = https_origin(origin)
        staging_media_path(args.public_media, private=False)
        staging_media_path(args.private_media, private=True)
        if (args.railway and args.api_origin) or (args.private_photo_id is not None and args.private_photo_id < 1):
            raise ValueError("Invalid staging proxy or fixture")
        checks = smoke(origin, args.api_origin or origin, args.public_media, args.private_media,
                       railway=args.railway, private_photo_id=args.private_photo_id)
    except (argparse.ArgumentTypeError, ValueError):
        print(json.dumps({"status": "FAILED", "code": "INVALID_STAGING_CONFIGURATION"}))
        return 1
    except (OSError, HTTPException):
        print(json.dumps({"status": "FAILED", "code": "STAGING_HTTP_OR_TLS_ERROR"}))
        return 1
    if not all(checks.values()):
        status, code, result = "FAILED", "STAGING_CONTRACT_FAILED", 1
    elif not args.public_media or not args.private_media or (args.railway and not args.private_photo_id):
        status, code, result = "BLOCKED_EXTERNAL", "STAGING_MEDIA_FIXTURES_MISSING", 2
    else:
        status, code, result = "VERIFIED_READ_ONLY", "STAGING_HTTP_CONTRACT", 0
    print(json.dumps({"status": status, "code": code, "checks": checks}))
    return result


if __name__ == "__main__":
    raise SystemExit(main())
