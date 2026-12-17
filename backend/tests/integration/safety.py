"""Fail-closed integration-test target verification and schema preparation."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from sqlalchemy.engine import make_url
from sqlalchemy import event, text


CONTAINER_FORMAT = (
    '{{.Id}}|{{.State.Running}}|'
    '{{index .Config.Labels "ai-flower.environment"}}|'
    '{{index .Config.Labels "ai-flower.task"}}|'
    '{{.Config.Image}}|{{json .Mounts}}|{{json .HostConfig.Tmpfs}}|'
    '{{json .HostConfig.PortBindings}}|{{json .NetworkSettings.Ports}}'
)
_COMMENT_RE = re.compile(r"--[^\r\n]*|/\*[\s\S]*?\*/")
_WRITE_KEYWORDS = {
    "INSERT", "UPDATE", "DELETE", "TRUNCATE", "CREATE", "ALTER",
    "DROP", "COMMENT", "GRANT", "REVOKE", "REINDEX", "VACUUM",
    "ANALYZE", "CALL", "DO", "MERGE", "COPY", "REFRESH", "CLUSTER", "LOCK"
}
_DML_PATTERN = re.compile(
    r"\b(?:INSERT|UPDATE|DELETE|MERGE|TRUNCATE|DROP|ALTER|CREATE)\b",
    re.IGNORECASE,
)
_SECURITY_SET_PATTERN = re.compile(
    r"^\s*SET\s+(?:SESSION\s+AUTHORIZATION|ROLE)\b",
    re.IGNORECASE,
)
WRITE_SQL = re.compile(
    r"^\s*(?:INSERT|UPDATE|DELETE|TRUNCATE|CREATE|ALTER|DROP|COMMENT|"
    r"GRANT|REVOKE|REINDEX|VACUUM|ANALYZE|CALL|DO|MERGE|COPY)\b",
    re.IGNORECASE,
)


def is_write_statement(stmt: str) -> bool:
    """Classify whether a SQL statement can mutate schema, data, or session identity.

    Handles:
    - Leading/trailing whitespace, tabs, and newlines.
    - Single-line comments (-- ...) and multi-line comments (/* ... */).
    - Parenthesized statements ((INSERT ...)).
    - Semicolon-delimited multi-statements (e.g. SELECT 1; DELETE FROM users;).
    - CTE statements (WITH ...): flagged if any mutating DML keyword is present.
    - EXPLAIN ANALYZE statements containing mutating DML keywords.
    - Security-sensitive session commands: SET ROLE, SET SESSION AUTHORIZATION, RESET ROLE.
    - Standard DDL/DML and maintenance keywords.
    """
    if not stmt or not isinstance(stmt, str):
        return False
    # Strip comments
    stripped = _COMMENT_RE.sub(" ", stmt).strip()
    if not stripped:
        return False
    # Strip any leading combination of whitespace and opening parentheses
    stripped = re.sub(r"^[\s()]+", "", stripped).strip()
    if not stripped:
        return False

    # Multi-statement check: if any sub-statement is a write statement
    if ";" in stripped:
        sub_stmts = [re.sub(r"^[\s()]+", "", s).strip() for s in stripped.split(";") if s.strip()]
        return any(is_write_statement(sub) for sub in sub_stmts if sub)

    # Security-sensitive session authorization/role changes
    if _SECURITY_SET_PATTERN.match(stripped) or stripped.upper().startswith("RESET ROLE"):
        return True

    # Check first token
    first_word = stripped.split(None, 1)[0].upper()
    if first_word in _WRITE_KEYWORDS:
        return True

    # CTE check: any WITH statement containing mutating keywords
    if first_word == "WITH":
        return bool(_DML_PATTERN.search(stripped))

    # EXPLAIN ANALYZE check: in PostgreSQL, EXPLAIN ANALYZE actually executes the statement
    if first_word == "EXPLAIN":
        tokens = stripped.upper().split()
        return "ANALYZE" in tokens and bool(_DML_PATTERN.search(stripped))

    return False
EXPECTED_TASK = "sprint17"


class UnsafeIntegrationTarget(RuntimeError):
    """Raised when the configured target is not the verified disposable DB."""


def _inspect_container() -> dict:
    container_id = os.environ.get("AI_FLOWER_IT_CONTAINER_ID", "").strip()
    if not container_id:
        raise UnsafeIntegrationTarget("integration container identity is missing")
    try:
        completed = subprocess.run(
            ["docker", "inspect", "--format", CONTAINER_FORMAT, container_id],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        raise UnsafeIntegrationTarget("integration container cannot be verified") from None

    parts = completed.stdout.strip().split("|", 8)
    if len(parts) != 9:
        raise UnsafeIntegrationTarget("integration container metadata is incomplete")
    try:
        return {
            "id": parts[0],
            "running": parts[1] == "true",
            "environment": parts[2],
            "task": parts[3],
            "image": parts[4],
            "mounts": json.loads(parts[5]),
            "tmpfs": json.loads(parts[6]),
            "configured_bindings": json.loads(parts[7]),
            "published_ports": json.loads(parts[8]),
        }
    except (TypeError, ValueError, json.JSONDecodeError):
        raise UnsafeIntegrationTarget("integration container metadata is invalid") from None


def _connect_postgres(**options):
    import psycopg

    return psycopg.connect(**options)


def verify_target() -> None:
    """Verify config, Docker isolation, and live database identity without writes."""
    if os.environ.get("APP_ENV", "").strip().lower() != "integration-test":
        raise UnsafeIntegrationTarget("APP_ENV must be integration-test")

    expected_name = os.environ.get("AI_FLOWER_IT_DB_NAME", "").strip()
    if not expected_name.startswith("ai_flower_it_"):
        raise UnsafeIntegrationTarget("integration database name prefix is invalid")

    app_url_text = os.environ.get("DATABASE_URL", "").strip()
    test_url_text = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not app_url_text or app_url_text != test_url_text:
        raise UnsafeIntegrationTarget("application and test database targets differ")
    try:
        url = make_url(test_url_text)
    except Exception:
        raise UnsafeIntegrationTarget("integration database URL is invalid") from None
    if (
        url.drivername != "postgresql+psycopg"
        or url.host not in {"127.0.0.1", "localhost", "::1"}
        or url.database != expected_name
        or url.username != "flowerai_test"
        or url.password is not None
        or not url.port
    ):
        raise UnsafeIntegrationTarget("integration database URL is outside the permitted target")

    container = _inspect_container()
    if (
        container["id"] != os.environ.get("AI_FLOWER_IT_CONTAINER_ID", "").strip()
        or not container["running"]
        or container["environment"] != "integration-test"
        or container["task"] != EXPECTED_TASK
        or not container["image"].startswith("pgvector/pgvector:")
        or container["mounts"] != []
        or "/var/lib/postgresql/data" not in container["tmpfs"]
    ):
        raise UnsafeIntegrationTarget("container is not a verified disposable integration target")

    requested = container["configured_bindings"].get("5432/tcp") or []
    published = container["published_ports"].get("5432/tcp") or []
    if len(requested) != 1 or len(published) != 1:
        raise UnsafeIntegrationTarget("integration database must have one loopback port binding")
    requested_binding = requested[0]
    published_binding = published[0]
    if (
        requested_binding.get("HostIp") != "127.0.0.1"
        or published_binding.get("HostIp") != "127.0.0.1"
        or int(published_binding.get("HostPort", "0")) != url.port
    ):
        raise UnsafeIntegrationTarget("integration database binding does not match the target URL")

    try:
        with _connect_postgres(
            host=url.host,
            port=url.port,
            dbname=url.database,
            user=url.username,
            connect_timeout=4,
        ) as connection:
            identity = connection.execute(
                "SELECT current_database(), current_user, session_user"
            ).fetchone()
    except Exception:
        raise UnsafeIntegrationTarget("live integration database identity could not be verified") from None
    if identity != (expected_name, "flowerai_test", "flowerai_test"):
        raise UnsafeIntegrationTarget("connected database identity does not match the integration target")


def install_write_guard(engine) -> None:
    """Protect disposable target by validating identity on checkout and before writes."""
    if getattr(engine, "_ai_flower_it_write_guard", False):
        return

    @event.listens_for(engine, "checkout")
    def _guard_checkout(dbapi_connection, connection_record, connection_proxy):
        expected_name = os.environ.get("AI_FLOWER_IT_DB_NAME", "").strip()
        expected_user = "flowerai_test"
        try:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("SELECT current_database(), current_user, session_user")
                identity = cursor.fetchone()
            finally:
                cursor.close()
            # Psycopg opens a transaction for the guard's SELECT. Release that
            # transaction before SQLAlchemy sets the caller's isolation level.
            dbapi_connection.rollback()
        except Exception as exc:
            raise UnsafeIntegrationTarget(
                f"failed to verify database identity on connection checkout: {type(exc).__name__}"
            ) from None
        if identity != (expected_name, expected_user, expected_user):
            raise UnsafeIntegrationTarget("connection pool checked out an unverified database identity")

    @event.listens_for(engine, "before_cursor_execute")
    def _guard_write(connection, cursor, statement, parameters, context, executemany):
        if not is_write_statement(statement):
            return
        expected_name = os.environ.get("AI_FLOWER_IT_DB_NAME", "").strip()
        expected_user = "flowerai_test"
        raw_connection = connection.connection.driver_connection
        try:
            identity_cursor = raw_connection.cursor()
            try:
                identity_cursor.execute("SELECT current_database(), current_user, session_user")
                identity = identity_cursor.fetchone()
            finally:
                identity_cursor.close()
        except Exception as exc:
            raise UnsafeIntegrationTarget(
                f"failed to verify live database identity before write: {type(exc).__name__}"
            ) from None
        if identity != (expected_name, expected_user, expected_user):
            raise UnsafeIntegrationTarget("blocked SQL write to an unverified database identity")

    engine._ai_flower_it_write_guard = True


def prepare_schema() -> None:
    """Run the existing schema upgrader only after this guard validates target."""
    verify_target()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from app import crm_models  # Register the same CRM tables as the API before preparing the disposable DB.
    from app.database import engine
    from app.schema_upgrade import upgrade_schema, verify_schema_ready

    install_write_guard(engine)
    upgrade_schema()
    # These deployment-owned read-contract tables are deliberately absent from
    # ORM bootstrap. Commercial catalog tests use the same provenance predicate
    # as production, and the in-process API runs the existing counter cleanup.
    # Prepare empty fixtures on this verified disposable target; never invent an
    # order origin or weaken the production query when its schema is missing.
    with engine.begin() as connection:
        connection.execute(text("""CREATE TABLE IF NOT EXISTS public.commercial_order_origin (
            order_id integer PRIMARY KEY REFERENCES public.orders(id),
            data_mode text NOT NULL, source text NOT NULL, money_version smallint,
            CHECK ((data_mode='TEST' AND source='TEST') OR
                   (data_mode='LIVE' AND source IN ('LIVE_OWNER_PILOT','LIVE_CUSTOMER'))))
        """))
        connection.execute(text("""CREATE TABLE IF NOT EXISTS public.academic_rate_buckets (
            scope varchar(100) NOT NULL, subject char(64) NOT NULL,
            window_end bigint NOT NULL, hits integer NOT NULL CHECK (hits>0),
            PRIMARY KEY (scope,subject,window_end))
        """))
        connection.execute(text("""CREATE INDEX IF NOT EXISTS ix_academic_rate_buckets_expiry
                                   ON public.academic_rate_buckets(window_end)"""))
    # Latest ORM notification columns belong to release migrations, not
    # upgrade_schema bootstrap. Apply the real dependency chain only after the
    # exact disposable-target guard above; never fabricate readiness tables.
    migrations = Path(__file__).resolve().parents[2] / 'migrations'
    with engine.begin() as connection:
        connection.exec_driver_sql("DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='flower_commercial_api') THEN CREATE ROLE flower_commercial_api NOLOGIN; END IF; END $$")
        for name in (
            '20261215_marketplace_admin.up.sql',
            '20261215_inventory_calendar.up.sql',
            '20261215_external_shipping_tariffs.up.sql',
            '20261215_external_fulfillment.up.sql',
            '20261215_external_lifecycle.up.sql',
            '20261215_external_claims.up.sql',
        ):
            sql = '\n'.join(line for line in (migrations / name).read_text(encoding='utf8').splitlines()
                            if line.strip() not in {'BEGIN;', 'COMMIT;'})
            connection.exec_driver_sql(sql)
    verify_schema_ready()


if __name__ == "__main__":
    if sys.argv[1:] != ["--prepare-schema"]:
        raise SystemExit("Usage: python safety.py --prepare-schema")
    try:
        prepare_schema()
    except Exception as exc:
        reason = str(exc) if isinstance(exc, UnsafeIntegrationTarget) else type(exc).__name__
        raise SystemExit(f"Integration schema preparation refused or failed ({reason}).") from None
    print("Verified isolated integration database and prepared schema.")
