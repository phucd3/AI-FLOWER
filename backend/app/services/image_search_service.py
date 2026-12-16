"""Local flower-colour analysis used by the Visual Search beta.

Deliberately provider-neutral: it needs no paid API key, and the whole module
can be swapped for a real Vision model without touching the HTTP contract.

Unlike the previous implementation (which averaged *every* pixel and let a
white studio background or the green foliage decide the answer) this version
looks only at saturated pixels, weights them by saturation/brightness and
reports several candidate colours plus a confidence score.
"""
import colorsys
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError


class ImageSearchError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message


MAX_IMAGE_BYTES = 8 * 1024 * 1024
SAMPLE_EDGE = 96
MAX_SAMPLES = 12000
MIN_SATURATION = 0.22
MIN_VALUE = 0.16
GREEN_PENALTY = 0.30
WHITE_RATIO = 0.06

HUE_RANGES = [
    (346, 360, "Đỏ"), (0, 14, "Đỏ"),
    (14, 34, "Cam"),
    (34, 70, "Vàng"),
    (70, 165, "Xanh"),
    (165, 255, "Xanh"),
    (255, 320, "Tím"),
    (320, 346, "Hồng"),
]

# Normalised (diacritic-free) keywords used to match a colour to product data.
COLOR_KEYWORDS = {
    "Đỏ": ["do", "hoa hong do", "red", "romance"],
    "Hồng": ["hong", "pink", "pastel"],
    "Cam": ["cam", "orange"],
    "Vàng": ["vang", "yellow", "huong duong"],
    "Trắng": ["trang", "white", "kem"],
    "Tím": ["tim", "purple", "lavender"],
    "Xanh": ["xanh", "green", "blue"],
}


def color_keywords(color: str) -> list[str]:
    return COLOR_KEYWORDS.get(color, [color.lower()])


def _validate(raw: bytes, content_type: str | None) -> None:
    if not content_type or not content_type.startswith("image/"):
        raise ImageSearchError("INVALID_MEDIA_TYPE", "Vui lòng tải lên một file ảnh.")
    if not raw:
        raise ImageSearchError("EMPTY_IMAGE", "Ảnh tải lên đang trống.")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ImageSearchError("IMAGE_TOO_LARGE", "Ảnh quá lớn. Vui lòng chọn ảnh dưới 8MB.")


def _hue_name(hue_degree: float) -> str:
    for start, end, name in HUE_RANGES:
        if start <= hue_degree < end:
            return name
    return "Đỏ"


def prepare_model_image(raw: bytes, content_type: str | None, *, max_edge: int = 768) -> bytes:
    """Decode a single evaluation image, strip metadata and bound provider input."""
    if not 1 <= max_edge <= 768:
        raise ValueError("Invalid model image size")
    _validate(raw, content_type)
    formats = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
    try:
        with Image.open(BytesIO(raw)) as source:
            if (source.format != formats.get(content_type) or source.format not in formats.values()
                    or getattr(source, "n_frames", 1) != 1 or getattr(source, "is_animated", False)
                    or source.width * source.height > 20_000_000):
                raise ValueError("Unsupported image")
            oriented = ImageOps.exif_transpose(source)
            oriented.thumbnail((max_edge, max_edge))
            # A fresh image preserves pixels only, including for PNG text chunks and EXIF.
            clean = Image.new("RGB", oriented.size, "white")
            rgba = oriented.convert("RGBA")
            clean.paste(rgba, mask=rgba.getchannel("A"))
            output = BytesIO()
            clean.save(output, format="JPEG", quality=82)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise ImageSearchError("INVALID_IMAGE", "Ảnh phải là JPEG, PNG hoặc WebP tĩnh và hợp lệ.") from None


def analyze_flower_palette(raw: bytes, content_type: str | None) -> dict:
    """Return the candidate flower colours of an image, ordered by weight."""
    _validate(raw, content_type)
    try:
        with Image.open(BytesIO(raw)) as source:
            if source.width * source.height > Image.MAX_IMAGE_PIXELS:
                raise ImageSearchError("IMAGE_TOO_LARGE", "Độ phân giải ảnh vượt quá giới hạn xử lý.")
            source.thumbnail((SAMPLE_EDGE, SAMPLE_EDGE))
            image = source.convert("RGB")
    except Image.DecompressionBombError:
        raise ImageSearchError("IMAGE_TOO_LARGE", "Độ phân giải ảnh vượt quá giới hạn xử lý.") from None
    except (UnidentifiedImageError, OSError, ValueError):
        raise ImageSearchError("INVALID_IMAGE", "Không đọc được ảnh. Vui lòng chọn ảnh hợp lệ.")
    # getdata() is deprecated in Pillow 12 and removed in Pillow 14.
    reader = getattr(image, "get_flattened_data", None) or image.getdata
    pixels = list(reader())[:MAX_SAMPLES]
    if not pixels:
        raise ImageSearchError("INVALID_IMAGE", "Không đọc được ảnh. Vui lòng chọn ảnh hợp lệ.")

    weights: dict[str, float] = {}
    colourful = 0
    brightness = 0.0
    for r, g, b in pixels:
        hue, saturation, value = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        brightness += value
        if saturation < MIN_SATURATION or value < MIN_VALUE:
            continue
        colourful += 1
        name = _hue_name(hue * 360)
        if name == "Đỏ" and value > 0.82 and saturation < 0.55:
            name = "Hồng"
        elif name == "Cam" and value > 0.85 and saturation < 0.4:
            name = "Vàng"
        weight = saturation * (0.35 + 0.65 * value)
        if name == "Xanh":
            weight *= GREEN_PENALTY
        weights[name] = weights.get(name, 0.0) + weight

    ratio = colourful / len(pixels)
    mean_value = brightness / len(pixels)
    if ratio < WHITE_RATIO:
        primary = "Trắng" if mean_value > 0.72 else None
        return {
            "primary": primary,
            "colors": [primary] if primary else [],
            "confidence": 0.35 if primary else 0.0,
            "colorful_ratio": round(ratio, 3),
            "reason": "ảnh gần như đơn sắc",
        }

    total = sum(weights.values()) or 1.0
    ranked = sorted(weights.items(), key=lambda item: item[1], reverse=True)
    # In a flower photo green means foliage or background: only report it as the
    # flower tone when no other colour was found at all.
    non_green = [item for item in ranked if item[0] != "Xanh"]
    if ranked[0][0] == "Xanh" and non_green:
        ranked = non_green + [item for item in ranked if item[0] == "Xanh"]
    primary, top_weight = ranked[0]
    return {
        "primary": primary,
        "colors": [name for name, weight in ranked[:3] if weight / total >= 0.15] or [primary],
        "confidence": round(min(0.99, top_weight / total), 3),
        "colorful_ratio": round(ratio, 3),
        "reason": "tông màu nổi bật trong ảnh",
    }


def analyze_flower_image(raw: bytes, content_type: str | None) -> str | None:
    """Backward-compatible helper returning only the dominant colour."""
    return analyze_flower_palette(raw, content_type)["primary"]


def validate_search_image(raw: bytes, content_type: str | None) -> dict:
    """Strict decoding/quality only; never infer flower presence from colors."""
    prepare_model_image(raw, content_type)
    with Image.open(BytesIO(raw)) as source:
        image=ImageOps.exif_transpose(source).convert('RGBA')
        width,height=image.size
        if min(width,height)<48:
            return {'status':'LOW_QUALITY_IMAGE','reason':'resolution_too_low'}
        stride=max(1,max(width,height)//128)
        pixels=image.load();grid=[]
        for y in range(0,height,stride):
            row=[]
            for x in range(0,width,stride):
                r,g,b,a=pixels[x,y];alpha=a/255
                row.append((.2126*r+.7152*g+.0722*b)*alpha+255*(1-alpha))
            grid.append(row)
        if len(grid)<3 or any(len(row)<3 for row in grid):
            return {'status':'LOW_QUALITY_IMAGE','reason':'insufficient_image_area'}
        values=[x for row in grid for x in row];mean=sum(values)/len(values)
        if sum((x-mean)**2 for x in values)/len(values)<1:
            return {'status':'LOW_QUALITY_IMAGE','reason':'insufficient_visual_detail'}
        lap=[grid[y][x-1]+grid[y][x+1]+grid[y-1][x]+grid[y+1][x]-4*grid[y][x]
             for y in range(1,len(grid)-1) for x in range(1,len(grid[y])-1)]
        mean=sum(lap)/len(lap)
        if sum((x-mean)**2 for x in lap)/len(lap)<=1.1:
            return {'status':'LOW_QUALITY_IMAGE','reason':'insufficient_sharpness'}
    return {'status':None,'reason':None}
