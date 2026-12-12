import json
import os
import base64
import hashlib
import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlsplit
from websockets.sync.client import connect as websocket_connect
from uuid import uuid4

import httpx2
import pytest
from PIL import Image
from sqlalchemy import delete, select

from app.api import routes
from app.auth import create_token
from app.database import SessionLocal
from app.models import (Delivery, DeliveryEvent, DeliveryJob, DeliveryPhoto, DriverLocation, DriverProfile, Order, Seller,
                        SellerOrder, Shop, User, MIN_DELIVERY_PHOTOS)
from app.services.road_distance_service import SimulatedDemoRoadDistanceProvider
from app.services.driver_service import (DriverWorkflowError, _set_delivery_otp, begin_driver_search, complete_job,
    customer_otp, reject_job, reassign_timed_out_jobs)


def _api(method, path, token, body=None):
    base = os.getenv("TEST_API_URL", "http://127.0.0.1:8000").rstrip("/")
    request = Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                      method=method)
    try:
        with urlopen(request, timeout=20) as response:
            data = response.read()
            return response.status, json.loads(data) if data else {}
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def _websocket_handshake(path, token):
    base = urlsplit(os.getenv("TEST_API_URL", "http://127.0.0.1:8000"))
    key = base64.b64encode(os.urandom(16)).decode()
    sock = socket.create_connection((base.hostname, base.port or 80), timeout=10)
    try:
        request_path = f"/api/v1{path}"
        sock.sendall((f"GET {request_path} HTTP/1.1\r\nHost: {base.hostname}\r\nUpgrade: websocket\r\n"
                      f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                      f"Sec-WebSocket-Protocol: flowerai, {token}\r\n\r\n").encode())
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = sock.recv(4096)
            if not chunk:
                break
            response += chunk
        return int(response.split(b" ", 2)[1])
    finally:
        sock.close()


def _exercise_delivery_photo_upload(job_id, owner_token, other_token, customer_token):
    """Check multipart and the filesystem/DB side effects in the same TEST fixture."""
    path = f"/api/v1/drivers/jobs/{job_id}/photos"
    image = BytesIO()
    Image.new("RGB", (16, 16), "green").save(image, format="PNG")
    image_bytes = image.getvalue()

    def snapshot():
        with SessionLocal() as db:
            photos = db.scalars(select(DeliveryPhoto.id).where(DeliveryPhoto.delivery_job_id == job_id)).all()
            events = db.scalars(select(DeliveryEvent.id).where(DeliveryEvent.delivery_job_id == job_id)).all()
            return (set(photos), set(events), db.get(DeliveryJob, job_id).status,
                    {f.name for f in routes._MEDIA_DIR.iterdir() if f.name.startswith(f"job{job_id}_")})

    def headers(token, key):
        return {"Authorization": f"Bearer {token}", "Idempotency-Key": key}

    base = os.environ["TEST_API_URL"]
    target = urlsplit(base)
    assert target.scheme == "http" and target.hostname == "127.0.0.1"
    default_fields = {"phase": "DELIVERY", "latitude": "10.0", "longitude": "106.03"}
    with httpx2.Client(base_url=base, timeout=20, trust_env=False) as client:
        before = snapshot()
        for token, fields, filename, raw, content_type, expected in (
            (customer_token, default_fields, "proof.png", image_bytes, "image/png", 403),
            (other_token, default_fields, "proof.png", image_bytes, "image/png", 404),
            (owner_token, default_fields, "proof.png", b"invalid image", "image/png", 422),
            (owner_token, default_fields, "proof.png", image_bytes, "image/jpeg", 422),
            (owner_token, default_fields, "proof.png", b"\0" * (routes._MAX_PHOTO_SIZE_BYTES + 1), "image/png", 422),
            (owner_token, dict(default_fields, phase="PICKUP"), "proof.png", image_bytes, "image/png", 409),
            (owner_token, dict(default_fields, latitude="91.0"), "proof.png", image_bytes, "image/png", 409),
        ):
            reply = client.post(path, files={"file": (filename, raw, content_type)}, data=fields,
                                headers=headers(token, "photo-invalid-input"))
            assert reply.status_code == expected, reply.text
            assert snapshot() == before
        attempt = headers(owner_token, "photo-valid-input")
        upload = client.post(path, files={"file": ("proof.png", image_bytes, "image/png")},
                             data=default_fields, headers=attempt)
        assert upload.status_code == 201, upload.text
        photo = upload.json()
        after = snapshot()
        assert after[0] - before[0] == {photo["id"]} and before[0] <= after[0]
        assert len(after[1] - before[1]) == 1 and before[1] <= after[1]
        assert after[2] == before[2] and len(after[3] - before[3]) == 1
        repeated = client.post(path, files={"file": ("proof.png", image_bytes, "image/png")},
                               data=default_fields, headers=attempt)
        assert repeated.status_code == 201 and repeated.json()["id"] == photo["id"]
        assert snapshot() == after
        content = client.get(photo["url"], headers=attempt)
        assert content.status_code == 200 and content.content == image_bytes
        assert client.get(photo["url"], headers=headers(other_token, "photo-not-mine")).status_code == 404
        assert snapshot() == after


def test_driver_auth_ownership_race_workflow_and_otp_earnings():
    suffix = uuid4().hex[:12]
    road_fixture = SimulatedDemoRoadDistanceProvider(Decimal("1"))
    db = SessionLocal()
    user_ids, order_ids, seller_order_ids, delivery_ids = [], [], [], []
    try:
        customer = User(full_name="Driver Test Customer", email=f"driver-customer-{suffix}@example.com", password_hash="test", role="CUSTOMER")
        seller_user = User(full_name="Driver Test Seller", email=f"driver-seller-{suffix}@example.com", password_hash="test", role="SELLER")
        driver_users = [
            User(full_name=f"Driver {i} {suffix}", email=f"driver-{i}-{suffix}@example.com", password_hash="test", role="DRIVER")
            for i in (1, 2, 3)
        ]
        admin = User(full_name="Driver Test Admin", email=f"driver-admin-{suffix}@example.com", password_hash="test", role="ADMIN")
        db.add_all([customer, seller_user, *driver_users, admin]); db.flush()
        user_ids = [row.id for row in [customer, seller_user, *driver_users, admin]]
        seller = Seller(user_id=seller_user.id, business_name=f"Driver Test Shop {suffix}")
        db.add(seller); db.flush()
        shop = Shop(seller_id=seller.id, name=f"Driver Test Shop {suffix}", address="10 Shop Road", delivery_fee=50000,
                    driver_earning_rate=Decimal("0.8"), status="ACTIVE", latitude=Decimal("10.0000000"), longitude=Decimal("106.0000000"))
        db.add(shop); db.flush()
        drivers = [DriverProfile(user_id=row.id, full_name=row.full_name, phone=f"090{suffix[:7]}{i}", status="AVAILABLE",
                                 current_lat=Decimal("10.0000000"), current_lng=Decimal("106.0300000") if i == 1 else Decimal("106.0100000") if i == 2 else Decimal("106.0200000"))
                   for i, row in enumerate(driver_users, start=1)]
        db.add_all(drivers); db.flush()
        driver_tokens = [create_token(row) for row in driver_users]
        customer_token, seller_token, admin_token = create_token(customer), create_token(seller_user), create_token(admin)

        def make_job(index, profile, state, fee=Decimal("50000"), expired=False, attempts=0):
            order = Order(customer_id=customer.id, total_amount=Decimal("100000"), subtotal=Decimal("50000"),
                          delivery_fee=fee, shipping_address="20 Customer Road", recipient_name="Test Recipient",
                          recipient_phone="0912345678", requested_delivery_date=date.today() + timedelta(days=2),
                          requested_time_slot="10:00-11:00", status="CONFIRMED", delivery_type="STANDARD",
                          confirmed_at=datetime.now(timezone.utc).replace(tzinfo=None))
            db.add(order); db.flush(); order_ids.append(order.id)
            seller_order = SellerOrder(order_id=order.id, seller_id=seller.id, shop_id=shop.id,
                                       subtotal=50000, commission_amount=2500, seller_payout=47500, status="READY")
            db.add(seller_order); db.flush(); seller_order_ids.append(seller_order.id)
            delivery = Delivery(seller_order_id=seller_order.id, shop_id=shop.id, recipient_name="Test Recipient",
                                recipient_phone="0912345678", address="20 Customer Road",
                                delivery_date=order.requested_delivery_date, time_slot=order.requested_time_slot,
                                delivery_fee=fee, delivery_type="STANDARD", status="DRIVER_ASSIGNED",
                                recipient_latitude=Decimal("10.02") if index == 0 else Decimal("10.0"),
                                recipient_longitude=Decimal("106.01") if index == 0 else Decimal("106.03"))
            db.add(delivery); db.flush(); delivery_ids.append(delivery.id)
            job = DeliveryJob(delivery_id=delivery.id, driver_id=profile.id, status=state,
                              assigned_at=datetime.now(timezone.utc).replace(tzinfo=None), accepted_at=datetime.now(timezone.utc).replace(tzinfo=None) if state != "DRIVER_ASSIGNED" else None,
                              picked_up_at=datetime.now(timezone.utc).replace(tzinfo=None) if state in {"ARRIVED_AT_CUSTOMER", "DELIVERED"} else None,
                              otp_attempts=attempts)
            db.add(job); db.flush()
            db.add(DeliveryEvent(delivery_id=delivery.id, delivery_job_id=job.id, event_type="CREATED",
                                 from_status=None, to_status="CREATED", metadata_json={}))
            if not expired:
                _set_delivery_otp(job)
            else:
                job.otp_hash = "0" * 64
                job.otp_expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
            job.otp_attempts = attempts
            return job.id

        race_job_id = make_job(0, drivers[0], "CREATED")
        race_job = db.get(DeliveryJob, race_job_id)
        race_job.driver_id = None
        begin_driver_search(db, race_job, seller_user.id, road_fixture)
        assert race_job.status == "DRIVER_ASSIGNED" and race_job.driver_id == drivers[1].id
        assert reject_job(db, race_job, drivers[1], driver_users[1].id, road_fixture).id == drivers[2].id
        race_job.assigned_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=3)
        db.commit()
        assert _api("GET", "/api/v1/drivers/jobs", driver_tokens[0])[0] == 200
        # Expiry processing is an explicit worker/service action; reading the
        # jobs endpoint is not the trigger for this state transition.
        reassign_timed_out_jobs(db, road_fixture)
        db.commit()
        db.refresh(race_job)
        assert race_job.driver_id == drivers[0].id
        no_candidate_job_id = make_job(4, drivers[0], "CREATED")
        no_candidate_job = db.get(DeliveryJob, no_candidate_job_id)
        no_candidate_job.driver_id = None
        for profile in drivers:
            profile.status = "SUSPENDED"
        db.flush()
        assert begin_driver_search(db, no_candidate_job, seller_user.id) is None
        assert no_candidate_job.status == "SEARCHING_DRIVER"
        drivers[0].status = "BUSY"
        drivers[1].status = "AVAILABLE"
        drivers[2].status = "AVAILABLE"
        drivers[1].status = "BUSY"
        good_job_id = make_job(1, drivers[0], "ARRIVED_AT_CUSTOMER")
        expired_job_id = make_job(2, drivers[1], "ARRIVED_AT_CUSTOMER", expired=True)
        locked_job_id = make_job(3, drivers[1], "ARRIVED_AT_CUSTOMER", attempts=5)
        good_code = customer_otp(db.get(DeliveryJob, good_job_id))
        customer_order_id = order_ids[2]
        # Completion requires a geolocated destination. Exercise historical
        # deliveries without a pin on a separate synthetic order instead.
        missing_job_id = make_job(5, drivers[2], "CREATED")
        missing_delivery = db.get(DeliveryJob, missing_job_id).delivery
        missing_delivery.recipient_latitude = None
        missing_delivery.recipient_longitude = None
        missing_order_id = order_ids[-1]
        assert missing_order_id != customer_order_id
        db.commit()

        # Role checks and ownership visibility boundaries.
        assert _api("GET", "/api/v1/drivers/me", customer_token)[0] == 403
        assert _api("GET", "/api/v1/drivers/me", seller_token)[0] == 403
        assert _api("GET", f"/api/v1/drivers/jobs/{race_job_id}", driver_tokens[1])[0] == 404
        assert _api("GET", "/api/v1/admin/drivers", admin_token)[0] == 200
        assert _api("GET", "/api/v1/admin/delivery-jobs", admin_token)[0] == 200
        assert _api("GET", "/api/v1/admin/drivers", customer_token)[0] == 403
        shop_update = _api("PUT", "/api/v1/seller/shop", seller_token,
                           {"name": shop.name, "latitude": 10, "longitude": 106})
        assert shop_update[0] == 200 and float(shop_update[1]["latitude"]) == 10
        assert _api("PUT", "/api/v1/seller/shop", seller_token,
                    {"name": shop.name, "latitude": 91, "longitude": 106})[0] == 422
        saved_address = _api("POST", "/api/v1/customer/addresses", customer_token, {
            "recipient_name": "Test Recipient", "recipient_phone": "0912345678",
            "address": "20 Customer Road", "city": "Hanoi", "district": "Ba Dinh",
            "latitude": 21.03, "longitude": 105.83,
        })
        assert saved_address[0] == 201 and float(saved_address[1]["latitude"]) == 21.03

        # Two authenticated drivers race to accept one job. Assignment ownership
        # plus the job row lock permits only its assigned driver to succeed.
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda token: _api("POST", f"/api/v1/drivers/jobs/{race_job_id}/accept", token), driver_tokens))
        assert sum(status == 200 for status, _ in results) == 1
        assert sorted(status for status, _ in results) == [200, 404, 404]
        assert _api("POST", "/api/v1/drivers/location", driver_tokens[0], {"latitude": 10, "longitude": 106.03})[0] == 200
        assert _api("POST", "/api/v1/drivers/location", driver_tokens[0], {"latitude": 91, "longitude": 0})[0] == 422
        assert _api("POST", "/api/v1/drivers/location", customer_token, {"latitude": 10, "longitude": 106})[0] == 403
        location = db.scalar(select(DriverLocation).where(DriverLocation.driver_id == drivers[0].id).order_by(DriverLocation.id.desc()))
        assert location is not None and float(location.latitude) == 10 and float(location.longitude) == 106.03
        tracked_order = _api("GET", f"/api/v1/orders/{order_ids[0]}", customer_token)
        assert tracked_order[0] == 200
        driver_detail = _api("GET", f"/api/v1/drivers/jobs/{good_job_id}", driver_tokens[0])
        assert driver_detail[0] == 200
        assert "distance_km" in driver_detail[1]["delivery"]
        assert "eta_min" in driver_detail[1]["delivery"]
        assert _websocket_handshake(f"/orders/{customer_order_id}/delivery/stream", customer_token) == 101
        assert _websocket_handshake(f"/orders/{customer_order_id}/delivery/stream", seller_token) == 101
        assert _websocket_handshake(f"/orders/{customer_order_id}/delivery/stream", driver_tokens[0]) == 101
        assert _websocket_handshake(f"/orders/{customer_order_id}/delivery/stream", admin_token) == 101
        assert _websocket_handshake(f"/orders/{customer_order_id}/delivery/stream", driver_tokens[1]) == 403
        assert _websocket_handshake(f"/orders/{customer_order_id}/delivery/stream", "invalid-token") == 403
        ws_base = os.getenv("TEST_API_URL", "http://127.0.0.1:8000").replace("http://", "ws://").replace("https://", "wss://")
        with websocket_connect(f"{ws_base}/api/v1/orders/{customer_order_id}/delivery/stream",
                              subprotocols=["flowerai", customer_token], open_timeout=10) as stream:
            assert stream.subprotocol == "flowerai"
            assert _api("POST", "/api/v1/drivers/location", driver_tokens[0],
                        {"latitude": 10.0001, "longitude": 106.0301})[0] == 200
            notification = json.loads(stream.recv(timeout=10))
            assert notification["type"] == "delivery.location.updated"
            assert notification["order_id"] == customer_order_id
        assert tracked_order[1]["seller_orders"][0]["delivery"]["location_status"] == "AVAILABLE"
        with_destination = _api("GET", f"/api/v1/orders/{customer_order_id}", customer_token)
        assert with_destination[0] == 200
        assert with_destination[1]["seller_orders"][0]["delivery"]["location_status"] == "AVAILABLE"
        without_destination = _api("GET", f"/api/v1/orders/{missing_order_id}", customer_token)
        assert without_destination[0] == 200
        assert without_destination[1]["seller_orders"][0]["delivery"]["location_status"] == "LOCATION_UNAVAILABLE"
        tracked_driver = tracked_order[1]["seller_orders"][0]["delivery"]["job"]["driver"]
        assert float(tracked_driver["current_lat"]) == 10 and float(tracked_driver["current_lng"]) == 106.03
        assert any(event["event_type"] == "DRIVER_LOCATION_UPDATED" for event in tracked_order[1]["seller_orders"][0]["delivery"]["job"]["events"])
        assert _api("GET", f"/api/v1/orders/{order_ids[0]}", seller_token)[0] == 404
        assert _api("POST", f"/api/v1/drivers/jobs/{race_job_id}/arrived-customer", driver_tokens[0])[0] == 409

        # OTP is visible only through the authenticated customer endpoint and
        # is explicitly marked as development-only.
        otp_response = _api("GET", f"/api/v1/orders/{customer_order_id}/delivery-otp", customer_token)
        assert otp_response[0] == 200 and otp_response[1]["development_only"] is True
        code = otp_response[1]["jobs"][0]["otp_code"]
        assert code and len(code) == 6
        assert code == good_code
        assert _api("GET", f"/api/v1/orders/{customer_order_id}/delivery-otp", seller_token)[0] == 403

        # Preserve the legacy helper's OTP checks. The HTTP completion endpoint
        # requires photo evidence and coordinates under the current contract.
        invalid_code = "000000" if good_code != "000000" else "000001"
        for job_id, driver, owner, otp, status in (
            (good_job_id, drivers[0], driver_users[0], invalid_code, 400),
            (expired_job_id, drivers[1], driver_users[1], "123456", 410),
            (locked_job_id, drivers[1], driver_users[1], "123456", 429),
        ):
            with pytest.raises(DriverWorkflowError) as failure:
                complete_job(db, db.get(DeliveryJob, job_id), driver, owner.id, otp)
            assert failure.value.status_code == status
            db.rollback()
        path = f"/api/v1/drivers/jobs/{good_job_id}/complete"
        assert _api("POST", path, driver_tokens[0], {"otp": code})[0] == 409
        completion = {"latitude": 10.0, "longitude": 106.03}
        assert _api("POST", path, driver_tokens[0], completion)[0] == 422
        _exercise_delivery_photo_upload(good_job_id, driver_tokens[0], driver_tokens[1], customer_token)
        job = db.get(DeliveryJob, good_job_id)
        for phase in ("PICKUP", "DELIVERY"):
            for index in range(MIN_DELIVERY_PHOTOS):
                photo = DeliveryPhoto(delivery_job_id=good_job_id, driver_id=drivers[0].id,
                                      file_path=f"fixture-{phase}-{index}.png", content_type="image/png",
                                      original_filename=f"{phase}-{index}.png", file_size_bytes=1)
                db.add(photo)
                db.flush()
                db.add(DeliveryEvent(delivery_id=job.delivery_id, delivery_job_id=good_job_id,
                                     event_type="PHOTO_UPLOADED", to_status=job.status, actor_user_id=driver_users[0].id, metadata_json={"photo_id": photo.id, "phase": phase}))
        db.commit()
        with ThreadPoolExecutor(max_workers=2) as pool:
            completions = list(pool.map(lambda _: _api("POST", path, driver_tokens[0], completion)[0], range(2)))
        assert sorted(completions) == [200, 409]
        assert _api("GET", "/api/v1/drivers/earnings", driver_tokens[0])[0] == 200
        db.expire_all()
        job = db.get(DeliveryJob, good_job_id)
        assert job.status == "DELIVERED"
        assert job.earning.driver_amount == Decimal("40000.00")
        assert job.earning.platform_amount == Decimal("10000.00")
        assert len([event for event in job.events if event.event_type == "DELIVERED_WITH_PHOTO"]) == 1
        assert len([event for event in job.events if event.event_type == "PHOTO_GEOFENCE_COMPLETED"]) == 1
    finally:
        db.rollback()
        if delivery_ids:
            db.execute(delete(Delivery).where(Delivery.id.in_(delivery_ids)))
        if seller_order_ids:
            db.execute(delete(SellerOrder).where(SellerOrder.id.in_(seller_order_ids)))
        if order_ids:
            db.execute(delete(Order).where(Order.id.in_(order_ids)))
        if 'shop' in locals():
            db.execute(delete(Shop).where(Shop.id == shop.id))
        if 'seller' in locals():
            db.execute(delete(Seller).where(Seller.id == seller.id))
        if user_ids:
            db.execute(delete(User).where(User.id.in_(user_ids)))
        db.commit()
        db.close()

