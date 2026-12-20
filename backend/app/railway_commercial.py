"""One-shot, idempotent bootstrap for an empty isolated commercial database."""

import argparse
import os
from pathlib import Path

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app import commercial_runtime as target
from app.auth import hash_password
from app.config import _has_repeated_pattern, settings
from app.database import Base, engine as runtime_engine
from app.onboarding_models import ONBOARDING_TABLES
from app.schema_upgrade import upgrade_schema, verify_schema_ready
from app.social_models import SOCIAL_TABLES

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def migrate_order_provenance(connection):
    connection.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS public.commercial_order_origin (
            order_id integer PRIMARY KEY REFERENCES public.orders(id),
            data_mode text NOT NULL,
            source text NOT NULL,
            CHECK ((data_mode = 'TEST' AND source = 'TEST') OR
                   (data_mode = 'LIVE' AND source IN ('LIVE_OWNER_PILOT', 'LIVE_CUSTOMER'))),
            FOREIGN KEY (data_mode) REFERENCES public.commercial_provenance(data_mode)
        )
    """)
    connection.exec_driver_sql(f"GRANT SELECT, INSERT ON public.commercial_order_origin TO {target.RUNTIME_ROLE}")


def provider_location_schema_ready(connection):
    columns = {row[0]: row[1] for row in connection.exec_driver_sql("""
        SELECT a.attname, a.attnotnull
        FROM pg_attribute a
        WHERE a.attrelid = to_regclass('public.routing_location_approvals')
          AND a.attnum > 0 AND NOT a.attisdropped
    """).all()}
    constraint = connection.exec_driver_sql("""
        SELECT pg_get_constraintdef(oid), convalidated FROM pg_constraint
        WHERE conname = 'ck_routing_location_verification_evidence'
          AND conrelid = to_regclass('public.routing_location_approvals')
    """).one_or_none()
    definition = (constraint[0] or "").lower() if constraint else ""
    fragments = (
        "verification_source", "provider_evidence_hash is not null", "provider_evidence_hash is null",
        "approved_by is not null", "vietmap_place_v4", "vietmap_reverse_v4",
        "^[0-9a-f]{64}$",
    )
    constraint_ready = bool(constraint and constraint[1]
                            and "approved_by is null" not in definition
                            and all(fragment in definition for fragment in fragments))
    nonce_ready = connection.execute(text(f"""
        SELECT CASE WHEN to_regclass('public.routing_location_proof_uses') IS NULL THEN FALSE
           ELSE EXISTS (
                    SELECT 1 FROM pg_proc p
                    WHERE p.oid = to_regprocedure('public.consume_routing_location_proof(text,timestamp with time zone)')
                      AND p.prosecdef
                      AND p.proowner <> (SELECT oid FROM pg_roles WHERE rolname = '{target.RUNTIME_ROLE}')
                      AND EXISTS (
                          SELECT 1 FROM pg_options_to_table(p.proconfig) option
                          WHERE option.option_name = 'search_path'
                            AND option.option_value = 'pg_catalog, public'
                      )
                )
            AND has_function_privilege('{target.RUNTIME_ROLE}',
                    'public.consume_routing_location_proof(text,timestamp with time zone)', 'EXECUTE')
            AND NOT has_table_privilege('{target.RUNTIME_ROLE}', to_regclass('public.routing_location_proof_uses'), 'SELECT')
            AND NOT has_table_privilege('{target.RUNTIME_ROLE}', to_regclass('public.routing_location_proof_uses'), 'INSERT')
            AND NOT has_table_privilege('{target.RUNTIME_ROLE}', to_regclass('public.routing_location_proof_uses'), 'UPDATE')
            AND NOT has_table_privilege('{target.RUNTIME_ROLE}', to_regclass('public.routing_location_proof_uses'), 'DELETE')
           END
    """)).scalar()
    return bool(
        columns.get("verification_source") is True
        and columns.get("provider_evidence_hash") is False
        and columns.get("approved_by") is False
        and constraint_ready and nonce_ready
    )


def apply_provider_location_migration(connection):
    changed = False
    migrations = []
    if not provider_location_schema_ready(connection):
        migrations.append("20261129_provider_location_verification.up.sql")
    if not owner_location_schema_ready(connection):
        migrations.append("20261215_owner_confirmed_location.up.sql")
    migrations.append("20261215_marketplace_admin.up.sql")
    migrations.append("20261215_merchant_sla.up.sql")
    migrations.append("20261215_catalog_sale_dates.up.sql")
    migrations.append("20261215_inventory_calendar.up.sql")
    if settings.commercial_data_mode == "TEST":
        migrations.append("20261215_external_shipping_tariffs.up.sql")
        migrations.append("20261215_external_fulfillment.up.sql")
        migrations.append("20261215_external_lifecycle.up.sql")
        migrations.append("20261215_external_claims.up.sql")
        migrations.append("20261215_external_stock_issue.up.sql")
    for name in migrations:
        if name == "20261215_external_stock_issue.up.sql" and not connection.exec_driver_sql(
            "SELECT to_regclass('public.inventory_issues') IS NOT NULL AND to_regclass('public.inventory_lot_details') IS NOT NULL"
        ).scalar():
            # Existing costing is an explicit prerequisite, never manufacture a replacement schema.
            # BATCH carrier handoff fails closed until this TEST migration can run.
            continue
        lines = (MIGRATIONS / name).read_text(encoding="utf-8").rstrip().splitlines()
        if lines.count("BEGIN;") != 1 or lines.count("COMMIT;") != 1 or lines[-1] != "COMMIT;":
            raise RuntimeError("Unexpected location migration transaction wrapper")
        connection.exec_driver_sql("\n".join(line for line in lines if line not in {"BEGIN;", "COMMIT;"}))
        changed = True
    return changed


def owner_location_schema_ready(connection):
    return bool(connection.exec_driver_sql("""
        SELECT EXISTS (SELECT 1 FROM pg_attribute
                       WHERE attrelid=to_regclass('public.routing_location_approvals')
                         AND attname='review_required' AND attnotnull AND NOT attisdropped)
           AND EXISTS (SELECT 1 FROM pg_constraint
                       WHERE conrelid=to_regclass('public.routing_location_approvals')
                         AND conname='ck_routing_location_verification_evidence' AND convalidated
                         AND position('OWNER_CONFIRMED' in pg_get_constraintdef(oid)) > 0)
    """).scalar())


def verify_provider_location_schema(engine=runtime_engine):
    with engine.connect() as connection:
        location_schema_ready = provider_location_schema_ready(connection) and owner_location_schema_ready(connection)
        acl_ready = connection.exec_driver_sql("""
            SELECT has_table_privilege(current_user, 'public.routing_location_approvals', 'SELECT')
               AND has_table_privilege(current_user, 'public.routing_location_approvals', 'INSERT')
               AND has_table_privilege(current_user, 'public.routing_location_approvals', 'UPDATE')
               AND has_table_privilege(current_user, 'public.routing_location_approvals', 'DELETE')
        """).scalar()
    if not location_schema_ready or not acl_ready:
        raise RuntimeError("Commercial provider location verification migration or runtime ACL is not ready")


def apply_wallet_funding_migration(connection):
    connection.exec_driver_sql((MIGRATIONS / "20261129_customer_wallet_funding.up.sql").read_text(encoding="utf-8"))


def apply_driver_wallet_migration(connection):
    connection.exec_driver_sql((MIGRATIONS / "20261129_driver_wallet.up.sql").read_text(encoding="utf-8"))

def provision_first_admin(connection, mode, email, password, *, reuse_staging=False):
    bootstrap(connection, mode, reuse_staging=reuse_staging)
    try:
        email = validate_email(email, check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        raise RuntimeError("Invalid commercial Admin email") from None
    if (len(email) > 255 or not 32 <= len(password) <= 72 or not password.isascii() or not password.isalnum()
            or _has_repeated_pattern(password) or len(set(password)) < 12):
        raise RuntimeError("Use an independently generated alphanumeric Admin password of 32 to 72 characters")
    if connection.scalar(text("SELECT EXISTS (SELECT 1 FROM public.users WHERE role = 'ADMIN')")):
        raise RuntimeError("Initial commercial Admin is already provisioned")
    if connection.scalar(text("SELECT EXISTS (SELECT 1 FROM public.users WHERE lower(email) = :email)"), {"email": email}):
        raise RuntimeError("Commercial Admin email must not belong to an existing account")
    connection.execute(text("""
        INSERT INTO public.users (email, password_hash, full_name, role, status)
        VALUES (:email, :password_hash, 'Commercial Administrator', 'ADMIN', 'ACTIVE')
    """), {"email": email, "password_hash": hash_password(password)})


def verify_migration_target(connection, *, reuse_staging=False):
    identity = connection.exec_driver_sql("""
        SELECT current_database(), current_user, session_user, current_setting('server_version_num')::int / 10000,
               d.datdba = r.oid,
               NOT (r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls),
               (SELECT extversion FROM pg_extension WHERE extname = 'vector')
        FROM pg_database d JOIN pg_roles r ON r.rolname = current_user WHERE d.datname = current_database()
    """).one()
    if identity != (target.DATABASE, target.MIGRATION_ROLE, target.MIGRATION_ROLE, 16, True, True, "0.8.7"):
        raise RuntimeError("Commercial migration requires the isolated database owner without elevated attributes, PostgreSQL 16 and pgvector 0.8.7")
    if reuse_staging:
        target.verify_reused_database_acl(connection)
        if connection.exec_driver_sql("""
            SELECT EXISTS (
                SELECT 1 FROM pg_catalog.pg_auth_members
                WHERE member = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = current_user)
            )
        """).scalar():
            raise RuntimeError("Commercial migrator on the reused server must not be a member of other roles")


def bootstrap(connection, mode, *, reuse_staging=False):
    verify_migration_target(connection, reuse_staging=reuse_staging)
    if mode not in {"TEST", "LIVE"}:
        raise RuntimeError("Explicit TEST or LIVE provenance is required")
    connection.exec_driver_sql("SET LOCAL lock_timeout = '15s'")
    connection.exec_driver_sql("SELECT pg_advisory_xact_lock(414914069, 2)")
    if connection.exec_driver_sql("SELECT to_regclass('public.commercial_provenance')").scalar():
        actual = connection.exec_driver_sql("SELECT data_mode FROM public.commercial_provenance").scalar_one()
        if actual != mode:
            raise RuntimeError("Commercial data mode cannot be relabeled")
        connection.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_commercial_provenance_data_mode ON public.commercial_provenance (data_mode)")
        apply_provider_location_migration(connection)
        migrate_order_provenance(connection)
        apply_wallet_funding_migration(connection)
        apply_driver_wallet_migration(connection)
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
    apply_provider_location_migration(connection)
    apply_wallet_funding_migration(connection)
    apply_driver_wallet_migration(connection)
    connection.exec_driver_sql("""
        CREATE TABLE public.commercial_provenance (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            data_mode text NOT NULL CHECK (data_mode IN ('TEST','LIVE'))
        )
    """)
    connection.execute(text("INSERT INTO public.commercial_provenance(data_mode) VALUES (:mode)"), {"mode": mode})
    connection.exec_driver_sql(f"GRANT SELECT ON public.commercial_provenance TO {target.RUNTIME_ROLE}")
    connection.exec_driver_sql("CREATE UNIQUE INDEX uq_commercial_provenance_data_mode ON public.commercial_provenance (data_mode)")
    migrate_order_provenance(connection)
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="bootstrap",
                        choices=("preflight", "bootstrap", "provision-first-admin", "check-schema"))
    action = parser.parse_args().action
    if not settings.commercial_live:
        raise SystemExit("Commercial commands require APP_ENV=commercial_live")
    reuse = settings.commercial_railway_reuse_staging
    migration = action != "check-schema"
    target.verify_environment(reuse_staging=reuse, migration=migration)
    if reuse and os.getenv("STAGING_MIGRATION_DATABASE_URL"):
        raise SystemExit("The commercial deployment must not receive the legacy staging migration credential")
    if not migration:
        if any(os.getenv(name) for name in ("COMMERCIAL_MIGRATION_DATABASE_URL", "COMMERCIAL_INITIAL_ADMIN_EMAIL",
                                           "COMMERCIAL_INITIAL_ADMIN_PASSWORD")):
            raise SystemExit("Commercial API must not receive migration or initial Admin credentials")
        target.verify_database(runtime_engine, reuse_staging=reuse)
        verify_schema_ready()
        target.verify_ledger(runtime_engine)
        target.verify_provenance(runtime_engine, settings.commercial_data_mode)
        target.verify_order_provenance(runtime_engine)
        verify_provider_location_schema(runtime_engine)
        if settings.commercial_seller_pickup_confirmation_enabled:
            from app.services.seller_pickup import verify_schema_ready as verify_seller_pickup_schema
            verify_seller_pickup_schema(runtime_engine)
        if settings.payos_limited_live_pilot_enabled:
            from app.services.limited_payos import verify_schema_ready as verify_limited_payos_schema
            verify_limited_payos_schema(runtime_engine)
        print("Commercial runtime schema verified")
        return
    if not reuse and os.environ.get("RAILWAY_SERVICE_NAME") != "flower-commercial-migration":
        raise SystemExit("Use the isolated commercial migration service")
    url = make_url(os.environ["COMMERCIAL_MIGRATION_DATABASE_URL"])
    runtime_url = make_url(settings.database_url)
    if (url.get_backend_name() != "postgresql" or url.host != runtime_url.host or url.port not in (None, 5432)
            or url.database != target.DATABASE or url.username != target.MIGRATION_ROLE or not url.password or url.query):
        raise SystemExit("Commercial migration DSN does not match the gated database")
    engine = create_engine(url.set(drivername="postgresql+psycopg"), hide_parameters=True)
    try:
        with engine.begin() as connection:
            if action == "preflight":
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                verify_migration_target(connection, reuse_staging=reuse)
            elif action == "provision-first-admin":
                provision_first_admin(connection, settings.commercial_data_mode, os.getenv("COMMERCIAL_INITIAL_ADMIN_EMAIL", ""),
                                      os.getenv("COMMERCIAL_INITIAL_ADMIN_PASSWORD", ""), reuse_staging=reuse)
            else:
                bootstrap(connection, settings.commercial_data_mode, reuse_staging=reuse)
    finally:
        engine.dispose()
    print({"preflight": "Commercial migration preflight verified", "bootstrap": "Commercial bootstrap verified",
           "provision-first-admin": "Commercial Admin provisioned"}[action])


if __name__ == "__main__":
    main()
