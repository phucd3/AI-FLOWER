"""Commercial approval policy and short-lived confirmation for an exact operation."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import digest
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr

from app.academic_limits import limit_identity
from app.auth import current_user, session_marker, verify_password
from app.config import settings
from app.models import User

PREFIX = "/api/v1"
AUDIENCE = "ai-flower-commercial-finance-operation"


def single_admin():
    return settings.commercial_live and settings.commercial_finance_approval_mode == "SINGLE_ADMIN"


def requires_distinct(actor, prior):
    return actor == prior and not single_admin()


def enforce_limit(amount):
    if single_admin() and amount > settings.commercial_finance_transaction_limit_vnd:
        raise HTTPException(422, "Số tiền vượt hạn mức một giao dịch tài chính")


class ConfirmOperationIn(BaseModel):
    password: SecretStr
    path: Annotated[str, Field(min_length=6, max_length=240, pattern=r"^/(?:admin|delivery-incidents)/[A-Za-z0-9/_-]+$")]
    idempotency_key: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def _key():
    return digest(settings.jwt_secret.get_secret_value().encode(), b"commercial-finance-operation:v1", "sha256")


def issue_confirmation(payload, user, response: Response):
    if not single_admin() or user.role != "ADMIN":
        raise HTTPException(403, "Không có quyền xác thực nghiệp vụ")
    limit_identity("commercial-finance-confirmation", user.email, 5, 300)
    raw = payload.password.get_secret_value()
    if not raw or len(raw.encode("utf-8")) > 72 or not verify_password(raw, user.password_hash):
        raise HTTPException(403, "Mật khẩu xác thực chưa đúng")
    response.headers["Cache-Control"] = "no-store"
    return {"confirmation": jwt.encode({
        "aud": AUDIENCE, "exp": datetime.now(timezone.utc) + timedelta(seconds=90),
        "sub": str(user.id), "session": session_marker(user.id, user.session_version),
        "idempotency_key": payload.idempotency_key,
        "path": PREFIX + payload.path, "fingerprint": payload.fingerprint,
    }, _key(), algorithm="HS256")}


async def confirm_sensitive(request: Request, user: User = Depends(current_user)):
    if not single_admin():
        return
    if user.role != "ADMIN":
        raise HTTPException(403, "Cần quyền Admin")
    token = request.headers.get("X-Finance-Confirmation", "")
    try:
        claims = jwt.decode(token, _key(), algorithms=["HS256"], audience=AUDIENCE,
                            options={"require": ["exp", "aud", "sub"]})
        raw_body = await request.body()
        if (request.method != "POST" or claims["sub"] != str(user.id)
                or claims.get("session") != session_marker(user.id, user.session_version)
                or claims.get("idempotency_key") != request.headers.get("Idempotency-Key")
                or claims.get("path") != request.url.path
                or claims.get("fingerprint") != sha256(raw_body).hexdigest()):
            raise ValueError("invalid operation binding")
    except (jwt.InvalidTokenError, ValueError):
        raise HTTPException(403, "Cần xác thực lại cho đúng nghiệp vụ tài chính") from None
