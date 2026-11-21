"""Financial release races through endpoint handlers on guarded PostgreSQL."""
from concurrent.futures import ProcessPoolExecutor
from base64 import b64decode
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from multiprocessing import get_context
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import event, func, select
from sqlalchemy.exc import DBAPIError

from app.api import routes
from app.database import SessionLocal, engine
from app.models import (
    Cart, CartItem, CheckoutRequest, CustomerAddress, Delivery, DeliveryEvent, DeliveryJob, DeliveryQuoteRedemption,
    DeliveryPhoto, DeliverySlot, DeliveryZone, DriverProfile, Order, Payment,
    Product, ProductVariant, Seller, SellerOrder, Shop, User, Wallet, WalletTransaction,
)
from app.schemas import AdminCODCollectionReviewIn, AdminFailedReturnRefundIn, CartItemQuantityIn, CheckoutIn
from app.services import cod_service as cod
from app.services import driver_service
from app.services.road_distance_service import MotorcycleRoute, SimulatedDemoRoadDistanceProvider
from app.services.routing_location_service import location_fingerprint, review_location
from app.services.vietmap_road_distance import TransportResponse, VietmapRoadDistanceProvider
from safety import install_write_guard, verify_target


RELEASE_PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRRoAAAAASUVORK5CYII="
)


class RouteFixture:
    def route(self, *coordinates, departure_at=None):
        assert engine.pool.checkedout() == 0
        return MotorcycleRoute(coordinates[:2], coordinates[2:], Decimal(2000), Decimal(780),
                               "VIETMAP", datetime.now(timezone.utc))


class ConcurrentRouteFixture(RouteFixture):
    def route(self, *coordinates, departure_at=None):
        race_start.wait(timeout=15)
        return super().route(*coordinates, departure_at=departure_at)


def _worker_setup(barrier):
    verify_target()
    install_write_guard(engine)
    global race_start
    race_start = barrier
    # A deterministic road result isolates PostgreSQL transaction semantics.
    routes._road_distance_provider = lambda: SimulatedDemoRoadDistanceProvider(Decimal("2"))


def _worker(action, user_id, target, key):
    with SessionLocal() as db:
        user = db.get(User, user_id)
        race_start.wait(timeout=15)
        if action == "refund-write-error":
            event.listen(db, "before_flush", _raise_on_refund_audit)
        if action == "signed-wallet-write-error":
            event.listen(db, "after_flush", _raise_after_quote_redemption)
        try:
            if action in {"WALLET", "COD"} or action.startswith("signed-wallet"):
                if action.startswith("signed-wallet"):
                    routes.settings.road_distance_provider = "vietmap"
                    routes._road_distance_provider = ConcurrentRouteFixture if action == "signed-wallet-race" else RouteFixture
                response = Response(status_code=201)
                method = "WALLET" if action.startswith("signed-wallet") else action
                order = routes.checkout(CheckoutIn(**target, payment_method=method), response, user, db, key)
                return response.status_code, order.id
            if action == "review":
                routes.admin_review_cod_collection(target, AdminCODCollectionReviewIn(
                    approved=True, reason="Verified synthetic COD evidence"), user, db)
                return 200, target
            result = routes.admin_refund_failed_return(target, AdminFailedReturnRefundIn(
                reason="Verified fixture return evidence"), user, db)
            return 200, result["wallet_transaction_id"]
        except HTTPException as exc:
            db.rollback()
            return exc.status_code, exc.detail
        except DBAPIError as exc:
            if action not in {"refund-write-error", "signed-wallet-write-error"} or exc.orig.sqlstate != "22012":
                raise
            db.rollback()
            return 500, "fixture audit write failure"


def _raise_on_refund_audit(session, *_):
    if any(isinstance(row, DeliveryEvent) and row.event_type == "FAILED_RETURN_REFUNDED" for row in session.new):
        session.connection().exec_driver_sql("SELECT 1 / 0")


def _raise_after_quote_redemption(session, *_):
    marker = next((row for row in session.new if isinstance(row, DeliveryQuoteRedemption)), None)
    if marker:
        assert session.connection().scalar(select(DeliveryQuoteRedemption.order_id).where(
            DeliveryQuoteRedemption.quote_id == marker.quote_id
        )) == marker.order_id
        session.connection().exec_driver_sql("SELECT 1 / 0")


def _race(*calls):
    context = get_context("spawn")
    with ProcessPoolExecutor(max_workers=len(calls), mp_context=context, initializer=_worker_setup,
                             initargs=(context.Barrier(len(calls)),)) as pool:
        futures = [pool.submit(_worker, *call) for call in calls]
        return [future.result(timeout=45) for future in futures]


def _fixture(balances, *, stock=1):
    suffix = uuid4().hex[:10]
    with SessionLocal.begin() as db:
        merchant = User(full_name="Fixture merchant", email=f"merchant-{suffix}@test.invalid", password_hash="fixture", role="SELLER")
        admin = User(full_name="Fixture admin", email=f"admin-{suffix}@test.invalid", password_hash="fixture", role="ADMIN")
        driver_user = User(full_name="Fixture driver", email=f"driver-{suffix}@test.invalid", password_hash="fixture", role="DRIVER")
        buyers = [User(full_name="Fixture buyer", email=f"buyer-{suffix}-{i}@test.invalid", password_hash="fixture", role="CUSTOMER")
                  for i in range(len(balances))]
        db.add_all([merchant, admin, driver_user, *buyers])
        db.flush()
        seller = Seller(user_id=merchant.id, business_name="Fixture merchant")
        driver = DriverProfile(user_id=driver_user.id, full_name="Fixture driver", phone=f"{driver_user.id:010d}")
        db.add_all([seller, driver])
        db.flush()
        shop = Shop(seller_id=seller.id, name="Fixture merchant", latitude=Decimal("21.03"),
                    longitude=Decimal("105.85"), city="Hà Nội", express_enabled=True)
        db.add(shop)
        db.flush()
        db.add_all([DeliverySlot(shop_id=shop.id, time_slot="10:00-11:00", capacity=2, is_active=True),
                    DeliveryZone(shop_id=shop.id, zone_name="Fixture zone", radius_km=10)])
        product = Product(shop_id=shop.id, name=f"Fixture bouquet {suffix}", base_price=100000)
        db.add(product)
        db.flush()
        variant = ProductVariant(product_id=product.id, name="Fixture pack", price=100000, stock_quantity=stock)
        db.add(variant)
        db.flush()
        for buyer, balance in zip(buyers, balances):
            cart = Cart(user_id=buyer.id)
            db.add(cart)
            db.add(Wallet(user_id=buyer.id, balance=balance, is_active=True))
            db.flush()
            db.add(CartItem(cart_id=cart.id, product_id=product.id, variant_id=variant.id, quantity=1, option_ids=[]))
        return [buyer.id for buyer in buyers], admin.id, driver.id, variant.id, shop.id


def _payload():
    return {
        "recipient_name": "Fixture recipient", "recipient_phone": "0900000000",
        "shipping_address": "12 Fixture Street", "shipping_city": "Hà Nội",
        "latitude": "21.04", "longitude": "105.86", "delivery_type": "EXPRESS",
        "requested_delivery_date": (date.today() + timedelta(days=7)).isoformat(),
        "requested_time_slot": "10:00-11:00",
    }


def _signed_payload(monkeypatch, buyer, admin, shop_id):
    payload = _payload()
    monkeypatch.setattr(routes.settings, "road_distance_provider", "vietmap")
    monkeypatch.setattr(routes, "_road_distance_provider", RouteFixture)
    with SessionLocal() as db:
        shop = db.get(Shop, shop_id)
        shop.address = "12 Fixture Pickup Street"
        address = CustomerAddress(customer_id=buyer, recipient_name=payload["recipient_name"],
                                  recipient_phone=payload["recipient_phone"], address=payload["shipping_address"],
                                  city=payload["shipping_city"], latitude=Decimal(payload["latitude"]),
                                  longitude=Decimal(payload["longitude"]))
        db.add(address)
        db.commit()
        operator = db.get(User, admin)
        for kind, location in (("shop", shop), ("customer-address", address)):
            review_location(db, operator, kind, location.id,
                            confirmation=(location_fingerprint(kind, location), "Synthetic route test"))
        quote = routes.delivery_quote(delivery_type="EXPRESS", address_id=address.id,
                                      delivery_date=date.fromisoformat(payload["requested_delivery_date"]),
                                      time_slot=payload["requested_time_slot"], user=db.get(User, buyer), db=db)
        assert quote["eligible"] and quote["fee"] == 15000
        payload.update(address_id=address.id, expected_total="115000", delivery_quote_token=quote["delivery_quote_token"])
    return payload


def test_two_processes_consume_one_quote_and_rollback_after_marker(monkeypatch):
    (buyer,), admin, _, variant_id, shop_id = _fixture([300000])
    payload = _signed_payload(monkeypatch, buyer, admin, shop_id)
    assert _race(("signed-wallet-write-error", buyer, payload, "first"))[0][0] == 500
    with SessionLocal() as db:
        assert db.get(ProductVariant, variant_id).stock_quantity == 1
        assert db.scalar(select(Wallet.balance).where(Wallet.user_id == buyer)) == 300000
        assert not db.scalar(select(Order.id).where(Order.customer_id == buyer))
        assert db.scalar(select(func.count(CartItem.id)).join(Cart).where(Cart.user_id == buyer)) == 1
    results = _race(("signed-wallet-race", buyer, payload, "first"),
                    ("signed-wallet-race", buyer, payload, "second"))
    assert len([status for status, _ in results if status == 201]) == 1
    assert len([status for status, _ in results if status in {400, 409}]) == 1
    with SessionLocal() as db:
        order = db.scalar(select(Order).where(Order.customer_id == buyer))
        assert db.scalar(select(func.count(DeliveryQuoteRedemption.quote_id)).where(
            DeliveryQuoteRedemption.order_id == order.id
        )) == 1
        assert db.scalar(select(Wallet.balance).where(Wallet.user_id == buyer)) == 185000


def test_route_timeout_retry_releases_pool_and_rechecks_cart(monkeypatch):
    (buyer,), admin, _, variant_id, shop_id = _fixture([300000], stock=2)
    payload = _signed_payload(monkeypatch, buyer, admin, shop_id)
    with SessionLocal() as db:
        item_id = db.scalar(select(CartItem.id).join(Cart).where(Cart.user_id == buyer))

    class ChangeCartAndTimeout:
        calls = 0

        def get(self, *_args, **_kwargs):
            self.calls += 1
            assert engine.pool.checkedout() == 0
            if self.calls == 1:
                with SessionLocal() as writer:
                    # NOWAIT proves the checkout request leaves the customer row free.
                    user = writer.scalar(select(User).where(User.id == buyer).with_for_update(nowait=True))
                    routes.update_cart_item(item_id, CartItemQuantityIn(quantity=2), user, writer)
                raise TimeoutError()
            return TransportResponse(200, b'{"code":"OK","paths":[{"distance":2000,"time":780000}]}')

    transport = ChangeCartAndTimeout()
    provider = VietmapRoadDistanceProvider(api_key="isolated-synthetic-key", transport=transport, max_retries=1)
    monkeypatch.setattr(routes, "_road_distance_provider", lambda: provider)
    with SessionLocal() as db:
        with pytest.raises(HTTPException, match="DELIVERY_QUOTE_CHANGED"):
            routes.checkout(CheckoutIn(**payload, payment_method="WALLET"), Response(),
                            db.get(User, buyer), db, "outdated-cart")
        db.rollback()
        assert transport.calls == 2
        assert db.get(CartItem, item_id).quantity == 2
        assert db.get(ProductVariant, variant_id).stock_quantity == 2
        assert db.scalar(select(Wallet.balance).where(Wallet.user_id == buyer)) == 300000


def test_legacy_attestation_does_not_rewrite_historical_address(monkeypatch):
    (buyer,), admin, driver_id, _, shop_id = _fixture([0])
    payload = _signed_payload(monkeypatch, buyer, admin, shop_id)
    monkeypatch.setattr(routes.settings, "road_distance_provider", "disabled")
    monkeypatch.setattr(routes, "_road_distance_provider", lambda: SimulatedDemoRoadDistanceProvider(Decimal(2)))
    with SessionLocal() as db:
        customer, operator, shop = db.get(User, buyer), db.get(User, admin), db.get(Shop, shop_id)
        order = routes.checkout(CheckoutIn(**payload, payment_method="COD"), Response(), customer, db, "legacy")
        job = order.seller_orders[0].delivery.job
        job_id = job.id
        fingerprint = location_fingerprint("shop", shop)
        driver = db.get(DriverProfile, driver_id)
        driver.status, driver.current_lat, driver.current_lng = "AVAILABLE", Decimal("21.02"), Decimal("105.85")
        assert driver_service.begin_driver_search(db, job, operator.id, RouteFixture()) is None
        db.commit()
        assert not driver_service.dispatch_pickup_verified(db, job, job.delivery)
        db.rollback()
        with pytest.raises(HTTPException, match="Admin role required"):
            routes.admin_attest_legacy_routing(job_id, payload["address_id"], fingerprint, "Fixture field record", customer, db)
        db.rollback()
        with pytest.raises(HTTPException, match="LEGACY_LOCATION_UNVERIFIED"):
            routes.admin_attest_legacy_routing(job_id, payload["address_id"], "0" * 64, "Fixture field record", operator, db)
        db.rollback()
        for _ in range(2):
            assert routes.admin_attest_legacy_routing(
                job_id, payload["address_id"], fingerprint, "Fixture field record", operator, db
            )["verified"]
        assert db.scalar(select(func.count(DeliveryEvent.id)).where(
            DeliveryEvent.delivery_job_id == job_id, DeliveryEvent.event_type == "LEGACY_ROUTING_ATTESTED"
        )) == 1
        assert driver_service.dispatch_pickup_verified(db, job, job.delivery)
        address = job.delivery.address
        job.picked_up_at = driver_service._utcnow()
        db.commit()
        with pytest.raises(HTTPException, match="LEGACY_LOCATION_NOT_ELIGIBLE"):
            routes.admin_attest_legacy_routing(job_id, payload["address_id"], fingerprint, "Fixture field record", operator, db)
        db.rollback()
        assert job.delivery.address == address


@pytest.mark.parametrize("payment_method", ["COD", "WALLET"])
def test_checkout_and_seller_preparation_use_only_internal_delivery(monkeypatch, payment_method):
    (buyer,), _, driver_id, _, shop_id = _fixture([300000])
    monkeypatch.setattr(routes, "_road_distance_provider", lambda: SimulatedDemoRoadDistanceProvider(Decimal(2)))
    with SessionLocal() as db:
        customer = db.get(User, buyer)
        driver = db.get(DriverProfile, driver_id)
        driver.status, driver.current_lat, driver.current_lng = "AVAILABLE", Decimal("21.02"), Decimal("105.85")
        db.commit()
        order = routes.checkout(CheckoutIn(**_payload(), payment_method=payment_method), Response(),
                                customer, db, "internal-checkout")
        parcel = order.seller_orders[0]
        seller = db.get(User, db.get(Shop, shop_id).seller.user_id)
        for status in ("PREPARING", "READY", "READY"):
            assert routes.update_seller_order(parcel.id, status, seller, db)["status"] == status
        for _ in range(2):
            with pytest.raises(HTTPException, match="EXTERNAL_BOOKING_RETIRED") as retired:
                routes.request_seller_delivery(parcel.id, seller)
            assert retired.value.status_code == 410
        db.rollback()
        delivery = parcel.delivery
        assert delivery.provider is None and delivery.provider_delivery_id is None
        assert delivery.job.status == "DRIVER_ASSIGNED"
        assert db.scalar(select(func.count(DeliveryJob.id)).where(DeliveryJob.delivery_id == delivery.id)) == 1
        assert db.scalar(select(func.count(DeliveryEvent.id)).where(
            DeliveryEvent.delivery_job_id == delivery.job.id, DeliveryEvent.event_type == "DRIVER_ASSIGNED"
        )) == 1
        with pytest.raises(HTTPException, match="DELIVERY_DRIVER_WORKFLOW_REQUIRED"):
            routes.update_seller_order(parcel.id, "DELIVERED", seller, db)


def test_wallet_checkout_same_key_then_refund_across_processes(monkeypatch):
    (buyer,), admin, driver, variant_id, shop_id = _fixture([300000])
    payload = _signed_payload(monkeypatch, buyer, admin, shop_id)
    created, replayed = sorted(_race(
        ("signed-wallet", buyer, payload, "same-attempt"), ("signed-wallet", buyer, payload, "same-attempt")
    ), reverse=True)
    assert created[0] == 201 and replayed == (200, created[1])
    with SessionLocal.begin() as db:
        order = db.get(Order, created[1])
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == buyer))
        assert order.total_amount == order.payment.amount == Decimal(115000)
        assert order.payment.status == "PAID" and wallet.balance == 185000
        assert db.scalar(select(func.count(CheckoutRequest.id)).where(CheckoutRequest.order_id == order.id)) == 1
        assert db.scalar(select(func.count(DeliveryQuoteRedemption.quote_id)).where(
            DeliveryQuoteRedemption.order_id == order.id
        )) == 1
        assert db.get(ProductVariant, variant_id).stock_quantity == 0
        parcel = order.seller_orders[0]
        delivery = parcel.delivery
        job = db.scalar(select(DeliveryJob).where(DeliveryJob.delivery_id == delivery.id))
        job.status = delivery.status = parcel.status = order.status = "FAILED"
        public_path = routes.MEDIA_DIR / "release-restore-product.png"
        private_path = routes._MEDIA_DIR / "release-restore-proof.png"
        for path in (public_path, private_path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(RELEASE_PNG)
        db.get(ProductVariant, variant_id).product.image_url = f"/media/{public_path.name}"
        photo = DeliveryPhoto(delivery_job_id=job.id, driver_id=driver, file_path=str(private_path),
                              original_filename=private_path.name, content_type="image/png",
                              file_size_bytes=len(RELEASE_PNG))
        db.add(photo)
        db.flush()
        db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type="PHOTO_UPLOADED",
                             to_status="FAILED", metadata_json={"photo_id": photo.id, "phase": "RETURN_TO_SHOP"}))
        job_id = job.id

    failed = _race(("refund-write-error", admin, job_id, None), ("refund-write-error", admin, job_id, None))
    assert [status for status, _ in failed] == [500, 500]
    with SessionLocal() as db:
        order = db.get(Order, created[1])
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == buyer))
        assert order.payment_status == order.payment.status == "PAID" and wallet.balance == 185000
        assert not db.scalar(select(WalletTransaction.id).where(
            WalletTransaction.wallet_id == wallet.id, WalletTransaction.tx_type == "REFUND"
        ))
        assert not db.scalar(select(DeliveryEvent.id).where(
            DeliveryEvent.delivery_job_id == job_id, DeliveryEvent.event_type == "FAILED_RETURN_REFUNDED"
        ))

    result = _race(("refund", admin, job_id, None), ("refund", admin, job_id, None))
    assert any(status == 200 for status, _ in result)
    assert all(status in {200, 409} for status, _ in result)
    with SessionLocal() as db:
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == buyer))
        entries = db.scalars(select(WalletTransaction).where(WalletTransaction.wallet_id == wallet.id)
                             .order_by(WalletTransaction.id)).all()
        assert [(row.tx_type, row.amount) for row in entries] == [("PAYMENT", 115000), ("REFUND", 115000)]
        assert wallet.balance == 300000
        payment = db.scalar(select(Payment).where(Payment.order_id == created[1]))
        assert db.get(Order, created[1]).payment_status == payment.status == "REFUNDED"


def test_checkout_competing_buyers_and_insufficient_wallet_rollback():
    buyers, _, _, variant_id, shop_id = _fixture([300000, 300000])
    results = _race(*[("WALLET", buyer, _payload(), "last-unit") for buyer in buyers])
    assert sum(status == 201 for status, _ in results) == 1
    assert sum(status in {400, 409} for status, _ in results) == 1
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Order.id)).where(Order.customer_id.in_(buyers))) == 1
        assert db.get(ProductVariant, variant_id).stock_quantity == 0
        assert db.scalar(select(func.count(Delivery.id)).where(Delivery.shop_id == shop_id)) == 1
        assert db.scalar(select(func.sum(Wallet.balance)).where(Wallet.user_id.in_(buyers))) == 485000

    (buyer,), _, _, variant_id, shop_id = _fixture([10000])
    results = _race(("WALLET", buyer, _payload(), "poor-1"), ("WALLET", buyer, _payload(), "poor-2"))
    assert [status for status, _ in results] == [400, 400]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Order.id)).where(Order.customer_id == buyer)) == 0
        assert db.scalar(select(func.count(Delivery.id)).where(Delivery.shop_id == shop_id)) == 0
        assert db.get(ProductVariant, variant_id).stock_quantity == 1
        assert db.scalar(select(func.count(CartItem.id)).join(Cart).where(Cart.user_id == buyer)) == 1
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == buyer))
        assert wallet.balance == 10000
        assert not db.scalar(select(WalletTransaction.id).where(WalletTransaction.wallet_id == wallet.id))


def test_cod_confirmation_same_report_race_settles_once(monkeypatch):
    (buyer,), admin, _, _, _ = _fixture([0])
    monkeypatch.setattr(routes, "_road_distance_provider", lambda: SimulatedDemoRoadDistanceProvider(Decimal("2")))
    with SessionLocal() as db:
        order = routes.checkout(CheckoutIn(**_payload(), payment_method="COD"), Response(),
                                db.get(User, buyer), db, "cod-attempt")
        parcel = db.get(Order, order.id).seller_orders[0]
        delivery = parcel.delivery
        job = db.scalar(select(DeliveryJob).where(DeliveryJob.delivery_id == delivery.id))
        job.status = delivery.status = parcel.status = "DELIVERED"
        report = DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type=cod.COLLECTION,
                               to_status="DELIVERED", metadata_json={"amount": "115000", "outcome": "COLLECTED",
                                                                      "kind": "DRIVER_COLLECTION",
                                                                      "seller_order_id": parcel.id})
        db.add(report)
        db.flush()
        report_id, order_id, job_id = report.id, order.id, job.id
        db.commit()
    results = _race(("review", admin, report_id, None), ("review", admin, report_id, None))
    assert sorted(status for status, _ in results) == [200, 409]
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        assert order.payment.status == order.payment_status == "PAID"
        assert order.payment.amount == 115000
        assert db.scalar(select(func.count(DeliveryEvent.id)).where(
            DeliveryEvent.delivery_job_id == job_id, DeliveryEvent.event_type == cod.REVIEW
        )) == 1


@pytest.mark.parametrize("method", ["COD", "WALLET"])
def test_different_parcels_serialize_against_same_payment_cap(method):
    (buyer,), admin, driver, _, first_shop = _fixture([0])
    _, _, _, _, second_shop = _fixture([0])
    # Reproduce legacy orders where the sum of parcel allocations exceeds
    # the parent payment cap. Each parcel fits individually.
    collecting = method == "COD"
    status = "PENDING" if collecting else "PAID"
    parcel_status = "DELIVERED" if collecting else "FAILED"
    with SessionLocal.begin() as db:
        order = Order(customer_id=buyer, subtotal=1000, total_amount=1000,
                      shipping_address="Fixture address", recipient_name="Fixture buyer",
                      recipient_phone="0900000000", requested_delivery_date=date.today(), payment_status=status)
        order.payment = Payment(method=method, amount=1000, status=status)
        db.add(order)
        db.flush()
        order_id = order.id
        targets = []
        for shop_id in (first_shop, second_shop):
            shop = db.get(Shop, shop_id)
            parcel = SellerOrder(order_id=order.id, shop_id=shop.id, seller_id=shop.seller_id,
                                 subtotal=590, status=parcel_status)
            delivery = Delivery(seller_order=parcel, shop_id=shop.id, recipient_name="Fixture buyer",
                                recipient_phone="0900000000", address="Fixture address", delivery_date=date.today(),
                                time_slot="10:00-11:00", delivery_fee=10, status=parcel_status)
            job = DeliveryJob(delivery=delivery, driver_id=driver, status=parcel_status)
            db.add(job)
            db.flush()
            if collecting:
                report = DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type=cod.COLLECTION,
                                       to_status=parcel_status, metadata_json={"kind": "DRIVER_COLLECTION",
                                       "amount": "600", "outcome": "COLLECTED", "seller_order_id": parcel.id})
                db.add(report)
                db.flush()
                targets.append(("review", admin, report.id, None))
            else:
                photo = DeliveryPhoto(delivery_job_id=job.id, driver_id=driver, file_path="legacy-return.png",
                                      original_filename="legacy-return.png", content_type="image/png", file_size_bytes=1)
                db.add(photo)
                db.flush()
                db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type="PHOTO_UPLOADED",
                                     to_status=parcel_status, metadata_json={"photo_id": photo.id, "phase": "RETURN_TO_SHOP"}))
                targets.append(("refund", admin, job.id, None))

    assert sorted(status for status, _ in _race(*targets)) == [200, 409]
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        if collecting:
            assert order.payment_status == order.payment.status == "PARTIALLY_PAID"
            assert sum(cod.confirmed_collections(db, order_id).values()) == 600
        else:
            assert order.payment_status == order.payment.status == "PARTIALLY_REFUNDED"
            wallet = db.scalar(select(Wallet).where(Wallet.user_id == buyer))
            assert wallet.balance == 600
            assert db.scalar(select(func.count(WalletTransaction.id)).where(
                WalletTransaction.wallet_id == wallet.id, WalletTransaction.tx_type == "REFUND"
            )) == 1
