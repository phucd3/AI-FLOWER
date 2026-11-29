import json
import math
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, build_opener

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.academic_limits import limit_address_lookup
from app.auth import current_user
from app.config import settings
from app.models import User

router = APIRouter(prefix="/locations")
MAX_RESPONSE_BYTES = 64 * 1024
REF_ID_PATTERN = r"^(auto|geocode):[a-zA-Z0-9_+/=-]{1,460}$"


class SearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=5, max_length=255)


class PlaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref_id: str = Field(pattern=REF_ID_PATTERN)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def lookup_key(user: User = Depends(current_user)) -> str:
    if user.role not in {"CUSTOMER", "SELLER"}:
        raise HTTPException(403, "Tài khoản không có quyền tìm địa chỉ.")
    key = settings.vietmap_address_api_key.get_secret_value().strip()
    if settings.recovery_mode or not key:
        raise HTTPException(503, "Tìm kiếm địa chỉ hiện không khả dụng. Bạn có thể ghim trên bản đồ.")
    return key


def vietmap_lookup(path: str, key: str, params: dict):
    limit_address_lookup()
    url = f"https://maps.vietmap.vn/api/{path}/v4?{urlencode({**params, 'apikey': key})}"
    try:
        with build_opener(NoRedirect()).open(url, timeout=4) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) <= MAX_RESPONSE_BYTES:
            return json.loads(raw)
    except (URLError, OSError, ValueError):
        pass
    raise HTTPException(503, "Tìm kiếm địa chỉ hiện không khả dụng. Bạn có thể ghim trên bản đồ.")


def clean_text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


@router.post("/address-search")
def search_addresses(payload: SearchIn, key: str = Depends(lookup_key)):
    results = vietmap_lookup("autocomplete", key, {"text": payload.text, "display_type": 2})
    if not isinstance(results, list):
        raise HTTPException(503, "Không thể tải kết quả tìm địa chỉ.")
    choices = {}
    for row in results:
        if not isinstance(row, dict):
            continue
        label = clean_text(row.get("display"), 255)
        try:
            ref_id = PlaceIn(ref_id=row.get("ref_id")).ref_id
        except ValueError:
            continue
        if label:
            choices[ref_id] = {"ref_id": ref_id, "label": label}
        if len(choices) == 6:
            break
    return list(choices.values())


def coordinate(value, limit: int) -> float:
    if type(value) not in (int, float) or not -limit <= value <= limit or not math.isfinite(value):
        raise ValueError
    return round(value, 7)


@router.post("/address-place")
def resolve_address(payload: PlaceIn, key: str = Depends(lookup_key)):
    row = vietmap_lookup("place", key, {"refid": payload.ref_id})
    if isinstance(row, dict):
        street = clean_text(row.get("address"), 255)
        ward = clean_text(row.get("ward"), 100)
        address = ", ".join(part for part in (street, ward) if part)[:255] if street else clean_text(row.get("display"), 255)
        city = clean_text(row.get("city"), 100)
        for prefix in ("thành phố ", "tỉnh "):
            if city.casefold().startswith(prefix):
                city = city[len(prefix):]
                break
        try:
            latitude, longitude = coordinate(row.get("lat"), 90), coordinate(row.get("lng"), 180)
        except ValueError:
            pass
        else:
            if address and city:
                return {"address": address, "city": city,
                        "district": clean_text(row.get("district"), 100),
                        "latitude": latitude, "longitude": longitude}
    raise HTTPException(503, "Chưa xác định được vị trí. Bạn có thể ghim trên bản đồ.")
