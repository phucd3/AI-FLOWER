"""Conservative quantity and sellable-variant parsing for AI discovery.

This module intentionally does not infer inventory units from semantic similarity
or from an unnamed/default variant. Variant names must state their flower count or
sellable unit before a quantity request can be verified.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata


def _normalize(text: str) -> str:
    value = unicodedata.normalize("NFD", text.casefold())
    value = "".join(ch for ch in value if unicodedata.category(ch) != "Mn")
    return value.replace("đ", "d")


@dataclass(frozen=True)
class QuantityRequirement:
    quantity: int | None
    unit: str | None
    stems_per_bouquet: int | None = None
    status: str = "NOT_SPECIFIED"
    unit_was_explicit: bool = False


@dataclass(frozen=True)
class VariantQuantityMatch:
    variant: object
    order_quantity: int
    stems_per_variant: int | None


def parse_quantity_requirement(text: str) -> QuantityRequirement:
    """Parse explicit Vietnamese item, bouquet, or stem quantities.

    Supported quantities stay separate from currency/date parsing. A bare number
    after an order verb is marked ambiguous rather than treated as an order size.
    """
    normalized = _normalize(text)

    bouquet_each = re.search(
        r"(?<!\d)(\d+)\s*bo(?:\s+hoa)?\s*,?\s*moi\s*bo\s*(\d+)\s*(?:bong(?:\s+hoa)?|canh|stems?)\b",
        normalized,
    )
    if bouquet_each:
        count, stems = map(int, bouquet_each.groups())
        if count > 0 and stems > 0:
            return QuantityRequirement(count, "bouquets", stems, "CLEAR", True)

    stem_count = re.search(
        r"(?<!\d)(\d+)\s*(bong(?:\s+hoa)?|canh|stems?)\b",
        normalized,
    )
    if stem_count:
        count = int(stem_count.group(1))
        if count > 0:
            return QuantityRequirement(count, "stems", None, "CLEAR", True)

    # “30 hoa hồng” names individual flowers without spelling out “bông”. Keep
    # that count in stems, but only a variant with an explicit stem count can
    # establish how many sellable variant units it represents.
    flower_count = re.search(
        r"(?<!\d)(\d+)\s+hoa\s+(?:hong|huong\s+duong|tulip|baby|ly|lan|cuc|cam\s+tu\s+cau)\b",
        normalized,
    )
    if flower_count:
        count = int(flower_count.group(1))
        if count > 0:
            return QuantityRequirement(count, "stems", None, "CLEAR", False)

    bouquet_count = re.search(r"(?<!\d)(\d+)\s*bo(?:\s+hoa)?\b", normalized)
    if bouquet_count:
        count = int(bouquet_count.group(1))
        if count > 0:
            return QuantityRequirement(count, "bouquets", None, "CLEAR", True)

    product_count = re.search(r"(?<!\d)(\d+)\s*(?:san\s+pham|sp|items?)\b", normalized)
    if product_count:
        count = int(product_count.group(1))
        if count > 0:
            return QuantityRequirement(count, "items", None, "CLEAR", True)

    # A number that is clearly presented as a requested count but has no unit
    # must not be silently interpreted as bouquets, stems, or variant units.
    unclear = re.search(r"\b(?:mua|dat|can|so\s+luong)\s+(\d{1,4})\b", normalized)
    if unclear and not re.search(r"\b(?:k|nghin|ngan|trieu|dong)\b", normalized):
        count = int(unclear.group(1))
        if count > 0:
            return QuantityRequirement(count, None, None, "UNIT_UNCLEAR", False)

    return QuantityRequirement(None, None, None, "NOT_SPECIFIED", False)


def _variant_stem_count(name: str) -> int | None:
    normalized = _normalize(name)
    match = re.search(r"(?<!\d)(\d+)\s*(?:bong(?:\s+hoa)?|canh|stems?)\b", normalized)
    if not match:
        return None
    count = int(match.group(1))
    return count if count > 0 else None


def match_quantity_variants(
    variants: list[object], requirement: QuantityRequirement,
) -> list[VariantQuantityMatch]:
    """Return only variants whose declared unit/pack can satisfy the request.

    A stem request can be fulfilled by exact-size or whole-multiple stem packs;
    the returned order quantity is the number of sellable packs. A bouquet request
    with per-bouquet stem count requires that exact pack size. Generic variants
    such as “Tiêu chuẩn” are deliberately not treated as a unit conversion.
    """
    if requirement.status != "CLEAR" or requirement.quantity is None:
        return []

    matches: list[VariantQuantityMatch] = []
    for variant in variants:
        if not getattr(variant, "is_active", True):
            continue
        name = str(getattr(variant, "name", "") or "")
        stems = _variant_stem_count(name)
        if requirement.unit == "stems":
            if stems is None or requirement.quantity % stems:
                continue
            matches.append(VariantQuantityMatch(variant, requirement.quantity // stems, stems))
        elif requirement.unit == "bouquets":
            if requirement.stems_per_bouquet is not None:
                if stems != requirement.stems_per_bouquet:
                    continue
                matches.append(VariantQuantityMatch(variant, requirement.quantity, stems))
            else:
                normalized = _normalize(name)
                if "bo" in normalized.split() or "bouquet" in normalized.split():
                    matches.append(VariantQuantityMatch(variant, requirement.quantity, stems))
        elif requirement.unit == "items":
            normalized = _normalize(name)
            if any(token in normalized.split() for token in ("san", "pham", "sp", "item")):
                matches.append(VariantQuantityMatch(variant, requirement.quantity, stems))

    # Prefer a direct pack-size match, then the fewest packs; ties are stable by
    # variant id so the same request cannot switch options nondeterministically.
    matches.sort(key=lambda item: (
        item.stems_per_variant != requirement.quantity if requirement.unit == "stems" else False,
        item.order_quantity,
        getattr(item.variant, "id", 0) or 0,
    ))
    return matches
