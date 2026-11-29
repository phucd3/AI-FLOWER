from math import asin, cos, isfinite, radians, sin, sqrt

EARTH_RADIUS_METERS = 6_371_008.8
DELIVERY_PHOTO_MIN_DISTANCE_METERS = 1_000
RECIPIENT_PHOTO_RADIUS_METERS = 150


class GeofenceValidationError(ValueError):
    pass


def validate_coordinates(latitude, longitude, label: str) -> tuple[float, float]:
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError, OverflowError):
        raise GeofenceValidationError(f"Thiếu hoặc sai tọa độ GPS {label}.") from None
    if not isfinite(lat) or not isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise GeofenceValidationError(f"Tọa độ GPS {label} không hợp lệ.")
    return lat, lon


def haversine_distance_meters(latitude_a, longitude_a, latitude_b, longitude_b, *, destination_label="shop") -> float:
    lat1, lon1 = validate_coordinates(latitude_a, longitude_a, "tài xế")
    lat2, lon2 = validate_coordinates(latitude_b, longitude_b, destination_label)
    delta_lat = radians(lat2 - lat1)
    delta_lon = radians(lon2 - lon1)
    hav = sin(delta_lat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(delta_lon / 2) ** 2
    return 2 * EARTH_RADIUS_METERS * asin(sqrt(min(1.0, hav)))


def require_recipient_proximity(distance_meters: float) -> None:
    if distance_meters > RECIPIENT_PHOTO_RADIUS_METERS:
        raise GeofenceValidationError(
            f"GPS cách điểm giao {round(distance_meters)} m. "
            f"Hãy đến trong phạm vi {RECIPIENT_PHOTO_RADIUS_METERS} m rồi cập nhật GPS."
        )


def require_minimum_distance(distance_meters: float) -> None:
    if distance_meters < DELIVERY_PHOTO_MIN_DISTANCE_METERS:
        raise GeofenceValidationError(
            "Cần cách điểm nhận hàng ít nhất 1 km mới được tải ảnh giao hàng hoặc xác nhận hoàn tất."
        )
