from datetime import datetime, timedelta, timezone
from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordBearer
import jwt
from passlib.context import CryptContext
from sqlalchemy.orm import Session
from app.config import settings
from app.database import get_db
from app.models import User

pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)
ACADEMIC_SESSION = "__Host-ai_flower_session"
PENDING_REVIEW = "PENDING_REVIEW"


def may_use_session(user: User) -> bool:
    return user.status == "ACTIVE" or (
        settings.onboarding_available and user.role in {"SELLER", "DRIVER"} and user.status == PENDING_REVIEW
    )

def hash_password(password: str) -> str:
    return pwd.hash(password)

def verify_password(password: str, hashed: str) -> bool:
    return pwd.verify(password, hashed)

def create_token(user: User) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes)
    claims = {"sub": str(user.id), "role": user.role, "exp": exp}
    if user.session_version:
        claims["sv"] = user.session_version
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm="HS256")


def _session_from_token(token: str):
    """Decode a JWT and accept only the string subject format issued by this app."""
    try:
        payload = jwt.decode(token, settings.jwt_secret.get_secret_value(), algorithms=["HS256"],
                             options={"require": ["exp", "sub"]})
        if not isinstance(payload, dict):
            raise ValueError("Invalid token")
        subject = payload.get("sub")
        if not isinstance(subject, str) or not subject.isascii() or not subject.isdecimal():
            raise ValueError("Invalid token")
        user_id = int(subject)
        # User.id is mapped as a SQL integer primary key.
        if user_id < 1 or user_id > 2_147_483_647:
            raise ValueError("Invalid token")
        return user_id, payload.get("sv")
    except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Invalid token") from exc


def request_token(request: Request, bearer: str | None = Depends(oauth2)) -> str:
    token = request.cookies.get(ACADEMIC_SESSION) if settings.protected_storefront else bearer
    if not token:
        raise HTTPException(401, "Authentication required")
    return token


def set_academic_session(response: Response, token: str) -> None:
    response.set_cookie(ACADEMIC_SESSION, token, max_age=settings.jwt_expire_minutes * 60,
                        secure=True, httponly=True, samesite="lax", path="/")


def session_user(token: str = Depends(request_token), db: Session = Depends(get_db)) -> User:
    try:
        user_id, version = _session_from_token(token)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    user = db.get(User, user_id)
    if not user or not may_use_session(user) or user.session_version != version:
        raise HTTPException(status_code=401, detail="User unavailable")
    return user


def current_user(token: str = Depends(request_token), db: Session = Depends(get_db)) -> User:
    user = session_user(token, db)
    if user.status != "ACTIVE":
        raise HTTPException(status_code=403, detail="Hồ sơ đang chờ xử lý hoặc chưa được phê duyệt.")
    return user
