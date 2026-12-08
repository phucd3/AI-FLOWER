from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from types import SimpleNamespace
from threading import Event

from PIL import Image, PngImagePlugin
from pydantic import SecretStr, ValidationError
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.config import Settings, settings
from app.services import academic_gemini, commercial_vision as vision
from app.services.image_search_service import MAX_IMAGE_BYTES, ImageSearchError, prepare_model_image
from app.services.intent_model import FlowerVision, IntentModelError, IntentQuotaError
from app.services.vision_retrieval import rank_vision_matches


def attributes(**changes):
    return FlowerVision(**(dict(flowers_present="yes", species=["rose"], tones=["pink"], palette="pastel",
                               arrangement="single_species", shape="round", style="classic",
                               primary_species="rose", secondary_species=[], confidence=0.9,
                               quality="clear", visible_flower_count=1) | changes))


def photo():
    output = BytesIO()
    info = PngImagePlugin.PngInfo()
    info.add_text("private", "fixture-address-and-owner")
    Image.new("RGB", (900, 300), "pink").save(output, "PNG", pnginfo=info)
    return output.getvalue()


@pytest.fixture
def enabled(monkeypatch, tmp_path):
    for name, value in dict(app_env="commercial_live", recovery_mode=False, ai_gemini_vision_enabled=True,
                            commercial_vision_customer_uploads_enabled=True,
                            ai_gemini_api_key=SecretStr("fixture-key"), ai_gemini_generation_rpm=5,
                            ai_gemini_generation_rpd=20, ai_gemini_generation_input_tpm=30000,
                            commercial_vision_customer_rpm=2, commercial_vision_customer_rpd=8).items():
        monkeypatch.setattr(settings, name, value)
    engine = create_engine(f"sqlite:///{tmp_path / 'quotas.sqlite'}", connect_args={"check_same_thread": False})
    with engine.begin() as db:
        db.execute(text("CREATE TABLE academic_rate_buckets (scope varchar(100), subject char(64), window_end bigint, hits integer CHECK(hits > 0), PRIMARY KEY(scope,subject,window_end))"))
    monkeypatch.setattr(vision, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(vision, "GENERATION_BUDGET", academic_gemini.GenerationBudget())
    monkeypatch.setattr(vision.time, "time", lambda: 1800000001)
    yield engine
    engine.dispose()


@pytest.mark.parametrize("setting,value,customer,consent,reason", [
    ("commercial_vision_customer_uploads_enabled", False, 1, True, "vision_disabled"),
    ("app_env", "academic_demo", 1, True, "vision_disabled"),
    ("recovery_mode", True, 1, True, "vision_disabled"),
    ("ai_gemini_vision_enabled", False, 1, True, "vision_disabled"),
    (None, None, None, True, "customer_required"),
    (None, None, True, True, "customer_required"),
    (None, None, -1, True, "customer_required"),
    (None, None, 1, False, "consent_required"),
    (None, None, 1, 1, "consent_required"),
])
def test_gates_never_prepare_charge_or_call_provider(enabled, monkeypatch, setting, value, customer, consent, reason):
    if setting:
        monkeypatch.setattr(settings, setting, value)
    monkeypatch.setattr(vision, "prepare_model_image", lambda *args, **kwargs: pytest.fail("Gate leaked image"))
    result = vision.analyze_customer_image(b"private", "image/png", customer_id=customer, consent=consent)
    assert result.reason == reason
    with enabled.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM academic_rate_buckets")) == 0


def test_provider_receives_only_sanitized_jpeg_without_image_cache(enabled, monkeypatch):
    seen = []
    class Provider:
        provider_name = "gemini"
        model = "gemini-3.1-flash-lite"
        def analyze_evaluation_image(self, raw, content_type):
            assert content_type == "image/jpeg" and b"fixture-address" not in raw
            with Image.open(BytesIO(raw)) as image:
                assert image.size == (768, 256) and not image.getexif()
                assert "private" not in image.info
            seen.append(len(raw))
            return attributes()
    monkeypatch.setattr(vision, "configured_generation_provider", Provider)
    academic_gemini._generate.cache_clear()
    before = academic_gemini._generate.cache_info()
    result = vision.analyze_customer_image(photo(), "image/png", customer_id=20, consent=True)
    assert result.status == "recognized" and seen and result.attributes.primary_species == "rose"
    assert academic_gemini._generate.cache_info() == before
    assert set(result.__dict__) == {"status", "reason", "attributes", "retry_after_seconds", "http_status", "provider", "model"}


@pytest.mark.parametrize("changes,reason", [
    (dict(flowers_present="no", species=[], primary_species=None, visible_flower_count=None), "no_flowers"),
    (dict(quality="blurred", visible_flower_count=None), "image_unclear"),
    (dict(quality="insufficient", visible_flower_count=None), "image_unclear"),
    (dict(quality="uncertain", visible_flower_count=None), "image_unclear"),
    (dict(primary_species=None), "species_uncertain"),
    (dict(confidence=0.59), "species_uncertain"),
    (dict(species=["other"], primary_species="other"), "species_uncertain"),
])
def test_semantic_rejections_do_not_claim_recognition(enabled, monkeypatch, changes, reason):
    monkeypatch.setattr(vision, "configured_generation_provider", lambda *args, **kwargs: SimpleNamespace(
        provider_name="gemini", model="gemini-3.1-flash-lite", analyze_evaluation_image=lambda *args: attributes(**changes)))
    result = vision.analyze_customer_image(photo(), "image/png", customer_id=1, consent=True)
    assert result.status == "rejected" and result.reason == reason


@pytest.mark.parametrize("raw,content_type", [(b"", "image/png"), (b"invalid", "image/jpeg"),
    (b"x" * (MAX_IMAGE_BYTES + 1), "image/jpeg"), (b"svg", "image/svg+xml")],
    ids=["empty", "invalid", "oversized", "svg"])
def test_invalid_upload_never_spends_quota(enabled, raw, content_type):
    assert vision.analyze_customer_image(raw, content_type, customer_id=1, consent=True).status == "rejected"
    with enabled.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM academic_rate_buckets")) == 0


def test_animation_format_mismatch_pixels_and_exif_are_checked():
    image = photo()
    with pytest.raises(ImageSearchError):
        prepare_model_image(image, "image/jpeg")
    animated = BytesIO()
    Image.new("RGB", (10, 10), "red").save(animated, "PNG", save_all=True,
        append_images=[Image.new("RGB", (10, 10), "blue")], duration=50, loop=0)
    with pytest.raises(ImageSearchError):
        prepare_model_image(animated.getvalue(), "image/png")
    huge = BytesIO()
    Image.new("1", (5000, 4001)).save(huge, "PNG")
    with pytest.raises(ImageSearchError):
        prepare_model_image(huge.getvalue(), "image/png")
    jpeg = BytesIO()
    exif = Image.Exif()
    exif[270] = "private-address"
    Image.new("RGB", (20, 10), "red").save(jpeg, "JPEG", exif=exif)
    clean = prepare_model_image(jpeg.getvalue(), "image/jpeg")
    assert b"private-address" not in clean


def test_quota_atomic_rollback_and_concurrent_global_limit(enabled, monkeypatch):
    monkeypatch.setattr(settings, "commercial_vision_customer_rpd", 1)
    assert vision._reserve_quotas(1) is None
    assert vision._reserve_quotas(1) is not None
    with enabled.connect() as db:
        assert db.scalar(text("SELECT hits FROM academic_rate_buckets WHERE scope='generation:global:minute'")) == 1
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(vision._reserve_quotas, range(2, 22)))
    assert sum(result is None for result in results) == 4
    with enabled.connect() as db:
        assert db.scalar(text("SELECT hits FROM academic_rate_buckets WHERE scope='generation:global:minute'")) == 5
        assert db.scalar(text("SELECT hits FROM academic_rate_buckets WHERE scope='generation:global:day'")) == 5


@pytest.mark.parametrize("failure,reason", [(IntentQuotaError(120), "provider_quota"),
    (IntentModelError("timeout", code="timeout"), "provider_unavailable")])
def test_failed_attempt_is_charged_once_never_retried(enabled, monkeypatch, failure, reason):
    calls = []
    def generate(*args):
        calls.append(True)
        raise failure
    monkeypatch.setattr(vision, "configured_generation_provider", lambda *args, **kwargs: SimpleNamespace(
        provider_name="gemini", model="gemini-3.1-flash-lite", analyze_evaluation_image=generate))
    result = vision.analyze_customer_image(photo(), "image/png", customer_id=1, consent=True)
    assert result.reason == reason and len(calls) == 1
    with enabled.connect() as db:
        assert db.scalar(text("SELECT hits FROM academic_rate_buckets WHERE scope='generation:global:day'")) == 1
    if isinstance(failure, IntentQuotaError):
        # Simulate another worker without the process-local cooldown.
        monkeypatch.setattr(vision, "GENERATION_BUDGET", academic_gemini.GenerationBudget())
        assert vision.analyze_customer_image(photo(), "image/png", customer_id=2, consent=True).reason == "vision_quota"
        assert len(calls) == 1


def test_bounded_inflight_generation_rejects_second_call_before_quota(enabled, monkeypatch):
    entered, release = Event(), Event()
    def generate(*args):
        entered.set()
        assert release.wait(5)
        return attributes()
    monkeypatch.setattr(vision, "configured_generation_provider", lambda *args, **kwargs: SimpleNamespace(
        provider_name="gemini", model="gemini-3.1-flash-lite", analyze_evaluation_image=generate))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(vision.analyze_customer_image, photo(), "image/png", customer_id=1, consent=True)
        assert entered.wait(5)
        try:
            second = vision.analyze_customer_image(photo(), "image/png", customer_id=2, consent=True)
            assert second.reason == "generation_busy" and second.http_status == 429
            with enabled.connect() as db:
                assert db.scalar(text("SELECT hits FROM academic_rate_buckets WHERE scope='generation:global:day'")) == 1
        finally:
            release.set()
        assert first.result().status == "recognized"


def test_quota_storage_failure_fails_closed_before_provider(enabled, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError
    def unavailable(*args):
        raise SQLAlchemyError("fixture")
    monkeypatch.setattr(vision, "_reserve_quotas", unavailable)
    monkeypatch.setattr(vision, "configured_generation_provider", lambda *args, **kwargs: pytest.fail("Provider must not run"))
    result = vision.analyze_customer_image(photo(), "image/png", customer_id=1, consent=True)
    assert result.reason == "quota_unavailable" and result.http_status == 503
    assert vision.GENERATION_BUDGET.in_flight is False


def test_commercial_text_and_vision_share_one_durable_generation_budget(enabled, monkeypatch):
    monkeypatch.setattr(settings, 'ai_gemini_free_tier_verified', True)
    monkeypatch.setattr(academic_gemini, "GENERATION_BUDGET", vision.GENERATION_BUDGET)
    monkeypatch.setattr(academic_gemini, "configured_generation_provider", lambda *args, **kwargs: SimpleNamespace(
        draft_evaluation_card_message=lambda *args: SimpleNamespace(message="fixture")))
    assert academic_gemini._uncached_generate("card", "birthday", "mother") == "fixture"
    assert vision._reserve_quotas(1) is None
    with enabled.connect() as db:
        assert db.scalar(text("SELECT hits FROM academic_rate_buckets WHERE scope='generation:global:day'")) == 2
        assert db.scalar(text("SELECT count(*) FROM academic_rate_buckets WHERE scope='vision:customer:day'")) == 1


def test_unavailable_private_generation_does_not_drain_shared_quota_or_block_public_mode(enabled, monkeypatch):
    monkeypatch.setattr(settings, 'ai_generation_provider', 'openrouter_free')
    monkeypatch.setattr(settings, 'ai_openrouter_model', 'meta/muse-ember-1.1:free')
    monkeypatch.setattr(settings, 'ai_openrouter_production_terms_verified', True)
    monkeypatch.setattr(settings, 'ai_openrouter_zdr_only_verified', False)
    monkeypatch.setattr(academic_gemini, 'GENERATION_BUDGET', vision.GENERATION_BUDGET)
    monkeypatch.setattr(academic_gemini, 'configured_generation_provider', lambda **kwargs: SimpleNamespace(
        draft_evaluation_card_message=lambda *args: SimpleNamespace(message='fixture')))
    for _ in range(5):
        with pytest.raises(IntentModelError, match='ZDR'):
            academic_gemini._uncached_generate('intent', 'private fixture')
    with enabled.connect() as db:
        assert db.scalar(text('SELECT count(*) FROM academic_rate_buckets')) == 0
    assert vision.GENERATION_BUDGET.in_flight is False
    assert academic_gemini._uncached_generate('card', 'birthday', 'mother') == 'fixture'
    with enabled.connect() as db:
        assert db.scalar(text("SELECT hits FROM academic_rate_buckets WHERE scope='generation:global:day'")) == 1


@pytest.mark.parametrize("changes", [dict(confidence=float("nan")), dict(confidence=1.1),
    dict(primary_species="lily"), dict(secondary_species=["rose"]), dict(species=["rose", "rose"]),
    dict(quality="blurred"), dict(visible_flower_count=0),
    dict(species=["rose", "lily"], arrangement="mixed")])
def test_output_contract_rejects_inconsistent_observations(changes):
    with pytest.raises(ValidationError):
        attributes(**changes)


def test_main_species_precedes_color_and_secondary_is_disclosed():
    products = [SimpleNamespace(id=1, flower_type="Hoa Ly, Hoa hồng, Cẩm chướng", color="Hồng Pastel"),
                SimpleNamespace(id=2, flower_type="Hoa hồng", color="Trắng"),
                SimpleNamespace(id=3, flower_type="Tulip", color="Hồng Pastel")]
    matches = rank_vision_matches(attributes(), products)
    assert [match.product_id for match in matches] == [2, 1]
    assert matches[0].match_kind == "primary_species"
    assert matches[1].match_kind == "secondary_species" and "không phải" in matches[1].explanation
    assert not rank_vision_matches(attributes(quality="blurred", visible_flower_count=None), products)


def test_mixed_and_new_species_have_grounded_matching():
    mixed = attributes(species=["rose", "lily"], secondary_species=["lily"], arrangement="mixed")
    products = [SimpleNamespace(id=1, flower_type="Hoa Ly, Hoa hồng", color="Hồng"),
                SimpleNamespace(id=2, flower_type="Hoa hồng", color="Trắng"),
                SimpleNamespace(id=3, flower_type="Hoa Ly", color="Hồng")]
    assert [match.product_id for match in rank_vision_matches(mixed, products)] == [2, 1, 3]
    for species, flower_type in (("daisy", "Cúc daisy"), ("dandelion", "Bồ công anh")):
        result = rank_vision_matches(attributes(species=[species], primary_species=species),
                                     [SimpleNamespace(id=4, flower_type=flower_type, color="Hồng")])
        assert result[0].match_kind == "primary_species"


def test_raw_image_never_enters_academic_lru_cache(monkeypatch):
    calls = []
    monkeypatch.setattr(academic_gemini, "_uncached_generate", lambda *args: calls.append(args[0]) or "result")
    academic_gemini._generate.cache_clear()
    academic_gemini._generate("vision", b"private", "image/jpeg")
    academic_gemini._generate("vision", b"private", "image/jpeg")
    assert calls == ["vision", "vision"] and academic_gemini._generate.cache_info().currsize == 0


def test_upload_config_cannot_enable_outside_commercial_vision():
    assert not Settings(_env_file=None).commercial_vision_customer_uploads_enabled
    with pytest.raises(ValidationError):
        Settings(_env_file=None, commercial_vision_customer_uploads_enabled=True)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, commercial_vision_timeout_seconds=21)
