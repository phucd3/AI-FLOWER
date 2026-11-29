"""Canonical VIETMAP address components. Delivery instructions are entered separately."""

import re
import unicodedata

WARD_PREFIX = re.compile(r"^(phường|xã|thị trấn|đặc khu)\s+", re.I)


def address_key(value: str) -> str:
    value = unicodedata.normalize("NFD", value.casefold().strip())
    value = "".join(char for char in value if unicodedata.category(char) != "Mn").replace("đ", "d")
    return re.sub(r"^(thanh pho|tinh|quan|huyen|thi xa|phuong|xa|thi tran|dac khu)\s+", "", value)


def address_parts(street: str, ward: str, district: str, city: str) -> tuple[str, str]:
    parts = [part.strip() for part in street.split(",") if part.strip()]
    known_regions = {address_key(part) for part in (city, district, ward) if part}
    if ward and address_key(ward) in {address_key(city), address_key(district)}:
        ward = ""
    if ward and not WARD_PREFIX.match(ward):
        explicit_ward = next((part for part in parts if WARD_PREFIX.match(part) and address_key(part) == address_key(ward)), None)
        ward = explicit_ward or f"phường {ward}"
    if not ward:
        ward = next((part for part in parts if WARD_PREFIX.match(part) and address_key(part) not in known_regions), "")
    if ward:
        known_regions.add(address_key(ward))
        ward = WARD_PREFIX.sub(lambda match: match.group(0).casefold(), ward)
    detail = []
    for part in parts:
        key = address_key(part)
        if key and key not in known_regions:
            detail.append(part)
            known_regions.add(key)
    return ", ".join(detail), ward
