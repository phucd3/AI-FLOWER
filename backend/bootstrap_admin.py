"""Interactively bootstrap the first ADMIN in an owner-approved dev database.

This utility intentionally refuses to operate until an authoritative,
owner-approved development database fingerprint source is configured. It never
prints the configured database URL, password, or password hash.
"""

from __future__ import annotations

import getpass
import hmac
import ipaddress
import sys
from dataclasses import dataclass
from typing import NoReturn

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select, text
from sqlalchemy.engine import URL, Connection, make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session


LOCK_NAMESPACE = 0x4149
LOCK_ID = 0x464C4F57
MIN_PASSWORD_LENGTH = 12
MAX_BCRYPT_PASSWORD_BYTES = 72


class BootstrapAbort(Exception):
    """Expected fail-closed conditions that should not print a traceback."""


@dataclass(frozen=True)
class DevelopmentDatabaseFingerprint:
    """Required values that must come from a trusted owner-managed source."""

    environment: str
    configured_host: str
    configured_port: int
    database_name: str
    server_address: str
    server_port: int
    session_principal: str
    effective_principal: str


@dataclass(frozen=True)
class DatabaseIdentity:
    database_name: str
    server_address: str | None
    server_port: int | None
    session_principal: str
    effective_principal: str


def stop(message: str, exit_code: int = 2) -> NoReturn:
    print(message, file=sys.stderr)
    raise SystemExit(exit_code)


def load_approved_development_fingerprint() -> DevelopmentDatabaseFingerprint:
    """Return a fingerprint from an approved source, or fail closed.

    No owner-managed, approved development fingerprint source exists in the
    repository/handoff evidence inspected for this change. Do not replace this
    guard with CLI arguments, a self-set environment marker, or guessed values.
    Wire this to a trusted source only after its owner and provenance are
    approved.
    """
    raise BootstrapAbort(
        "BLOCKED: no owner-approved development database fingerprint source is "
        "configured. No application settings were loaded and no database "
        "connection was attempted."
    )


def normalize_email(raw_email: str) -> str:
    """Use the same email-validator normalization used by the API EmailStr."""
    try:
        return validate_email(raw_email.strip(), check_deliverability=False).normalized
    except EmailNotValidError as exc:
        raise BootstrapAbort("A valid email address is required.") from exc


def assert_configured_target(
    database_url: URL, fingerprint: DevelopmentDatabaseFingerprint
) -> None:
    if fingerprint.environment != "development":
        raise BootstrapAbort("The approved fingerprint is not for development.")
    if database_url.get_backend_name() != "postgresql":
        raise BootstrapAbort("Refusing: the configured database driver is not PostgreSQL.")
    host = database_url.host
    port = database_url.port or 5432
    database = database_url.database
    if (
        not host
        or not database
        or host.casefold() != fingerprint.configured_host.casefold()
        or port != fingerprint.configured_port
        or database != fingerprint.database_name
    ):
        raise BootstrapAbort("Configured database target does not match the approved fingerprint.")


def read_database_identity(connection: Connection) -> DatabaseIdentity:
    row = connection.execute(
        text(
            "SELECT current_database(), inet_server_addr()::text, "
            "inet_server_port(), session_user, current_user"
        )
    ).one()
    return DatabaseIdentity(
        database_name=row[0],
        server_address=row[1],
        server_port=row[2],
        session_principal=row[3],
        effective_principal=row[4],
    )


def assert_connection_identity(
    identity: DatabaseIdentity, fingerprint: DevelopmentDatabaseFingerprint
) -> None:
    try:
        actual_address = str(ipaddress.ip_address(identity.server_address or ""))
        expected_address = str(ipaddress.ip_address(fingerprint.server_address))
    except ValueError as exc:
        raise BootstrapAbort("PostgreSQL server address is missing or invalid.") from exc
    if (
        identity.database_name != fingerprint.database_name
        or actual_address != expected_address
        or identity.server_port != fingerprint.server_port
        or identity.session_principal != fingerprint.session_principal
        or identity.effective_principal != fingerprint.effective_principal
    ):
        raise BootstrapAbort("PostgreSQL identity does not match the approved fingerprint.")


def read_dev_preflight(engine, User, email: str, fingerprint: DevelopmentDatabaseFingerprint) -> tuple[bool, bool]:
    """Read-only preflight for feedback; never substitutes for write-connection checks."""
    with engine.connect() as connection:
        with connection.begin():
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            assert_connection_identity(read_database_identity(connection), fingerprint)
            has_admin = connection.execute(
                select(User.id).where(User.role == "ADMIN").limit(1)
            ).first() is not None
            email_exists = connection.execute(
                select(User.id).where(User.email == email).limit(1)
            ).first() is not None
    return has_admin, email_exists


def read_password() -> str:
    password = getpass.getpass("New ADMIN password (input hidden): ")
    confirmation = getpass.getpass("Re-enter ADMIN password (input hidden): ")
    if not hmac.compare_digest(password, confirmation):
        raise BootstrapAbort("Passwords did not match; no changes were made.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise BootstrapAbort(
            f"Use at least {MIN_PASSWORD_LENGTH} characters for this bootstrap password."
        )
    if len(password.encode("utf-8")) > MAX_BCRYPT_PASSWORD_BYTES:
        raise BootstrapAbort(
            "The password exceeds bcrypt's 72-byte input limit; choose a shorter password."
        )
    return password


def main() -> int:
    # This currently blocks before importing settings or constructing any DB
    # connection. Do not make the source self-attested or guess its values.
    try:
        fingerprint = load_approved_development_fingerprint()
    except BootstrapAbort as exc:
        stop(str(exc))

    # These imports load the normal application settings only after a trusted
    # fingerprint source exists. The database URL is never displayed.
    try:
        from app.auth import hash_password
        from app.config import settings
        from app.database import SessionLocal, engine
        from app.models import User
    except Exception:
        # Configuration/driver exceptions can include their input values.
        # Never surface them from this credential-sensitive utility.
        stop("Application/database configuration could not be loaded safely.")

    if "database_url" not in settings.model_fields_set:
        stop("Refusing: database_url is not explicitly configured; default targets are not accepted.")
    try:
        assert_configured_target(make_url(settings.database_url), fingerprint)
    except BootstrapAbort as exc:
        stop(str(exc))
    except Exception:
        stop("Refusing: configured database target could not be validated safely.")

    print(
        "Approved development target (non-secret): "
        f"host={fingerprint.configured_host} port={fingerprint.configured_port} "
        f"database={fingerprint.database_name} server={fingerprint.server_address}:"
        f"{fingerprint.server_port} session_principal={fingerprint.session_principal} "
        f"effective_principal={fingerprint.effective_principal}"
    )
    try:
        target_ack = input('Type exactly "VERIFIED DEVELOPMENT DATABASE" to continue: ')
    except (EOFError, KeyboardInterrupt):
        stop("Cancelled; no database connection was made.")
    if target_ack != "VERIFIED DEVELOPMENT DATABASE":
        stop("Development database was not confirmed; no database connection was made.")

    try:
        email = normalize_email(input("ADMIN email: "))
        full_name = input("ADMIN display name: ").strip()
    except (BootstrapAbort, EOFError, KeyboardInterrupt) as exc:
        if isinstance(exc, BootstrapAbort):
            stop(str(exc))
        stop("Cancelled; no changes were made.")
    if not full_name or len(full_name) > 120:
        stop("Refusing: display name must contain 1 to 120 characters.")

    try:
        has_admin, email_exists = read_dev_preflight(engine, User, email, fingerprint)
    except SQLAlchemyError:
        stop("Read-only preflight failed; no account write was attempted.")
    except BootstrapAbort as exc:
        stop(str(exc))
    if has_admin:
        stop("An ADMIN already exists; first-admin bootstrap stopped.")
    if email_exists:
        stop("That normalized email already exists; this tool will not promote or overwrite an account.")

    try:
        grant_ack = input(f'Type exactly "GRANT ADMIN {email}" to authorize this account: ')
    except (EOFError, KeyboardInterrupt):
        stop("Cancelled; no changes were made.")
    if grant_ack != f"GRANT ADMIN {email}":
        stop("ADMIN grant was not confirmed; no changes were made.")

    try:
        password = read_password()
    except (BootstrapAbort, EOFError, KeyboardInterrupt) as exc:
        if isinstance(exc, BootstrapAbort):
            stop(str(exc))
        stop("Cancelled; no changes were made.")
    try:
        password_hash = hash_password(password)
    except Exception:
        stop("Password hashing failed; no database write was attempted.")
    finally:
        del password

    try:
        with SessionLocal() as session:
            with session.begin():
                session.execute(
                    text("SELECT pg_advisory_xact_lock(:namespace, :lock_id)"),
                    {"namespace": LOCK_NAMESPACE, "lock_id": LOCK_ID},
                )
                # Crucially, identity is read and checked on this same connection
                # and transaction immediately before the existence checks/INSERT.
                write_connection = session.connection()
                assert_connection_identity(
                    read_database_identity(write_connection), fingerprint
                )
                if session.scalar(select(User.id).where(User.role == "ADMIN").limit(1)) is not None:
                    raise BootstrapAbort("An ADMIN appeared during preflight; no account was created.")
                if session.scalar(select(User.id).where(User.email == email).limit(1)) is not None:
                    raise BootstrapAbort("That email appeared during preflight; no account was created.")
                session.add(
                    User(
                        full_name=full_name,
                        email=email,
                        password_hash=password_hash,
                        role="ADMIN",
                        status="PENDING_EMAIL",
                    )
                )
    except BootstrapAbort as exc:
        stop(str(exc))
    except IntegrityError:
        stop("The account could not be created due to a uniqueness conflict; inspect read-only before retrying.")
    except SQLAlchemyError:
        stop("Account creation failed or could not be confirmed. Do not rerun until checked read-only.")
    finally:
        del password_hash

    try:
        with engine.connect() as connection:
            with connection.begin():
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                assert_connection_identity(read_database_identity(connection), fingerprint)
                verification = connection.execute(
                    select(User.email, User.role, User.status).where(User.email == email)
                ).one_or_none()
    except (SQLAlchemyError, BootstrapAbort):
        stop("Creation was committed, but read-only verification failed. Do not rerun; inspect read-only.", 1)

    if verification is None or verification.role != "ADMIN" or verification.status != "PENDING_EMAIL":
        stop("Creation outcome did not match the expected pending ADMIN state. Do not rerun; inspect read-only.", 1)
    print(
        f"Verified account: {verification.email} role=ADMIN status=PENDING_EMAIL. "
        "Complete the existing email-verification flow before login."
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        stop("Cancelled; no changes were made.")
