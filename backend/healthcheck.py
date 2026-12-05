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
        body = response.read(1025)
        return len(body) <= 1024 and json.loads(body).get("status") == "ok"
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return False
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(0 if healthy() else 1)
