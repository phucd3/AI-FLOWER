"""SQLite-only table rebuild for the approved RETURN_PENDING DeliveryJob state.

This migration refuses files that are not clearly disposable audit copies.
Run it with an explicit SQLite file path; it never reads application .env files.
"""
from __future__ import annotations

import argparse
import re
import sqlite3
from pathlib import Path


OLD_CHECK = "status IN ('CREATED','SEARCHING_DRIVER','DRIVER_ASSIGNED','DRIVER_ACCEPTED','DRIVER_TO_SHOP','ARRIVED_AT_SHOP','PICKED_UP','DRIVER_TO_CUSTOMER','ARRIVED_AT_CUSTOMER','DELIVERED','CANCELLED','FAILED','EXPIRED')"
NEW_CHECK = "status IN ('CREATED','SEARCHING_DRIVER','DRIVER_ASSIGNED','DRIVER_ACCEPTED','DRIVER_TO_SHOP','ARRIVED_AT_SHOP','PICKED_UP','DRIVER_TO_CUSTOMER','ARRIVED_AT_CUSTOMER','RETURN_PENDING','DELIVERED','CANCELLED','FAILED','EXPIRED')"


def verify_migration(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise RuntimeError("SQLite integrity check failed")
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("SQLite foreign key check failed")
    ddl = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='delivery_jobs'"
    ).fetchone()[0]
    if NEW_CHECK not in ddl:
        raise RuntimeError("RETURN_PENDING constraint was not installed")


def migrate(database: Path) -> None:
    database = database.resolve()
    if not database.is_file() or not any(tag in database.name.lower() for tag in ("audit", "disposable")):
        raise SystemExit("Refusing migration: provide an existing disposable audit SQLite file.")

    connection = sqlite3.connect(database)
    connection.execute("PRAGMA foreign_keys=OFF")
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='delivery_jobs'"
        ).fetchone()
        if not row or not row[0]:
            raise RuntimeError("delivery_jobs table not found")
        ddl = row[0]
        if NEW_CHECK in ddl:
            verify_migration(connection)
            connection.rollback()
            print("RETURN_PENDING already present; no changes made.")
            return
        status_check = re.search(r"CHECK\s*\(\s*status\b", ddl, re.IGNORECASE) is not None
        if OLD_CHECK not in ddl and status_check:
            raise RuntimeError("Unexpected delivery_jobs status constraint; refusing to rewrite the table")
        if OLD_CHECK not in ddl and "status VARCHAR(32) NOT NULL DEFAULT 'CREATED'" not in ddl:
            raise RuntimeError("Unexpected delivery_jobs status column; refusing to rewrite the table")

        indices = [r[0] for r in connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='delivery_jobs' AND sql IS NOT NULL"
        )]
        triggers = [r[0] for r in connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='delivery_jobs' AND sql IS NOT NULL"
        )]
        columns = [r[1] for r in connection.execute("PRAGMA table_info(delivery_jobs)")]
        if not columns:
            raise RuntimeError("Could not inspect delivery_jobs columns")

        new_ddl = ddl.replace("CREATE TABLE delivery_jobs", "CREATE TABLE delivery_jobs__new", 1)
        if OLD_CHECK in ddl:
            new_ddl = new_ddl.replace(OLD_CHECK, NEW_CHECK, 1)
        else:
            new_ddl = new_ddl.rstrip().removesuffix(")") + f",\n                CONSTRAINT ck_delivery_jobs_status CHECK ({NEW_CHECK})\n            )"
        connection.execute(new_ddl)
        names = ",".join('"' + name.replace('"', '""') + '"' for name in columns)
        connection.execute(f"INSERT INTO delivery_jobs__new ({names}) SELECT {names} FROM delivery_jobs")
        connection.execute("DROP TABLE delivery_jobs")
        connection.execute("ALTER TABLE delivery_jobs__new RENAME TO delivery_jobs")
        for statement in indices + triggers:
            connection.execute(statement)
        verify_migration(connection)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    print("Migration applied to disposable audit SQLite; quick_check=ok; foreign_key_violations=0.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True, type=Path)
    args = parser.parse_args()
    migrate(args.database)
