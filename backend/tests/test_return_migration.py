import sqlite3
from contextlib import closing

import pytest

from migrate_v4_3_failed_delivery_return import NEW_CHECK, OLD_CHECK, migrate


def make_database(path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript(f"""
            CREATE TABLE deliveries (id INTEGER PRIMARY KEY);
            CREATE TABLE delivery_jobs (
                id INTEGER PRIMARY KEY, delivery_id INTEGER REFERENCES deliveries(id),
                status TEXT NOT NULL CHECK ({OLD_CHECK})
            );
            CREATE INDEX jobs_by_status ON delivery_jobs(status);
            CREATE TABLE history (job_id INTEGER REFERENCES delivery_jobs(id));
            CREATE TRIGGER job_log AFTER INSERT ON delivery_jobs BEGIN
                INSERT INTO history VALUES (NEW.id);
            END;
            INSERT INTO deliveries VALUES (1);
            INSERT INTO delivery_jobs VALUES (1, 1, 'CREATED');
        """)


def test_upgrade_repeat_and_restore(tmp_path):
    path = tmp_path / "disposable.db"
    backup = tmp_path / "backup.db"
    restored = tmp_path / "restored.db"
    make_database(path)
    with closing(sqlite3.connect(path)) as original, closing(sqlite3.connect(backup)) as snapshot:
        original.backup(snapshot)
    migrate(path)
    migrate(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO delivery_jobs VALUES (2, 1, 'RETURN_PENDING')")
        assert db.execute("SELECT job_id FROM history ORDER BY job_id").fetchall() == [(1,), (2,)]
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs_by_status'").fetchone()
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        db.commit()
    with closing(sqlite3.connect(backup)) as snapshot, closing(sqlite3.connect(restored)) as db:
        snapshot.backup(db)
        assert db.execute("SELECT * FROM delivery_jobs").fetchall() == [(1, 1, "CREATED")]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE delivery_jobs SET status='RETURN_PENDING'")
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def test_failed_integrity_check_rolls_back_schema_and_rows(tmp_path):
    path = tmp_path / "disposable.db"
    make_database(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE delivery_jobs SET delivery_id=99")
        db.commit()
    with pytest.raises(RuntimeError, match="foreign key"):
        migrate(path)
    with closing(sqlite3.connect(path)) as db:
        ddl = db.execute("SELECT sql FROM sqlite_master WHERE name='delivery_jobs'").fetchone()[0]
        assert OLD_CHECK in ddl and NEW_CHECK not in ddl
        assert db.execute("SELECT delivery_id FROM delivery_jobs").fetchall() == [(99,)]
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs_by_status'").fetchone()
