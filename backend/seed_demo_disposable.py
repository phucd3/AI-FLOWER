"""Seed an isolated disposable demo SQLite database for instructor & student presentation.

Creates all necessary tables and provisions demo accounts for all 4 roles:
- Customer: customer@example.com / password123
- Seller: seller@example.com / password123
- Driver: driver@example.com / driver123
- Admin: admin@example.com / admin123
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import os
import sys

# Ensure backend root is on sys.path
sys.path.insert(0, os.path.dirname(__file__))

from app.auth import hash_password
from app.database import Base, engine, SessionLocal
from app.models import (
    AvailabilityCalendar,
    Cart,
    Category,
    CustomerAddress,
    DeliverySlot,
    DeliveryZone,
    DriverProfile,
    InventoryBatch,
    Product,
    ProductVariant,
    Seller,
    Shop,
    User,
    Wallet,
    WalletTransaction,
)


def seed_disposable_demo():
    print("Initializing isolated demo SQLite database...")

    with engine.connect() as conn:
        conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS delivery_jobs (
                id INTEGER PRIMARY KEY,
                delivery_id INTEGER NOT NULL UNIQUE,
                driver_id INTEGER,
                status VARCHAR(32) NOT NULL DEFAULT 'CREATED',
                assigned_at DATETIME,
                accepted_at DATETIME,
                picked_up_at DATETIME,
                delivered_at DATETIME,
                route_eta_minutes INTEGER,
                route_eta_at DATETIME,
                rejected_driver_ids TEXT DEFAULT '[]' NOT NULL,
                otp_hash VARCHAR(64),
                otp_expires_at DATETIME,
                otp_attempts INTEGER DEFAULT 0 NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
        """)
        conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS delivery_events (
                id INTEGER PRIMARY KEY,
                delivery_id INTEGER NOT NULL,
                delivery_job_id INTEGER NOT NULL,
                event_type VARCHAR(40) NOT NULL,
                from_status VARCHAR(32),
                to_status VARCHAR(32) NOT NULL,
                actor_user_id INTEGER,
                metadata TEXT DEFAULT '{}',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
        """)
        conn.commit()

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        # 1. Categories
        cat_rose = Category(id=1, name="Hoa Hồng", description="Các mẫu hoa hồng tươi đẹp")
        cat_tulip = Category(id=2, name="Hoa Tulip", description="Hoa tulip nhập khẩu")
        cat_sunflower = Category(id=3, name="Hoa Hướng Dương", description="Hoa hướng dương rực rỡ")
        db.add_all([cat_rose, cat_tulip, cat_sunflower])
        db.flush()

        # 2. Users for all 4 roles
        cust_user = User(
            id=1,
            full_name="Nguyễn Văn Khách (Demo Customer)",
            email="customer@example.com",
            password_hash=hash_password("password123"),
            role="CUSTOMER",
            status="ACTIVE",
            email_verified_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        seller_user = User(
            id=2,
            full_name="Trần Thị Bán (Demo Seller)",
            email="seller@example.com",
            password_hash=hash_password("password123"),
            role="SELLER",
            status="ACTIVE",
            email_verified_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        driver_user = User(
            id=3,
            full_name="Lê Văn Xế (Demo Driver)",
            email="driver@example.com",
            password_hash=hash_password("driver123"),
            role="DRIVER",
            status="ACTIVE",
            email_verified_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        admin_user = User(
            id=99,
            full_name="Vũ Quản Trị (Demo Admin)",
            email="admin@example.com",
            password_hash=hash_password("admin123"),
            role="ADMIN",
            status="ACTIVE",
            email_verified_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add_all([cust_user, seller_user, driver_user, admin_user])
        db.flush()

        # 3. Customer Cart, Address & Funded Wallet
        cart = Cart(id=1, user_id=1)
        addr = CustomerAddress(
            id=1,
            customer_id=1,
            recipient_name="Nguyễn Văn Khách",
            recipient_phone="0901234567",
            city="Hồ Chí Minh",
            district="Quận 1",
            address="123 Lê Lợi, Bến Nghé, Quận 1",
            latitude=Decimal("10.7760"),
            longitude=Decimal("106.7000"),
            is_default=True,
        )
        wallet = Wallet(id=1, user_id=1, balance=Decimal("1000000.00"), currency="VND", is_active=True)
        wallet_tx = WalletTransaction(
            id=1,
            wallet_id=1,
            amount=Decimal("1000000.00"),
            balance_after=Decimal("1000000.00"),
            tx_type="TOPUP",
            status="COMPLETED",
            description="Nạp tiền ban đầu (Demo Presentation)",
        )
        db.add_all([cart, addr, wallet, wallet_tx])

        # 4. Seller & Shop
        seller = Seller(
            id=1,
            user_id=2,
            business_name="Bloom House Floral",
            verification_status="VERIFIED",
            commission_rate=Decimal("5"),
        )
        db.add(seller)
        db.flush()

        shop = Shop(
            id=1,
            seller_id=1,
            code="SHOP-BLOOM-0001",
            name="Bloom House Sài Gòn",
            description="Cửa hàng hoa tươi nghệ thuật cao cấp tại trung tâm Quận 1",
            address="45 Nguyễn Huệ",
            city="Hồ Chí Minh",
            district="Quận 1",
            latitude=Decimal("10.7739"),
            longitude=Decimal("106.7042"),
            opening_time="07:00",
            closing_time="21:00",
            delivery_radius_km=Decimal("15.0"),
            hourly_delivery_capacity=10,
            express_enabled=True,
            express_radius_km=Decimal("10.0"),
            express_capacity=8,
            scheduled_enabled=True,
            status="ACTIVE",
            rating=Decimal("4.9"),
        )
        db.add(shop)
        db.flush()

        # 5. Shop Delivery Slots & Zones
        slots = [
            DeliverySlot(shop_id=1, time_slot=slot, capacity=10, is_active=True)
            for slot in [
                "08:00-09:00", "09:00-10:00", "10:00-11:00", "11:00-12:00",
                "13:00-14:00", "14:00-15:00", "15:00-16:00", "16:00-17:00",
                "17:00-18:00", "18:00-19:00", "19:00-20:00",
            ]
        ]
        zones = [
            DeliveryZone(shop_id=1, zone_name="Nội thành Quận 1 (5km)", radius_km=Decimal("5.0"), pricing_modifier=Decimal("1.00"), is_active=True),
            DeliveryZone(shop_id=1, zone_name="Mở rộng TP.HCM (12km)", radius_km=Decimal("12.0"), pricing_modifier=Decimal("1.00"), is_active=True),
        ]
        db.add_all(slots + zones)

        # 6. Driver Profile
        driver = DriverProfile(
            id=1,
            user_id=3,
            full_name="Lê Văn Xế (Tài xế)",
            phone="0911223344",
            vehicle_type="MOTORBIKE",
            vehicle_number="59A-123.45",
            status="AVAILABLE",
            current_lat=Decimal("10.7745"),
            current_lng=Decimal("106.7030"),
            rating=Decimal("4.95"),
            total_deliveries=42,
            total_earnings=Decimal("1260000.00"),
        )
        db.add(driver)

        # 7. Products and Variants
        prod1 = Product(
            id=1, shop_id=1, category_id=1, name="Bó Hoa Hồng Đỏ Ecuador",
            description="Bó hoa hồng đỏ nhung nhập khẩu Ecuador phối lá bạc sang trọng.",
            base_price=Decimal("450000"), status="ACTIVE",
        )
        var1 = ProductVariant(
            id=1, product_id=1, sku="ROSE-ECU-10", name="Bó 10 cành tiêu chuẩn",
            price=Decimal("450000"), stock_quantity=100, is_active=True,
        )
        cal1 = AvailabilityCalendar(
            variant_id=1, available_date=date.today(), capacity=50, reserved_quantity=0, is_closed=False,
        )
        batch1 = InventoryBatch(
            variant_id=1, batch_code="BATCH-ROSE-01", quantity=100, available_quantity=100,
            wasted_quantity=0, status="ACTIVE", received_at=datetime.now(timezone.utc).replace(tzinfo=None),
            expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=7),
        )

        prod2 = Product(
            id=2, shop_id=1, category_id=2, name="Hộp Hoa Tulip Hà Lan Tươi",
            description="Hoa tulip hồng cam nhập khẩu từ Hà Lan.",
            base_price=Decimal("620000"), status="ACTIVE",
        )
        var2 = ProductVariant(
            id=2, product_id=2, sku="TULIP-NL-15", name="Hộp 15 bông nghệ thuật",
            price=Decimal("620000"), stock_quantity=80, is_active=True,
        )
        cal2 = AvailabilityCalendar(
            variant_id=2, available_date=date.today(), capacity=40, reserved_quantity=0, is_closed=False,
        )

        db.add_all([prod1, prod2])
        db.flush()
        db.add_all([var1, var2])
        db.flush()
        db.add_all([cal1, batch1, cal2])
        db.commit()
        print("Demo database seeded successfully with 4 roles and demo catalog!")
    except Exception as exc:
        db.rollback()
        print(f"Error seeding demo database: {exc}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    seed_disposable_demo()
