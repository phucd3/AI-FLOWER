from http.client import HTTPConnection
from pathlib import Path
import socket, sys, time
import base64
import os

port, runtime = (int(sys.argv[1]), sys.argv[2])


def request(port, path, method="GET", body=None):
    c = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        c.request(
            method, path, body=body, headers={"Host": "certification.example.invalid"}
        )
        res = c.getresponse()
        return (res.status, res.read(), {k.lower(): v for k, v in res.getheaders()})
    finally:
        c.close()


for i in range(25):
    try:
        if not request(port, "/frontend-health")[:2] == (200, b"ok"):
            raise RuntimeError("Runtime contract failed")
        break
    except OSError:
        time.sleep(0.4)
else:
    raise RuntimeError(f"Caddy failed to start at fixture port {port}")
status, body, headers = request(port, "/")
if not (status == 200 and b'id="root"' in body):
    raise RuntimeError("Runtime contract failed")
for h, v in {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "content-security-policy": "frame-ancestors 'none'; base-uri 'self'",
    "strict-transport-security": "max-age=31536000",
    "referrer-policy": "strict-origin-when-cross-origin",
}.items():
    if not headers[h] == v:
        raise RuntimeError(h)
if runtime == "academic":
    for page in ("/mis-demo.html", "/ecommerce-demo.html"):
        if not request(port, page)[0] == 200:
            raise RuntimeError("Runtime contract failed")
else:
    if (
        not headers["permissions-policy"]
        == "geolocation=(self), camera=(), microphone=()"
    ):
        raise RuntimeError("Runtime contract failed")
    if not headers["x-robots-tag"] == "noindex, nofollow":
        raise RuntimeError("Runtime contract failed")
    if not request(port, "/missing-static.js")[0] == 404:
        raise RuntimeError("Runtime contract failed")
    if not request(port, "/mis-demo.html")[0] == 404:
        raise RuntimeError("Runtime contract failed")
    if not request(port, "/account")[0] == 200:
        raise RuntimeError("Runtime contract failed")
    if not request(port, "/unregistered-fixture")[0] == 404:
        raise RuntimeError("Runtime contract failed")
if not request(port, "/api/v1/storefront-mode")[:2] == (
    200,
    b'{"demo_read_only":true}',
):
    raise RuntimeError("Runtime contract failed")
if not request(port, "/media/fixture.txt")[:2] == (200, b"fixture-media"):
    raise RuntimeError("Runtime contract failed")
if not request(port, "/ready")[:2] == (200, b'{"status":"ready"}'):
    raise RuntimeError("Runtime contract failed")
with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
    nonce = base64.b64encode(os.urandom(16))
    sock.sendall(
        b"GET /api/v1/review-fixture/websocket HTTP/1.1\r\nHost: certification.example.invalid\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: "
        + nonce
        + b"\r\n\r\n"
    )
    with sock.makefile("rb") as resp:
        if not resp.readline().startswith(b"HTTP/1.1 101"):
            raise RuntimeError("Runtime contract failed")
        while resp.readline() not in [b"\r\n", b""]:
            pass
        if not resp.read(4) == b"\x81\x02ok":
            raise RuntimeError("Runtime contract failed")
for target in (
    "/",
    "/wallet",
    "/assets/fixture.js",
    "/media/fixture.txt",
    "/api/v1/storefront-mode",
    "/api/v1/orders/checkout",
):
    status, _, headers = request(8080, target)
    if not (
        status == 503
        and headers["retry-after"] == "60"
        and (headers["cache-control"] == "no-store")
    ):
        raise RuntimeError(target)
for target in ("/health", "/ready"):
    if not request(8080, target)[:2] == (200, b'{"status":"ready"}'):
        raise RuntimeError("Runtime contract failed")
if not request(8080, "/frontend-health")[:2] == (200, b"ok"):
    raise RuntimeError("Runtime contract failed")
for incoming_port in (8080, 8081):
    response = request(
        incoming_port, "/api/v1/payments/payos/webhook", "POST", b'{"fixture":"retry"}'
    )
    if not (
        response[:2] == (503, b"fixture-retry") and response[2]["retry-after"] == "60"
    ):
        raise RuntimeError("Runtime contract failed")
print(
    f"PASS {runtime}: exact archived command, real dual Caddy listener, health/readiness, hold headers, callback forwarding and retry, app SPA/API/media/WebSocket"
)
