import json
import math
import re
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

import jwt
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.academic_limits import limit_address_lookup
from app.auth import current_user
from app.config import settings
from app.models import User
from app.services.location_proof_service import issue_location_proof, proof_location_kind
from app.services.road_distance_service import RoadDistanceError
from app.services.vietmap_road_distance import (
    ACADEMIC_DAY_END_BUFFER_SECONDS,
    ACADEMIC_ROUTE_PAIRS,
    reserve_academic_provider_attempt,
)
from app.services.vietnamese_address import address_parts
from app.contact_validation import address_text

router = APIRouter(prefix="/locations")
MAX_RESPONSE_BYTES = 64 * 1024
# The provider also returns namespaced IDs (e.g. vm:ADDRESS:<opaque>).
# Keep the full ID for Place v4, which treats it as an opaque query value.
REF_ID_PATTERN = r"^(?:auto:|geocode:|vm:[A-Z_]{1,24}:)[a-zA-Z0-9_+/=-]{1,460}$"
ACADEMIC_REF_PREFIX = "academic:"
ACADEMIC_REF_AUDIENCE = "ai-flower:academic-vietmap-place"
ADDRESS_ENDPOINTS = frozenset({"autocomplete", "place", "reverse"})
ACADEMIC_ADDRESS_POINTS = frozenset(
    (float(pair[index]), float(pair[index + 1])) for pair in ACADEMIC_ROUTE_PAIRS for index in (0, 2)
)
REVERSE_AUTO_VERIFY_MAX_DISTANCE_KM = 0.05


class SearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=5, max_length=255)


class PlaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref_id: str = Field(max_length=960)

    @field_validator("ref_id")
    @classmethod
    def validate_reference(cls, value):
        academic = re.fullmatch(r"academic:[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", value)
        if not (re.fullmatch(REF_ID_PATTERN, value) or (settings.self_hosted_academic and academic)):
            raise ValueError("Invalid address reference")
        return value


class ReverseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)


class OwnerConfirmationIn(ReverseIn):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    address: str = Field(min_length=5, max_length=255)
    city: str = Field(min_length=2, max_length=100)
    district: str = Field(max_length=100)
    confirmed: bool = Field(strict=True)

    @field_validator('address', 'city', 'district')
    @classmethod
    def address_fields(cls, value, info):
        if info.field_name == 'district' and value and len(value) < 2:
            raise ValueError('Quận/huyện phải có ít nhất 2 ký tự hoặc để trống.')
        return address_text(value, required=info.field_name == 'address')


@router.post('/owner-confirmation')
def confirm_owner_location(payload: OwnerConfirmationIn, user: User = Depends(current_user)):
    """Record an explicit declaration, never label it as provider verification.

    No geocoder/provider request is made. Existing quote geofence, route-provider,
    ownership and signed/replay-proof checks still decide delivery eligibility.
    """
    kind = proof_location_kind(user.role)
    if settings.recovery_mode:
        raise HTTPException(503, 'Hệ thống đang bảo trì, chưa thể xác nhận vị trí.')
    if not payload.confirmed:
        raise HTTPException(422, 'Bạn cần kiểm tra địa chỉ và xác nhận ghim trước khi tiếp tục.')
    limit_address_lookup()
    location = SimpleNamespace(**payload.model_dump(exclude={'confirmed'}))
    evidence = json.dumps({'owner_id': user.id, 'kind': kind,
                           'address': location.address, 'city': location.city,
                           'district': location.district, 'latitude': location.latitude,
                           'longitude': location.longitude, 'confirmed': True},
                          ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return {**payload.model_dump(exclude={'confirmed'}),
            'location_verification_token': issue_location_proof(
                user, kind, location, 'OWNER_CONFIRMED', evidence),
            'verification_source': 'OWNER_CONFIRMED', 'needs_admin_review': False,
            'requires_user_confirmation': False,
            'notice': 'Vị trí do bạn xác nhận; điều kiện giao hàng vẫn được kiểm tra khi đặt đơn.'}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def lookup_key(user: User = Depends(current_user)) -> str:
    if user.role not in {"CUSTOMER", "SELLER"}:
        raise HTTPException(403, "Tài khoản không có quyền tìm địa chỉ.")
    key = settings.vietmap_address_api_key.get_secret_value().strip()
    if (settings.recovery_mode or not key
            or (settings.self_hosted_academic and not settings.academic_vietmap_address_available)):
        raise HTTPException(503, "Tìm kiếm địa chỉ hiện không khả dụng. Bạn có thể ghim trên bản đồ.")
    return key


def vietmap_lookup(path: str, key: str, params: dict):
    if path not in ADDRESS_ENDPOINTS:
        raise ValueError("Unsupported address endpoint")
    if settings.self_hosted_academic:
        if not settings.academic_vietmap_address_available:
            raise HTTPException(503, "Tìm kiếm địa chỉ hiện không khả dụng.")
        try:
            budgets = {
                "autocomplete": ("vietmap-autocomplete:academic", settings.academic_vietmap_autocomplete_daily_limit),
                "reverse": ("vietmap-reverse:academic", settings.academic_vietmap_reverse_daily_limit),
                # Place resolves the coordinate in checkout. Budget it with Geocode.
                "place": ("vietmap-geocode:academic", settings.academic_vietmap_geocode_daily_limit),
            }
            window_end = reserve_academic_provider_attempt(
                ("vietmap-address:academic", settings.academic_vietmap_address_daily_limit),
                budgets[path],
            )
        except RoadDistanceError as error:
            if error.code == "ROUTING_DAILY_QUOTA_EXCEEDED":
                raise HTTPException(429, "Đã hết lượt tìm địa chỉ học thuật hôm nay.") from None
            raise HTTPException(503, "Hiện không xác minh được hạn mức tìm địa chỉ.") from None
        opener = build_opener(ProxyHandler({}), NoRedirect())
    else:
        limit_address_lookup()
        opener = build_opener(NoRedirect())
    url = f"https://maps.vietmap.vn/api/{path}/v4?{urlencode({**params, 'apikey': key})}"
    if settings.self_hosted_academic and window_end - time.time() <= ACADEMIC_DAY_END_BUFFER_SECONDS:
        raise HTTPException(503, "Hiện không xác minh được hạn mức tìm địa chỉ.")
    try:
        with opener.open(url, timeout=4) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) <= MAX_RESPONSE_BYTES:
            return json.loads(raw)
    except (URLError, OSError, ValueError):
        pass
    raise HTTPException(503, "Tìm kiếm địa chỉ hiện không khả dụng. Bạn có thể ghim trên bản đồ.")


def clean_text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def academic_place_reference(user, provider_ref):
    return ACADEMIC_REF_PREFIX + jwt.encode(
        {"sub": str(user.id), "role": user.role, "ref": provider_ref, "aud": ACADEMIC_REF_AUDIENCE,
         "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        settings.jwt_secret.get_secret_value(), algorithm="HS256",
    )


def resolve_academic_place_reference(user, reference):
    try:
        if not reference.startswith(ACADEMIC_REF_PREFIX):
            raise ValueError
        claims = jwt.decode(reference.removeprefix(ACADEMIC_REF_PREFIX), settings.jwt_secret.get_secret_value(),
                            algorithms=["HS256"], audience=ACADEMIC_REF_AUDIENCE,
                            options={"require": ["sub", "role", "ref", "aud", "exp"]})
        if (claims["sub"] == str(user.id) and claims["role"] == user.role
                and isinstance(claims["ref"], str) and re.fullmatch(REF_ID_PATTERN, claims["ref"])):
            return claims["ref"]
    except (ValueError, jwt.InvalidTokenError):
        pass
    raise HTTPException(403, "Vui lòng chọn lại địa chỉ từ gợi ý học thuật.")


@router.post("/address-search")
def search_addresses(payload: SearchIn, user: User = Depends(current_user), key: str = Depends(lookup_key)):
    if settings.self_hosted_academic and payload.text not in settings.academic_vietmap_address_queries:
        raise HTTPException(403, "Chỉ tìm được địa chỉ mẫu đã duyệt trong môi trường học thuật.")
    results = vietmap_lookup("autocomplete", key, {"text": payload.text, "display_type": 2})
    if not isinstance(results, list):
        raise HTTPException(503, "Không thể tải kết quả tìm địa chỉ.")
    choices = {}
    for row in results:
        if not isinstance(row, dict):
            continue
        label = clean_text(row.get("display"), 255)
        ref_id = row.get("ref_id")
        if not isinstance(ref_id, str) or not re.fullmatch(REF_ID_PATTERN, ref_id):
            continue
        if label:
            reference = academic_place_reference(user, ref_id) if settings.self_hosted_academic else ref_id
            choices[ref_id] = {"ref_id": reference, "label": label}
        if len(choices) == 6:
            break
    return list(choices.values())


def coordinate(value, limit: int) -> float:
    if type(value) not in (int, float) or not -limit <= value <= limit or not math.isfinite(value):
        raise ValueError
    return round(value, 7)


def city_name(city: str) -> str:
    for prefix in ("thành phố ", "tỉnh "):
        if city.casefold().startswith(prefix):
            return city[len(prefix):]
    return city


def provider_location(street, ward, district, city, latitude, longitude):
    street, ward = address_parts(street, ward, district, city)
    return {"address": ", ".join(filter(None, (street, ward)))[:255],
            "street_detail": street, "ward": ward, "city": city, "district": district,
            "latitude": latitude, "longitude": longitude}


@router.post("/address-place")
def resolve_address(payload: PlaceIn, user: User = Depends(current_user), key: str = Depends(lookup_key)):
    reference = resolve_academic_place_reference(user, payload.ref_id) if settings.self_hosted_academic else payload.ref_id
    row = vietmap_lookup("place", key, {"refid": reference})
    if isinstance(row, dict):
        street = clean_text(row.get("address"), 255) or " ".join(filter(None, (
            clean_text(row.get("hs_num"), 40), clean_text(row.get("street"), 180),
        )))
        ward = clean_text(row.get("ward"), 100)
        city = city_name(clean_text(row.get("city"), 100))
        district = clean_text(row.get("district"), 100)
        try:
            latitude, longitude = coordinate(row.get("lat"), 90), coordinate(row.get("lng"), 180)
        except ValueError:
            pass
        else:
            if city and (street or ward or district):
                if settings.self_hosted_academic and (latitude, longitude) not in ACADEMIC_ADDRESS_POINTS:
                    raise HTTPException(409, "Tọa độ trả về nằm ngoài các điểm giao học thuật đã duyệt.")
                result = provider_location(street or clean_text(row.get("display"), 255),
                                           ward, district, city, latitude, longitude)
                if not result["street_detail"] or reference.startswith(("vm:WARD:", "vm:DIST:", "vm:CITY:", "vm:STREET:")):
                    result.update(location_verification_token=None, verification_source=None,
                                  needs_admin_review=True, requires_user_confirmation=True)
                    return result
                proof_subject = SimpleNamespace(**result)
                result["location_verification_token"] = issue_location_proof(
                    user, proof_location_kind(user.role), proof_subject, "VIETMAP_PLACE_V4", reference, provider_pin=True,
                )
                result["verification_source"] = "VIETMAP_PLACE_V4"
                result["needs_admin_review"] = False
                result["requires_user_confirmation"] = True
                return result
    raise HTTPException(503, "Chưa xác định được vị trí. Bạn có thể ghim trên bản đồ.")


def _boundary(row: dict, level: int) -> str:
    boundaries = row.get("boundaries")
    if isinstance(boundaries, list):
        for item in boundaries:
            if isinstance(item, dict) and item.get("type") == level:
                return clean_text(item.get("full_name") or item.get("name"), 100)
    return ""


@router.post("/address-reverse")
def reverse_address(payload: ReverseIn, user: User = Depends(current_user), key: str = Depends(lookup_key)):
    latitude, longitude = round(payload.latitude, 7), round(payload.longitude, 7)
    if settings.self_hosted_academic and (latitude, longitude) not in ACADEMIC_ADDRESS_POINTS:
        raise HTTPException(403, "Chỉ xác minh được ghim tại các điểm giao học thuật đã duyệt.")
    rows = vietmap_lookup("reverse", key, {"lat": latitude, "lng": longitude, "display_type": 2})
    if not isinstance(rows, list) or not rows:
        raise HTTPException(503, "Chưa tìm được địa chỉ gần ghim. Bạn có thể nhập địa chỉ hoặc điều chỉnh vị trí.")
    row = next((item for item in rows if isinstance(item, dict)), None)
    if row is None:
        raise HTTPException(503, "Chưa tìm được địa chỉ gần ghim. Bạn có thể nhập địa chỉ hoặc điều chỉnh vị trí.")
    city = city_name(_boundary(row, 0) or clean_text(row.get("city"), 100))
    district = _boundary(row, 1) or clean_text(row.get("district"), 100)
    ward = _boundary(row, 2) or clean_text(row.get("ward"), 100)
    street = clean_text(row.get("name") or row.get("address") or row.get("display"), 255)
    if not city or not (street or ward or district):
        raise HTTPException(503, "Kết quả bản đồ chưa đủ địa chỉ. Hãy sửa địa chỉ trước khi lưu.")

    distance = row.get("distance")
    try:
        # Reverse v4 distance is in km. A 250 m tolerance is too broad for a
        # delivery entrance; keep automatic verification within 50 m and make
        # the recipient explicitly confirm the displayed address/pin.
        close_enough = not isinstance(distance, bool) and 0 <= float(distance) <= REVERSE_AUTO_VERIFY_MAX_DISTANCE_KM
    except (TypeError, ValueError):
        close_enough = False
    result = provider_location(street, ward, district, city, latitude, longitude)
    result.update(verification_source="VIETMAP_REVERSE_V4" if close_enough else None,
                  needs_admin_review=not close_enough, requires_user_confirmation=True,
                  location_verification_token=None)
    if close_enough:
        evidence = json.dumps({"ref_id": row.get("ref_id"), "display": row.get("display"),
                               "distance": float(distance)}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        result["location_verification_token"] = issue_location_proof(
            user, proof_location_kind(user.role), SimpleNamespace(**result), "VIETMAP_REVERSE_V4", evidence, provider_pin=True,
        )
    return result
