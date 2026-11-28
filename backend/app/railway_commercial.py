"""One-shot, idempotent bootstrap for an empty isolated commercial database."""

import os
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app import commercial_runtime as target
from app.config import settings
from app.database import Base
from app.onboarding_models import ONBOARDING_TABLES
from app.schema_upgrade import upgrade_schema
from app.social_models import SOCIAL_TABLES

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def bootstrap(connection, mode):
    identity = connection.exec_driver_sql("""
        SELECT current_database(), current_user, session_user, current_setting('server_version_num')::int / 10000
    """).one()
    if identity != (target.DATABASE, target.MIGRATION_ROLE, target.MIGRATION_ROLE, 16):
        raise RuntimeError("Unexpected commercial migration target")
    if mode not in {"TEST", "LIVE"}:
        raise RuntimeError("Explicit TEST or LIVE provenance is required")
    connection.exec_driver_sql("SET LOCAL lock_timeout = '15s'")
    connection.exec_driver_sql("SELECT pg_advisory_xact_lock(414914069, 2)")
    if connection.exec_driver_sql("SELECT to_regclass('public.commercial_provenance')").scalar():
        actual = connection.exec_driver_sql("SELECT data_mode FROM public.commercial_provenance").scalar_one()
        if actual != mode:
            raise RuntimeError("Commercial data mode cannot be relabeled")
        return
    if connection.exec_driver_sql("SELECT EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'public')").scalar():
        raise RuntimeError("Commercial bootstrap requires an empty application schema")
    upgrade_schema(connection=connection)
    Base.metadata.create_all(connection, tables=[*SOCIAL_TABLES, *ONBOARDING_TABLES])
    for filename in ("20261124_seller_finance_delivery_calendar.up.sql", "20261125_financial_reconciliation.up.sql"):
        script = (MIGRATIONS / filename).read_text(encoding="utf-8")
        # These migrations have their own top-level transaction when run in psql.
        # The PostgreSQL function bodies use BEGIN without a semicolon.
        lines = script.rstrip().splitlines()
        if lines.count("BEGIN;") != 1 or lines.count("COMMIT;") != 1 or lines[-1] != "COMMIT;":
            raise RuntimeError("Unexpected commercial migration transaction wrapper")
        connection.exec_driver_sql("\n".join(line for line in lines if line not in {"BEGIN;", "COMMIT;"}))
    connection.exec_driver_sql("CREATE UNIQUE INDEX uq_academic_users_email_lower ON public.users (lower(email))")
    connection.exec_driver_sql("""
        CREATE TABLE public.academic_rate_buckets (
            scope varchar(100) NOT NULL, subject char(64) NOT NULL, window_end bigint NOT NULL,
            hits integer NOT NULL CHECK (hits > 0), PRIMARY KEY (scope, subject, window_end)
        )
    """)
    connection.exec_driver_sql("CREATE INDEX ix_academic_rate_buckets_expiry ON public.academic_rate_buckets (window_end)")
    connection.exec_driver_sql(f"REVOKE CREATE ON SCHEMA public FROM PUBLIC, {target.RUNTIME_ROLE}")
    connection.exec_driver_sql(f"REVOKE ALL ON DATABASE {target.DATABASE} FROM PUBLIC, {target.RUNTIME_ROLE}")
    connection.exec_driver_sql(f"GRANT CONNECT ON DATABASE {target.DATABASE} TO {target.RUNTIME_ROLE}")
    connection.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {target.RUNTIME_ROLE}")
    connection.exec_driver_sql(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {target.RUNTIME_ROLE}")
    connection.exec_driver_sql(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {target.RUNTIME_ROLE}")
    for names, forbidden in (
        ("academic_oauth_attempts, academic_social_identities", "UPDATE"),
        ("academic_onboarding", "DELETE"),
        ("academic_onboarding_decisions", "UPDATE, DELETE"),
        ("seller_finance_events, seller_obligation_entries", "UPDATE, DELETE"),
        ("financial_cases", "DELETE"),
    ):
        connection.exec_driver_sql(f"REVOKE {forbidden} ON {names} FROM {target.RUNTIME_ROLE}")
    for filename in ("20261122_external_checkout.up.sql", "20261123_payos_routing_quote.up.sql"):
        sql = (MIGRATIONS / filename).read_text(encoding="utf-8").replace("flower_staging_api", target.RUNTIME_ROLE)
        connection.exec_driver_sql(sql)
    connection.exec_driver_sql("""
        CREATE TABLE public.commercial_provenance (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            data_mode text NOT NULL CHECK (data_mode IN ('TEST','LIVE'))
        )
    """)
    connection.execute(text("INSERT INTO public.commercial_provenance(data_mode) VALUES (:mode)"), {"mode": mode})
    connection.exec_driver_sql(f"GRANT SELECT ON public.commercial_provenance TO {target.RUNTIME_ROLE}")
    connection.exec_driver_sql("""
        CREATE TABLE public.commercial_ai_advice (
            customer_id integer NOT NULL REFERENCES public.users(id),
            created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
            gemini_used boolean NOT NULL
        )
    """)
    connection.exec_driver_sql("CREATE INDEX commercial_ai_advice_activity ON public.commercial_ai_advice (created_at, customer_id)")
    connection.exec_driver_sql(f"GRANT SELECT, INSERT ON public.commercial_ai_advice TO {target.RUNTIME_ROLE}")


def main():
    if not settings.commercial_live or os.environ.get("RAILWAY_SERVICE_NAME") != "flower-commercial-migration":
        raise SystemExit("Use the isolated commercial migration service")
    target.verify_environment()
    url = make_url(os.environ["COMMERCIAL_MIGRATION_DATABASE_URL"])
    runtime_url = make_url(settings.database_url)
    if (url.get_backend_name() != "postgresql" or url.host != runtime_url.host or url.port not in (None, 5432)
            or url.database != target.DATABASE or url.username != target.MIGRATION_ROLE or not url.password or url.query):
        raise SystemExit("Commercial migration DSN does not match the gated database")
    engine = create_engine(url.set(drivername="postgresql+psycopg"), hide_parameters=True)
    try:
        with engine.begin() as connection:
            bootstrap(connection, settings.commercial_data_mode)
    finally:
        engine.dispose()
    print("Commercial bootstrap verified")


if __name__ == "__main__":
    main()
