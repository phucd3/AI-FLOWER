"""Offline tests for integration/safety.py guard logic.

These tests exercise only the pure-Python verification logic of the guard —
they do NOT connect to any database, run any migration, create any container,
or bypass any safety check.  They work by injecting environment variables and
patching the Docker subprocess call with controlled fake output.

Sprint 17A — authored to satisfy B-03 / guard-review pre-condition.
"""

from __future__ import annotations

import json
import os
import sys
import types
import importlib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Make safety importable without a live DB.
# ---------------------------------------------------------------------------
INTEGRATION_ROOT = Path(__file__).resolve().parent / "integration"
if str(INTEGRATION_ROOT) not in sys.path:
    sys.path.insert(0, str(INTEGRATION_ROOT))

import safety  # noqa: E402 – must come after sys.path tweak
from safety import (  # noqa: E402
    EXPECTED_TASK,
    UnsafeIntegrationTarget,
    _inspect_container,
    install_write_guard,
    verify_target,
    WRITE_SQL,
    is_write_statement,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

VALID_DB_NAME = "ai_flower_it_sprint17"
VALID_URL = f"postgresql+psycopg://flowerai_test@127.0.0.1:15432/{VALID_DB_NAME}"
VALID_CONTAINER_ID = "abc123def456" * 3  # 36-char fake SHA

_VALID_MOUNTS: str = json.dumps([])
_VALID_TMPFS: str = json.dumps({"/var/lib/postgresql/data": "rw,noexec,nosuid,size=65536k"})
_VALID_BINDINGS: str = json.dumps({"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "15432"}]})
_VALID_PUBLISHED: str = json.dumps({"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "15432"}]})


def _docker_stdout(
    container_id: str = VALID_CONTAINER_ID,
    running: str = "true",
    environment: str = "integration-test",
    task: str = "sprint17",
    image: str = "pgvector/pgvector:pg16",
    mounts: str = _VALID_MOUNTS,
    tmpfs: str = _VALID_TMPFS,
    bindings: str = _VALID_BINDINGS,
    published: str = _VALID_PUBLISHED,
) -> str:
    return f"{container_id}|{running}|{environment}|{task}|{image}|{mounts}|{tmpfs}|{bindings}|{published}"


def _base_env(
    app_env: str = "integration-test",
    db_name: str = VALID_DB_NAME,
    database_url: str = VALID_URL,
    test_database_url: str = VALID_URL,
    container_id: str = VALID_CONTAINER_ID,
) -> dict:
    return {
        "APP_ENV": app_env,
        "AI_FLOWER_IT_DB_NAME": db_name,
        "DATABASE_URL": database_url,
        "TEST_DATABASE_URL": test_database_url,
        "AI_FLOWER_IT_CONTAINER_ID": container_id,
    }


def _fake_psycopg_connect(expected_name: str = VALID_DB_NAME):
    """Return a context-manager mock that returns the correct live identity."""
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = (expected_name, "flowerai_test", "flowerai_test")
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=conn)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


def _patch_all(env_overrides: dict | None = None, docker_stdout: str | None = None):
    """Return a context stack that patches env, docker subprocess, and psycopg."""
    env = _base_env(**(env_overrides or {})) if isinstance(env_overrides, dict) else _base_env()
    if env_overrides and not isinstance(env_overrides, dict):
        env = env_overrides  # caller passed a full mapping

    docker_out = docker_stdout if docker_stdout is not None else _docker_stdout()

    completed = MagicMock()
    completed.stdout = docker_out

    return (
        patch.dict(os.environ, env, clear=False),
        patch("safety.subprocess.run", return_value=completed),
        patch("safety._connect_postgres", return_value=_fake_psycopg_connect()),
    )


# ---------------------------------------------------------------------------
# 1. EXPECTED_TASK constant — must be "sprint17"
# ---------------------------------------------------------------------------

class TestExpectedTaskConstant:
    def test_expected_task_is_sprint17(self):
        """EXPECTED_TASK must be updated from 'sprint16' to 'sprint17'."""
        assert EXPECTED_TASK == "sprint17", (
            f"EXPECTED_TASK is '{EXPECTED_TASK}' — must be 'sprint17' for Sprint 17A. "
            "Update safety.py line 29."
        )


# ---------------------------------------------------------------------------
# 2. WRITE_SQL regex coverage
# ---------------------------------------------------------------------------

class TestWriteSQLRegex:
    @pytest.mark.parametrize("stmt", [
        "INSERT INTO users VALUES (1)",
        "  insert into orders (id) values (1)",
        "\n\t  INSERT INTO users VALUES (1)",
        "\r\n  UPDATE products SET price=1",
        "UPDATE products SET price=1",
        "DELETE FROM sessions",
        "\n\nDELETE FROM sessions",
        "TRUNCATE orders CASCADE",
        "CREATE TABLE foo (id INT)",
        "ALTER TABLE bar ADD COLUMN x INT",
        "DROP TABLE baz",
        "COMMENT ON TABLE foo IS 'x'",
        "GRANT SELECT ON foo TO role",
        "REVOKE ALL ON foo FROM role",
        "REINDEX TABLE foo",
        "VACUUM ANALYZE",
        "ANALYZE foo",
        "CALL my_proc()",
        "DO $$ BEGIN END $$",
        "INSERT INTO foo VALUES (1); SELECT 1;",
    ])
    def test_write_sql_matches_write_statements(self, stmt):
        assert WRITE_SQL.match(stmt), f"WRITE_SQL should match: {stmt!r}"

    @pytest.mark.parametrize("stmt", [
        "SELECT 1",
        "SELECT current_database()",
        "  select * from orders",
        "WITH cte AS (SELECT 1) SELECT * FROM cte",
        "EXPLAIN SELECT * FROM foo",
        "EXPLAIN ANALYZE SELECT * FROM foo",
        "SHOW search_path",
        "SET search_path = public",
    ])
    def test_write_sql_does_not_match_read_statements(self, stmt):
        assert not WRITE_SQL.match(stmt), f"WRITE_SQL should NOT match: {stmt!r}"

    @pytest.mark.parametrize("stmt,label", [
        ("-- leading single-line comment\nINSERT INTO users VALUES (1)", "single-line comment"),
        ("/* leading block comment */ UPDATE products SET price=1", "block comment"),
        ("WITH cte AS (SELECT 1) INSERT INTO orders (id) VALUES (1)", "CTE containing INSERT"),
        ("WITH cte AS (SELECT 1) UPDATE products SET price=1", "CTE containing UPDATE"),
        ("WITH cte AS (SELECT 1) DELETE FROM orders", "CTE containing DELETE"),
        ("WITH del AS (DELETE FROM orders RETURNING *) SELECT * FROM del", "mutating CTE with outer SELECT"),
        ("SELECT 1; DELETE FROM orders;", "multi-statement starting with SELECT"),
    ])
    def test_write_sql_unmatched_complex_edge_cases(self, stmt, label):
        r"""Characterize known limitations of prefix regex WRITE_SQL.

        The legacy regex r'^\s*(?:INSERT|...)' matches only statements whose
        first non-whitespace token is a known write keyword.
        Sprint 17A.2 introduced is_write_statement() to handle all these cases.
        """
        assert not WRITE_SQL.match(stmt), (
            f"Expected current WRITE_SQL to NOT match {label!r} due to prefix limitation: {stmt!r}"
        )


class TestIsWriteStatementHardened:
    """Sprint 17A.2 hardened write detection: covers all previously bypassed shapes."""

    @pytest.mark.parametrize("stmt,label", [
        ("INSERT INTO users VALUES (1)", "standard INSERT"),
        ("  insert into orders (id) values (1)", "indented insert"),
        ("\n\t  INSERT INTO users VALUES (1)", "newline and tab indented INSERT"),
        ("\r\n  UPDATE products SET price=1", "CRLF indented UPDATE"),
        ("DELETE FROM sessions", "standard DELETE"),
        ("\n\nTRUNCATE orders CASCADE", "multiline TRUNCATE"),
        ("CREATE TABLE foo (id INT)", "CREATE TABLE"),
        ("ALTER TABLE bar ADD COLUMN x INT", "ALTER TABLE"),
        ("DROP TABLE baz", "DROP TABLE"),
        ("MERGE INTO target USING source ON target.id = source.id WHEN MATCHED THEN UPDATE SET x = 1", "MERGE"),
        ("COPY users TO stdout", "COPY"),
        ("DO $$ BEGIN END $$", "DO block"),
        ("CALL my_procedure()", "CALL procedure"),
        ("REINDEX TABLE foo", "REINDEX"),
        ("VACUUM ANALYZE", "VACUUM ANALYZE"),
        ("GRANT SELECT ON foo TO role", "GRANT"),
        ("REVOKE ALL ON foo FROM role", "REVOKE"),
        ("-- leading single-line comment\nINSERT INTO users VALUES (1)", "comment then INSERT"),
        ("/* leading block comment */ UPDATE products SET price=1", "block comment then UPDATE"),
        ("/* multi\nline\ncomment */\nDELETE FROM orders", "multiline block comment then DELETE"),
        ("(INSERT INTO users VALUES (1))", "parenthesized INSERT"),
        ("( ( ( INSERT INTO users VALUES (1) ) ) )", "nested parenthesized INSERT with whitespace"),
        ("( ( ( UPDATE products SET price=1 ) ) )", "nested parenthesized UPDATE"),
        ("( ( ( DELETE FROM orders ) ) )", "nested parenthesized DELETE"),
        ("WITH cte AS (SELECT 1) INSERT INTO orders (id) VALUES (1)", "CTE containing INSERT"),
        ("WITH cte AS (SELECT 1) UPDATE products SET price=1", "CTE containing UPDATE"),
        ("WITH cte AS (SELECT 1) DELETE FROM orders", "CTE containing DELETE"),
        ("WITH del AS (DELETE FROM orders RETURNING *) SELECT * FROM del", "mutating CTE with outer SELECT"),
        ("SELECT 1; DELETE FROM orders;", "multi-statement with SELECT then DELETE"),
        ("SELECT 1; UPDATE users SET x=1; SELECT 2", "multi-statement with UPDATE in middle"),
        ("SET ROLE postgres", "SET ROLE privilege switch"),
        ("SET SESSION AUTHORIZATION postgres", "SET SESSION AUTHORIZATION"),
        ("RESET ROLE", "RESET ROLE"),
        ("EXPLAIN ANALYZE INSERT INTO users VALUES (1)", "EXPLAIN ANALYZE containing INSERT"),
        ("EXPLAIN ANALYZE DELETE FROM users", "EXPLAIN ANALYZE containing DELETE"),
    ])
    def test_is_write_statement_detects_all_mutations_and_security_statements(self, stmt, label):
        assert is_write_statement(stmt) is True, f"Failed to detect write for {label!r}: {stmt!r}"

    @pytest.mark.parametrize("stmt,label", [
        ("SELECT 1", "simple SELECT"),
        ("SELECT current_database(), current_user", "identity SELECT"),
        ("  select * from orders", "indented select"),
        ("WITH cte AS (SELECT 1) SELECT * FROM cte", "read-only CTE"),
        ("EXPLAIN SELECT * FROM foo", "EXPLAIN without ANALYZE"),
        ("SHOW search_path", "SHOW configuration"),
        ("SET search_path = public", "SET safe configuration"),
        ("-- leading single-line comment\nSELECT 1", "comment then SELECT"),
        ("/* leading block comment */ SELECT 1", "block comment then SELECT"),
        ("SELECT * FROM products WHERE is_deleted = false", "SELECT with column containing 'delete' substring"),
        ("SELECT updated_at FROM orders", "SELECT with column containing 'update' substring"),
        ("( ( ( SELECT 1 ) ) )", "nested parenthesized SELECT"),
        ("SELECT 'INSERT' AS literal", "SELECT containing 'INSERT' in string literal"),
        ("SELECT 'DELETE FROM users' AS query_text", "SELECT containing 'DELETE' in string literal"),
        ('SELECT id AS "delete" FROM orders', "SELECT with quoted identifier named delete"),
    ])
    def test_is_write_statement_preserves_pure_reads(self, stmt, label):
        assert is_write_statement(stmt) is False, f"Falsely classified read as write for {label!r}: {stmt!r}"


# ---------------------------------------------------------------------------
# 3. verify_target — fail-closed conditions
# ---------------------------------------------------------------------------

class TestVerifyTargetFailClosed:

    def _run(self, env_overrides=None, docker_stdout=None):
        env = dict(_base_env())
        if env_overrides:
            env.update(env_overrides)
        out = docker_stdout if docker_stdout is not None else _docker_stdout()
        completed = MagicMock()
        completed.stdout = out
        with patch.dict(os.environ, env, clear=False), \
             patch("safety.subprocess.run", return_value=completed), \
             patch("safety._connect_postgres", return_value=_fake_psycopg_connect()):
            verify_target()

    # --- APP_ENV ---

    def test_wrong_app_env_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="APP_ENV"):
            self._run({"APP_ENV": "production"})

    def test_missing_app_env_raises(self):
        env = dict(_base_env())
        env["APP_ENV"] = ""
        with patch.dict(os.environ, env, clear=False), \
             patch("safety.subprocess.run"), \
             patch("safety._connect_postgres"):
            with pytest.raises(UnsafeIntegrationTarget, match="APP_ENV"):
                verify_target()

    # --- Database name prefix ---

    def test_wrong_db_name_prefix_raises(self):
        bad_url = VALID_URL.replace(VALID_DB_NAME, "production_db")
        with pytest.raises(UnsafeIntegrationTarget, match="database name prefix"):
            self._run({
                "AI_FLOWER_IT_DB_NAME": "production_db",
                "DATABASE_URL": bad_url,
                "TEST_DATABASE_URL": bad_url,
            })

    def test_db_name_without_prefix_raises(self):
        bad_url = VALID_URL.replace(VALID_DB_NAME, "mydb")
        with pytest.raises(UnsafeIntegrationTarget, match="database name prefix"):
            self._run({
                "AI_FLOWER_IT_DB_NAME": "mydb",
                "DATABASE_URL": bad_url,
                "TEST_DATABASE_URL": bad_url,
            })

    # --- URL equality ---

    def test_mismatched_database_and_test_urls_raise(self):
        other_url = VALID_URL.replace("15432", "15433")
        with pytest.raises(UnsafeIntegrationTarget, match="differ"):
            self._run({"TEST_DATABASE_URL": other_url})

    def test_empty_database_url_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="differ"):
            self._run({"DATABASE_URL": ""})

    # --- Driver ---

    def test_wrong_driver_raises(self):
        bad_url = VALID_URL.replace("postgresql+psycopg", "postgresql+psycopg2")
        with pytest.raises(UnsafeIntegrationTarget, match="outside the permitted target"):
            self._run({"DATABASE_URL": bad_url, "TEST_DATABASE_URL": bad_url})

    # --- Non-loopback host ---

    def test_remote_host_raises(self):
        bad_url = VALID_URL.replace("127.0.0.1", "10.0.0.5")
        with pytest.raises(UnsafeIntegrationTarget, match="outside the permitted target"):
            self._run({"DATABASE_URL": bad_url, "TEST_DATABASE_URL": bad_url})

    def test_public_hostname_raises(self):
        bad_url = VALID_URL.replace("127.0.0.1", "db.example.com")
        with pytest.raises(UnsafeIntegrationTarget, match="outside the permitted target"):
            self._run({"DATABASE_URL": bad_url, "TEST_DATABASE_URL": bad_url})

    # --- DB name in URL must match env var ---

    def test_db_name_mismatch_between_url_and_env_raises(self):
        different_name = "ai_flower_it_other"
        different_url = VALID_URL.replace(VALID_DB_NAME, different_name)
        with pytest.raises(UnsafeIntegrationTarget, match="outside the permitted target"):
            self._run({
                "AI_FLOWER_IT_DB_NAME": VALID_DB_NAME,
                "DATABASE_URL": different_url,
                "TEST_DATABASE_URL": different_url,
            })

    # --- Wrong role in URL ---

    def test_wrong_username_raises(self):
        bad_url = VALID_URL.replace("flowerai_test", "postgres")
        with pytest.raises(UnsafeIntegrationTarget, match="outside the permitted target"):
            self._run({"DATABASE_URL": bad_url, "TEST_DATABASE_URL": bad_url})

    # --- Password present in URL ---

    def test_url_with_password_raises(self):
        # Insert a password into the URL
        bad_url = VALID_URL.replace("flowerai_test@", "flowerai_test:hunter2@")
        with pytest.raises(UnsafeIntegrationTarget, match="outside the permitted target"):
            self._run({"DATABASE_URL": bad_url, "TEST_DATABASE_URL": bad_url})

    # --- Missing port ---

    def test_missing_port_raises(self):
        bad_url = f"postgresql+psycopg://flowerai_test@127.0.0.1/{VALID_DB_NAME}"
        with pytest.raises(UnsafeIntegrationTarget, match="outside the permitted target"):
            self._run({"DATABASE_URL": bad_url, "TEST_DATABASE_URL": bad_url})

    # --- Container ID missing ---

    def test_missing_container_id_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="container identity is missing"):
            self._run({"AI_FLOWER_IT_CONTAINER_ID": ""})

    # --- Wrong task label ---

    def test_wrong_task_label_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="not a verified disposable"):
            self._run(docker_stdout=_docker_stdout(task="sprint16"))

    def test_old_sprint_task_label_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="not a verified disposable"):
            self._run(docker_stdout=_docker_stdout(task="sprint15"))

    def test_arbitrary_task_label_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="not a verified disposable"):
            self._run(docker_stdout=_docker_stdout(task="production"))

    # --- Wrong environment label ---

    def test_wrong_environment_label_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="not a verified disposable"):
            self._run(docker_stdout=_docker_stdout(environment="development"))

    # --- Container not running ---

    def test_container_not_running_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="not a verified disposable"):
            self._run(docker_stdout=_docker_stdout(running="false"))

    # --- Wrong image ---

    def test_non_pgvector_image_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="not a verified disposable"):
            self._run(docker_stdout=_docker_stdout(image="postgres:16"))

    # --- Mounts present ---

    def test_volume_mounts_raise(self):
        bad_mounts = json.dumps([{"Type": "volume", "Name": "pgdata", "Destination": "/var/lib/postgresql/data"}])
        with pytest.raises(UnsafeIntegrationTarget, match="not a verified disposable"):
            self._run(docker_stdout=_docker_stdout(mounts=bad_mounts))

    # --- Tmpfs missing data directory ---

    def test_missing_tmpfs_data_dir_raises(self):
        bad_tmpfs = json.dumps({"/tmp": "rw"})
        with pytest.raises(UnsafeIntegrationTarget, match="not a verified disposable"):
            self._run(docker_stdout=_docker_stdout(tmpfs=bad_tmpfs))

    def test_empty_tmpfs_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="not a verified disposable"):
            self._run(docker_stdout=_docker_stdout(tmpfs=json.dumps({})))

    # --- Container ID mismatch between env and docker output ---

    def test_container_id_mismatch_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="not a verified disposable"):
            self._run(
                env_overrides={"AI_FLOWER_IT_CONTAINER_ID": "different_container_id"},
                docker_stdout=_docker_stdout(container_id=VALID_CONTAINER_ID),
            )

    # --- Loopback binding ---

    def test_non_loopback_port_binding_raises(self):
        bad_bindings = json.dumps({"5432/tcp": [{"HostIp": "0.0.0.0", "HostPort": "15432"}]})
        bad_published = json.dumps({"5432/tcp": [{"HostIp": "0.0.0.0", "HostPort": "15432"}]})
        with pytest.raises(UnsafeIntegrationTarget, match="binding does not match"):
            self._run(docker_stdout=_docker_stdout(bindings=bad_bindings, published=bad_published))

    def test_port_binding_mismatch_with_url_raises(self):
        bad_bindings = json.dumps({"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "15999"}]})
        bad_published = json.dumps({"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "15999"}]})
        with pytest.raises(UnsafeIntegrationTarget, match="binding does not match"):
            self._run(docker_stdout=_docker_stdout(bindings=bad_bindings, published=bad_published))

    def test_multiple_port_bindings_raises(self):
        multi = json.dumps({"5432/tcp": [
            {"HostIp": "127.0.0.1", "HostPort": "15432"},
            {"HostIp": "127.0.0.1", "HostPort": "15433"},
        ]})
        with pytest.raises(UnsafeIntegrationTarget, match="one loopback port binding"):
            self._run(docker_stdout=_docker_stdout(bindings=multi, published=multi))

    # --- Incomplete docker output ---

    def test_incomplete_docker_output_raises(self):
        with pytest.raises(UnsafeIntegrationTarget, match="incomplete"):
            self._run(docker_stdout="abc|true|integration-test|sprint17")

    # --- Docker subprocess failure ---

    def test_docker_subprocess_error_raises(self):
        import subprocess
        env = dict(_base_env())
        with patch.dict(os.environ, env, clear=False), \
             patch("safety.subprocess.run", side_effect=subprocess.SubprocessError("denied")), \
             patch("safety._connect_postgres"):
            with pytest.raises(UnsafeIntegrationTarget, match="cannot be verified"):
                verify_target()

    def test_docker_oserror_raises(self):
        env = dict(_base_env())
        with patch.dict(os.environ, env, clear=False), \
             patch("safety.subprocess.run", side_effect=OSError("docker not found")), \
             patch("safety._connect_postgres"):
            with pytest.raises(UnsafeIntegrationTarget, match="cannot be verified"):
                verify_target()

    # --- Live DB identity mismatch ---

    def test_wrong_live_db_name_raises(self):
        wrong_conn = MagicMock()
        wrong_conn.execute.return_value.fetchone.return_value = ("other_db", "flowerai_test", "flowerai_test")
        wrong_cm = MagicMock()
        wrong_cm.__enter__ = MagicMock(return_value=wrong_conn)
        wrong_cm.__exit__ = MagicMock(return_value=False)
        env = dict(_base_env())
        completed = MagicMock()
        completed.stdout = _docker_stdout()
        with patch.dict(os.environ, env, clear=False), \
             patch("safety.subprocess.run", return_value=completed), \
             patch("safety._connect_postgres", return_value=wrong_cm):
            with pytest.raises(UnsafeIntegrationTarget, match="identity does not match"):
                verify_target()

    def test_wrong_live_role_raises(self):
        wrong_conn = MagicMock()
        wrong_conn.execute.return_value.fetchone.return_value = (VALID_DB_NAME, "postgres", "postgres")
        wrong_cm = MagicMock()
        wrong_cm.__enter__ = MagicMock(return_value=wrong_conn)
        wrong_cm.__exit__ = MagicMock(return_value=False)
        env = dict(_base_env())
        completed = MagicMock()
        completed.stdout = _docker_stdout()
        with patch.dict(os.environ, env, clear=False), \
             patch("safety.subprocess.run", return_value=completed), \
             patch("safety._connect_postgres", return_value=wrong_cm):
            with pytest.raises(UnsafeIntegrationTarget, match="identity does not match"):
                verify_target()

    def test_switched_session_user_raises(self):
        wrong_conn = MagicMock()
        wrong_conn.execute.return_value.fetchone.return_value = (VALID_DB_NAME, "flowerai_test", "postgres")
        wrong_cm = MagicMock()
        wrong_cm.__enter__ = MagicMock(return_value=wrong_conn)
        wrong_cm.__exit__ = MagicMock(return_value=False)
        env = dict(_base_env())
        completed = MagicMock()
        completed.stdout = _docker_stdout()
        with patch.dict(os.environ, env, clear=False), \
             patch("safety.subprocess.run", return_value=completed), \
             patch("safety._connect_postgres", return_value=wrong_cm):
            with pytest.raises(UnsafeIntegrationTarget, match="identity does not match"):
                verify_target()

    def test_psycopg_connection_failure_raises(self):
        env = dict(_base_env())
        completed = MagicMock()
        completed.stdout = _docker_stdout()
        with patch.dict(os.environ, env, clear=False), \
             patch("safety.subprocess.run", return_value=completed), \
             patch("safety._connect_postgres", side_effect=Exception("connection refused")):
            with pytest.raises(UnsafeIntegrationTarget, match="identity could not be verified"):
                verify_target()

    # --- Happy path (all checks pass with mocked infra) ---

    def test_valid_configuration_passes(self):
        """verify_target() must not raise when all conditions are satisfied."""
        env = dict(_base_env())
        completed = MagicMock()
        completed.stdout = _docker_stdout()
        with patch.dict(os.environ, env, clear=False), \
             patch("safety.subprocess.run", return_value=completed), \
             patch("safety._connect_postgres", return_value=_fake_psycopg_connect()):
            verify_target()  # must not raise


# ---------------------------------------------------------------------------
# 4. install_write_guard — idempotence and blocking behaviour
# ---------------------------------------------------------------------------

class TestInstallWriteGuard:
    """Sprint 17A.2 hardened guard: validates pool checkout and statement execution."""

    def _make_engine(self):
        """Create an engine instance to attach the guard listeners."""
        from sqlalchemy import create_engine
        return create_engine("sqlite:///:memory:")

    def test_guard_flag_set_after_installation(self):
        engine = self._make_engine()
        assert not getattr(engine, "_ai_flower_it_write_guard", False)
        install_write_guard(engine)
        assert getattr(engine, "_ai_flower_it_write_guard", False) is True

    def test_guard_installed_only_once_is_idempotent(self):
        """Second call to install_write_guard must not duplicate listeners."""
        engine = self._make_engine()
        install_write_guard(engine)
        install_write_guard(engine)
        assert getattr(engine, "_ai_flower_it_write_guard", False) is True
        assert len(engine.pool.dispatch.checkout) == 1
        assert len(engine.dispatch.before_cursor_execute) == 1

    def test_guard_checkout_allows_correct_identity(self):
        engine = self._make_engine()
        install_write_guard(engine)
        checkout_fn = list(engine.pool.dispatch.checkout)[0]

        mock_dbapi = MagicMock()
        mock_cursor = MagicMock()
        mock_dbapi.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = (VALID_DB_NAME, "flowerai_test", "flowerai_test")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            checkout_fn(mock_dbapi, None, None)
            mock_cursor.execute.assert_called_once_with("SELECT current_database(), current_user, session_user")

    def test_guard_checkout_blocks_wrong_database(self):
        engine = self._make_engine()
        install_write_guard(engine)
        checkout_fn = list(engine.pool.dispatch.checkout)[0]

        mock_dbapi = MagicMock()
        mock_cursor = MagicMock()
        mock_dbapi.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = ("wrong_db", "flowerai_test", "flowerai_test")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            with pytest.raises(UnsafeIntegrationTarget, match="unverified database identity"):
                checkout_fn(mock_dbapi, None, None)

    def test_guard_checkout_blocks_wrong_role(self):
        engine = self._make_engine()
        install_write_guard(engine)
        checkout_fn = list(engine.pool.dispatch.checkout)[0]

        mock_dbapi = MagicMock()
        mock_cursor = MagicMock()
        mock_dbapi.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = (VALID_DB_NAME, "postgres", "postgres")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            with pytest.raises(UnsafeIntegrationTarget, match="unverified database identity"):
                checkout_fn(mock_dbapi, None, None)

    def test_guard_checkout_blocks_switched_session_user(self):
        engine = self._make_engine()
        install_write_guard(engine)
        checkout_fn = list(engine.pool.dispatch.checkout)[0]

        mock_dbapi = MagicMock()
        mock_cursor = MagicMock()
        mock_dbapi.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = (VALID_DB_NAME, "flowerai_test", "other_user")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            with pytest.raises(UnsafeIntegrationTarget, match="unverified database identity"):
                checkout_fn(mock_dbapi, None, None)

    def test_guard_checkout_fails_closed_on_connection_error(self):
        engine = self._make_engine()
        install_write_guard(engine)
        checkout_fn = list(engine.pool.dispatch.checkout)[0]

        mock_dbapi = MagicMock()
        mock_cursor = MagicMock()
        mock_dbapi.cursor.return_value = mock_cursor
        mock_cursor.execute.side_effect = Exception("connection reset by peer")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            with pytest.raises(UnsafeIntegrationTarget, match="failed to verify database identity"):
                checkout_fn(mock_dbapi, None, None)

    def test_guard_write_allows_correct_identity(self):
        engine = self._make_engine()
        install_write_guard(engine)
        execute_fn = list(engine.dispatch.before_cursor_execute)[0]

        mock_conn = MagicMock()
        mock_raw = MagicMock()
        mock_conn.connection.driver_connection = mock_raw
        mock_cursor = MagicMock()
        mock_raw.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = (VALID_DB_NAME, "flowerai_test", "flowerai_test")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            execute_fn(mock_conn, None, "INSERT INTO users VALUES (1)", (), None, False)
            mock_cursor.execute.assert_called_once_with("SELECT current_database(), current_user, session_user")

    def test_guard_write_blocks_wrong_database(self):
        engine = self._make_engine()
        install_write_guard(engine)
        execute_fn = list(engine.dispatch.before_cursor_execute)[0]

        mock_conn = MagicMock()
        mock_raw = MagicMock()
        mock_conn.connection.driver_connection = mock_raw
        mock_cursor = MagicMock()
        mock_raw.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = ("wrong_db", "flowerai_test", "flowerai_test")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            with pytest.raises(UnsafeIntegrationTarget, match="blocked SQL write"):
                execute_fn(mock_conn, None, "UPDATE users SET active = 1", (), None, False)

    def test_guard_write_blocks_switched_role(self):
        engine = self._make_engine()
        install_write_guard(engine)
        execute_fn = list(engine.dispatch.before_cursor_execute)[0]

        mock_conn = MagicMock()
        mock_raw = MagicMock()
        mock_conn.connection.driver_connection = mock_raw
        mock_cursor = MagicMock()
        mock_raw.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = (VALID_DB_NAME, "unauthorized_role", "flowerai_test")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            with pytest.raises(UnsafeIntegrationTarget, match="blocked SQL write"):
                execute_fn(mock_conn, None, "DELETE FROM orders", (), None, False)

    def test_guard_write_blocks_switched_session_user(self):
        engine = self._make_engine()
        install_write_guard(engine)
        execute_fn = list(engine.dispatch.before_cursor_execute)[0]

        mock_conn = MagicMock()
        mock_raw = MagicMock()
        mock_conn.connection.driver_connection = mock_raw
        mock_cursor = MagicMock()
        mock_raw.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = (VALID_DB_NAME, "flowerai_test", "other_session_user")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            with pytest.raises(UnsafeIntegrationTarget, match="blocked SQL write"):
                execute_fn(mock_conn, None, "DELETE FROM orders", (), None, False)

    def test_guard_write_fails_closed_on_cursor_error(self):
        engine = self._make_engine()
        install_write_guard(engine)
        execute_fn = list(engine.dispatch.before_cursor_execute)[0]

        mock_conn = MagicMock()
        mock_raw = MagicMock()
        mock_conn.connection.driver_connection = mock_raw
        mock_cursor = MagicMock()
        mock_raw.cursor.return_value = mock_cursor
        mock_cursor.execute.side_effect = Exception("transaction aborted")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            with pytest.raises(UnsafeIntegrationTarget, match="failed to verify live database identity"):
                execute_fn(mock_conn, None, "TRUNCATE orders", (), None, False)

    def test_guard_write_skips_identity_check_for_select(self):
        engine = self._make_engine()
        install_write_guard(engine)
        execute_fn = list(engine.dispatch.before_cursor_execute)[0]

        mock_conn = MagicMock()
        mock_raw = MagicMock()
        mock_conn.connection.driver_connection = mock_raw
        mock_cursor = MagicMock()
        mock_raw.cursor.return_value = mock_cursor

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            execute_fn(mock_conn, None, "SELECT 1", (), None, False)
            assert not mock_cursor.execute.called

    def test_guard_write_inspects_identity_for_cte_and_comments(self):
        engine = self._make_engine()
        install_write_guard(engine)
        execute_fn = list(engine.dispatch.before_cursor_execute)[0]

        mock_conn = MagicMock()
        mock_raw = MagicMock()
        mock_conn.connection.driver_connection = mock_raw
        mock_cursor = MagicMock()
        mock_raw.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = (VALID_DB_NAME, "flowerai_test", "flowerai_test")

        with patch.dict(os.environ, {"AI_FLOWER_IT_DB_NAME": VALID_DB_NAME}):
            # Commented INSERT
            execute_fn(mock_conn, None, "-- comment\nINSERT INTO users VALUES (1)", (), None, False)
            assert mock_cursor.execute.called
            mock_cursor.execute.reset_mock()

            # CTE with INSERT
            execute_fn(mock_conn, None, "WITH cte AS (SELECT 1) INSERT INTO orders (id) VALUES (1)", (), None, False)
            assert mock_cursor.execute.called


# ---------------------------------------------------------------------------
# 5. Integration scope selection
# ---------------------------------------------------------------------------

class TestIncludesIntegrationTestsLogic:
    @pytest.fixture(autouse=True)
    def _use_guard(self, pytestconfig):
        guard_file = Path(__file__).resolve().with_name("conftest.py")
        self._check = pytestconfig.pluginmanager.get_plugin(str(guard_file))._includes_integration_tests

    def test_no_args_triggers_guard(self):
        assert self._check([]) is True

    def test_test_root_dir_triggers_guard(self):
        assert self._check([str(Path(__file__).resolve().parent)]) is True

    def test_integration_dir_triggers_guard(self):
        assert self._check([str(Path(__file__).resolve().parent / "integration")]) is True

    def test_integration_file_triggers_guard(self):
        f = str(Path(__file__).resolve().parent / "integration" / "safety.py")
        assert self._check([f]) is True

    def test_selected_integration_case_triggers_guard(self):
        module = Path(__file__).resolve().parent / "integration" / "test_driver_platform.py"
        assert self._check([f"{module}::test_driver_auth_ownership_race_workflow_and_otp_earnings"])

    def test_offline_file_does_not_trigger_guard(self):
        assert self._check([str(Path(__file__).resolve())]) is False

    def test_multiple_offline_files_do_not_trigger_guard(self):
        here = Path(__file__).resolve().parent
        files = [str(here / "test_delivery_tariff_service.py"),
                 str(here / "test_driver_service.py")]
        assert self._check(files) is False

    def test_ignore_flag_does_not_suppress_guard_for_tests_dir(self):
        """
        --ignore=tests/integration does NOT prevent the guard from firing when
        the pytest arg is tests/ (the whole directory).  This is intentional:
        config.args receives the positional path, not the --ignore targets.
        Correct offline invocation must name individual offline files explicitly.
        """
        # Simulate: pytest tests/  (--ignore not reflected in config.args)
        assert self._check([str(Path(__file__).resolve().parent)]) is True


# ---------------------------------------------------------------------------
# 6. Cleanup scope — verify test data is scoped to uuid4 suffixes
# ---------------------------------------------------------------------------

class TestCleanupScope:
    """
    Verify at the structural level that every integration test's cleanup
    deletes only rows it created, identified by uuid4 suffixes or collected IDs.
    This is a static / code-inspection test, not an execution test.
    """

    def test_cleanup_uses_suffix_scoped_emails_not_wildcards(self):
        """
        Integration tests must scope their cleanup to their own suffix,
        never to a wildcard LIKE pattern that could delete other rows.
        """
        import ast

        integration_dir = Path(__file__).resolve().parent / "integration"
        test_files = list(integration_dir.glob("test_*.py"))
        assert test_files, "No integration test files found"

        for test_file in test_files:
            source = test_file.read_text(encoding="utf-8")
            # Check that no LIKE '%' wildcard is used in delete statements
            assert "LIKE '%" not in source and "like '%" not in source, (
                f"{test_file.name}: Found wildcard LIKE in cleanup — "
                "this could delete rows outside the test's scope."
            )

    def test_cleanup_does_not_use_truncate_without_where(self):
        """
        TRUNCATE TABLE without a WHERE clause would erase all data.
        Integration tests must use DELETE with WHERE conditions.
        """
        integration_dir = Path(__file__).resolve().parent / "integration"
        for test_file in integration_dir.glob("test_*.py"):
            source = test_file.read_text(encoding="utf-8").upper()
            assert "TRUNCATE" not in source, (
                f"{test_file.name}: Found TRUNCATE — "
                "cleanup must use scoped DELETE statements instead."
            )
