"""Select one reviewed provider, with no automatic paid or cross-model fallback."""

from app.config import settings
from app.services.intent_model import GeminiIntentProvider, IntentModelError


GEMINI_MODEL = "gemini-3.1-flash-lite"


def validate_generation_policy(*, public_inputs_only: bool = False):
    """Pure configuration gate; unavailable modes must not consume API quota."""
    if settings.commercial_live and settings.ai_generation_provider == "openrouter_free":
        if not settings.ai_openrouter_production_terms_verified:
            raise IntentModelError('Production provider terms have not been verified', code='production_terms_unverified')
        if not public_inputs_only and not settings.ai_openrouter_zdr_only_verified:
            raise IntentModelError("Strict account ZDR policy has not been verified", code="private_endpoint_unavailable")
        if settings.ai_openrouter_model.startswith('nvidia/'):
            raise IntentModelError('NVIDIA free trial is evaluation-only', code='production_terms_unverified')
    elif settings.commercial_live and not settings.ai_gemini_free_tier_verified:
        raise IntentModelError("Gemini free eligibility has not been verified", code="free_eligibility_unverified")


def configured_generation_provider(*, public_inputs_only: bool = False):
    validate_generation_policy(public_inputs_only=public_inputs_only)
    if settings.commercial_live and settings.ai_generation_provider == "openrouter_free":
        from app.services.openrouter_free import OpenRouterFreeProvider
        return OpenRouterFreeProvider(
            settings.ai_openrouter_model, settings.ai_openrouter_api_key.get_secret_value(),
            allowed_models=settings.ai_openrouter_free_model_allowlist,
            private_provider_slugs=settings.ai_openrouter_private_provider_slugs,
            public_inputs_only=public_inputs_only, timeout_seconds=4,
            vision_timeout_seconds=settings.commercial_vision_timeout_seconds,
            structured_mode=settings.ai_openrouter_structured_mode, production_use=True,
        )
    return GeminiIntentProvider(GEMINI_MODEL, settings.ai_gemini_api_key.get_secret_value(),
                                timeout_seconds=4,
                                vision_timeout_seconds=settings.commercial_vision_timeout_seconds,
                                vision_max_edge=768)
