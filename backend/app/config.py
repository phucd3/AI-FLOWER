from pathlib import Path
from datetime import date
from decimal import Decimal
import json
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from email_validator import EmailNotValidError, validate_email
from pydantic import AwareDatetime, BaseModel, Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def _has_repeated_pattern(secret: str) -> bool:
    """Detect any exact repeated block in linear time, regardless of block size."""
    if len(secret) < 2:
        return False
    prefix_lengths = [0] * len(secret)
    for index in range(1, len(secret)):
        matched = prefix_lengths[index - 1]
        while matched and secret[index] != secret[matched]:
            matched = prefix_lengths[matched - 1]
        if secret[index] == secret[matched]:
            matched += 1
        prefix_lengths[index] = matched
    period = len(secret) - prefix_lengths[-1]
    return period < len(secret) and len(secret) % period == 0


class ParcelPricing(BaseModel):
    version: str = Field(pattern=r"^[A-Za-z0-9._-]{1,40}$")
    max_mass_g: int = Field(gt=0, le=100_000)
    max_length_mm: int = Field(gt=0, le=5000)
    max_width_mm: int = Field(gt=0, le=5000)
    max_height_mm: int = Field(gt=0, le=5000)
    volumetric_mm3_per_gram: int = Field(gt=0)
    included_grams: int = Field(ge=0)
    step_grams: int = Field(gt=0)
    standard_step_fee_vnd: int = Field(ge=0, le=100_000)
    express_step_fee_vnd: int = Field(ge=0, le=100_000)


class LimitedLivePayOSQuote(BaseModel):
    """Owner-approved terms for a single, unsubsidized local delivery."""

    shop_id: int = Field(gt=0)
    address_id: int = Field(gt=0)
    pickup_revision: str = Field(pattern=r"^[a-f0-9]{32}$")
    destination_revision: str = Field(pattern=r"^[a-f0-9]{32}$")
    delivery_type: Literal["STANDARD", "EXPRESS"]
    delivery_date: date
    time_slot: str = Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]-(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    goods_vnd: int = Field(gt=0, strict=True)
    freight_vnd: int = Field(ge=0, strict=True)
    amount_vnd: int = Field(ge=2000, le=2_147_483_647, strict=True)
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def verify_totals_and_slot(self):
        start, end = self.time_slot.split("-")
        if self.amount_vnd != self.goods_vnd + self.freight_vnd or end <= start:
            raise ValueError("Limited LIVE payOS requires the exact item and freight total and a valid delivery window")
        return self


class Settings(BaseSettings):
    @property
    def demo_wallet_topup_enabled(self) -> bool:
        return self.app_env.strip().lower() in {"demo", "test", "integration-test", "academic_demo"} or self.academic_demo

    app_env: str = "development"
    commercial_checkout_enabled: bool = False
    commercial_demo_read_only: bool = False
    # Opt-in nonfinancial launch, independent from Demo Read-Only.
    # Checkout requires separate qualification; legacy money and workers stay closed.
    commercial_operational_guard_enabled: bool = False
    commercial_cod_checkout_enabled: bool = False
    commercial_cod_max_order_vnd: int = Field(default=5_000_000, ge=1, le=5_000_000)
    commercial_cod_new_orders_from: AwareDatetime | None = None
    commercial_cod_after_order_id: int | None = Field(default=None, ge=0)
    payment_policy_test_enabled: bool = False
    financial_ledger_w03_test_enabled: bool = False
    finance_ui_w04_test_enabled: bool = False
    finance_closure_w041_test_enabled: bool = False
    finance_sources_w05_test_enabled: bool = False
    w03_payos_wallet_refunds_test_enabled: bool = False
    w03_cod_wallet_refunds_test_enabled: bool = False
    policy_customer_funding_enabled: bool = False
    policy_seller_funding_enabled: bool = False
    policy_wallet_spending_enabled: bool = False
    policy_public_checkout_enabled: bool = False
    policy_reconciliation_enabled: bool = False
    review_verification_ttl_seconds: int = Field(default=86400, ge=1, le=604800)
    policy_refund_enabled: bool = False
    policy_withdrawal_enabled: bool = False
    policy_provider_payout_enabled: bool = False
    commercial_public_checkout_enabled: bool = False
    commercial_railway_reuse_staging: bool = False
    commercial_runtime_platform: Literal["RAILWAY", "SELF_HOSTED", "SELF_HOSTED_ACADEMIC"] = "RAILWAY"
    self_hosted_academic_host: Literal["aiflower.id.vn", "test.aiflower.id.vn"] | None = None
    self_hosted_academic_features_enabled: bool = False
    self_hosted_academic_seller_vouchers_enabled: bool = False
    self_hosted_academic_vietmap_address_enabled: bool = False
    academic_vietmap_address_queries: tuple[str, ...] = ()
    academic_vietmap_address_daily_limit: int = Field(default=20, ge=1, le=20)
    academic_vietmap_autocomplete_daily_limit: int = Field(default=20, ge=1, le=20)
    academic_vietmap_reverse_daily_limit: int = Field(default=12, ge=1, le=12)
    academic_vietmap_geocode_daily_limit: int = Field(default=12, ge=1, le=12)
    academic_vietmap_route_daily_limit: int = Field(default=12, ge=1, le=12)
    commercial_data_mode: Literal["TEST", "LIVE"] = "TEST"
    commercial_proxy_secret: SecretStr = SecretStr("")
    commercial_terms_version: str = Field(default="", max_length=32)
    commercial_terms_url: str = ""
    commercial_pilot_customer_ids: set[int] = Field(default_factory=set)
    commercial_owner_pilot_only: bool = True
    commercial_public_email_signup_enabled: bool = False
    commercial_public_signup_otp_daily_limit: int = Field(default=30, ge=1, le=999)
    commercial_owner_customer_ids: set[int] = Field(default_factory=set)
    commercial_owner_signup_roles: dict[str, Literal["CUSTOMER", "SELLER", "DRIVER"]] = Field(default_factory=dict, max_length=50)
    commercial_vision_image_sha256: set[str] = Field(default_factory=set, max_length=50)
    commercial_vision_customer_uploads_enabled: bool = False
    commercial_vision_customer_rpm: int = Field(default=2, ge=1, le=5)
    commercial_vision_customer_rpd: int = Field(default=8, ge=1, le=30)
    commercial_vision_timeout_seconds: float = Field(default=20, ge=5, le=20)
    ai_local_visual_search_enabled: bool = False
    ai_standalone_image_search_enabled: bool = False
    ai_standalone_image_search_live_enabled: bool = False
    # Opt-in qualification only; never available on LIVE or Academic.
    marketplace_community_enabled: bool = False
    mixed_checkout_enabled: bool = False
    shipping_voucher_preview_enabled: bool = False
    shipping_voucher_hold_enabled: bool = False
    commercial_pilot_total_vnd: int | None = Field(default=None, gt=0)
    commercial_pilot_customer_daily_vnd: int | None = Field(default=None, gt=0)
    commercial_payos_max_order_vnd: int | None = Field(default=None, gt=0)
    # Set only after verifying the minimum for the actual merchant configuration.
    payos_verified_min_order_vnd: int | None = Field(default=None, gt=0, le=9_999_999_999)
    recovery_mode: bool = False
    # Explicit activation date for new Commercial checkout only. Never backdate this value.
    commercial_no_driver_from: AwareDatetime | None = None
    no_driver_standard_warning_minutes: int = Field(default=60, gt=0, le=1440)
    no_driver_standard_cutoff_minutes: int = Field(default=30, gt=0, le=1440)
    no_driver_express_warning_minutes: int = Field(default=30, gt=0, le=1440)
    no_driver_express_cutoff_minutes: int = Field(default=15, gt=0, le=1440)

    @model_validator(mode="after")
    def validate_no_driver_windows(self):
        if (self.no_driver_standard_warning_minutes <= self.no_driver_standard_cutoff_minutes
                or self.no_driver_express_warning_minutes <= self.no_driver_express_cutoff_minutes):
            raise ValueError("No-driver warning must precede the cutoff")
        return self

    academic_proxy_secret: SecretStr = SecretStr("")
    academic_signup_domain: str = ""
    public_registration_enabled: bool = False
    public_registration_otp_daily_limit: int = Field(default=100, ge=1, le=1000)
    social_google_public_signup_enabled: bool = False
    social_google_enabled: bool = False
    social_google_client_id: str = ''
    social_google_client_secret: SecretStr = SecretStr('')
    social_google_redirect_origin: str = ''
    social_google_signup_enabled: bool = False
    social_google_signup_allowlist: Annotated[frozenset[str], NoDecode] = frozenset()
    social_facebook_enabled: bool = False
    social_facebook_app_id: str = ''
    social_facebook_app_secret: SecretStr = SecretStr('')
    payos_enabled: bool = False
    commercial_public_payos_enabled: bool = False
    commercial_payos_wallet_funding_enabled: bool = False
    commercial_payos_seller_funding_enabled: bool = False
    commercial_finance_approval_mode: Literal['MULTI_ADMIN', 'SINGLE_ADMIN'] = 'MULTI_ADMIN'
    commercial_finance_transaction_limit_vnd: int = Field(default=10_000_000, gt=0, le=999_999_999_999)
    seller_finance_enabled: bool = False
    financial_reconciliation_enabled: bool = False
    financial_admin_user_ids: set[int] = Field(default_factory=set)
    delivery_calendar_enabled: bool = False
    parcel_pricing: ParcelPricing | None = None
    seller_bank_encryption_key: SecretStr = SecretStr("")
    seller_withdrawal_min_vnd: int = Field(default=10_000, gt=0)
    seller_withdrawal_max_vnd: int = Field(default=10_000_000, gt=0, le=999_999_999_999)
    payos_reconciliation_enabled: bool = False
    payos_pilot_customer_ids: list[int] = Field(default_factory=list)
    payos_pilot_sku_ids: list[int] = Field(default_factory=list)
    payos_isolated_pilot_test_enabled: bool = False
    payos_limited_live_pilot_enabled: bool = False
    payos_limited_live_create_enabled: bool = False
    payos_limited_live_webhook_enabled: bool = False
    payos_limited_live_reconcile_enabled: bool = False
    payos_limited_live_fulfillment_enabled: bool = False
    payos_limited_live_after_order_id: int | None = Field(default=None, ge=0)
    payos_limited_live_quote: LimitedLivePayOSQuote | None = None
    commercial_seller_pickup_confirmation_enabled: bool = False
    payos_client_id: SecretStr = SecretStr("")
    payos_api_key: SecretStr = SecretStr("")
    payos_checksum_key: SecretStr = SecretStr("")
    # Bank payouts are a separate payOS product and credential set from collections.
    payos_payout_enabled: bool = False
    payos_payout_client_id: SecretStr = SecretStr("")
    payos_payout_api_key: SecretStr = SecretStr("")
    payos_payout_checksum_key: SecretStr = SecretStr("")
    payos_frontend_origin: str = ""
    driver_earning_rate: Decimal = Field(default=Decimal("0.8"), ge=0, le=1)
    media_root: Path = Path(__file__).resolve().parents[1] / "media"
    database_url: str
    jwt_secret: SecretStr
    delivery_otp_secret: SecretStr
    delivery_otp_legacy_secret: SecretStr
    jwt_expire_minutes: int = 1440
    email_provider: Literal["smtp", "resend"] = "smtp"
    email_from: str = ""
    resend_api_key: SecretStr = SecretStr("")
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    mail_from: str = ""
    otp_expire_minutes: int = 10
    otp_resend_seconds: int = 60
    demo_otp_sink_enabled: bool = False
    # Required only while receiving callbacks for existing Grab deliveries.
    grab_webhook_secret: SecretStr = SecretStr("")
    cors_frontend_origins: str = ""
    road_distance_provider: str = "disabled"
    vietmap_api_base_url: str = "https://maps.vietmap.vn"
    vietmap_api_key: SecretStr = SecretStr("")
    vietmap_address_api_key: SecretStr = SecretStr("")
    vietmap_address_daily_limit: int = Field(default=150, ge=1, le=10000)
    vietmap_connect_timeout_seconds: float = 3.0
    vietmap_read_timeout_seconds: float = 5.0
    vietmap_max_retries: int = 2
    # Retained as a compatibility setting for any existing consumers. New
    # adapter code uses the separate connect/read timeout fields above.
    vietmap_timeout_seconds: float = 5.0
    delivery_average_speed_kmh: float = 20.0
    delivery_preparation_minutes: int = Field(default=0, ge=0)
    location_retention_days: int = 30
    location_retention_cleanup_interval_seconds: int = 86400
    location_event_min_interval_seconds: int = 300
    ai_embedding_url: str = ""
    ai_embedding_provider: Literal["openai_compatible", "gemini"] = "openai_compatible"
    ai_embedding_api_key: SecretStr = SecretStr("")
    ai_embedding_model: str = ""
    ai_embedding_version: str = ""
    ai_embedding_timeout_seconds: float = 5.0
    ai_embedding_dimensions: int = 1536
    ai_embedding_candidate_limit: int = 100
    ai_embedding_daily_limit: int = Field(default=80, ge=1, le=500)
    ai_hybrid_retrieval: bool = False
    ai_embedding_min_cosine: float | None = Field(default=None, ge=-1, le=1)
    ai_gemini_embedding_enabled: bool = False
    ai_semantic_search_enabled: bool = False
    ai_gemini_llm_enabled: bool = False
    ai_gemini_vision_enabled: bool = False
    ai_gemini_seller_copilot_enabled: bool = False
    ai_gemini_admin_logistics_copilot_enabled: bool = False
    ai_gemini_api_key: SecretStr = SecretStr("")
    ai_generation_provider: Literal["gemini", "openrouter_free"] = "gemini"
    ai_gemini_free_tier_verified: bool = False
    ai_openrouter_api_key: SecretStr = SecretStr("")
    ai_openrouter_model: str = ""
    ai_openrouter_free_model_allowlist: set[str] = Field(default_factory=set, max_length=10)
    ai_openrouter_private_provider_slugs: set[str] = Field(default_factory=set, max_length=10)
    ai_openrouter_zdr_only_verified: bool = False
    ai_openrouter_production_terms_verified: bool = False
    ai_openrouter_structured_mode: Literal['json_schema', 'json_object'] = 'json_schema'
    ai_gemini_generation_rpm: int = Field(default=3, ge=1, le=10)
    ai_gemini_generation_rpd: int = Field(default=24, ge=1, le=100)
    ai_gemini_generation_input_tpm: int = Field(default=12000, ge=4096, le=60000)
    ai_gemini_embedding_rpm: int = Field(default=5, ge=1, le=20)
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    @field_validator("database_url")
    @classmethod
    def use_installed_postgres_driver(cls, value: str) -> str:
        scheme, separator, rest = value.partition("://")
        if separator and scheme in {"postgres", "postgresql"}:
            return "postgresql+psycopg://" + rest
        return value

    @field_validator("social_google_signup_allowlist", mode="before")
    @classmethod
    def normalize_google_signup_allowlist(cls, raw, info: ValidationInfo) -> frozenset[str]:
        try:
            emails = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(emails, (list, set, frozenset, tuple)):
                raise ValueError
            if any(not isinstance(email, str) for email in emails):
                raise ValueError
            normalized = frozenset(
                validate_email(email.strip(), check_deliverability=False).normalized.lower()
                for email in emails
            )
            if any("*" in email or len(email) > 255 for email in normalized):
                raise ValueError
        except (EmailNotValidError, ValueError, RecursionError):
            if not info.data.get("social_google_signup_enabled"):
                return frozenset()
            raise ValueError("SOCIAL_GOOGLE_SIGNUP_ALLOWLIST must be a JSON array of exact email addresses") from None
        return normalized

    @field_validator("commercial_owner_signup_roles")
    @classmethod
    def normalize_owner_signup_roles(cls, entries):
        normalized = {}
        for email, role in entries.items():
            try:
                key = validate_email(email.strip(), check_deliverability=False).normalized.lower()
            except EmailNotValidError:
                raise ValueError("Owner signup requires valid, distinct email addresses") from None
            if key in normalized or len(key) > 255:
                raise ValueError("Owner signup requires valid, distinct email addresses")
            normalized[key] = role
        return normalized

    @field_validator("jwt_secret", "delivery_otp_secret", "delivery_otp_legacy_secret")
    @classmethod
    def validate_signing_secrets(cls, value: SecretStr) -> SecretStr:
        secret = value.get_secret_value()
        lowered = secret.casefold()
        if secret != secret.strip():
            raise ValueError("must not contain leading or trailing whitespace")
        if len(secret) < 32:
            raise ValueError("must contain at least 32 characters")
        if any(marker in lowered for marker in (
            "change-me", "change-this", "your-secret", "replace-me", "password", "changeme",
        )):
            raise ValueError("must not contain a placeholder value")
        if _has_repeated_pattern(secret):
            raise ValueError("must not be a repeated pattern")
        return value

    @model_validator(mode="after")
    def validate_key_separation(self) -> "Settings":
        secret_values = (
            self.jwt_secret.get_secret_value(),
            self.delivery_otp_secret.get_secret_value(),
            self.delivery_otp_legacy_secret.get_secret_value(),
        )
        if len(set(secret_values)) != len(secret_values):
            raise ValueError("JWT, delivery OTP, and legacy delivery OTP secrets must be different")
        return self

    @property
    def production(self) -> bool:
        return self.app_env.strip().casefold() in {"production", "prod"} or self.commercial_live

    @property
    def commercial_live(self) -> bool:
        return self.app_env.strip().casefold() == "commercial_live"

    def commercial_checkout_available_for(self, customer_id: int) -> bool:
        return (self.commercial_checkout_enabled and not self.recovery_mode and not self.demo_read_only
                and (self.commercial_public_checkout_enabled or customer_id in self.commercial_pilot_customer_ids))

    @property
    def demo_read_only(self) -> bool:
        return self.commercial_live and self.commercial_demo_read_only

    @property
    def live_standalone_image_search_available(self) -> bool:
        return (self.ai_standalone_image_search_live_enabled and self.commercial_live
                and self.commercial_data_mode == "LIVE"
                and self.ai_local_visual_search_enabled and self.ai_standalone_image_search_enabled
                and not self.recovery_mode and not self.demo_read_only
                and not self.commercial_vision_customer_uploads_enabled)

    @property
    def self_hosted(self) -> bool:
        return self.commercial_runtime_platform in {"SELF_HOSTED", "SELF_HOSTED_ACADEMIC"}

    @property
    def self_hosted_academic(self) -> bool:
        return self.commercial_runtime_platform == "SELF_HOSTED_ACADEMIC"

    @property
    def self_hosted_academic_features_available(self) -> bool:
        academic_host = (self.self_hosted_academic_host if self.self_hosted_academic
                         else "test.aiflower.id.vn")
        return ((self.self_hosted_academic or self.self_hosted_academic_features_enabled)
                and self.commercial_live and self.self_hosted and academic_host is not None
                and self.commercial_data_mode == "TEST" and self.commercial_operational_guard_enabled
                and self.frontend_origins == [f"https://{academic_host}"]
                and not self.recovery_mode and not self.demo_read_only)

    @property
    def self_hosted_academic_image_search_available(self) -> bool:
        return (self.self_hosted_academic_features_available and self.ai_local_visual_search_enabled
                and self.ai_standalone_image_search_enabled)

    @property
    def academic_seller_voucher_writes_available(self) -> bool:
        return (self.self_hosted_academic_seller_vouchers_enabled and self.self_hosted_academic
                and self.self_hosted_academic_features_available)

    @property
    def academic_vietmap_address_available(self) -> bool:
        return (self.self_hosted_academic_vietmap_address_enabled and self.self_hosted_academic
                and self.self_hosted_academic_features_available
                and self.self_hosted_academic_host == "test.aiflower.id.vn")

    @property
    def mixed_checkout_available(self) -> bool:
        return (self.mixed_checkout_enabled and self.commercial_live and self.commercial_data_mode == "TEST"
                and self.commercial_checkout_enabled and not self.commercial_operational_guard_enabled
                and not self.recovery_mode and not self.demo_read_only)

    @property
    def seller_payout_minimum_vnd(self) -> int:
        return max(50_000, self.seller_withdrawal_min_vnd) if self.commercial_live else self.seller_withdrawal_min_vnd

    @property
    def payos_driver_payout_available(self) -> bool:
        return bool(self.payos_payout_enabled and self.commercial_live and self.seller_finance_enabled
                    and self.financial_reconciliation_enabled and len(self.financial_admin_user_ids) >= (1 if self.commercial_finance_approval_mode == "SINGLE_ADMIN" else 2)
                    and all(secret.get_secret_value() for secret in (
                        self.payos_payout_client_id, self.payos_payout_api_key, self.payos_payout_checksum_key)))

    @property
    def onboarding_available(self) -> bool:
        return self.commercial_live or self.public_registration_enabled

    @property
    def protected_storefront(self) -> bool:
        return self.academic_demo or self.commercial_live

    @property
    def academic_demo(self) -> bool:
        return self.app_env.strip().casefold() == "academic_demo"

    @property
    def frontend_origins(self) -> list[str]:
        return list(dict.fromkeys(origin.strip() for origin in self.cors_frontend_origins.split(",") if origin.strip()))

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if not (self.production or self.academic_demo):
            return self
        try:
            backend = make_url(self.database_url).get_backend_name()
        except (ArgumentError, ValueError):
            raise ValueError("Production database configuration is invalid") from None
        if backend != "postgresql":
            raise ValueError("Production requires PostgreSQL")
        if self.demo_otp_sink_enabled or (self.production and self.road_distance_provider.strip().casefold() == "simulated_demo"):
            raise ValueError("Production cannot use demo OTP or simulation providers")
        for origin in self.frontend_origins:
            try:
                url = urlsplit(origin)
                port = url.port
            except ValueError:
                raise ValueError("Production CORS entries must be HTTPS origins") from None
            if (url.scheme != "https" or not url.hostname or url.hostname == "localhost"
                    or url.hostname.endswith(".localhost") or url.hostname in {"127.0.0.1", "::1"}
                    or url.username is not None or url.password is not None
                    or url.path or url.query or url.fragment or port == 443
                    or origin != f"https://{url.netloc.lower()}" or "*" in origin):
                raise ValueError("Production CORS entries must be canonical HTTPS origins")
        return self

    @model_validator(mode="after")
    def validate_w02_policy(self):
        features = (
            self.policy_customer_funding_enabled, self.policy_seller_funding_enabled,
            self.policy_wallet_spending_enabled, self.policy_public_checkout_enabled,
            self.policy_reconciliation_enabled, self.policy_refund_enabled,
            self.policy_withdrawal_enabled,
        )
        if (self.w03_payos_wallet_refunds_test_enabled or self.w03_cod_wallet_refunds_test_enabled
                ) and not self.financial_ledger_w03_test_enabled:
            raise ValueError("W03 refund-source permissions require the isolated ledger program")
        if self.finance_sources_w05_test_enabled and not self.finance_closure_w041_test_enabled:
            raise ValueError("W05 requires the isolated W04.1 program")
        if self.finance_closure_w041_test_enabled and not self.finance_ui_w04_test_enabled:
            raise ValueError("W04.1 requires the isolated W04 program")
        if self.finance_ui_w04_test_enabled and not self.financial_ledger_w03_test_enabled:
            raise ValueError("W04 requires the isolated W03 ledger program")
        if self.policy_provider_payout_enabled:
            raise ValueError("Provider payout is unavailable in W02")
        if (any(features) or self.financial_ledger_w03_test_enabled) and not self.payment_policy_test_enabled:
            raise ValueError("W02 flags require the isolated payment policy program")
        if self.payment_policy_test_enabled and (
            self.app_env != "integration-test" or self.commercial_data_mode != "TEST"
            or self.payos_enabled or self.payos_reconciliation_enabled or self.payos_payout_enabled
            or any(item.get_secret_value() for item in (self.payos_client_id, self.payos_api_key, self.payos_checksum_key))
        ):
            raise ValueError("W02 requires isolated TEST without real payment credentials")
        return self

    @model_validator(mode="after")
    def validate_commercial_settings(self) -> "Settings":
        if self.self_hosted_academic_seller_vouchers_enabled and not self.academic_seller_voucher_writes_available:
            raise ValueError("Seller voucher writes require the isolated SELF_HOSTED_ACADEMIC TEST profile")
        if self.self_hosted_academic_vietmap_address_enabled:
            queries = self.academic_vietmap_address_queries
            if (not self.academic_vietmap_address_available or not self.vietmap_address_api_key.get_secret_value().strip()
                    or not 1 <= len(queries) <= 8 or len(set(queries)) != len(queries)
                    or any(not 5 <= len(query) <= 120 or query != " ".join(query.split()) for query in queries)):
                raise ValueError("Academic VIETMAP Address requires protected test.aiflower.id.vn, a key and bounded sample queries")
        elif self.academic_vietmap_address_queries or (
                (self.self_hosted_academic or self.self_hosted_academic_features_enabled)
                and self.vietmap_address_api_key.get_secret_value()):
            raise ValueError("Academic VIETMAP Address is disabled")
        if self.self_hosted_academic_host and not self.self_hosted_academic:
            raise ValueError("An academic hostname requires the SELF_HOSTED_ACADEMIC platform")
        if (self.self_hosted_academic or self.self_hosted_academic_features_enabled) and (
            not self.self_hosted_academic_features_available
            or self.commercial_vision_customer_uploads_enabled
            or self.payos_isolated_pilot_test_enabled
            or any(secret.get_secret_value() for secret in (
                self.payos_client_id, self.payos_api_key, self.payos_checksum_key,
                self.payos_payout_client_id, self.payos_payout_api_key, self.payos_payout_checksum_key,
            ))
        ):
            raise ValueError("Self-hosted academic features require protected TEST with the operational guard, no external Vision and no merchant credentials")
        if self.self_hosted_academic and (
            self.public_registration_enabled or self.social_google_enabled or self.social_google_public_signup_enabled
            or self.commercial_public_checkout_enabled or self.commercial_public_email_signup_enabled
            or self.payos_enabled or self.payos_reconciliation_enabled or self.payos_limited_live_pilot_enabled
            or self.commercial_public_payos_enabled or self.payos_payout_enabled
            or self.ai_gemini_embedding_enabled or self.ai_semantic_search_enabled or self.ai_gemini_llm_enabled
            or self.ai_gemini_vision_enabled or self.ai_gemini_seller_copilot_enabled
            or self.ai_gemini_admin_logistics_copilot_enabled or self.ai_generation_provider != "gemini"
            or self.smtp_username.strip() or any(secret.get_secret_value() for secret in (
                self.smtp_password, self.resend_api_key, self.social_google_client_secret,
                self.social_facebook_app_secret, self.grab_webhook_secret, self.seller_bank_encryption_key,
                self.ai_gemini_api_key, self.ai_embedding_api_key, self.ai_openrouter_api_key,
            ))
        ):
            raise ValueError("SELF_HOSTED_ACADEMIC requires private TEST checkout without external payment, sign-up or AI credentials")
        if self.self_hosted_academic and self.vietmap_api_key.get_secret_value() and (
            self.road_distance_provider != "vietmap" or self.vietmap_max_retries != 0
        ):
            raise ValueError("SELF_HOSTED_ACADEMIC VIETMAP credentials require Route-only use with retries disabled")
        if self.ai_standalone_image_search_live_enabled and not self.live_standalone_image_search_available:
            raise ValueError("LIVE standalone image search requires Commercial LIVE with local visual search and no raw Vision uploads")
        if self.shipping_voucher_hold_enabled and not self.shipping_voucher_preview_enabled:
            raise ValueError("Shipping voucher holds require the TEST shipping voucher preview")
        if self.shipping_voucher_preview_enabled and not self.mixed_checkout_available:
            raise ValueError("Shipping voucher preview requires isolated Commercial TEST checkout")
        if self.mixed_checkout_enabled and not self.mixed_checkout_available:
            raise ValueError("Mixed checkout requires isolated Commercial TEST checkout")
        if self.marketplace_community_enabled and (
            not self.commercial_live or self.commercial_data_mode != "TEST"
            or self.commercial_operational_guard_enabled or self.recovery_mode
        ):
            raise ValueError("Marketplace community requires isolated Commercial TEST")
        if self.commercial_vision_customer_uploads_enabled and (
            not self.commercial_live or not self.ai_gemini_vision_enabled
        ):
            raise ValueError("Customer Vision uploads require Commercial Vision")
        if self.commercial_cod_checkout_enabled:
            if (not self.commercial_live or not self.commercial_operational_guard_enabled
                    or not self.commercial_checkout_enabled or self.commercial_cod_new_orders_from is None
                    or self.commercial_cod_after_order_id is None
                    or not self.seller_finance_enabled or not self.financial_reconciliation_enabled):
                raise ValueError("Guarded COD requires Commercial, checkout, UTC cohort, watermark and reconciliation guards")
        if any(sku_id <= 0 for sku_id in self.payos_pilot_sku_ids):
            raise ValueError("payOS pilot SKU allowlist must contain positive variant IDs")
        if self.commercial_seller_pickup_confirmation_enabled and not self.commercial_live:
            raise ValueError("Seller pickup confirmation requires Commercial")
        live_pilot_actions = (
            self.payos_limited_live_create_enabled, self.payos_limited_live_webhook_enabled,
            self.payos_limited_live_reconcile_enabled,
        )
        if (any(live_pilot_actions) or self.payos_limited_live_fulfillment_enabled) and not self.payos_limited_live_pilot_enabled:
            raise ValueError("Limited LIVE payOS actions require the dedicated pilot profile")
        if self.payos_limited_live_pilot_enabled:
            private_owner = set(self.payos_pilot_customer_ids)
            if (not self.commercial_live or self.commercial_data_mode != "LIVE"
                    or not self.commercial_operational_guard_enabled or not self.commercial_cod_checkout_enabled
                    or self.payos_isolated_pilot_test_enabled or self.financial_ledger_w03_test_enabled
                    or self.payment_policy_test_enabled or self.recovery_mode or self.demo_read_only
                    or any((self.payos_enabled, self.payos_reconciliation_enabled, self.commercial_public_payos_enabled,
                            self.payos_payout_enabled, self.commercial_payos_wallet_funding_enabled,
                            self.commercial_payos_seller_funding_enabled))
                    or self.payos_limited_live_after_order_id is None
                    or self.payos_verified_min_order_vnd != 2000
                    or self.payos_frontend_origin != "https://aiflower.id.vn"
                    or self.payos_frontend_origin not in self.frontend_origins
                    or len(self.payos_pilot_customer_ids) != 1 or min(private_owner) <= 0
                    or not private_owner <= self.commercial_owner_customer_ids
                    or not self.commercial_checkout_available_for(self.payos_pilot_customer_ids[0])
                    or len(self.payos_pilot_sku_ids) != 1 or not self.financial_admin_user_ids
                    or self.commercial_finance_approval_mode != "SINGLE_ADMIN"):
                raise ValueError("Limited LIVE payOS requires guarded COD, one Owner Customer and SKU, exact amount and a LIVE watermark")
            if self.payos_limited_live_create_enabled and (not all(live_pilot_actions[1:]) or self.payos_limited_live_quote is None):
                raise ValueError("Limited LIVE payOS link issuance requires Owner-approved quote, webhook and reconciliation")
            if any(live_pilot_actions) and not all(
                key.get_secret_value().strip() for key in (self.payos_client_id, self.payos_api_key, self.payos_checksum_key)
            ):
                raise ValueError("Limited LIVE payOS actions require merchant credentials")
        if self.payos_isolated_pilot_test_enabled:
            if (not self.commercial_live or self.commercial_data_mode != "TEST"
                    or not self.commercial_operational_guard_enabled
                    or self.commercial_cod_after_order_id is None
                    or not self.payos_enabled or not self.payos_reconciliation_enabled
                    or self.commercial_public_payos_enabled or self.payos_payout_enabled
                    or self.commercial_payos_wallet_funding_enabled or self.commercial_payos_seller_funding_enabled
                    or self.payos_verified_min_order_vnd != 2000 or self.commercial_payos_max_order_vnd != 2000
                    or not self.payos_pilot_customer_ids or not self.payos_pilot_sku_ids):
                raise ValueError("Isolated payOS pilot guard is TEST-only, exact 2000 VND, with watermark, customer and SKU allowlists")
        if self.commercial_operational_guard_enabled:
            if not self.commercial_live:
                raise ValueError("Commercial operational guard requires Commercial environment")
            if not self.commercial_cod_checkout_enabled and (self.commercial_checkout_enabled or self.commercial_public_checkout_enabled):
                raise ValueError("Nonfinancial operational launch: checkout requires separately qualified guarded COD")
            forbidden_payos = (
                self.payos_payout_enabled,
                self.commercial_public_payos_enabled,
                self.commercial_payos_wallet_funding_enabled,
                self.commercial_payos_seller_funding_enabled,
                *([] if self.payos_isolated_pilot_test_enabled else [self.payos_enabled, self.payos_reconciliation_enabled]),
            )
            if any(forbidden_payos):
                raise ValueError("Nonfinancial operational launch keeps checkout, provider and wallet financial writes closed")
        if not self.commercial_live:
            if self.self_hosted:
                raise ValueError("SELF_HOSTED requires APP_ENV=commercial_live")
            if self.commercial_public_email_signup_enabled:
                raise ValueError("Commercial public email signup requires APP_ENV=commercial_live")
            if self.commercial_railway_reuse_staging:
                raise ValueError("Reusing the staging infrastructure requires APP_ENV=commercial_live")
            if (self.commercial_checkout_enabled or self.commercial_public_checkout_enabled
                    or self.commercial_public_payos_enabled or self.commercial_payos_wallet_funding_enabled
                    or self.commercial_payos_seller_funding_enabled
                    or self.commercial_pilot_customer_ids
                    or self.commercial_payos_max_order_vnd is not None):
                raise ValueError("Commercial checkout settings require APP_ENV=commercial_live")
            return self
        from app.commercial_runtime import DATABASE, EMBEDDING_NAMESPACE, MEDIA_PATH, REUSED_DATABASE_HOST, REUSED_MEDIA_PATH, RUNTIME_ROLE

        url = make_url(self.database_url)
        self_hosted = self.self_hosted
        if self_hosted and self.commercial_railway_reuse_staging:
            raise ValueError("SELF_HOSTED cannot reuse Railway staging")
        if self_hosted:
            expected_origin = (f"https://{self.self_hosted_academic_host}" if self.self_hosted_academic
                               else "https://aiflower.id.vn" if self.commercial_data_mode == "LIVE"
                               else "https://test.aiflower.id.vn")
            if self.frontend_origins != [expected_origin]:
                raise ValueError("SELF_HOSTED requires its exact TEST or LIVE storefront origin")
        private_host = url.host == "postgres" if self_hosted else (url.host or "").endswith(".railway.internal")
        if (url.get_backend_name() != "postgresql" or url.database != DATABASE or url.username != RUNTIME_ROLE or not url.password
                or not private_host or url.port not in (None, 5432) or url.query):
            raise ValueError("Commercial mode requires its private PostgreSQL database and runtime role")
        if self.commercial_railway_reuse_staging and url.host != REUSED_DATABASE_HOST:
            raise ValueError("Staging reuse requires the approved private PostgreSQL service")
        expected_media = REUSED_MEDIA_PATH if self.commercial_railway_reuse_staging else MEDIA_PATH
        if not self.frontend_origins or self.media_root != expected_media:
            raise ValueError("Commercial mode requires explicit storefront origins and a dedicated media path")
        if self.social_google_signup_enabled or self.social_facebook_enabled:
            raise ValueError("Commercial mode disables legacy social signup and Facebook")
        secret = self.commercial_proxy_secret.get_secret_value()
        if (not 32 <= len(secret) <= 256 or not secret.isascii() or not secret.isalnum()
                or _has_repeated_pattern(secret) or secret in {
                    self.jwt_secret.get_secret_value(), self.delivery_otp_secret.get_secret_value(),
                    self.delivery_otp_legacy_secret.get_secret_value(), self.academic_proxy_secret.get_secret_value(),
                }):
            raise ValueError("Commercial mode requires an independent ingress secret")
        if not 1 <= self.jwt_expire_minutes <= 30 or any(urlsplit(origin).port is not None for origin in self.frontend_origins):
            raise ValueError("Commercial mode requires short sessions and default HTTPS storefront ports")
        if self.public_registration_enabled and (
            self.email_provider != "resend" or not self.email_from.strip() or not self.resend_api_key.get_secret_value().strip()
            or not 1 <= self.otp_expire_minutes <= 30 or not 30 <= self.otp_resend_seconds <= 300
        ):
            raise ValueError("Commercial public registration requires Resend and safe OTP settings")
        if self.social_google_enabled and (
            self.social_google_redirect_origin not in self.frontend_origins
            or not self.social_google_client_id.endswith(".apps.googleusercontent.com")
            or not self.social_google_client_secret.get_secret_value().strip()
        ):
            raise ValueError("Commercial Google OAuth requires a configured client and exact storefront origin")
        if self.social_google_public_signup_enabled and not self.social_google_enabled:
            raise ValueError("Commercial Google signup requires Google OAuth")
        if self.public_registration_enabled or self.social_google_public_signup_enabled:
            terms = urlsplit(self.commercial_terms_url)
            if (not self.commercial_terms_version.strip() or f"{terms.scheme}://{terms.netloc}" not in self.frontend_origins
                    or terms.path in {"", "/"}):
                raise ValueError("Commercial signup requires approved versioned terms on a storefront origin")
            if (self.public_registration_enabled and self.commercial_public_email_signup_enabled
                    and self.commercial_terms_version != "public-registration-2026-12-v2"):
                raise ValueError("Public commercial email signup requires the public registration terms version")
            if self.commercial_terms_version not in {"public-registration-2026-12-v2", "owner-pilot-2026-12-v2"}:
                raise ValueError("Commercial signup requires a current terms publication")
            if (self.public_registration_enabled and self.commercial_public_email_signup_enabled
                    and self.commercial_public_signup_otp_daily_limit >= self.public_registration_otp_daily_limit):
                raise ValueError("Public commercial email signup requires daily OTP capacity reserved for recovery")
            if (self.commercial_data_mode == "LIVE" and self.commercial_owner_pilot_only
                    and self.public_registration_enabled and not self.commercial_public_email_signup_enabled):
                if not self.commercial_owner_signup_roles:
                    raise ValueError("Owner-only live signup requires approved email-to-role mappings")
        if self.grab_webhook_secret.get_secret_value():
            raise ValueError("Commercial mode disables Grab callbacks")
        if self.road_distance_provider not in {"disabled", "vietmap"}:
            raise ValueError("Commercial routing must be disabled or use VIETMAP")
        if self.road_distance_provider == "vietmap" and (
            not self.vietmap_api_key.get_secret_value().strip() or self.vietmap_api_base_url != "https://maps.vietmap.vn"
        ):
            raise ValueError("Commercial VIETMAP requires a key and the official endpoint")
        if self.commercial_public_checkout_enabled and not self.commercial_checkout_enabled:
            raise ValueError("Commercial public checkout requires commercial checkout")
        if self.commercial_checkout_enabled and (
            self.road_distance_provider != "vietmap" or not self.delivery_calendar_enabled
        ):
            raise ValueError("Commercial checkout requires live routing and the delivery calendar")
        if (any(user_id <= 0 for user_id in self.commercial_pilot_customer_ids)
                or (self.commercial_checkout_enabled and not self.commercial_public_checkout_enabled
                    and not self.commercial_pilot_customer_ids)):
            raise ValueError("Commercial pilot checkout requires a valid pilot allowlist")
        if self.commercial_checkout_enabled and (
            self.commercial_pilot_total_vnd is None or self.commercial_pilot_customer_daily_vnd is None
            or self.commercial_pilot_customer_daily_vnd > self.commercial_pilot_total_vnd
        ):
            raise ValueError("Commercial checkout requires aggregate and daily customer exposure limits")
        if any(customer_id <= 0 for customer_id in self.commercial_owner_customer_ids):
            raise ValueError("Commercial Owner accounts must have valid Customer IDs")
        if (self.commercial_data_mode == "LIVE" and self.commercial_checkout_enabled
                and self.commercial_owner_pilot_only
                and not self.commercial_pilot_customer_ids <= self.commercial_owner_customer_ids):
            raise ValueError("Owner-only live checkout requires its entire allowlist to be confirmed Owner accounts")
        if self.payos_reconciliation_enabled and not all(
            value.get_secret_value().strip() for value in (self.payos_client_id, self.payos_api_key, self.payos_checksum_key)
        ):
            raise ValueError("Commercial payOS reconciliation requires merchant credentials")
        if self.commercial_public_payos_enabled and not (self.payos_enabled and self.commercial_public_checkout_enabled):
            raise ValueError("Commercial public payOS requires payOS and public checkout")
        if self.commercial_payos_wallet_funding_enabled and not (
            self.payos_enabled and self.payos_reconciliation_enabled
        ):
            raise ValueError("Commercial wallet funding requires payOS checkout and reconciliation")
        if self.commercial_payos_seller_funding_enabled and not (
            self.commercial_payos_wallet_funding_enabled and self.seller_finance_enabled
        ):
            raise ValueError("Seller wallet funding requires customer wallet funding and seller finance")
        if self.payos_enabled and (
            not self.payos_reconciliation_enabled or not self.commercial_checkout_enabled
            or (not self.commercial_public_payos_enabled and not self.payos_pilot_customer_ids)
            or any(user_id <= 0 for user_id in self.payos_pilot_customer_ids)
            or (not self.commercial_public_checkout_enabled
                and not set(self.payos_pilot_customer_ids) <= self.commercial_pilot_customer_ids)
            or self.commercial_payos_max_order_vnd is None or self.payos_frontend_origin not in self.frontend_origins
        ):
            raise ValueError("Commercial payOS requires reconciliation, checkout, an amount cap and an explicit pilot allowlist or public payOS")
        if self.ai_embedding_url:
            raise ValueError("Commercial non-Gemini embedding endpoints are unavailable")
        if (self.ai_generation_provider == "gemini"
                and any((self.ai_gemini_llm_enabled, self.ai_gemini_vision_enabled, self.ai_gemini_seller_copilot_enabled,
                         self.ai_gemini_admin_logistics_copilot_enabled))
                and not self.ai_gemini_api_key.get_secret_value().strip()):
            raise ValueError("Commercial generation requires a configured Gemini key")
        if self.ai_generation_provider == "openrouter_free" and (
            not self.ai_openrouter_api_key.get_secret_value().strip()
            or self.ai_openrouter_model not in self.ai_openrouter_free_model_allowlist
        ):
            raise ValueError("OpenRouter requires a key and an explicitly reviewed free model")
        if any(not re.fullmatch(r"(?!openai/)[a-z0-9-]+/[a-z0-9._-]+:free", model)
               for model in self.ai_openrouter_free_model_allowlist):
            raise ValueError("Only explicit non-OpenAI :free models are allowed")
        if any(not re.fullmatch(r"[a-z0-9-]+", slug) or slug == "openai"
               for slug in self.ai_openrouter_private_provider_slugs):
            raise ValueError("Invalid private provider allowlist")
        if any(not re.fullmatch(r"[0-9a-f]{64}", digest) for digest in self.commercial_vision_image_sha256):
            raise ValueError("Commercial Vision requires lowercase SHA-256 digests")
        if (self.ai_gemini_vision_enabled and not self.commercial_vision_customer_uploads_enabled
                and (not self.commercial_owner_customer_ids or not self.commercial_vision_image_sha256)):
            raise ValueError("Commercial Vision requires approved images and Owner Customer accounts")
        if self.ai_gemini_embedding_enabled and (
            self.ai_embedding_provider != "gemini" or self.ai_embedding_model != "gemini-embedding-2"
            or self.ai_embedding_version != EMBEDDING_NAMESPACE or self.ai_embedding_dimensions != 1536
            or not self.ai_embedding_api_key.get_secret_value().strip() or not 0 < self.ai_embedding_timeout_seconds <= 5
        ):
            raise ValueError("Commercial embedding requires its approved Gemini profile and namespace")
        if self.ai_semantic_search_enabled and (not self.ai_gemini_embedding_enabled or self.ai_embedding_min_cosine is None):
            raise ValueError("Commercial semantic search requires Gemini and a calibrated cutoff")
        if self.ai_hybrid_retrieval and not self.ai_semantic_search_enabled:
            raise ValueError("Commercial hybrid search requires semantic search")
        return self

    @model_validator(mode="after")
    def validate_academic_demo_settings(self) -> "Settings":
        if not self.academic_demo:
            if not self.commercial_live and (self.public_registration_enabled or self.social_google_public_signup_enabled):
                raise ValueError("Public onboarding requires the dedicated Academic environment")
            return self
        if self.social_google_public_signup_enabled and not self.social_google_enabled:
            raise ValueError("Public Google registration requires Google OAuth")
        if self.public_registration_enabled:
            mail_ready = (
                self.email_from.strip() and self.resend_api_key.get_secret_value().strip()
                if self.email_provider == "resend"
                else self.smtp_username.strip() and self.smtp_password.get_secret_value().strip()
                and (self.email_from.strip() or self.mail_from.strip())
            )
            if not mail_ready:
                raise ValueError("Public email registration requires a configured live sender")
            if not 1 <= self.otp_expire_minutes <= 30 or not 30 <= self.otp_resend_seconds <= 300:
                raise ValueError("Public registration OTP expiry or resend interval is outside its safety bounds")
        database = make_url(self.database_url)
        if (database.database != "ai_flower_academic_demo"
                or database.username != "flower_academic_api"
                or not database.password
                or not (database.host or "").endswith(".railway.internal")
                or database.port not in (None, 5432) or database.query):
            raise ValueError("Academic Demo requires its private PostgreSQL database and runtime role")
        if not 1 <= len(self.frontend_origins) <= 2:
            raise ValueError("Academic Demo requires one or two canonical HTTPS storefront origins")
        for value in self.frontend_origins:
            origin = urlsplit(value)
            if origin.port is not None or "." not in origin.hostname:
                raise ValueError("Academic Demo requires public storefront hostnames on the HTTPS default port")
        if ((self.social_google_enabled or self.social_google_redirect_origin)
                and self.social_google_redirect_origin not in self.frontend_origins):
            raise ValueError("Google OAuth requires an exact storefront origin in SOCIAL_GOOGLE_REDIRECT_ORIGIN")
        if self.social_google_signup_enabled and not self.social_google_signup_allowlist:
            raise ValueError("Google signup requires a nonempty SOCIAL_GOOGLE_SIGNUP_ALLOWLIST")
        if not 1 <= self.jwt_expire_minutes <= 30:
            raise ValueError("Academic Demo requires a session lifetime of at most 30 minutes")
        proxy_secret = self.academic_proxy_secret.get_secret_value()
        if (len(proxy_secret) < 32 or not proxy_secret.isascii() or not proxy_secret.isalnum()
                or _has_repeated_pattern(proxy_secret) or proxy_secret in {
                    self.jwt_secret.get_secret_value(), self.delivery_otp_secret.get_secret_value(),
                    self.delivery_otp_legacy_secret.get_secret_value(),
                }):
            raise ValueError("Academic Demo requires an independent alphanumeric proxy secret")
        if self.ai_semantic_search_enabled and not self.ai_gemini_embedding_enabled:
            raise ValueError("Academic semantic search requires enabled Gemini embedding")
        if self.ai_semantic_search_enabled and self.ai_embedding_min_cosine is None:
            raise ValueError("Academic semantic search requires a calibrated cosine threshold")
        if self.ai_hybrid_retrieval and not self.ai_semantic_search_enabled:
            raise ValueError("Academic hybrid search requires semantic search")
        if self.ai_gemini_embedding_enabled and (
            self.ai_embedding_provider != "gemini" or self.ai_embedding_model != "gemini-embedding-2"
            or self.ai_embedding_version != "gemini-retrieval-academic-v1" or self.ai_embedding_dimensions != 1536
            or not self.ai_embedding_api_key.get_secret_value() or not 0 < self.ai_embedding_timeout_seconds <= 5
        ):
            raise ValueError("Academic embedding requires the approved Gemini profile and key")
        if not self.ai_gemini_embedding_enabled and (
            self.ai_embedding_provider != "openai_compatible" or self.ai_embedding_api_key.get_secret_value()
        ):
            raise ValueError("Academic embedding must be disabled or use the approved Gemini profile")
        if any((self.ai_gemini_llm_enabled, self.ai_gemini_vision_enabled, self.ai_gemini_seller_copilot_enabled)):
            if not self.ai_gemini_api_key.get_secret_value():
                raise ValueError("Academic generation requires a Gemini key")
        if (self.payos_enabled or self.payos_reconciliation_enabled or self.payos_pilot_customer_ids
                or self.payos_payout_enabled
                or self.seller_finance_enabled or self.financial_reconciliation_enabled
                or self.financial_admin_user_ids
                or self.road_distance_provider.strip().casefold() not in {"disabled", "simulated_demo"}
                or self.ai_embedding_url or any(secret.get_secret_value() for secret in (
                    self.payos_client_id, self.payos_api_key, self.payos_checksum_key,
                    self.payos_payout_client_id, self.payos_payout_api_key, self.payos_payout_checksum_key,
                    self.seller_bank_encryption_key, self.grab_webhook_secret,
                    self.vietmap_api_key, self.vietmap_address_api_key,
                ))):
            raise ValueError("Academic Demo requires disabled finance and external payment, routing and AI providers")
        return self


settings = Settings()
