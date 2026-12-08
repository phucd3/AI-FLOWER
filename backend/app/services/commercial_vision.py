"""Consented customer image analysis; no image storage, cache, logging or retries.

The caller must resolve an active CUSTOMER from the authenticated session. The
customer ID is never a public form parameter. Rate counters use their own short
transactions, like ingress counters, and cannot mutate business records.
"""

from dataclasses import dataclass
import hashlib
import hmac
import time
from typing import Literal

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.database import SessionLocal
from app.services.academic_gemini import GENERATION_BUDGET, MODEL
from app.services.image_search_service import ImageSearchError, prepare_model_image
from app.services.intent_model import FlowerVision, GeminiIntentProvider, IntentModelError, IntentQuotaError
from app.services.generation_provider import configured_generation_provider


@dataclass(frozen=True)
class CommercialVisionResult:
    status: Literal["recognized", "rejected", "unavailable"]
    reason: str
    attributes: FlowerVision | None = None
    retry_after_seconds: int | None = None
    http_status: int = 200
    provider: str | None = None
    model: str | None = None


class _QuotaDenied(Exception):
    def __init__(self, retry_after):
        self.retry_after = retry_after


def _subject(value: str) -> str:
    return hmac.new(settings.jwt_secret.get_secret_value().encode(), value.encode(), hashlib.sha256).hexdigest()


def _reserve_quotas(customer_id: int | None = None) -> int | None:
    """All four charges commit together, or none do. Never refund sent attempts.

    Identical acquisition order serializes workers on the global minute row;
    PostgreSQL's conditional UPSERT prevents concurrent over-allocation.
    """
    now = int(time.time())
    global_subject = _subject("generation:global")
    minute_limit = min(settings.ai_gemini_generation_rpm, settings.ai_gemini_generation_input_tpm // 4096)
    budgets = (
        ("generation:global:minute", global_subject, minute_limit, 60),
        ("generation:global:day", global_subject, settings.ai_gemini_generation_rpd, 86400),
    )
    if customer_id is not None:
        customer_subject = _subject(f"vision:customer:{customer_id}")
        budgets += (
            ("vision:customer:minute", customer_subject, settings.commercial_vision_customer_rpm, 60),
            ("vision:customer:day", customer_subject, settings.commercial_vision_customer_rpd, 86400),
        )
    try:
        with SessionLocal.begin() as db:
            # A future window retains this one shared cooldown row through the
            # existing expired-counter purge. hits stores the cooldown deadline.
            cooldown = db.execute(text("""
                SELECT hits FROM academic_rate_buckets
                WHERE scope = 'generation:cooldown' AND subject = :subject AND window_end = 4102444800
            """), {"subject": global_subject}).scalar_one_or_none()
            if cooldown and cooldown > now:
                raise _QuotaDenied(cooldown - now)
            for scope, subject, limit, seconds in budgets:
                ends = (now // seconds + 1) * seconds
                result = db.execute(text("""
                    INSERT INTO academic_rate_buckets (scope, subject, window_end, hits)
                    VALUES (:scope, :subject, :ends, 1)
                    ON CONFLICT (scope, subject, window_end) DO UPDATE
                    SET hits = academic_rate_buckets.hits + 1
                    WHERE academic_rate_buckets.hits < :limit
                """), {"scope": scope, "subject": subject, "ends": ends, "limit": limit})
                if result.rowcount != 1:
                    raise _QuotaDenied(ends - now)
    except _QuotaDenied as denied:
        return max(1, denied.retry_after)
    return None


def _record_cooldown(seconds: int) -> None:
    until = int(time.time()) + max(60, min(seconds, 86400))
    with SessionLocal.begin() as db:
        db.execute(text("""
            INSERT INTO academic_rate_buckets (scope, subject, window_end, hits)
            VALUES ('generation:cooldown', :subject, 4102444800, :until)
            ON CONFLICT (scope, subject, window_end) DO UPDATE
            SET hits = CASE WHEN academic_rate_buckets.hits > :until
                            THEN academic_rate_buckets.hits ELSE :until END
        """), {"subject": _subject("generation:global"), "until": until})


def analyze_customer_image(raw: bytes, content_type: str | None, *,
                           customer_id: int | None, consent: bool) -> CommercialVisionResult:
    if (not settings.commercial_live or not settings.ai_gemini_vision_enabled
            or not settings.commercial_vision_customer_uploads_enabled or settings.recovery_mode):
        return CommercialVisionResult("unavailable", "vision_disabled", http_status=503)
    if type(customer_id) is not int or customer_id <= 0:
        return CommercialVisionResult("rejected", "customer_required", http_status=401)
    if consent is not True:
        return CommercialVisionResult("rejected", "consent_required", http_status=422)
    try:
        clean = prepare_model_image(raw, content_type, max_edge=768)
    except ImageSearchError as error:
        return CommercialVisionResult("rejected", error.code.lower(), http_status=422)
    # One process-wide in-flight generation is deliberately conservative. This
    # supplements durable quotas; it is never the authoritative global budget.
    if not GENERATION_BUDGET.reserve():
        return CommercialVisionResult("unavailable", "generation_busy", retry_after_seconds=60, http_status=429)
    error = None
    try:
        retry_after = _reserve_quotas(customer_id)
        if retry_after:
            return CommercialVisionResult("unavailable", "vision_quota", retry_after_seconds=retry_after, http_status=429)
        provider = configured_generation_provider()
        # Exactly one attempt. A timeout can already be billable: never retry
        # automatically, refund its quota, or retain its image for a retry.
        attributes = provider.analyze_evaluation_image(clean, "image/jpeg")
        if not isinstance(attributes, FlowerVision):
            raise IntentModelError("Invalid Vision result", code="response_shape")
        if attributes.flowers_present == "no":
            return CommercialVisionResult("rejected", "no_flowers", attributes,
                                          provider=provider.provider_name, model=provider.model)
        if attributes.quality != "clear":
            return CommercialVisionResult("rejected", "image_unclear", attributes,
                                          provider=provider.provider_name, model=provider.model)
        if (attributes.flowers_present != "yes" or attributes.primary_species in {None, "other"}
                or attributes.confidence is None or attributes.confidence < 0.6):
            return CommercialVisionResult("rejected", "species_uncertain", attributes,
                                          provider=provider.provider_name, model=provider.model)
        return CommercialVisionResult("recognized", "attributes_recognized", attributes,
                                      provider=provider.provider_name, model=provider.model)
    except SQLAlchemyError:
        return CommercialVisionResult("unavailable", "quota_unavailable", retry_after_seconds=5, http_status=503)
    except (IntentModelError, ValueError) as caught:
        error = caught
        if isinstance(caught, IntentQuotaError):
            seconds = max(60, min(caught.retry_after_seconds or 60, 86400))
            try:
                _record_cooldown(seconds)
            except SQLAlchemyError:
                return CommercialVisionResult("unavailable", "quota_unavailable", retry_after_seconds=60, http_status=503)
            return CommercialVisionResult("unavailable", "provider_quota", retry_after_seconds=seconds, http_status=429)
        reason = caught.code if isinstance(caught, IntentModelError) and caught.code in {
            "free_model_unverified", "private_endpoint_unavailable", "free_endpoint_unavailable", "free_eligibility_unverified",
        } else "provider_unavailable"
        return CommercialVisionResult("unavailable", reason, retry_after_seconds=60, http_status=503)
    finally:
        GENERATION_BUDGET.finish(error)
