"""Identity checks for the isolated commercial Railway deployment."""

import os
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

DATABASE = "ai_flower_commercial"
RUNTIME_ROLE = "flower_commercial_api"
MEDIA_PATH = Path("/srv/ai-flower-commercial-media")
EMBEDDING_NAMESPACE = "gemini-retrieval-commercial-v1"


def verify_environment():
    if os.environ.get("RAILWAY_ENVIRONMENT_NAME") != "commercial-live":
        raise RuntimeError("Expected the dedicated commercial Railway environment")
    for scope in ("PROJECT", "ENVIRONMENT"):
        expected = os.environ.get(f"FLOWER_COMMERCIAL_{scope}_ID", "")
        try:
            identifier = UUID(expected)
        except ValueError:
            raise RuntimeError(f"Commercial Railway {scope.lower()} identity mismatch") from None
        if not identifier.int or str(identifier) != expected or expected != os.environ.get(f"RAILWAY_{scope}_ID"):
            raise RuntimeError(f"Commercial Railway {scope.lower()} identity mismatch")


def verify_storage():
    if os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") != str(MEDIA_PATH):
        raise RuntimeError("Commercial media requires its dedicated Railway volume")
    mounts = Path("/proc/self/mountinfo").read_text().splitlines()
    if not any(line.split()[4] == str(MEDIA_PATH) for line in mounts) or not os.access(MEDIA_PATH, os.W_OK | os.X_OK):
        raise RuntimeError("Commercial media volume is missing or unwritable")


def verify_database(engine):
    with engine.connect() as connection:
        identity = connection.execute(text("""
            SELECT current_database(), current_user, session_user,
                   current_setting('server_version_num')::int / 10000,
                   (rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls OR rolreplication
                    OR has_schema_privilege(current_user, 'public', 'CREATE')
                    OR has_database_privilege(current_user, current_database(), 'CREATE')
                    OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member = pg_roles.oid)
                    OR EXISTS (SELECT 1 FROM pg_class
                               WHERE relnamespace = 'public'::regnamespace AND relowner = pg_roles.oid))
            FROM pg_roles WHERE rolname = current_user
        """)).one()
        if identity != (DATABASE, RUNTIME_ROLE, RUNTIME_ROLE, 16, False):
            raise RuntimeError("Unexpected commercial database, PostgreSQL version or runtime privileges")


def verify_ledger(engine):
    with engine.connect() as connection:
        contaminated = connection.scalar(text("""
            SELECT EXISTS (SELECT 1 FROM payments WHERE method = 'DEMO')
                OR EXISTS (SELECT 1 FROM wallet_transactions WHERE tx_type = 'TOPUP')
        """))
        if contaminated:
            raise RuntimeError("Commercial database contains demo payments or wallet top-ups")
