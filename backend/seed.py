import os
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.database import SessionLocal
from app.auth import hash_password
from app.schema_upgrade import verify_dev_database, verify_schema_ready
from app.models import (
    User, Seller, Shop, Category, Product, ProductVariant, ProductOption,
    Cart, CustomerAddress, AvailabilityCalendar,
)


def get_or_create(db, model, lookup: dict, defaults: dict | None = None):
    obj = db.scalar(select(model).filter_by(**lookup))
    if obj is not None:
        return obj, False
    obj = model(**lookup, **(defaults or {}))
    db.add(obj)
    db.flush()
    return obj, True


def get_or_create_variant(db, product, desired_sku: str, defaults: dict):
    """Reuse a variant when possible and safely handle old demo DBs.

    Older versions of the demo may already contain the same SKU attached to
    a product from a previous seed. Because SKU is globally unique, creating
    the new product's variant with that SKU would crash the API container.
    In that case we create/reuse a deterministic legacy-safe SKU instead of
    failing the whole seed.
    """
    existing = db.scalar(
        select(ProductVariant).where(ProductVariant.sku == desired_sku)
    )
    if existing is not None:
        if existing.product_id == product.id:
            return existing, False

        safe_sku = f"{desired_sku}-P{product.id}"
        existing_safe = db.scalar(
            select(ProductVariant).where(ProductVariant.sku == safe_sku)
        )
        if existing_safe is not None:
            if existing_safe.product_id != product.id:
                raise RuntimeError(
                    f"SKU collision persists for {safe_sku}; "
                    "please inspect the existing product variants."
                )
            return existing_safe, False

        print(
            f"Warning: SKU {desired_sku} belongs to product "
            f"{existing.product_id}; using {safe_sku} for product {product.id}."
        )
        obj = ProductVariant(sku=safe_sku, product_id=product.id, **defaults)
        db.add(obj)
        db.flush()
        return obj, True

    obj = ProductVariant(sku=desired_sku, product_id=product.id, **defaults)
    db.add(obj)
    db.flush()
    return obj, True


def migrate_legacy_demo_email(db, legacy_email: str, target_email: str):
    """Normalize old demo emails that used the reserved .local domain.

    Older demo databases used addresses such as customer@flowerai.local.
    Pydantic EmailStr rejects that reserved/special-use domain when returning
    /auth/me, so keep the existing user id/data but move it to a valid email.
    If the new demo email already exists, give the legacy row a unique valid
    fallback instead of deleting user data.
    """
    legacy = db.scalar(select(User).where(User.email == legacy_email))
    if legacy is None:
        return

    target = db.scalar(select(User).where(User.email == target_email))
    if target is None:
        legacy.email = target_email
        db.flush()
        print(f"Migrated legacy demo email {legacy_email} -> {target_email}.")
        return

    # Both old and new demo users already exist. Preserve both records while
    # ensuring the old row can pass EmailStr validation.
    fallback = f"{target_email.split('@')[0]}-legacy-{legacy.id}@example.com"
    existing_fallback = db.scalar(select(User).where(User.email == fallback))
    if existing_fallback is None or existing_fallback.id == legacy.id:
        legacy.email = fallback
        db.flush()
        print(f"Normalized legacy demo email {legacy_email} -> {fallback}.")



verify_dev_database(os.environ.get("AI_FLOWER_DEV_DATABASE_NAME", ""))
verify_schema_ready()

db = SessionLocal()

try:
    # Normalize demo accounts from older versions before get_or_create.
    # This is safe to run repeatedly and keeps existing user ids/data intact.
    migrate_legacy_demo_email(db, "customer@flowerai.local", "customer@example.com")
    migrate_legacy_demo_email(db, "seller@flowerai.local", "seller@example.com")

    # The seed script is intentionally idempotent. Docker restarts the API
    # container, so running seed.py more than once must never create duplicates.
    customer, _ = get_or_create(
        db, User,
        {"email": "customer@example.com"},
        {
            "full_name": "Demo Customer",
            "password_hash": hash_password("password123"),
            "role": "CUSTOMER",
            "status": "ACTIVE",
        },
    )
    seller_user, _ = get_or_create(
        db, User,
        {"email": "seller@example.com"},
        {
            "full_name": "Demo Seller",
            "password_hash": hash_password("password123"),
            "role": "SELLER",
            "status": "ACTIVE",
        },
    )
    get_or_create(
        db,
        User,
        {"email": "customer2@example.com"},
        {
            "full_name": "Demo Customer Two",
            "password_hash": hash_password("password123"),
            "role": "CUSTOMER",
            "status": "ACTIVE",
        },
    )

    get_or_create(db, Cart, {"user_id": customer.id})
    second_customer = db.scalar(select(User).where(User.email == "customer2@example.com"))
    get_or_create(db, Cart, {"user_id": second_customer.id})

    seller, _ = get_or_create(
        db, Seller,
        {"user_id": seller_user.id},
        {
            "business_name": "Bloom House",
            "verification_status": "VERIFIED",
            "commission_rate": Decimal("5"),
        },
    )

    shop, _ = get_or_create(
        db, Shop,
        {"seller_id": seller.id, "name": "Bloom House"},
        {
            "description": "Demo flower shop",
            "address": "Cầu Giấy, Hà Nội, Việt Nam",
            "city": "Hà Nội",
            "district": "Cầu Giấy",
        },
    )
    shop.latitude = Decimal("21.0285")
    shop.longitude = Decimal("105.8542")
    shop.delivery_radius_km = Decimal("50")
    shop.express_radius_km = Decimal("50")
    shop.express_enabled = True
    get_or_create(
        db,
        CustomerAddress,
        {
            "customer_id": customer.id,
            "recipient_phone": "0900000000",
            "address": "12 Trần Duy Hưng",
        },
        {
            "recipient_name": "Demo Customer",
            "city": "Hà Nội",
            "district": "Cầu Giấy",
            "latitude": Decimal("21.0300"),
            "longitude": Decimal("105.8500"),
            "is_default": True,
        },
    )

    category, _ = get_or_create(
        db, Category,
        {"name": "Hoa bó"},
        {"description": "Bó hoa"},
    )

    product_specs = [
        {
            "name": "Bó Hồng Đỏ Romance",
            "description": "Hồng đỏ phong cách lãng mạn",
            "flower_type": "Hoa hồng",
            "color": "Đỏ",
            "occasion": "Tình yêu",
            "base_price": Decimal("450000"),
            "image_url": "/media/432647082d654dfeb1b81257f4a317d2.webp",
            "image_urls": ["/media/432647082d654dfeb1b81257f4a317d2.webp"],
        },
        {
            "name": "Hướng Dương Sunshine",
            "description": "Hoa hướng dương tươi sáng",
            "flower_type": "Hướng dương",
            "color": "Vàng",
            "occasion": "Sinh nhật",
            "base_price": Decimal("390000"),
            "image_url": "/media/b1c81e01ecbd413bb5bc16ae5f71c96a.jpg",
            "image_urls": ["/media/b1c81e01ecbd413bb5bc16ae5f71c96a.jpg"],
        },
        {
            "name": "Tulip Pastel Premium",
            "description": "Tulip pastel hiện đại",
            "flower_type": "Tulip",
            "color": "Pastel",
            "occasion": "Tặng người thân",
            "base_price": Decimal("520000"),
            "image_url": "/media/e77baa3bab7b43f7a594e5a1e9c22f20.webp",
            "image_urls": ["/media/e77baa3bab7b43f7a594e5a1e9c22f20.webp"],
        },
    ]
    if os.environ.get("APP_ENV", "").strip().lower() == "demo":
        product_specs.extend([
            {
                "name": "Cúc Họa Mi Dịu Dàng",
                "description": "Cúc họa mi trắng tinh khôi",
                "flower_type": "Cúc họa mi",
                "color": "Trắng",
                "occasion": "Chúc mừng",
                "base_price": Decimal("320000"),
                "image_url": "/media/f08453b7ac104a2eb850f2534e7553de.webp",
            "image_urls": ["/media/f08453b7ac104a2eb850f2534e7553de.webp"],
            },
            {
                "name": "Lan Hồ Điệp Thanh Lịch",
                "description": "Lan hồ điệp trang nhã",
                "flower_type": "Lan hồ điệp",
                "color": "Tím",
                "occasion": "Khai trương",
                "base_price": Decimal("680000"),
                "image_url": "/media/e1bba520461046b9ac164fbc847109ae.webp",
            "image_urls": ["/media/e1bba520461046b9ac164fbc847109ae.webp"],
            },
            {
                "name": "Baby Trắng Mây",
                "description": "Baby trắng nhẹ nhàng",
                "flower_type": "Baby",
                "color": "Trắng",
                "occasion": "Tình bạn",
                "base_price": Decimal("280000"),
                "image_url": "/media/9677001fedd645e2aa6639d2db81f9c1.jpg",
            "image_urls": ["/media/9677001fedd645e2aa6639d2db81f9c1.jpg"],
            },
            {
                "name": "Cẩm Tú Cầu Xanh",
                "description": "Cẩm tú cầu xanh dịu mát",
                "flower_type": "Cẩm tú cầu",
                "color": "Xanh",
                "occasion": "Sinh nhật",
                "base_price": Decimal("470000"),
                "image_url": "/media/ca0afd859aea4592ba74dfa09b888ae9.png",
            "image_urls": ["/media/ca0afd859aea4592ba74dfa09b888ae9.png"],
            },
            {
                "name": "Mix Hoa Đồng Nội",
                "description": "Bó hoa đồng nội nhiều màu",
                "flower_type": "Hoa đồng nội",
                "color": "Nhiều màu",
                "occasion": "Tặng người thân",
                "base_price": Decimal("360000"),
                "image_url": "/media/bb6cbd1112ec40a0a7458d44a2bac4c2.png",
            "image_urls": ["/media/bb6cbd1112ec40a0a7458d44a2bac4c2.png"],
            },
            {
                "name": "Mẫu Đơn Hồng Phấn",
                "description": "Mẫu đơn hồng phấn cao cấp",
                "flower_type": "Mẫu đơn",
                "color": "Hồng",
                "occasion": "Kỷ niệm",
                "base_price": Decimal("750000"),
                "image_url": "/media/4aa8291b663e46bca927e8117cd0e895.jpg",
            "image_urls": ["/media/4aa8291b663e46bca927e8117cd0e895.jpg"],
            },
        ])

    products = []
    for spec in product_specs:
        product, _ = get_or_create(
            db, Product,
            {"shop_id": shop.id, "name": spec["name"]},
            {"category_id": category.id, **{k: v for k, v in spec.items() if k != "name"}},
        )
        products.append(product)

    for i, product in enumerate(products, 1):
        sku = f"FLOWER-{i}-STD"
        variant, _ = get_or_create_variant(
            db,
            product,
            sku,
            {
                "name": "Tiêu chuẩn",
                "price": product.base_price,
                "stock_quantity": 20,
                "availability_type": "IN_STOCK",
                "is_active": True,
            },
        )

        for option_name, option_price in (("Thiệp", Decimal("20000")), ("Chocolate", Decimal("100000"))):
            get_or_create(
                db, ProductOption,
                {"product_id": product.id, "name": option_name},
                {"price": option_price},
            )

        for d in range(0, 8):
            target_date = date.today() + timedelta(days=d)
            get_or_create(
                db, AvailabilityCalendar,
                {"variant_id": variant.id, "available_date": target_date},
                {"capacity": 20, "reserved_quantity": 0},
            )

    # Demo preorder variant for the rose product.
    rose = products[0]
    preorder, _ = get_or_create_variant(
        db,
        rose,
        "FLOWER-1-50-PRE",
        {
            "name": "50 bông - Đặt trước 2 ngày",
            "price": Decimal("900000"),
            "stock_quantity": 0,
            "availability_type": "PRE_ORDER",
            "minimum_preorder_days": 2,
            "preparation_time_days": 1,
            "daily_capacity": 10,
            "is_active": True,
        },
    )

    for d in range(2, 9):
        target_date = date.today() + timedelta(days=d)
        get_or_create(
            db, AvailabilityCalendar,
            {"variant_id": preorder.id, "available_date": target_date},
            {"capacity": 10, "reserved_quantity": 0},
        )

    # Demo marketplace coverage for location search. Sellers can later edit
    # these city/district values from the real seller-management flow.
    location_specs = [
        ("saigon.demo@example.com", "Saigon Bloom", "Hồ Chí Minh", "Quận 3", "Hoa tươi giao nhanh khu vực TP. Hồ Chí Minh", "Bó Hồng Sài Gòn", "Hoa hồng", "Đỏ", "Tình yêu", Decimal("420000")),
        ("danang.demo@example.com", "Han River Flowers", "Đà Nẵng", "Hải Châu", "Hoa tươi giao nhanh khu vực Đà Nẵng", "Tulip Đà Nẵng", "Tulip", "Pastel", "Sinh nhật", Decimal("480000")),
        ("cantho.demo@example.com", "Mekong Garden", "Cần Thơ", "Ninh Kiều", "Hoa tươi giao nhanh khu vực Cần Thơ", "Hướng Dương Mekong", "Hướng dương", "Vàng", "Sinh nhật", Decimal("350000")),
    ]
    if os.environ.get("APP_ENV", "").strip().lower() == "demo":
        location_specs = location_specs[:1]
    for email, business, city, district, desc, pname, ftype, color, occasion, price in location_specs:
        u, _ = get_or_create(db, User, {"email": email}, {"full_name": business, "password_hash": hash_password("password123"), "role": "SELLER", "status": "ACTIVE"})
        s, _ = get_or_create(db, Seller, {"user_id": u.id}, {"business_name": business, "verification_status": "VERIFIED", "commission_rate": Decimal("5")})
        sh, _ = get_or_create(db, Shop, {"seller_id": s.id, "name": business}, {"description": desc, "address": f"{district}, {city}", "city": city, "district": district})
        sh.city, sh.district = city, district
        pr, _ = get_or_create(db, Product, {"shop_id": sh.id, "name": pname}, {"category_id": category.id, "description": desc, "flower_type": ftype, "color": color, "occasion": occasion, "base_price": price})
        vv, _ = get_or_create_variant(db, pr, f"LOC-{sh.id}-STD", {"name": "Tiêu chuẩn", "price": price, "stock_quantity": 15, "availability_type": "IN_STOCK", "is_active": True})
        for d in range(0, 8):
            target_date = date.today() + timedelta(days=d)
            get_or_create(db, AvailabilityCalendar, {"variant_id": vv.id, "available_date": target_date}, {"capacity": 15, "reserved_quantity": 0})

    db.commit()
    print("Seed completed (idempotent).")
except Exception:
    db.rollback()
    raise
finally:
    db.close()
