"""Read an existing SQLite snapshot and produce a separate upgraded disposable copy."""
import argparse
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile


def migrate_copy(source, output):
    source, output = Path(source).resolve(strict=True), Path(output).resolve()
    if source == output or output.exists():
        raise ValueError("Output must be a new file; the source is read-only")
    script = Path(__file__).resolve()
    with tempfile.TemporaryDirectory(dir=output.parent, prefix="review-upgrade-") as tmp:
        copy = Path(tmp) / "disposable.sqlite"
        from contextlib import closing
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as old, closing(sqlite3.connect(copy)) as new:
            old.backup(new)
        env = {key: val for key, val in os.environ.items() if key.upper() in
               {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE", "APPDATA"}}
        env.update(APP_ENV="test", DATABASE_URL="sqlite:///" + copy.as_posix(), MEDIA_ROOT=str(Path(tmp) / "media"))
        for key in ("JWT_SECRET", "DELIVERY_OTP_SECRET", "DELIVERY_OTP_LEGACY_SECRET"):
            env[key] = secrets.token_hex(32)
        result = subprocess.run([sys.executable, str(script), "--upgrade-disposable-copy"], cwd=tmp, env=env)
        result.check_returncode()
        # Atomic exclusive publication. The original and any concurrently-created output survive failure.
        os.link(copy, output)


def upgrade_worker():
    from app.database import engine
    from app.review_migration import upgrade_reviews
    from app.services.grab_webhook_log import upgrade_webhook_log
    target = Path.cwd() / "disposable.sqlite"
    if (engine.url.get_backend_name() != "sqlite" or Path(engine.url.database) != target or
            not target.is_file() or not target.parent.name.startswith("review-upgrade-")):
        raise RuntimeError("Refusing update outside the disposable migration copy")
    try:
        with engine.connect() as c:
            c.exec_driver_sql("PRAGMA foreign_keys=OFF")
            c.exec_driver_sql("PRAGMA legacy_alter_table=ON")
            c.exec_driver_sql("BEGIN IMMEDIATE")
            upgrade_reviews(c)
            upgrade_webhook_log(c)
            c.commit()
    finally:
        engine.dispose()


if __name__ == "__main__":
    if sys.argv[1:] == ["--upgrade-disposable-copy"]:
        upgrade_worker()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--source", required=True, type=Path)
        parser.add_argument("--output", required=True, type=Path)
        args = parser.parse_args()
        migrate_copy(args.source, args.output)
