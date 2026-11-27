from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import DeliveryJob, DriverLocation
from app.services.driver_service import ACTIVE_JOB_STATUSES


def cleanup_expired_locations(db: Session, *, now: datetime | None = None,
                              retention_days: int | None = None) -> int:
    """Delete only old samples for drivers with no active delivery. Events remain immutable."""
    days = settings.location_retention_days if retention_days is None else retention_days
    if days < 1:
        raise ValueError("Location retention must be at least one day")
    cutoff = (now or datetime.now(timezone.utc).replace(tzinfo=None)) - timedelta(days=days)
    active_driver_ids = select(DeliveryJob.driver_id).where(
        DeliveryJob.driver_id.is_not(None),
        DeliveryJob.status.in_(ACTIVE_JOB_STATUSES | {"DRIVER_ASSIGNED"}),
    )
    result = db.execute(delete(DriverLocation).where(
        DriverLocation.recorded_at < cutoff,
        DriverLocation.driver_id.not_in(active_driver_ids),
    ))
    return int(result.rowcount or 0)
