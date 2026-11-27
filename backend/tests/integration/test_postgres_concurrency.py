from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from multiprocessing import get_context
from uuid import uuid4

import pytest
from sqlalchemy import delete, text

from app.database import SessionLocal, engine
from app.models import Delivery, DeliverySlot, Order, Product, ProductVariant, Seller, SellerOrder, Shop, User
from app.services.inventory_service import InventoryReservationError, reserve_delivery_slot_capacity, reserve_variant_stock


def _postgres_available():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _postgres_available(),
    reason="PostgreSQL is not available",
)


def _worker_setup(barrier):
    from safety import install_write_guard, verify_target

    verify_target()
    install_write_guard(engine)
    global race_start
    race_start = barrier


def _reserve_variant(variant_id):
    with SessionLocal() as session:
        race_start.wait(timeout=15)
        try:
            reserve_variant_stock(session, variant_id, 1)
            session.commit()
            return "success"
        except InventoryReservationError as exc:
            session.rollback()
            return exc.code


def _reserve_slot(seller_order_id, shop_id, delivery_date, slot_name):
    with SessionLocal() as session:
        race_start.wait(timeout=15)
        try:
            reserve_delivery_slot_capacity(session, shop_id, delivery_date, slot_name)
            session.add(Delivery(seller_order_id=seller_order_id, shop_id=shop_id,
                                 recipient_name="Test", recipient_phone="0900000000",
                                 address="1 Test Street", delivery_date=delivery_date,
                                 time_slot=slot_name, delivery_fee=0))
            session.commit()
            return "success"
        except InventoryReservationError as exc:
            session.rollback()
            return exc.code


def _race(operation, calls):
    context = get_context("spawn")
    with ProcessPoolExecutor(max_workers=2, mp_context=context, initializer=_worker_setup,
                             initargs=(context.Barrier(2),)) as executor:
        futures = [executor.submit(operation, *args) for args in calls]
        return [future.result(timeout=30) for future in futures]


def test_two_concurrent_checkouts_cannot_oversell_variant():
    suffix = uuid4().hex[:12]
    setup_db = SessionLocal()
    user = User(
        full_name=f"Concurrency Test {suffix}",
        email=f"concurrency-{suffix}@example.com",
        password_hash="test",
        role="SELLER",
    )
    seller = Seller(user=user, business_name=f"Concurrency Shop {suffix}")
    shop = Shop(seller=seller, name=f"Concurrency Shop {suffix}", status="ACTIVE")
    product = Product(shop=shop, name=f"Concurrency Product {suffix}", base_price=100)
    variant = ProductVariant(product=product, name="Single stock", price=100, stock_quantity=1)
    setup_db.add(user)
    setup_db.commit()
    variant_id = variant.id
    user_id = user.id
    seller_id = seller.id
    shop_id = shop.id
    product_id = product.id
    setup_db.close()

    try:
        results = _race(_reserve_variant, [(variant_id,), (variant_id,)])
        assert results.count("success") == 1
        assert results.count("OUT_OF_STOCK") == 1

        verify_db = SessionLocal()
        try:
            remaining = verify_db.get(ProductVariant, variant_id).stock_quantity
            assert remaining == 0
        finally:
            verify_db.close()
    finally:
        cleanup_db = SessionLocal()
        try:
            cleanup_db.execute(delete(ProductVariant).where(ProductVariant.id == variant_id))
            cleanup_db.execute(delete(Product).where(Product.id == product_id))
            cleanup_db.execute(delete(Shop).where(Shop.id == shop_id))
            cleanup_db.execute(delete(Seller).where(Seller.id == seller_id))
            cleanup_db.execute(delete(User).where(User.id == user_id))
            cleanup_db.commit()
        finally:
            cleanup_db.close()


def test_two_concurrent_checkouts_cannot_overbook_shop_delivery_slot():
    suffix = uuid4().hex[:12]
    setup_db = SessionLocal()
    user = User(full_name=f"Delivery Capacity {suffix}", email=f"delivery-capacity-{suffix}@example.com", password_hash="test", role="SELLER")
    customer = User(full_name=f"Delivery Customer {suffix}", email=f"delivery-customer-{suffix}@example.com", password_hash="test", role="CUSTOMER")
    seller = Seller(user=user, business_name=f"Delivery Capacity {suffix}")
    shop = Shop(seller=seller, name=f"Delivery Capacity {suffix}", hourly_delivery_capacity=1)
    setup_db.add_all([user, customer, shop])
    setup_db.flush()
    shop_id, seller_id, customer_id, user_id = shop.id, seller.id, customer.id, user.id
    slot = DeliverySlot(shop_id=shop_id, time_slot="06:00-07:00", is_active=True, capacity=1)
    setup_db.add(slot)
    delivery_date = date.today() + timedelta(days=14)
    orders = [Order(customer_id=customer_id, total_amount=100, subtotal=100, delivery_fee=0,
                    shipping_address="1 Test Street", recipient_name="Test", recipient_phone="0900000000",
                    requested_delivery_date=delivery_date, requested_time_slot=slot.time_slot) for _ in range(2)]
    setup_db.add_all(orders)
    setup_db.flush()
    seller_orders = [SellerOrder(order_id=order.id, seller_id=seller_id, shop_id=shop_id, subtotal=100,
                                 commission_amount=0, seller_payout=100) for order in orders]
    setup_db.add_all(seller_orders)
    setup_db.commit()
    shop_order_ids = [row.id for row in seller_orders]
    slot_name = slot.time_slot
    setup_db.close()

    try:
        results = _race(_reserve_slot, [(order_id, shop_id, delivery_date, slot_name) for order_id in shop_order_ids])
        assert results.count("success") == 1
        assert results.count("SLOT_FULL") == 1
    finally:
        cleanup = SessionLocal()
        try:
            cleanup.execute(delete(Delivery).where(Delivery.seller_order_id.in_(shop_order_ids)))
            cleanup.execute(delete(SellerOrder).where(SellerOrder.id.in_(shop_order_ids)))
            cleanup.execute(delete(Order).where(Order.customer_id == customer_id))
            cleanup.execute(delete(DeliverySlot).where(DeliverySlot.shop_id == shop_id))
            cleanup.execute(delete(Shop).where(Shop.id == shop_id))
            cleanup.execute(delete(Seller).where(Seller.id == seller_id))
            cleanup.execute(delete(User).where(User.id.in_([customer_id, user_id])))
            cleanup.commit()
        finally:
            cleanup.close()
