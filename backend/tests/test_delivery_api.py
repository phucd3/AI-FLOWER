"""Tests for Delivery API endpoints:
- GET /seller/shop/delivery-zones
- POST /seller/shop/delivery-zones
- PUT /seller/shop/delivery-zones/{zone_id}
- DELETE /seller/shop/delivery-zones/{zone_id}
- GET /shops/{shop_id}/delivery-zones
- GET /orders/{order_id}/delivery
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import routes
from app.database import Base
from app.models import (
    Delivery,
    DeliveryEvent,
    DeliveryJob,
    DeliveryPhoto,
    DeliverySlot,
    DeliveryZone,
    DriverProfile,
    Order,
    OrderItem,
    Payment,
    Seller,
    SellerOrder,
    Shop,
    ShopDeliveryClosure,
    User,
    Wallet,
    WalletTransaction,
)
from app.schemas import AdminAssignDriverIn, AdminCODCollectionReviewIn, AdminFailedReturnRefundIn, AdminJobStatusIn, DeliveryZoneIn, DeliveryZoneUpdateIn, DriverMiniOut, FailedDeliveryAttemptIn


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
        Seller.__table__,
        Shop.__table__,
        ShopDeliveryClosure.__table__,
        DeliverySlot.__table__,
        DeliveryZone.__table__,
        Order.__table__,
        OrderItem.__table__,
        SellerOrder.__table__,
        Delivery.__table__,
        DeliveryPhoto.__table__,
        DriverProfile.__table__,
        Payment.__table__,
        Wallet.__table__,
        WalletTransaction.__table__,
    ]
    Base.metadata.create_all(engine, tables=needed_tables)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        cust = User(id=1, email="cust@example.com", password_hash="pw", full_name="Alice", role="CUSTOMER")
        seller_user = User(id=2, email="seller@example.com", password_hash="pw", full_name="Bob", role="SELLER")
        admin_user = User(id=99, email="admin@example.com", password_hash="pw", full_name="Root Admin", role="ADMIN")
        seller = Seller(id=1, user_id=2, business_name="Bob Floral")
        shop = Shop(id=1, seller_id=1, name="Bob Flower Shop", city="HCM")
        driver_user = User(id=88, email="driver@example.com", password_hash="pw", full_name="David Driver", role="DRIVER")
        driver = DriverProfile(id=1, user_id=88, full_name="David Driver", phone="0911223344", vehicle_type="MOTORBIKE", vehicle_number="59A-12345", status="AVAILABLE")
        session.add_all([cust, seller_user, admin_user, seller, shop, driver_user, driver])
        session.commit()
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine, tables=needed_tables)


class TestDeliveryApi:
    def test_slots_use_vietnam_cutoff_and_daily_express_capacity(self, memory_db, monkeypatch):
        moment = datetime(2026, 12, 28, 9, 30, tzinfo=timezone.utc)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz) if tz is not None else moment.replace(tzinfo=None)

        monkeypatch.setattr(routes, 'datetime', Clock)
        monkeypatch.setattr(routes.settings, 'delivery_calendar_enabled', True)
        monkeypatch.setattr(routes.settings, 'delivery_preparation_minutes', 30)
        day = date(2026, 12, 28)
        monkeypatch.setattr(routes, '_business_today', lambda: day)
        shop = memory_db.get(Shop, 1)
        shop.opening_time, shop.closing_time = "08:00", "21:00"
        shop.hourly_delivery_capacity, shop.express_capacity = 5, 2
        shop.scheduled_enabled = shop.express_enabled = True
        memory_db.add(Delivery(seller_order_id=1, shop_id=shop.id, delivery_type="EXPRESS", delivery_date=day,
                               recipient_name="Fixture", recipient_phone="000", address="Fixture",
                               time_slot="16:00-17:00", status="SCHEDULED"))
        memory_db.flush()

        shop_map = {shop.id: shop}
        express = routes._commercial_slots(memory_db, day, "EXPRESS", [], shop_map, True)
        assert express["timezone"] == "Asia/Ho_Chi_Minh"
        assert express["server_time"] == moment
        by_slot = {info["slot"]: info for info in express["slots"]}
        assert by_slot["17:00-18:00"]["available"] is False
        assert by_slot["17:00-18:00"]["order_cutoff_utc"] == moment
        assert by_slot["18:00-19:00"]["remaining_capacity"] == 1
        standard = routes._commercial_slots(memory_db, day, "STANDARD", [], shop_map, True)
        assert next(info for info in standard["slots"] if info["slot"] == "18:00-19:00")["remaining_capacity"] == 5

        tomorrow = day + timedelta(days=1)
        memory_db.add(ShopDeliveryClosure(shop_id=shop.id, date=day))
        memory_db.flush()
        closed = routes._commercial_slots(memory_db, day, "EXPRESS", [], shop_map, True)
        assert closed["next_available"]["delivery_date"] == tomorrow
        with pytest.raises(HTTPException) as past:
            routes.delivery_slots(day - timedelta(days=1), user=memory_db.get(User, 1), db=memory_db)
        assert past.value.status_code == 400
        with pytest.raises(HTTPException) as denied:
            routes.delivery_slots(day, user=memory_db.get(User, 2), db=memory_db)
        assert denied.value.status_code == 403

    def test_checkout_preview_default_slots_do_not_write_or_reopen_closed_slots(self, memory_db):
        shop = memory_db.get(Shop, 1)
        shop.opening_time, shop.closing_time = "08:00", "21:00"
        slot = "17:00-18:00"
        day = date.today() + timedelta(days=1)

        assert memory_db.query(DeliverySlot).count() == 0
        assert routes._shop_slot_state(shop, day, slot, memory_db)[3] == "slot_not_configured"
        assert routes._shop_slot_state(
            shop, day, slot, memory_db, allow_bootstrap_defaults=True
        )[0] is True
        assert memory_db.query(DeliverySlot).count() == 0

        memory_db.add(DeliverySlot(shop_id=shop.id, time_slot=slot, is_active=False))
        memory_db.flush()
        assert routes._shop_slot_state(
            shop, day, slot, memory_db, allow_bootstrap_defaults=True
        )[0] is False

    def test_admin_standard_assignment_replans_route_and_keeps_confirmation_clock(self, memory_db, monkeypatch):
        class Provider:
            def route_distance_km(self, *_coordinates):
                return Decimal("1")

        from app.services import driver_service

        now = datetime(2026, 11, 21, 8, 0)
        monkeypatch.setattr(driver_service, "_utcnow", lambda: now)
        admin = memory_db.get(User, 99)
        shop = memory_db.get(Shop, 1)
        shop.latitude, shop.longitude = Decimal("10"), Decimal("106")
        driver = memory_db.get(DriverProfile, 1)
        driver.current_lat, driver.current_lng = Decimal("10"), Decimal("106")
        jobs = []
        for order_id in (82, 83):
            order = Order(id=order_id, customer_id=1, total_amount=Decimal("106"), subtotal=Decimal("100"),
                          delivery_fee=Decimal("6"), delivery_type="STANDARD", confirmed_at=now,
                          shipping_address="Standard St", recipient_name="Alice", recipient_phone="0901",
                          requested_delivery_date=date.today(), requested_time_slot="10:00-11:00", status="CONFIRMED")
            seller_order = SellerOrder(id=order_id, order_id=order_id, seller_id=1, shop_id=1,
                                       subtotal=Decimal("100"), status="READY")
            delivery = Delivery(id=order_id, seller_order_id=order_id, shop_id=1, delivery_type="STANDARD",
                                recipient_name="Alice", recipient_phone="0901", address="Standard St",
                                recipient_latitude=Decimal("10.01"), recipient_longitude=Decimal("106.01"),
                                delivery_date=date.today(), time_slot="10:00-11:00", delivery_fee=Decimal("6"),
                                status="WAITING_FOR_DRIVER")
            job = DeliveryJob(id=order_id, delivery_id=order_id, status="CREATED")
            memory_db.add_all([order, seller_order, delivery, job])
            jobs.append(job)
        memory_db.commit()
        monkeypatch.setattr(routes, "_road_distance_provider", lambda: Provider())

        first = routes.admin_assign_driver(82, AdminAssignDriverIn(driver_id=1), user=admin, db=memory_db)
        second = routes.admin_assign_driver(83, AdminAssignDriverIn(driver_id=1), user=admin, db=memory_db)

        assert first["delivery"]["sla_started_at"] == now
        assert first["delivery"]["sla_deadline_at"] == now + timedelta(minutes=120)
        assert second["delivery"]["route_eta_minutes"] > first["delivery"]["route_eta_minutes"]
        assert memory_db.get(Delivery, 82).sla_started_at == now
        assert memory_db.get(Delivery, 82).sla_deadline_at == now + timedelta(minutes=120)
        assert any(event.event_type == "ROUTE_REPLANNED" for event in memory_db.get(DeliveryJob, 82).events)
        assert memory_db.get(DriverProfile, 1).status == "BUSY"

    def test_driver_mini_out_serializes_driver_profile_orm(self, memory_db):
        profile = memory_db.get(DriverProfile, 1)

        out = DriverMiniOut.model_validate(profile)

        assert out.id == profile.id
        assert out.full_name == profile.full_name

    def test_seller_delivery_zone_crud(self, memory_db):
        """Seller can create, list, update, and delete delivery zones."""
        seller_user = memory_db.get(User, 2)

        # 1. Initially empty
        zones = routes.seller_delivery_zones(user=seller_user, db=memory_db)
        assert len(zones) == 0

        # 2. Create zone "District 1" (radius 5km, modifier 1.0)
        payload_create = DeliveryZoneIn(
            zone_name="District 1",
            radius_km=Decimal("5.0"),
            pricing_modifier=Decimal("1.00"),
            is_active=True,
        )
        created = routes.create_seller_delivery_zone(payload=payload_create, user=seller_user, db=memory_db)
        assert created.id is not None
        assert created.zone_name == "District 1"
        assert created.radius_km == Decimal("5.0")
        assert created.pricing_modifier == Decimal("1.00")
        assert created.is_active is True

        # 3. Prevent duplicate zone name
        with pytest.raises(HTTPException) as exc_dup:
            routes.create_seller_delivery_zone(payload=payload_create, user=seller_user, db=memory_db)
        assert exc_dup.value.status_code == 409
        assert "đã tồn tại" in exc_dup.value.detail

        # 4. Create second zone "Greater Area" (radius 15km)
        payload_2 = DeliveryZoneIn(
            zone_name="Greater Area",
            radius_km=Decimal("15.0"),
            pricing_modifier=Decimal("1.20"),
            is_active=True,
        )
        routes.create_seller_delivery_zone(payload=payload_2, user=seller_user, db=memory_db)

        # 5. List returns both sorted by radius
        all_zones = routes.seller_delivery_zones(user=seller_user, db=memory_db)
        assert len(all_zones) == 2
        assert all_zones[0].radius_km == Decimal("5.0")
        assert all_zones[1].radius_km == Decimal("15.0")

        # Legacy clients can update the radius, but cannot change the platform rate.
        payload_update = DeliveryZoneUpdateIn(
            radius_km=Decimal("7.0"),
            pricing_modifier=Decimal("1.10"),
        )
        updated = routes.update_seller_delivery_zone(zone_id=created.id, payload=payload_update, user=seller_user, db=memory_db)
        assert updated.radius_km == Decimal("7.0")
        assert updated.pricing_modifier == Decimal("1.00")
        assert all_zones[1].pricing_modifier == Decimal("1.00")

        # 7. Delete zone 1
        del_resp = routes.delete_seller_delivery_zone(zone_id=created.id, user=seller_user, db=memory_db)
        assert del_resp.status_code == 204
        remaining = routes.seller_delivery_zones(user=seller_user, db=memory_db)
        assert len(remaining) == 1
        assert remaining[0].zone_name == "Greater Area"

    def test_public_shop_delivery_zones_only_shows_active(self, memory_db):
        """Public endpoint GET /shops/{shop_id}/delivery-zones only returns active zones."""
        zone_active = DeliveryZone(shop_id=1, zone_name="Active Zone", radius_km=Decimal("10.0"), is_active=True)
        zone_inactive = DeliveryZone(shop_id=1, zone_name="Inactive Zone", radius_km=Decimal("20.0"), is_active=False)
        memory_db.add_all([zone_active, zone_inactive])
        memory_db.commit()

        public_zones = routes.get_shop_delivery_zones(shop_id=1, db=memory_db)
        assert len(public_zones) == 1
        assert public_zones[0].zone_name == "Active Zone"

    def test_get_order_deliveries(self, memory_db):
        """Customer can retrieve delivery tracking for their order."""
        cust = memory_db.get(User, 1)
        today = date.today()
        order = Order(
            id=50, customer_id=1, total_amount=Decimal("30000"),
            shipping_address="123 Road", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today, status="CONFIRMED", delivery_type="EXPRESS",
        )
        so = SellerOrder(id=50, order_id=50, seller_id=1, shop_id=1, subtotal=Decimal("30000"), status="CONFIRMED")
        delivery = Delivery(
            id=50, seller_order_id=50, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="123 Road", delivery_date=today, time_slot="17:00-18:00", status="WAITING_FOR_DRIVER",
            delivery_type="EXPRESS", eta_min=30, eta_max=45,
        )
        memory_db.add_all([order, so, delivery])
        memory_db.commit()

        res = routes.get_order_deliveries(order_id=50, user=cust, db=memory_db)
        assert res["order_id"] == 50
        assert res["delivery_type"] == "EXPRESS"
        assert len(res["deliveries"]) == 1
        assert res["deliveries"][0].status == "WAITING_FOR_DRIVER"
        assert res["deliveries"][0].eta_min == 30
        assert res["deliveries"][0].eta_max == 45

    def test_seller_cannot_access_or_modify_other_sellers_zones(self, memory_db):
        """Cross-seller security: Seller B cannot update or delete Seller A's delivery zone."""
        # Create Seller B and Shop 2
        seller_user_b = User(id=10, email="seller_b@example.com", password_hash="pw", full_name="Charlie", role="SELLER")
        seller_b = Seller(id=2, user_id=10, business_name="Charlie Floral")
        shop_b = Shop(id=2, seller_id=2, name="Charlie Shop", city="HCM")
        memory_db.add_all([seller_user_b, seller_b, shop_b])
        memory_db.commit()

        seller_user_a = memory_db.get(User, 2)
        # Seller A creates Zone A in Shop 1
        zone_a = routes.create_seller_delivery_zone(
            payload=DeliveryZoneIn(zone_name="Zone A", radius_km=Decimal("5.0")),
            user=seller_user_a,
            db=memory_db,
        )

        # Seller B attempts to UPDATE Zone A by passing zone_a.id -> MUST FAIL WITH 404
        with pytest.raises(HTTPException) as exc_update:
            routes.update_seller_delivery_zone(
                zone_id=zone_a.id,
                payload=DeliveryZoneUpdateIn(radius_km=Decimal("99.0")),
                user=seller_user_b,
                db=memory_db,
            )
        assert exc_update.value.status_code == 404

        # Seller B attempts to DELETE Zone A by passing zone_a.id -> MUST FAIL WITH 404
        with pytest.raises(HTTPException) as exc_delete:
            routes.delete_seller_delivery_zone(
                zone_id=zone_a.id,
                user=seller_user_b,
                db=memory_db,
            )
        assert exc_delete.value.status_code == 404

        # Verify Zone A is completely untouched
        memory_db.expire_all()
        zone_in_db = memory_db.get(DeliveryZone, zone_a.id)
        assert zone_in_db.radius_km == Decimal("5.0")
        assert zone_in_db.shop_id == 1

    def test_unauthorized_user_cannot_access_seller_delivery_zones(self, memory_db):
        """Customers cannot access seller delivery zone management."""
        cust = memory_db.get(User, 1)

        with pytest.raises(HTTPException) as exc_get:
            routes.seller_delivery_zones(user=cust, db=memory_db)
        assert exc_get.value.status_code == 403

        with pytest.raises(HTTPException) as exc_post:
            routes.create_seller_delivery_zone(
                payload=DeliveryZoneIn(zone_name="Hacked Zone", radius_km=Decimal("10.0")),
                user=cust,
                db=memory_db,
            )
        assert exc_post.value.status_code == 403

    def test_customer_cannot_view_other_customers_order_delivery(self, memory_db):
        """Customer B cannot view delivery tracking for Customer A's order."""
        today = date.today()
        user_other = User(id=20, email="other@example.com", password_hash="pw", full_name="Other", role="CUSTOMER")
        order_a = Order(
            id=60, customer_id=1, total_amount=Decimal("30000"),
            shipping_address="123 Road", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=today, status="CONFIRMED",
        )
        memory_db.add_all([user_other, order_a])
        memory_db.commit()

        # Customer with id 20 tries to access order 60 (owned by user 1) -> 403
        with pytest.raises(HTTPException) as exc_info:
            routes.get_order_deliveries(order_id=60, user=user_other, db=memory_db)
        assert exc_info.value.status_code == 403

    def test_driver_cannot_view_arbitrary_order_delivery(self, memory_db):
        driver_user = memory_db.get(User, 88)
        order = Order(
            id=61, customer_id=1, total_amount=Decimal("30000"),
            shipping_address="123 Road", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=date.today(), status="CONFIRMED",
        )
        memory_db.add(order)
        memory_db.commit()

        with pytest.raises(HTTPException) as exc_info:
            routes.get_order_deliveries(order_id=61, user=driver_user, db=memory_db)

        assert exc_info.value.status_code == 403

    def test_seller_delivery_tracking_excludes_other_sellers(self, memory_db):
        seller_user = memory_db.get(User, 2)
        other_seller_user = User(id=10, email="seller_b@example.com", password_hash="pw", full_name="Other Seller", role="SELLER")
        other_seller = Seller(id=2, user_id=10, business_name="Other Shop")
        other_shop = Shop(id=2, seller_id=2, name="Other Shop", city="HCM")
        order = Order(
            id=80, customer_id=1, total_amount=Decimal("60000"),
            shipping_address="123 Road", recipient_name="Alice", recipient_phone="0901",
            requested_delivery_date=date.today(), status="CONFIRMED",
        )
        seller_order_a = SellerOrder(id=80, order_id=80, seller_id=1, shop_id=1, subtotal=Decimal("30000"), status="CONFIRMED")
        seller_order_b = SellerOrder(id=81, order_id=80, seller_id=2, shop_id=2, subtotal=Decimal("30000"), status="CONFIRMED")
        delivery_a = Delivery(
            id=80, seller_order_id=80, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="123 Road", delivery_date=date.today(), time_slot="10:00-11:00", status="SCHEDULED",
        )
        delivery_b = Delivery(
            id=81, seller_order_id=81, shop_id=2, recipient_name="Alice", recipient_phone="0901",
            address="123 Road", delivery_date=date.today(), time_slot="10:00-11:00", status="SCHEDULED",
        )
        memory_db.add_all([other_seller_user, other_seller, other_shop, order, seller_order_a, seller_order_b, delivery_a, delivery_b])
        memory_db.commit()

        result = routes.get_order_deliveries(order_id=80, user=seller_user, db=memory_db)

        assert [delivery.id for delivery in result["deliveries"]] == [80]

    def test_admin_assign_driver_and_rejects_evidence_bypass_status(self, memory_db):
        """Admin assignment is idempotent; status updates cannot skip driver evidence gates."""
        today = date.today()
        admin_user = memory_db.get(User, 99)
        cust = memory_db.get(User, 1)

        order = Order(
            id=70, customer_id=1, total_amount=Decimal("40000"),
            shipping_address="Admin St", recipient_name="Alice", recipient_phone="0901",
        requested_delivery_date=today, delivery_type="EXPRESS", status="CONFIRMED",
        )
        so = SellerOrder(id=70, order_id=70, seller_id=1, shop_id=1, subtotal=Decimal("40000"), status="CONFIRMED")
        delivery = Delivery(
            id=70, seller_order_id=70, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="Admin St", delivery_date=today, time_slot="10:00-11:00", delivery_type="EXPRESS", status="WAITING_FOR_DRIVER",
        )
        job = DeliveryJob(id=70, delivery_id=70, status="CREATED")
        memory_db.add_all([order, so, delivery, job])
        memory_db.commit()

        # Non-admin cannot assign driver
        with pytest.raises(HTTPException) as exc_perm:
            routes.admin_assign_driver(job_id=70, payload=AdminAssignDriverIn(driver_id=1), user=cust, db=memory_db)
        assert exc_perm.value.status_code == 403

        # Admin assigns driver id 1
        res = routes.admin_assign_driver(job_id=70, payload=AdminAssignDriverIn(driver_id=1), user=admin_user, db=memory_db)
        assert res["driver_id"] == 1
        assert res["status"] == "DRIVER_ASSIGNED"
        driver = memory_db.get(DriverProfile, 1)
        assert driver.status == "BUSY"

        # Repeating the same assignment must not create another transition.
        res_repeat = routes.admin_assign_driver(job_id=70, payload=AdminAssignDriverIn(driver_id=1), user=admin_user, db=memory_db)
        assert res_repeat["status"] == "DRIVER_ASSIGNED"
        assert memory_db.get(DriverProfile, 1).status == "BUSY"

        # Admin may not bypass driver accept, pickup photos, delivery photos, or geofence.
        for target in ("PICKED_UP", "DELIVERED"):
            with pytest.raises(HTTPException) as exc:
                routes.admin_update_job_status(
                    job_id=70,
                    payload=AdminJobStatusIn(status=target, reason="Owner-approved test reason"),
                    user=admin_user,
                    db=memory_db,
                )
            assert exc.value.status_code == 409
        assert memory_db.get(DeliveryJob, 70).status == "DRIVER_ASSIGNED"
        assert memory_db.get(Delivery, 70).status == "DRIVER_ASSIGNED"

    def test_failed_delivery_requires_call_and_return_photos(self, memory_db):
        today = date.today()
        driver_user = memory_db.get(User, 88)
        driver = memory_db.get(DriverProfile, 1)
        driver.status = "BUSY"
        order = Order(
            id=71, customer_id=1, total_amount=Decimal("40000"), shipping_address="Return St",
            recipient_name="Alice", recipient_phone="0901", requested_delivery_date=today, status="DELIVERING",
        )
        seller_order = SellerOrder(id=71, order_id=71, seller_id=1, shop_id=1, subtotal=Decimal("40000"), status="DELIVERING")
        delivery = Delivery(
            id=71, seller_order_id=71, shop_id=1, recipient_name="Alice", recipient_phone="0901",
            address="Return St", delivery_date=today, time_slot="10:00-11:00", status="DELIVERING",
        )
        job = DeliveryJob(id=71, delivery_id=71, driver_id=1, status="ARRIVED_AT_CUSTOMER")
        memory_db.add_all([order, seller_order, delivery, job])
        memory_db.commit()

        payload = FailedDeliveryAttemptIn(reason_code="RECIPIENT_UNAVAILABLE", contact_outcome="NO_ANSWER")
        with pytest.raises(HTTPException) as missing_call:
            routes.driver_report_failed_attempt(job_id=71, payload=payload, user=driver_user, db=memory_db)
        assert missing_call.value.status_code == 422
        assert memory_db.get(DeliveryJob, 71).status == "ARRIVED_AT_CUSTOMER"

        call_photo = DeliveryPhoto(
            id=710, delivery_job_id=71, driver_id=1, file_path="call.jpg", original_filename="call.jpg",
            content_type="image/jpeg", file_size_bytes=10,
        )
        memory_db.add(call_photo)
        memory_db.flush()
        memory_db.add(DeliveryEvent(
            delivery_id=71, delivery_job_id=71, event_type="PHOTO_UPLOADED", from_status="ARRIVED_AT_CUSTOMER",
            to_status="ARRIVED_AT_CUSTOMER", actor_user_id=driver_user.id,
            metadata_json={"photo_id": call_photo.id, "phase": "FAILED_CALL"},
        ))
        memory_db.commit()
        result = routes.driver_report_failed_attempt(job_id=71, payload=payload, user=driver_user, db=memory_db)
        assert result["status"] == "RETURN_PENDING"
        assert memory_db.get(DeliveryJob, 71).status == "RETURN_PENDING"
        assert memory_db.get(DriverProfile, 1).status == "BUSY"

        with pytest.raises(HTTPException) as missing_return:
            routes.driver_complete_failed_return(job_id=71, user=driver_user, db=memory_db)
        assert missing_return.value.status_code == 422
        assert memory_db.get(DeliveryJob, 71).status == "RETURN_PENDING"

        return_photo = DeliveryPhoto(
            id=711, delivery_job_id=71, driver_id=1, file_path="return.jpg", original_filename="return.jpg",
            content_type="image/jpeg", file_size_bytes=10,
        )
        memory_db.add(return_photo)
        memory_db.flush()
        memory_db.add(DeliveryEvent(
            delivery_id=71, delivery_job_id=71, event_type="PHOTO_UPLOADED", from_status="RETURN_PENDING",
            to_status="RETURN_PENDING", actor_user_id=driver_user.id,
            metadata_json={"photo_id": return_photo.id, "phase": "RETURN_TO_SHOP"},
        ))
        memory_db.commit()
        completed = routes.driver_complete_failed_return(job_id=71, user=driver_user, db=memory_db)
        assert completed["status"] == "FAILED"
        assert memory_db.get(Delivery, 71).status == "FAILED"
        assert memory_db.get(SellerOrder, 71).status == "FAILED"
        assert memory_db.get(DriverProfile, 1).status == "AVAILABLE"
        with pytest.raises(HTTPException) as repeated:
            routes.driver_complete_failed_return(job_id=71, user=driver_user, db=memory_db)
        assert repeated.value.status_code == 409

    def test_cod_review_rejection_preserves_pending_payment_and_cannot_repeat(self, memory_db):
        today = date.today()
        admin = memory_db.get(User, 99)
        seller = memory_db.get(User, 2)
        customer = memory_db.get(User, 1)
        order = Order(id=72, customer_id=1, total_amount=Decimal("100"), shipping_address="COD St",
                      recipient_name="Customer", recipient_phone="000", requested_delivery_date=today,
                      status="DELIVERED", payment_status="PENDING")
        payment = Payment(order_id=72, method="COD", amount=Decimal("100"), status="PENDING")
        seller_order = SellerOrder(id=72, order_id=72, seller_id=1, shop_id=1, subtotal=Decimal("90"), status="DELIVERED")
        delivery = Delivery(id=72, seller_order_id=72, shop_id=1, recipient_name="Customer", recipient_phone="000",
                            address="COD St", delivery_date=today, time_slot="10:00-11:00", delivery_fee=Decimal("10"), status="DELIVERED")
        job = DeliveryJob(id=72, delivery_id=72, status="DELIVERED")
        memory_db.add_all([order, payment, seller_order, delivery, job])
        memory_db.flush()
        report = DeliveryEvent(delivery_id=72, delivery_job_id=72, event_type="COD_COLLECTION_REPORTED",
                               from_status="DELIVERED", to_status="DELIVERED", actor_user_id=seller.id,
                               metadata_json={"seller_order_id": 72, "outcome": "COLLECTED", "amount": "100"})
        memory_db.add(report)
        memory_db.commit()

        payload = AdminCODCollectionReviewIn(approved=False, reason="Evidence does not match")
        with pytest.raises(HTTPException) as seller_denied:
            routes.admin_review_cod_collection(report_id=report.id, payload=payload, user=seller, db=memory_db)
        assert seller_denied.value.status_code == 403
        result = routes.admin_review_cod_collection(report_id=report.id, payload=payload, user=admin, db=memory_db)
        assert result["payment_status"] == "PENDING"
        assert memory_db.query(Payment).filter_by(order_id=72).one().status == "PENDING"
        review = memory_db.query(DeliveryEvent).filter_by(event_type="COD_COLLECTION_REVIEWED").one()
        assert review.actor_user_id == admin.id
        assert review.metadata_json["previous_report_state"] == "PENDING"
        assert review.metadata_json["new_report_state"] == "REJECTED"
        assert review.metadata_json["reason"] == "Evidence does not match"
        seller_orders = routes.seller_orders(user=seller, db=memory_db)
        own_report = next(row for row in seller_orders if row.id == 72)
        assert own_report.payment_method == "COD"
        assert own_report.cod_collection_report["status"] == "REJECTED"
        assert own_report.cod_collection_report["review_reason"] == "Evidence does not match"
        with pytest.raises(HTTPException) as duplicate:
            routes.admin_review_cod_collection(report_id=report.id, payload=AdminCODCollectionReviewIn(
                approved=True, reason="Duplicate review"), user=admin, db=memory_db)
        assert duplicate.value.status_code == 409
        assert memory_db.query(DeliveryEvent).filter_by(event_type="COD_COLLECTION_REVIEWED").count() == 1

        retry_report = DeliveryEvent(delivery_id=72, delivery_job_id=72, event_type="COD_COLLECTION_REPORTED",
                                     from_status="DELIVERED", to_status="DELIVERED", actor_user_id=seller.id,
                                     metadata_json={"seller_order_id": 72, "outcome": "COLLECTED",
                                                    "reason_code": "FULL_AMOUNT_COLLECTED", "amount": "100"})
        memory_db.add(retry_report); memory_db.commit()
        approved = routes.admin_review_cod_collection(report_id=retry_report.id,
            payload=AdminCODCollectionReviewIn(approved=True, reason="Evidence verified and amount matches"),
            user=admin, db=memory_db)
        assert approved["payment_status"] == "PAID"
        assert memory_db.query(Payment).filter_by(order_id=72).one().status == "PAID"
        with pytest.raises(HTTPException) as duplicate_approval:
            routes.admin_review_cod_collection(report_id=retry_report.id,
                payload=AdminCODCollectionReviewIn(approved=True, reason="Repeat approval"), user=admin, db=memory_db)
        assert duplicate_approval.value.status_code == 409

    def test_cod_report_role_scope_and_amount_guards(self, memory_db):
        today = date.today()
        seller_user = User(id=3, email="seller-b@example.com", password_hash="pw", full_name="Seller B", role="SELLER")
        seller_b = Seller(id=2, user_id=3, business_name="Seller B")
        shop_b = Shop(id=2, seller_id=2, name="Shop B", city="HCM")
        order = Order(id=73, customer_id=1, total_amount=Decimal("100"), shipping_address="COD St",
                      recipient_name="Customer", recipient_phone="000", requested_delivery_date=today,
                      status="DELIVERED", payment_status="PENDING")
        payment = Payment(order_id=73, method="COD", amount=Decimal("100"), status="PENDING")
        seller_order = SellerOrder(id=73, order_id=73, seller_id=2, shop_id=2, subtotal=Decimal("90"), status="DELIVERED")
        delivery = Delivery(id=73, seller_order_id=73, shop_id=2, recipient_name="Customer", recipient_phone="000",
                            address="COD St", delivery_date=today, time_slot="10:00-11:00", delivery_fee=Decimal("10"), status="DELIVERED")
        job = DeliveryJob(id=73, delivery_id=73, status="DELIVERED")
        memory_db.add_all([seller_user, seller_b, shop_b, order, payment, seller_order, delivery, job])
        memory_db.commit()
        proof = UploadFile(file=BytesIO(b""), filename="proof.jpg")
        arguments = dict(seller_order_id=73, outcome="COLLECTED", reason_code="FULL_AMOUNT_COLLECTED",
                         amount=Decimal("100"), evidence_file=proof, db=memory_db)
        with pytest.raises(HTTPException) as customer_denied:
            routes.seller_report_cod_collection(user=memory_db.get(User, 1), **arguments).send(None)
        assert customer_denied.value.status_code == 403
        with pytest.raises(HTTPException) as driver_denied:
            routes.seller_report_cod_collection(user=memory_db.get(User, 88), **arguments).send(None)
        assert driver_denied.value.status_code == 403
        with pytest.raises(HTTPException) as other_seller:
            routes.seller_report_cod_collection(user=memory_db.get(User, 2), **arguments).send(None)
        assert other_seller.value.status_code == 404
        memory_db.rollback()

        seller_a_order = SellerOrder(id=74, order_id=73, seller_id=1, shop_id=1, subtotal=Decimal("90"), status="DELIVERED")
        delivery_a = Delivery(id=74, seller_order_id=74, shop_id=1, recipient_name="Customer", recipient_phone="000",
                              address="COD St", delivery_date=today, time_slot="10:00-11:00", delivery_fee=Decimal("10"), status="DELIVERED")
        job_a = DeliveryJob(id=74, delivery_id=74, status="DELIVERED")
        memory_db.add_all([seller_a_order, delivery_a, job_a]); memory_db.commit()
        invalid_proof = UploadFile(file=BytesIO(b""), filename="proof.jpg")
        with pytest.raises(HTTPException) as zero_collected:
            routes.seller_report_cod_collection(
                seller_order_id=74, outcome="COLLECTED", reason_code="FULL_AMOUNT_COLLECTED",
                amount=Decimal("0"), evidence_file=invalid_proof, user=memory_db.get(User, 2), db=memory_db,
            ).send(None)
        assert zero_collected.value.status_code == 422
        memory_db.rollback()
        with pytest.raises(HTTPException) as over_collected:
            routes.seller_report_cod_collection(
                seller_order_id=74, outcome="COLLECTED", reason_code="FULL_AMOUNT_COLLECTED",
                amount=Decimal("101"), evidence_file=invalid_proof, user=memory_db.get(User, 2), db=memory_db,
            ).send(None)
        assert over_collected.value.status_code == 422

    def test_failed_return_refund_requires_return_evidence_and_is_idempotent(self, memory_db):
        today = date.today()
        admin = memory_db.get(User, 99)
        order = Order(id=81, customer_id=1, total_amount=Decimal("100"), shipping_address="Refund St",
                      recipient_name="Customer", recipient_phone="000", requested_delivery_date=today,
                      status="FAILED", payment_status="PAID")
        payment = Payment(order_id=81, method="WALLET", amount=Decimal("100"), status="PAID")
        seller_order = SellerOrder(id=81, order_id=81, seller_id=1, shop_id=1, subtotal=Decimal("90"), status="FAILED")
        delivery = Delivery(id=81, seller_order_id=81, shop_id=1, recipient_name="Customer", recipient_phone="000",
                            address="Refund St", delivery_date=today, time_slot="10:00-11:00", delivery_fee=Decimal("10"), status="FAILED")
        job = DeliveryJob(id=81, delivery_id=81, status="FAILED")
        memory_db.add_all([order, payment, seller_order, delivery, job]); memory_db.flush()
        photo = DeliveryPhoto(id=810, delivery_job_id=81, driver_id=1, file_path="proof.jpg", original_filename="proof.jpg",
                              content_type="image/jpeg", file_size_bytes=10)
        memory_db.add(photo); memory_db.flush()
        memory_db.add(DeliveryEvent(delivery_id=81, delivery_job_id=81, event_type="PHOTO_UPLOADED",
                                    from_status="RETURN_PENDING", to_status="RETURN_PENDING", actor_user_id=88,
                                    metadata_json={"photo_id": photo.id, "phase": "RETURN_TO_SHOP"}))
        pending_delivery = Delivery(id=82, seller_order_id=82, shop_id=1, recipient_name="Customer", recipient_phone="000",
                                    address="Refund St", delivery_date=today, time_slot="10:00-11:00", delivery_fee=Decimal("10"), status="RETURN_PENDING")
        pending_order = Order(id=82, customer_id=1, total_amount=Decimal("100"), shipping_address="Refund St",
                              recipient_name="Customer", recipient_phone="000", requested_delivery_date=today,
                              status="FAILED", payment_status="PAID")
        pending_so = SellerOrder(id=82, order_id=82, seller_id=1, shop_id=1, subtotal=Decimal("90"), status="FAILED")
        pending_job = DeliveryJob(id=82, delivery_id=82, status="RETURN_PENDING")
        no_photo_order = Order(id=83, customer_id=1, total_amount=Decimal("100"), shipping_address="Refund St",
                               recipient_name="Customer", recipient_phone="000", requested_delivery_date=today,
                               status="FAILED", payment_status="PAID")
        no_photo_payment = Payment(order_id=83, method="WALLET", amount=Decimal("100"), status="PAID")
        no_photo_so = SellerOrder(id=83, order_id=83, seller_id=1, shop_id=1, subtotal=Decimal("90"), status="FAILED")
        no_photo_delivery = Delivery(id=83, seller_order_id=83, shop_id=1, recipient_name="Customer", recipient_phone="000",
                                     address="Refund St", delivery_date=today, time_slot="10:00-11:00", delivery_fee=Decimal("10"), status="FAILED")
        no_photo_job = DeliveryJob(id=83, delivery_id=83, status="FAILED")
        memory_db.add_all([pending_order, pending_so, pending_delivery, pending_job,
                           no_photo_order, no_photo_payment, no_photo_so, no_photo_delivery, no_photo_job]); memory_db.commit()
        payload = AdminFailedReturnRefundIn(reason="Return evidence verified")
        assert routes._admin_refund_preview(memory_db, job) == {
            "eligible": True, "amount": "100.00", "status": "ELIGIBLE",
        }
        assert routes._admin_refund_preview(memory_db, pending_job) is None
        assert routes._admin_refund_preview(memory_db, no_photo_job)["eligible"] is False
        assert memory_db.query(Wallet).count() == 0
        result = routes.admin_refund_failed_return(job_id=81, payload=payload, user=admin, db=memory_db)
        assert result["amount"] == "100.00"
        wallet = memory_db.query(Wallet).filter_by(user_id=1).one()
        assert wallet.balance == Decimal("100.00")
        assert routes._admin_refund_preview(memory_db, job) == {
            "eligible": False, "amount": "100.00", "status": "REFUNDED",
        }
        assert memory_db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 1
        with pytest.raises(HTTPException) as duplicate:
            routes.admin_refund_failed_return(job_id=81, payload=payload, user=admin, db=memory_db)
        assert duplicate.value.status_code == 409
        memory_db.rollback()
        with pytest.raises(HTTPException) as not_returned:
            routes.admin_refund_failed_return(job_id=82, payload=payload, user=admin, db=memory_db)
        assert not_returned.value.status_code == 409
        with pytest.raises(HTTPException) as missing_photo:
            routes.admin_refund_failed_return(job_id=83, payload=payload, user=admin, db=memory_db)
        assert missing_photo.value.status_code == 409
        assert memory_db.query(WalletTransaction).filter_by(tx_type="REFUND").count() == 1
