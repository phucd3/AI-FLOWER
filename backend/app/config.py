from pathlib import Path
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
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


class Settings(BaseSettings):
    @property
    def demo_wallet_topup_enabled(self) -> bool:
        return self.app_env.strip().lower() in {"demo", "test", "integration-test"}

    app_env: str = "development"
    recovery_mode: bool = False
    payos_enabled: bool = False
    payos_reconciliation_enabled: bool = False
    payos_pilot_customer_ids: list[int] = Field(default_factory=list)
    payos_client_id: SecretStr = SecretStr("")
    payos_api_key: SecretStr = SecretStr("")
    payos_checksum_key: SecretStr = SecretStr("")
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
    vietmap_connect_timeout_seconds: float = 3.0
    vietmap_read_timeout_seconds: float = 5.0
    vietmap_max_retries: int = 2
    # Retained as a compatibility setting for any existing consumers. New
    # adapter code uses the separate connect/read timeout fields above.
    vietmap_timeout_seconds: float = 5.0
    delivery_average_speed_kmh: float = 20.0
    delivery_preparation_minutes: int = 0
    location_retention_days: int = 30
    location_retention_cleanup_interval_seconds: int = 86400
    location_event_min_interval_seconds: int = 300
    ai_embedding_url: str = ""
    ai_embedding_api_key: SecretStr = SecretStr("")
    ai_embedding_model: str = ""
    ai_embedding_version: str = ""
    ai_embedding_timeout_seconds: float = 5.0
    ai_embedding_dimensions: int = 1536
    ai_embedding_candidate_limit: int = 100
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    @field_validator("database_url")
    @classmethod
    def use_installed_postgres_driver(cls, value: str) -> str:
        scheme, separator, rest = value.partition("://")
        if separator and scheme in {"postgres", "postgresql"}:
            return "postgresql+psycopg://" + rest
        return value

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
        return self.app_env.strip().casefold() in {"production", "prod"}

    @property
    def frontend_origins(self) -> list[str]:
        return list(dict.fromkeys(origin.strip() for origin in self.cors_frontend_origins.split(",") if origin.strip()))

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if not self.production:
            return self
        try:
            backend = make_url(self.database_url).get_backend_name()
        except (ArgumentError, ValueError):
            raise ValueError("Production database configuration is invalid") from None
        if backend != "postgresql":
            raise ValueError("Production requires PostgreSQL")
        if self.demo_otp_sink_enabled or self.road_distance_provider.strip().casefold() == "simulated_demo":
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


settings = Settings()
