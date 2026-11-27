from datetime import datetime

import pytest

from app.services.location_retention_service import cleanup_expired_locations


class DeleteResult:
    rowcount = 7


class RecordingSession:
    def __init__(self):
        self.statement = None

    def execute(self, statement):
        self.statement = statement
        return DeleteResult()


def test_location_cleanup_is_idempotent_delete_only_and_requires_positive_retention():
    db = RecordingSession()
    assert cleanup_expired_locations(db, now=datetime(2026, 1, 1), retention_days=30) == 7
    sql = str(db.statement.compile(compile_kwargs={"literal_binds": True})).lower()
    assert "delete from driver_locations" in sql
    assert "delivery_jobs" in sql and "driver_assigned" in sql
    assert "delivery_events" not in sql
    with pytest.raises(ValueError):
        cleanup_expired_locations(db, retention_days=0)
