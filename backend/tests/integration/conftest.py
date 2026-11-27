"""Integration suite fails closed before collection, setup, or cleanup."""

import os
import socket
import threading
import time

import pytest

from safety import verify_target


@pytest.fixture(scope="session", autouse=True)
def local_guarded_api_server():
    """Run the API in-process so integration tokens and API share test settings."""
    if os.environ.get("TEST_API_URL"):
        yield
        return

    import uvicorn
    from app.main import app

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="critical", access_log=False,
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    previous_url = os.environ.get("TEST_API_URL")
    os.environ["TEST_API_URL"] = f"http://127.0.0.1:{port}"
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            if not thread.is_alive():
                raise RuntimeError("guarded integration API server exited before startup")
            time.sleep(0.05)
        if not server.started:
            raise RuntimeError("guarded integration API server did not become ready")
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        if previous_url is None:
            os.environ.pop("TEST_API_URL", None)
        else:
            os.environ["TEST_API_URL"] = previous_url


@pytest.fixture(autouse=True)
def verified_integration_target_before_each_test():
    """Recheck container and connected DB identity before test setup/body/teardown."""
    verify_target()
