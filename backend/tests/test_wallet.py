"""Tests for Wallet feature in AI FLOWER marketplace.

Verifies:
- Wallet auto-creation on query.
- Simulated demo top-up with balance increment and transaction logging.
- Top-up idempotency (duplicate key returns existing tx without double credit).
- Checkout payment using wallet (balance debit, payment record, order status CONFIRMED).
- Insufficient balance rejection (HTTP 400).
- Order cancellation auto-refund (credits wallet, records REFUND tx, exactly-once guarantee).
- Admin endpoints (list wallets and transactions).
"""

from datetime import date, timedelta
from decimal import Decimal
import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import routes
from app.database import Base
from app.models import (
    AvailabilityCalendar,
    Cart,
    CartItem,
    CustomerAddress,
    Delivery,
    DeliveryEvent,
    DeliveryJob,
    DeliveryPhoto,
    DeliverySlot,
    DeliveryZone,
    DriverEarning,
    DriverProfile,
    InventoryBatch,
    Order,
    OrderItem,
    Payment,
    Product,
    ProductVariant,
    Seller,
    SellerOrder,
    Shop,
    User,
    Wallet,
    WalletTransaction,
)
from app.schemas import CheckoutIn, WalletTopupIn
from app.services.driver_service import complete_job_with_photos
from app.services.wallet_service import (
    get_or_create_wallet,
    pay_with_wallet,
    refund_to_wallet,
    refund_seller_order_to_wallet,
    topup_wallet,
)


@pytest.fixture
def memory_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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

    needed_tables = [
        User.__table__,
        CustomerAddress.__table__,
        Seller.__table__,
        Shop.__table__,
        DeliverySlot.__table__,
        DeliveryZone.__table__,
        Product.__table__,
        ProductVariant.__table__,
        AvailabilityCalendar.__table__,
        InventoryBatch.__table__,
        Cart.__table__,
        CartItem.__table__,
        Order.__table__,
        OrderItem.__table__,
        SellerOrder.__table__,
        Delivery.__table__,
        DriverProfile.__table__,
        DriverEarning.__table__,
        DeliveryPhoto.__table__,
        Payment.__table__,
        Wallet.__table__,
        WalletTransaction.__table__,
    ]
    Base.metadata.create_all(engine, tables=needed_tables)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        cust = User(id=1, email="cust@example.com", password_hash="pw", full_name="Alice", role="CUSTOMER")
        admin = User(id=99, email="admin@example.com", password_hash="pw", full_name="Root Admin", role="ADMIN")
        seller_user = User(id=2, email="seller@example.com", password_hash="pw", full_name="Bob", role="SELLER")
        seller = Seller(id=1, user_id=2, business_name="Bob Floral")
        shop = Shop(
            id=1,
            seller_id=1,
            name="Bob Flower Shop",
            city="Ho Chi Minh City",
            district="District 1",
            latitude=Decimal("10.7769"),
            longitude=Decimal("106.7009"),
            opening_time="07:00",
            closing_time="21:00",
            hourly_delivery_capacity=10,
        )
        slot = DeliverySlot(id=1, shop_id=1, time_slot="10:00-11:00", capacity=10, is_active=True)
        zone = DeliveryZone(id=1, shop_id=1, zone_name="Q1", radius_km=Decimal("10.0"), is_active=True)
        prod = Product(id=1, shop_id=1, name="Red Roses", base_price=Decimal("100000"), status="ACTIVE")
        var = ProductVariant(id=1, product_id=1, name="Bouquet 10", price=Decimal("100000"), stock_quantity=50, is_active=True)
        cal = AvailabilityCalendar(id=1, variant_id=1, available_date=routes._business_today(), capacity=50, reserved_quantity=0, is_closed=False)
        cart = Cart(id=1, user_id=1)
        cart_item = CartItem(id=1, cart_id=1, product_id=1, variant_id=1, quantity=1)

        session.add_all([cust, admin, seller_user, seller, shop, slot, zone, prod, var, cal, cart, cart_item])
        session.commit()
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine, tables=needed_tables)


class TestWalletService:
    def test_get_or_create_wallet(self, memory_db):
        """User initially has no wallet in DB; querying wallet initializes one with 0 VND balance."""
        wallet = get_or_create_wallet(memory_db, user_id=1)
        assert wallet.user_id == 1
        assert wallet.balance == Decimal("0.00")
        assert wallet.currency == "VND"
        assert wallet.is_active is True

    def test_topup_wallet_success_and_idempotency(self, memory_db):
        """Top-up increases balance and generates a transaction. Same idempotency_key returns existing tx."""
        tx1 = topup_wallet(
            memory_db,
            user_id=1,
            amount=Decimal("500000"),
            description="Nạp tiền MoMo demo",
            idempotency_key="TOPUP-001",
        )
        memory_db.commit()

        assert tx1.amount == Decimal("500000")
        assert tx1.balance_after == Decimal("500000")
        assert tx1.tx_type == "TOPUP"

        # Check wallet
        wallet = get_or_create_wallet(memory_db, user_id=1)
        assert wallet.balance == Decimal("500000")

        # Duplicate topup with same idempotency key must NOT add more balance
        tx2 = topup_wallet(
            memory_db,
            user_id=1,
            amount=Decimal("500000"),
            idempotency_key="TOPUP-001",
        )
        assert tx2.id == tx1.id
        assert wallet.balance == Decimal("500000")

    def test_topup_invalid_amount(self, memory_db):
        """Negative or zero topup is rejected."""
        with pytest.raises(HTTPException) as exc_zero:
            topup_wallet(memory_db, user_id=1, amount=Decimal("0"))
        assert exc_zero.value.status_code == 400

        with pytest.raises(HTTPException) as exc_neg:
            topup_wallet(memory_db, user_id=1, amount=Decimal("-10000"))
        assert exc_neg.value.status_code == 400

    def test_topup_replay_is_scoped_to_wallet_and_amount(self, memory_db):
        first = topup_wallet(memory_db, 1, Decimal("20"), idempotency_key="repeat")
        second = topup_wallet(memory_db, 99, Decimal("30"), idempotency_key="repeat")
        memory_db.commit()
        assert first.wallet_id != second.wallet_id
        assert topup_wallet(memory_db, 1, Decimal("20"), idempotency_key="repeat").id == first.id
        with pytest.raises(HTTPException) as conflict:
            topup_wallet(memory_db, 1, Decimal("30"), idempotency_key="repeat")
        assert conflict.value.status_code == 409
        assert get_or_create_wallet(memory_db, 1).balance == 20
        assert get_or_create_wallet(memory_db, 99).balance == 30
        assert memory_db.query(WalletTransaction).count() == 2

    def test_legacy_topup_replay_does_not_credit_again(self, memory_db):
        original = topup_wallet(memory_db, 1, Decimal("42"))
        original.idempotency_key = "before-upgrade"
        memory_db.commit()
        replay = topup_wallet(memory_db, 1, Decimal("42"), idempotency_key="before-upgrade")
        assert replay.id == original.id
        assert get_or_create_wallet(memory_db, 1).balance == 42

    def test_new_wallet_topups_reject_fractional_vnd_and_keep_legacy_replay(self, memory_db):
        wallet = get_or_create_wallet(memory_db, 1)
        wallet.balance = Decimal("42.75")
        original = WalletTransaction(wallet_id=wallet.id, tx_type="TOPUP", amount=wallet.balance,
                                     balance_after=wallet.balance, status="COMPLETED", idempotency_key="legacy-decimal")
        memory_db.add(original)
        memory_db.commit()
        assert topup_wallet(memory_db, 1, Decimal("42.75"), idempotency_key="legacy-decimal").id == original.id
        for amount in (Decimal("42.75"), Decimal("42.00")):
            with pytest.raises(HTTPException) as rejected:
                topup_wallet(memory_db, 1, amount, idempotency_key="new-decimal")
            assert rejected.value.status_code == 422
        assert get_or_create_wallet(memory_db, 1).balance == Decimal("42.75")
        assert memory_db.query(WalletTransaction).count() == 1

    def test_wallet_debit_replay_rejects_unsettled_ledger_record(self, memory_db):
        topup_wallet(memory_db, 1, Decimal("200000"))
        wallet = get_or_create_wallet(memory_db, 1)
        memory_db.add(WalletTransaction(wallet_id=wallet.id, amount=Decimal("50000"),
                                        balance_after=wallet.balance, tx_type="PAYMENT",
                                        reference_id="26", status="FAILED"))
        memory_db.commit()

        with pytest.raises(HTTPException) as conflict:
            pay_with_wallet(memory_db, 1, Decimal("50000"), 26)

        assert conflict.value.status_code == 409
        assert wallet.balance == Decimal("200000")
        assert memory_db.query(WalletTransaction).filter_by(reference_id="26").count() == 1

    def test_simulated_funding_disabled_outside_demo(self, memory_db, monkeypatch):
        monkeypatch.setattr(routes.settings, "app_env", "production")
        user = memory_db.get(User, 1)
        assert routes.get_my_wallet(user, memory_db).demo_topup_enabled is False
        with pytest.raises(HTTPException) as disabled:
            routes.topup_my_wallet(WalletTopupIn(amount=10), user, memory_db)
        assert disabled.value.status_code == 503
        assert memory_db.query(WalletTransaction).count() == 0

    def test_delivery_completion_waits_for_cod_review(self, memory_db):
        order = Order(customer_id=1, total_amount=200, shipping_address="fixture", recipient_name="Fixture",
                      recipient_phone="0", requested_delivery_date=routes._business_today(), status="DELIVERING", payment_status="UNPAID")
        memory_db.add(order)
        memory_db.flush()
        seller_order = SellerOrder(order_id=order.id, seller_id=1, shop_id=1, subtotal=200, status="DELIVERING")
        memory_db.add(seller_order)
        memory_db.flush()
        delivery = Delivery(seller_order_id=seller_order.id, shop_id=1, recipient_name="Fixture",
                            recipient_phone="0", address="fixture", delivery_date=routes._business_today(), time_slot="10:00-11:00",
                            status="DELIVERING")
        payment = Payment(order_id=order.id, method="COD", amount=200, status="PENDING")
        driver_user = User(email="fixture-driver@example.invalid", password_hash="fixture",
                           full_name="Fixture driver", role="DRIVER")
        memory_db.add_all([payment, delivery, driver_user])
        memory_db.flush()
        driver = DriverProfile(user_id=driver_user.id, full_name="Fixture driver", phone="0000000000", status="BUSY")
        memory_db.add(driver)
        memory_db.flush()
        job = DeliveryJob(delivery_id=delivery.id, driver_id=driver.id, status="ARRIVED_AT_CUSTOMER")
        memory_db.add(job)
        memory_db.flush()
        for phase in ("PICKUP", "DELIVERY"):
            for number in range(2):
                photo = DeliveryPhoto(delivery_job_id=job.id, driver_id=driver.id, file_path=f"{phase}-{number}.png",
                                      original_filename="fixture.png", content_type="image/png", file_size_bytes=1)
                memory_db.add(photo)
                memory_db.flush()
                memory_db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type="PHOTO_UPLOADED",
                                            to_status=job.status, metadata_json={"phase": phase, "photo_id": photo.id}))
        memory_db.commit()
        seller = memory_db.get(User, memory_db.get(Seller, 1).user_id)
        with pytest.raises(HTTPException, match="DELIVERY_DRIVER_WORKFLOW_REQUIRED"):
            routes.update_seller_order(seller_order.id, "DELIVERED", seller, memory_db)
        memory_db.rollback()
        complete_job_with_photos(memory_db, job, driver, driver_user.id)
        memory_db.commit()
        memory_db.expire_all()
        assert order.status == "DELIVERED" and order.payment_status == "UNPAID"
        assert payment.status == "PENDING" and payment.paid_at is None and payment.transaction_code is None

    def test_wallet_checkout_payment_and_cancel_refund(self, memory_db, monkeypatch):
        """Full end-to-end: topup -> checkout with WALLET -> cancel order -> automatic refund."""
        delivery_day = routes._business_today() + timedelta(days=1)
        cust = memory_db.get(User, 1)

        # 1. Topup 1,000,000 VND
        topup_wallet(memory_db, user_id=1, amount=Decimal("1000000"), description="Initial funding")
        memory_db.commit()

        # 2. Mock location service road distance (3.0 km)
        monkeypatch.setattr(routes, "get_road_distance_km", lambda *args, **kwargs: Decimal("3.0"))

        # 3. Checkout with WALLET payment method
        payload = CheckoutIn(
            recipient_name="Alice Recipient",
            recipient_phone="0901234567",
            shipping_address="123 Le Loi, Q1",
            shipping_city="Ho Chi Minh City",
            shipping_district="District 1",
            latitude=Decimal("10.7760"),
            longitude=Decimal("106.7000"),
            requested_delivery_date=delivery_day,
            requested_time_slot="10:00-11:00",
            payment_method="WALLET",
            delivery_type="EXPRESS",
        )

        order_out = routes.checkout(payload=payload, response=Response(), user=cust, db=memory_db)
        memory_db.commit()

        assert order_out.status == "CONFIRMED"
        assert order_out.payment_status == "PAID"
        assert order_out.payment.method == "WALLET"
        assert order_out.payment.status == "PAID"

        # Verify wallet balance debited
        wallet = get_or_create_wallet(memory_db, user_id=1)
        expected_balance = Decimal("1000000") - order_out.total_amount
        assert wallet.balance == expected_balance

        # Verify payment transaction recorded
        pay_tx = memory_db.query(WalletTransaction).filter(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.tx_type == "PAYMENT",
            WalletTransaction.reference_id == str(order_out.id),
        ).first()
        assert pay_tx is not None
        assert pay_tx.amount == order_out.total_amount

        # 4. Cancel the order -> Should auto-refund to wallet!
        cancel_out = routes.cancel_order(order_id=order_out.id, user=cust, db=memory_db)
        memory_db.commit()

        assert cancel_out.status == "CANCELLED"
        assert cancel_out.payment_status == "REFUNDED"

        # Wallet balance fully restored to 1,000,000 VND
        memory_db.refresh(wallet)
        assert wallet.balance == Decimal("1000000")

        # Verify refund transaction recorded
        refund_tx = memory_db.query(WalletTransaction).filter(
            WalletTransaction.wallet_id == wallet.id,
            WalletTransaction.tx_type == "REFUND",
            WalletTransaction.reference_id == str(order_out.id),
        ).first()
        assert refund_tx is not None
        assert refund_tx.amount == order_out.total_amount

    def test_wallet_checkout_insufficient_balance(self, memory_db, monkeypatch):
        """Checkout with WALLET fails with HTTP 400 when user has insufficient funds."""
        delivery_day = routes._business_today() + timedelta(days=1)
        cust = memory_db.get(User, 1)

        # User has only 10,000 VND, but order costs ~125,000 VND
        topup_wallet(memory_db, user_id=1, amount=Decimal("10000"))
        memory_db.commit()

        monkeypatch.setattr(routes, "get_road_distance_km", lambda *args, **kwargs: Decimal("3.0"))

        payload = CheckoutIn(
            recipient_name="Alice Recipient",
            recipient_phone="0901234567",
            shipping_address="123 Le Loi, Q1",
            shipping_city="Ho Chi Minh City",
            shipping_district="District 1",
            latitude=Decimal("10.7760"),
            longitude=Decimal("106.7000"),
            requested_delivery_date=delivery_day,
            requested_time_slot="10:00-11:00",
            payment_method="WALLET",
            delivery_type="EXPRESS",
        )

        with pytest.raises(HTTPException) as exc_info:
            routes.checkout(payload=payload, response=Response(), user=cust, db=memory_db)
        assert exc_info.value.status_code == 400
        assert "Số dư ví không đủ" in exc_info.value.detail

    def test_failed_return_refund_is_idempotent_and_capped(self, memory_db):
        first, created = refund_seller_order_to_wallet(
            memory_db, user_id=1, amount=Decimal("80"), order_id=700,
            seller_order_id=701, delivery_job_id=702, maximum_amount=Decimal("100"), reason="returned",
        )
        memory_db.commit()
        replay, replay_created = refund_seller_order_to_wallet(
            memory_db, user_id=1, amount=Decimal("80"), order_id=700,
            seller_order_id=701, delivery_job_id=702, maximum_amount=Decimal("100"), reason="retry",
        )
        memory_db.commit()
        assert created is True
        assert replay_created is False
        assert replay.id == first.id
        wallet = get_or_create_wallet(memory_db, 1)
        assert wallet.balance == Decimal("80")
        assert memory_db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 1
        with pytest.raises(HTTPException) as over_refund:
            refund_seller_order_to_wallet(
                memory_db, user_id=1, amount=Decimal("30"), order_id=700,
                seller_order_id=703, delivery_job_id=704, maximum_amount=Decimal("100"), reason="second seller",
            )
        assert over_refund.value.status_code == 409
        memory_db.rollback()
        assert wallet.balance == Decimal("80")

    def test_failed_return_respects_cancellation_refunds_and_legacy_keys(self, memory_db):
        wallet = get_or_create_wallet(memory_db, 1)
        wallet.balance = Decimal("60")
        memory_db.add(WalletTransaction(
            wallet_id=wallet.id, tx_type="REFUND", amount=60, balance_after=60,
            status="COMPLETED", reference_id="order:300:seller-cancel:301",
        ))
        # A historical client-supplied key resembles a new refund operation.
        memory_db.add(WalletTransaction(
            wallet_id=wallet.id, tx_type="TOPUP", amount=20, balance_after=80,
            status="COMPLETED", idempotency_key="failed-return-refund:999",
        ))
        wallet.balance = Decimal("80")
        memory_db.commit()
        for seller_order_id, delivery_job_id, amount in ((301, 101, 20), (302, 102, 60), (303, 999, 20)):
            with pytest.raises(HTTPException) as rejected:
                refund_seller_order_to_wallet(
                    memory_db, 1, Decimal(amount), 300, seller_order_id, delivery_job_id,
                    Decimal("100"), "returned",
                )
            assert rejected.value.status_code == 409
        memory_db.rollback()
        assert wallet.balance == Decimal("80")
        assert memory_db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 1

    def test_admin_wallet_endpoints(self, memory_db):
        """Admin can list all customer wallets and all wallet transactions."""
        admin_user = memory_db.get(User, 99)
        cust = memory_db.get(User, 1)

        # Add topup
        topup_wallet(memory_db, user_id=1, amount=Decimal("200000"), description="Admin test")
        memory_db.commit()

        # Customer calling admin endpoint gets 403
        with pytest.raises(HTTPException) as exc_cust:
            routes.admin_list_wallets(user=cust, db=memory_db)
        assert exc_cust.value.status_code == 403

        with pytest.raises(HTTPException) as exc_cust_tx:
            routes.admin_list_wallet_transactions(user=cust, db=memory_db)
        assert exc_cust_tx.value.status_code == 403

        # Admin calling gets results
        wallets = routes.admin_list_wallets(user=admin_user, db=memory_db)
        assert len(wallets) >= 1
        assert any(w.user_id == 1 and w.balance == Decimal("200000") for w in wallets)

        txs = routes.admin_list_wallet_transactions(user=admin_user, db=memory_db)
        assert len(txs) >= 1
        assert any(tx.amount == Decimal("200000") and tx.tx_type == "TOPUP" for tx in txs)
