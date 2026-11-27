"""PostgreSQL-only race test for two assignments contending for one driver slot."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text

from app.database import SessionLocal, engine
from app.models import (Delivery, DeliveryEvent, DeliveryJob, DriverProfile, Order,
                        Seller, SellerOrder, Shop, User)
from app.services.driver_service import ACTIVE_JOB_STATUSES, _assign_locked_driver


def _postgres_available():
    try:
        with engine.connect() as connection:
            return connection.dialect.name == "postgresql" and connection.execute(text("SELECT 1")).scalar_one() == 1
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _postgres_available(), reason="isolated PostgreSQL target is unavailable")


class RouteProvider:
    def route_distance_km(self, *_coordinates):
        return Decimal("1")


def test_simultaneous_standard_assignments_never_exceed_three_parcels():
    suffix = uuid4().hex[:12]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    setup = SessionLocal()
    owner = User(full_name="Dispatch seller", email=f"dispatch-seller-{suffix}@example.test", password_hash="test", role="SELLER")
    customer = User(full_name="Dispatch customer", email=f"dispatch-customer-{suffix}@example.test", password_hash="test", role="CUSTOMER")
    driver_user = User(full_name="Dispatch driver", email=f"dispatch-driver-{suffix}@example.test", password_hash="test", role="DRIVER")
    setup.add_all([owner, customer, driver_user]); setup.flush()
    seller = Seller(user_id=owner.id, business_name=f"Dispatch {suffix}")
    setup.add(seller); setup.flush()
    shop = Shop(seller_id=seller.id, name=f"Dispatch shop {suffix}", latitude=Decimal("10"), longitude=Decimal("106"))
    driver = DriverProfile(user_id=driver_user.id, full_name="Dispatch driver", phone=f"d-{suffix}", status="BUSY",
                           current_lat=Decimal("10"), current_lng=Decimal("106"))
    setup.add_all([shop, driver]); setup.flush()
    order_ids, delivery_ids, job_ids = [], [], []
    candidate_ids = []
    for index in range(4):
        order = Order(customer_id=customer.id, total_amount=100, subtotal=100, delivery_fee=6, delivery_type="STANDARD",
                      shipping_address="Synthetic address", recipient_name="Synthetic", recipient_phone="000",
                      requested_delivery_date=date.today(), requested_time_slot="10:00-11:00", status="CONFIRMED", confirmed_at=now)
        setup.add(order); setup.flush(); order_ids.append(order.id)
        seller_order = SellerOrder(order_id=order.id, seller_id=seller.id, shop_id=shop.id, subtotal=100,
                                   commission_amount=0, seller_payout=100, status="READY")
        setup.add(seller_order); setup.flush()
        delivery = Delivery(seller_order_id=seller_order.id, shop_id=shop.id, recipient_name="Synthetic", recipient_phone="000",
                            address="Synthetic address", delivery_date=date.today(), time_slot="10:00-11:00",
                            delivery_fee=6, delivery_type="STANDARD", recipient_latitude=Decimal("10.01"),
                            recipient_longitude=Decimal("106.01"), sla_started_at=now,
                            sla_deadline_at=now + timedelta(minutes=120), status="WAITING_FOR_DRIVER")
        setup.add(delivery); setup.flush(); delivery_ids.append(delivery.id)
        status = "DRIVER_ASSIGNED" if index < 2 else "SEARCHING_DRIVER"
        job = DeliveryJob(delivery_id=delivery.id, driver_id=driver.id if index < 2 else None, status=status)
        setup.add(job); setup.flush(); job_ids.append(job.id)
        if index >= 2:
            candidate_ids.append(job.id)
    driver_id, seller_id, shop_id = driver.id, seller.id, shop.id
    user_emails = [owner.email, customer.email, driver_user.email]
    setup.commit(); setup.close()

    barrier = Barrier(2)

    def attempt(job_id):
        session = SessionLocal()
        try:
            job = session.scalar(select(DeliveryJob).where(DeliveryJob.id == job_id).with_for_update())
            barrier.wait(timeout=10)
            locked_driver = session.scalar(select(DriverProfile).where(DriverProfile.id == driver_id).with_for_update(skip_locked=True))
            result = bool(locked_driver and _assign_locked_driver(session, job, locked_driver, None, RouteProvider()))
            session.commit()
            return result
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, candidate_ids))
        assert results.count(True) == 1
        verify = SessionLocal()
        try:
            assigned = verify.scalar(select(func.count(DeliveryJob.id)).where(
                DeliveryJob.driver_id == driver_id, DeliveryJob.status.in_(ACTIVE_JOB_STATUSES)))
            assert assigned == 3
        finally:
            verify.close()
    finally:
        cleanup = SessionLocal()
        try:
            with cleanup.begin():
                cleanup.execute(delete(DeliveryEvent).where(DeliveryEvent.delivery_job_id.in_(job_ids)))
                cleanup.execute(delete(DeliveryJob).where(DeliveryJob.id.in_(job_ids)))
                cleanup.execute(delete(Delivery).where(Delivery.id.in_(delivery_ids)))
                cleanup.execute(delete(SellerOrder).where(SellerOrder.order_id.in_(order_ids)))
                cleanup.execute(delete(Order).where(Order.id.in_(order_ids)))
                cleanup.execute(delete(Shop).where(Shop.id == shop_id))
                cleanup.execute(delete(Seller).where(Seller.id == seller_id))
                cleanup.execute(delete(User).where(User.email.in_(user_emails)))
        finally:
            cleanup.close()
