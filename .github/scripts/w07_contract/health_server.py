"""Loopback HTTP failure fixture. Never loads application/payment code."""

import json
import os
import time
from threading import Lock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    redirect_hits = 0
    counter_lock = Lock()

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/redirect-target":
            with Handler.counter_lock:
                Handler.redirect_hits += 1
        if self.path == "/redirect-hit-count":
            body = json.dumps({"count": Handler.redirect_hits}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        mode = os.environ.get("HEALTH_CASE", "ok")
        if mode == "timeout":
            time.sleep(5)
        status = int(mode) if mode.isdigit() else 200
        body = b"ok" if self.path == "/frontend-health" else b'{"status":"ok"}'
        truncated = mode in {"truncated", "incomplete-json-frame"}
        if mode == "truncated":
            body = body[:1]
        if mode == "badbody":
            body = b"wrong endpoint"
        if mode == "redirect":
            status = 302
        if self.headers.get("Host") != "healthcheck.railway.app":
            status = 400
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "/redirect-target")
        self.send_header("Content-Length", "99" if truncated else str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


if __name__ == "__main__":
    time.sleep(float(os.environ.get("HEALTH_START_DELAY", "0")))
    server = ThreadingHTTPServer(("127.0.0.1", int(os.environ["HEALTH_PORT"])), Handler)
    server.daemon_threads = True
    server.serve_forever()
