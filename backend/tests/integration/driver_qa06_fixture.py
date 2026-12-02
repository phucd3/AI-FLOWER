"""Driver concurrency and proof checks on Commercial TEST fixtures only."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from threading import Barrier
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from PIL import Image
from sqlalchemy import func, select, text
from starlette.datastructures import Headers

from app.api import routes
from app.commercial_runtime import verify_provenance
from app.database import SessionLocal, engine
from app.models import (
    Delivery, DeliveryEvent, DeliveryJob, DeliveryPhoto, DriverEarning, DriverProfile, Order, Payment,
    SellerOrder, Shop, User,
)
from app.schemas import DriverLocationIn, DriverStatusIn, FailedDeliveryAttemptIn
from app.services.driver_service import _set_delivery_otp, customer_otp, reassign_timed_out_jobs


def jpeg():
    io = BytesIO()
    Image.new("RGB", (2, 2), "red").save(io, "JPEG")
    return io.getvalue()


def upload(db, job_id, user, phase, key):
    file = UploadFile(BytesIO(jpeg()), filename="fixture.jpg", headers=Headers({"content-type": "image/jpeg"}))
    gps = {"latitude": 10.77, "longitude": 106.70} if phase == "DELIVERY" else {}
    return asyncio.run(routes.driver_upload_photo(job_id, file, phase=phase, request_key=key, user=user, db=db, **gps))


def new_job(db, driver_id, status):
    shop = db.scalar(select(Shop).order_by(Shop.id).limit(1))
    customer = db.scalar(select(User).where(User.role == "CUSTOMER").order_by(User.id).limit(1))
    day = routes._business_today()
    order = Order(customer_id=customer.id, total_amount=230000, shipping_address="Fixture destination",
                  recipient_name="Fixture Customer", recipient_phone="0900000001",
                  requested_delivery_date=day, status="DELIVERING", payment_status="PENDING")
    parcel = SellerOrder(order=order, seller_id=shop.seller_id, shop=shop, subtotal=200000, status="DELIVERING")
    delivery = Delivery(seller_order=parcel, shop=shop, recipient_name=order.recipient_name,
                        recipient_phone=order.recipient_phone, address=order.shipping_address,
                        delivery_date=day, time_slot="10:00-11:00", delivery_type="STANDARD", delivery_fee=30000,
                        recipient_latitude=Decimal("10.77"), recipient_longitude=Decimal("106.70"), status="DELIVERING")
    job = DeliveryJob(delivery=delivery, driver_id=driver_id, status=status, assigned_at=routes._legacy_utc_now())
    db.add(job)
    db.flush()
    db.add(Payment(order_id=order.id, method="COD", amount=230000, status="PENDING"))
    db.flush()
    return job


def proof_ready(db, id_, driver_id):
    user = db.get(User, driver_id)
    for phase in ("PICKUP", "DELIVERY"):
        for _ in range(2):
            upload(db, id_, user, phase, uuid4().hex)
        job = db.get(DeliveryJob, id_)
        if phase == "PICKUP":
            job.status = "ARRIVED_AT_CUSTOMER"
            job.picked_up_at = routes._legacy_utc_now()
            _set_delivery_otp(job, timedelta(minutes=15))
            db.commit()


def run():
    if not routes.settings.commercial_live or routes.settings.commercial_data_mode != "TEST":
        raise RuntimeError("Driver concurrency requires Commercial TEST")
    verify_provenance(engine, "TEST")

    with SessionLocal.begin() as db:
        driver_user = User(email="qa06-driver-race@example.org", full_name="Driver QA-06",
                           role="DRIVER", status="ACTIVE", password_hash="fixture-only")
        second_user = User(email="qa06-driver-other@example.org", full_name="Driver khác QA-06",
                           role="DRIVER", status="ACTIVE", password_hash="fixture-only")
        db.add_all([driver_user, second_user])
        db.flush()
        uid, other_uid = driver_user.id, second_user.id
        driver = DriverProfile(user_id=uid, full_name=driver_user.full_name, phone="0900112201", status="AVAILABLE")
        other = DriverProfile(user_id=other_uid, full_name=second_user.full_name, phone="0900112202", status="OFFLINE")
        db.add_all([driver, other])
        db.flush()
        did = driver.id

    # Keep a preloaded object while a second connection commits OFFLINE.
    with SessionLocal() as stale, SessionLocal() as writer:
        cached = stale.get(DriverProfile, did)
        assert cached.status == "AVAILABLE"
        routes.driver_update_status(DriverStatusIn(status="OFFLINE"), writer.get(User, uid), writer)
        try:
            routes.driver_update_location(DriverLocationIn(latitude="10.77", longitude="106.70"), stale.get(User, uid), stale)
        except HTTPException as error:
            assert error.status_code == 409
            stale.rollback()
        else:
            raise AssertionError("Stale AVAILABLE profile accepted a location")
        assert cached.status == "OFFLINE" and cached.location_updated_at is None
        writer.get(DriverProfile, did).status = "SUSPENDED"
        writer.commit()
        try:
            routes.driver_update_status(DriverStatusIn(status="AVAILABLE"), stale.get(User, uid), stale)
        except HTTPException as error:
            assert error.status_code == 403
            stale.rollback()
        else:
            raise AssertionError("A suspended driver became available")
        writer.get(DriverProfile, did).status = "BUSY"
        writer.commit()

    with SessionLocal.begin() as db:
        jobs = [new_job(db, did, "ARRIVED_AT_SHOP") for _ in range(3)]
        job_ids = [job.id for job in jobs]
        order_ids = [job.delivery.seller_order.order_id for job in jobs]

    with SessionLocal() as db:
        for id_ in job_ids:
            proof_ready(db, id_, uid)

    def race(actions):
        barrier = Barrier(len(actions))

        def act(operation):
            with SessionLocal() as db:
                profile = db.get(DriverProfile, did)
                user = db.get(User, uid)
                barrier.wait(timeout=10)
                try:
                    result = operation(db, user)
                    assert profile.id == did
                    return result.get("status") if isinstance(result, dict) else result.status_code
                except HTTPException as error:
                    db.rollback()
                    return error.status_code

        with ThreadPoolExecutor(max_workers=len(actions)) as executor:
            return list(executor.map(act, actions))

    def complete(id_):
        def attempt(db, user):
            code = customer_otp(db.get(DeliveryJob, id_))
            return routes.driver_complete_job(id_, {"latitude": 10.77, "longitude": 106.70, "otp": code}, user, db)
        return attempt

    with SessionLocal() as db:
        first_job = db.get(DeliveryJob, job_ids[0])
        user = db.get(User, uid)
        otp = customer_otp(first_job)
        for coordinates, code, expected in (
            ({"latitude": 10.79, "longitude": 106.70}, otp, 409),
            ({"latitude": 10.77, "longitude": 106.70}, str((int(otp) + 1) % 1000000).zfill(6), 400),
        ):
            try:
                routes.driver_complete_job(first_job.id, {**coordinates, "otp": code}, user, db)
            except HTTPException as error:
                assert error.status_code == expected
                db.rollback()
            else:
                raise AssertionError("Completion accepted invalid GPS or OTP")
        assert first_job.otp_attempts == 1
        first_job.otp_expires_at = routes._legacy_utc_now() - timedelta(seconds=1)
        db.commit()
        try:
            routes.driver_complete_job(first_job.id, {"latitude": 10.77, "longitude": 106.70, "otp": otp}, user, db)
        except HTTPException as error:
            assert error.status_code == 410
            db.rollback()
        else:
            raise AssertionError("Expired OTP was accepted")
        _set_delivery_otp(first_job, timedelta(minutes=15))
        db.commit()
    assert race([complete(job_ids[0]), complete(job_ids[1])]) == ["DELIVERED", "DELIVERED"]
    with SessionLocal() as db:
        driver = db.get(DriverProfile, did)
        earnings = db.scalars(select(DriverEarning).where(DriverEarning.delivery_job_id.in_(job_ids))).all()
        assert len(earnings) == driver.total_deliveries == 2
        assert driver.total_earnings == sum((row.driver_amount for row in earnings), Decimal(0))
        assert db.scalars(select(Payment.status).where(Payment.order_id.in_(order_ids))).all() == ["PENDING"] * 3
        if db.scalar(text("SELECT to_regclass('public.driver_wallet_credits') IS NOT NULL")):
            assert db.scalar(text("SELECT count(*) FROM driver_wallet_credits WHERE driver_id=:driver"), {"driver": did}) == 0
        assert driver.status == "BUSY"

        last = job_ids[2]
        user = db.get(User, uid)
        outsider = db.get(User, other_uid)
        key = uuid4().hex
        first = upload(db, last, user, "FAILED_CALL", key)
        replay = upload(db, last, user, "FAILED_CALL", key)
        assert first["id"] == replay["id"] and replay["total_photos"] == 1
        for _ in range(4):
            upload(db, last, user, "FAILED_CALL", uuid4().hex)
        for action, status in (
            (lambda: upload(db, last, user, "FAILED_CALL", uuid4().hex), 409),
            (lambda: routes.driver_job_detail(last, outsider, db), 404),
            (lambda: routes.delivery_photo_content(first["id"], outsider, db), 404),
        ):
            try:
                action()
            except HTTPException as error:
                assert error.status_code == status
                db.rollback()
            else:
                raise AssertionError("Driver proof permission or limit was bypassed")
        assert db.scalar(select(func.count(DeliveryPhoto.id)).where(DeliveryPhoto.delivery_job_id == last)) == 9

    incident = FailedDeliveryAttemptIn(reason_code="RECIPIENT_UNAVAILABLE", contact_outcome="NO_ANSWER")
    outcome = race([complete(last), lambda db, user: routes.driver_report_failed_attempt(last, incident, user, db)])
    assert set(outcome) in ({409, "RETURN_PENDING"}, {"DELIVERED", 409})
    with SessionLocal() as db:
        count = db.scalar(select(func.count(DriverEarning.id)).where(DriverEarning.delivery_job_id == last))
        assert count == int(outcome[0] == "DELIVERED")
        if outcome[1] == "RETURN_PENDING":
            user = db.get(User, uid)
            upload(db, last, user, "RETURN_TO_SHOP", uuid4().hex)
            assert routes.driver_complete_failed_return(last, user, db)["status"] == "FAILED"
        payload = routes.driver_job_detail(last, db.get(User, uid), db)
        assert all(payload["delivery"][key] is None for key in ("recipient_name", "recipient_phone", "address", "latitude", "longitude"))
        assert payload["cod"]["total"] == "230000.00"
        assert db.get(DriverProfile, did).status == "AVAILABLE"
    with SessionLocal.begin() as db:
        job = new_job(db, did, "ARRIVED_AT_SHOP")
        proof_race_id = job.id
        db.get(DriverProfile, did).status = "BUSY"
    with SessionLocal() as db:
        proof_ready(db, proof_race_id, uid)
        photo_id = next(photo.id for photo in db.get(DeliveryJob, proof_race_id).photos
                        if routes._photo_phase(photo, photo.job) == "DELIVERY")
    result = race([complete(proof_race_id), lambda db, user: routes.driver_delete_photo(proof_race_id, photo_id, user, db)])
    assert result in (["DELIVERED", 409], [422, 204]), result
    with SessionLocal.begin() as db:
        assert bool(db.get(DeliveryPhoto, photo_id)) == (result[0] == "DELIVERED")
        job = new_job(db, did, "DRIVER_ASSIGNED")
        job.assigned_at = routes._legacy_utc_now() - timedelta(minutes=3)
        job.rejected_driver_ids = db.scalars(select(DriverProfile.id).where(DriverProfile.id != did)).all()
        timed_id = job.id

    def timeout(db, user):
        cached = db.get(DeliveryJob, timed_id)
        reassign_timed_out_jobs(db)
        db.commit()
        return {"status": cached.status}

    result = race([lambda db, user: routes.driver_accept_job(timed_id, user, db), timeout])
    # SKIP LOCKED may let the worker finish its read before the accepting
    # transaction commits. Check the winning state and events after both finish.
    with SessionLocal() as db:
        job = db.get(DeliveryJob, timed_id)
        transitions = db.scalars(select(DeliveryEvent.event_type).where(
            DeliveryEvent.delivery_job_id == timed_id,
            DeliveryEvent.event_type.in_(("DRIVER_ACCEPTED", "DRIVER_TO_SHOP", "ASSIGNMENT_TIMEOUT")),
        ).order_by(DeliveryEvent.id)).all()
        if result[0] == "DRIVER_TO_SHOP":
            assert result[1] in ("DRIVER_ASSIGNED", "DRIVER_TO_SHOP"), result
            assert (job.status, job.driver_id) == ("DRIVER_TO_SHOP", did)
            assert job.accepted_at is not None
            assert transitions == ["DRIVER_ACCEPTED", "DRIVER_TO_SHOP"]
        else:
            assert result == [404, "SEARCHING_DRIVER"], result
            assert (job.status, job.driver_id, job.accepted_at) == ("SEARCHING_DRIVER", None, None)
            assert transitions == ["ASSIGNMENT_TIMEOUT"]
    print("PASS QA-06 PostgreSQL locked GPS and assignment, completion/return/delete races, OTP, COD and photo replay")
