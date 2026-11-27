"""Protect any pytest invocation that includes database integration tests."""

from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest


TEST_ROOT = Path(__file__).resolve().parent
INTEGRATION_ROOT = TEST_ROOT / "integration"


def _includes_integration_tests(args) -> bool:
    if not args:
        return True
    for value in args:
        candidate = Path(str(value).split("::", 1)[0])
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved == TEST_ROOT or resolved == INTEGRATION_ROOT:
            return True
        if resolved.is_dir() and resolved in TEST_ROOT.parents:
            return True
        if INTEGRATION_ROOT in resolved.parents:
            return True
    return False


def pytest_sessionstart(session):
    if not _includes_integration_tests(session.config.args):
        return
    if os.environ.get("APP_ENV", "").strip().lower() != "integration-test":
        raise pytest.UsageError(
            "integration tests refused: isolated integration target guard is required"
        )

    sys.path.insert(0, str(INTEGRATION_ROOT))
    from safety import UnsafeIntegrationTarget, install_write_guard, verify_target

    try:
        verify_target()
        from app.database import engine
        from app.schema_upgrade import verify_schema_ready

        install_write_guard(engine)
        verify_schema_ready()
    except UnsafeIntegrationTarget:
        raise pytest.UsageError(
            "integration tests refused: disposable target identity could not be verified"
        ) from None
    except Exception as exc:
        raise pytest.UsageError(
            f"integration tests refused: schema readiness check failed ({type(exc).__name__})"
        ) from None
