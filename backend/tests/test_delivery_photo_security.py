from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from PIL import Image

from app.api import routes
from app.main import _is_private_delivery_media


def _jpeg_bytes():
    buffer = BytesIO()
    Image.new("RGB", (2, 2), color="red").save(buffer, format="JPEG")
    return buffer.getvalue()


def test_photo_validation_checks_decoded_content_and_declared_type():
    content = _jpeg_bytes()
    assert routes._validated_photo(content, "proof.jpg", "image/jpeg") == ("image/jpeg", ".jpg")
    with pytest.raises(HTTPException) as invalid:
        routes._validated_photo(b"not an image", "proof.jpg", "image/jpeg")
    assert invalid.value.status_code == 422
    with pytest.raises(HTTPException) as mismatch:
        routes._validated_photo(content, "proof.png", "image/png")
    assert mismatch.value.status_code == 422


def test_delivery_photo_path_is_classified_as_private():
    assert _is_private_delivery_media("delivery_photos/private.jpg")
    assert _is_private_delivery_media("delivery_photos\\private.jpg")
    assert _is_private_delivery_media("Delivery_Photos/private.jpg")
    assert not _is_private_delivery_media("products/flower.jpg")


def test_pickup_transition_is_rejected_without_two_photos():
    profile = SimpleNamespace(id=7)
    job = SimpleNamespace(id=9, driver_id=7, delivery=None, status="ARRIVED_AT_SHOP",
                          assigned_at=None, picked_up_at=None, events=[])
    user = SimpleNamespace(id=11)
    photo = SimpleNamespace(id=21, uploaded_at=None)
    db = SimpleNamespace(scalars=lambda *_: SimpleNamespace(all=lambda: [photo]), rollback=lambda: None)
    with patch.object(routes, "_require_driver", return_value=profile), patch.object(routes, "_get_driver_job", return_value=job):
        with pytest.raises(HTTPException) as rejected:
            routes._advance_driver_job(9, user, db, "ARRIVED_AT_SHOP", "PICKED_UP", "PICKED_UP")
    assert rejected.value.status_code == 409
    assert job.status == "ARRIVED_AT_SHOP"


def test_reassigned_arrived_at_shop_job_treats_new_photo_as_pickup_despite_old_pickup_timestamp():
    from datetime import datetime, timedelta
    from app.api.routes import _photo_phase, _count_current_cycle_pickup_photos

    old_pickup = datetime(2026, 1, 1)
    reassigned = datetime(2026, 2, 1)
    job = SimpleNamespace(id=9, status="ARRIVED_AT_SHOP", assigned_at=reassigned,
                          picked_up_at=old_pickup, events=[])
    photo = SimpleNamespace(id=22, delivery_job_id=9, uploaded_at=reassigned + timedelta(seconds=1),
                            job=job)
    event = SimpleNamespace(event_type="PHOTO_UPLOADED", metadata_json={"photo_id": 22, "phase": "PICKUP"})
    job.events = [event]
    assert _photo_phase(photo, job) == "PICKUP"
    db = SimpleNamespace(scalars=lambda *_: SimpleNamespace(all=lambda: [photo]))
    assert _count_current_cycle_pickup_photos(db, job) == 1


def test_shop_arrival_is_never_classified_as_delivery_upload_even_with_stale_picked_at():
    job = SimpleNamespace(status="ARRIVED_AT_SHOP", picked_up_at=__import__('datetime').datetime(2026, 1, 1))
    from app.api.routes import _is_pickup_upload
    assert _is_pickup_upload(job)


def test_customer_photo_content_is_limited_to_order_owner(tmp_path, monkeypatch):
    stored = tmp_path / "private.jpg"
    stored.write_bytes(_jpeg_bytes())
    photo = SimpleNamespace(id=2, delivery_job_id=9, file_path=str(stored), content_type="image/jpeg")
    job = SimpleNamespace(id=9, delivery_id=8, driver_id=7)
    delivery = SimpleNamespace(id=8, seller_order_id=6)
    seller_order = SimpleNamespace(id=6, order_id=5, seller_id=4)
    other_customer_order = SimpleNamespace(id=5, customer_id=99)
    values = iter([photo, job, delivery, seller_order, other_customer_order])
    db = SimpleNamespace(scalar=lambda *_: next(values))
    user = SimpleNamespace(id=10, role="CUSTOMER")
    monkeypatch.setattr(routes, "_MEDIA_DIR", tmp_path)
    with pytest.raises(HTTPException) as rejected:
        routes.delivery_photo_content(2, user, db)
    assert rejected.value.status_code == 404


def test_complete_endpoint_rechecks_geofence_before_service_completion():
    job = SimpleNamespace(
        id=9,
        driver_id=7,
        status="ARRIVED_AT_CUSTOMER",
        delivery=SimpleNamespace(shop=SimpleNamespace(latitude=0, longitude=0)),
    )
    profile = SimpleNamespace(id=7)
    user = SimpleNamespace(id=11)
    rollbacks = []
    db = SimpleNamespace(rollback=lambda: rollbacks.append(True))
    too_close = {"latitude": 0.001, "longitude": 0}
    with patch.object(routes, "_require_driver", return_value=profile), \
         patch.object(routes, "_get_driver_job", return_value=job), \
         patch.object(routes, "complete_job_with_photos") as complete:
        with pytest.raises(HTTPException) as rejected:
            routes.driver_complete_job(9, too_close, user, db)
    assert rejected.value.status_code == 409
    complete.assert_not_called()
    assert rollbacks == [True]
