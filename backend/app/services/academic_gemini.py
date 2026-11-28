"""Controlled Gemini inputs for the Academic demo."""

from collections import deque
from functools import lru_cache
from hashlib import sha256
from threading import Lock
from time import monotonic

from app.config import settings
from app.services.intent_model import GeminiIntentProvider, IntentModelError, IntentQuotaError, SellerProductFacts


DEMO_SHOP = "ACADEMIC-FLOWERS"
DEMO_DOCUMENTS = {
    "DEMO-ROSE": "Bó hoa hồng đỏ Academic, dùng làm quà tặng",
    "DEMO-TULIP": "Bó tulip hồng Academic, dùng làm quà tặng",
}
FLOWERS = frozenset({"Hoa hồng", "Tulip", "Cẩm chướng", "Hướng dương", "Baby", "Ly", "Lan", "Cúc", "Mẫu đơn"})
COLORS = frozenset({"Đỏ", "Trắng", "Hồng", "Vàng", "Tím", "Xanh", "Pastel"})
OCCASIONS = frozenset({"Sinh nhật", "Tặng mẹ", "Tốt nghiệp", "Khai trương", "Cưới", "Tình yêu"})
REVIEWED_IMAGES = frozenset({
    "a8bdad72dc86e55719f73fd43f7e2c1ad82bc61cde26277c2b7bb756b95aba81",
    "0edda124f1552d11797598164ea839d65bd476ae3fb33807dc7e52bf96f81ff4",
})
MODEL = "gemini-3.1-flash-lite"


def controlled_query(context):
    attributes = tuple(value for key, allowed in (
        ("flower_type", FLOWERS), ("color", COLORS), ("occasion", OCCASIONS),
    ) if (value := context.get(key)) in allowed)
    return "Tìm bó hoa " + " ".join(attributes) if attributes else ""


def controlled_document(product):
    if product.shop.code != DEMO_SHOP:
        return None
    matches = {variant.sku for variant in product.variants if variant.is_active and variant.sku in DEMO_DOCUMENTS}
    return DEMO_DOCUMENTS[next(iter(matches))] if len(matches) == 1 else None


def controlled_commercial_document(product):
    if product.flower_type not in FLOWERS or product.color not in COLORS:
        return None
    attributes = [product.flower_type, product.color]
    if product.occasion in OCCASIONS:
        attributes.append(product.occasion)
    return "Bó hoa " + " ".join(attributes)


class GenerationBudget:
    """Keep a single-process rolling day/minute budget for all three generation flags."""

    def __init__(self):
        self.lock = Lock()
        self.calls = deque()
        self.failures = 0
        self.blocked_until = 0
        self.in_flight = False

    def reserve(self):
        now = monotonic()
        with self.lock:
            while self.calls and self.calls[0] <= now - 86400:
                self.calls.popleft()
            minute = min(settings.ai_gemini_generation_rpm, settings.ai_gemini_generation_input_tpm // 4096)
            if (self.in_flight or now < self.blocked_until or len(self.calls) >= settings.ai_gemini_generation_rpd
                    or sum(timestamp > now - 60 for timestamp in self.calls) >= minute):
                return False
            self.calls.append(now)
            self.in_flight = True
            return True

    def finish(self, error):
        with self.lock:
            self.in_flight = False
            if isinstance(error, IntentQuotaError):
                self.blocked_until = monotonic() + max(60, error.retry_after_seconds or 0)
                self.failures = 0
                return
            if isinstance(error, IntentModelError) and error.http_status == 503 and error.retry_after_seconds:
                self.blocked_until = monotonic() + error.retry_after_seconds
            self.failures = self.failures + 1 if error else 0
            if self.failures >= 3:
                self.blocked_until = max(self.blocked_until, monotonic() + 60)
                self.failures = 0


GENERATION_BUDGET = GenerationBudget()


@lru_cache(maxsize=64)
def _generate(mode, *values):
    if not GENERATION_BUDGET.reserve():
        raise IntentModelError("Academic generation budget unavailable")
    error = None
    try:
        provider = GeminiIntentProvider(MODEL, settings.ai_gemini_api_key.get_secret_value(),
                                        timeout_seconds=4, vision_timeout_seconds=5, vision_max_edge=448)
        if mode == "vision":
            return provider.analyze_evaluation_image(*values)
        if mode == "card":
            return provider.draft_evaluation_card_message(*values).message
        if mode == "seller":
            flower, color = values
            return provider.draft_evaluation_seller_copy(SellerProductFacts(
                public_name=f"Mẫu {flower} {color}", public_flower_type=flower,
                public_color=color, stock_units=0, units_sold_30d=0, public_review_count=0,
            )).suggestions
        return provider.extract(values[0]).occasion
    except (IntentModelError, ValueError) as caught:
        error = caught
        raise
    finally:
        GENERATION_BUDGET.finish(error)


def approved_vision(image, content_type):
    if (not settings.academic_demo or not settings.ai_gemini_vision_enabled
            or content_type != "image/jpeg" or sha256(image).hexdigest() not in REVIEWED_IMAGES):
        return None
    try:
        return _generate("vision", image, content_type)
    except (IntentModelError, ValueError):
        return None


def academic_card(occasion, recipient):
    if not settings.academic_demo or not settings.ai_gemini_llm_enabled:
        return None
    if occasion not in {"birthday", "graduation", "wedding", "thanks"} or recipient not in {
        "mother", "friend", "partner", "colleague",
    }:
        return None
    try:
        return _generate("card", occasion, recipient)
    except (IntentModelError, ValueError):
        return None


def academic_occasion(context):
    if not settings.academic_demo or not settings.ai_gemini_llm_enabled or context.get("occasion"):
        return None
    prompt = controlled_query(context)
    if not prompt:
        return None
    try:
        suggested = _generate("intent", prompt)
        return suggested if suggested in OCCASIONS else None
    except (IntentModelError, ValueError):
        return None


def academic_seller_hints(flower, color):
    if (not settings.academic_demo or not settings.ai_gemini_seller_copilot_enabled
            or flower not in FLOWERS or color not in COLORS):
        return []
    try:
        suggestions = _generate("seller", flower, color)
    except (IntentModelError, ValueError):
        return []
    hints = {
        "review_stock": "Đối chiếu tồn kho của từng biến thể trước khi đăng.",
        "check_demand": "Kiểm tra nhu cầu trước khi bổ sung biến thể.",
        "review_feedback": "Đọc phản hồi đã xác minh trước khi sửa mô tả.",
    }
    return [hints[item] for item in dict.fromkeys(suggestions) if item in hints]
