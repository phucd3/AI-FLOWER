"""Liveness only. No application import, database, proxy or provider access."""

import http.client
import json
import sys


def healthy():
    connection = http.client.HTTPConnection("127.0.0.1", 8000, timeout=2)
    try:
        connection.request(
            "GET", "/health", headers={"Host": "healthcheck.railway.app"}
        )
        response = connection.getresponse()
        if response.status != 200:
            return False
        headers = [(name.lower(), value) for name, value in response.getheaders()]
        lengths = [value for name, value in headers if name == "content-length"]
        if len(lengths) != 1 or any(
            name in {"transfer-encoding", "content-encoding"} for name, _ in headers
        ):
            return False
        length = lengths[0]
        if (
            not length.isascii()
            or not length.isdecimal()
            or not 1 <= int(length) <= 1024
        ):
            return False
        expected = int(length)
        body = response.read(expected + 1)
        return len(body) == expected and json.loads(body).get("status") == "ok"
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return False
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(0 if healthy() else 1)
