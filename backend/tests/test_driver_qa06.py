from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api import routes
from app.models import DriverLocation, DriverProfile, User
from app.schemas import DriverCreateIn, DriverLocationIn, DriverStatusIn
from test_full_demo_acceptance import demo_db


def test_offline_driver_cannot_write_gps(demo_db, monkeypatch):
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    db = demo_db["db"]
    user = demo_db["users"]["driver"]
    profile = db.get(DriverProfile, 1)
    routes.driver_update_status(DriverStatusIn(status="OFFLINE"), user, db)
    with pytest.raises(HTTPException) as error:
        routes.driver_update_location(DriverLocationIn(latitude="10.77", longitude="106.70"), user, db)
    assert error.value.status_code == 409
    db.rollback()
    assert profile.status == "OFFLINE"
    assert profile.current_lat is profile.current_lng is profile.location_updated_at is None
    assert db.scalar(select(func.count(DriverLocation.id))) == 0


def test_driver_provision_rejects_overlong_utf8_before_writing(demo_db, monkeypatch):
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    db = demo_db["db"]
    payload = DriverCreateIn(email="qa06-driver@example.org", full_name="Tài Xế Kiểm Thử",
                             phone="0901112223", password="ệ" * 25 + "1")
    with pytest.raises(HTTPException) as error:
        routes.admin_create_driver(payload, demo_db["users"]["admin"], db)
    assert error.value.status_code == 422
    assert db.scalar(select(User.id).where(User.email == payload.email)) is None
    assert db.scalar(select(DriverProfile.id).where(DriverProfile.phone == payload.phone)) is None


def test_gps_available_still_updates_position(demo_db, monkeypatch):
    monkeypatch.setattr(routes.settings, "app_env", "commercial_live")
    db = demo_db["db"]
    user = demo_db["users"]["driver"]
    result = routes.driver_update_location(DriverLocationIn(latitude="10.77", longitude="106.70"), user, db)
    assert result["latitude"] == Decimal("10.77")
    assert result["location_updated_at"] is not None
