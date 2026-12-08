"""Durable customer Vision quotas on the guarded disposable PostgreSQL only."""

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from app.config import settings
from app.database import SessionLocal
from app.services import commercial_vision as vision


def test_vision_quota_postgresql_atomic_race_cooldown_and_no_business_writes(monkeypatch):
    # The repository integration conftest verifies DB role, container marker and
    # isolated target before this function can run. No provider is constructed.
    with SessionLocal.begin() as db:
        db.execute(text("""CREATE TABLE IF NOT EXISTS academic_rate_buckets (
            scope varchar(100) NOT NULL, subject char(64) NOT NULL,
            window_end bigint NOT NULL, hits integer NOT NULL CHECK(hits > 0),
            PRIMARY KEY(scope, subject, window_end))"""))
        before = tuple(db.execute(text("""SELECT
            (SELECT count(*) FROM users), (SELECT count(*) FROM orders),
            (SELECT count(*) FROM wallet_transactions), (SELECT count(*) FROM products)
        """)).one())
    for name, value in dict(ai_gemini_generation_rpm=5, ai_gemini_generation_rpd=20,
                             ai_gemini_generation_input_tpm=30000,
                             commercial_vision_customer_rpm=2,
                             commercial_vision_customer_rpd=1).items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(vision.time, "time", lambda: 1800000001)
    # Non-image commercial generation uses the same durable global rows.
    assert vision._reserve_quotas() is None
    assert vision._reserve_quotas(1) is None
    assert vision._reserve_quotas(1) is not None
    with SessionLocal() as db:
        assert db.scalar(text("SELECT hits FROM academic_rate_buckets WHERE scope='generation:global:minute'")) == 2
    with ThreadPoolExecutor(max_workers=16) as pool:
        accepted = list(pool.map(vision._reserve_quotas, range(2, 42)))
    assert sum(value is None for value in accepted) == 3
    with SessionLocal() as db:
        assert db.scalar(text("SELECT hits FROM academic_rate_buckets WHERE scope='generation:global:day'")) == 5
        assert db.scalar(text("SELECT hits FROM academic_rate_buckets WHERE scope='generation:global:minute'")) == 5
        assert db.scalar(text("SELECT count(*) FROM academic_rate_buckets WHERE scope='vision:customer:day'")) == 4
        assert not db.scalar(text("SELECT count(*) FROM academic_rate_buckets WHERE length(subject) != 64"))
    vision._record_cooldown(120)
    monkeypatch.setattr(vision.time, "time", lambda: 1800000061)
    assert vision._reserve_quotas(50) == 60
    monkeypatch.setattr(vision.time, "time", lambda: 1800000121)
    assert vision._reserve_quotas(50) is None
    with SessionLocal() as db:
        after = tuple(db.execute(text("""SELECT
            (SELECT count(*) FROM users), (SELECT count(*) FROM orders),
            (SELECT count(*) FROM wallet_transactions), (SELECT count(*) FROM products)
        """)).one())
    assert before == after
