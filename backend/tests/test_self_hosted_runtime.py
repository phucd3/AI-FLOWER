"""Admission and media checks without connecting to a deployment."""
import json
import sys

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from app import commercial_runtime, self_hosted_runtime
from test_commercial_runtime import commercial_settings
from test_image_vector_store import image_pg  # noqa: F401


PRIVATE_DATABASE = "postgresql://flower_commercial_api:fixture@postgres/ai_flower_commercial"
TEST_HOST = "https://test.aiflower.id.vn"


def test_self_hosted_requires_own_private_database_and_preserves_railway():
    assert commercial_settings().commercial_runtime_platform == "RAILWAY"
    settings = commercial_settings(commercial_runtime_platform="SELF_HOSTED", database_url=PRIVATE_DATABASE,
                                   cors_frontend_origins=TEST_HOST)
    assert settings.commercial_runtime_platform == "SELF_HOSTED"
    with pytest.raises(ValidationError, match="private PostgreSQL"):
        commercial_settings(database_url=PRIVATE_DATABASE)
    with pytest.raises(ValidationError, match="private PostgreSQL"):
        commercial_settings(commercial_runtime_platform="SELF_HOSTED", cors_frontend_origins=TEST_HOST)
    with pytest.raises(ValidationError, match="cannot reuse Railway staging"):
        commercial_settings(commercial_runtime_platform="SELF_HOSTED", database_url=PRIVATE_DATABASE,
                            commercial_railway_reuse_staging=True)
    with pytest.raises(ValidationError, match="exact TEST or LIVE storefront origin"):
        commercial_settings(commercial_runtime_platform="SELF_HOSTED", database_url=PRIVATE_DATABASE,
                            cors_frontend_origins="https://aiflower.id.vn")


def test_self_hosted_uses_local_identity_instead_of_railway(monkeypatch):
    cfg = commercial_settings(commercial_runtime_platform="SELF_HOSTED", database_url=PRIVATE_DATABASE,
                              cors_frontend_origins=TEST_HOST)
    monkeypatch.setattr(commercial_runtime, "verify_environment", lambda **_: pytest.fail("Called Railway"))
    monkeypatch.setattr(self_hosted_runtime, "verify_local_identity",
                        lambda mode, media: "123" if (mode, media) == ("TEST", cfg.media_root) else None)
    assert commercial_runtime.verify_deployment(cfg) == "123"


@pytest.mark.parametrize("mismatch", [None, "data mode", "postgres", "mount", "marker", "anchor"])
def test_self_hosted_verifies_the_restored_volume(monkeypatch, tmp_path, mismatch):
    identity = tmp_path / "identity.json"
    media = tmp_path / "media"
    media.mkdir()
    deployment_id = "e35c6fc1-8d08-45f6-96e5-45bd01c4aade"
    files = {
        identity: json.dumps({
            "deployment_id": deployment_id,
            "data_mode": "LIVE" if mismatch == "data mode" else "TEST",
            "postgres_system_identifier": "wrong" if mismatch == "postgres" else "123456",
        }),
        media / self_hosted_runtime.MEDIA_MARKER: "other" if mismatch == "marker" else deployment_id,
    }
    monkeypatch.setattr(self_hosted_runtime, "IDENTITY_PATH", identity)
    monkeypatch.setattr(self_hosted_runtime, "_read_root_file", files.__getitem__)
    monkeypatch.setattr(self_hosted_runtime, "_mount_options", lambda path: (
        ({"ro"} if mismatch != "anchor" else {"rw"}) if path == identity else
        ({"rw"} if mismatch != "mount" else set())
    ))
    if mismatch is None:
        assert self_hosted_runtime.verify_local_identity("TEST", media) == "123456"
    else:
        with pytest.raises(RuntimeError, match="persistent media verification failed"):
            self_hosted_runtime.verify_local_identity("TEST", media)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux flock is required")
def test_writer_fences_media_and_postgresql_until_clean_exit(image_pg, tmp_path):
    _, engine = image_pg
    with engine.connect() as connection:
        system_id = connection.scalar(text("SELECT system_identifier::text FROM pg_control_system()"))
    media = tmp_path / "media"
    other_media = tmp_path / "other-media"
    media.mkdir()
    other_media.mkdir()

    with pytest.raises(RuntimeError, match="cluster or pgvector"):
        with self_hosted_runtime.hold_writer_lock(engine, media, "1"):
            pytest.fail("accepted a different PostgreSQL cluster")

    with self_hosted_runtime.hold_writer_lock(engine, media, system_id) as pid:
        assert self_hosted_runtime.writer_lock_held(engine, pid)
        with pytest.raises(RuntimeError, match="media is already in use"):
            with self_hosted_runtime.hold_writer_lock(engine, media, system_id):
                pytest.fail("accepted a second writer on the same media")
        with pytest.raises(RuntimeError, match="PostgreSQL writer is already active"):
            with self_hosted_runtime.hold_writer_lock(engine, other_media, system_id):
                pytest.fail("accepted a second writer on the same database")
    assert not self_hosted_runtime.writer_lock_held(engine, pid)
    with self_hosted_runtime.hold_writer_lock(engine, media, system_id) as new_pid:
        assert self_hosted_runtime.writer_lock_held(engine, new_pid)
