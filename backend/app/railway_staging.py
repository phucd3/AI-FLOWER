"""Staging-only Railway entry points for the API and pre-deploy check."""

import argparse
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


DATABASE = "ai_flower_staging"
RUNTIME_ROLE = "flower_staging_api"
MIGRATION_ROLE = "flower_staging_migrator"
MEDIA_PATH = Path("/srv/ai-flower-media")
MIGRATION_SERVICE = "flower-staging-migration"


class StagingError(RuntimeError):
    pass


def verify_environment():
    if os.environ.get("RAILWAY_ENVIRONMENT_NAME") != "staging":
        raise StagingError("Railway environment must be staging.")
    for scope in ("PROJECT", "ENVIRONMENT"):
        expected = os.environ.get(f"FLOWER_STAGING_{scope}_ID", "")
        try:
            parsed = UUID(expected)
        except ValueError:
            raise StagingError(f"Railway {scope.lower()} identity mismatch.") from None
        if not parsed.int or str(parsed) != expected or expected != os.environ.get(f"RAILWAY_{scope}_ID"):
            raise StagingError(f"Railway {scope.lower()} identity mismatch.")
    if os.environ.get("APP_ENV") != "production":
        raise StagingError("Staging requires the production application safety settings.")


def staging_url(value, role):
    url = make_url(value)
    host = os.environ.get("STAGING_DATABASE_HOST", "")
    if (url.get_backend_name() != "postgresql" or not host.endswith(".railway.internal")
            or url.host != host or url.port not in (None, 5432)
            or url.database != DATABASE or url.username != role or not url.password or url.query):
        raise StagingError("Staging database URL does not match the private database and expected role.")
    return url.set(drivername="postgresql+psycopg")


def verify_database(target_engine, role):
    with target_engine.connect() as connection:
        identity = connection.execute(text(
            "SELECT current_database(), current_user, session_user"
        )).one()
    if identity != (DATABASE, role, role):
        raise StagingError("Connected database or role does not match the staging contract.")


def verify_media_mount():
    if (os.environ.get("MEDIA_ROOT") != str(MEDIA_PATH)
            or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") != str(MEDIA_PATH)):
        raise StagingError("Staging media volume and MEDIA_ROOT must use the expected mount path.")
    mounts = Path("/proc/self/mountinfo").read_text().splitlines()
    if (not any(line.split()[4] == str(MEDIA_PATH) for line in mounts)
            or not os.access(MEDIA_PATH, os.W_OK | os.X_OK)):
        raise StagingError("Staging media volume is missing or unwritable.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("serve", "check-schema", "migrate", "migrate-payos", "migrate-payos-routing"))
    args = parser.parse_args()
    try:
        verify_environment()
        migration_dsn = os.environ.get("STAGING_MIGRATION_DATABASE_URL")
        if args.command in ("serve", "check-schema") and migration_dsn:
            raise StagingError("The migration credential belongs only to the isolated migration job.")
        if args.command in ("migrate-payos", "migrate-payos-routing"):
            from app.staging_payments_migration import MigrationError, run_payos_migration

            if os.environ.get("RAILWAY_SERVICE_NAME") != MIGRATION_SERVICE or not migration_dsn:
                raise StagingError("The payOS migration requires the isolated staging migration service and credential.")
            migration = create_engine(staging_url(migration_dsn, MIGRATION_ROLE))
            try:
                if args.command == "migrate-payos-routing":
                    run_payos_migration(migration, routing=True)
                else:
                    run_payos_migration(migration)
            except MigrationError as exc:
                raise StagingError(str(exc)) from None
            finally:
                migration.dispose()
            print("payOS staging migration applied once. Checkout flags were not changed.")
            return

        from app.config import settings
        from app.database import engine
        from app.schema_upgrade import upgrade_schema, verify_schema_ready

        staging_url(settings.database_url, RUNTIME_ROLE)
        verify_database(engine, RUNTIME_ROLE)
        if args.command == "migrate":
            if not migration_dsn:
                raise StagingError("The isolated migration job requires its staging database credential.")
            migration = create_engine(staging_url(migration_dsn, MIGRATION_ROLE))
            try:
                verify_database(migration, MIGRATION_ROLE)
                upgrade_schema(target_engine=migration)
            finally:
                migration.dispose()
        if args.command != "serve":
            verify_schema_ready()
            print("Railway staging schema is ready for the API role.")
            return
        verify_media_mount()
        port = int(os.environ.get("PORT", "8000"))
    except StagingError as exc:
        parser.exit(1, f"{exc}\n")
    except Exception as exc:
        parser.exit(1, f"Railway staging startup or schema check failed ({type(exc).__name__}).\n")

    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=port, workers=1,
                access_log=False, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
