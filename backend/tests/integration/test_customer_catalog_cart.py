import json
import os
from decimal import Decimal
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from sqlalchemy import delete, func, select

from app.auth import create_token
from app.database import SessionLocal
from app.models import Cart, CartItem, DeliverySlot, Order, Product, ProductVariant, Seller, Shop, User


def _api(method, path, token, body=None):
    base_url = os.getenv("TEST_API_URL", "http://127.0.0.1:8000").rstrip("/")
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    request = Request(f"{base_url}/api/v1{path}", data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8", errors="replace"))


def test_customer_catalog_and_cart_api_use_server_product_price():
    suffix = uuid4().hex[:12]
    customer_id = seller_user_id = seller_id = shop_id = product_id = variant_id = cart_id = None
    db = SessionLocal()
    try:
        customer = User(full_name="Catalog Cart Customer", email=f"catalog-customer-{suffix}@example.test",
                        password_hash="test-only", role="CUSTOMER", status="ACTIVE")
        seller_user = User(full_name="Catalog Cart Seller", email=f"catalog-seller-{suffix}@example.test",
                           password_hash="test-only", role="SELLER", status="ACTIVE")
        db.add_all([customer, seller_user]); db.flush()
        customer_id, seller_user_id = customer.id, seller_user.id
        seller = Seller(user_id=seller_user.id, business_name=f"Catalog Shop {suffix}")
        db.add(seller); db.flush(); seller_id = seller.id
        shop = Shop(seller_id=seller.id, name=f"Catalog Shop {suffix}", city="Hà Nội",
                    latitude=Decimal("21.0285"), longitude=Decimal("105.8542"), status="ACTIVE")
        db.add(shop); db.flush(); shop_id = shop.id
        db.add(DeliverySlot(shop_id=shop.id, time_slot="17:00-18:00", capacity=5, is_active=True))
        product = Product(shop_id=shop.id, name=f"Catalog Flower {suffix}", description="Synthetic catalog item",
                          base_price=Decimal("120000"), status="ACTIVE")
        db.add(product); db.flush(); product_id = product.id
        variant = ProductVariant(product_id=product.id, name="Standard", price=Decimal("120000"),
                                 stock_quantity=12, is_active=True, sku=f"CATALOG-{suffix}")
        db.add(variant); db.flush(); variant_id = variant.id
        cart = Cart(user_id=customer.id); db.add(cart); db.flush(); cart_id = cart.id
        customer_token = create_token(customer)
        seller_token = create_token(seller_user)
        db.commit()
    finally:
        db.close()

    try:
        persisted_before = SessionLocal()
        try:
            existing_shop = persisted_before.get(Shop, shop_id)
            original_standard_fee = existing_shop.delivery_fee
            original_express_fee = existing_shop.express_fee
        finally:
            persisted_before.close()

        status, seller_shop = _api("PUT", "/seller/shop", seller_token, {
            "name": f"Catalog Shop {suffix}", "delivery_fee": "1", "express_fee": "2",
        })
        assert status == 200
        assert seller_shop["delivery_fee"] is None and seller_shop["express_fee"] is None
        persisted_after = SessionLocal()
        try:
            saved_shop = persisted_after.get(Shop, shop_id)
            assert saved_shop.delivery_fee == original_standard_fee
            assert saved_shop.express_fee == original_express_fee
        finally:
            persisted_after.close()

        status, products = _api("GET", f"/products?shop_id={shop_id}", "")
        assert status == 200
        assert any(row["id"] == product_id and row["name"] == f"Catalog Flower {suffix}" for row in products)
        status, detail = _api("GET", f"/products/{product_id}", "")
        assert status == 200 and detail["variants"][0]["price"] == "120000.00"

        status, initial_cart = _api("GET", "/cart", customer_token)
        assert status == 200 and initial_cart["items"] == []
        for quantity in (2, 3):
            status, _ = _api("POST", "/cart/items", customer_token, {
                "product_id": product_id, "variant_id": variant_id,
                "quantity": quantity, "option_ids": [], "price": 1,
            })
            assert status == 200
        status, cart_state = _api("GET", "/cart", customer_token)
        assert status == 200 and len(cart_state["items"]) == 1
        assert cart_state["items"][0]["quantity"] == 5
        assert Decimal(str(cart_state["items"][0]["unit_price"])) == Decimal("120000.00")
        assert Decimal(str(cart_state["total"])) == Decimal("600000.00")
        assert cart_state["delivery_fee_configured"] is False
        assert cart_state["items"][0]["delivery_fee"] is None

        status, quote = _api("GET", "/delivery-quote?latitude=21.0285&longitude=105.8542", customer_token)
        assert status == 200
        assert quote["tariff_type"] == "STANDARD"
        assert quote["tariff_status"] == "CONFIGURED"
        assert quote["tariff_configured"] is True
        # Capacity and the approved Standard tariff exist. Purchase eligibility
        # still fails closed without a road provider.
        assert quote["eligible"] is False and quote["availability"] is True
        assert quote["fee"] is None
        assert quote["road_distance_status"] == "DISTANCE_UNAVAILABLE"
        assert quote["reason"] == "DISTANCE_UNAVAILABLE"

        status, express_quote = _api(
            "GET",
            "/delivery-quote?delivery_type=EXPRESS&latitude=21.0285&longitude=105.8542&distance_km=1.0",
            customer_token,
        )
        assert status == 200
        assert express_quote["tariff_type"] == "EXPRESS"
        assert express_quote["tariff_status"] == "CONFIGURED"
        assert express_quote["road_distance_status"] == "DISTANCE_UNAVAILABLE"
        assert express_quote["eligible"] is False and express_quote["fee"] is None
        assert express_quote["distance_km"] is None

        before = SessionLocal()
        try:
            order_count_before = before.scalar(select(func.count()).select_from(Order))
            stock_before = before.get(ProductVariant, variant_id).stock_quantity
        finally:
            before.close()
        status, checkout_result = _api("POST", "/orders/checkout", customer_token, {
            "recipient_name": "Test Recipient", "recipient_phone": "0900000000",
            "shipping_address": "12 Test Street", "shipping_city": "Hà Nội",
            "latitude": "21.0285", "longitude": "105.8542",
            "requested_delivery_date": "2099-01-01", "requested_time_slot": "17:00-18:00",
            "payment_method": "COD", "delivery_type": "STANDARD",
            "cart_item_ids": [cart_state["items"][0]["id"]],
        })
        assert status == 503
        assert checkout_result["detail"] == "DISTANCE_UNAVAILABLE"
        status, express_checkout_result = _api("POST", "/orders/checkout", customer_token, {
            "recipient_name": "Test Recipient", "recipient_phone": "0900000000",
            "shipping_address": "12 Test Street", "shipping_city": "Hà Nội",
            "latitude": "21.0285", "longitude": "105.8542",
            "requested_delivery_date": "2099-01-01", "requested_time_slot": "17:00-18:00",
            "payment_method": "COD", "delivery_type": "EXPRESS",
            "cart_item_ids": [cart_state["items"][0]["id"]],
        })
        assert status == 503
        assert express_checkout_result["detail"] == "DISTANCE_UNAVAILABLE"
        after = SessionLocal()
        try:
            assert after.scalar(select(func.count()).select_from(Order)) == order_count_before
            assert after.get(ProductVariant, variant_id).stock_quantity == stock_before == 12
        finally:
            after.close()
        assert _api("GET", "/cart", seller_token)[0] == 403
        item_id = cart_state["items"][0]["id"]
        assert _api("DELETE", f"/cart/items/{item_id}", customer_token)[0] == 200
        assert _api("GET", "/cart", customer_token)[1]["items"] == []
    finally:
        cleanup = SessionLocal()
        try:
            if cart_id is not None:
                cleanup.execute(delete(CartItem).where(CartItem.cart_id == cart_id))
                cleanup.execute(delete(Cart).where(Cart.id == cart_id))
            if variant_id is not None:
                cleanup.execute(delete(ProductVariant).where(ProductVariant.id == variant_id))
            if product_id is not None:
                cleanup.execute(delete(Product).where(Product.id == product_id))
            if shop_id is not None:
                cleanup.execute(delete(Shop).where(Shop.id == shop_id))
            if seller_id is not None:
                cleanup.execute(delete(Seller).where(Seller.id == seller_id))
            if customer_id is not None:
                cleanup.execute(delete(User).where(User.id == customer_id))
            if seller_user_id is not None:
                cleanup.execute(delete(User).where(User.id == seller_user_id))
            cleanup.commit()
        finally:
            cleanup.close()
