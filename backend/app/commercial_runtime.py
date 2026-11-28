"""Identity checks for the isolated commercial Railway deployment."""

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

DATABASE = "ai_flower_commercial"
RUNTIME_ROLE = "flower_commercial_api"
MIGRATION_ROLE = "flower_commercial_migrator"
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


def verify_provenance(engine, mode):
    with engine.connect() as connection:
        actual, can_write = connection.execute(text("""
            SELECT data_mode, has_table_privilege(current_user, 'public.commercial_provenance', 'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
            FROM public.commercial_provenance
        """)).one()
    if actual != mode or can_write:
        raise RuntimeError("Commercial database provenance must match its configured mode and be read-only to runtime")


def verify_order_provenance(engine):
    with engine.connect() as connection:
        select_ok, insert_ok, can_rewrite = connection.execute(text("""
            SELECT has_table_privilege(current_user, 'public.commercial_order_origin', 'SELECT'),
                   has_table_privilege(current_user, 'public.commercial_order_origin', 'INSERT'),
                   has_table_privilege(current_user, 'public.commercial_order_origin', 'UPDATE,DELETE,TRUNCATE,TRIGGER')
                OR has_any_column_privilege(current_user, 'public.commercial_order_origin', 'UPDATE')
        """)).one()
    if not select_ok or not insert_ok or can_rewrite:
        raise RuntimeError("Commercial runtime requires append-only order provenance")


def order_origin(mode, customer_id, owner_customer_ids):
    if mode == "TEST":
        return "TEST"
    if mode != "LIVE":
        raise ValueError("Unknown commercial database provenance")
    return "LIVE_OWNER_PILOT" if customer_id in owner_customer_ids else "LIVE_CUSTOMER"


def pilot_capacity_available(db, amount, customer_id, total_cap, customer_daily_cap):
    if not total_cap or not customer_daily_cap or amount <= 0:
        return False
    from sqlalchemy import case, func, select

    from app.models import Order

    # Held until checkout commits or rolls back, across all workers and customers.
    db.execute(text("SELECT pg_advisory_xact_lock(414914069, 1)"))
    now_vn = datetime.now(timezone(timedelta(hours=7)))
    since = now_vn.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).replace(tzinfo=None)
    daily = case(((Order.customer_id == customer_id) & (Order.created_at >= since)
                  & (Order.created_at < since + timedelta(days=1)), Order.total_amount), else_=0)
    total, daily_total = db.execute(select(
        func.coalesce(func.sum(Order.total_amount), 0), func.coalesce(func.sum(daily), 0),
    )).one()
    # Fail closed even for cancelled/refunded orders, so a refund never recycles the pilot allowance.
    return total + amount <= total_cap and daily_total + amount <= customer_daily_cap
