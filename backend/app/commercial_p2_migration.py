"""Explicit Commercial P2 migration for rehearsals. Never called by startup."""

import argparse
from hashlib import sha256
import json
import os

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from app import commercial_runtime as target
from app.config import settings
from app.railway_commercial import MIGRATIONS, provider_location_schema_ready, verify_migration_target


def migrations():
    manifest = json.loads((MIGRATIONS / "commercial_p2_manifest.json").read_text(encoding="utf-8"))
    result = []
    for name in manifest["steps"]:
        bodies = []
        for direction in ("up", "down"):
            sql = (MIGRATIONS / f"{name}.{direction}.sql").read_text(encoding="utf-8")
            lines = sql.strip().splitlines()
            if lines[0] != "BEGIN;" or lines[-1] != "COMMIT;" or any(
                line.strip().upper() in {"BEGIN;", "COMMIT;", "ROLLBACK;"} for line in lines[1:-1]
            ):
                raise RuntimeError(f"Invalid transaction wrapper: {name}.{direction}")
            bodies.append("\n".join(lines[1:-1]))
        digest = sha256("\0".join(bodies).encode()).hexdigest()
        result.append((name, digest, *bodies))
    return manifest, result


def run(connection, steps, action, reuse_staging):
    phase = "target"
    try:
        with connection.begin():
            connection.exec_driver_sql("SET LOCAL statement_timeout = '30s'")
            verify_migration_target(connection, reuse_staging=reuse_staging)
            mode = connection.exec_driver_sql("SELECT data_mode FROM public.commercial_provenance").scalar_one()
            if mode != "TEST":
                raise RuntimeError("P2 rehearsal requires existing TEST provenance")
            if not provider_location_schema_ready(connection) or not connection.exec_driver_sql("""
                    SELECT to_regclass('public.financial_cases') IS NOT NULL
                       AND to_regclass('public.customer_wallet_fundings') IS NOT NULL
                       AND to_regclass('public.commercial_order_origin') IS NOT NULL
                    """).scalar():
                raise RuntimeError("Required a523128 schema prerequisites are missing")
            if not connection.exec_driver_sql("SELECT pg_try_advisory_lock(414914069, 2)").scalar():
                raise RuntimeError("Commercial migration lock is held")
            journal_exists = connection.exec_driver_sql(
                "SELECT to_regclass('commercial_p2_migrations.applied') IS NOT NULL"
            ).scalar()
            if journal_exists:
                prior = connection.exec_driver_sql(
                    "SELECT name, digest FROM commercial_p2_migrations.applied ORDER BY position"
                ).all()
            else:
                prior = []
            if prior != [(name, digest) for name, digest, *_ in steps[:len(prior)]]:
                raise RuntimeError("Migration journal differs from the ordered manifest")
            if action == "status":
                print(f"Commercial P2: {len(prior)}/{len(steps)} applied")
                return
            if action == "up" and not journal_exists:
                connection.exec_driver_sql("CREATE SCHEMA commercial_p2_migrations")
                connection.exec_driver_sql("REVOKE ALL ON SCHEMA commercial_p2_migrations FROM PUBLIC")
                connection.exec_driver_sql("""
                    CREATE TABLE commercial_p2_migrations.applied (
                        position integer PRIMARY KEY,
                        name text UNIQUE NOT NULL,
                        digest text NOT NULL
                    )
                """)

        def execute(sql):
            # No SQL is supplied by the operator. The frozen migration bodies
            # may contain several statements and run on one backend session.
            with connection.connection.driver_connection.cursor() as cursor:
                cursor.execute(sql)

        if action == "down":
            with connection.begin():
                timeouts(connection)
                for name, _, _, down in reversed(steps[:len(prior)]):
                    phase = name
                    execute(down)
                if journal_exists:
                    connection.exec_driver_sql("DROP TABLE commercial_p2_migrations.applied")
                    connection.exec_driver_sql("DROP SCHEMA commercial_p2_migrations")
            print(f"Commercial P2: reversed {len(prior)} migrations")
            return

        for position, (name, digest, up, _) in enumerate(steps[len(prior):], start=len(prior) + 1):
            phase = name
            with connection.begin():
                timeouts(connection)
                execute(up)
                connection.exec_driver_sql(
                    "INSERT INTO commercial_p2_migrations.applied (position, name, digest) VALUES (%s, %s, %s)",
                    (position, name, digest),
                )
            print(f"Applied {position}/{len(steps)} {name}", flush=True)
        print(f"Commercial P2: {len(steps)}/{len(steps)} applied")
    except SQLAlchemyError as error:
        raise RuntimeError(f"P2 aborted at {phase}. Check the committed journal.") from None
    except Exception as error:
        if error.__class__.__module__.startswith("psycopg"):
            raise RuntimeError(f"P2 aborted at {phase}. Check the committed journal.") from None
        raise


def timeouts(connection):
    connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
    connection.exec_driver_sql("SET LOCAL statement_timeout = '60s'")
    connection.exec_driver_sql("SET LOCAL search_path = public, pg_catalog")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "up", "down"))
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--schema-revision", required=True)
    args = parser.parse_args()
    manifest, steps = migrations()
    if (args.baseline, args.schema_revision) != (manifest["baseline"], manifest["schema_revision"]):
        raise SystemExit("Use the exact baseline and schema revision from the manifest")
    if not (settings.commercial_live and settings.commercial_data_mode == "TEST" and settings.recovery_mode):
        raise SystemExit("Commercial P2 rehearsal requires TEST and recovery mode")
    reuse = settings.commercial_railway_reuse_staging
    target.verify_environment(reuse_staging=reuse, migration=True)
    if os.getenv("STAGING_MIGRATION_DATABASE_URL"):
        raise SystemExit("Commercial P2 rehearsal refuses the staging migration credential")
    url = make_url(os.environ["COMMERCIAL_MIGRATION_DATABASE_URL"])
    runtime = make_url(settings.database_url)
    expected_host = "pgvector.railway.internal" if reuse else "db.railway.internal"
    if (url.get_backend_name() != "postgresql" or url.host != expected_host or runtime.host != url.host
            or url.port not in (None, 5432) or url.database != target.DATABASE
            or url.username != target.MIGRATION_ROLE or not url.password or url.query):
        raise SystemExit("Commercial migration DSN does not match the isolated target")
    engine = create_engine(url.set(drivername="postgresql+psycopg"), hide_parameters=True,
                           poolclass=NullPool, connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            run(connection, steps, args.action, reuse)
    except (RuntimeError, SQLAlchemyError) as error:
        raise SystemExit(str(error) if isinstance(error, RuntimeError) else "Cannot connect to the migration target") from None
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
