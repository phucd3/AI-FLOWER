from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import hashlib
import threading


def serve(port, handler):
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()


class Base(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def send(self, status, body=b"", headers=None):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


class AppFixture(Base):

    def do_POST(self):
        if not self.path == "/api/v1/payments/payos/webhook":
            raise RuntimeError("Runtime contract failed")
        if not self.headers["X-Commercial-Proxy-Key"] == "proxy-contract-test":
            raise RuntimeError("Runtime contract failed")
        if (
            not self.rfile.read(int(self.headers["Content-Length"]))
            == b'{"fixture":"retry"}'
        ):
            raise RuntimeError("Runtime contract failed")
        self.send(503, b"fixture-retry", {"Retry-After": "60"})

    def do_GET(self):
        if self.path == "/api/v1/review-fixture/websocket":
            nonce = (
                self.headers["Sec-WebSocket-Key"]
                + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
            )
            accept = base64.b64encode(hashlib.sha1(nonce.encode()).digest()).decode()
            self.send_response(101)
            self.send_header("Connection", "Upgrade")
            self.send_header("Upgrade", "websocket")
            self.send_header("Sec-WebSocket-Accept", accept)
            self.end_headers()
            self.wfile.write(b"\x81\x02ok")
            self.close_connection = True
        elif self.path == "/api/v1/storefront-mode":
            correct = (
                self.headers.get("X-Commercial-Proxy-Key") == "proxy-contract-test"
                and self.headers.get("X-Forwarded-Proto") == "https"
            )
            self.send(200 if correct else 403, b'{"demo_read_only":true}')
        elif self.path == "/media/fixture.txt":
            self.send(200, b"fixture-media")
        elif self.path in ("/health", "/ready"):
            self.send(200, b'{"status":"ready"}')
        else:
            self.send(404)


serve(8000, AppFixture)
