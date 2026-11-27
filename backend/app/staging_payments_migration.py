"""One-shot transactional migration for the Railway staging payment ledger."""

from pathlib import Path

from sqlalchemy import text

from app.railway_staging import DATABASE, MIGRATION_ROLE, RUNTIME_ROLE

PAYOS_SCHEMA_VERSION = "20261122_external_checkout"
MIGRATION_PATH = Path(__file__).resolve().parents[1] / "migrations" / f"{PAYOS_SCHEMA_VERSION}.up.sql"
ROUTING_MIGRATION_PATH = MIGRATION_PATH.with_name("20261123_payos_routing_quote.up.sql")


class MigrationError(RuntimeError):
    pass


def run_payos_migration(engine, *, routing=False) -> None:
    with engine.begin() as conn:
        identity = conn.exec_driver_sql("SELECT current_database(), current_user, session_user").one()
        if identity != (DATABASE, MIGRATION_ROLE, MIGRATION_ROLE):
            raise MigrationError("Unexpected database or role for payOS migration.")
        conn.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(414914059, 1)")
        version = None
        if conn.exec_driver_sql("SELECT to_regclass('public.external_checkout_schema_version')").scalar():
            version = conn.exec_driver_sql("SELECT version FROM public.external_checkout_schema_version").scalar_one_or_none()
            if not routing and version == PAYOS_SCHEMA_VERSION:
                raise MigrationError("This payOS migration has already been applied.")
            if version != PAYOS_SCHEMA_VERSION:
                raise MigrationError("Unexpected payOS schema version. Inspect it before migrating.")
        if routing:
            if version != PAYOS_SCHEMA_VERSION:
                raise MigrationError("Apply the verified baseline payOS migration first.")
            if conn.exec_driver_sql("SELECT to_regclass('public.payos_routing_quotes')").scalar():
                raise MigrationError("The payOS routing quote migration has already been applied.")
        if not conn.exec_driver_sql("SELECT to_regclass('public.orders')").scalar():
            raise MigrationError("Apply the baseline staging schema before the payOS migration.")
        if not conn.exec_driver_sql("SELECT has_column_privilege(current_user, 'public.orders', 'id', 'REFERENCES')").scalar():
            raise MigrationError("Migrator requires REFERENCES on public.orders(id).")

        runtime = conn.execute(text("""
            SELECT NOT (rolsuper OR rolcreaterole OR rolcreatedb)
               AND NOT pg_has_role(oid, (SELECT oid FROM pg_roles WHERE rolname = current_user), 'MEMBER')
               AND NOT has_database_privilege(oid, current_database(), 'CREATE')
               AND NOT has_database_privilege(oid, current_database(), 'TEMP')
               AND has_schema_privilege(oid, 'public', 'USAGE')
               AND NOT EXISTS (SELECT 1 FROM pg_namespace n
                               WHERE has_schema_privilege(r.oid, n.oid, 'CREATE'))
               AND NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                               WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                                 AND pg_has_role(r.oid, c.relowner, 'MEMBER'))
            FROM pg_roles r WHERE rolname = :api_role
        """), {"api_role": RUNTIME_ROLE}).scalar_one_or_none()
        if runtime is not True:
            raise MigrationError("Runtime role fails the staging no-DDL privilege check.")

        if routing:
            conn.exec_driver_sql(ROUTING_MIGRATION_PATH.read_text(encoding="utf-8"))
            routing_acl = conn.execute(text("""
                SELECT has_table_privilege(:role, 'public.payos_routing_quotes', 'SELECT')
                   AND has_table_privilege(:role, 'public.payos_routing_quotes', 'INSERT')
                   AND NOT has_any_column_privilege(:role, 'public.payos_routing_quotes', 'UPDATE')
                   AND NOT has_table_privilege(:role, 'public.payos_routing_quotes', 'DELETE')
                   AND NOT has_table_privilege(:role, 'public.payos_routing_quotes', 'TRUNCATE')
            """), {"role": RUNTIME_ROLE}).scalar_one()
            if not routing_acl:
                raise MigrationError("The effective runtime routing proof privileges do not match the release contract.")
        else:
            conn.exec_driver_sql(MIGRATION_PATH.read_text(encoding="utf-8"))
        acl = conn.execute(text("""
            SELECT has_table_privilege(:role, 'public.external_payment_attempts', 'SELECT')
               AND has_table_privilege(:role, 'public.external_payment_attempts', 'INSERT')
               AND has_column_privilege(:role, 'public.external_payment_attempts', 'status', 'UPDATE')
               AND NOT has_column_privilege(:role, 'public.external_payment_attempts', 'amount_vnd', 'UPDATE')
               AND NOT has_table_privilege(:role, 'public.external_payment_attempts', 'DELETE')
               AND NOT has_table_privilege(:role, 'public.external_payment_attempts', 'TRUNCATE')
               AND has_table_privilege(:role, 'public.external_payment_receipts', 'SELECT')
               AND has_table_privilege(:role, 'public.external_payment_receipts', 'INSERT')
               AND NOT has_any_column_privilege(:role, 'public.external_payment_receipts', 'UPDATE')
               AND NOT has_table_privilege(:role, 'public.external_payment_receipts', 'DELETE')
               AND NOT has_table_privilege(:role, 'public.external_payment_receipts', 'TRUNCATE')
               AND has_sequence_privilege(:role, 'public.external_payos_order_code', 'USAGE')
               AND NOT has_sequence_privilege(:role, 'public.external_payos_order_code', 'UPDATE')
               AND NOT has_sequence_privilege(:role, 'public.external_payos_order_code', 'SELECT')
               AND has_table_privilege(:role, 'public.external_checkout_schema_version', 'SELECT')
               AND NOT has_any_column_privilege(:role, 'public.external_checkout_schema_version', 'UPDATE')
               AND NOT has_table_privilege(:role, 'public.external_checkout_schema_version', 'INSERT')
               AND NOT has_table_privilege(:role, 'public.external_checkout_schema_version', 'DELETE')
               AND NOT has_table_privilege(:role, 'public.external_checkout_schema_version', 'TRUNCATE')
        """), {"role": RUNTIME_ROLE}).scalar_one()
        if not acl:
            raise MigrationError("The effective runtime ledger privileges do not match the release contract.")
