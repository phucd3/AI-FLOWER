from urllib.parse import quote
from uuid import uuid4

from sqlalchemy.engine import URL, make_url
import pytest

from app.config import Settings
from app.railway_staging import RUNTIME_ROLE, StagingError, staging_url, verify_environment


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+psycopg"])
def test_railway_database_url_uses_psycopg_without_changing_credentials(scheme):
    fixture_password = "local@fixture"
    userinfo = f"flower_staging_api:{quote(fixture_password, safe='')}"
    url = f"{scheme}://{userinfo}@db.railway.internal:5432/ai_flower_staging"
    settings = Settings(database_url=url)
    parsed = make_url(settings.database_url)
    assert parsed.drivername == "postgresql+psycopg"
    assert parsed.password == fixture_password


@pytest.mark.parametrize("change", [
    {"host": "public.example.invalid"},
    {"database": "ai_flower_production"},
    {"username": "flower_staging_admin"},
    {"port": 5433},
    {"query": {"hostaddr": "10.0.0.1"}},
])
def test_staging_rejects_database_identity_overrides(change, monkeypatch):
    monkeypatch.setenv("STAGING_DATABASE_HOST", "db.railway.internal")
    valid = URL.create(
        "postgresql",
        username="flower_staging_api",
        password="test-only",
        host="db.railway.internal",
        port=5432,
        database="ai_flower_staging",
    )
    assert staging_url(valid, RUNTIME_ROLE).drivername == "postgresql+psycopg"
    with pytest.raises(StagingError, match="private database"):
        staging_url(valid.set(**change), RUNTIME_ROLE)


def test_staging_requires_matching_railway_identities(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "staging")
    for scope in ("PROJECT", "ENVIRONMENT"):
        fixture_id = str(uuid4())
        monkeypatch.setenv(f"RAILWAY_{scope}_ID", fixture_id)
        monkeypatch.setenv(f"FLOWER_STAGING_{scope}_ID", fixture_id)
    verify_environment()
    monkeypatch.setenv("RAILWAY_PROJECT_ID", "different")
    with pytest.raises(StagingError, match="identity mismatch"):
        verify_environment()
