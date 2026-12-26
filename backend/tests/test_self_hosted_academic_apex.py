"""The opt-in academic deployment admits one exact origin and an isolated TEST database."""

import pytest
from pydantic import ValidationError

from app import commercial_runtime, self_hosted_runtime
from test_commercial_runtime import commercial_settings


APEX = "aiflower.id.vn"
TEST = "test.aiflower.id.vn"


def academic_settings(host=APEX, **overrides):
    values = {
        "commercial_runtime_platform": "SELF_HOSTED_ACADEMIC",
        "self_hosted_academic_host": host,
        "cors_frontend_origins": f"https://{host}",
        "database_url": "postgresql://flower_commercial_api:fixture@postgres/ai_flower_commercial",
        "commercial_operational_guard_enabled": True,
        "ai_local_visual_search_enabled": True,
        "ai_standalone_image_search_enabled": True,
    }
    return commercial_settings(**(values | overrides))


@pytest.mark.parametrize("host", [APEX, TEST])
def test_academic_platform_checks_single_host_and_reuses_local_test_identity(host, monkeypatch):
    cfg = academic_settings(host)
    assert cfg.self_hosted and cfg.self_hosted_academic
    assert cfg.self_hosted_academic_features_available and cfg.self_hosted_academic_image_search_available
    assert cfg.frontend_origins == [f"https://{host}"]
    assert cfg.protected_storefront and cfg.commercial_operational_guard_enabled

    def verify_local(mode, media):
        assert mode == "TEST" and media == commercial_runtime.MEDIA_PATH
        return "123"

    monkeypatch.setattr(self_hosted_runtime, "verify_local_identity", verify_local)
    monkeypatch.setattr(commercial_runtime, "verify_environment", lambda **_: pytest.fail("Used Railway"))
    assert commercial_runtime.verify_deployment(cfg) == "123"


@pytest.mark.parametrize("overrides", [
    {"self_hosted_academic_host": None},
    {"self_hosted_academic_host": "attacker.invalid"},
    {"cors_frontend_origins": f"https://{TEST}"},
    {"cors_frontend_origins": f"https://{APEX},https://{TEST}"},
    {"commercial_data_mode": "LIVE"},
    {"commercial_operational_guard_enabled": False},
    {"commercial_railway_reuse_staging": True},
    {"commercial_public_checkout_enabled": True},
    {"public_registration_enabled": True},
    {"payos_enabled": True},
    {"payos_api_key": "fixture-external"},
    {"resend_api_key": "fixture-external"},
    {"ai_gemini_api_key": "fixture-external"},
    {"seller_bank_encryption_key": "fixture-external"},
    {"vietmap_address_api_key": "fixture-external"},
    {"vietmap_api_key": "fixture-routing", "road_distance_provider": "vietmap", "vietmap_max_retries": 1},
])
def test_academic_platform_rejects_unpinned_origin_and_providers(overrides):
    with pytest.raises(ValidationError):
        academic_settings(**overrides)


def test_switch_to_route_only_profile_can_be_authorized():
    cfg = academic_settings(road_distance_provider="vietmap", vietmap_api_key="fixture-routing",
                            vietmap_max_retries=0)
    assert cfg.road_distance_provider == "vietmap"
    assert not cfg.vietmap_address_api_key.get_secret_value()


@pytest.mark.parametrize(("field", "maximum"), [
    ("academic_vietmap_route_daily_limit", 12),
    ("academic_vietmap_address_daily_limit", 20),
    ("academic_vietmap_autocomplete_daily_limit", 20),
    ("academic_vietmap_reverse_daily_limit", 12),
    ("academic_vietmap_geocode_daily_limit", 12),
])
def test_academic_provider_limits_are_configurable_down_but_bounded(field, maximum, monkeypatch):
    assert getattr(academic_settings(TEST), field) == maximum
    monkeypatch.setenv(field.upper(), str(maximum - 1))
    assert getattr(academic_settings(TEST), field) == maximum - 1
    for invalid in (0, maximum + 1):
        monkeypatch.setenv(field.upper(), str(invalid))
        with pytest.raises(ValidationError):
            academic_settings(TEST)


def test_address_requires_explicit_protected_test_scope():
    values = {
        "self_hosted_academic_vietmap_address_enabled": True,
        "academic_vietmap_address_queries": ("Synthetic public place",),
        "vietmap_address_api_key": "fixture-address",
    }
    assert academic_settings(TEST, **values).academic_vietmap_address_available
    for host, overrides in (
        (APEX, {}),
        (TEST, {"vietmap_address_api_key": ""}),
        (TEST, {"academic_vietmap_address_queries": ("Too  many spaces",)}),
        (TEST, {"self_hosted_academic_vietmap_address_enabled": False}),
    ):
        with pytest.raises(ValidationError):
            academic_settings(host, **(values | overrides))


def test_seller_voucher_writes_are_default_off_and_require_exact_academic_profile():
    assert not academic_settings().academic_seller_voucher_writes_available
    enabled = academic_settings(self_hosted_academic_seller_vouchers_enabled=True)
    assert enabled.academic_seller_voucher_writes_available and enabled.commercial_operational_guard_enabled
    with pytest.raises(ValidationError, match="Seller voucher writes require"):
        academic_settings(commercial_runtime_platform="SELF_HOSTED", self_hosted_academic_host=None,
                          self_hosted_academic_features_enabled=True, self_hosted_academic_seller_vouchers_enabled=True)
