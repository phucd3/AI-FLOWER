"""Exercise quote acceptance with independent transactions on guarded PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi import HTTPException
from sqlalchemy import func, select

from app.api import routes
from app.database import SessionLocal
from app.models import CartItem, Conversation, Message, Product, ProductVariant, Seller, Shop, User
from app.schemas import CartItemIn, MessageCreateIn, QuoteCreateIn


def test_concurrent_quote_acceptance_returns_committed_line_once():
    with SessionLocal() as db:
        customer = User(email="buyer-quote@example.org", full_name="Buyer Test", role="CUSTOMER", password_hash="unused")
        owner = User(email="seller-quote@example.org", full_name="Seller Test", role="SELLER", password_hash="unused")
        seller = Seller(user=owner, business_name="Quote Test")
        shop = Shop(seller=seller, name="Quote Test")
        db.add_all([shop, customer])
        db.flush()
        product = Product(shop_id=shop.id, name="Quote Flower", base_price=200000, status="ACTIVE")
        conversation = Conversation(customer_id=customer.id, shop_id=shop.id)
        db.add_all([product, conversation, routes.Cart(user_id=customer.id)])
        db.flush()
        variant = ProductVariant(product_id=product.id, name="Bouquet", price=200000, stock_quantity=10, is_active=True)
        db.add(variant)
        db.commit()
        base_line = routes.add_cart(CartItemIn(product_id=product.id, variant_id=variant.id), customer, db)
        sent = routes.create_product_quote(conversation.id, QuoteCreateIn(
            product_id=product.id, variant_id=variant.id, quantity=2, unit_price=150000,
        ), owner, db)
        customer_id = customer.id

    barrier = Barrier(2)

    def accept():
        with SessionLocal() as db:
            customer = db.get(User, customer_id)
            barrier.wait(timeout=5)
            return routes.accept_quote(sent.conversation_id, sent.id, customer, db)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [pool.submit(accept) for _ in range(2)]
        results = first.result(timeout=15), second.result(timeout=15)

    assert results[0] == results[1]
    line_id = results[0]["cart_item_id"]
    assert line_id != base_line["cart_item_id"]
    with SessionLocal() as db:
        line = db.get(CartItem, line_id)
        assert line.quantity == 2 and line.custom_unit_price == 150000
        assert db.get(CartItem, base_line["cart_item_id"]).quantity == 1
        assert db.scalar(select(func.count(Message.id)).where(
            Message.conversation_id == sent.conversation_id, Message.message_type == "SYSTEM",
        )) == 1


def test_split_contact_messages_are_serialized_on_postgresql():
    with SessionLocal.begin() as db:
        buyer = User(email="buyer-fragments@example.org", full_name="Buyer Test", role="CUSTOMER", password_hash="unused")
        owner = User(email="seller-fragments@example.org", full_name="Seller Test", role="SELLER", password_hash="unused")
        shop = Shop(seller=Seller(user=owner, business_name="Fragment Test"), name="Fragment Test")
        conversation = Conversation(customer=buyer, shop=shop)
        db.add(conversation)
        db.flush()
        conversation_id, buyer_id = conversation.id, buyer.id

    barrier = Barrier(2, timeout=10)

    def send(fragment):
        with SessionLocal() as db:
            buyer = db.get(User, buyer_id)
            barrier.wait()
            try:
                routes.send_conversation_message(conversation_id, MessageCreateIn(content=fragment), buyer, db)
            except HTTPException as error:
                assert error.status_code == 400 and error.detail["code"] == "CHAT_OFF_PLATFORM"
                return "blocked"
            return "stored"

    # Either ordering completes a plausible phone. Exactly one may commit.
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(send, ["09012", "09034"])) == ["blocked", "stored"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Message.id)).where(Message.conversation_id == conversation_id)) == 1
