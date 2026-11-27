from datetime import datetime, timedelta, timezone

import pytest

from app.models import DeliveryJob
from app.services.driver_service import DriverWorkflowError, _set_delivery_otp, customer_otp, record_transition


class EventCollector:
    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)


def test_driver_state_machine_records_valid_transition_event():
    db = EventCollector()
    job = DeliveryJob(id=10, delivery_id=20, status="DRIVER_TO_SHOP")

    record_transition(db, job, "ARRIVED_AT_SHOP", actor_user_id=7)

    assert job.status == "ARRIVED_AT_SHOP"
    assert len(db.rows) == 1
    assert db.rows[0].from_status == "DRIVER_TO_SHOP"
    assert db.rows[0].to_status == "ARRIVED_AT_SHOP"
    assert db.rows[0].actor_user_id == 7


def test_driver_state_machine_rejects_terminal_state_reversal():
    db = EventCollector()
    job = DeliveryJob(id=10, delivery_id=20, status="DELIVERED")

    with pytest.raises(DriverWorkflowError) as exc:
        record_transition(db, job, "PICKED_UP", actor_user_id=7)

    assert exc.value.code == "INVALID_TRANSITION"
    assert job.status == "DELIVERED"
    assert db.rows == []


def test_customer_otp_is_derivable_but_only_hash_is_stored():
    job = DeliveryJob(id=100, delivery_id=200, status="DRIVER_ASSIGNED")
    _set_delivery_otp(job)

    code = customer_otp(job)

    assert code.isdigit() and len(code) == 6
    assert job.otp_hash != code
    assert job.otp_attempts == 0


def test_customer_otp_rejects_expired_code():
    job = DeliveryJob(id=100, delivery_id=200, status="DRIVER_ASSIGNED",
                      otp_hash="hash", otp_expires_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1))
    with pytest.raises(DriverWorkflowError) as exc:
        customer_otp(job)
    assert exc.value.code == "OTP_EXPIRED"
