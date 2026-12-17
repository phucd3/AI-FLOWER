"""Shared Academic Demo request budgets. Keys contain no raw IP or email."""

import hashlib
import hmac
import ipaddress
import re
import time

from fastapi import HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import HTTPConnection

from app.auth import ACADEMIC_SESSION, _session_from_token
from app.config import settings
from app.database import SessionLocal


AUTH_PATHS = {
    "/api/v1/auth/login": (20, 300),
    "/api/v1/auth/register": (10, 900),
    "/api/v1/auth/resend-verification": (10, 900),
    "/api/v1/auth/verify-email": (20, 900),
    "/api/v1/auth/forgot-password": (10, 900),
    "/api/v1/auth/reset-password": (20, 900),
}
WEBHOOKS = {"/api/v1/payments/payos/webhook", "/api/v1/webhooks/grabexpress"}
READ_METHODS = {"GET", "HEAD", "OPTIONS"}


def proxy_authenticated(headers) -> bool:
    scope = "commercial" if settings.commercial_live else "academic"
    supplied = headers.getlist(f"x-{scope}-proxy-key")
    secret = (settings.commercial_proxy_secret if settings.commercial_live else settings.academic_proxy_secret).get_secret_value()
    return bool(secret and len(supplied) == 1 and hmac.compare_digest(supplied[0].encode(), secret.encode()))


def storefront_origin_matches(connection: HTTPConnection) -> bool:
    origin = f"https://{connection.url.hostname}"
    return connection.headers.getlist("origin") == [origin] and origin in settings.frontend_origins


def client_network(headers) -> str:
    supplied = headers.getlist("x-academic-client-ip")
    try:
        if len(supplied) != 1 or "%" in supplied[0]:
            raise ValueError
        ip = ipaddress.ip_address(supplied[0])
    except ValueError:
        raise HTTPException(503, "Client address unavailable") from None
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


def _consume(scope: str, subject: str, limit: int, seconds: int) -> None:
    now = int(time.time())
    ends = (now // seconds + 1) * seconds
    digest = hmac.new(settings.jwt_secret.get_secret_value().encode(), subject.encode(), hashlib.sha256).hexdigest()
    try:
        with SessionLocal.begin() as db:
            result = db.execute(text("""
                INSERT INTO academic_rate_buckets (scope, subject, window_end, hits)
                VALUES (:scope, :subject, :ends, 1)
                ON CONFLICT (scope, subject, window_end) DO UPDATE
                SET hits = academic_rate_buckets.hits + 1
                WHERE academic_rate_buckets.hits < :limit
            """), {"scope": scope, "subject": digest, "ends": ends, "limit": limit})
            accepted = result.rowcount == 1
    except SQLAlchemyError:
        raise HTTPException(503, "Rate limit unavailable", headers={"Retry-After": "5"}) from None
    if not accepted:
        raise HTTPException(429, "Too many requests", headers={"Retry-After": str(ends - now)})


def limit_identity(scope: str, email: str, limit: int, seconds: int) -> None:
    if settings.protected_storefront:
        _consume(f"auth-account:{scope}", email.strip().casefold(), limit, seconds)


def limit_otp_delivery(email: str, signup: bool = False) -> None:
    if not (settings.public_registration_enabled or settings.commercial_live):
        return
    _consume("otp-delivery:email", email.casefold(), 5, 1800)
    if signup and settings.commercial_live:
        # Count Owner-only sends too, so switching to public mid-day keeps the reserve.
        _consume("otp-delivery:commercial-signup", "commercial", settings.commercial_public_signup_otp_daily_limit, 86400)
    _consume("otp-delivery:global", "commercial" if settings.commercial_live else "academic",
             settings.public_registration_otp_daily_limit, 86400)

def limit_address_lookup() -> None:
    _consume("address-lookup:global", "commercial", settings.vietmap_address_daily_limit, 86400)


def limit_request(request: Request, ip: str) -> None:
    path = request.url.path.rstrip("/")
    if path == "/api/v1/auth/logout":
        return
    if request.method not in READ_METHODS and path in AUTH_PATHS:
        _consume(f"ip:{path}", ip, *AUTH_PATHS[path])
        return
    if re.fullmatch(r'/api/v1/auth/social/(google|facebook)/(start|callback|unlink)', path):
        _consume('ip:social:' + path.rsplit('/', 1)[-1], ip, 30, 300)
        return
    if request.method == "POST" and path in WEBHOOKS:
        _consume(f"webhook:{path}", ip, 120, 60)
        return
    if request.method == "POST" and path == "/api/v1/catalog/image-search":
        _consume("ip:catalog-image", ip, 12, 60)
        _consume("global:catalog-image", "commercial", 60, 60)
        return
    if request.method == "POST" and path in (
        "/api/v1/locations/address-search", "/api/v1/locations/address-place", "/api/v1/locations/address-reverse",
    ):
        scope, limit = "address-lookup", 8
    elif settings.commercial_live and path in (
        "/api/v1/delivery-estimate", "/api/v1/delivery-quote", "/api/v1/delivery-slots", "/api/v1/vouchers/validate",
    ):
        scope, limit = "delivery-preview", 18
    elif request.method not in READ_METHODS and (
        path == "/api/v1/orders/checkout"
        or re.fullmatch(r"/api/v1/orders/\d+/payments/(?:demo|payos)", path)
        or path == "/api/v1/wallet/fundings"
        or re.fullmatch(r"/api/v1/(?:admin/)?wallet/fundings/[0-9a-f-]{36}/reconcile", path)
    ):
        scope, limit = "payment", 15
    elif settings.commercial_live and path.startswith((
        "/api/v1/admin/finance/", "/api/v1/admin/wallet/fundings", "/api/v1/drivers/wallet", "/api/v1/seller/finance",
    )):
        scope, limit = "finance", 30
    elif path.startswith(("/api/v1/admin/", "/api/v1/seller/finance", "/api/v1/wallet")):
        scope, limit = "restricted", 60
    elif request.method not in READ_METHODS:
        scope, limit = "mutation", 45
    else:
        return
    _consume(f"ip:{scope}", ip, limit * 3, 60)
    try:
        user_id, _ = _session_from_token(request.cookies.get(ACADEMIC_SESSION, ""))
    except ValueError:
        return
    _consume(f"account:{scope}", str(user_id), limit, 60)


def purge_rate_buckets(db) -> None:
    db.execute(text("DELETE FROM academic_rate_buckets WHERE window_end <= :now"),
               {"now": int(time.time())})
