"""Validate personal contact details on writes. Historical reads stay unchanged."""

import re
import unicodedata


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
