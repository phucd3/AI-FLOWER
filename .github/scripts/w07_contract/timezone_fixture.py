"""Synthetic-only cross-image clock/OTP fixture. No database or provider I/O."""

from datetime import datetime, timedelta, timezone, date
from decimal import Decimal
import hashlib
import json
import os
import sys
import time
from types import SimpleNamespace

from fastapi import HTTPException
import jwt
from app import auth
from app.api import routes
from app.services import driver_service, receipt_service
from app.services.delivery_service import delivery_sla_window, delivery_window
from app.services.inventory_service import business_date
from app.services.payment_policy import business_windows


def profile(prior=None):
    prior = prior or {}
    rows = []
    samples = (
        "2026-12-06T16:59:59",
        "2026-12-06T17:00:00",
        "2026-12-06T23:59:59",
        "2026-12-07T00:00:00",
    )
    for index, text in enumerate(samples):
        expiry = datetime.fromisoformat(text)
        job = SimpleNamespace(id=9000 + index, otp_expires_at=expiry, otp_hash=None)
        code = driver_service._otp_for(job)
        fingerprint = hashlib.sha256(code.encode()).hexdigest()
        job.otp_hash = prior.get(text, fingerprint)
        old_clock = driver_service._utcnow
        try:
            driver_service._utcnow = lambda: expiry - timedelta(microseconds=1)
            try:
                recovered = driver_service.customer_otp(job)
                match = hashlib.sha256(recovered.encode()).hexdigest() == job.otp_hash
                outcome = "MATCH" if match else "MISMATCH"
            except driver_service.DriverWorkflowError as error:
                outcome = error.code
            driver_service._utcnow = lambda: expiry
            try:
                driver_service.customer_otp(job)
                expired = False
            except driver_service.DriverWorkflowError as error:
                expired = error.code == "OTP_EXPIRED"
        finally:
            driver_service._utcnow = old_clock

        aware = expiry.replace(tzinfo=timezone.utc)

        class Clock(datetime):
            probe_now = aware

            @classmethod
            def now(cls, tz=None):
                return (
                    cls.probe_now.astimezone(tz)
                    if tz
                    else cls.probe_now.astimezone().replace(tzinfo=None)
                )

        old_auth, old_routes = auth.datetime, routes.datetime
        try:
            auth.datetime = routes.datetime = Clock
            token = auth.create_token(
                SimpleNamespace(id=9000, role="CUSTOMER", session_version=None)
            )
            claims = jwt.decode(
                token,
                auth.settings.jwt_secret.get_secret_value(),
                algorithms=["HS256"],
                options={"verify_exp": False},
            )
            old_jwt_clock = jwt.api_jwt.datetime
            try:
                jwt.api_jwt.datetime = Clock
                Clock.probe_now = aware + timedelta(
                    minutes=auth.settings.jwt_expire_minutes, seconds=-1
                )
                session_valid = auth._session_from_token(token)[0] == 9000
                Clock.probe_now += timedelta(seconds=1)
                try:
                    auth._session_from_token(token)
                    session_expired = False
                except ValueError as error:
                    session_expired = isinstance(
                        error.__cause__, jwt.ExpiredSignatureError
                    )
            finally:
                jwt.api_jwt.datetime = old_jwt_clock
                Clock.probe_now = aware
            voucher = SimpleNamespace(
                id=9000,
                is_active=True,
                starts_at=expiry - timedelta(hours=1),
                ends_at=expiry,
                usage_limit=None,
                used_count=0,
                per_customer_limit=1,
                min_subtotal=Decimal(0),
                scope="PLATFORM",
                discount_type="FIXED",
                discount_value=Decimal(1),
                max_discount=None,
            )
            database = SimpleNamespace(scalar=lambda statement: 0)
            voucher_at_boundary = (
                routes._voucher_discount(voucher, 9000, Decimal(100), [], database) == 1
            )
            voucher.ends_at = expiry - timedelta(microseconds=1)
            try:
                routes._voucher_discount(voucher, 9000, Decimal(100), [], database)
                voucher_expired = False
            except HTTPException as error:
                voucher_expired = error.status_code == 400
            financial_utc = routes._legacy_utc_now().isoformat()
        finally:
            auth.datetime, routes.datetime = old_auth, old_routes
        day_start, day_end, month_start, month_end = business_windows(aware)
        sla = delivery_sla_window(expiry, "EXPRESS", commercial_live=True)
        rows.append(
            {
                "expiration_utc_naive": text,
                "unix_from_naive": int(expiry.timestamp()),
                "unix_from_aware_utc": int(aware.timestamp()),
                "otp_hash": fingerprint,
                "prior_otp": outcome,
                "expired_at_boundary": expired,
                "business_date": str(business_date(aware)),
                "business_windows": [
                    item.isoformat()
                    for item in (day_start, day_end, month_start, month_end)
                ],
                "session_exp": claims["exp"],
                "session_valid_before_expiry": session_valid,
                "session_expired_at_boundary": session_expired,
                "session_exp_expected": int(
                    (
                        aware + timedelta(minutes=auth.settings.jwt_expire_minutes)
                    ).timestamp()
                ),
                "voucher_at_end_inclusive": voucher_at_boundary,
                "voucher_after_end_rejected": voucher_expired,
                "financial_utc_naive": financial_utc,
                "receipt_utc": receipt_service.utc_text(expiry),
                "express_sla": [item.isoformat() for item in sla],
            }
        )
    window = delivery_window(date(2026, 12, 7), "08:00-09:00")
    return {
        "scope": "SYNTHETIC_NO_DB_NO_PROVIDER",
        "TZ": os.environ.get("TZ"),
        "tzname": list(time.tzname),
        "timezone_seconds_west": time.timezone,
        "schedule_utc": [item.isoformat() for item in window],
        "rows": rows,
    }


if __name__ == "__main__":
    print(json.dumps(profile(json.load(sys.stdin)), sort_keys=True))
