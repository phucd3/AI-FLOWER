"""Read-only Assistant helpers: distinguish gift occasions and order budgets.

These helpers do not compute checkout quotes or change inventory/payment state.
"""
from datetime import date
from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata


_NUMERIC_DATE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{4}))?\b")
WOMENS_DAY = (8, 3)
MATERIAL_LABELS = {"WAX": "hoa sáp", "FRESH": "hoa tươi"}
_MATERIAL = re.compile(r"\b(?:hoa(?:\s+(?:hong|tulip|ly|cuc|lan))?|chat lieu)\s+(sap|tuoi)\b")
_MATERIAL_CODE = {"sap": "WAX", "tuoi": "FRESH"}
_MATERIAL_RESET = re.compile(r"\b(?:chat lieu nao cung duoc|khong quan trong chat lieu|bo yeu cau chat lieu)\b")
_MATERIAL_NEGATION = re.compile(r"\b(?:khong(?: can| muon| lay| chon| dung| thich)?|tranh|bo)\s*$")
_MATERIAL_SOFT = re.compile(r"\b(?:uu tien|thich|neu co|tot nhat la)\s*$")
_MATERIAL_ALTERNATIVE = re.compile(r"^\s*(?:(?:thi|cung|van)\s+)?(?:duoc|ok)\b")
_TOTAL_BUDGET = re.compile(
    r"\b(?:ca don|tat ca)\b|\btong(?=\s*(?:<=|>=)|\s+(?:\d|"
    r"(?:tien|gia|chi phi|cong|ngan sach|duoi|tren|toi da|khong qua|dung qua|"
    r"thap hon|cao hon|it nhat|tu|max|khoang|tam)\b))"
)


def _normalized(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", value.casefold().replace("đ", "d"))
                   if unicodedata.category(c) != "Mn")


@dataclass(frozen=True)
class MaterialIntent:
    required: frozenset[str] = frozenset()
    excluded: frozenset[str] = frozenset()
    preferred: str | None = None

    def allows(self, material: str | None) -> bool:
        return material not in self.excluded and (not self.required or material in self.required)

    def missing_reply(self) -> str:
        if self.required:
            label = " hoặc ".join(MATERIAL_LABELS[item] for item in sorted(self.required))
            return f"Mình chưa tìm thấy mẫu {label} đáp ứng yêu cầu về chất liệu và các điều kiện đã chọn."
        return "Mình chưa tìm thấy mẫu đáp ứng yêu cầu loại trừ chất liệu và các điều kiện đã chọn."


def material_intent(turns: list[str]) -> MaterialIntent:
    """Keep the latest explicit user choice across follow-ups without trusting model text."""
    intent = MaterialIntent()
    for turn in turns:
        normalized = _normalized(turn)
        if _MATERIAL_RESET.search(normalized):
            intent = MaterialIntent()
        required, excluded = set(), set()
        preferred = None
        mentions = list(_MATERIAL.finditer(normalized))
        for i, match in enumerate(mentions):
            before = normalized[mentions[i - 1].end() if i else 0:match.start()]
            after = normalized[match.end():mentions[i + 1].start() if i + 1 < len(mentions) else None]
            code = _MATERIAL_CODE[match.group(1)]
            if _MATERIAL_NEGATION.search(before):
                excluded.add(code)
            elif _MATERIAL_SOFT.search(before):
                preferred = code
            elif not _MATERIAL_ALTERNATIVE.match(after):
                required.add(code)
        if mentions:
            intent = MaterialIntent(frozenset(required), frozenset(excluded), preferred)
    return intent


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
