"""Build a synthetic florist catalog in the guarded disposable PostgreSQL only."""

import os
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Category, DeliverySlot, InventoryBatch, Order, Payment, Product, ProductVariant, Seller, Shop, User
from safety import verify_target


FLOWERS = ("Hoa hồng", "Tulip", "Cẩm chướng", "Hướng dương", "Baby", "Ly", "Lan", "Cúc",
           "Mẫu đơn", "Bó hỗn hợp")
COLORS = ("Đỏ", "Trắng", "Hồng", "Vàng", "Tím", "Pastel")
OCCASIONS = ("Sinh nhật", "Tặng mẹ", "Tốt nghiệp", "Khai trương", "Cưới", "Tình yêu")
STYLES = ("Tối giản", "Cổ điển", "Mộc mạc", "Hiện đại", "Trang nhã", "Nổi bật")
CITIES = ("Hà Nội", "Hồ Chí Minh", "Đà Nẵng")


def seed_phase2_catalog(db):
    shops = []
    for index, city in enumerate(CITIES, 1):
        user = User(full_name=f"Cửa hàng thử nghiệm {index}",
                    email=f"ai-phase2-shop{index}@example.com", password_hash="unused",
                    role="SELLER", status="ACTIVE")
        seller = Seller(user=user, business_name=f"Shop đồ án {index}", verification_status="APPROVED")
        shop = Shop(seller=seller, code=f"AI-P2-{index}", name=f"Shop đồ án {index}", city=city,
                    status="ACTIVE", express_enabled=False)
        shops.append(shop)
        db.add(shop)
    db.flush()
    db.add_all([DeliverySlot(shop_id=shop.id, time_slot="14:00-15:00", capacity=8) for shop in shops])
    category = Category(name="Danh mục hoa tổng hợp cho kiểm thử AI")
    for species_index, species in enumerate(FLOWERS):
        for option in range(6):
            color = COLORS[option]
            occasion = OCCASIONS[(species_index + option) % 6]
            style = STYLES[(species_index * 2 + option) % 6]
            price = Decimal(150_000 + 45_000 * species_index + 35_000 * option)
            stock = 0 if option == 5 else 10 + (species_index * 3 + option) % 20
            sku = f"AI-P2-{species_index:02}-{option:02}"
            product = Product(
                shop=shops[(species_index + option) % 3], category=category, status="ACTIVE",
                name=f"{species} {color} · {style}", flower_type=species, color=color,
                occasion=occasion, description=f"Mẫu {style.lower()} cho dịp {occasion.lower()}.",
                base_price=price,
            )
            variant = ProductVariant(product=product, sku=sku, name="Một bó", price=price, stock_quantity=stock)
            db.add(variant)
            if stock:
                db.add(InventoryBatch(variant=variant, batch_code=sku, quantity=stock,
                                      available_quantity=stock, expires_at=date.today() + timedelta(days=15)))
    db.flush()


@pytest.mark.skipif(os.environ.get("AI_FLOWER_IT_TARGET") != Path(__file__).name,
                    reason="Run this catalog benchmark in its own disposable PostgreSQL database")
def test_phase2_disposable_catalog_has_60_products_and_no_synthetic_sales():
    verify_target()
    with SessionLocal.begin() as db:
        seed_phase2_catalog(db)
        query = select(func.count(), func.count(func.distinct(Product.flower_type)),
                       func.min(Product.base_price), func.max(Product.base_price)).join(ProductVariant).where(
                           ProductVariant.sku.like("AI-P2-%"))
        count, species_count, lowest, highest = db.execute(query).one()
        assert (count, species_count, lowest, highest) == (60, 10, 150_000, 730_000)
        assert db.scalar(select(func.count()).select_from(Product).where(Product.review_count != 0)) == 0
        assert db.scalar(select(func.count()).select_from(Order)) == 0
        assert db.scalar(select(func.count()).select_from(Payment)) == 0
