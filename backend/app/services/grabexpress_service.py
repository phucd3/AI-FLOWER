"""Authenticate and interpret callbacks for existing GrabExpress deliveries."""
import hashlib
import hmac
from app.config import settings


def verify_signature(body: bytes, signature: str | None) -> bool:
    webhook_secret = settings.grab_webhook_secret.get_secret_value()
    if not webhook_secret or not signature:
        return False
    supplied = signature.strip()
    if supplied.startswith("sha256="):
        supplied = supplied[7:]
    expected = hmac.new(webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, supplied)


def webhook_fields(payload: dict) -> dict:
    delivery = payload.get("delivery") if isinstance(payload.get("delivery"), dict) else {}
    driver = payload.get("driver") if isinstance(payload.get("driver"), dict) else {}
    event_id = next((payload[key] for key in ("eventId", "event_id", "id") if key in payload), None)
    booking_id = next((payload[key] for key in ("deliveryID", "delivery_id") if key in payload), delivery.get("id"))
    return {
        "event_id": event_id,
        "provider_delivery_id": booking_id,
        "status": payload.get("status", delivery.get("status", "")),
        "driver_name": driver.get("name"),
        "driver_phone": driver.get("phone"),
        "tracking_url": payload.get("trackingUrl") or payload.get("tracking_url"),
    }
