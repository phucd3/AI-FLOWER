import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from sqlalchemy import delete, func, select, text

from app.auth import create_token
from app.database import SessionLocal
from app.models import (
    AvailabilityCalendar,
    Cart,
    CartItem,
    CheckoutRequest,
    Delivery,
    EmailOtp,
    InventoryBatch,
    Order,
    OrderItem,
    Payment,
    Product,
    ProductOption,
    ProductVariant,
    Seller,
    SellerOrder,
    Shop,
    User,
    Wishlist,
)


def test_checkout_fails_closed_without_road_distance_provider():
    suffix = uuid4().hex[:12]
    customer_email = f"shop-checkout-customer-{suffix}@example.com"
    seller_email = f"shop-checkout-seller-{suffix}@example.com"
    db = SessionLocal()
    customer_id = seller_user_id = seller_id = cart_id = order_id = None
    other_customer_id = other_seller_user_id = other_seller_id = None
    shop_ids = []
    product_ids = []
    variant_ids = []
    try:
        customer = User(
            full_name="Shop Checkout Customer",
            email=customer_email,
            password_hash="test-only",
            role="CUSTOMER",
            status="ACTIVE",
        )
        seller_user = User(
            full_name="Shop Checkout Seller",
            email=seller_email,
            password_hash="test-only",
            role="SELLER",
            status="ACTIVE",
        )
        db.add_all([customer, seller_user])
        db.flush()
        customer_id = customer.id
        seller_user_id = seller_user.id

        other_customer = User(
            full_name="Other Checkout Customer", email=f"other-customer-{suffix}@example.com",
            password_hash="test-only", role="CUSTOMER", status="ACTIVE",
        )
        other_seller_user = User(
            full_name="Other Checkout Seller", email=f"other-seller-{suffix}@example.com",
            password_hash="test-only", role="SELLER", status="ACTIVE",
        )
        db.add_all([other_customer, other_seller_user])
        db.flush()
        other_customer_id = other_customer.id
        other_seller_user_id = other_seller_user.id
        other_seller = Seller(user_id=other_seller_user.id, business_name=f"Other Shop {suffix}")
        db.add(other_seller)
        db.flush()
        other_seller_id = other_seller.id

        seller = Seller(user_id=seller_user.id, business_name=f"Shop Checkout {suffix}")
        db.add(seller)
        db.flush()
        seller_id = seller.id

        shops = [
            Shop(
                seller_id=seller.id,
                name=f"Hanoi {suffix}",
                city="Hà Nội", latitude=Decimal("21.03"), longitude=Decimal("105.85"),
                delivery_fee=Decimal("10000"),
                hourly_delivery_capacity=500,
                status="ACTIVE",
            ),
            Shop(
                seller_id=seller.id,
                name=f"Ho Chi Minh {suffix}",
                city="TP. Hồ Chí Minh", latitude=Decimal("10.78"), longitude=Decimal("106.69"),
                delivery_fee=Decimal("20000"),
                hourly_delivery_capacity=500,
                status="ACTIVE",
            ),
        ]
        db.add_all(shops)
        db.flush()
        shop_ids = [shop.id for shop in shops]
        shop_names = [shop.name for shop in shops]

        products = [
            Product(shop_id=shops[0].id, name=f"Hanoi bouquet {suffix}", base_price=Decimal("100000")),
            Product(shop_id=shops[1].id, name=f"HCMC bouquet {suffix}", base_price=Decimal("200000")),
        ]
        db.add_all(products)
        db.flush()
        product_ids = [product.id for product in products]
        product_names = [product.name for product in products]

        variants = [
            ProductVariant(product_id=products[0].id, name="Standard", price=Decimal("100000"), stock_quantity=20, sku=f"SHOPTEST-{suffix}-1"),
            ProductVariant(product_id=products[1].id, name="Standard", price=Decimal("200000"), stock_quantity=20, sku=f"SHOPTEST-{suffix}-2"),
        ]
        db.add_all(variants)
        db.flush()
        variant_ids = [variant.id for variant in variants]

        cart = Cart(user_id=customer.id)
        db.add(cart)
        db.flush()
        cart_id = cart.id
        cart_items = [
            CartItem(cart_id=cart.id, product_id=products[0].id, variant_id=variants[0].id, quantity=1, option_ids=[]),
            CartItem(cart_id=cart.id, product_id=products[1].id, variant_id=variants[1].id, quantity=1, option_ids=[]),
        ]
        db.add_all(cart_items)
        db.commit()
        cart_item_ids = [item.id for item in cart_items]
        token = create_token(customer)
        seller_token = create_token(seller_user)
        other_customer_token = create_token(other_customer)
        other_seller_token = create_token(other_seller_user)
    finally:
        db.close()

    body = {
        "recipient_name": "Flower Test Recipient",
        "recipient_phone": "0900000000",
        "shipping_address": "12 Test Street", "latitude": "21.04", "longitude": "105.86",
        "requested_delivery_date": (date.today() + timedelta(days=7)).isoformat(),
        "requested_time_slot": "10:00-11:00",
        "payment_method": "COD",
        "delivery_type": "STANDARD",
        "cart_item_ids": cart_item_ids,
    }
    base_url = os.getenv("TEST_API_URL", "http://127.0.0.1:8000").rstrip("/")
    request = Request(
        f"{base_url}/api/v1/orders/checkout",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    before = SessionLocal()
    try:
        orders_before = before.scalar(select(func.count(Order.id)).where(Order.customer_id == customer_id))
    finally:
        before.close()

    try:
        try:
            with urlopen(request, timeout=30):
                raise AssertionError("Checkout Checkout must remain blocked until road distance is available")
        except HTTPError as exc:
            assert exc.code == 503
            assert json.loads(exc.read().decode("utf-8"))["detail"] == "DISTANCE_UNAVAILABLE"

        verify = SessionLocal()
        try:
            assert verify.scalar(select(func.count(Order.id)).where(Order.customer_id == customer_id)) == orders_before
            assert verify.scalar(select(func.count(CartItem.id)).where(CartItem.cart_id == cart_id)) == 2
            assert all(verify.get(ProductVariant, variant_id).stock_quantity == 20 for variant_id in variant_ids)
        finally:
            verify.close()
    finally:
        cleanup = SessionLocal()
        try:
            if order_id is not None:
                cleanup.execute(delete(CheckoutRequest).where(CheckoutRequest.order_id == order_id))
                cleanup.execute(delete(Delivery).where(Delivery.seller_order_id.in_(
                    cleanup.query(SellerOrder.id).filter(SellerOrder.order_id == order_id)
                )))
                cleanup.execute(delete(OrderItem).where(OrderItem.order_id == order_id))
                cleanup.execute(delete(Payment).where(Payment.order_id == order_id))
                cleanup.execute(delete(SellerOrder).where(SellerOrder.order_id == order_id))
                cleanup.execute(delete(Order).where(Order.id == order_id))
            if cart_id is not None:
                cleanup.execute(delete(CartItem).where(CartItem.cart_id == cart_id))
                cleanup.execute(delete(Cart).where(Cart.id == cart_id))
            if variant_ids:
                cleanup.execute(delete(AvailabilityCalendar).where(AvailabilityCalendar.variant_id.in_(variant_ids)))
                cleanup.execute(delete(InventoryBatch).where(InventoryBatch.variant_id.in_(variant_ids)))
                cleanup.execute(delete(ProductVariant).where(ProductVariant.id.in_(variant_ids)))
            if product_ids:
                cleanup.execute(delete(ProductOption).where(ProductOption.product_id.in_(product_ids)))
                cleanup.execute(delete(Wishlist).where(Wishlist.product_id.in_(product_ids)))
                cleanup.execute(delete(Product).where(Product.id.in_(product_ids)))
            if shop_ids:
                cleanup.execute(delete(Shop).where(Shop.id.in_(shop_ids)))
            if seller_id is not None:
                cleanup.execute(delete(Seller).where(Seller.id == seller_id))
            if other_seller_id is not None:
                cleanup.execute(delete(Seller).where(Seller.id == other_seller_id))
            if customer_id is not None:
                cleanup.execute(delete(Wishlist).where(Wishlist.user_id == customer_id))
                cleanup.execute(delete(EmailOtp).where(EmailOtp.email == customer_email))
                cleanup.execute(delete(User).where(User.id == customer_id))
            if other_customer_id is not None:
                cleanup.execute(delete(User).where(User.id == other_customer_id))
            if seller_user_id is not None:
                cleanup.execute(delete(EmailOtp).where(EmailOtp.email == seller_email))
                cleanup.execute(delete(User).where(User.id == seller_user_id))
            if other_seller_user_id is not None:
                cleanup.execute(delete(User).where(User.id == other_seller_user_id))
            cleanup.commit()
        finally:
            cleanup.close()
