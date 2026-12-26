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
STAGING_MOUNT = Path("/srv/ai-flower-media")
REUSED_MEDIA_PATH = STAGING_MOUNT / "delivery_photos" / "commercial-live"
REUSED_DATABASE_HOST = "pgvector.railway.internal"
EMBEDDING_NAMESPACE = "gemini-retrieval-commercial-v1"


def verify_deployment(settings):
    if settings.commercial_runtime_platform == "SELF_HOSTED":
        from app.self_hosted_runtime import verify_local_identity

        return verify_local_identity(settings.commercial_data_mode, settings.media_root)
    reuse = settings.commercial_railway_reuse_staging
    verify_environment(reuse_staging=reuse)
    verify_storage(reuse_staging=reuse)
    return None


def verify_environment(*, reuse_staging=False, migration=False):
    environment = "staging" if reuse_staging else "commercial-live"
    if os.environ.get("RAILWAY_ENVIRONMENT_NAME") != environment:
        raise RuntimeError("Commercial Railway environment name mismatch")
    identities = {"PROJECT": "PROJECT", "ENVIRONMENT": "ENVIRONMENT"}
    if reuse_staging:
        service = "flower-staging-migration" if migration else "AI-FLOWER"
        if os.environ.get("RAILWAY_SERVICE_NAME") != service:
            raise RuntimeError("Commercial Railway service name mismatch")
        identities["SERVICE"] = "MIGRATION_SERVICE" if migration else "BACKEND_SERVICE"
    for scope, configured in identities.items():
        expected = os.environ.get(f"FLOWER_COMMERCIAL_{configured}_ID", "")
        try:
            identifier = UUID(expected)
        except ValueError:
            raise RuntimeError(f"Commercial Railway {scope.lower()} identity mismatch") from None
        if not identifier.int or str(identifier) != expected or expected != os.environ.get(f"RAILWAY_{scope}_ID"):
            raise RuntimeError(f"Commercial Railway {scope.lower()} identity mismatch")


def verify_storage(*, reuse_staging=False):
    mount, media = (STAGING_MOUNT, REUSED_MEDIA_PATH) if reuse_staging else (MEDIA_PATH, MEDIA_PATH)
    if os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") != str(mount):
        raise RuntimeError("Commercial media volume mount path mismatch")
    mount_points = {Path(line.split()[4]) for line in Path("/proc/self/mountinfo").read_text().splitlines()}
    if mount not in mount_points or not os.access(media, os.W_OK | os.X_OK):
        raise RuntimeError("Commercial media volume is missing or unwritable")
    if reuse_staging:
        nested_mount = any(point != mount and point.is_relative_to(mount) and media.is_relative_to(point)
                           for point in mount_points)
        if media.resolve() != media or not media.is_dir() or media.stat().st_dev != mount.stat().st_dev or nested_mount:
            raise RuntimeError("Commercial media must be a real directory on the reused volume")


def verify_reused_database_acl(connection):
    unauthorized = connection.execute(text("""
        SELECT has_database_privilege(r.oid, d.oid, 'CONNECT')
        FROM pg_catalog.pg_roles r CROSS JOIN pg_catalog.pg_database d
        WHERE (d.datname = 'ai_flower_staging' AND r.rolname IN (:runtime, :migrator))
           OR (d.datname = :commercial AND r.rolname IN ('flower_staging_api', 'flower_staging_migrator'))
    """), {"runtime": RUNTIME_ROLE, "migrator": MIGRATION_ROLE, "commercial": DATABASE}).scalars().all()
    if len(unauthorized) != 4 or any(unauthorized):
        raise RuntimeError("Staging and commercial roles must be denied CONNECT to each other's databases")
    public_grants = connection.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM pg_catalog.pg_database d
            CROSS JOIN LATERAL aclexplode(COALESCE(d.datacl, acldefault('d', d.datdba))) acl
            WHERE d.datname = :commercial AND acl.grantee = 0
              AND acl.privilege_type IN ('CONNECT', 'TEMPORARY', 'CREATE')
        )
    """), {"commercial": DATABASE})
    if public_grants:
        raise RuntimeError("The commercial database grants privileges to PUBLIC")


def verify_database(engine, *, reuse_staging=False):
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
        if reuse_staging:
            verify_reused_database_acl(connection)
            if connection.scalar(text("SELECT has_database_privilege(current_user, current_database(), 'TEMP')")):
                raise RuntimeError("Commercial runtime must not have TEMP privilege on the reused server")


def verify_ledger(engine):
    with engine.connect() as connection:
        contaminated = connection.scalar(text("""
            SELECT EXISTS (SELECT 1 FROM payments WHERE method = 'DEMO')
                OR EXISTS (SELECT 1 FROM wallet_transactions WHERE tx_type = 'TOPUP')
        """))
        if contaminated:
            raise RuntimeError("Commercial database contains demo payments or wallet top-ups")
        if connection.dialect.name == 'postgresql' and connection.scalar(text(
            "SELECT to_regclass('public.customer_wallet_fundings') IS NOT NULL"
        )):
            w03_present = connection.scalar(text("SELECT to_regclass('public.w03_funding_resolution') IS NOT NULL"))
            resolution_check = """
                OR EXISTS (SELECT FROM public.w03_funding_resolution decision
                           WHERE decision.ledger_id=ledger.id AND decision.status='RELEASED'
                             AND decision.provider=receipt.provider AND decision.transaction_id=receipt.transaction_id)
            """ if w03_present else ""
            unbound = connection.scalar(text("""
                SELECT EXISTS (
                    SELECT FROM public.wallet_transactions ledger
                    JOIN public.wallets wallet ON wallet.id = ledger.wallet_id
                    WHERE ledger.tx_type IN ('PAYOS_TOPUP', 'SELLER_PAYOS_TOPUP') AND NOT EXISTS (
                        SELECT FROM public.customer_wallet_fundings funding
                        JOIN public.external_payment_receipts receipt ON receipt.wallet_funding_id = funding.id
                        WHERE funding.ledger_id = ledger.id AND funding.customer_id = wallet.user_id
                          AND funding.status = 'PAID' AND ledger.status = 'COMPLETED'
                          AND (receipt.disposition = 'APPLIED' """ + resolution_check + """)
                          AND receipt.amount_vnd = funding.amount_vnd AND ledger.amount = funding.amount_vnd
                    )
                )
            """))
            if unbound:
                raise RuntimeError("Commercial wallet credit has no matching payOS receipt")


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
        select_ok, insert_ok, can_rewrite, has_money_policy, has_voucher_terms, has_loyalty, has_funding = connection.execute(text("""
            SELECT has_table_privilege(current_user, 'public.commercial_order_origin', 'SELECT'),
                   has_table_privilege(current_user, 'public.commercial_order_origin', 'INSERT'),
                   has_table_privilege(current_user, 'public.commercial_order_origin', 'UPDATE,DELETE,TRUNCATE,TRIGGER')
                OR has_any_column_privilege(current_user, 'public.commercial_order_origin', 'UPDATE'),
                   EXISTS (SELECT 1 FROM pg_attribute
                           WHERE attrelid = 'public.commercial_order_origin'::regclass
                             AND attname = 'money_version' AND NOT attisdropped),
                   to_regclass('public.commercial_voucher_terms') IS NOT NULL,
                   to_regclass('public.crm_loyalty_order_policy') IS NOT NULL
                   AND to_regclass('public.commercial_loyalty_checkout') IS NOT NULL
                   AND to_regclass('public.commercial_loyalty_parcel_discount') IS NOT NULL
                   AND to_regclass('public.commercial_loyalty_item_discount') IS NOT NULL
                   AND EXISTS (SELECT FROM pg_attribute WHERE attrelid=to_regclass('public.crm_loyalty_ledger')
                               AND attname='parcel_id' AND NOT attisdropped),
                   to_regclass('public.commercial_voucher_item_funding') IS NOT NULL
                   AND to_regclass('public.commercial_voucher_funding_drafts') IS NOT NULL
                   AND to_regclass('public.commercial_voucher_funding_approvals') IS NOT NULL
                   AND to_regclass('public.commercial_parcel_subsidy_commission') IS NOT NULL
                   AND to_regclass('public.commercial_voucher_funding_refunds') IS NOT NULL
        """)).one()
    if not select_ok or not insert_ok or can_rewrite:
        raise RuntimeError("Commercial runtime requires append-only order provenance")
    if not has_money_policy:
        raise RuntimeError("Commercial whole VND migration is required")
    if not has_voucher_terms:
        raise RuntimeError("Commercial voucher terms migration is required")
    if not has_loyalty:
        raise RuntimeError("Commercial loyalty ledger migration is required")
    if not has_funding:
        raise RuntimeError("Commercial voucher funding migration is required")


def order_origin(mode, customer_id, owner_customer_ids):
    if mode == "TEST":
        return "TEST"
    if mode != "LIVE":
        raise ValueError("Unknown commercial database provenance")
    return "LIVE_OWNER_PILOT" if customer_id in owner_customer_ids else "LIVE_CUSTOMER"


def pilot_capacity_available(db, amount, customer_id, total_cap, customer_daily_cap, *, wallet_payment=False):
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
    from app.config import settings

    if settings.commercial_public_checkout_enabled:
        from app.services.wallet_funding import reserved_customer_funds, schema_exists

        if schema_exists(db):
            reserved = reserved_customer_funds(db)
            total += max(0, reserved - amount) if wallet_payment else reserved
    # Fail closed even for cancelled/refunded orders, so a refund never recycles the pilot allowance.
    return total + amount <= total_cap and daily_total + amount <= customer_daily_cap
