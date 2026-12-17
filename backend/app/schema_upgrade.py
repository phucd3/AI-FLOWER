import argparse
import os
from contextlib import nullcontext

from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from app.database import Base, engine
from app.config import settings
from app import models as _models  # Ensure all ORM tables are registered.
from app.social_models import SOCIAL_TABLES
from app.onboarding_models import ONBOARDING_TABLE_NAMES
from app.admin_operations_models import ADMIN_OPERATIONS_TABLE_NAMES
from app.external_shipping_models import EXTERNAL_SHIPPING_TABLE_NAMES
from app.services.social_oauth import available_providers

SOCIAL_TABLE_NAMES = {table.name for table in SOCIAL_TABLES}
COMMUNITY_TABLE_NAMES = frozenset({'marketplace_shop_follows', 'marketplace_voucher_publications', 'marketplace_customer_vouchers'})

# main imports the Commercial router's ORM declarations even when that router
# is not mounted. Academic neither exposes those endpoints nor enables their
# shared loyalty/voucher helpers, and its bootstrap intentionally omits them.
# Keep this explicit: unknown tables and every Commercial check still apply.
ACADEMIC_UNUSED_COMMERCIAL_CRM_TABLES = frozenset({
    'crm_customer_profiles', 'crm_marketing_consent_events', 'crm_policy_versions',
    'crm_loyalty_ledger', 'crm_campaigns', 'crm_support_tickets', 'crm_support_ticket_events',
})
ACADEMIC_UNUSED_ADMIN_OPERATIONS_TABLES = frozenset(ADMIN_OPERATIONS_TABLE_NAMES)


def upgrade_schema(*, target_engine=engine, connection=None):
    transaction = target_engine.begin() if connection is None else nullcontext(connection)
    with transaction as connection:
        connection.execute(text("SET LOCAL lock_timeout = '15s'"))
        connection.execute(text("SELECT pg_advisory_xact_lock(414914059, 1)"))
        # Feature-ledger/calendar tables are release migrations, not startup
        # bootstrap DDL. Leave their creation to the separately approved
        # migration step; readiness checks below fail closed when a feature is
        # enabled before its migration has been applied.
        release_migration_tables = (
            _models.SELLER_FINANCE_TABLES | _models.FINANCIAL_RECONCILIATION_TABLES
            | _models.DELIVERY_CALENDAR_TABLES | _models.PARCEL_PRICING_TABLES | SOCIAL_TABLE_NAMES | ONBOARDING_TABLE_NAMES
            | ADMIN_OPERATIONS_TABLE_NAMES | EXTERNAL_SHIPPING_TABLE_NAMES | COMMUNITY_TABLE_NAMES
        )
        bootstrap_tables = [table for table in Base.metadata.sorted_tables
                            if table.name not in release_migration_tables]
        Base.metadata.create_all(bind=connection, tables=bootstrap_tables)
        statements = [
            "CREATE EXTENSION IF NOT EXISTS vector",
            """CREATE TABLE IF NOT EXISTS product_embeddings (
                product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
                embedding_model VARCHAR(120) NOT NULL,
                embedding_version VARCHAR(80) NOT NULL,
                embedding vector(1536) NOT NULL,
                document_hash VARCHAR(64) NOT NULL,
                embedded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (product_id, embedding_model, embedding_version)
            )""",
            "CREATE INDEX IF NOT EXISTS ix_product_embeddings_cosine ON product_embeddings USING hnsw (embedding vector_cosine_ops)",
            "CREATE INDEX IF NOT EXISTS ix_product_embeddings_model_version ON product_embeddings(embedding_model, embedding_version)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS latitude NUMERIC(10,7)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS longitude NUMERIC(10,7)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS location_updated_at TIMESTAMP NULL",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS code VARCHAR(40)",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_shops_code ON shops(code) WHERE code IS NOT NULL",
            "UPDATE shops SET code = 'SHOP-' || LPAD(id::text, 6, '0') WHERE code IS NULL",
            "ALTER TABLE products ADD COLUMN IF NOT EXISTS video_urls JSONB NOT NULL DEFAULT '[]'::jsonb",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS order_code VARCHAR(50)",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_orders_order_code ON orders(order_code) WHERE order_code IS NOT NULL",
            "UPDATE orders SET order_code = 'ORD-' || LPAD(id::text, 8, '0') WHERE order_code IS NULL",
            "ALTER TABLE customer_addresses ADD COLUMN IF NOT EXISTS latitude NUMERIC(10,7)",
            "ALTER TABLE customer_addresses ADD COLUMN IF NOT EXISTS longitude NUMERIC(10,7)",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_latitude NUMERIC(10,7)",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_longitude NUMERIC(10,7)",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_distance_source VARCHAR(20)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS recipient_latitude NUMERIC(10,7)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS recipient_longitude NUMERIC(10,7)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS distance_source VARCHAR(20)",
            "ALTER TABLE driver_profiles ADD COLUMN IF NOT EXISTS location_updated_at TIMESTAMP NULL",
            "CREATE INDEX IF NOT EXISTS ix_driver_locations_driver_recorded ON driver_locations(driver_id, recorded_at DESC)",
            """DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_shops_latitude') THEN ALTER TABLE shops ADD CONSTRAINT ck_shops_latitude CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90); END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_shops_longitude') THEN ALTER TABLE shops ADD CONSTRAINT ck_shops_longitude CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180); END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_customer_addresses_latitude') THEN ALTER TABLE customer_addresses ADD CONSTRAINT ck_customer_addresses_latitude CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90); END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_customer_addresses_longitude') THEN ALTER TABLE customer_addresses ADD CONSTRAINT ck_customer_addresses_longitude CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180); END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_orders_shipping_latitude') THEN ALTER TABLE orders ADD CONSTRAINT ck_orders_shipping_latitude CHECK (shipping_latitude IS NULL OR shipping_latitude BETWEEN -90 AND 90); END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_orders_shipping_longitude') THEN ALTER TABLE orders ADD CONSTRAINT ck_orders_shipping_longitude CHECK (shipping_longitude IS NULL OR shipping_longitude BETWEEN -180 AND 180); END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_deliveries_recipient_latitude') THEN ALTER TABLE deliveries ADD CONSTRAINT ck_deliveries_recipient_latitude CHECK (recipient_latitude IS NULL OR recipient_latitude BETWEEN -90 AND 90); END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_deliveries_recipient_longitude') THEN ALTER TABLE deliveries ADD CONSTRAINT ck_deliveries_recipient_longitude CHECK (recipient_longitude IS NULL OR recipient_longitude BETWEEN -180 AND 180); END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_driver_profiles_latitude') THEN ALTER TABLE driver_profiles ADD CONSTRAINT ck_driver_profiles_latitude CHECK (current_lat IS NULL OR current_lat BETWEEN -90 AND 90); END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_driver_profiles_longitude') THEN ALTER TABLE driver_profiles ADD CONSTRAINT ck_driver_profiles_longitude CHECK (current_lng IS NULL OR current_lng BETWEEN -180 AND 180); END IF;
            END $$""",
            # Shop-based fulfilment: infer historical ownership only when the
            # seller order's items all point to one shop owned by that seller.
            "ALTER TABLE seller_orders ADD COLUMN IF NOT EXISTS shop_id INTEGER",
            "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS shop_id INTEGER",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS shop_id INTEGER",
            """UPDATE order_items oi SET shop_id = p.shop_id
               FROM products p WHERE oi.shop_id IS NULL AND p.id = oi.product_id""",
            """WITH shop_mapping AS (
                   SELECT so.id, MIN(p.shop_id) AS shop_id
                   FROM seller_orders so
                   JOIN order_items oi ON oi.order_id = so.order_id AND oi.seller_id = so.seller_id
                   JOIN products p ON p.id = oi.product_id
                   JOIN shops s ON s.id = p.shop_id
                   WHERE so.shop_id IS NULL
                   GROUP BY so.id
                   HAVING COUNT(DISTINCT p.shop_id) = 1 AND BOOL_AND(s.seller_id = so.seller_id)
               )
               UPDATE seller_orders so SET shop_id = shop_mapping.shop_id
               FROM shop_mapping WHERE so.id = shop_mapping.id""",
            """DO $$ BEGIN
                   IF EXISTS (SELECT 1 FROM seller_orders WHERE shop_id IS NULL) THEN
                       RAISE EXCEPTION 'Shop mapping required: seller_orders contain rows without exactly one verifiable shop. Map/split those orders manually, then restart.';
                   END IF;
                   IF EXISTS (
                       SELECT 1 FROM seller_orders GROUP BY order_id, shop_id HAVING COUNT(*) > 1
                   ) THEN
                       RAISE EXCEPTION 'Shop mapping required: duplicate seller_orders exist for one order and shop; resolve them manually, then restart.';
                   END IF;
               END $$""",
            """UPDATE deliveries d SET shop_id = so.shop_id
               FROM seller_orders so WHERE d.shop_id IS NULL AND d.seller_order_id = so.id""",
            """DO $$ BEGIN
                   IF EXISTS (SELECT 1 FROM order_items WHERE shop_id IS NULL) THEN
                       RAISE EXCEPTION 'Shop mapping required: order_items contain products without a shop.';
                   END IF;
                   IF EXISTS (
                       SELECT 1 FROM deliveries d JOIN seller_orders so ON so.id = d.seller_order_id
                       WHERE d.shop_id IS NULL OR d.shop_id <> so.shop_id
                   ) THEN
                       RAISE EXCEPTION 'Shop mapping required: delivery shop does not match its seller order.';
                   END IF;
               END $$""",
            "ALTER TABLE seller_orders ALTER COLUMN shop_id SET NOT NULL",
            "ALTER TABLE order_items ALTER COLUMN shop_id SET NOT NULL",
            "ALTER TABLE deliveries ALTER COLUMN shop_id SET NOT NULL",
            """DO $$ BEGIN
                   IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_seller_orders_shop_id_shops' AND conrelid = 'seller_orders'::regclass) THEN
                       ALTER TABLE seller_orders ADD CONSTRAINT fk_seller_orders_shop_id_shops FOREIGN KEY (shop_id) REFERENCES shops(id);
                   END IF;
                   IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_order_items_shop_id_shops' AND conrelid = 'order_items'::regclass) THEN
                       ALTER TABLE order_items ADD CONSTRAINT fk_order_items_shop_id_shops FOREIGN KEY (shop_id) REFERENCES shops(id);
                   END IF;
                   IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_deliveries_shop_id_shops' AND conrelid = 'deliveries'::regclass) THEN
                       ALTER TABLE deliveries ADD CONSTRAINT fk_deliveries_shop_id_shops FOREIGN KEY (shop_id) REFERENCES shops(id);
                   END IF;
               END $$""",
            "CREATE INDEX IF NOT EXISTS ix_seller_orders_shop_id ON seller_orders(shop_id)",
            "CREATE INDEX IF NOT EXISTS ix_order_items_shop_id ON order_items(shop_id)",
            "CREATE INDEX IF NOT EXISTS ix_deliveries_shop_id ON deliveries(shop_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_seller_orders_order_shop ON seller_orders(order_id, shop_id)",
            "ALTER TABLE products ADD COLUMN IF NOT EXISTS rating NUMERIC(2,1)",
            "ALTER TABLE products ADD COLUMN IF NOT EXISTS review_count INTEGER DEFAULT 0",
            "ALTER TABLE products ADD COLUMN IF NOT EXISTS image_url VARCHAR(1000)",
            "ALTER TABLE products ADD COLUMN IF NOT EXISTS image_urls JSONB NOT NULL DEFAULT '[]'::jsonb",
            "ALTER TABLE product_variants ADD COLUMN IF NOT EXISTS image_urls JSONB NOT NULL DEFAULT '[]'::jsonb",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS city VARCHAR(100)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS district VARCHAR(100)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS service_area VARCHAR(255)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS delivery_radius_km NUMERIC(6,2)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS delivery_fee NUMERIC(12,2) DEFAULT 30000",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS opening_time VARCHAR(10)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS closing_time VARCHAR(10)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS hourly_delivery_capacity INTEGER NOT NULL DEFAULT 5",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS express_enabled BOOLEAN NOT NULL DEFAULT TRUE",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS express_radius_km NUMERIC(6,2)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS express_fee NUMERIC(12,2) NOT NULL DEFAULT 20000",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS express_capacity INTEGER NOT NULL DEFAULT 5",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS fast_enabled BOOLEAN NOT NULL DEFAULT FALSE",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS scheduled_enabled BOOLEAN NOT NULL DEFAULT TRUE",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS driver_earning_rate NUMERIC(5,4) NOT NULL DEFAULT 0.8000",
            "ALTER TABLE delivery_jobs ALTER COLUMN rejected_driver_ids TYPE JSONB USING rejected_driver_ids::jsonb",
            "ALTER TABLE delivery_jobs ALTER COLUMN rejected_driver_ids SET DEFAULT '[]'::jsonb",
            "ALTER TABLE delivery_jobs ALTER COLUMN otp_attempts SET DEFAULT 0",
            """CREATE TABLE IF NOT EXISTS delivery_slots (
                id SERIAL PRIMARY KEY,
                shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                time_slot VARCHAR(40) NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                capacity INTEGER NULL,
                CONSTRAINT uq_delivery_slots_shop_slot UNIQUE (shop_id, time_slot),
                CONSTRAINT ck_delivery_slots_capacity_positive CHECK (capacity IS NULL OR capacity > 0)
            )""",
            "CREATE INDEX IF NOT EXISTS ix_delivery_slots_shop_id ON delivery_slots(shop_id)",
            """INSERT INTO delivery_jobs (delivery_id, status, rejected_driver_ids, otp_attempts)
               SELECT d.id, 'CREATED', '[]'::jsonb, 0 FROM deliveries d
               ON CONFLICT (delivery_id) DO NOTHING""",
            """INSERT INTO delivery_events (delivery_id, delivery_job_id, event_type, from_status, to_status, metadata)
               SELECT j.delivery_id, j.id, 'LEGACY_IMPORTED', NULL, 'CREATED', '{"source":"v3.3 startup upgrade"}'::jsonb
               FROM delivery_jobs j
               WHERE NOT EXISTS (SELECT 1 FROM delivery_events e WHERE e.delivery_job_id = j.id)""",
            """INSERT INTO delivery_slots (shop_id, time_slot, is_active, capacity)
               SELECT s.id, slot.time_slot, TRUE, NULL FROM shops s
               CROSS JOIN (VALUES ('08:00-09:00'),('09:00-10:00'),('10:00-11:00'),('11:00-12:00'),
                   ('13:00-14:00'),('14:00-15:00'),('15:00-16:00'),('16:00-17:00'),
                   ('17:00-18:00'),('18:00-19:00'),('19:00-20:00'),('20:00-21:00')) AS slot(time_slot)
               ON CONFLICT (shop_id, time_slot) DO NOTHING""",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS image_url VARCHAR(1000)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS image_urls JSONB NOT NULL DEFAULT '[]'::jsonb",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS tagline VARCHAR(200)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS announcement VARCHAR(400)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS hero_image_url VARCHAR(1000)",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS featured_product_ids JSONB NOT NULL DEFAULT '[]'::jsonb",
            "ALTER TABLE shops ADD COLUMN IF NOT EXISTS promo_banners JSONB NOT NULL DEFAULT '[]'::jsonb",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS message_type VARCHAR(20) DEFAULT 'TEXT'",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS product_id INTEGER NULL",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS variant_id INTEGER NULL",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS quantity INTEGER NULL",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS option_ids JSONB DEFAULT '[]'::jsonb",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS unit_price NUMERIC(12,2) NULL",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS quote_status VARCHAR(20) NULL",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS quote_note TEXT NULL",
            "ALTER TABLE cart_items ADD COLUMN IF NOT EXISTS custom_unit_price NUMERIC(12,2) NULL",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_city VARCHAR(100)",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_district VARCHAR(100)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS shipping_city VARCHAR(100)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS shipping_district VARCHAR(100)",
            "ALTER TABLE orders ALTER COLUMN requested_time_slot SET DEFAULT '17:00-18:00'",
            "ALTER TABLE deliveries ALTER COLUMN time_slot SET DEFAULT '17:00-18:00'",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMP NULL",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS subtotal NUMERIC(12,2) NOT NULL DEFAULT 0",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS discount_amount NUMERIC(12,2) NOT NULL DEFAULT 0",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS voucher_code VARCHAR(40)",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_type VARCHAR(20) NOT NULL DEFAULT 'STANDARD'",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_distance_km NUMERIC(8,2)",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_eta_min INTEGER",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_eta_max INTEGER",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS delivery_type VARCHAR(20) NOT NULL DEFAULT 'STANDARD'",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS distance_km NUMERIC(8,2)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS eta_min INTEGER",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS eta_max INTEGER",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS provider VARCHAR(40)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS provider_delivery_id VARCHAR(120)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS driver_name VARCHAR(120)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS driver_phone VARCHAR(30)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS tracking_url VARCHAR(1000)",
            "ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS last_webhook_id VARCHAR(160)",
            """CREATE TABLE IF NOT EXISTS vouchers (
                id SERIAL PRIMARY KEY, code VARCHAR(40) NOT NULL UNIQUE, name VARCHAR(160) NOT NULL,
                discount_type VARCHAR(20) NOT NULL, discount_value NUMERIC(12,2) NOT NULL,
                max_discount NUMERIC(12,2), min_subtotal NUMERIC(12,2) NOT NULL DEFAULT 0,
                starts_at TIMESTAMP NULL, ends_at TIMESTAMP NULL, usage_limit INTEGER NULL,
                per_customer_limit INTEGER NOT NULL DEFAULT 1, used_count INTEGER NOT NULL DEFAULT 0,
                scope VARCHAR(20) NOT NULL DEFAULT 'PLATFORM', shop_id INTEGER NULL REFERENCES shops(id),
                seller_id INTEGER NULL REFERENCES sellers(id), is_active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT ck_voucher_discount_type CHECK (discount_type IN ('PERCENTAGE','FIXED')),
                CONSTRAINT ck_voucher_scope CHECK (scope IN ('PLATFORM','SHOP'))
            )""",
            "CREATE INDEX IF NOT EXISTS ix_vouchers_code ON vouchers(code)",
            "CREATE INDEX IF NOT EXISTS ix_vouchers_shop_id ON vouchers(shop_id)",
            """CREATE TABLE IF NOT EXISTS voucher_redemptions (
                id SERIAL PRIMARY KEY, voucher_id INTEGER NOT NULL REFERENCES vouchers(id),
                customer_id INTEGER NOT NULL REFERENCES users(id), order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id),
                code VARCHAR(40) NOT NULL, discount_amount NUMERIC(12,2) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_voucher_redemption_order UNIQUE (voucher_id, customer_id, order_id)
            )""",
            "CREATE INDEX IF NOT EXISTS ix_voucher_redemptions_customer_id ON voucher_redemptions(customer_id)",
            """CREATE TABLE IF NOT EXISTS customer_addresses (
                id SERIAL PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                recipient_name VARCHAR(120) NOT NULL,
                recipient_phone VARCHAR(30) NOT NULL,
                city VARCHAR(100),
                district VARCHAR(100),
                address VARCHAR(255) NOT NULL,
                note TEXT,
                is_default BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_customer_address UNIQUE (customer_id, recipient_phone, address)
            )""",
            "CREATE INDEX IF NOT EXISTS ix_customer_addresses_customer_id ON customer_addresses(customer_id)",
            """CREATE TABLE IF NOT EXISTS email_otps (
                id SERIAL PRIMARY KEY,
                email VARCHAR(255) NOT NULL,
                purpose VARCHAR(30) NOT NULL,
                code_hash VARCHAR(64) NOT NULL,
                expires_at TIMESTAMP NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                consumed_at TIMESTAMP NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )""",
            "CREATE INDEX IF NOT EXISTS ix_email_otps_email ON email_otps(email)",
            "CREATE INDEX IF NOT EXISTS ix_email_otps_purpose ON email_otps(purpose)",
            "CREATE INDEX IF NOT EXISTS ix_email_otps_expires_at ON email_otps(expires_at)",
            """CREATE TABLE IF NOT EXISTS inventory_batches (
                id SERIAL PRIMARY KEY,
                variant_id INTEGER NOT NULL REFERENCES product_variants(id) ON DELETE CASCADE,
                batch_code VARCHAR(80) NOT NULL,
                received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at DATE NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity >= 0),
                available_quantity INTEGER NOT NULL CHECK (available_quantity >= 0),
                wasted_quantity INTEGER NOT NULL DEFAULT 0 CHECK (wasted_quantity >= 0),
                status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
                CONSTRAINT uq_inventory_batch_variant_code UNIQUE (variant_id, batch_code)
            )""",
            "CREATE INDEX IF NOT EXISTS ix_inventory_batches_variant_id ON inventory_batches(variant_id)",
            "CREATE INDEX IF NOT EXISTS ix_inventory_batches_expires_at ON inventory_batches(expires_at)",
            "CREATE INDEX IF NOT EXISTS ix_inventory_batches_status ON inventory_batches(status)",
            """CREATE TABLE IF NOT EXISTS reviews (
                id SERIAL PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
                order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
                rating INTEGER NOT NULL CHECK (rating >= 1 AND rating <= 5),
                comment TEXT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_review_customer_product_order UNIQUE (customer_id, product_id, order_id)
            )""",
            "CREATE INDEX IF NOT EXISTS ix_reviews_product_id ON reviews(product_id)",
            "CREATE INDEX IF NOT EXISTS ix_reviews_customer_id ON reviews(customer_id)",
        ]
        for statement in statements:
            connection.execute(text(statement))
        from app.review_migration import upgrade_reviews
        upgrade_reviews(connection)
        from app.services.grab_webhook_log import upgrade_webhook_log
        upgrade_webhook_log(connection)
        from app.dispatch_migration import upgrade_dispatch
        upgrade_dispatch(connection)


def verify_schema_ready(*, target_engine=engine):
    """Check the application schema, including non-ORM vector storage, read-only."""
    try:
        inspector = inspect(target_engine)
        available_tables = set(inspector.get_table_names())
        missing = []
        with target_engine.connect() as connection:
            vector, embedding, cosine_index = connection.execute(text("""
                SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector'),
                       (SELECT format_type(atttypid, atttypmod) FROM pg_attribute
                        WHERE attrelid = to_regclass('product_embeddings')
                          AND attname = 'embedding' AND NOT attisdropped),
                       EXISTS (SELECT 1 FROM pg_index
                               WHERE indrelid = to_regclass('product_embeddings')
                                 AND indexrelid = to_regclass('ix_product_embeddings_cosine')
                                 AND indisvalid)
            """)).one()
        if not vector:
            missing.append("PostgreSQL vector extension")
        if embedding != "vector(1536)":
            missing.append("product_embeddings.embedding vector(1536)")
        if not cosine_index:
            missing.append("product_embeddings cosine index")
        social_enabled = bool(available_providers())
        for table in Base.metadata.sorted_tables:
            if table.name in COMMUNITY_TABLE_NAMES and not settings.marketplace_community_enabled:
                continue
            if table.name in EXTERNAL_SHIPPING_TABLE_NAMES and not (settings.commercial_live and settings.commercial_data_mode=='TEST'):
                continue
            if settings.academic_demo and table.name in (ACADEMIC_UNUSED_COMMERCIAL_CRM_TABLES | ACADEMIC_UNUSED_ADMIN_OPERATIONS_TABLES):
                continue
            if table.name in SOCIAL_TABLE_NAMES and not social_enabled:
                continue
            if table.name in ONBOARDING_TABLE_NAMES and not (
                settings.onboarding_available or settings.social_google_public_signup_enabled
            ):
                continue
            if table.name in _models.SELLER_FINANCE_TABLES and not settings.seller_finance_enabled:
                continue
            if table.name in _models.FINANCIAL_RECONCILIATION_TABLES and not settings.financial_reconciliation_enabled:
                continue
            if table.name in _models.DELIVERY_CALENDAR_TABLES and not settings.delivery_calendar_enabled:
                continue
            if table.name in _models.PARCEL_PRICING_TABLES and settings.parcel_pricing is None:
                continue
            if table.name not in available_tables:
                missing.append(f"table {table.name}")
                continue
            available_columns = {column["name"]: column for column in inspector.get_columns(table.name)}
            missing.extend(
                f"column {table.name}.{column.name}"
                for column in table.columns
                if column.name not in available_columns
            )
            if table.name == "products" and "rating" in available_columns:
                rating = available_columns["rating"]
                if not rating["nullable"] or rating["default"] is not None:
                    missing.append("nullable products.rating without a default (review migration v4.4)")
                count = available_columns.get("review_count")
                if count and (count["nullable"] or count["default"] != "0"):
                    missing.append("non-null products.review_count with default 0 (review migration v4.4)")
    except SQLAlchemyError as exc:
        raise RuntimeError(
            "Database readiness check failed without applying schema changes. "
            "Confirm the database target and use its documented schema command. "
            f"Cause: {type(exc).__name__}."
        ) from None

    if missing:
        details = ", ".join(missing[:20])
        remainder = len(missing) - 20
        if remainder > 0:
            details += f", and {remainder} more"
        raise RuntimeError(
            f"Database schema is not ready; missing {details}. Startup did not "
            "change the database. Use the documented schema command for the verified target."
        )


def verify_dev_database(expected_database: str) -> None:
    """Refuse schema writes unless the exact target is a local DEV/demo database."""
    app_env = os.environ.get("APP_ENV", "").strip().lower()
    allowed_prefix = {
        "dev": "ai_flower_dev_",
        "development": "ai_flower_dev_",
        "demo": "ai_flower_demo_",
    }.get(app_env)
    if allowed_prefix is None:
        raise SystemExit("Refusing schema changes: set APP_ENV=development or demo explicitly.")
    if not expected_database.startswith(allowed_prefix):
        raise SystemExit(
            "Refusing schema changes: expected database name prefix does not "
            "match APP_ENV."
        )

    url = make_url(settings.database_url)
    if url.database != expected_database:
        raise SystemExit(
            "Refusing schema changes: DATABASE_URL database name does not "
            "match --dev-database-name."
        )
    if url.host not in {"localhost", "127.0.0.1", "::1"}:
        raise SystemExit(
            "Refusing schema changes: the database host must be loopback for "
            "this DEV-only command."
        )

    try:
        with engine.connect() as connection:
            actual_database = connection.execute(
                text("SELECT current_database()")
            ).scalar_one()
    except SQLAlchemyError as exc:
        raise SystemExit(
            "Refusing schema changes: could not verify the database identity "
            f"({type(exc).__name__})."
        ) from None
    if actual_database != expected_database:
        raise SystemExit(
            "Refusing schema changes: connected database identity does not "
            "match --dev-database-name."
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Apply the existing schema upgrade to an explicitly verified local DEV database."
    )
    parser.add_argument(
        "--dev-database-name",
        required=True,
        help="Exact database name; must begin with ai_flower_dev_.",
    )
    args = parser.parse_args()
    verify_dev_database(args.dev_database_name)
    upgrade_schema()
    verify_schema_ready()
    print(f"Schema upgrade and readiness check completed for DEV database {args.dev_database_name}.")


if __name__ == "__main__":
    main()
