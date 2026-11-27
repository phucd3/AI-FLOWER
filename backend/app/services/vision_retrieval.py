"""Rank already eligible catalog rows using typed image attributes."""

import re
import unicodedata

from app.services.intent_model import FlowerVision


SPECIES = {
    "rose": "hoa hong", "tulip": "tulip", "carnation": "cam chuong", "sunflower": "huong duong",
    "baby_breath": "baby", "lily": "ly", "orchid": "lan", "chrysanthemum": "cuc", "peony": "mau don",
}
TONES = {"red": "do", "pink": "hong", "white": "trang", "yellow": "vang", "purple": "tim",
         "orange": "cam", "blue": "xanh", "green": "xanh"}

DISPLAY_SPECIES = {
    "rose": "hoa hồng", "tulip": "tulip", "carnation": "cẩm chướng", "sunflower": "hướng dương",
    "baby_breath": "baby", "lily": "ly", "orchid": "lan", "chrysanthemum": "cúc",
    "peony": "mẫu đơn", "daisy": "cúc daisy", "dandelion": "bồ công anh", "other": "loại khác",
}
DISPLAY_TONES = dict(zip(TONES, ("đỏ", "hồng", "trắng", "vàng", "tím", "cam", "xanh dương", "xanh lá")))
DISPLAY_STYLES = {"classic": "cổ điển", "modern": "hiện đại", "rustic": "mộc mạc", "minimal": "tối giản"}


def describe_vision(vision: FlowerVision) -> str:
    species = ", ".join(dict.fromkeys(DISPLAY_SPECIES[value] for value in vision.species))
    tones = ", ".join(dict.fromkeys(DISPLAY_TONES[value] for value in vision.tones))
    parts = []
    if species:
        parts.append(f"loại hoa {species}")
    if tones:
        parts.append(f"tông {tones}")
    if vision.style in DISPLAY_STYLES:
        parts.append(f"phong cách {DISPLAY_STYLES[vision.style]}")
    return "Gemini nhận diện " + ", ".join(parts) + "." if parts else "Gemini chưa xác định được thuộc tính cụ thể."


def normalized(value):
    text = unicodedata.normalize("NFD", (value or "").casefold().replace("đ", "d"))
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).split())


def whole_name(haystack, value):
    return bool(re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", haystack))


def rank_vision_attributes(vision: FlowerVision, eligible_products, limit: int = 5) -> list[int]:
    if vision.flowers_present != "yes":
        return []
    species = {SPECIES[name] for name in vision.species if name in SPECIES}
    if not species:
        return []
    tones = {TONES[color] for color in vision.tones}
    scores = []
    for product in eligible_products:
        kind, color = normalized(product.flower_type), normalized(product.color)
        matches = sum(whole_name(kind, flower) for flower in species)
        if not matches:
            continue
        score = 3 * matches + sum(whole_name(color, tone) for tone in tones)
        if vision.palette == "pastel" and whole_name(color, "pastel"):
            score += 1
        scores.append((score, product.id))
    scores.sort(key=lambda pair: (-pair[0], pair[1]))
    return [id_ for _, id_ in scores[:max(0, min(limit, 20))]]
