"""Bind a self-hosted commercial process to approved restored storage."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
from uuid import UUID

from sqlalchemy import text


IDENTITY_PATH = Path("/etc/ai-flower/identity.json")
MEDIA_MARKER = ".ai-flower-deployment"
# Constant across revisions and deployments on the same database.
WRITER_LOCK = 0x4149464C4F574552


def _mount_options(path):
    target = str(path).replace("\\", "\\134").replace(" ", "\\040")
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[4] == target:
            return set(fields[5].split(","))
    return set()


def _read_root_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_size > 4096:
        raise ValueError("Unsafe identity file")
    return path.read_text(encoding="utf-8")


def verify_local_identity(mode, media):
    try:
        if "ro" not in _mount_options(IDENTITY_PATH):
            raise ValueError("Missing read-only identity mount")
        identity = json.loads(_read_root_file(IDENTITY_PATH))
        if set(identity) != {"deployment_id", "data_mode", "postgres_system_identifier"}:
            raise ValueError("Unexpected identity fields")
        deployment = UUID(identity["deployment_id"])
        system_id = identity["postgres_system_identifier"]
        if (str(deployment) != identity["deployment_id"] or not deployment.int
                or identity["data_mode"] != mode or not re.fullmatch(r"[1-9][0-9]{0,19}", system_id)):
            raise ValueError("Deployment identity mismatch")
        if (media.resolve(strict=True) != media or not media.is_dir()
                or "rw" not in _mount_options(media) or not os.access(media, os.W_OK | os.X_OK)
                or _read_root_file(media / MEDIA_MARKER).strip() != str(deployment)):
            raise ValueError("Media identity mismatch")
    except (OSError, ValueError, TypeError, AttributeError):
        raise RuntimeError("SELF_HOSTED identity or persistent media verification failed") from None
    return system_id


@contextmanager
def hold_writer_lock(engine, media, expected_system_id):
    """Hold the Linux media fence and the PostgreSQL session lock until exit."""
    import fcntl

    fd = os.open(media, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("SELF_HOSTED media is already in use") from None
        with engine.connect() as connection:
            identity = connection.execute(text("""
                SELECT system_identifier::text,
                       EXISTS (SELECT FROM pg_extension WHERE extname = 'vector'),
                       pg_is_in_recovery()
                FROM pg_control_system()
            """)).one()
            if tuple(identity) != (expected_system_id, True, False):
                raise RuntimeError("SELF_HOSTED PostgreSQL cluster or pgvector identity mismatch")
            if not connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": WRITER_LOCK}):
                raise RuntimeError("SELF_HOSTED PostgreSQL writer is already active")
            pid = connection.scalar(text("SELECT pg_backend_pid()"))
            connection.commit()
            try:
                yield pid
            finally:
                # Closing the SQLAlchemy Connection alone returns its session to the pool.
                # Closing the physical session also releases its advisory lock.
                connection.invalidate()
    finally:
        os.close(fd)


def writer_lock_held(engine, pid):
    if pid is None:
        return False
    with engine.connect() as connection:
        return connection.scalar(text("""
            SELECT EXISTS (SELECT FROM pg_locks
                WHERE locktype = 'advisory' AND pid = :pid AND granted AND mode = 'ExclusiveLock'
                  AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
                  AND classid::bigint = :upper AND objid::bigint = :lower AND objsubid = 1)
        """), {"pid": pid, "upper": WRITER_LOCK >> 32, "lower": WRITER_LOCK & 0xffffffff})
