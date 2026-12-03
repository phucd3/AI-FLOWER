"""Email verification and review for email-based onboarding."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from math import ceil
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.academic_limits import limit_identity, limit_otp_delivery
from app.auth import PENDING_REVIEW, current_user, hash_password, session_user, verify_password
from app.config import settings
from app.database import get_db
from app.models import Cart, DriverProfile, EmailOtp, Seller, Shop, User
from app.onboarding_models import Onboarding, OnboardingDecision, PendingRegistration
from app.password_policy import bcrypt_input_supported, new_password_error
from app.schemas import RegisterIn
from app.services.email_service import EmailDeliveryError, send_otp_email


router = APIRouter()
PURPOSE = "PUBLIC_VERIFY_EMAIL"
TERMS_VERSION = "academic-2026-11"
TERMS_RESTART = "Điều khoản đã thay đổi. Hãy đọc điều khoản mới và bắt đầu đăng ký lại."
PUBLIC_SIGNUP_RESPONSE = {
    "message": "Nếu email có thể đăng ký, mã OTP sẽ được gửi. Nếu đã có tài khoản, hãy đăng nhập hoặc khôi phục mật khẩu.",
    "email_verification_required": True,
}


def current_terms_version():
    return settings.commercial_terms_version if settings.commercial_live else TERMS_VERSION
TTL = timedelta(hours=24)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def canonical(email):
    return str(email).lower()


def owner_signup_permitted(email, role):
    if settings.commercial_live and settings.commercial_data_mode == "LIVE" and settings.commercial_owner_pilot_only:
        return settings.commercial_owner_signup_roles.get(canonical(email)) == role
    return True


def commercial_public_signup():
    return (settings.commercial_live and settings.public_registration_enabled
            and settings.commercial_public_email_signup_enabled)


def email_signup_permitted(email, role):
    if commercial_public_signup():
        return role in {"CUSTOMER", "SELLER", "DRIVER"}
    return owner_signup_permitted(email, role)


def commercial_terms_match(payload):
    version = current_terms_version()
    return payload.terms_version == version and payload.terms_document_version == version


def pending_terms_current(pending):
    if settings.commercial_live:
        return pending.details.get("terms_version") == current_terms_version()
    return True


def lock_email(db, email):
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
               {"key": f"academic-registration:{email}"})


def duplicate_email(db, email):
    return db.scalar(select(User.id).where(func.lower(User.email) == email)) is not None


def password_matches(raw, hashed):
    return bool(raw and bcrypt_input_supported(raw) and verify_password(raw, hashed))


def checked_details(payload: RegisterIn):
    fields = {
        "CUSTOMER": (),
        "SELLER": ("phone", "business_name", "shop_address"),
        "DRIVER": ("phone", "vehicle_type", "vehicle_number", "service_area"),
    }[payload.role]
    values = {field: (getattr(payload, field) or "").strip() for field in fields}
    password_error = new_password_error(payload.password, payload.confirm_password)
    if password_error:
        raise HTTPException(422, password_error)
    if settings.commercial_live and not commercial_terms_match(payload):
        raise HTTPException(422, TERMS_RESTART)
    if (len(payload.full_name.strip()) < 2 or not payload.accept_terms
            or payload.terms_version != current_terms_version() or any(len(value) < 2 for value in values.values())):
        raise HTTPException(422, "Vui lòng điền đầy đủ hồ sơ và đồng ý điều khoản hiện hành.")
    if settings.academic_demo and "phone" in values:
        phone = values["phone"].replace(" ", "").replace("-", "")
        if phone.startswith("+84"):
            phone = "0" + phone[3:]
        if not (phone.removeprefix("+").isascii() and phone.removeprefix("+").isdigit()
                and 8 <= len(phone.removeprefix("+")) <= 15):
            raise HTTPException(422, "Số điện thoại không hợp lệ.")
        values["phone"] = phone
    return dict(values, full_name=payload.full_name.strip(), role=payload.role, terms_version=current_terms_version())


def latest_otp(db, email):
    return db.scalar(select(EmailOtp).where(EmailOtp.email == email, EmailOtp.purpose == PURPOSE)
                     .order_by(EmailOtp.id.desc()).limit(1))


def digest(email, code):
    return hmac.new(settings.jwt_secret.get_secret_value().encode(),
                    f"{PURPOSE}:{email}:{code}".encode(), hashlib.sha256).hexdigest()


def issue_otp(db, pending, current):
    last = latest_otp(db, pending.email)
    if last and (current - last.created_at).total_seconds() < settings.otp_resend_seconds:
        headers = None
        if settings.commercial_live:
            remaining = settings.otp_resend_seconds - (current - last.created_at).total_seconds()
            headers = {"Retry-After": str(ceil(remaining))}
        raise HTTPException(429, "Vui lòng chờ trước khi yêu cầu mã OTP mới.", headers=headers)
    limit_otp_delivery(pending.email, True)
    code = f"{secrets.randbelow(1_000_000):06d}"
    while last and hmac.compare_digest(last.code_hash, digest(pending.email, code)):
        code = f"{secrets.randbelow(1_000_000):06d}"
    try:
        send_otp_email(pending.email, code, PURPOSE)
    except EmailDeliveryError:
        raise HTTPException(503, "Gửi OTP tạm thời thất bại. Vui lòng thử lại.") from None
    if last:
        last.consumed_at = current
    db.add(EmailOtp(email=pending.email, purpose=PURPOSE, code_hash=digest(pending.email, code),
                    created_at=current, expires_at=current + timedelta(minutes=settings.otp_expire_minutes)))
    db.commit()


def begin_registration(db, payload):
    email = canonical(payload.email)
    if not email_signup_permitted(email, payload.role):
        raise HTTPException(403, "Email hoặc vai trò chưa được duyệt cho đợt thử nghiệm.")
    details = checked_details(payload)
    lock_email(db, email)
    if duplicate_email(db, email):
        if commercial_public_signup():
            return PUBLIC_SIGNUP_RESPONSE
        raise HTTPException(409, "Email đã có tài khoản. Hãy đăng nhập hoặc khôi phục mật khẩu.")
    current = now()
    pending = db.get(PendingRegistration, email)
    if not pending:
        pending = PendingRegistration(email=email)
        db.add(pending)
    pending.password_hash = hash_password(payload.password)
    pending.details = details
    pending.expires_at = current + TTL
    issue_otp(db, pending, current)
    if commercial_public_signup():
        return PUBLIC_SIGNUP_RESPONSE
    return {"message": "Mã OTP đã được gửi tới email.", "email_verification_required": True}


def resend_registration(db, email, password):
    email = canonical(email)
    lock_email(db, email)
    pending = db.get(PendingRegistration, email)
    current = now()
    if (pending and pending.expires_at > current
            and email_signup_permitted(email, pending.details["role"])
            and password_matches(password, pending.password_hash)):
        if not pending_terms_current(pending):
            raise HTTPException(409, TERMS_RESTART)
        issue_otp(db, pending, current)
    return {"message": "Nếu yêu cầu còn hiệu lực, mã OTP sẽ được gửi lại."}


def verify_registration(db, email, code, password):
    email = canonical(email)
    lock_email(db, email)
    pending = db.get(PendingRegistration, email)
    current = now()
    if (not pending or pending.expires_at <= current
            or not email_signup_permitted(email, pending.details["role"])):
        raise HTTPException(400, "Mã OTP không tồn tại hoặc đã hết hạn.")
    if not pending_terms_current(pending):
        if password_matches(password, pending.password_hash):
            raise HTTPException(409, TERMS_RESTART)
        raise HTTPException(400, "Mã OTP không tồn tại hoặc đã hết hạn.")
    otp = latest_otp(db, email)
    if not otp or otp.consumed_at is not None or otp.expires_at <= current:
        raise HTTPException(400, "Mã OTP không tồn tại hoặc đã hết hạn.")
    if otp.attempts >= 5:
        raise HTTPException(429, "Bạn đã nhập sai OTP quá số lần cho phép.")
    if not hmac.compare_digest(otp.code_hash, digest(email, code)) or not password_matches(password, pending.password_hash):
        otp.attempts += 1
        db.commit()
        raise HTTPException(400, "Thông tin xác thực không chính xác.")
    if duplicate_email(db, email):
        raise HTTPException(409, "Email đã có tài khoản. Hãy đăng nhập hoặc liên kết sau khi xác thực.")
    details = pending.details
    role = details["role"]
    user = User(email=email, full_name=details["full_name"], role=role,
                status="ACTIVE" if role == "CUSTOMER" else PENDING_REVIEW,
                password_hash=pending.password_hash, session_version=uuid4().hex, email_verified_at=current)
    try:
        db.add(user)
        db.flush()
        db.add(Cart(user_id=user.id))
        db.add(Onboarding(user_id=user.id, status="APPROVED" if role == "CUSTOMER" else "PENDING",
                          terms_version=details["terms_version"], details=details))
        if role == "SELLER":
            db.add(Seller(user_id=user.id, business_name=details["business_name"], verification_status="PENDING"))
        if role == "DRIVER":
            # Hold dispatch even when an administrator selects this profile manually.
            db.add(DriverProfile(user_id=user.id, full_name=user.full_name, phone=details["phone"],
                                 vehicle_type=details["vehicle_type"], vehicle_number=details["vehicle_number"],
                                 status="SUSPENDED"))
        otp.consumed_at = current
        db.delete(pending)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if getattr(error.orig, "sqlstate", None) == "23505":
            raise HTTPException(409, "Email hoặc số điện thoại đã được sử dụng.") from None
        raise
    return {"message": "Email đã được xác thực.", "approval_required": role != "CUSTOMER"}


def admin_only(user: User = Depends(current_user)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Chỉ quản trị viên được xem hồ sơ.")
    if not settings.onboarding_available:
        raise HTTPException(404, "Không tìm thấy tài nguyên.")
    return user


def summary(record, user):
    return {"id": user.id, "role": user.role, "status": record.status, "reason": record.reason,
            "name": user.full_name, "verified_at": record.verified_at}


@router.get("/auth/onboarding")
def onboarding_status(response: Response, user: User = Depends(session_user), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    if user.role in {"SELLER", "DRIVER"} and settings.onboarding_available:
        record = db.get(Onboarding, user.id)
        if record:
            return summary(record, user)
        if user.approval_required:
            raise HTTPException(404, "Không tìm thấy hồ sơ.")
    return {"status": "APPROVED"}


@router.get("/admin/onboarding")
def admin_list(response: Response, after: int = 0, limit: int = 25,
               admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    rows = db.execute(select(Onboarding, User).join(User).where(User.role.in_(("DRIVER", "SELLER")),
                      User.id > max(0, after)).order_by(User.id).limit(max(1, min(limit, 100)))).all()
    return [summary(record, user) for record, user in rows]


@router.get("/admin/onboarding/{user_id}")
def admin_detail(user_id: int, response: Response, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    record, user = db.get(Onboarding, user_id), db.get(User, user_id)
    if not record or not user or user.role not in {"SELLER", "DRIVER"}:
        raise HTTPException(404, "Không tìm thấy hồ sơ.")
    history = db.scalars(select(OnboardingDecision).where(OnboardingDecision.user_id == user_id)
                         .order_by(OnboardingDecision.id.desc()).limit(50)).all()
    return dict(summary(record, user), email=user.email, details=record.details,
                decisions=[{"id": item.id, "admin_id": item.admin_id, "status": item.status, "reason": item.reason,
                            "created_at": item.created_at} for item in history])


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["APPROVED", "REJECTED", "NEEDS_INFORMATION", "LOCKED"]
    reason: str | None = Field(default=None, max_length=1000)
    expected_status: Literal["PENDING", "APPROVED", "REJECTED", "NEEDS_INFORMATION", "LOCKED"]


@router.post("/admin/onboarding/{user_id}/decision")
def decide(user_id: int, payload: DecisionIn, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    # Status/session changes do not modify the user key. Keep actor foreign-key
    # checks compatible while this transaction waits for an active driver write.
    user = db.get(User, user_id, with_for_update={"key_share": True}, populate_existing=True)
    record = db.get(Onboarding, user_id, with_for_update=True, populate_existing=True)
    if not record or not user or user.role not in {"SELLER", "DRIVER"}:
        raise HTTPException(404, "Không tìm thấy hồ sơ.")
    status, reason = payload.status, (payload.reason or "").strip()
    if record.status != payload.expected_status or record.status == "LOCKED" or status == record.status:
        raise HTTPException(409, "Trạng thái hồ sơ đã thay đổi.")
    if record.status == "APPROVED" and status != "LOCKED":
        raise HTTPException(409, "Hồ sơ đã duyệt chỉ có thể chuyển sang khóa.")
    if status != "APPROVED" and not reason:
        raise HTTPException(422, "Vui lòng nhập lý do.")
    approved = status == "APPROVED"
    if user.role == "SELLER":
        seller = db.scalar(select(Seller).where(Seller.user_id == user_id).with_for_update())
        if approved:
            db.add(Shop(seller_id=seller.id, name=seller.business_name, address=record.details["shop_address"],
                        status="ACTIVE"))
        if status == "LOCKED":
            db.execute(update(Shop).where(Shop.seller_id == seller.id).values(status="INACTIVE"))
        seller.verification_status = "VERIFIED" if approved else "PENDING"
    else:
        driver = db.scalar(select(DriverProfile).where(DriverProfile.user_id == user_id)
                           .with_for_update().execution_options(populate_existing=True))
        driver.status = "OFFLINE" if approved else "SUSPENDED"
    db.add(OnboardingDecision(user_id=user.id, admin_id=admin.id, previous_status=record.status,
                              status=status, reason=reason or None))
    record.status, record.reason = status, reason or None
    user.status = "ACTIVE" if approved else "LOCKED" if status == "LOCKED" else PENDING_REVIEW
    if status == "LOCKED":
        user.session_version = uuid4().hex
    db.commit()
    return summary(record, user)


def purge_registrations(db):
    current = now()
    db.execute(delete(PendingRegistration).where(PendingRegistration.expires_at <= current))
    db.execute(delete(EmailOtp).where(EmailOtp.purpose == PURPOSE, EmailOtp.expires_at < current - TTL))
