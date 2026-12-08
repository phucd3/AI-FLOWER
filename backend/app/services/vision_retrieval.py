"""Rank already eligible catalog rows using typed image attributes."""

import re
import unicodedata
from dataclasses import dataclass

from app.services.intent_model import FlowerVision


SPECIES = {
    "rose": "hoa hong", "tulip": "tulip", "carnation": "cam chuong", "sunflower": "huong duong",
    "baby_breath": "baby", "lily": "ly", "orchid": "lan", "chrysanthemum": "cuc", "peony": "mau don",
    "daisy": "cuc daisy", "dandelion": "bo cong anh",
}
SPECIES_ALIASES = {key: (value, key) for key, value in SPECIES.items()}
SPECIES_ALIASES["lily"] = ("ly", "lily", "lilies")
TONES = {"red": "do", "pink": "hong", "white": "trang", "yellow": "vang", "purple": "tim",
         "orange": "cam", "blue": "xanh", "green": "xanh"}

DISPLAY_SPECIES = {
    "rose": "hoa hồng", "tulip": "tulip", "carnation": "cẩm chướng", "sunflower": "hướng dương",
    "baby_breath": "baby", "lily": "ly", "orchid": "lan", "chrysanthemum": "cúc",
    "peony": "mẫu đơn", "daisy": "cúc daisy", "dandelion": "bồ công anh", "other": "loại khác",
}
DISPLAY_TONES = dict(zip(TONES, ("đỏ", "hồng", "trắng", "vàng", "tím", "cam", "xanh dương", "xanh lá")))
DISPLAY_STYLES = {"classic": "cổ điển", "modern": "hiện đại", "rustic": "mộc mạc", "minimal": "tối giản"}


def describe_vision(vision: FlowerVision, provider_label: str = "Gemini") -> str:
    species = ", ".join(dict.fromkeys(DISPLAY_SPECIES[value] for value in vision.species))
    tones = ", ".join(dict.fromkeys(DISPLAY_TONES[value] for value in vision.tones))
    parts = []
    if vision.primary_species:
        parts.append(f"hoa chính {DISPLAY_SPECIES[vision.primary_species]}")
    if species:
        parts.append(f"loại hoa {species}")
    if tones:
        parts.append(f"tông {tones}")
    if vision.style in DISPLAY_STYLES:
        parts.append(f"phong cách {DISPLAY_STYLES[vision.style]}")
    return provider_label + " nhận diện " + ", ".join(parts) + "." if parts else provider_label + " chưa xác định được thuộc tính cụ thể."


def normalized(value):
    text = unicodedata.normalize("NFD", (value or "").casefold().replace("đ", "d"))
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).split())


def whole_name(haystack, value):
    return bool(re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", haystack))


@dataclass(frozen=True)
class VisionCatalogMatch:
    product_id: int
    match_kind: str
    explanation: str


def _product_species(kind: str) -> list[str]:
    """Read declared flower_type in textual order; never guess from pink/name.

    Seller metadata is authoritative but may be incomplete. A secondary match
    is consequently disclosed, never described as an exact visual match.
    """
    found = []
    for species, aliases in SPECIES_ALIASES.items():
        positions = [match.start() for alias in aliases
                     if (match := re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", kind))]
        if positions:
            found.append((min(positions), -max(len(alias) for alias in aliases), species))
    found.sort()
    # Daisy is a more specific declared type than the generic cúc label.
    return [species for _, _, species in found if species != "chrysanthemum" or "cuc daisy" not in kind]


def rank_vision_matches(vision: FlowerVision, eligible_products, limit: int = 5) -> list[VisionCatalogMatch]:
    if vision.flowers_present != "yes" or vision.quality in {"blurred", "insufficient"}:
        return []
    species = {name for name in vision.species if name in SPECIES}
    if not species:
        return []
    primary = vision.primary_species
    tones = {TONES[color] for color in vision.tones}
    scores = []
    for product in eligible_products:
        kind, color = normalized(product.flower_type), normalized(product.color)
        declared = _product_species(kind)
        matching = species.intersection(declared)
        if not matching:
            continue
        # A primary-species match always precedes ANY color/secondary score.
        tier = (3 if declared and declared[0] == primary else 2 if primary in matching else 1) if primary else 1
        score = 3 * len(matching) + sum(whole_name(color, tone) for tone in tones)
        if vision.palette == "pastel" and whole_name(color, "pastel"):
            score += 1
        if primary and tier == 3:
            match = VisionCatalogMatch(product.id, "primary_species", "Cùng loại hoa chính theo mô tả sản phẩm; mẫu thực tế có thể khác ảnh.")
        elif primary and tier == 2:
            match = VisionCatalogMatch(product.id, "secondary_species", "Sản phẩm chỉ có loại hoa chính trong ảnh ở thành phần phụ; không phải mẫu trùng khớp.")
        else:
            match = VisionCatalogMatch(product.id, "related_species", "Có loại hoa liên quan theo mô tả; chưa xác nhận trùng hoa chính trong ảnh.")
        scores.append((tier, score, product.id, match))
    scores.sort(key=lambda row: (-row[0], -row[1], row[2]))
    return [row[3] for row in scores[:max(0, min(limit, 20))]]


def rank_vision_attributes(vision: FlowerVision, eligible_products, limit: int = 5) -> list[int]:
    return [match.product_id for match in rank_vision_matches(vision, eligible_products, limit)]
