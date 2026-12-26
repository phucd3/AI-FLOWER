"""Read-only Assistant helpers: distinguish gift occasions and order budgets.

These helpers do not compute checkout quotes or change inventory/payment state.
"""
from datetime import date
from decimal import Decimal
import re
import unicodedata


_NUMERIC_DATE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{4}))?\b")
WOMENS_DAY = (8, 3)
_TOTAL_BUDGET = re.compile(
    r"\b(?:ca don|tat ca)\b|\btong(?=\s*(?:<=|>=)|\s+(?:\d|"
    r"(?:tien|gia|chi phi|cong|ngan sach|duoi|tren|toi da|khong qua|dung qua|"
    r"thap hon|cao hon|it nhat|tu|max|khoang|tam)\b))"
)


def _normalized(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", value.casefold().replace("đ", "d"))
                   if unicodedata.category(c) != "Mn")


def _money_suffix(text: str) -> bool:
    return bool(re.match(r"\s*(?:tram\s+(?:nghin|ngan)|nghin|ngan|trieu|tr|k|m|vnd|dong|d)(?!\w)|\s*₫", _normalized(text)))


def without_numeric_dates(text: str) -> str:
    """Ignore dates, preserving short hyphenated price ranges (10-12 nghìn)."""
    return _NUMERIC_DATE.sub(
        lambda m: m[0] if _money_suffix(text[m.end():]) else " ", text,
    )


def _occasion_date(text: str, match: re.Match) -> bool:
    prefix = text[:match.start()].rstrip(" \t:–—-")
    return bool(re.search(r"\b(?:dip|le|mung|ky niem)(?:\s+ngay)?$", _normalized(prefix))
                or re.search(r"\bnhân\s+ngày$", prefix.casefold()))


def womens_day_occasion(text: str) -> bool:
    if re.search(r"\bquoc te phu nu\b", _normalized(text)):
        return True
    return any((int(match[1]), int(match[2])) == WOMENS_DAY and _occasion_date(text, match)
               and not _money_suffix(text[match.end():]) for match in _NUMERIC_DATE.finditer(text))


def numeric_delivery_date(text: str, today: date, *, gift_days: set[tuple[int, int]] | None = None) -> date | None:
    """Last valid numeric date, excluding explicit gift-occasion mentions.

    Keep the existing current-year convention for explicit delivery dates; do
    not silently roll a past date forward. 'nhân ngày' is not 'nhận ngày'.
    """
    result = None
    for match in _NUMERIC_DATE.finditer(text):
        if _money_suffix(text[match.end():]):
            continue
        day, month = int(match[1]), int(match[2])
        prefix = _normalized(text[:match.start()].rstrip(" \t:–—-"))
        explicit_delivery = re.search(r"\b(?:giao|nhan)\s+(?:dung\s+|vao\s+)?dip(?:\s+ngay)?$", prefix)
        if ((gift_days is None or (day, month) in gift_days)
                and _occasion_date(text, match) and not explicit_delivery):
            continue
        try:
            result = date(int(match[3] or today.year), month, day)
        except ValueError:
            continue
    return result


def budget_scope(text: str) -> str | None:
    """Identify explicit total vs unit wording without treating bouquet sizes as prices."""
    normalized = _normalized(text)
    total = bool(_TOTAL_BUDGET.search(normalized))
    unit = r"(?:bong|canh|bo|san pham|sp|cai)"
    per_unit = (re.search(rf"\b(?:gia|ngan sach)\s+(?:moi|mot)\s+{unit}\b", normalized)
            or re.search(rf"\bmoi\s+{unit}\s+(?:gia|duoi|tren|toi da|khong qua|khoang|tam)\b", normalized)
            or re.search(rf"(?:\d|k|nghin|ngan|dong|d)\s*/\s*{unit}\b", normalized))
    if total and per_unit:
        return "ambiguous"
    if total:
        return "order_total"
    if per_unit:
        return "explicit_unit"
    return None


def budget_price(unit_price, order_quantity: int, *, order_total: bool) -> Decimal:
    """Compare the merchandise subtotal for the selected sellable pack/count.

    Quantity is the number of SKU packs, not the requested stem count. Do not
    add estimated shipping, vouchers or tax to this discovery-only calculation.
    """
    if type(order_quantity) is not int or order_quantity < 1:
        raise ValueError("Expected a positive integer sellable quantity")
    amount = Decimal(str(unit_price))
    if not amount.is_finite() or amount < 0:
        raise ValueError("Invalid catalog price")
    return amount * (order_quantity if order_total else 1)
