"""Controlled Gemini inputs for the Academic demo."""

from collections import deque
from functools import lru_cache
from hashlib import sha256
import json
from threading import Lock
from time import monotonic
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.services.intent_model import GeminiIntentProvider, IntentModelError, IntentQuotaError, SellerProductFacts
from app.services.vision_retrieval import normalized, whole_name
from app.services.generation_provider import configured_generation_provider, validate_generation_policy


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
COMMERCIAL_FLOWER_ALIASES = {
    "Ly": ("lily",), "Cành thông": (), "Đồng tiền": (), "Cát tường": (),
    "Hoa sao xanh": (), "Scabiosa": (),
}
COMMERCIAL_OCCASION_ALIASES = {"Giáng sinh": ("noel", "christmas"), "Kỷ niệm": (), "Tình yêu": ("valentine", "tỏ tình")}


def _commercial_labels(raw, approved, aliases=None):
    haystack = normalized(raw)
    aliases = aliases or {}
    return [label for label in sorted(approved | aliases.keys())
            if any(whole_name(haystack, normalized(value)) for value in (label, *aliases.get(label, ())))]


def _commercial_attributes(flower, color, occasion):
    return (_commercial_labels(flower, FLOWERS, COMMERCIAL_FLOWER_ALIASES),
            _commercial_labels(color, COLORS),
            _commercial_labels(occasion, OCCASIONS, COMMERCIAL_OCCASION_ALIASES))


def commercial_flower_matches(value, label):
    return any(whole_name(value, normalized(alias)) for alias in COMMERCIAL_FLOWER_ALIASES.get(label, ()))


def controlled_query(context):
    allowed_flowers = FLOWERS | COMMERCIAL_FLOWER_ALIASES.keys() if settings.commercial_live else FLOWERS
    allowed_occasions = OCCASIONS | COMMERCIAL_OCCASION_ALIASES.keys() if settings.commercial_live else OCCASIONS
    attributes = tuple(value for key, allowed in (
        ("flower_type", allowed_flowers), ("color", COLORS), ("occasion", allowed_occasions),
    ) if (value := context.get(key)) in allowed)
    return "Tìm bó hoa " + " ".join(attributes) if attributes else ""


def controlled_document(product):
    if product.shop.code != DEMO_SHOP:
        return None
    matches = {variant.sku for variant in product.variants if variant.is_active and variant.sku in DEMO_DOCUMENTS}
    return DEMO_DOCUMENTS[next(iter(matches))] if len(matches) == 1 else None


def controlled_commercial_document(product):
    flowers, colors, occasions = _commercial_attributes(product.flower_type, product.color, product.occasion)
    if not flowers or not colors:
        return None
    return "Bó hoa " + " ".join(flowers + colors + occasions)


class GenerationBudget:
    """Keep one rolling day/minute budget per process for all generation features."""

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


def _uncached_generate(mode, *values):
    validate_generation_policy(public_inputs_only=mode in {"catalog_advice", "card", "seller"})
    if not GENERATION_BUDGET.reserve():
        raise IntentModelError("Gemini generation budget unavailable")
    error = None
    try:
        if settings.commercial_live:
            # Shared durable budget covers every uncached commercial generation
            # mode, across processes/restarts. Vision's direct provider path
            # uses this same reservation and never calls this wrapper twice.
            from app.services.commercial_vision import _reserve_quotas
            retry_after = _reserve_quotas()
            if retry_after:
                raise IntentQuotaError(retry_after)
        provider = configured_generation_provider(public_inputs_only=mode in {"catalog_advice", "card", "seller"})
        if mode == "vision":
            return provider.analyze_evaluation_image(*values)
        if mode == "card":
            return provider.draft_evaluation_card_message(*values).message
        if mode == "catalog_advice":
            return provider.choose_catalog_option(values[0])
        if mode == "logistics_priority":
            return provider.choose_logistics_priority(values[0])
        if mode == "seller":
            flower, color = values
            return provider.draft_evaluation_seller_copy(SellerProductFacts(
                public_name=f"Mẫu {flower} {color}", public_flower_type=flower,
                public_color=color, stock_units=0, units_sold_30d=0, public_review_count=0,
            )).suggestions
        return provider.extract(values[0]).occasion
    except (IntentModelError, ValueError) as caught:
        error = caught
        if settings.commercial_live and (isinstance(caught, IntentQuotaError)
                or isinstance(caught, IntentModelError) and caught.http_status == 503):
            from app.services.commercial_vision import _record_cooldown
            try:
                _record_cooldown(caught.retry_after_seconds or 60)
            except SQLAlchemyError:
                raise IntentModelError("Generation quota unavailable", code="quota_storage") from None
        raise
    except SQLAlchemyError:
        error = IntentModelError("Generation quota unavailable", code="quota_storage")
        raise error from None
    finally:
        GENERATION_BUDGET.finish(error)


@lru_cache(maxsize=64)
def _cached_generate(provider_namespace, mode, *values):
    return _uncached_generate(mode, *values)


def _generate(mode, *values):
    # Image bytes must never become lru_cache keys, even for reviewed photos.
    namespace = (settings.ai_generation_provider, settings.ai_openrouter_model, settings.ai_gemini_free_tier_verified)
    return _uncached_generate(mode, *values) if mode == "vision" else _cached_generate(namespace, mode, *values)


_generate.cache_clear = _cached_generate.cache_clear
_generate.cache_info = _cached_generate.cache_info


def logistics_priority(alert_keys: tuple[str, ...], *, total: int, pending: int, express: int, cancelled: int) -> int | None:
    """Return a zero-based position from fixed alert types and aggregate counts only."""
    if (not settings.commercial_live or not settings.ai_gemini_admin_logistics_copilot_enabled
            or settings.recovery_mode or len(alert_keys) < 2):
        return None
    payload = {
        "total_orders": total, "pending_orders": pending, "express_orders": express, "cancelled_orders": cancelled,
        "options": [{"option": index, "alert": key} for index, key in enumerate(alert_keys, 1)],
    }
    try:
        chosen = _generate("logistics_priority", json.dumps(payload, separators=(",", ":")))
    except (IntentModelError, ValueError):
        return None
    return chosen - 1 if type(chosen) is int and 1 <= chosen <= len(alert_keys) else None


def approved_vision(image, content_type):
    if (not settings.academic_demo or not settings.ai_gemini_vision_enabled
            or content_type != "image/jpeg" or sha256(image).hexdigest() not in REVIEWED_IMAGES):
        return None
    try:
        return _generate("vision", image, content_type)
    except (IntentModelError, ValueError):
        return None


def approved_commercial_vision(image, content_type, customer_id):
    if (not settings.commercial_live or not settings.ai_gemini_vision_enabled or settings.recovery_mode
            or customer_id not in settings.commercial_owner_customer_ids
            or content_type not in {"image/jpeg", "image/png", "image/webp"}
            or sha256(image).hexdigest() not in settings.commercial_vision_image_sha256):
        return None
    try:
        return _generate("vision", image, content_type)
    except (IntentModelError, ValueError):
        return None


def academic_card(occasion, recipient):
    if not settings.protected_storefront or not settings.ai_gemini_llm_enabled or settings.recovery_mode:
        return None
    if occasion not in {"birthday", "graduation", "wedding", "thanks"} or recipient not in {
        "mother", "friend", "partner", "colleague",
    }:
        return None
    try:
        return _generate("card", occasion, recipient)
    except (IntentModelError, ValueError):
        return None


def _order_option_mode(card):
    needs_quantity = card.eligible_to_order is None and card.eligibility_reason == "QUANTITY_NOT_SPECIFIED"
    if card.min_price is None or (not needs_quantity and card.eligible_to_order is not True):
        return None
    if (card.stock_quantity or 0) > 0:
        return "IN_STOCK"
    if needs_quantity and any(row.get("availability_type") == "MADE_TO_ORDER" for row in card.variants):
        return "MADE_TO_ORDER"
    return None


def commercial_advice(result, context):
    if (not settings.commercial_live or not settings.ai_gemini_llm_enabled or settings.recovery_mode
            or result.intent not in {"PRODUCT_SEARCH", "RECOMMENDATION", "SHOPPING_ASSIST"}
            or context.get("sort_preference") or context.get("followup_index") or context.get("asks_reviews")
            or (context.get("budget") is not None and not context.get("occasion"))):
        return result
    options = [(card, mode) for card in result.products if (mode := _order_option_mode(card))][:8]
    if len(options) < 2:
        return result
    audience = next((key for phrase, key in (("me", "mother"), ("nguoi yeu", "partner"),
                    ("dong nghiep", "colleague"), ("cho ban", "friend"))
                    if f" {phrase} " in f" {context['normalized']} "), None)
    style = next((label for phrase, label in (("toi gian", "tối giản"), ("ruc ro", "rực rỡ"),
                  ("trang nha", "trang nhã"), ("co dien", "cổ điển"))
                  if f" {phrase} " in f" {context['normalized']} "), None)
    target_budget = context.get("budget") if context.get("budget_mode") == "target" else None
    request = {
        "preferences": controlled_query(context), "recipient": audience, "style_preference": style,
        "budget_min_vnd": int(context["budget_min"]) if context.get("budget_min") is not None else None,
        "budget_max_vnd": int(context["budget_max"]) if context.get("budget_max") is not None else None,
        "budget_target_vnd": int(target_budget) if target_budget is not None else None,
        "options": [{"option": index, "attributes": controlled_commercial_document(card) or "",
                     "min_price_vnd": str(card.min_price), "availability": mode,
                     "available_units": int(card.stock_quantity) if mode == "IN_STOCK" else None,
                     "requested_units": card.selected_variant_order_quantity or card.requested_quantity}
                    for index, (card, mode) in enumerate(options, 1)],
    }
    try:
        selected = _generate("catalog_advice", json.dumps(request, ensure_ascii=False, separators=(",", ":")))
        if type(selected) is not int or not 1 <= selected <= len(options):
            return result
    except (IntentModelError, ValueError):
        return result
    chosen, mode = options[selected - 1]
    variant = f" Bạn có thể chọn biến thể {chosen.selected_variant_name}." if chosen.selected_variant_name else ""
    quantity_prompt = (" Bạn cần bao nhiêu bông, bó hoặc sản phẩm để mình kiểm tra biến thể và khả năng đặt hàng?"
                       if chosen.eligibility_reason == "QUANTITY_NOT_SPECIFIED" else "")
    if mode == "MADE_TO_ORDER":
        quantity_prompt = " Mẫu này làm theo đơn. Bạn cho mình số lượng và ngày nhận để kiểm tra lịch chuẩn bị và giao nhé."
    return result.model_copy(update={
        "reply": f"Trong các mẫu phù hợp với yêu cầu của bạn, mình ưu tiên {chosen.name}.{variant}{quantity_prompt}",
        "products": [chosen, *(card for card in result.products if card.id != chosen.id)],
        "retrieval_mode": "openrouter_catalog_advice" if settings.ai_generation_provider == "openrouter_free" else "gemini_catalog_advice",
        "ai_provider": "openrouter" if settings.ai_generation_provider == "openrouter_free" else "gemini",
        "ai_model": settings.ai_openrouter_model if settings.ai_generation_provider == "openrouter_free" else MODEL,
    })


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
    if (not settings.protected_storefront or not settings.ai_gemini_seller_copilot_enabled or settings.recovery_mode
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
