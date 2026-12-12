"""Validate personal contact details on writes. Historical reads stay unchanged."""

import re
import unicodedata


def address_text(value, *, required=False):
    """Validate the effective address without changing signed location data."""
    if value is None and not required:
        return value
    if not isinstance(value, str) or any(unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("Địa chỉ không được chứa ký tự điều khiển hoặc ký tự ẩn.")
    if required and (len(value.strip()) < 5 or len(value) > 255):
        raise ValueError("Địa chỉ cần từ 5 đến 255 ký tự, không tính khoảng trắng ở hai đầu khi kiểm tra độ dài tối thiểu.")
    return value


def _spaces(value):
    if not isinstance(value, str):
        raise ValueError("Vui lòng nhập văn bản.")
    return "".join(" " if unicodedata.category(char) == "Zs" else char for char in unicodedata.normalize("NFC", value))


def person_name(value):
    message = "Họ tên phải có từ 2 đến 120 ký tự, gồm chữ cái và dấu phân cách hợp lệ."
    compact = " ".join(part for part in _spaces(value).split(" ") if part)
    if not 2 <= len(compact) <= 120:
        raise ValueError(message)
    needs_letter = True
    for char in compact:
        category = unicodedata.category(char)[0]
        if category == "L":
            needs_letter = False
        elif needs_letter:
            raise ValueError(message)
        elif char in " -‐‑'’":
            needs_letter = True
        elif category != "M":
            raise ValueError(message)
    if needs_letter:
        raise ValueError(message)
    return compact


def contact_phone(value):
    message = "Số điện thoại cần là số Việt Nam hợp lệ hoặc có mã quốc gia bắt đầu bằng +."
    raw = _spaces(value).strip(" ")
    if len(raw) > 30 or not re.fullmatch(r"\+?[0-9]+(?:[ -]+[0-9]+)*", raw):
        raise ValueError(message)
    number = raw.replace(" ", "").replace("-", "")
    if number.startswith("+84"):
        number = "0" + number[3:]
    if re.fullmatch(r"0(?:[35789][0-9]{8}|2[0-9]{9})", number) or re.fullmatch(r"\+[1-9][0-9]{7,14}", number):
        return number
    raise ValueError(message)
