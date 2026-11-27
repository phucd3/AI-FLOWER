import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from threading import Barrier
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from sqlalchemy import delete, func, select

from app.auth import create_token
from app.database import SessionLocal
from app.models import (
    AvailabilityCalendar, Cart, CartItem, Delivery, DeliveryJob, DeliverySlot, EmailOtp,
    InventoryBatch, Order, OrderItem, Payment, Product, ProductOption, ProductVariant,
    Seller, SellerOrder, Shop, User, Wishlist,
)


def test_checkout_without_road_distance_provider_changes_no_order_or_stock():
    suffix = uuid4().hex[:12]
    db = SessionLocal()
    user_ids, order_ids, cart_ids = [], [], []
    shop_id = product_id = variant_id = seller_id = None
    try:
        seller_user = User(full_name=f"Last Unit Seller {suffix}", email=f"last-seller-{suffix}@example.test",
                           password_hash="test", role="SELLER", status="ACTIVE")
        customers = [User(full_name=f"Last Unit Buyer {n} {suffix}", email=f"last-buyer-{n}-{suffix}@example.test",
                          password_hash="test", role="CUSTOMER", status="ACTIVE") for n in (1, 2)]
        db.add_all([seller_user, *customers]); db.flush()
        user_ids = [seller_user.id, *(customer.id for customer in customers)]
        seller = Seller(user_id=seller_user.id, business_name=f"Last Unit Shop {suffix}")
        db.add(seller); db.flush(); seller_id = seller.id
        shop = Shop(seller_id=seller.id, name=f"Last Unit Shop {suffix}", city="Hà Nội", status="ACTIVE",
                    latitude=Decimal("21.03"), longitude=Decimal("105.85"),
                    delivery_fee=Decimal("0"), hourly_delivery_capacity=100, opening_time="08:00", closing_time="20:00")
        db.add(shop); db.flush(); shop_id = shop.id
        db.add(DeliverySlot(shop_id=shop.id, time_slot="10:00-11:00", is_active=True, capacity=100))
        product = Product(shop_id=shop.id, name=f"One Unit Flower {suffix}", base_price=Decimal("99000"), status="ACTIVE")
        db.add(product); db.flush(); product_id = product.id
        variant = ProductVariant(product_id=product.id, name="Only unit", price=Decimal("99000"),
                                 stock_quantity=1, is_active=True, sku=f"LAST-UNIT-{suffix}")
        db.add(variant); db.flush(); variant_id = variant.id
        tokens = [create_token(customer) for customer in customers]
        for customer in customers:
            cart = Cart(user_id=customer.id); db.add(cart); db.flush(); cart_ids.append(cart.id)
            db.add(CartItem(cart_id=cart.id, product_id=product.id, variant_id=variant.id, quantity=1, option_ids=[]))
        db.commit()
    finally:
        db.close()

    base_url = os.getenv("TEST_API_URL", "http://127.0.0.1:8000").rstrip("/")
    body = {
        "recipient_name": "Synthetic Last Unit Buyer", "recipient_phone": "0900000000",
        "shipping_address": "12 Synthetic Street", "latitude": "21.04", "longitude": "105.86",
        "requested_delivery_date": (date.today() + timedelta(days=7)).isoformat(),
        "requested_time_slot": "10:00-11:00", "payment_method": "COD", "delivery_type": "STANDARD",
    }
    barrier = Barrier(2)

    def submit(token):
        request = Request(
            f"{base_url}/api/v1/orders/checkout", data=json.dumps(body).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, method="POST",
        )
        barrier.wait(timeout=10)
        try:
            with urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8", errors="replace"))

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit, tokens))
        assert [status for status, _ in results] == [503, 503]
        assert all(result["detail"] == "DISTANCE_UNAVAILABLE" for _, result in results)
        verify = SessionLocal()
        try:
            assert verify.scalar(select(ProductVariant.stock_quantity).where(ProductVariant.id == variant_id)) == 1
            assert verify.scalar(select(func.count(Order.id)).where(Order.customer_id.in_(user_ids[1:]))) == 0
            assert verify.scalar(select(func.count(CartItem.id)).where(CartItem.cart_id.in_(cart_ids))) == 2
        finally:
            verify.close()
    finally:
        cleanup = SessionLocal()
        try:
            if len(user_ids) > 1:
                order_ids = list(set(order_ids) | set(cleanup.scalars(
                    select(Order.id).where(Order.customer_id.in_(user_ids[1:]))
                ).all()))
            if order_ids:
                seller_order_ids = list(cleanup.scalars(select(SellerOrder.id).where(SellerOrder.order_id.in_(order_ids))).all())
                delivery_ids = list(cleanup.scalars(select(Delivery.id).where(Delivery.seller_order_id.in_(seller_order_ids))).all())
                if delivery_ids:
                    cleanup.execute(delete(DeliveryJob).where(DeliveryJob.delivery_id.in_(delivery_ids)))
                    cleanup.execute(delete(Delivery).where(Delivery.id.in_(delivery_ids)))
                cleanup.execute(delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
                cleanup.execute(delete(Payment).where(Payment.order_id.in_(order_ids)))
                cleanup.execute(delete(SellerOrder).where(SellerOrder.order_id.in_(order_ids)))
                cleanup.execute(delete(Order).where(Order.id.in_(order_ids)))
            if cart_ids:
                cleanup.execute(delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
                cleanup.execute(delete(Cart).where(Cart.id.in_(cart_ids)))
            if variant_id is not None:
                cleanup.execute(delete(AvailabilityCalendar).where(AvailabilityCalendar.variant_id == variant_id))
                cleanup.execute(delete(InventoryBatch).where(InventoryBatch.variant_id == variant_id))
                cleanup.execute(delete(ProductVariant).where(ProductVariant.id == variant_id))
            if product_id is not None:
                cleanup.execute(delete(ProductOption).where(ProductOption.product_id == product_id))
                cleanup.execute(delete(Wishlist).where(Wishlist.product_id == product_id))
                cleanup.execute(delete(Product).where(Product.id == product_id))
            if shop_id is not None:
                cleanup.execute(delete(DeliverySlot).where(DeliverySlot.shop_id == shop_id))
                cleanup.execute(delete(Shop).where(Shop.id == shop_id))
            if seller_id is not None:
                cleanup.execute(delete(Seller).where(Seller.id == seller_id))
            if user_ids:
                emails = [f"last-seller-{suffix}@example.test",
                          f"last-buyer-1-{suffix}@example.test", f"last-buyer-2-{suffix}@example.test"]
                cleanup.execute(delete(EmailOtp).where(EmailOtp.email.in_(emails)))
                cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()
        finally:
            cleanup.close()
