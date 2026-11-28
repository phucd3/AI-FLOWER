"""One-shot bootstrap and credentialed seed for the dedicated Academic database."""

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import os
import re
from uuid import UUID, uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.config import settings
from app.models import Cart, Category, CustomerAddress, DeliverySlot, DeliveryZone, DriverProfile
from app.models import InventoryBatch, Product, ProductVariant, Seller, Shop, User, Wallet
from app.schema_upgrade import upgrade_schema
from app.services.social_oauth import available_providers
from app.social_models import SOCIAL_TABLES
from app.onboarding_models import ONBOARDING_TABLES
from app.services.delivery_service import DEFAULT_DELIVERY_SLOTS


DATABASE = "ai_flower_academic_demo"
RUNTIME_ROLE = "flower_academic_api"
MIGRATION_ROLE = "flower_academic_migrator"
SCHEMA_VERSION = "20261124.4"
BOOTSTRAP_LOCK = 414914060


def verify_environment() -> None:
    if not settings.academic_demo or os.environ.get("RAILWAY_ENVIRONMENT_NAME") != "academic-demo":
        raise ValueError("Expected dedicated Academic Demo environment")
    for scope in ("PROJECT", "ENVIRONMENT"):
        expected = os.environ.get(f"ACADEMIC_RAILWAY_{scope}_ID")
        if not expected or not UUID(expected).int or expected != os.environ.get(f"RAILWAY_{scope}_ID"):
            raise ValueError("Railway environment identity mismatch")


def migration_engine():
    url = make_url(os.environ["ACADEMIC_MIGRATION_DATABASE_URL"])
    runtime = make_url(settings.database_url)
    if (url.get_backend_name() != "postgresql" or url.database != DATABASE or url.username != MIGRATION_ROLE
            or url.host != runtime.host or url.port not in (None, 5432) or not url.password or url.query):
        raise ValueError("Unexpected Academic migration URL")
    return create_engine(url.set(drivername="postgresql+psycopg"))


def verify_identity(connection, role: str) -> None:
    identity = connection.execute(text("""
        SELECT current_database(), current_user, session_user,
               current_setting('server_version_num')::int / 10000
    """)).one()
    if identity != (DATABASE, role, role, 16):
        raise ValueError("Unexpected database, role or PostgreSQL major version")
    if not connection.scalar(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")):
        raise ValueError("DB administrator must preinstall pgvector in the Academic database")


def verify_runtime(engine) -> None:
    with engine.connect() as connection:
        verify_identity(connection, RUNTIME_ROLE)
        status = connection.execute(text("""
            SELECT version,
                   has_schema_privilege(current_user, 'public', 'CREATE')
                   OR has_database_privilege(current_user, current_database(), 'CREATE')
                   OR has_database_privilege(current_user, current_database(), 'TEMP')
                   OR r.rolsuper OR r.rolcreatedb OR r.rolcreaterole
                   OR pg_has_role(current_user, 'flower_academic_migrator', 'MEMBER')
            FROM academic_schema_version, pg_roles r WHERE r.rolname = current_user
        """)).one()
        if status != (SCHEMA_VERSION, False):
            raise ValueError("Unexpected Academic schema version or API privileges")
        connection.execute(text("SELECT 1 FROM academic_rate_buckets LIMIT 0"))
        if settings.public_registration_enabled or settings.social_google_public_signup_enabled:
            for table in ONBOARDING_TABLES:
                connection.execute(table.select().limit(0))
        if available_providers() or settings.public_registration_enabled:
            if available_providers():
                for table in SOCIAL_TABLES:
                    connection.execute(table.select().limit(0))
            if not connection.scalar(text("SELECT to_regclass('public.uq_academic_users_email_lower')")):
                raise ValueError('Missing Academic OAuth e-mail constraint')


def migrate_social_auth(connection):
    verify_identity(connection, MIGRATION_ROLE)
    connection.execute(text("SET LOCAL lock_timeout = '15s'"))
    connection.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": BOOTSTRAP_LOCK})
    if connection.scalar(text("SELECT version FROM academic_schema_version")) != SCHEMA_VERSION:
        raise ValueError('Expected the Academic baseline before OAuth migration')
    User.metadata.create_all(connection, tables=SOCIAL_TABLES)
    connection.execute(text('ALTER TABLE academic_oauth_attempts ADD COLUMN IF NOT EXISTS registration_terms varchar(32)'))
    connection.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS uq_academic_users_email_lower ON users (lower(email))'))
    for table in SOCIAL_TABLES:
        connection.execute(text(f'GRANT SELECT, INSERT, DELETE ON {table.name} TO {RUNTIME_ROLE}'))


def migrate_onboarding(connection):
    migrate_social_auth(connection)
    User.metadata.create_all(connection, tables=ONBOARDING_TABLES)
    connection.execute(text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON academic_pending_registrations TO {RUNTIME_ROLE}'))
    connection.execute(text(f'GRANT SELECT, INSERT, UPDATE ON academic_onboarding TO {RUNTIME_ROLE}'))
    connection.execute(text(f'GRANT SELECT, INSERT ON academic_onboarding_decisions TO {RUNTIME_ROLE}'))
    connection.execute(text(f'GRANT USAGE ON SEQUENCE academic_onboarding_decisions_id_seq TO {RUNTIME_ROLE}'))


def bootstrap(connection) -> None:
    verify_identity(connection, MIGRATION_ROLE)
    connection.execute(text("SET LOCAL lock_timeout = '15s'"))
    connection.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": BOOTSTRAP_LOCK})
    if connection.scalar(text("SELECT to_regclass('public.academic_schema_version')")):
        if connection.scalar(text("SELECT version FROM academic_schema_version")) != SCHEMA_VERSION:
            raise ValueError("Unknown Academic schema version")
        return
    if connection.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'public')")):
        raise ValueError("Academic bootstrap requires an empty application schema")
    upgrade_schema(connection=connection)
    connection.execute(text("""
        CREATE TABLE academic_rate_buckets (
            scope varchar(100) NOT NULL, subject char(64) NOT NULL, window_end bigint NOT NULL,
            hits integer NOT NULL CHECK (hits > 0),
            PRIMARY KEY (scope, subject, window_end)
        )
    """))
    connection.execute(text("CREATE INDEX ix_academic_rate_buckets_expiry ON academic_rate_buckets (window_end)"))
    connection.execute(text("CREATE TABLE academic_schema_version (version text PRIMARY KEY, seeded boolean NOT NULL DEFAULT false)"))
    connection.execute(text("INSERT INTO academic_schema_version (version) VALUES (:version)"), {"version": SCHEMA_VERSION})
    for sql in (
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC, flower_academic_api",
        "REVOKE ALL ON DATABASE ai_flower_academic_demo FROM PUBLIC, flower_academic_api",
        "GRANT CONNECT ON DATABASE ai_flower_academic_demo TO flower_academic_api",
        "GRANT USAGE ON SCHEMA public TO flower_academic_api",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO flower_academic_api",
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO flower_academic_api",
        "REVOKE INSERT, UPDATE, DELETE ON academic_schema_version FROM flower_academic_api",
    ):
        connection.execute(text(sql))


def seed(connection) -> None:
    verify_identity(connection, MIGRATION_ROLE)
    connection.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": BOOTSTRAP_LOCK})
    if connection.execute(text("SELECT version, seeded FROM academic_schema_version")).one() != (SCHEMA_VERSION, False):
        raise ValueError("Academic schema is unprepared or was already seeded")
    roles = ("CUSTOMER", "SELLER", "DRIVER", "ADMIN")
    passwords = {role: os.environ[f"ACADEMIC_SEED_{role}_PASSWORD"] for role in roles}
    domain = os.environ["ACADEMIC_SEED_EMAIL_DOMAIN"].strip()
    if (not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}", domain)
            or len(set(passwords.values())) != len(roles)
            or any(not value.isascii() or not 24 <= len(value) <= 72 for value in passwords.values())):
        raise ValueError("Provide distinct random demo passwords and an approved demo email domain")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with Session(bind=connection) as db:
        accounts = {role: User(full_name=f"Academic {role.title()}", email=f"academic-{role.lower()}@{domain}",
                               password_hash=hash_password(passwords[role]), status="ACTIVE", role=role,
                               email_verified_at=now, session_version=uuid4().hex) for role in roles}
        db.add_all(accounts.values())
        db.flush()
        customer = accounts["CUSTOMER"]
        seller = Seller(user_id=accounts["SELLER"].id, business_name="Vườn hoa Academic", verification_status="APPROVED")
        db.add_all([
            seller, Cart(user_id=customer.id),
            Wallet(user_id=customer.id, balance=Decimal("0.00")),
            Wallet(user_id=accounts["SELLER"].id, balance=Decimal("0.00")),
            CustomerAddress(customer_id=customer.id, recipient_name="Khách thử nghiệm", recipient_phone="0900000000",
                            city="Hồ Chí Minh", district="Quận 1", address="Điểm giao tổng hợp 01",
                            latitude=Decimal("10.7745"), longitude=Decimal("106.7030"), is_default=True),
            DriverProfile(user_id=accounts["DRIVER"].id, full_name="Tài xế Academic", phone="0900000001",
                          vehicle_type="MOTORBIKE", status="AVAILABLE",
                          current_lat=Decimal("10.7745"), current_lng=Decimal("106.7030"), location_updated_at=now),
        ])
        shop = Shop(seller=seller, name="Vườn hoa Academic", code="ACADEMIC-FLOWERS", status="ACTIVE",
                    city="Hồ Chí Minh", district="Quận 1", address="Điểm lấy tổng hợp 01",
                    latitude=Decimal("10.7739"), longitude=Decimal("106.7042"), opening_time="07:00",
                    closing_time="21:00", delivery_radius_km=12, express_radius_km=8, hourly_delivery_capacity=12)
        db.add(shop)
        db.flush()
        db.add_all([DeliverySlot(shop_id=shop.id, time_slot=slot, capacity=12)
                    for slot in DEFAULT_DELIVERY_SLOTS if "08:00" <= slot <= "19:00-20:00"])
        db.add(DeliveryZone(shop_id=shop.id, zone_name="Khu vực tổng hợp", radius_km=12, pricing_modifier=1))
        category = Category(name="Hoa thử nghiệm")
        demo_bouquets = (
            ("Bó hồng Academic", "DEMO-ROSE", 180000, "Hoa hồng", "Đỏ"),
            ("Bó tulip Academic", "DEMO-TULIP", 220000, "Tulip", "Hồng"),
        )
        for name, sku, price, flower_type, color in demo_bouquets:
            product = Product(shop=shop, category=category, name=name, base_price=price,
                              flower_type=flower_type, color=color, status="ACTIVE")
            variant = ProductVariant(product=product, sku=sku, name="Bó tiêu chuẩn", price=price, stock_quantity=40)
            db.add(InventoryBatch(variant=variant, batch_code=f"{sku}-01",
                                  quantity=40, available_quantity=40, expires_at=date.today() + timedelta(days=90)))
        db.flush()
        db.execute(text("UPDATE academic_schema_version SET seeded = true"))
        db.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = {'bootstrap': bootstrap, 'seed': seed, 'migrate-social-auth': migrate_social_auth,
               'migrate-onboarding': migrate_onboarding}
    parser.add_argument("action", choices=actions)
    action = parser.parse_args().action
    try:
        verify_environment()
        with migration_engine().begin() as connection:
            actions[action](connection)
    except Exception as exc:
        parser.exit(1, f"Academic {action} refused or failed ({type(exc).__name__}).\n")
    print(f"Academic {action} completed.")


if __name__ == "__main__":
    main()
