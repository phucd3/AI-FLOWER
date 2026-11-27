"""Financial release races through endpoint handlers on guarded PostgreSQL."""
from concurrent.futures import ProcessPoolExecutor
from base64 import b64decode
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from multiprocessing import get_context
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import event, func, select
from sqlalchemy.exc import DBAPIError

from app.api import routes
from app.auth import create_token
from app.database import SessionLocal, engine
from app.main import app
from app.models import (
    Cart, CartItem, CheckoutRequest, CustomerAddress, Delivery, DeliveryEvent, DeliveryJob, DeliveryQuoteRedemption,
    DeliveryPhoto, DeliverySlot, DeliveryZone, DriverProfile, Order, Payment,
    Product, ProductVariant, Seller, SellerOrder, Shop, User, Voucher, Wallet, WalletTransaction,
)
from app.schemas import AdminCODCollectionReviewIn, AdminFailedReturnRefundIn, CartItemQuantityIn, CheckoutIn
from app.services import cod_service as cod
from app.services import driver_service
from app.services.road_distance_service import MotorcycleRoute, SimulatedDemoRoadDistanceProvider
from app.services.routing_location_service import location_fingerprint, review_location
from app.services.vietmap_road_distance import TransportResponse, VietmapRoadDistanceProvider
from app.services.wallet_service import pay_with_wallet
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
            if action == "wallet-debit":
                tx = pay_with_wallet(db, user_id, Decimal("85000"), target)
                db.commit()
                return 200, tx.id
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


def _bearer(db, user_id):
    return {"Authorization": f"Bearer {create_token(db.get(User, user_id))}"}


def test_signed_multi_seller_quote_matches_checkout_and_parcel_cancellation(monkeypatch):
    (buyer,), admin, _, first_variant, first_shop = _fixture([0], stock=2)
    (other_buyer,), _, _, second_variant, second_shop = _fixture([0], stock=2)
    payload = _signed_payload(monkeypatch, buyer, admin, first_shop)
    with SessionLocal() as db:
        first = db.get(Shop, first_shop)
        second = db.get(Shop, second_shop)
        first.fast_enabled = second.fast_enabled = True
        second.latitude, second.address = Decimal("21.05"), "53 Fixture Pickup Street"
        db.commit()
        review_location(db, db.get(User, admin), "shop", second.id,
                        confirmation=(location_fingerprint("shop", second), "Synthetic route test"))
        cart = db.scalar(select(Cart).where(Cart.user_id == buyer))
        variant = db.get(ProductVariant, second_variant)
        item = CartItem(cart_id=cart.id, product_id=variant.product_id, variant_id=variant.id, quantity=1)
        voucher = Voucher(code=f"QUOTE-{uuid4().hex[:12]}", name="Fixture voucher", scope="SHOP",
                          shop_id=first_shop, discount_type="FIXED", discount_value=5000)
        db.add_all([item, voucher])
        db.flush()
        item_ids = db.scalars(select(CartItem.id).where(CartItem.cart_id == cart.id)).all()
        code = voucher.code
        buyer_headers = _bearer(db, buyer)
        seller_headers = [_bearer(db, db.get(Seller, shop.seller_id).user_id) for shop in (first, second)]
        db.commit()

    class TwoShopRoutes(RouteFixture):
        first_meters = Decimal(1212)

        def route(self, *coordinates, departure_at=None):
            route = super().route(*coordinates, departure_at=departure_at)
            distance = self.first_meters if coordinates[0] == Decimal("21.03") else Decimal(2623)
            return MotorcycleRoute(route.origin, route.destination, distance, route.duration_seconds,
                                   route.provider, route.calculated_at)

    road = TwoShopRoutes()
    monkeypatch.setattr(routes, "_road_distance_provider", lambda: road)
    req = dict(delivery_type="FAST", delivery_date=payload["requested_delivery_date"],
               time_slot=" 10:00-11:00 ", address_id=payload["address_id"],
               cart_item_ids=",".join(map(str, item_ids)), voucher_code=code, distance_km=500)
    with closing(TestClient(app)) as client:
        quoted = client.get("/api/v1/delivery-quote", params=req, headers=buyer_headers)
        assert quoted.status_code == 200, quoted.text
        quote = quoted.json(parse_float=Decimal)
        assert quote["eligible"] and quote["delivery_type"] == "FAST" and quote["tariff_type"] == "EXPRESS"
        assert quote["time_slot"] == "10:00-11:00"
        assert Decimal(quote["distance_km"]) == Decimal("2.62")
        assert (Decimal(quote["subtotal"]), Decimal(quote["discount_amount"]),
                Decimal(quote["total_fee"]), Decimal(quote["total_amount"])) == (200000, 5000, 30000, 225000)
        payload.update(delivery_type="FAST", voucher_code=code, cart_item_ids=item_ids, payment_method="COD",
                       expected_total=str(quote["total_amount"]), delivery_quote_token=quote["delivery_quote_token"])
        headers = {**buyer_headers, "Idempotency-Key": "signed-two-sellers"}
        with monkeypatch.context() as pilot:
            pilot.setattr(routes, "payos_checkout_available", lambda *_: True)
            unsupported = client.post("/api/v1/orders/checkout", json={**payload, "payment_method": "PAYOS"},
                                      headers=headers)
            assert unsupported.status_code == 409 and unsupported.json()["detail"] == "PAYOS_SINGLE_SHOP_PILOT"
        road.first_meters = Decimal(1312)  # Same tariff band, different route distance.
        stale = client.post("/api/v1/orders/checkout", json=payload, headers=headers)
        assert stale.status_code == 409 and stale.json()["detail"] == "DELIVERY_QUOTE_CHANGED"
        with SessionLocal() as db:
            assert not db.scalar(select(Order.id).where(Order.customer_id == buyer))
            assert [db.get(ProductVariant, key).stock_quantity for key in (first_variant, second_variant)] == [2, 2]
        road.first_meters = Decimal(1212)
        placed = client.post("/api/v1/orders/checkout", json=payload, headers=headers)
        assert placed.status_code == 201, placed.text
        order = placed.json()
        replay = client.post("/api/v1/orders/checkout", json=payload, headers=headers)
        assert replay.status_code == 200 and replay.json()["id"] == order["id"]
        assert (order["status"], order["payment_status"], order["payment"]["status"]) == ("CONFIRMED", "UNPAID", "PENDING")
        assert (order["requested_delivery_date"], order["requested_time_slot"], order["delivery_type"]) == (
            quote["delivery_date"], quote["time_slot"], quote["delivery_type"]
        )
        assert Decimal(order["delivery_distance_km"]) == Decimal(quote["distance_km"])
        assert Decimal(order["total_amount"]) == Decimal(order["payment"]["amount"]) == Decimal(quote["total_amount"])
        parcels = {parcel["shop_id"]: parcel for parcel in order["seller_orders"]}
        for shop_quote in quote["shops"]:
            delivery = parcels[shop_quote["shop_id"]]["delivery"]
            assert Decimal(delivery["delivery_fee"]) == shop_quote["fee"]
            assert Decimal(delivery["distance_km"]) == Decimal(shop_quote["distance_km"])
            assert delivery["delivery_type"] == "FAST" and delivery["time_slot"] == quote["time_slot"]
        assert [Decimal(parcels[key]["subtotal"]) for key in (first_shop, second_shop)] == [95000, 100000]
        with SessionLocal() as db:
            assert [db.get(ProductVariant, key).stock_quantity for key in (first_variant, second_variant)] == [1, 1]
            assert db.scalar(select(func.count(CartItem.id)).join(Cart).where(Cart.user_id == other_buyer)) == 1
        for index, (shop_id, headers) in enumerate(zip((first_shop, second_shop), seller_headers)):
            parcel_id = parcels[shop_id]["id"]
            path = f"/api/v1/seller/orders/{parcel_id}/delivery/cancel"
            result = client.post(path, headers=headers)
            assert result.status_code == 200, result.text
            assert client.post(path, headers=headers).status_code == 409
            with SessionLocal() as db:
                persisted = db.get(Order, order["id"])
                assert persisted.total_amount == Decimal(quote["total_amount"])
                assert cod.payable_amount(persisted) == (118000 if index == 0 else 0)
                assert persisted.payment.status == ("PENDING" if index == 0 else "CANCELLED")
                assert [db.get(ProductVariant, key).stock_quantity for key in (first_variant, second_variant)] == [
                    2, 1 if index == 0 else 2,
                ]


@pytest.mark.parametrize("method", ["COD", "WALLET"])
def test_checkout_delivery_reconciliation_and_seller_funds(monkeypatch, method):
    from pydantic import SecretStr

    (buyer,), admin, driver_id, _, shop_id = _fixture([250000])
    prepaid = method == "WALLET"
    monkeypatch.setattr(routes, "_road_distance_provider", lambda: SimulatedDemoRoadDistanceProvider())
    candidates = driver_service._dispatch_candidates
    monkeypatch.setattr(driver_service, "_dispatch_candidates", lambda *args, **kwargs: [
        driver for driver in candidates(*args, **kwargs) if driver.id == driver_id
    ])
    monkeypatch.setattr(routes.settings, "delivery_calendar_enabled", True)
    monkeypatch.setattr(routes.settings, "financial_reconciliation_enabled", True)
    monkeypatch.setattr(routes.settings, "seller_finance_enabled", True)
    monkeypatch.setattr(routes.settings, "seller_bank_encryption_key", SecretStr(Fernet.generate_key().decode("ascii")))
    with SessionLocal.begin() as db:
        seller = db.get(Seller, db.get(Shop, shop_id).seller_id)
        driver = db.get(DriverProfile, driver_id)
        driver.status = "AVAILABLE"
        driver.current_lat, driver.current_lng = Decimal("21.03"), Decimal("105.85")
        driver.location_updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        reviewer = User(email=f"fixture-review-{uuid4().hex}@test.invalid", full_name="Fixture reviewer",
                        role="ADMIN", password_hash="fixture")
        unauthorized_admin = User(email=f"fixture-unlisted-{uuid4().hex}@test.invalid", full_name="Unlisted admin",
                                  role="ADMIN", password_hash="fixture")
        db.add_all([reviewer, unauthorized_admin])
        db.flush()
        monkeypatch.setattr(routes.settings, "financial_admin_user_ids", {admin, reviewer.id})
        headers = {role: _bearer(db, user_id) for role, user_id in (
            ("buyer", buyer), ("seller", seller.user_id), ("driver", driver.user_id), ("admin", admin),
            ("reviewer", reviewer.id), ("unauthorized", unauthorized_admin.id),
        )}
    with closing(TestClient(app)) as client:
        def request(method, path, role, status=200, **kwargs):
            response = client.request(method, f"/api/v1/{path}", headers=headers[role], **kwargs)
            assert response.status_code == status, response.text
            return response.json()

        request("GET", "admin/finance/reconciliation", "unauthorized", 403)

        payload = _payload()
        params = {"delivery_date": payload["requested_delivery_date"], "time_slot": payload["requested_time_slot"],
                  **{key: payload[key] for key in ("delivery_type", "latitude", "longitude", "shipping_city")}}
        slot = request("GET", "delivery-slots", "buyer", params=params)["slots"][0]
        window_start = datetime.fromisoformat(slot["starts_at_utc"])
        assert slot["available"] and window_start.utcoffset() == timedelta(0) and window_start.hour == 3
        quote = request("GET", "delivery-quote", "buyer", params=params)
        assert quote["quote_id"] and quote["eligible"]
        order = request("POST", "orders/checkout", "buyer", 201, json=dict(
            payload, payment_method=method, delivery_quote_token=quote["delivery_quote_token"],
            expected_total=quote["total_amount"],
        ))
        order_path = f"orders/{order['id']}"
        parcel, = order["seller_orders"]
        job_id = parcel["delivery"]["job"]["id"]
        job_path = f"drivers/jobs/{job_id}"
        seller_path = f"seller/orders/{parcel['id']}"

        def payment_state(order_status, order_payment, payment, seller_status, job_statuses):
            detail = request("GET", order_path, "buyer")
            assert (detail["status"], detail["payment_status"], detail["payment"]["status"]) == (
                order_status, order_payment, payment
            )
            assert bool(detail["payment"]["paid_at"]) == (payment == "PAID")
            current_parcel, = detail["seller_orders"]
            assert current_parcel["id"] == parcel["id"] and current_parcel["status"] == seller_status
            job = current_parcel["delivery"]["job"]
            assert job["id"] == job_id and job["status"] in job_statuses

        order_payment, payment = ("PAID", "PAID") if prepaid else ("UNPAID", "PENDING")
        payment_state("CONFIRMED", order_payment, payment, "CONFIRMED", {"CREATED"})
        request("PATCH", seller_path + "/status", "seller", params={"status": "PREPARING"})
        payment_state("PREPARING", order_payment, payment, "PREPARING", {"CREATED"})
        request("PATCH", seller_path + "/status", "seller", params={"status": "READY"})
        payment_state("READY", order_payment, payment, "READY", {"SEARCHING_DRIVER", "DRIVER_ASSIGNED"})
        request("POST", f"admin/delivery-jobs/{job_id}/assign", "admin", json={"driver_id": driver_id})
        for step in ("accept", "arrived-shop"):
            request("POST", f"{job_path}/{step}", "driver")

        png = BytesIO()
        Image.new("RGB", (3, 3), "red").save(png, format="PNG")
        image = ("fixture.png", png.getvalue(), "image/png")
        coordinates = {"latitude": "21.04", "longitude": "105.86"}

        def proof(phase):
            for _ in range(2):
                request("POST", job_path + "/photos", "driver", 201,
                        data={**coordinates, "phase": phase}, files={"file": image})

        proof("PICKUP")
        approval = {"approved": True, "reason": "Verified synthetic cash evidence"}
        def review(report):
            return f"admin/cod-collection/reports/{report}/review"

        if not prepaid:
            request("POST", job_path + "/picked-up", "driver", 409)
            advance = request("POST", job_path + "/cod-advance", "driver", 201,
                              data={"amount": parcel["subtotal"]}, files={"evidence_file": image})
            request("POST", seller_path + "/cod-collection/report", "seller", 201,
                    data={"outcome": "COLLECTED", "reason_code": "FULL_AMOUNT_COLLECTED", "amount": parcel["subtotal"]},
                    files={"evidence_file": image})
            assert request("POST", review(advance["report_id"]), "admin", json=approval)["payment_status"] == "PENDING"
        for step in ("picked-up", "arrived-customer"):
            request("POST", f"{job_path}/{step}", "driver")
        proof("DELIVERY")
        request("POST", job_path + "/complete", "driver", json=coordinates)
        payment_state("DELIVERED", order_payment, payment, "DELIVERED", {"DELIVERED"})
        settle_path = f"admin/finance/settlements/{parcel['id']}"
        settlement = {"custody": "PLATFORM", "evidence_ref": f"reconcile-{parcel['id']}",
                      "shipping_cost": order["delivery_fee"], "confirmed_amount": order["total_amount"]}
        if not prepaid:
            request("POST", settle_path, "admin", 409, json=settlement)
            collection = request("POST", job_path + "/cod-collection", "driver", 201,
                                 data={"amount": order["total_amount"]}, files={"evidence_file": image})
            payment_state("DELIVERED", "UNPAID", "PENDING", "DELIVERED", {"DELIVERED"})
            report = collection["report_id"]
            request("POST", review(report), "seller", 403, json=approval)
            request("POST", review(report), "admin", json=approval)
            request("POST", review(report), "admin", 409, json=approval)
            request("POST", settle_path, "admin", 409, json=settlement)
            settlement.update(custody="DIRECT", confirmed_amount=order["total_amount"])
        payment_state("DELIVERED", "PAID", "PAID", "DELIVERED", {"DELIVERED"})
        if prepaid:
            quoted_shipping = Decimal(order["delivery_fee"])
            actual_shipping = quoted_shipping + 100
            shipping_case = client.post(f"/api/v1/admin/finance/parcels/{parcel['id']}/reconciliation",
                headers={**headers["admin"], "Idempotency-Key": "ship-case-" + uuid4().hex},
                json={"kind": "SHIPPING", "reason": "CARRIER_INVOICE",
                      "evidence_ref": f"carrier-invoice-{parcel['id']}", "actual": str(actual_shipping)})
            assert shipping_case.status_code == 201, shipping_case.text
            shipping_id = shipping_case.json()["id"]
            shipping_decision = {"status": "APPLIED", "reason": "EVIDENCE_VERIFIED",
                "evidence_ref": f"carrier-verified-{parcel['id']}"}
            reviewed_shipping = client.post(f"/api/v1/admin/finance/reconciliation/{shipping_id}/decision",
                headers=headers["reviewer"], json=shipping_decision)
            assert reviewed_shipping.status_code == 200, reviewed_shipping.text
            assert reviewed_shipping.json()["outcome"]["action"] == "RECORD_ONLY"
            settlement["shipping_cost"] = str(actual_shipping)
        settled = request("POST", settle_path, "admin", json=settlement)
        if prepaid:
            assert Decimal(settled["shipping_charge"]) == Decimal(order["delivery_fee"])
            assert Decimal(settled["shipping_cost"]) == Decimal(order["delivery_fee"]) + 100
        if not prepaid:
            assert Decimal(settled["credit"]) == 0
            assert Decimal(request("GET", "seller/finance", "seller")["available"]) == 0
            assert Decimal(request("GET", f"admin/finance/sellers/{parcel['seller_id']}", "admin")["summary"]["commission_debt"]) == Decimal(settled["commission"])
            return
        assert Decimal(settled["credit"]) == Decimal(parcel["seller_payout"])
        bank_data = {"bank_code": "FIXTURE", "account_number": "000000012345", "account_holder": "Fixture Beneficiary"}
        account = request("POST", "seller/finance/bank-accounts", "seller", 201, json=bank_data)
        request("POST", f"admin/finance/bank-accounts/{account['id']}/verify", "admin", json={
            **bank_data, "evidence_ref": f"account-proof-{account['id']}",
        })
        withdraw_amount = int(Decimal(settled["credit"]) - 5000)
        headers["seller"]["Idempotency-Key"] = "withdraw-" + uuid4().hex
        withdrawal = request("POST", "seller/finance/withdrawals", "seller", 201,
                             json={"bank_account_id": account["id"], "amount": withdraw_amount})
        review_path = f"admin/finance/withdrawals/{withdrawal['id']}/review"
        for state in ("APPROVED", "PROCESSING"):
            request("POST", review_path, "admin", json={"status": state})
        assert request("POST", review_path, "reviewer", json={
            "status": "PAID", "evidence_ref": f"payout-{withdrawal['id']}",
            "amount": withdraw_amount, "beneficiary_last_four": "2345",
        })["status"] == "PAID"
        case_headers = {**headers["admin"], "Idempotency-Key": "refund-case-" + uuid4().hex}
        case_response = client.post(f"/api/v1/admin/finance/parcels/{parcel['id']}/reconciliation",
            headers=case_headers, json={"kind": "REFUND", "reason": "CUSTOMER_RETURN",
                "evidence_ref": f"refund-intake-{parcel['id']}", "goods": 20000, "freight": 0,
                "seller_share": 12000, "channel": "WALLET", "funded_by": "PLATFORM"})
        assert case_response.status_code == 201, case_response.text
        case_id = case_response.json()["id"]
        decision = {"status": "APPLIED", "reason": "EVIDENCE_VERIFIED",
                    "evidence_ref": f"refund-wallet-{parcel['id']}", "verified_amount": 20000}
        case_path = f"/api/v1/admin/finance/reconciliation/{case_id}/decision"
        assert client.post(case_path, headers=headers["admin"], json=decision).status_code == 409
        applied = client.post(case_path, headers=headers["reviewer"], json=decision)
        assert applied.status_code == 200, applied.text
        assert Decimal(applied.json()["outcome"]["recovered_from_wallet"]) == 5000
        assert Decimal(applied.json()["outcome"]["refund_debt"]) == 7000
        assert client.post(case_path, headers=headers["reviewer"], json=decision).json()["status"] == "APPLIED"
        summary = request("GET", "seller/finance", "seller")
        assert Decimal(summary["withdrawn"]) == withdraw_amount and Decimal(summary["refund_debt"]) == 7000
        assert summary["payout_blocked"] and Decimal(summary["reconciliation_difference"]) == 0
        integrity = request("GET", f"admin/finance/sellers/{parcel['seller_id']}/ledger-integrity", "reviewer")
        assert integrity["verified"], integrity["issues"]


def test_same_wallet_order_concurrent_debit_records_one_ledger_transaction():
    (buyer,), _, _, variant_id, _ = _fixture([100000])
    reference = 10_000_000 + variant_id
    first, retry = _race(("wallet-debit", buyer, reference, None), ("wallet-debit", buyer, reference, None))
    assert first == retry and first[0] == 200
    with SessionLocal() as db:
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == buyer))
        debit, = db.scalars(select(WalletTransaction).where(WalletTransaction.wallet_id == wallet.id)).all()
        assert (debit.tx_type, debit.amount, debit.balance_after, debit.reference_id) == (
            "PAYMENT", 85000, 15000, str(reference)
        )
        assert wallet.balance == 15000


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
